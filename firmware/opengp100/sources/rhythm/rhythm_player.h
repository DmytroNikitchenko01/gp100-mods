#ifndef GP100_RHYTHM_PLAYER_H
#define GP100_RHYTHM_PLAYER_H

#include "rhythm_engine.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define GP100_RHYTHM_FACTORY_SAMPLE_COUNT 13u
#define GP100_RHYTHM_TRIGGER_QUEUE_LENGTH 16u
#define GP100_RHYTHM_TICKS_PER_QUARTER 120u
#define GP100_RHYTHM_MIX_LIMIT INT32_C(0x007ffff8)

typedef struct gp100_rhythm_pattern {
    const uint16_t *events;
    size_t event_count;
} gp100_rhythm_pattern_t;

/* PCM is signed 16-bit mono in consecutive 64-sample blocks. */
typedef struct gp100_rhythm_sample {
    const int16_t *pcm;
    uint16_t block_count;
} gp100_rhythm_sample_t;

typedef struct gp100_rhythm_clock {
    bool (*start)(void *context);
    void (*stop)(void *context);
    bool (*set_tempo_bpm)(void *context, uint16_t tempo_bpm);
    uint32_t (*drain_pending)(void *context);
    void *context;
} gp100_rhythm_clock_t;

typedef struct gp100_rhythm_voice {
    uint16_t trigger;
    uint16_t blocks_remaining;
    const int16_t *next_block;
    int16_t block[GP100_RHYTHM_BLOCK_SAMPLES];
    uint16_t gain;              /* the trigger's, a count-in click also with the click volume */
} gp100_rhythm_voice_t;

typedef struct gp100_rhythm_player {
    const gp100_rhythm_pattern_t *patterns;
    size_t pattern_count;
    const gp100_rhythm_sample_t *samples;
    size_t sample_count;
    gp100_rhythm_clock_t clock;

    uint16_t pattern[GP100_RHYTHM_PATTERN_EVENTS];
    uint16_t current_pattern;
    uint16_t tempo_bpm;
    uint16_t event_index;
    bool enabled;
    uint32_t delay_ticks;
    uint32_t surplus_ticks;
    uint16_t quarter_tick;
    uint32_t pattern_ticks;     /* length of one pass of the current pattern (0 = unknown) */
    uint32_t pattern_position;  /* ticks into the current pass */
    uint8_t count_in_request;   /* GP100_RHYTHM_COUNT_IN_*: applied when playback starts */
    uint8_t count_in_beat;      /* 1..count_in_beats while the count-in plays, else 0 */
    uint8_t count_in_beats;     /* clicks in the current count-in (one bar of the pattern) */
    const uint8_t *meters;      /* per pattern: GP100_RHYTHM_METER(); NULL = 4 quarters for all */
    bool count_in_then_pattern; /* the pattern follows the count-in (else the player goes quiet) */
    bool count_in_done;         /* four clicks completed; reset on the next start */
    bool loud_count_in;       /* set by the caller after init: the ride bell on every beat, with the kick on beat 1 */
    bool pattern_is_count_in;   /* pattern[] holds the count-in, not the selected pattern */
    uint8_t click_first;        /* count-in sounds, 1..13 (0 = as before: ride bell, closed hi-hat) */
    uint8_t click_other;
    uint8_t click_volume;       /* percent, 0 = 100 */
    uint16_t silent_samples;    /* bit n: the kit's sound n has nothing to hear */

    uint16_t trigger_queue[GP100_RHYTHM_TRIGGER_QUEUE_LENGTH];
    uint8_t trigger_read;
    uint8_t trigger_write;
    uint8_t trigger_count;
    uint32_t dropped_triggers;
    gp100_rhythm_voice_t voices[GP100_RHYTHM_MAX_VOICES];
} gp100_rhythm_player_t;

bool gp100_rhythm_player_init(
    gp100_rhythm_player_t *player,
    const gp100_rhythm_pattern_t *patterns,
    size_t pattern_count,
    const gp100_rhythm_sample_t *samples,
    size_t sample_count,
    const gp100_rhythm_clock_t *clock);

void gp100_rhythm_player_reset(gp100_rhythm_player_t *player);

/* Drum clock counted in audio frames, so the drums and the looper run on one
 * clock and cannot drift apart. The player drains it once per audio block. */
#define GP100_RHYTHM_SAMPLE_RATE_HZ 44100u
typedef struct gp100_rhythm_frame_clock {
    uint32_t remainder;  /* fraction of a tick, in 1/(60 * sample rate) */
    uint32_t pending;    /* ticks of the block before, given out by the next drain */
    uint16_t tempo_bpm;
    bool running;
} gp100_rhythm_frame_clock_t;

/* Fill a player clock table that runs on the given frame clock. */
void gp100_rhythm_frame_clock_bind(gp100_rhythm_frame_clock_t *frame_clock,
                                   gp100_rhythm_clock_t *clock);

#define GP100_RHYTHM_COUNT_IN_NONE 0u
#define GP100_RHYTHM_COUNT_IN_THEN_PATTERN 1u /* one bar of clicks, then the pattern */
#define GP100_RHYTHM_COUNT_IN_ONLY 2u         /* one bar of clicks, then quiet (count_in_done is set) */
#define GP100_RHYTHM_COUNT_IN_MAX_BEATS 9u
/* A pattern's bar for the count-in: number of clicks, on quarters or on eighths. */
#define GP100_RHYTHM_METER_EIGHTHS 0x80u
#define GP100_RHYTHM_METER(beats, eighths) ((uint8_t)((beats) | ((eighths) ? GP100_RHYTHM_METER_EIGHTHS : 0u)))
/* The bar of each factory pattern (the patterns themselves do not say). */
extern const uint8_t gp100_rhythm_factory_meters[100];
/* First style of the metronome genre: these get a sharp accent on beat 1. */
#define GP100_RHYTHM_FIRST_METRONOME_STYLE 90u

/* The count-in's sounds (1..13) and volume (percent), 0 for the usual ones. A sound the kit leaves empty or silent gives
 * the usual one. The sounds count from the next count-in, the volume from the next click. */
void gp100_rhythm_player_set_count_in(gp100_rhythm_player_t *player, uint8_t first, uint8_t other, uint8_t volume);

/* Request a count-in in the block that starts playback. During an active
 * count-in this changes what follows the clicks without restarting them. */
void gp100_rhythm_player_request_count_in(gp100_rhythm_player_t *player, uint8_t kind);

/* These two functions match gp100_rhythm_hooks_t and can be assigned
 * directly to update_sequencer and render_voices. */
bool gp100_rhythm_player_update(
    void *context,
    uint16_t pattern_index,
    bool enabled,
    uint16_t tempo_bpm);
bool gp100_rhythm_player_render(
    void *context,
    int32_t *mono_samples,
    size_t sample_count);

/* Advance from an explicitly supplied elapsed-tick count. This is useful for
 * host tests and firmware that does not use the clock callback. */
bool gp100_rhythm_player_advance(
    gp100_rhythm_player_t *player,
    uint32_t elapsed_ticks);

/* Queue one factory-format trigger: high byte sample ID, low seven bits gain. */
bool gp100_rhythm_player_trigger(
    gp100_rhythm_player_t *player,
    uint16_t trigger);

uint32_t gp100_rhythm_player_dropped_triggers(
    const gp100_rhythm_player_t *player);

#ifdef __cplusplus
}
#endif

#endif
