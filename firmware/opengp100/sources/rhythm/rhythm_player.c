#include "rhythm_player.h"

#include <string.h>

#define RHYTHM_EVENT_TRIGGER_FIRST UINT16_C(0x8000)
#define RHYTHM_EVENT_TRIGGER_LAST UINT16_C(0xefff)
#define RHYTHM_EVENT_RESTART UINT16_C(0xffff)
#define RHYTHM_TRIGGER_VALUE_MASK UINT16_C(0x7fff)
#define RHYTHM_TRIGGER_GAIN_MASK UINT16_C(0x007f)
/* Our own control events (inside the factory's 0xf000..0xfffe control range). */
#define RHYTHM_EVENT_COUNT_IN_BEAT UINT16_C(0xf0b0)   /* + beat number 1..9 */
#define RHYTHM_EVENT_COUNT_IN_END UINT16_C(0xf0c0)
/* Sample slots (0-based): metronome accent and tick. 11 = ride bell (no factory
 * pattern uses it), 6 = closed hi-hat. 2 is the factory metronome accent. */
#define RHYTHM_SLOT_FACTORY_ACCENT 2u
#define RHYTHM_SLOT_ACCENT 11u
#define RHYTHM_SLOT_TICK 6u
#define RHYTHM_SLOT_KICK 1u
#define RHYTHM_ACCENT_GAIN 110u
#define RHYTHM_TICK_GAIN 100u
#define RHYTHM_TRIGGER(slot, gain) ((uint16_t)(RHYTHM_EVENT_TRIGGER_FIRST | ((slot) << 8) | (gain)))

static void stop_clock(gp100_rhythm_player_t *player)
{
    if (player->clock.stop != NULL) {
        player->clock.stop(player->clock.context);
    }
}

static void reset_sequencer(gp100_rhythm_player_t *player)
{
    player->event_index = 0u;
    player->delay_ticks = 0u;
    player->surplus_ticks = 0u;
    player->quarter_tick = 0u;
    player->pattern_position = 0u;
    player->count_in_beat = 0u;
}

static uint32_t measure_pattern(const uint16_t *events)
{
    uint32_t ticks = 0u;

    for (size_t i = 0u; i < GP100_RHYTHM_PATTERN_EVENTS; ++i) {
        if (events[i] < RHYTHM_EVENT_TRIGGER_FIRST) {
            ticks += events[i];
        } else if (events[i] == RHYTHM_EVENT_RESTART) {
            break;
        }
    }
    return ticks;
}

static void load_pattern(gp100_rhythm_player_t *player)
{
    memcpy(player->pattern, player->patterns[player->current_pattern].events,
           sizeof(player->pattern));
    player->pattern_ticks = measure_pattern(player->pattern);
    player->pattern_is_count_in = false;
}

/* Factory patterns carry no time signature. Worked out from their length and
 * where kick and snare fall (and the metronome names); everything else is 4/4. */
const uint8_t gp100_rhythm_factory_meters[100] = {
    [0] = GP100_RHYTHM_METER(3, false),   /* D&B: repeats every 3 quarters */
    [19] = GP100_RHYTHM_METER(3, false),  /* SF3/4 */
    [20] = GP100_RHYTHM_METER(5, false),  /* Rock5/4 */
    [67] = GP100_RHYTHM_METER(3, false),  /* Mazurka */
    [71] = GP100_RHYTHM_METER(6, true),   /* March 2: 6/8 */
    [72] = GP100_RHYTHM_METER(3, false),  /* Musette */
    [78] = GP100_RHYTHM_METER(3, false),  /* Waltz */
    [91] = GP100_RHYTHM_METER(2, false),  /* metronome 2/4 */
    [92] = GP100_RHYTHM_METER(3, false),
    [94] = GP100_RHYTHM_METER(5, false),
    [95] = GP100_RHYTHM_METER(6, false),
    [96] = GP100_RHYTHM_METER(7, false),
    [97] = GP100_RHYTHM_METER(6, true),   /* 6/8 */
    [98] = GP100_RHYTHM_METER(7, true),
    [99] = GP100_RHYTHM_METER(9, true),
};

/* The slot of a count-in click: the chosen sound, unless the kit leaves it empty. */
static uint16_t click_slot(const gp100_rhythm_player_t *player, uint8_t chosen, uint16_t usual)
{
    return chosen != 0u && chosen <= player->sample_count && chosen <= 16u &&
           (player->silent_samples >> (chosen - 1u) & 1u) == 0u ? (uint16_t)(chosen - 1u) : usual;
}

void gp100_rhythm_player_set_count_in(gp100_rhythm_player_t *player, uint8_t first, uint8_t other, uint8_t volume)
{
    if (player != NULL) {
        player->click_first = first;
        player->click_other = other;
        player->click_volume = volume;
    }
}

/* One bar of the current pattern: accent on beat 1, then ticks. */
static void load_count_in(gp100_rhythm_player_t *player)
{
    uint8_t meter = 0u;
    size_t n = 0u;

    if (player->meters != NULL && player->current_pattern < player->pattern_count &&
        player->current_pattern < 100u) {
        meter = player->meters[player->current_pattern];
    }
    uint8_t beats = (uint8_t)(meter & ~GP100_RHYTHM_METER_EIGHTHS);
    const uint16_t step = (meter & GP100_RHYTHM_METER_EIGHTHS) != 0u
        ? GP100_RHYTHM_TICKS_PER_QUARTER / 2u : GP100_RHYTHM_TICKS_PER_QUARTER;
    if (beats < 2u || beats > GP100_RHYTHM_COUNT_IN_MAX_BEATS) {
        beats = 4u;
    }
    for (uint16_t beat = 1u; beat <= beats; ++beat) {
        player->pattern[n++] = (uint16_t)(RHYTHM_EVENT_COUNT_IN_BEAT + beat);
        const bool loud = player->loud_count_in;
        if (loud && beat == 1u) {
            player->pattern[n++] = RHYTHM_TRIGGER(RHYTHM_SLOT_KICK, RHYTHM_ACCENT_GAIN);
        }
        player->pattern[n++] = beat == 1u
            ? RHYTHM_TRIGGER(click_slot(player, player->click_first, RHYTHM_SLOT_ACCENT), RHYTHM_ACCENT_GAIN)
            : RHYTHM_TRIGGER(click_slot(player, player->click_other, loud ? RHYTHM_SLOT_ACCENT : RHYTHM_SLOT_TICK),
                             loud ? RHYTHM_ACCENT_GAIN : RHYTHM_TICK_GAIN);
        player->pattern[n++] = step;
    }
    player->pattern[n++] = RHYTHM_EVENT_COUNT_IN_END;
    player->pattern[n] = RHYTHM_EVENT_RESTART;
    player->count_in_beats = beats;
    player->pattern_is_count_in = true;
}

/* The metronome styles play beat 1 on the factory accent slot, which sounds
 * dull; use the ride bell, a bit louder, instead. */
static uint16_t metronome_trigger(const gp100_rhythm_player_t *player, uint16_t trigger)
{
    if (!player->pattern_is_count_in &&
        player->current_pattern >= GP100_RHYTHM_FIRST_METRONOME_STYLE &&
        (trigger >> 8) == RHYTHM_SLOT_FACTORY_ACCENT &&
        RHYTHM_SLOT_ACCENT < player->sample_count) {
        return (uint16_t)((RHYTHM_SLOT_ACCENT << 8) | RHYTHM_ACCENT_GAIN);
    }
    return trigger;
}

void gp100_rhythm_player_request_count_in(gp100_rhythm_player_t *player, uint8_t kind)
{
    if (player != NULL) {
        if (player->enabled && player->pattern_is_count_in) {
            /* Keep the current click phase when drums are toggled. */
            player->count_in_then_pattern = kind == GP100_RHYTHM_COUNT_IN_THEN_PATTERN;
        } else {
            player->count_in_request = kind;
        }
    }
}

static bool assets_are_valid(
    const gp100_rhythm_pattern_t *patterns,
    size_t pattern_count,
    const gp100_rhythm_sample_t *samples,
    size_t sample_count)
{
    size_t index;

    if (patterns == NULL || pattern_count == 0u ||
        pattern_count > UINT16_MAX || samples == NULL ||
        sample_count == 0u || sample_count > UINT8_MAX) {
        return false;
    }
    for (index = 0u; index < pattern_count; ++index) {
        if (patterns[index].events == NULL ||
            patterns[index].event_count !=
                GP100_RHYTHM_PATTERN_EVENTS) {
            return false;
        }
    }
    for (index = 0u; index < sample_count; ++index) {
        if (samples[index].block_count != 0u &&
            samples[index].pcm == NULL) {
            return false;
        }
    }
    return true;
}

bool gp100_rhythm_player_init(
    gp100_rhythm_player_t *player,
    const gp100_rhythm_pattern_t *patterns,
    size_t pattern_count,
    const gp100_rhythm_sample_t *samples,
    size_t sample_count,
    const gp100_rhythm_clock_t *clock)
{
    if (player == NULL ||
        !assets_are_valid(patterns, pattern_count, samples, sample_count)) {
        return false;
    }

    memset(player, 0, sizeof(*player));
    player->patterns = patterns;
    player->pattern_count = pattern_count;
    player->samples = samples;
    player->sample_count = sample_count;
    if (clock != NULL) {
        player->clock = *clock;
    }
    player->current_pattern = UINT16_MAX;
    player->tempo_bpm = UINT16_MAX;
    for (size_t slot = 0u; slot < sample_count && slot < 16u; ++slot) {   /* a real sound ends this at once */
        const size_t length = (size_t)samples[slot].block_count * GP100_RHYTHM_BLOCK_SAMPLES;
        size_t at = 0u;
        while (at < length && samples[slot].pcm[at] == 0) ++at;
        if (at == length) player->silent_samples |= (uint16_t)(1u << slot);
    }
    return true;
}

void gp100_rhythm_player_reset(gp100_rhythm_player_t *player)
{
    const gp100_rhythm_pattern_t *patterns;
    const gp100_rhythm_sample_t *samples;
    size_t pattern_count;
    size_t sample_count;
    gp100_rhythm_clock_t clock;
    const uint8_t *meters;

    if (player == NULL) {
        return;
    }
    meters = player->meters;
    const uint8_t first = player->click_first, other = player->click_other, volume = player->click_volume;
    const uint16_t silent = player->silent_samples;
    patterns = player->patterns;
    pattern_count = player->pattern_count;
    samples = player->samples;
    sample_count = player->sample_count;
    clock = player->clock;
    stop_clock(player);
    memset(player, 0, sizeof(*player));
    player->patterns = patterns;
    player->pattern_count = pattern_count;
    player->samples = samples;
    player->sample_count = sample_count;
    player->clock = clock;
    player->meters = meters;
    player->silent_samples = silent;
    gp100_rhythm_player_set_count_in(player, first, other, volume);
    player->current_pattern = UINT16_MAX;
    player->tempo_bpm = UINT16_MAX;
}

bool gp100_rhythm_player_trigger(
    gp100_rhythm_player_t *player,
    uint16_t trigger)
{
    if (player == NULL) {
        return false;
    }
    if (player->trigger_count == GP100_RHYTHM_TRIGGER_QUEUE_LENGTH) {
        ++player->dropped_triggers;
        return false;
    }
    player->trigger_queue[player->trigger_write] = trigger;
    player->trigger_write = (uint8_t)(
        (player->trigger_write + 1u) %
        GP100_RHYTHM_TRIGGER_QUEUE_LENGTH);
    ++player->trigger_count;
    return true;
}

bool gp100_rhythm_player_advance(
    gp100_rhythm_player_t *player,
    uint32_t elapsed_ticks)
{
    uint32_t available;
    size_t events_examined = 0u;

    if (player == NULL || player->current_pattern == UINT16_MAX) {
        return false;
    }

    available = player->surplus_ticks + elapsed_ticks;
    if (available < player->delay_ticks) {
        player->delay_ticks -= available;
        player->surplus_ticks = 0u;
        return true;
    }
    player->surplus_ticks = available - player->delay_ticks;
    player->delay_ticks = 0u;

    while (events_examined < GP100_RHYTHM_PATTERN_EVENTS) {
        uint16_t event;

        if (player->event_index >= GP100_RHYTHM_PATTERN_EVENTS) {
            player->event_index = 0u;
        }
        event = player->pattern[player->event_index++];
        ++events_examined;

        if (event < RHYTHM_EVENT_TRIGGER_FIRST) {
            player->delay_ticks = event;
            return true;
        }
        if (event <= RHYTHM_EVENT_TRIGGER_LAST) {
            (void)gp100_rhythm_player_trigger(
                player, metronome_trigger(player, event & RHYTHM_TRIGGER_VALUE_MASK));
            continue;
        }
        if (event == RHYTHM_EVENT_RESTART) {
            player->event_index = 0u;
            continue;
        }
        if (player->pattern_is_count_in) {
            if (event > RHYTHM_EVENT_COUNT_IN_BEAT &&
                event <= RHYTHM_EVENT_COUNT_IN_BEAT + GP100_RHYTHM_COUNT_IN_MAX_BEATS) {
                player->count_in_beat = (uint8_t)(event - RHYTHM_EVENT_COUNT_IN_BEAT);
                continue;
            }
            if (event == RHYTHM_EVENT_COUNT_IN_END) {
                player->count_in_beat = 0u;
                player->count_in_done = true;
                if (player->count_in_then_pattern) {
                    /* Seamless: the pattern's beat 1 lands one beat after the last click. */
                    load_pattern(player);
                    player->event_index = 0u;
                    player->pattern_position = 0u;
                    continue;
                }
                player->event_index--;           /* stay here until the caller stops us */
                return true;
            }
        }

        /* Factory values 0xf000..0xfffe end this update without installing a
         * delay. They are retained as a legal pattern-control boundary. */
        return true;
    }

    /* A malformed pattern made a full pass without reaching a delay or
     * control boundary. The shipped loop would not terminate; report it. */
    return false;
}

bool gp100_rhythm_player_update(
    void *context,
    uint16_t pattern_index,
    bool enabled,
    uint16_t tempo_bpm)
{
    gp100_rhythm_player_t *player =
        (gp100_rhythm_player_t *)context;
    uint32_t pending = 0u;

    if (player == NULL || pattern_index >= player->pattern_count ||
        tempo_bpm < GP100_RHYTHM_MIN_TEMPO_BPM ||
        tempo_bpm > GP100_RHYTHM_MAX_TEMPO_BPM) {
        return false;
    }

    if (enabled != player->enabled) {
        if (enabled) {
            if (player->clock.start != NULL &&
                !player->clock.start(player->clock.context)) {
                return false;
            }
            player->enabled = true;
            reset_sequencer(player);
            if (player->current_pattern == UINT16_MAX) {
                /* nothing loaded yet: the pattern change below stops us again */
            } else if (player->count_in_request != GP100_RHYTHM_COUNT_IN_NONE) {
                player->count_in_then_pattern =
                    player->count_in_request == GP100_RHYTHM_COUNT_IN_THEN_PATTERN;
                load_count_in(player);
            } else if (player->pattern_is_count_in) {
                load_pattern(player);
            }
            player->count_in_request = GP100_RHYTHM_COUNT_IN_NONE;
            player->count_in_done = false;
        } else {
            stop_clock(player);
            player->enabled = false;
            reset_sequencer(player);
            if (player->pattern_is_count_in && player->current_pattern != UINT16_MAX) {
                load_pattern(player);
            }
        }
    }

    /* The clicks live in RAM. Select the next style without replacing them. */
    if (player->pattern_is_count_in) {
        player->current_pattern = pattern_index;
    }
    if (pattern_index != player->current_pattern) {
        stop_clock(player);
        player->enabled = false;
        reset_sequencer(player);
        player->current_pattern = pattern_index;
        load_pattern(player);
        player->count_in_request = GP100_RHYTHM_COUNT_IN_NONE;
        player->count_in_done = false;
        return true;
    }

    if (tempo_bpm != player->tempo_bpm) {
        if (player->clock.set_tempo_bpm != NULL &&
            !player->clock.set_tempo_bpm(
                player->clock.context, tempo_bpm)) {
            return false;
        }
        player->tempo_bpm = tempo_bpm;
    }

    if (!player->enabled) {
        return true;
    }
    if (player->clock.drain_pending != NULL) {
        pending = player->clock.drain_pending(player->clock.context);
    }
    player->quarter_tick = (player->quarter_tick + pending) %
                           GP100_RHYTHM_TICKS_PER_QUARTER;
    if (!player->pattern_is_count_in && player->pattern_ticks != 0u) {
        player->pattern_position = (player->pattern_position + pending) % player->pattern_ticks;
    }
    return gp100_rhythm_player_advance(player, pending);
}

static void start_queued_voices(gp100_rhythm_player_t *player)
{
    while (player->trigger_count != 0u) {
        uint16_t trigger = player->trigger_queue[player->trigger_read];
        size_t voice_index;
        size_t sample_index;

        player->trigger_read = (uint8_t)(
            (player->trigger_read + 1u) %
            GP100_RHYTHM_TRIGGER_QUEUE_LENGTH);
        --player->trigger_count;

        /* Zero is the factory queue sentinel. It consumes one entry and ends
         * this drain, leaving later entries for the next render call. */
        if (trigger == 0u) {
            break;
        }
        sample_index = trigger >> 8;
        if (sample_index >= player->sample_count) {
            ++player->dropped_triggers;
            continue;
        }
        for (voice_index = 0u;
             voice_index < GP100_RHYTHM_MAX_VOICES;
             ++voice_index) {
            gp100_rhythm_voice_t *voice =
                &player->voices[voice_index];

            if (voice->blocks_remaining == 0u) {
                voice->trigger = trigger;
                voice->gain = (uint16_t)(trigger & RHYTHM_TRIGGER_GAIN_MASK);
                if (player->pattern_is_count_in && player->click_volume != 0u) {
                    voice->gain = (uint16_t)(voice->gain * player->click_volume / 100u);
                }
                voice->next_block = player->samples[sample_index].pcm;
                voice->blocks_remaining =
                    player->samples[sample_index].block_count;
                break;
            }
        }
        if (voice_index == GP100_RHYTHM_MAX_VOICES) {
            ++player->dropped_triggers;
        }
    }
}

static int32_t clamp_mix(int32_t value)
{
    if (value > GP100_RHYTHM_MIX_LIMIT) {
        return GP100_RHYTHM_MIX_LIMIT;
    }
    if (value < -GP100_RHYTHM_MIX_LIMIT) {
        return -GP100_RHYTHM_MIX_LIMIT;
    }
    return value;
}

bool gp100_rhythm_player_render(
    void *context,
    int32_t *mono_samples,
    size_t sample_count)
{
    gp100_rhythm_player_t *player =
        (gp100_rhythm_player_t *)context;
    size_t sample_index;
    size_t voice_index;

    if (player == NULL || mono_samples == NULL ||
        sample_count != GP100_RHYTHM_BLOCK_SAMPLES) {
        return false;
    }

    start_queued_voices(player);
    for (sample_index = 0u;
         sample_index < GP100_RHYTHM_BLOCK_SAMPLES;
         ++sample_index) {
        int32_t mixed = 0;

        for (voice_index = 0u;
             voice_index < GP100_RHYTHM_MAX_VOICES;
             ++voice_index) {
            const gp100_rhythm_voice_t *voice =
                &player->voices[voice_index];
            int32_t contribution =
                (int32_t)voice->block[sample_index] *
                (int32_t)voice->gain;

            mixed = clamp_mix(mixed + contribution);
        }
        mono_samples[sample_index] = mixed;
    }

    for (voice_index = 0u;
         voice_index < GP100_RHYTHM_MAX_VOICES;
         ++voice_index) {
        gp100_rhythm_voice_t *voice = &player->voices[voice_index];

        if (voice->blocks_remaining == 0u) {
            memset(voice->block, 0, sizeof(voice->block));
        } else {
            memcpy(voice->block, voice->next_block, sizeof(voice->block));
            voice->next_block += GP100_RHYTHM_BLOCK_SAMPLES;
            --voice->blocks_remaining;
        }
    }
    return true;
}

#define FRAME_CLOCK_UNITS_PER_TICK (60u * GP100_RHYTHM_SAMPLE_RATE_HZ)

static bool frame_clock_start(void *context)
{
    gp100_rhythm_frame_clock_t *fc = (gp100_rhythm_frame_clock_t *)context;
    fc->remainder = 0u;
    fc->pending = 0u;
    fc->running = true;
    return true;
}

static void frame_clock_stop(void *context)
{
    ((gp100_rhythm_frame_clock_t *)context)->running = false;
}

static bool frame_clock_set_tempo(void *context, uint16_t tempo_bpm)
{
    if (tempo_bpm < GP100_RHYTHM_MIN_TEMPO_BPM || tempo_bpm > GP100_RHYTHM_MAX_TEMPO_BPM) {
        return false;
    }
    ((gp100_rhythm_frame_clock_t *)context)->tempo_bpm = tempo_bpm;
    return true;
}

/* Like the old timer interrupt count: hand out the ticks of the previous block
 * (none right after start), then count this block's. Exact integer phase. */
static uint32_t frame_clock_drain(void *context)
{
    gp100_rhythm_frame_clock_t *fc = (gp100_rhythm_frame_clock_t *)context;
    uint32_t ticks = fc->pending;

    fc->pending = 0u;
    if (fc->running) {
        fc->remainder += GP100_RHYTHM_BLOCK_SAMPLES * (uint32_t)fc->tempo_bpm *
                         GP100_RHYTHM_TICKS_PER_QUARTER;
        fc->pending = fc->remainder / FRAME_CLOCK_UNITS_PER_TICK;
        fc->remainder %= FRAME_CLOCK_UNITS_PER_TICK;
    }
    return ticks;
}

void gp100_rhythm_frame_clock_bind(gp100_rhythm_frame_clock_t *frame_clock,
                                   gp100_rhythm_clock_t *clock)
{
    if (frame_clock == NULL || clock == NULL) {
        return;
    }
    memset(frame_clock, 0, sizeof(*frame_clock));
    clock->start = frame_clock_start;
    clock->stop = frame_clock_stop;
    clock->set_tempo_bpm = frame_clock_set_tempo;
    clock->drain_pending = frame_clock_drain;
    clock->context = frame_clock;
}

uint32_t gp100_rhythm_player_dropped_triggers(
    const gp100_rhythm_player_t *player)
{
    return player == NULL ? 0u : player->dropped_triggers;
}
