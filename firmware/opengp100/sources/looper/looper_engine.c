#include "looper_engine.h"

#include <limits.h>
#include <string.h>

#define LEVEL_SLEW_PER_BLOCK 4u
#define RECORDING_PREROLL_BLOCKS 2u
#define RECORDING_EXIT_BLOCKS 2u
#define RECORDING_CAPACITY_HEADROOM_BLOCKS 4u
#define PLAYBACK_ENTRY_BLOCKS 3u
#define WRAP_LOOKAHEAD_BLOCKS 2u
#define CLEAR_EXIT_BLOCKS 2u

/* The input envelope for mode changes and forward wraps counts down. */
enum factory_transition_block {
    FACTORY_TRANSITION_INACTIVE = 0,
    FACTORY_TRANSITION_RISE_LAST = 1,
    FACTORY_TRANSITION_RISE_FIRST = 2,
    FACTORY_TRANSITION_SILENT = 3,
    FACTORY_TRANSITION_FALL_LAST = 4,
    FACTORY_TRANSITION_FALL_FIRST = 5
};

static bool position_is_valid(gp100_looper_position_t position)
{
    return position == GP100_LOOPER_POST_EFFECTS ||
           position == GP100_LOOPER_PRE_EFFECTS;
}

static uint8_t slew_level(uint8_t current, uint8_t target)
{
    if (current < target) {
        unsigned next = (unsigned)current + LEVEL_SLEW_PER_BLOCK;
        return (uint8_t)(next < target ? next : target);
    }
    if (current > target) {
        unsigned difference = (unsigned)current - target;
        return difference > LEVEL_SLEW_PER_BLOCK
            ? (uint8_t)(current - LEVEL_SLEW_PER_BLOCK)
            : target;
    }
    return current;
}

static int32_t scale_sample(int32_t sample, uint8_t level)
{
    int64_t product = (int64_t)sample * level;

    /* A 24-bit sample times a level fits in 32 bits: divide there (a multiply by the reciprocal) instead of
     * calling the 64-bit division for every sample. Both truncate towards zero: same result. */
    if (product >= INT32_MIN && product <= INT32_MAX) {
        return (int32_t)product / 100;
    }
    return (int32_t)(product / 100);
}

/* A level that moves by a step in this block goes there in a straight line: a step at the block's start clicks. */
static int32_t scale_moving(int32_t sample, uint8_t from, uint8_t to, size_t frame, size_t frame_count)
{
    if (from == to) {
        return scale_sample(sample, to);
    }
    const int64_t level = (int64_t)from * (int64_t)(frame_count - 1u - frame) + (int64_t)to * (int64_t)(frame + 1u);
    return (int32_t)((int64_t)sample * level / (int64_t)(frame_count * 100u));
}

static bool state_is_audible(gp100_looper_state_t state)
{
    return state == GP100_LOOPER_PLAYING ||
           state == GP100_LOOPER_OVERDUBBING;
}

static int32_t saturating_add(int32_t left, int32_t right)
{
    int64_t sum = (int64_t)left + right;

    if (sum > INT32_MAX) {
        return INT32_MAX;
    }
    if (sum < INT32_MIN) {
        return INT32_MIN;
    }
    return (int32_t)sum;
}

static int32_t overdub_add(int32_t loop, int32_t live)
{
    int64_t sum = (int64_t)loop + live;

    if (sum > GP100_LOOPER_SAMPLE_LIMIT) {
        return GP100_LOOPER_SAMPLE_LIMIT;
    }
    if (sum < -GP100_LOOPER_SAMPLE_LIMIT) {
        return -GP100_LOOPER_SAMPLE_LIMIT;
    }
    return (int32_t)sum;
}

static void request_clear(gp100_looper_engine_t *engine);

static void forget_undo(gp100_looper_engine_t *engine)
{
    if (engine->undo_saved != NULL && (engine->undo_ready || engine->undo_dubbing)) {
        memset(engine->undo_saved, 0, 2u * GP100_LOOPER_UNDO_MAP_WORDS * sizeof(uint32_t));
    }
    engine->undo_dubbing = false;
    engine->undo_ready = false;
    engine->undo_done = false;
    engine->undo_requested = false;
}

static void clear_loop(gp100_looper_engine_t *engine)
{
    forget_undo(engine);
    engine->history_samples = 0u;
    engine->eighth_start = engine->sixteenth_start = 0u;
    engine->loop_start = 0u;
    engine->end_samples = 0u;
    engine->waiting_for_grid = false;
    engine->stop_at_end = false;
    engine->dub_at_end = false;
    engine->synced_loop = false;
    engine->dub_gain = 0u;
    engine->count_in_wait = false;
    engine->recorded_samples = 0u;
    engine->playback_position = 0u;
    engine->state = GP100_LOOPER_IDLE;
    engine->playback_gain_q8 = 0u;
    engine->playback_gain_target_q8 = 0u;
    engine->fade_out_active = false;
    engine->recording_from_factory_blocks = false;
    engine->recording_preroll_blocks = 0u;
    engine->recording_exit_blocks = 0u;
    engine->playback_entry_blocks = 0u;
    engine->wrap_transition_blocks = 0u;
    engine->playback_mode_switch_blocks = 0u;
    engine->clear_blocks = 0u;
    engine->clear_tail_frames = 0u;
    engine->mono_overdub_backup_samples = 0u;
    engine->seam_frames_remaining = 0u;
    engine->beat_extension_samples = 0u;
}

bool gp100_looper_init(
    gp100_looper_engine_t *engine,
    int32_t *storage,
    size_t storage_capacity_samples,
    gp100_looper_position_t position,
    uint8_t record_level,
    uint8_t playback_level)
{
    if (engine == NULL || storage == NULL || storage_capacity_samples == 0u ||
        !position_is_valid(position) ||
        record_level > GP100_LOOPER_MAX_LEVEL ||
        playback_level > GP100_LOOPER_MAX_LEVEL) {
        return false;
    }
    memset(engine, 0, sizeof(*engine));
    engine->storage = storage;
    engine->storage_capacity_samples = storage_capacity_samples;
    if (engine->storage_capacity_samples >
        GP100_LOOPER_FACTORY_STORAGE_SAMPLES) {
        engine->storage_capacity_samples =
            GP100_LOOPER_FACTORY_STORAGE_SAMPLES;
    }
    engine->position = position;
    engine->state = GP100_LOOPER_IDLE;
    engine->record_level = record_level;
    engine->record_level_target = record_level;
    engine->playback_level = playback_level;
    engine->playback_level_target = playback_level;
    engine->sample_rate_hz = 44100u;
    engine->beat_extension_enabled = true;
    return true;
}

bool gp100_looper_set_position(
    gp100_looper_engine_t *engine,
    gp100_looper_position_t position)
{
    if (engine == NULL || !position_is_valid(position)) {
        return false;
    }
    if (engine->position != position) {
        request_clear(engine);  /* what still sounds fades out in the old position */
        engine->position = position;
    }
    return true;
}

bool gp100_looper_set_mono_overdub_backup(
    gp100_looper_engine_t *engine,
    int32_t *scratch,
    size_t scratch_samples)
{
    if (engine == NULL || (scratch == NULL && scratch_samples != 0u) ||
        (scratch != NULL && scratch_samples < GP100_LOOPER_MONO_BACKUP_SAMPLES)) {
        return false;
    }
    engine->mono_overdub_backup = scratch;
    engine->mono_overdub_backup_samples = 0u;
    return true;
}

bool gp100_looper_set_undo_memory(gp100_looper_engine_t *engine, uint32_t *memory, size_t words)
{
    if (engine == NULL || (memory != NULL && words < GP100_LOOPER_UNDO_WORDS)) {
        return false;
    }
    forget_undo(engine);
    engine->undo_saved = memory;
    engine->undo_swap = memory != NULL ? memory + GP100_LOOPER_UNDO_MAP_WORDS : NULL;
    engine->undo_fade = memory != NULL ? (int32_t *)(memory + 2u * GP100_LOOPER_UNDO_MAP_WORDS) : NULL;
    if (memory != NULL) {
        memset(memory, 0, 2u * GP100_LOOPER_UNDO_MAP_WORDS * sizeof(uint32_t));
    }
    return true;
}

bool gp100_looper_can_undo(const gp100_looper_engine_t *engine)
{
    return engine != NULL && engine->undo_ready &&
           (engine->state == GP100_LOOPER_PLAYING || engine->state == GP100_LOOPER_STOPPED);
}

bool gp100_looper_undo(gp100_looper_engine_t *engine)
{
    if (!gp100_looper_can_undo(engine)) {
        return false;
    }
    engine->undo_requested = !engine->undo_requested;
    return true;
}

bool gp100_looper_set_levels(
    gp100_looper_engine_t *engine,
    uint8_t record_level,
    uint8_t playback_level)
{
    if (engine == NULL || record_level > GP100_LOOPER_MAX_LEVEL ||
        playback_level > GP100_LOOPER_MAX_LEVEL) {
        return false;
    }
    engine->record_level_target = record_level;
    engine->playback_level_target = playback_level;
    return true;
}

bool gp100_looper_set_tempo(
    gp100_looper_engine_t *engine,
    uint32_t sample_rate_hz,
    uint16_t bpm)
{
    if (engine == NULL || sample_rate_hz == 0u ||
        sample_rate_hz > 384000u || bpm > 400u) {
        return false;
    }
    engine->sample_rate_hz = sample_rate_hz;
    engine->tempo_bpm = bpm;
    return true;
}

static void extend_recording_to_beat(gp100_looper_engine_t *engine)
{
    size_t channels;
    size_t recorded_frames;
    size_t beat_frames;
    size_t remainder;
    size_t extension_frames;
    size_t tolerance_frames;
    size_t extension_samples;

    engine->beat_extension_samples = 0u;
    if (!engine->beat_extension_enabled || engine->tempo_bpm == 0u ||
        engine->recorded_samples == 0u) {
        return;
    }
    channels = engine->position == GP100_LOOPER_PRE_EFFECTS ? 1u : 2u;
    recorded_frames = engine->recorded_samples / channels;
    {
        uint64_t beat_frames_wide =
            ((uint64_t)engine->sample_rate_hz * 60u +
             engine->tempo_bpm / 2u) / engine->tempo_bpm;

        if (beat_frames_wide == 0u || beat_frames_wide > SIZE_MAX) {
            return;
        }
        beat_frames = (size_t)beat_frames_wide;
    }
    if (beat_frames == 0u) {
        return;
    }
    tolerance_frames = (size_t)((uint64_t)beat_frames * 35u / 100u);
    if (tolerance_frames < engine->sample_rate_hz / 10u) {
        tolerance_frames = engine->sample_rate_hz / 10u;
    } else if (tolerance_frames > engine->sample_rate_hz / 2u) {
        tolerance_frames = engine->sample_rate_hz / 2u;
    }
    remainder = recorded_frames % beat_frames;
    extension_frames = remainder == 0u ? 0u : beat_frames - remainder;
    if (extension_frames == 0u || extension_frames > tolerance_frames ||
        extension_frames > SIZE_MAX / channels) {
        return;
    }
    extension_samples = extension_frames * channels;
    if (extension_samples > engine->storage_capacity_samples -
                            engine->recorded_samples) {
        return;
    }
    memset(&engine->storage[engine->recorded_samples], 0,
           extension_samples * sizeof(engine->storage[0]));
    engine->recorded_samples += extension_samples;
    engine->beat_extension_samples = extension_samples;
}

static void reserve_recording_tail(gp100_looper_engine_t *engine)
{
    size_t channels = engine->position == GP100_LOOPER_PRE_EFFECTS ? 1u : 2u;
    size_t tail_samples = GP100_LOOPER_FACTORY_BLOCK_FRAMES * channels;

    if (engine->recorded_samples == 0u ||
        tail_samples > engine->storage_capacity_samples ||
        engine->recorded_samples > engine->storage_capacity_samples - tail_samples) {
        return;
    }
    /* Reserve the last callback before planning any beat padding. Until the
     * callback arrives this part of the loop can safely be read as silence. */
    memset(engine->storage + engine->recorded_samples, 0,
           tail_samples * sizeof(engine->storage[0]));
    engine->recorded_samples += tail_samples;
    engine->recording_exit_blocks = RECORDING_EXIT_BLOCKS;
}

static void begin_playback_gain(gp100_looper_engine_t *engine)
{
    engine->playback_gain_q8 = 0u;
    engine->playback_gain_target_q8 = GP100_LOOPER_TRANSITION_FRAMES;
    engine->fade_out_active = false;
}

static void request_clear(gp100_looper_engine_t *engine)
{
    size_t start = engine->playback_position;
    const size_t length = engine->recorded_samples;
    const size_t base = engine->loop_start;
    const uint16_t gain = engine->playback_gain_q8;
    const bool synced = engine->synced_loop;
    size_t frames = 0u;
    bool active = engine->state != GP100_LOOPER_IDLE;
    bool finish_transition = active && (engine->last_callback_was_factory_block || synced);

    if (!active && engine->recorded_samples == 0u && engine->clear_blocks != 0u) {
        return;
    }
    if (finish_transition && engine->recording_exit_blocks == 0u &&
        engine->playback_entry_blocks <= 1u && start < length &&
        (state_is_audible(engine->state) || engine->fade_out_active)) {
        size_t channels = engine->position == GP100_LOOPER_PRE_EFFECTS ? 1u : 2u;
        /* A synced loop runs on over its end, the other one is silent there. */
        frames = (synced ? length : length - start) / channels;
        if (frames > CLEAR_EXIT_BLOCKS * GP100_LOOPER_FACTORY_BLOCK_FRAMES) {
            frames = CLEAR_EXIT_BLOCKS * GP100_LOOPER_FACTORY_BLOCK_FRAMES;
        }
    }
    clear_loop(engine);
    if (finish_transition) {
        /* The public loop is empty while the audio path finishes its fade. */
        engine->clear_tail_start = start;
        engine->clear_tail_length = length;
        engine->clear_tail_base = base;
        engine->clear_tail_gain = gain;
        engine->clear_tail_position = engine->position;
        engine->clear_tail_frames = (uint8_t)frames;
        engine->clear_blocks = CLEAR_EXIT_BLOCKS;
    }
}

void gp100_looper_count_in_done(gp100_looper_engine_t *e, bool drums_follow)
{
    if (!e || !e->count_in_wait) return;
    e->count_in_wait = false;
    e->recording_preroll_blocks = 0u;
    if (e->state != GP100_LOOPER_RECORDING) return;
    /* Start clean at beat 1: drop what a synced press may have taken from the history. */
    e->recorded_samples = 0u;
    e->loop_start = 0u;
    e->history_samples = 0u;
    e->waiting_for_grid = false;
    e->synced_loop = drums_follow && e->sync_grid != 0u;
}

/* Drum ticks are drained after the looper in each audio callback. Keep
 * the phase of the actual sequencer, independent of the patch tempo. The drums
 * count audio frames (rhythm frame clock), so the grid is exact in frames. */
void gp100_looper_drum_clock(gp100_looper_engine_t *e, uint16_t bpm,
                             uint16_t tick, uint16_t ticks_per_quarter)
{
    if (!e || ticks_per_quarter < 4u) return;
    uint8_t grid = bpm ? e->sync_grid : 0u;
    if (bpm != e->drum_bpm || tick < e->grid_tick) {
        e->history_samples = 0u;
        e->eighth_start = e->sixteenth_start = 0u;
        e->waiting_for_grid = false;
    }
    if (grid != e->active_grid || bpm != e->drum_bpm) {
        e->active_grid = grid;
        e->drum_bpm = bpm;
        if (grid) {
            uint64_t ticks = ticks_per_quarter >> (grid - 1u);
            uint64_t per_minute = (uint64_t)bpm * ticks_per_quarter;
            e->grid_frames_q12 = (uint32_t)((ticks * 60u * e->sample_rate_hz * 4096u +
                                             per_minute / 2u) / per_minute);
        }
    }
    if (tick != e->grid_tick && bpm) {
        unsigned eighth = ticks_per_quarter / 2u;
        unsigned sixteenth = ticks_per_quarter / 4u;
        if (tick / eighth != e->grid_tick / eighth) {
            e->eighth_start = e->history_samples;
            if (grid == 2u) e->waiting_for_grid = false;
        }
        if (tick / sixteenth != e->grid_tick / sixteenth) {
            e->sixteenth_start = e->history_samples;
            if (grid == 3u) e->waiting_for_grid = false;
        }
    }
    e->grid_tick = tick;
}

static size_t grid_frames(const gp100_looper_engine_t *e, size_t frames)
{
    /* Round the whole phrase once, even at fractional frames per beat. */
    uint32_t period = e->grid_frames_q12;
    uint64_t steps = ((uint64_t)frames * 4096u + period / 2u) / period;
    if (!steps) steps = 1u;
    return (size_t)((steps * period + 2048u) / 4096u);
}

static void finish_synced_loop(gp100_looper_engine_t *e)
{
    /* For a late press, join playback at the current drum phase. */
    e->playback_position = (e->recorded_samples - e->end_samples) % e->end_samples;
    e->recorded_samples = e->end_samples;
    e->end_samples = 0u;
    e->state = e->stop_at_end ? GP100_LOOPER_STOPPED : GP100_LOOPER_PLAYING;
    if (!e->stop_at_end) begin_playback_gain(e);
    if (e->stop_at_end) e->dub_at_end = false;
    e->stop_at_end = false;
}

bool gp100_looper_handle_event(
    gp100_looper_engine_t *engine,
    gp100_looper_event_t event,
    bool *changed)
{
    gp100_looper_state_t previous;
    gp100_looper_state_t next;
    bool had_recording;

    if (engine == NULL || event > GP100_LOOPER_CLEAR) {
        return false;
    }
    previous = engine->state;
    engine->dub_at_end = false;
    if (engine->count_in_wait) {
        /* Any footswitch during the count-in cancels it: back to an empty looper. */
        clear_loop(engine);
        if (changed != NULL) {
            *changed = true;
        }
        return true;
    }
    if (event == GP100_LOOPER_CLEAR) {
        had_recording = engine->recorded_samples != 0u;
        request_clear(engine);
        if (changed != NULL) {
            *changed = previous != engine->state || had_recording;
        }
        return true;
    }

    next = gp100_looper_next_state(previous, event);
    if (next == previous) {
        if (changed != NULL) {
            *changed = false;
        }
        return true;
    }
    if (next == GP100_LOOPER_RECORDING &&
        previous == GP100_LOOPER_IDLE) {
        engine->recorded_samples = 0u;
        engine->playback_position = 0u;
        engine->recording_from_factory_blocks = false;
        engine->recording_preroll_blocks = RECORDING_PREROLL_BLOCKS;
        if (engine->active_grid) {
            size_t channels = engine->position == GP100_LOOPER_PRE_EFFECTS ? 1u : 2u;
            engine->synced_loop = true;
            size_t start = engine->active_grid == 3u ? engine->sixteenth_start :
                           engine->active_grid == 2u ? engine->eighth_start : 0u;
            size_t history = engine->history_samples - start;
            engine->waiting_for_grid = history * 2u >
                grid_frames(engine, 0u) * channels;
            if (!engine->waiting_for_grid) {
                engine->loop_start = start;
                engine->recorded_samples = history;
            }
            engine->recording_preroll_blocks = 0u;
        }
        engine->recording_exit_blocks = 0u;
    } else if (next == GP100_LOOPER_PLAYING &&
               (previous == GP100_LOOPER_RECORDING ||
                previous == GP100_LOOPER_STOPPED)) {
        if (previous == GP100_LOOPER_RECORDING) {
            if (engine->synced_loop && engine->active_grid) {
                size_t channels = engine->position == GP100_LOOPER_PRE_EFFECTS ? 1u : 2u;
                if (!engine->end_samples) {
                    size_t end = grid_frames(engine, engine->recorded_samples / channels) * channels;
                    if (end <= engine->storage_capacity_samples) engine->end_samples = end;
                }
                if (engine->end_samples) {
                    if (engine->recorded_samples >= engine->end_samples)
                        finish_synced_loop(engine);
                    if (changed) *changed = true;
                    return true;
                }
            }
            if (engine->recording_from_factory_blocks) {
                reserve_recording_tail(engine);
            }
            engine->playback_entry_blocks =
                engine->recording_exit_blocks != 0u ? 1u : 0u;
            engine->recording_from_factory_blocks = false;
            if (!engine->synced_loop) extend_recording_to_beat(engine);
        } else {
            engine->playback_entry_blocks = PLAYBACK_ENTRY_BLOCKS;
        }
        engine->playback_position = 0u;
        if (engine->recorded_samples == 0u) {
            next = GP100_LOOPER_IDLE;
        }
    } else if (next == GP100_LOOPER_STOPPED) {
        engine->playback_entry_blocks = 0u;
        engine->fade_out_active = state_is_audible(previous) &&
                                  engine->recorded_samples != 0u &&
                                  engine->recording_exit_blocks == 0u;
    }
    if (!state_is_audible(previous) && state_is_audible(next)) {
        begin_playback_gain(engine);
    } else if (state_is_audible(previous) && !state_is_audible(next)) {
        engine->playback_gain_target_q8 = 0u;
    }
    engine->wrap_transition_blocks = 0u;
    if (state_is_audible(previous) && engine->recording_exit_blocks == 0u) {
        if (engine->playback_mode_switch_blocks < FACTORY_TRANSITION_FALL_LAST) {
            engine->playback_mode_before_switch = previous;
        }
        engine->playback_mode_switch_blocks = FACTORY_TRANSITION_FALL_FIRST;
        engine->playback_entry_blocks = 0u;
    } else {
        engine->playback_mode_switch_blocks = 0u;
    }
    engine->state = next;
    if (changed != NULL) {
        *changed = previous != next;
    }
    return true;
}

gp100_looper_position_t gp100_looper_sounding_position(const gp100_looper_engine_t *engine)
{
    return engine->clear_blocks != 0u ? engine->clear_tail_position : engine->position;
}

/* A subdivision may start partway through the retained quarter. Rotate
 * indices instead of copying up to several seconds of audio in the ISR. */
static size_t storage_index(const gp100_looper_engine_t *engine, size_t index)
{
    index += engine->loop_start;
    if (index >= engine->storage_capacity_samples)
        index -= engine->storage_capacity_samples;
    return index;
}

static bool append_recording_sample(
    gp100_looper_engine_t *engine,
    int32_t sample)
{
    if (engine->recorded_samples >= engine->storage_capacity_samples) {
        return false;
    }
    engine->storage[storage_index(engine, engine->recorded_samples++)] = sample;
    return true;
}

/* All fades: the gain counts 0 to 256 in a straight line, a word a step, and the curve is level at both ends
 * (smoothstep). The factory's was the square of the line, with a corner at full level and with the first word of each
 * block at the line itself: one sample that stuck out in the middle of the fade. */
static int32_t apply_transition_q8(int32_t sample, size_t gain)
{
    const int32_t g = (int32_t)gain;
    const int32_t gain_q24 = g * g * (3 * (int32_t)GP100_LOOPER_TRANSITION_FRAMES - 2 * g);

    return (int32_t)((int64_t)sample * gain_q24 / (INT32_C(1) << 24));
}

static int32_t apply_recording_entry_fade(int32_t sample, size_t word)
{
    const size_t block_words = GP100_LOOPER_FACTORY_BLOCK_FRAMES * 2u;

    if (word < block_words) {
        return 0;
    }
    word -= block_words;
    if (word >= GP100_LOOPER_TRANSITION_FRAMES) {
        return sample;
    }

    return apply_transition_q8(sample, word);
}

static int32_t apply_falling_block(int32_t sample, size_t word, size_t start_gain)
{
    size_t gain = start_gain > word + 1u ? start_gain - word - 1u : 0u;

    return apply_transition_q8(sample, gain);
}

/* The loop's end has one block to fade out: 1 to 0 over it, level at both ends (smoothstep). The factory's fade
 * stopped at a quarter there, and the loop clicked every time it came round. */
static int32_t apply_ending_block(int32_t sample, size_t frame)
{
    const int32_t left = (int32_t)(GP100_LOOPER_FACTORY_BLOCK_FRAMES - 1u - frame);
    const int32_t gain_q18 = left * left * (3 * (int32_t)GP100_LOOPER_FACTORY_BLOCK_FRAMES - 2 * left);

    return (int32_t)((int64_t)sample * gain_q18 / (INT32_C(1) << 18));
}

static int32_t apply_block_transition(int32_t sample, size_t word, uint8_t blocks)
{
    const size_t block_words = GP100_LOOPER_FACTORY_BLOCK_FRAMES * 2u;

    if (blocks == FACTORY_TRANSITION_INACTIVE) {
        return sample;
    }
    if (blocks > FACTORY_TRANSITION_SILENT) {
        size_t start_gain = (size_t)(blocks - FACTORY_TRANSITION_SILENT) * block_words;

        return apply_falling_block(sample, word, start_gain);
    }
    return apply_recording_entry_fade(
        sample, (size_t)(FACTORY_TRANSITION_SILENT - blocks) * block_words + word);
}

static void record_falling_block(
    gp100_looper_engine_t *engine, const int32_t *interleaved_stereo)
{
    size_t channels = engine->position == GP100_LOOPER_PRE_EFFECTS ? 1u : 2u;
    size_t tail_samples = GP100_LOOPER_FACTORY_BLOCK_FRAMES * channels;
    int32_t *output = engine->storage + engine->recorded_samples -
                      engine->beat_extension_samples - tail_samples;
    size_t frame;

    for (frame = 0u; frame < GP100_LOOPER_FACTORY_BLOCK_FRAMES; ++frame) {
        size_t channel;

        for (channel = 0u; channel < channels; ++channel) {
            size_t word = frame * 2u + channel;
            int32_t sample =
                scale_sample(interleaved_stereo[word], engine->record_level);

            *output++ = apply_ending_block(sample, frame);
        }
    }
}

static int32_t next_playback_sample(
    gp100_looper_engine_t *engine,
    bool factory_block,
    bool *wrapped)
{
    int32_t sample;

    if (engine->recorded_samples == 0u) {
        return 0;
    }
    if (engine->playback_position >= engine->recorded_samples) {
        engine->playback_position = 0u;
        *wrapped = true;
    }
    sample = engine->storage[storage_index(engine, engine->playback_position++)];
    if (engine->playback_position >= engine->recorded_samples) {
        if (!factory_block) {
            engine->playback_position = 0u;
        }
        *wrapped = true;
    }
    return sample;
}

static void slew_playback_gain(
    gp100_looper_engine_t *engine, size_t frames)
{
    uint16_t current = engine->playback_gain_q8;
    uint16_t target = engine->playback_gain_target_q8;

    if (current < target) {
        size_t distance = (size_t)target - current;
        engine->playback_gain_q8 = frames < distance
            ? (uint16_t)(current + frames) : target;
    } else if (current > target) {
        size_t distance = (size_t)current - target;
        engine->playback_gain_q8 = frames < distance
            ? (uint16_t)(current - frames) : target;
    }
}

static void apply_factory_wet_transition(
    gp100_looper_engine_t *engine,
    size_t frame,
    bool switch_fall,
    int32_t *left,
    int32_t *right)
{
    size_t gain = engine->playback_gain_q8;

    if (switch_fall) {
        /* From where the gain is: a loop that is still fading in must not jump to full level first. */
        *left = apply_falling_block(*left, frame * 2u, gain);
        *right = apply_falling_block(*right, frame * 2u + 1u, gain);
    } else if (engine->fade_out_active) {
        size_t elapsed = frame * 2u;

        if (elapsed >= gain) {
            *left = 0;
            *right = 0;
            return;
        }
        gain -= elapsed + 1u;
        *left = apply_transition_q8(*left, gain);
        *right = apply_transition_q8(*right, gain == 0u ? 0u : gain - 1u);
    } else if (gain < engine->playback_gain_target_q8) {
        *left = apply_transition_q8(*left, gain);
        *right = apply_transition_q8(*right, gain + 1u);
        slew_playback_gain(engine, 2u);
    } else if (gain == 0u) {
        *left = 0;
        *right = 0;
    }
}

static void finish_playback_fade_out(gp100_looper_engine_t *engine)
{
    engine->playback_gain_q8 = 0u;
    engine->fade_out_active = false;
    engine->playback_position = 0u;
    engine->seam_frames_remaining = 0u;
}

/* The block after a switch. The read head waits, as in the factory's looper; what the loop plays next goes on fading
 * from where apply_factory_wet_transition left it, and so does the end of an overdub on its way into the loop. The
 * factory put the live input here instead: a jump in the sound at every press of a footswitch, and in the dub too. */
static void mix_switch_settle_block(gp100_looper_engine_t *engine, int32_t *interleaved_stereo, bool dubbing)
{
    const size_t channels = engine->position == GP100_LOOPER_PRE_EFFECTS ? 1u : 2u;
    const size_t half_gain = GP100_LOOPER_TRANSITION_FRAMES / 2u;
    const size_t gain = engine->playback_gain_q8 > half_gain ? engine->playback_gain_q8 - half_gain : 0u;
    size_t place = engine->playback_position;

    for (size_t frame = 0u; frame < GP100_LOOPER_FACTORY_BLOCK_FRAMES && place < engine->recorded_samples; ++frame) {
        int32_t loop = 0;

        for (size_t side = 0u; side < 2u; ++side) {
            const size_t word = frame * 2u + side;
            const int32_t input = interleaved_stereo[word];

            if (side < channels) {
                int32_t *stored = &engine->storage[storage_index(engine, place++)];

                loop = *stored;
                if (dubbing) {
                    *stored = overdub_add(loop, apply_falling_block(
                        scale_sample(input, engine->record_level), word, half_gain));
                }
            }
            interleaved_stereo[word] = saturating_add(
                input, scale_sample(apply_falling_block(loop, word, gain), engine->playback_level));
        }
    }
}

/* What is left to hear of a loop that was cleared: its next two blocks, fading. */
static void mix_clear_tail(
    gp100_looper_engine_t *engine,
    int32_t *interleaved_stereo)
{
    const size_t block_words = GP100_LOOPER_FACTORY_BLOCK_FRAMES * 2u;
    const size_t channels = engine->clear_tail_position == GP100_LOOPER_PRE_EFFECTS ? 1u : 2u;
    const size_t first = (CLEAR_EXIT_BLOCKS - (size_t)engine->clear_blocks) * GP100_LOOPER_FACTORY_BLOCK_FRAMES;
    const size_t played = first * 2u;
    const size_t gain = engine->clear_tail_gain > played ? engine->clear_tail_gain - played : 0u;
    size_t word;

    for (word = 0u; word < block_words && first + word / 2u < engine->clear_tail_frames; ++word) {
        size_t place = engine->clear_tail_start + (first + word / 2u) * channels + word % 2u * (channels - 1u);

        if (place >= engine->clear_tail_length) {
            place -= engine->clear_tail_length;
        }
        place += engine->clear_tail_base;
        if (place >= engine->storage_capacity_samples) {
            place -= engine->storage_capacity_samples;
        }
        interleaved_stereo[word] = saturating_add(interleaved_stereo[word], scale_sample(
            apply_falling_block(engine->storage[place], word, gain), engine->playback_level));
    }
}

static int32_t bridge_seam(int32_t from, int32_t current, uint16_t remaining)
{
    uint32_t current_weight = GP100_LOOPER_SEAM_FRAMES - remaining;

    return (int32_t)(((int64_t)from * remaining +
                      (int64_t)current * current_weight) /
                     GP100_LOOPER_SEAM_FRAMES);
}

static void finish_factory_playback_block(
    gp100_looper_engine_t *engine,
    uint8_t input_transition_blocks,
    bool stays_within_recording,
    bool *wrapped)
{
    size_t channels = engine->position == GP100_LOOPER_PRE_EFFECTS ? 1u : 2u;
    size_t remaining = engine->recorded_samples - engine->playback_position;
    size_t lookahead = WRAP_LOOKAHEAD_BLOCKS *
                      GP100_LOOPER_FACTORY_BLOCK_FRAMES * channels;

    if (engine->wrap_transition_blocks != 0u) {
        --engine->wrap_transition_blocks;
    }
    if (input_transition_blocks <= FACTORY_TRANSITION_RISE_LAST &&
        stays_within_recording && remaining <= lookahead) {
        /* The helper arms the next input fade before testing an exact end.
         * In that case the read head reaches zero on the following callback. */
        engine->wrap_transition_blocks = FACTORY_TRANSITION_FALL_FIRST;
        *wrapped = false;
    } else if (*wrapped) {
        engine->playback_position = 0u;
    }
}

static int32_t *undo_place(const gp100_looper_engine_t *engine, size_t index)
{
    return &engine->storage[storage_index(engine, index)];
}

/* Before the blocks at the playback position are heard or written: trade the marked ones with their copies, and keep a
 * copy of those that an overdub writes into for the first time. */
static void prepare_undo_blocks(gp100_looper_engine_t *engine, size_t start, size_t count, bool dubbing)
{
    const size_t length = engine->recorded_samples;
    const size_t last = (start + count - 1u) / GP100_LOOPER_UNDO_BLOCK_WORDS;

    for (size_t block = start / GP100_LOOPER_UNDO_BLOCK_WORDS; block <= last; ++block) {
        const uint32_t bit = UINT32_C(1) << (block % 32u);
        const bool swap = (engine->undo_swap[block / 32u] & bit) != 0u;
        const bool save = dubbing && (engine->undo_saved[block / 32u] & bit) == 0u;
        const size_t from = block * GP100_LOOPER_UNDO_BLOCK_WORDS;
        const size_t to = from + GP100_LOOPER_UNDO_BLOCK_WORDS < length ? from + GP100_LOOPER_UNDO_BLOCK_WORDS : length;

        if (!swap && !save) {
            continue;
        }
        for (size_t i = from; i < to; ++i) {
            int32_t *sample = undo_place(engine, i);
            int32_t *copy = undo_place(engine, length + i);
            const int32_t now = *sample;

            if (swap) {
                *sample = *copy;
            }
            *copy = save ? *sample : now;
        }
        engine->undo_swap[block / 32u] &= ~bit;
        if (save) {
            engine->undo_saved[block / 32u] |= bit;
        }
    }
}

/* Returns whether the block that follows fades from `undo_fade` to the loop. */
static bool prepare_undo(gp100_looper_engine_t *engine, size_t frame_count, gp100_looper_state_t playback_state, bool switching)
{
    const size_t length = engine->recorded_samples;
    const size_t channels = engine->position == GP100_LOOPER_PRE_EFFECTS ? 1u : 2u;
    const bool dubbing = playback_state == GP100_LOOPER_OVERDUBBING || engine->dub_gain != 0u;
    const bool heard = state_is_audible(playback_state) || engine->fade_out_active;
    const size_t start = engine->playback_position < length ? engine->playback_position : 0u;
    size_t count = frame_count * channels;
    bool fade = false;

    if (engine->undo_saved == NULL || length == 0u || length > engine->storage_capacity_samples / 2u ||
        engine->state == GP100_LOOPER_RECORDING || frame_count > GP100_LOOPER_FACTORY_BLOCK_FRAMES) {
        return false;
    }
    count = count < length ? count : length;
    if (dubbing && !engine->undo_dubbing) {
        memset(engine->undo_saved, 0, GP100_LOOPER_UNDO_MAP_WORDS * sizeof(uint32_t));
        engine->undo_ready = true;
        engine->undo_done = false;
        engine->undo_requested = false;
    }
    engine->undo_dubbing = dubbing;
    if (engine->undo_requested && !dubbing && !switching && !engine->fade_out_active) {
        engine->undo_requested = false;
        engine->undo_done = !engine->undo_done;
        if (heard) {
            fade = true;
            for (size_t i = 0u; i < frame_count * channels; ++i) {
                engine->undo_fade[i] = *undo_place(engine, (start + i) % length);
            }
        }
        for (size_t i = 0u; i < GP100_LOOPER_UNDO_MAP_WORDS; ++i) {
            engine->undo_swap[i] ^= engine->undo_saved[i];
        }
    }
    if (heard && engine->undo_ready) {
        const size_t first = count < length - start ? count : length - start;

        prepare_undo_blocks(engine, start, first, dubbing);
        if (first < count) {
            prepare_undo_blocks(engine, 0u, count - first, dubbing);
        }
    }
    return fade;
}

static void save_mono_overdub_block(gp100_looper_engine_t *engine)
{
    size_t saved = engine->mono_overdub_backup_samples;
    size_t start = engine->playback_position;
    size_t count;
    int32_t *backup;

    if (engine->mono_overdub_backup == NULL ||
        engine->position != GP100_LOOPER_PRE_EFFECTS ||
        saved >= GP100_LOOPER_MONO_BACKUP_SAMPLES ||
        start > engine->recorded_samples || engine->recorded_samples == 0u) {
        return;
    }
    if (saved == 0u) {
        engine->mono_overdub_backup_start = start;
    }
    count = engine->recorded_samples - start;
    if (count > GP100_LOOPER_FACTORY_BLOCK_FRAMES) {
        count = GP100_LOOPER_FACTORY_BLOCK_FRAMES;
    }
    backup = engine->mono_overdub_backup + saved;
    memcpy(backup, engine->storage + start, count * sizeof(*backup));
    /* The firmware reserves a whole callback even at a partial tail. */
    memset(backup + count, 0,
           (GP100_LOOPER_FACTORY_BLOCK_FRAMES - count) * sizeof(*backup));
    engine->mono_overdub_backup_samples = saved + GP100_LOOPER_FACTORY_BLOCK_FRAMES;
}

/* STOP soon after an overdub began drops it, as in the factory's looper. */
static bool mono_overdub_is_dropped(const gp100_looper_engine_t *engine)
{
    return engine->state == GP100_LOOPER_STOPPED && engine->mono_overdub_backup_samples != 0u &&
           engine->mono_overdub_backup_samples < GP100_LOOPER_MONO_BACKUP_SAMPLES;
}

static void finish_mono_overdub(gp100_looper_engine_t *engine)
{
    size_t count = engine->mono_overdub_backup_samples;
    size_t start = engine->mono_overdub_backup_start;
    size_t length = engine->recorded_samples;

    if (mono_overdub_is_dropped(engine) && start <= length) {
        size_t tail = length - start;
        size_t first = count < tail ? count : tail;
        size_t restart = tail + 1u;
        size_t end = count < length ? count : length;

        memcpy(engine->storage + start, engine->mono_overdub_backup,
               first * sizeof(*engine->storage));
        /* At the boundary the factory resets the destination base and keeps
         * incrementing its backup index. Only restore playable samples. */
        if (restart < end) {
            memcpy(engine->storage + restart, engine->mono_overdub_backup + restart,
                   (end - restart) * sizeof(*engine->storage));
        }
    }
    engine->mono_overdub_backup_samples = 0u;
}

/* 0 to 1 and back over GP100_LOOPER_SEAM_FRAMES, level at both ends (smoothstep). */
static int32_t apply_dub_gain(int32_t sample, uint8_t position)
{
    const int32_t x = position;
    const int32_t gain_q21 = x * x * (3 * (int32_t)GP100_LOOPER_SEAM_FRAMES - 2 * x);

    return (int32_t)((int64_t)sample * gain_q21 / (INT32_C(1) << 21));
}

static bool process_frames(
    gp100_looper_engine_t *engine,
    int32_t *interleaved_stereo,
    size_t frame_count,
    bool factory_block,
    gp100_looper_process_result_t *result)
{
    size_t frame;
    gp100_looper_state_t playback_state;
    uint8_t switch_blocks = 0u;
    uint8_t record_transition_blocks;
    bool mute_playback;
    bool past_recording;
    bool undo_fades;
    bool dub_moves;
    uint8_t record_from;
    uint8_t playback_from;

    if (engine == NULL || interleaved_stereo == NULL || result == NULL ||
        engine->storage == NULL || !position_is_valid(engine->position) ||
        frame_count > SIZE_MAX / 2u) {
        return false;
    }
    memset(result, 0, sizeof(*result));
    record_from = engine->record_level;
    playback_from = engine->playback_level;
    engine->record_level = slew_level(
        engine->record_level, engine->record_level_target);
    engine->playback_level = slew_level(
        engine->playback_level, engine->playback_level_target);
    engine->last_callback_was_factory_block = factory_block;

    if (factory_block && engine->clear_blocks != 0u) {
        mix_clear_tail(engine, interleaved_stereo);
        --engine->clear_blocks;
        result->frames_processed = frame_count;
        return true;
    }
    engine->clear_blocks = 0u;

    if (engine->state == GP100_LOOPER_RECORDING) {
        engine->recording_from_factory_blocks = factory_block;
    }
    if (factory_block && engine->state == GP100_LOOPER_RECORDING &&
        engine->recording_preroll_blocks != 0u) {
        --engine->recording_preroll_blocks;
        result->frames_processed = frame_count;
        return true;
    }
    if (factory_block && engine->recording_exit_blocks != 0u) {
        if (engine->recording_exit_blocks == RECORDING_EXIT_BLOCKS) {
            record_falling_block(engine, interleaved_stereo);
        }
        --engine->recording_exit_blocks;
        result->frames_processed = frame_count;
        return true;
    }
    if (!factory_block) {
        engine->recording_exit_blocks = 0u;
        engine->playback_entry_blocks = 0u;
        engine->wrap_transition_blocks = 0u;
        engine->playback_mode_switch_blocks = 0u;
        engine->mono_overdub_backup_samples = 0u;
    } else {
        engine->seam_frames_remaining = 0u;
        switch_blocks = engine->playback_mode_switch_blocks;
        if (switch_blocks != 0u) {
            --engine->playback_mode_switch_blocks;
        }
    }
    if (switch_blocks == FACTORY_TRANSITION_FALL_LAST) {
        /* The block that fades is written and heard like any other: the undo has to know. */
        (void)prepare_undo(engine, frame_count, engine->playback_mode_before_switch, true);
        mix_switch_settle_block(engine, interleaved_stereo,
                                engine->playback_mode_before_switch == GP100_LOOPER_OVERDUBBING &&
                                    !mono_overdub_is_dropped(engine));
        if (engine->playback_mode_before_switch == GP100_LOOPER_OVERDUBBING) {
            finish_mono_overdub(engine);
        }
        if (state_is_audible(engine->state)) {
            begin_playback_gain(engine);
            engine->playback_entry_blocks = 1u;
        } else {
            finish_playback_fade_out(engine);
            engine->playback_mode_switch_blocks = 0u;
        }
        result->frames_processed = frame_count;
        return true;
    }
    if (engine->playback_entry_blocks > 1u) {
        --engine->playback_entry_blocks;
        result->frames_processed = frame_count;
        return true;
    }
    /* The final entry callback consumes the first wet block while muted.
     * The two-block Q8 rise starts on the next callback. */
    mute_playback = engine->playback_entry_blocks == 1u;
    engine->playback_entry_blocks = 0u;
    playback_state = switch_blocks == FACTORY_TRANSITION_FALL_FIRST
        ? engine->playback_mode_before_switch : engine->state;
    if (factory_block && mute_playback && switch_blocks == 0u) {
        engine->wrap_transition_blocks = FACTORY_TRANSITION_SILENT;
    }
    record_transition_blocks = switch_blocks != 0u
        ? switch_blocks : engine->wrap_transition_blocks;
    past_recording = factory_block && engine->recorded_samples != 0u &&
                     engine->playback_position == engine->recorded_samples &&
                     (state_is_audible(playback_state) || engine->fade_out_active);
    /* A synced loop does not pause for an overdub, so there the overdub itself fades in and out. */
    dub_moves = !factory_block && engine->synced_loop &&
                engine->dub_gain != (playback_state == GP100_LOOPER_OVERDUBBING ? GP100_LOOPER_SEAM_FRAMES : 0u);
    undo_fades = prepare_undo(engine, frame_count, playback_state, switch_blocks != 0u);
    if (factory_block && playback_state == GP100_LOOPER_OVERDUBBING) {
        save_mono_overdub_block(engine);
    }

    for (frame = 0u; !past_recording && frame < frame_count; ++frame) {
        int32_t input_left = interleaved_stereo[frame * 2u];
        int32_t input_right = interleaved_stereo[frame * 2u + 1u];

        if (engine->state == GP100_LOOPER_RECORDING) {
            bool mono = engine->position == GP100_LOOPER_PRE_EFFECTS;
            int32_t record_left = scale_moving(input_left, record_from, engine->record_level, frame, frame_count);
            int32_t record_right = scale_moving(input_right, record_from, engine->record_level, frame, frame_count);
            bool stored;

            if (factory_block) {
                size_t word = mono ? engine->recorded_samples * 2u
                                   : engine->recorded_samples;
                record_left = apply_recording_entry_fade(record_left, word);
                record_right = apply_recording_entry_fade(record_right, word + 1u);
            }
            if (mono) {
                stored = append_recording_sample(engine, record_left);
            } else {
                stored = engine->recorded_samples + 1u <
                             engine->storage_capacity_samples &&
                         append_recording_sample(engine, record_left) &&
                         append_recording_sample(engine, record_right);
            }
            if (!stored) {
                engine->state = engine->recorded_samples == 0u
                    ? GP100_LOOPER_IDLE
                    : GP100_LOOPER_PLAYING;
                playback_state = engine->state;
                engine->playback_position = 0u;
                if (engine->state == GP100_LOOPER_PLAYING) {
                    begin_playback_gain(engine);
                }
                result->capacity_reached = true;
                result->state_changed = true;
                continue;
            }
        }

        if (state_is_audible(playback_state) || engine->fade_out_active) {
            int32_t loop_left;
            int32_t loop_right;
            size_t stored_left_position;
            size_t stored_right_position;
            bool wrapped = false;
            size_t channels = engine->position ==
                    GP100_LOOPER_PRE_EFFECTS ? 1u : 2u;
            size_t recorded_frames = engine->recorded_samples / channels;

            if (engine->playback_position >= engine->recorded_samples) {
                engine->playback_position = 0u;
            }
            stored_left_position = engine->playback_position;
            loop_left = next_playback_sample(engine, factory_block, &wrapped);
            if (engine->position == GP100_LOOPER_PRE_EFFECTS) {
                loop_right = loop_left;
                stored_right_position = stored_left_position;
            } else {
                stored_right_position = engine->playback_position;
                loop_right = next_playback_sample(
                    engine, factory_block, &wrapped);
            }

            if (undo_fades) {
                const int32_t *before = &engine->undo_fade[frame * channels];

                loop_left = before[0] + (int32_t)(((int64_t)loop_left - before[0]) * (int64_t)frame / (int64_t)frame_count);
                loop_right = before[channels - 1u] +
                             (int32_t)(((int64_t)loop_right - before[channels - 1u]) * (int64_t)frame / (int64_t)frame_count);
            }
            if (playback_state == GP100_LOOPER_OVERDUBBING || dub_moves) {
                int32_t record_left = scale_moving(
                    input_left, record_from, engine->record_level, frame, frame_count);
                int32_t record_right = scale_moving(
                    input_right, record_from, engine->record_level, frame, frame_count);

                if (dub_moves) {
                    engine->dub_gain = playback_state == GP100_LOOPER_OVERDUBBING
                        ? (uint8_t)(engine->dub_gain + (engine->dub_gain < GP100_LOOPER_SEAM_FRAMES))
                        : (uint8_t)(engine->dub_gain - (engine->dub_gain != 0u));
                    record_left = apply_dub_gain(record_left, engine->dub_gain);
                    record_right = apply_dub_gain(record_right, engine->dub_gain);
                }
                if (factory_block) {
                    record_left = apply_block_transition(
                        record_left, frame * 2u, record_transition_blocks);
                    record_right = apply_block_transition(
                        record_right, frame * 2u + 1u, record_transition_blocks);
                }
                engine->storage[storage_index(engine, stored_left_position)] =
                    overdub_add(loop_left, record_left);
                if (engine->position == GP100_LOOPER_POST_EFFECTS) {
                    engine->storage[storage_index(engine, stored_right_position)] =
                        overdub_add(loop_right, record_right);
                }
            }

            if (!factory_block && engine->seam_frames_remaining != 0u) {
                loop_left = bridge_seam(
                    engine->seam_from_left, loop_left,
                    engine->seam_frames_remaining);
                loop_right = bridge_seam(
                    engine->seam_from_right, loop_right,
                    engine->seam_frames_remaining);
                --engine->seam_frames_remaining;
                result->seam_smoothed = true;
            }
            if (wrapped) {
                result->loop_wrapped = true;
                if (!factory_block &&
                    recorded_frames > GP100_LOOPER_SEAM_FRAMES * 2u) {
                    engine->seam_from_left = loop_left;
                    engine->seam_from_right = loop_right;
                    engine->seam_frames_remaining =
                        GP100_LOOPER_SEAM_FRAMES;
                }
            }

            if (mute_playback) {
                loop_left = 0;
                loop_right = 0;
            } else if (factory_block) {
                apply_factory_wet_transition(
                    engine, frame, switch_blocks == FACTORY_TRANSITION_FALL_FIRST,
                    &loop_left, &loop_right);
                loop_left = scale_moving(loop_left, playback_from, engine->playback_level, frame, frame_count);
                loop_right = scale_moving(loop_right, playback_from, engine->playback_level, frame, frame_count);
            } else {
                slew_playback_gain(engine, 1u);
                loop_left = apply_transition_q8(
                    scale_moving(loop_left, playback_from, engine->playback_level, frame, frame_count),
                    engine->playback_gain_q8);
                loop_right = apply_transition_q8(
                    scale_moving(loop_right, playback_from, engine->playback_level, frame, frame_count),
                    engine->playback_gain_q8);
            }
            interleaved_stereo[frame * 2u] = saturating_add(
                input_left, loop_left);
            interleaved_stereo[frame * 2u + 1u] = saturating_add(
                input_right, loop_right);
            if (!factory_block && engine->fade_out_active &&
                engine->playback_gain_q8 == 0u) {
                finish_playback_fade_out(engine);
            }
            if (wrapped && factory_block) {
                /* The remaining frames already contain the live signal. */
                if (!mute_playback && !engine->fade_out_active &&
                    switch_blocks != FACTORY_TRANSITION_FALL_FIRST) {
                    slew_playback_gain(engine, (frame_count - frame - 1u) * 2u);
                }
                break;
            }
        }
    }
    if (past_recording) {
        result->loop_wrapped = true;
        if (!mute_playback && !engine->fade_out_active &&
            switch_blocks != FACTORY_TRANSITION_FALL_FIRST) {
            slew_playback_gain(engine, frame_count * 2u);
        }
    }
    if (factory_block && engine->recorded_samples != 0u &&
        (state_is_audible(playback_state) || engine->fade_out_active)) {
        bool stays_within_recording = !past_recording &&
            (!result->loop_wrapped || frame + 1u == frame_count);

        finish_factory_playback_block(engine, record_transition_blocks,
                                      stays_within_recording, &result->loop_wrapped);
    }
    if (factory_block && engine->fade_out_active && switch_blocks == 0u) {
        finish_playback_fade_out(engine);
    }
    if (factory_block && engine->state == GP100_LOOPER_RECORDING &&
        engine->storage_capacity_samples == GP100_LOOPER_FACTORY_STORAGE_SAMPLES) {
        size_t channels = engine->position == GP100_LOOPER_PRE_EFFECTS ? 1u : 2u;
        size_t headroom = RECORDING_CAPACITY_HEADROOM_BLOCKS * frame_count * channels;

        if (engine->recorded_samples >= engine->storage_capacity_samples - headroom) {
            /* The factory stops on a block boundary with space for the final fade. */
            reserve_recording_tail(engine);
            engine->recording_from_factory_blocks = false;
            engine->state = GP100_LOOPER_PLAYING;
            engine->playback_position = 0u;
            engine->playback_entry_blocks = 1u;
            begin_playback_gain(engine);
            result->capacity_reached = true;
            result->state_changed = true;
        }
    }
    result->frames_processed = frame_count;
    return true;
}

bool gp100_looper_process(
    gp100_looper_engine_t *engine,
    int32_t *interleaved_stereo,
    size_t frame_count,
    gp100_looper_process_result_t *result)
{
    return process_frames(engine, interleaved_stereo, frame_count, false, result);
}

bool gp100_looper_process_factory_block(
    gp100_looper_engine_t *engine,
    int32_t interleaved_stereo[GP100_LOOPER_FACTORY_BLOCK_FRAMES * 2u],
    gp100_looper_process_result_t *result)
{
    if (engine && engine->dub_at_end && engine->state == GP100_LOOPER_PLAYING &&
        !engine->end_samples && engine->recording_exit_blocks == 0u &&
        engine->playback_entry_blocks == 0u) {
        /* After rec: Overdub, once the first take's ending fade is done (clears the flag). */
        (void)gp100_looper_handle_event(engine, GP100_LOOPER_RECORD_OR_OVERDUB, NULL);
    }
    if (engine && interleaved_stereo && result && engine->count_in_wait &&
        engine->state == GP100_LOOPER_RECORDING) {
        /* Recording starts when the count-in ends; until then the signal passes untouched. */
        memset(result, 0, sizeof(*result));
        result->frames_processed = GP100_LOOPER_FACTORY_BLOCK_FRAMES;
        return true;
    }
    if (engine && interleaved_stereo && result && !engine->clear_blocks) {
        if (engine->state == GP100_LOOPER_IDLE && engine->drum_bpm) {
            /* Retain the current quarter so changing grid mid-beat works. */
            size_t stride = engine->position == GP100_LOOPER_PRE_EFFECTS ? 2u : 1u;
            for (size_t i = 0; i < GP100_LOOPER_FACTORY_BLOCK_FRAMES * 2u &&
                 engine->history_samples < engine->storage_capacity_samples; i += stride) {
                engine->storage[engine->history_samples++] =
                    scale_sample(interleaved_stereo[i], engine->record_level);
            }
        }
        if (engine->synced_loop) {
            if (engine->waiting_for_grid) {
                memset(result, 0, sizeof(*result));
                result->frames_processed = GP100_LOOPER_FACTORY_BLOCK_FRAMES;
                return true;
            }
            /* Continuous playback wraps mid-block without inserting silence. */
            if (!process_frames(engine, interleaved_stereo,
                                GP100_LOOPER_FACTORY_BLOCK_FRAMES, false, result))
                return false;
            if (engine->end_samples && engine->recorded_samples >= engine->end_samples) {
                finish_synced_loop(engine);
                result->state_changed = true;
            }
            return true;
        }
    }
    return process_frames(
        engine, interleaved_stereo, GP100_LOOPER_FACTORY_BLOCK_FRAMES,
        true, result);
}

double gp100_looper_capacity_seconds(
    const gp100_looper_engine_t *engine,
    uint32_t sample_rate_hz)
{
    size_t channels;

    if (engine == NULL || sample_rate_hz == 0u ||
        !position_is_valid(engine->position)) {
        return 0.0;
    }
    channels = engine->position == GP100_LOOPER_PRE_EFFECTS ? 1u : 2u;
    return (double)engine->storage_capacity_samples /
           ((double)sample_rate_hz * (double)channels);
}
