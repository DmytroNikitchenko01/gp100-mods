#ifndef GP100_STEP_FILTER_H
#define GP100_STEP_FILTER_H

#include "audio/dsp/audio_biquad.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef struct gp100_step_filter {
    float steps[4];
    float phase;                    /* position in the four-step cycle, 0..1 */
    float target_cycle_increment;
    float current_cycle_increment;
    float selected_step;
    float cutoff_hz;                /* of the selected step */
    float position;                 /* gliding to selected_step, with the band pass's sine and cosine */
    float sine;
    float cosine;
    float target_sine;
    float target_cosine;
    float position_step;            /* per frame */
    float sine_step;
    float cosine_step;
    uint32_t glide_left;
    gp100_biquad_channel_state_t input_high_pass;
    gp100_biquad_channel_state_t band_pass;
    bool tempo_sync;
    bool configured;
} gp100_step_filter_t;

bool gp100_step_filter_reset(gp100_step_filter_t *filter,
                                  uint8_t step_1,
                                  uint8_t step_2,
                                  uint8_t step_3,
                                  uint8_t step_4,
                                  float rate,
                                  bool tempo_sync);

/* tempo_period_ms is the current quarter-note duration. */
bool gp100_step_filter_process(gp100_step_filter_t *filter,
                                    uint8_t step_1,
                                    uint8_t step_2,
                                    uint8_t step_3,
                                    uint8_t step_4,
                                    float rate,
                                    bool tempo_sync,
                                    uint16_t tempo_period_ms,
                                    float *interleaved_stereo,
                                    size_t frame_count,
                                    bool enabled);

#endif
