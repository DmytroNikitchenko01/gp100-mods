#ifndef GP100_COMPRESSOR_H
#define GP100_COMPRESSOR_H

#include "audio/dsp/audio_biquad.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define GP100_COMP_FILTER_COUNT 2u
#define GP100_COMP4_PREFILTER_HISTORY 3u

typedef struct gp100_comp4_prefilter_coefficients {
    float numerator[GP100_COMP4_PREFILTER_HISTORY + 1u];
    float denominator[GP100_COMP4_PREFILTER_HISTORY + 1u];
} gp100_comp4_prefilter_coefficients_t;

typedef struct gp100_comp4_prefilter_state {
    float input[GP100_COMP4_PREFILTER_HISTORY];
    float output[GP100_COMP4_PREFILTER_HISTORY];
} gp100_comp4_prefilter_state_t;

#define GP100_COMP_PIECE_FRAMES 64u
#define GP100_COMP_PIECES 11u              /* 16 ms: a half wave of 31 Hz */

/* What both pedals have in common: the level of the string without its waveform, the gain that follows it, the tone. */
typedef struct gp100_comp_core {
    float peak[GP100_COMP_PIECES];         /* the highest value of each of the last pieces, oldest first */
    float held;                            /* the highest of them */
    float piece_peak;
    float level;                           /* what `target` was computed for */
    float threshold;                       /* log2 */
    float target;                          /* gain reduction, log2 */
    float reduction;
    float lifted;                          /* log2: what Sustain adds to the gain of a quiet note */
    float hush_target;                     /* log2: how much of that a silent string does not get */
    float hush;
    float makeup;                          /* linear, at the end of the last block */
    gp100_biquad_coefficients_t
        filter_coefficients[GP100_COMP_FILTER_COUNT];
    gp100_biquad_channel_state_t
        filter_state[GP100_COMP_FILTER_COUNT][2];
    uint16_t piece_frames;
} gp100_comp_core_t;

typedef struct gp100_comp {
    float sustain;                         /* 0..0.99, on their way to the knobs */
    float output_level;
    float attack_step;
    float release_step;
    gp100_comp_core_t core;
    bool configured;
} gp100_comp_t;

typedef struct gp100_comp4 {
    float sustain;
    float attack;
    float output_level;
    float clip;
    float attack_step;
    float release_step;
    float pop;                             /* log2 */
    gp100_comp4_prefilter_coefficients_t prefilter_coefficients;
    gp100_comp4_prefilter_state_t prefilter_state[2];
    gp100_comp_core_t core;
    bool configured;
} gp100_comp4_t;

/* Sustain and Output are the catalog's integral 0..99 parameters. */
bool gp100_comp_reset(gp100_comp_t *compressor,
                           uint8_t sustain,
                           uint8_t output);

bool gp100_comp_process(gp100_comp_t *compressor,
                             uint8_t sustain,
                             uint8_t output,
                             float *interleaved_stereo,
                             size_t frame_count,
                             bool enabled);

/* Sustain, Attack, Output, and Clip are integral 0..99 parameters. */
bool gp100_comp4_reset(gp100_comp4_t *compressor,
                            uint8_t sustain,
                            uint8_t attack,
                            uint8_t output,
                            uint8_t clip);

bool gp100_comp4_process(gp100_comp4_t *compressor,
                              uint8_t sustain,
                              uint8_t attack,
                              uint8_t output,
                              uint8_t clip,
                              float *interleaved_stereo,
                              size_t frame_count,
                              bool enabled);

#ifdef __cplusplus
}
#endif

#endif
