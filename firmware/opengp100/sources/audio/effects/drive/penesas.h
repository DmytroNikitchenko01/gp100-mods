#ifndef GP100_PENESAS_H
#define GP100_PENESAS_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "audio/dsp/antialias_internal.h"
#include "audio/dsp/decimation_internal.h"

#ifdef __cplusplus
extern "C" {
#endif

/* A resistor-capacitor network as a state-space filter: one state per capacitor, two inputs, two outputs. The states
 * belong to the capacitors, not to the coefficients, so the Gain pot can move without clicks. */
#define GP100_PENESAS_MAX_CAPS 5u

typedef struct gp100_penesas_network {
    float state_from_state[GP100_PENESAS_MAX_CAPS][GP100_PENESAS_MAX_CAPS];
    float state_from_input[GP100_PENESAS_MAX_CAPS][2];
    float output_from_state[2][GP100_PENESAS_MAX_CAPS];
    float output_from_input[2][2];
} gp100_penesas_network_t;

typedef struct gp100_penesas {
    gp100_penesas_network_t input_network;
    gp100_penesas_network_t mix_network;
    float input_state[GP100_PENESAS_MAX_CAPS];
    float mix_state[GP100_PENESAS_MAX_CAPS];
    gp100_upsample_four_t upsampler;
    gp100_fir40_ring_t oversample_history;
    gp100_dry_delay_t clean_delay;
    gp100_dry_delay_t low_delay;
    float stage_conductance, low_source;
    float stage_x, stage_y;
    float sum_x, sum_y;
    float tone_b0, tone_b1, tone_a1;
    float tone_x, tone_y;
    float gain, gain_target;
    float tone, tone_target;
    float output_level, output_level_target;
    bool configured;
} gp100_penesas_t;

bool gp100_penesas_reset(gp100_penesas_t *effect,
                              uint8_t gain,
                              uint8_t tone,
                              uint8_t volume);

bool gp100_penesas_process(gp100_penesas_t *effect,
                                uint8_t gain,
                                uint8_t tone,
                                uint8_t volume,
                                float *interleaved_stereo,
                                size_t frame_count,
                                bool enabled);

#ifdef __cplusplus
}
#endif

#endif
