#ifndef GP100_LOOPER_ENGINE_H
#define GP100_LOOPER_ENGINE_H

#include "looper_state.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* 91 seconds of mono audio or 45.5 seconds of interleaved stereo at 44.1 kHz. */
#define GP100_LOOPER_FACTORY_STORAGE_SAMPLES 4013100u
#define GP100_LOOPER_FACTORY_STORAGE_ADDRESS UINT32_C(0x80eab110)
#define GP100_LOOPER_MAX_LEVEL 100u
#define GP100_LOOPER_SAMPLE_LIMIT 8388500
#define GP100_LOOPER_FACTORY_BLOCK_FRAMES 64u
#define GP100_LOOPER_MONO_BACKUP_SAMPLES (340u * GP100_LOOPER_FACTORY_BLOCK_FRAMES)
/* Undo of the last overdub: two bits per block of the longest loop that has room for its copy, and a block for the fade. */
#define GP100_LOOPER_UNDO_BLOCK_WORDS (GP100_LOOPER_FACTORY_BLOCK_FRAMES * 2u)
#define GP100_LOOPER_UNDO_MAP_WORDS (GP100_LOOPER_FACTORY_STORAGE_SAMPLES / 2u / GP100_LOOPER_UNDO_BLOCK_WORDS / 32u + 1u)
#define GP100_LOOPER_UNDO_WORDS (2u * GP100_LOOPER_UNDO_MAP_WORDS + GP100_LOOPER_UNDO_BLOCK_WORDS)
#define GP100_LOOPER_TRANSITION_FRAMES 256u
#define GP100_LOOPER_SEAM_FRAMES 128u

typedef enum gp100_looper_position {
    GP100_LOOPER_POST_EFFECTS = 0,
    GP100_LOOPER_PRE_EFFECTS = 1
} gp100_looper_position_t;

typedef struct gp100_looper_engine {
    int32_t *storage;
    size_t storage_capacity_samples;
    size_t recorded_samples;
    size_t playback_position;
    gp100_looper_position_t position;
    gp100_looper_state_t state;
    uint8_t record_level;
    uint8_t record_level_target;
    uint8_t playback_level;
    uint8_t playback_level_target;
    uint16_t playback_gain_q8;
    uint16_t playback_gain_target_q8;
    bool fade_out_active;
    bool last_callback_was_factory_block;
    bool recording_from_factory_blocks;
    uint8_t recording_preroll_blocks;
    uint8_t recording_exit_blocks;
    uint8_t playback_entry_blocks;
    uint8_t wrap_transition_blocks;
    uint8_t playback_mode_switch_blocks;
    gp100_looper_state_t playback_mode_before_switch;
    /* What a cleared loop still plays for two blocks while it fades. */
    size_t clear_tail_start;
    size_t clear_tail_length;
    size_t clear_tail_base;
    uint16_t clear_tail_gain;
    gp100_looper_position_t clear_tail_position;
    uint8_t clear_tail_frames;
    uint8_t dub_gain;               /* an overdub on a synced loop fading in or out, 0..GP100_LOOPER_SEAM_FRAMES */
    uint8_t clear_blocks;
    int32_t *mono_overdub_backup;
    size_t mono_overdub_backup_samples;
    size_t mono_overdub_backup_start;
    /* Undo. The loop as it was before the last overdub lies behind the loop itself, block by block: an overdub puts each
     * block there before it writes into it the first time (`saved`). Undo marks these blocks (`swap`), and each trades
     * places with its copy when playback reaches it. The same again brings the overdub back. */
    uint32_t *undo_saved;
    uint32_t *undo_swap;
    int32_t *undo_fade;             /* the block under the playback position as it was before the undo */
    bool undo_dubbing;
    bool undo_ready;                /* there is an overdub to take back */
    bool undo_done;                 /* it is taken back: the next undo brings it back */
    bool undo_requested;
    uint16_t seam_frames_remaining;
    int32_t seam_from_left;
    int32_t seam_from_right;
    uint32_t sample_rate_hz;
    uint16_t tempo_bpm;
    bool beat_extension_enabled;
    size_t beat_extension_samples;
    uint8_t sync_grid; /* 0 = free, 1..3 = quarter, eighth, sixteenth */
    uint8_t active_grid;
    uint16_t drum_bpm;
    uint16_t grid_tick;
    uint32_t grid_frames_q12;
    size_t history_samples;
    size_t eighth_start;
    size_t sixteenth_start;
    size_t loop_start;
    size_t end_samples;
    bool waiting_for_grid;
    bool stop_at_end;
    /* After rec: Overdub. Set by the Looper screen when the first take ends; the audio callback
     * starts the overdub once the take has ended and its fade has run. Any event clears it. */
    bool dub_at_end;
    bool synced_loop;
    /* Recording waits for the count-in or the drums' next beat 1 (set by the Looper screen,
     * cleared by the audio callback through gp100_looper_count_in_done). */
    bool count_in_wait;
    /* Drum status for the screens, written by the audio callback each block. */
    uint32_t drum_pattern_ticks;    /* one pass of the drum pattern, 0 = drums not playing */
    uint32_t drum_pattern_position; /* ticks into the pass */
    uint16_t drum_tempo;            /* tempo the drums play at */
    uint8_t count_in_beat;          /* 1..count_in_beats while a count-in plays */
    uint8_t count_in_beats;         /* clicks in the count-in (one bar of the drum pattern) */
    bool drum_waiting;              /* drums wait for the loop's beat 1 */
} gp100_looper_engine_t;

typedef struct gp100_looper_process_result {
    size_t frames_processed;
    bool loop_wrapped;
    bool capacity_reached;
    bool state_changed;
    bool seam_smoothed;
} gp100_looper_process_result_t;

/* The wait before a new take is over (count-in done, or the drums started from the top):
 * record from the next block. With the drums playing on and Sync set, the take is a synced
 * one (its length snaps to the grid). */
void gp100_looper_count_in_done(gp100_looper_engine_t *engine, bool drums_follow);

void gp100_looper_drum_clock(gp100_looper_engine_t *engine, uint16_t bpm,
                             uint16_t tick, uint16_t ticks_per_quarter);

bool gp100_looper_init(
    gp100_looper_engine_t *engine,
    int32_t *storage,
    size_t storage_capacity_samples,
    gp100_looper_position_t position,
    uint8_t record_level,
    uint8_t playback_level);

bool gp100_looper_set_position(
    gp100_looper_engine_t *engine,
    gp100_looper_position_t position);

/* Where the looper's sound belongs in this block: after a change of position the old loop's last two blocks still fade
 * out in the old one. */
gp100_looper_position_t gp100_looper_sounding_position(const gp100_looper_engine_t *engine);

/* Supply disjoint caller-owned scratch for the fixed-block PRE overdub.
 * Pass NULL and zero to detach it. Replacing scratch discards any pending backup. */
bool gp100_looper_set_mono_overdub_backup(
    gp100_looper_engine_t *engine,
    int32_t *scratch,
    size_t scratch_samples);

/* Caller-owned memory for the undo, GP100_LOOPER_UNDO_WORDS words; NULL = no undo. */
bool gp100_looper_set_undo_memory(gp100_looper_engine_t *engine, uint32_t *memory, size_t words);

/* Take the last overdub back, or bring it back. Only while the loop plays or is stopped. A loop longer than half of the
 * room has no undo. */
bool gp100_looper_can_undo(const gp100_looper_engine_t *engine);
bool gp100_looper_undo(gp100_looper_engine_t *engine);

bool gp100_looper_set_levels(
    gp100_looper_engine_t *engine,
    uint8_t record_level,
    uint8_t playback_level);

/* Beat extension uses this tempo when enabled by the caller's policy. A zero
 * BPM always disables it. The portable engine starts with the policy enabled. */
bool gp100_looper_set_tempo(
    gp100_looper_engine_t *engine,
    uint32_t sample_rate_hz,
    uint16_t bpm);

bool gp100_looper_handle_event(
    gp100_looper_engine_t *engine,
    gp100_looper_event_t event,
    bool *changed);

bool gp100_looper_process(
    gp100_looper_engine_t *engine,
    int32_t *interleaved_stereo,
    size_t frame_count,
    gp100_looper_process_result_t *result);

/* Process one factory-sized callback with the recovered recording fades and
 * block-aligned forward playback restart. The input retains its dry signal. */
bool gp100_looper_process_factory_block(
    gp100_looper_engine_t *engine,
    int32_t interleaved_stereo[GP100_LOOPER_FACTORY_BLOCK_FRAMES * 2u],
    gp100_looper_process_result_t *result);

double gp100_looper_capacity_seconds(
    const gp100_looper_engine_t *engine,
    uint32_t sample_rate_hz);

#ifdef __cplusplus
}
#endif

#endif
