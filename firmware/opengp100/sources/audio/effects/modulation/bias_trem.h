#ifndef GP100_BIAS_TREM_H
#define GP100_BIAS_TREM_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct gp100_bias_trem {
    float target_depth;
    float current_depth;
    float target_rate_step;
    float current_rate_step;
    float target_level;
    float current_level;
    float square_history[50];
    float square_sum;
    float target_inverse_limit;   /* 1 / the LFO clip level that Bias sets */
    float current_inverse_limit;  /* glides to the target like Depth */
    uint32_t lfo_phase;  /* 2^32 = one LFO cycle */
    size_t square_index;
    uint8_t rate_selector;
    bool tempo_sync;
    bool configured;
} gp100_bias_trem_t;

/* Depth, Level, and Bias are raw 0..99 controls. Free Rate is 0.1..10 Hz; with
 * Sync enabled it is an integer beat-division selector in 0..10. */
bool gp100_bias_trem_reset(gp100_bias_trem_t *tremolo,
                                uint8_t depth,
                                float rate,
                                uint8_t level,
                                bool tempo_sync,
                                uint8_t bias);

/* tempo_period_ms is the current quarter-note duration. */
bool gp100_bias_trem_process(gp100_bias_trem_t *tremolo,
                                  uint8_t depth,
                                  float rate,
                                  uint8_t level,
                                  bool tempo_sync,
                                  uint8_t bias,
                                  uint16_t tempo_period_ms,
                                  float *interleaved_stereo,
                                  size_t frame_count,
                                  bool enabled);

#ifdef __cplusplus
}
#endif

#endif
