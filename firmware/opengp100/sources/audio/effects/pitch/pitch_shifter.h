#ifndef GP100_PITCH_SHIFTER_H
#define GP100_PITCH_SHIFTER_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/* Input history shared by both voices (a power of two), the same signal summed over 8 samples, and a running
 * autocorrelation of 16-sample sums that keeps track of the input's period for the splice search. */
#define GP100_PITCH_HISTORY_SAMPLES 4096u
#define GP100_PITCH_COARSE_SAMPLES (GP100_PITCH_HISTORY_SAMPLES / 8u)
#define GP100_PITCH_GROUPS 128u
#define GP100_PITCH_ACF_LAGS 90u           /* Pitch: lags 4..93 groups (64..1488 samples) */
#define GP100_PITCH_ACF_LAGS_MAX 90u
#define GP100_PITCH_MONO_ACF_LAGS 77u      /* the mono voice: lags up to 80 groups (1292 samples) */
#define GP100_PITCH_LAG_SPAN 1100u         /* also a chord's common period (E5 power chord: 1070) */
#define GP100_PITCH_MONO_LAG_SPAN 1100u
#define GP100_PITCH_ATTACK_BLOCKS 20u      /* blocks an attack is compared with (29 ms: longer than any common period) */

/* One shifted voice: a read pointer that moves through the history at the pitch ratio. When it gets too close to the
 * newest input (pitch up) or too far behind it (pitch down) it jumps by a whole number of periods of the signal, found by
 * correlation, and the old pointer fades out while the new one fades in. */
typedef struct gp100_pitch_voice {
    float delay;            /* samples behind the newest input */
    float fade_delay;       /* the outgoing pointer while a jump fades */
    float fade_cos;         /* raised-cosine fade: the phasor (cos, sin) turns from 0 to pi */
    float fade_sin;
    float fade_turn_cos;
    float fade_turn_sin;
    uint32_t fade_left;
    float previous_filter_input;
    float previous_filter_output;
} gp100_pitch_voice_t;

typedef struct gp100_pitch_shifter {
    float history[GP100_PITCH_HISTORY_SAMPLES];
    float coarse[GP100_PITCH_COARSE_SAMPLES];
    float groups[2u * GP100_PITCH_GROUPS];     /* 16-sample sums, written twice so every lag range is contiguous */
    float inverse_root[GP100_PITCH_GROUPS];    /* 1 / sqrt(running energy) at each group */
    float acf[GP100_PITCH_ACF_LAGS_MAX];       /* running autocorrelation, from lag 4 groups (64 samples) */
    uint32_t acf_lags;                         /* lags kept up to date: enough for lag_min + lag_span */
    uint32_t lag_span;                         /* a jump is lag_min .. lag_min + lag_span samples long */
    float energy;
    uint32_t written;
    float coarse_sum;
    gp100_pitch_voice_t high;
    gp100_pitch_voice_t low;
    int8_t high_pitch;
    int8_t low_pitch;
    float high_bend;                           /* semitones: on the way to a new high_pitch and low_pitch */
    float low_bend;
    float dry_mix;
    float high_mix;
    float low_mix;
    bool mono;                                 /* gp100_pitch_mono_t: no attacks, shorter search */
    float treble[GP100_PITCH_ATTACK_BLOCKS];   /* energy of the last blocks' second difference, for finding attacks */
    uint32_t treble_at;
    uint32_t attack_wait;                      /* blocks until the next attack may be found */
    bool configured;
} gp100_pitch_shifter_t;

/* H-Pitch is 0..24; L-Pitch is -24..0; Dry/H-Vol/L-Vol are 0..99. */
bool gp100_pitch_shifter_reset(gp100_pitch_shifter_t *shifter,
                                    int8_t high_pitch,
                                    int8_t low_pitch,
                                    uint8_t dry,
                                    uint8_t high_level,
                                    uint8_t low_level);

bool gp100_pitch_shifter_process(gp100_pitch_shifter_t *shifter,
                                      int8_t high_pitch,
                                      int8_t low_pitch,
                                      uint8_t dry,
                                      uint8_t high_level,
                                      uint8_t low_level,
                                      float *interleaved_stereo,
                                      size_t frame_count,
                                      bool enabled);

/* The two voices without the mix (the octaver): the left channel of `interleaved_stereo`, shifted by the shifter's H-Pitch
 * and L-Pitch (set at reset), with the shifter's wet gain and output filter. `interleaved_stereo` is left untouched. */
void gp100_pitch_shifter_voices(gp100_pitch_shifter_t *shifter,
                                const float *interleaved_stereo,
                                float *high,
                                float *low,
                                size_t frame_count);

/* One voice of the shifter at a pitch ratio that may change every block (P-Bend): the history, the search and the `high`
 * voice of a shifter, and the ratio the voice reached at the end of the last block. Within a block the voice's speed
 * moves linearly from that ratio to the new one, so a bend has no steps. Ratios 0.5..2: the jumps search a span of
 * GP100_PITCH_MONO_LAG_SPAN. */
typedef struct gp100_pitch_mono {
    gp100_pitch_shifter_t shifter;
    float ratio;
} gp100_pitch_mono_t;

void gp100_pitch_mono_reset(gp100_pitch_mono_t *mono, float ratio);

/* `out` gets the shifted signal of the left channel of `interleaved_stereo` (which is left untouched), with the
 * shifter's wet gain and output filter. */
void gp100_pitch_mono_process(gp100_pitch_mono_t *mono,
                              float ratio,
                              const float *interleaved_stereo,
                              float *out,
                              size_t frame_count);

#endif
