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
#define GP100_PITCH_ACF_LAGS 65u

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
    float acf[GP100_PITCH_ACF_LAGS];           /* running autocorrelation, lags 4..68 groups (64..1088 samples) */
    float energy;
    uint32_t written;
    float coarse_sum;
    gp100_pitch_voice_t high;
    gp100_pitch_voice_t low;
    int8_t high_pitch;
    int8_t low_pitch;
    float dry_mix;
    float high_mix;
    float low_mix;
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

#endif
