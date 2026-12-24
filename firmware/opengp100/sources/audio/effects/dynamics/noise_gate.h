#ifndef GP100_NOISE_GATE_H
#define GP100_NOISE_GATE_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define GP100_NOISE_GATE_SAMPLE_RATE 44100.0f
#define GP100_NOISE_GATE_PIECES 10u        /* of 64 frames: the detector looks 15 ms back. With 9 a pure 37 Hz tone still made it flutter */

typedef enum gp100_noise_gate_type {
    GP100_NOISE_GATE_1 = 0,
    GP100_NOISE_GATE_2 = 1
} gp100_noise_gate_type_t;

typedef struct gp100_noise_gate {
    gp100_noise_gate_type_t type;
    float threshold_parameter;
    float attack_parameter;
    float release_parameter;
    float threshold_linear;
    float attack_seconds;
    float release_seconds;
    float attack_coefficient;
    float release_coefficient;
    float gain;
    float peak[GP100_NOISE_GATE_PIECES]; /* the detector's highest value in each of the last pieces; [0] is the oldest */
    float piece_peak;                    /* and in the one that is being filled */
    float low_1, low_2, high;            /* the detector's filters */
    float closing;                       /* what the gain is multiplied with every sample while the gate closes */
    uint16_t piece_frames;
    bool open;
    bool configured;
} gp100_noise_gate_t;

/*
 * Gate 1 consumes parameters[0] (threshold). Gate 2 consumes threshold,
 * attack, and release from parameters[0..2]. All are factory 0..99 values.
 */
bool gp100_noise_gate_reset(
    gp100_noise_gate_t *gate,
    gp100_noise_gate_type_t type,
    const float *parameters);

/*
 * Processes interleaved stereo frames in place; one gain for both channels. The detector is the right channel of
 * detector_interleaved (the guitar before all effects), without hum and hiss. The gate opens at the threshold and closes 6 dB
 * below it. It closes as fast as the string stops, but never slower than the release says: a muted chord is cut off at once, a
 * note that dies away fades. A false enabled value leaves audio and state intact.
 */
bool gp100_noise_gate_process(
    gp100_noise_gate_t *gate,
    const float *parameters,
    float *interleaved_stereo,
    const float *detector_interleaved,
    size_t frame_count,
    bool enabled);

#ifdef __cplusplus
}
#endif

#endif
