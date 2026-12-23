#ifndef GP100_PSYCHE_DELAY_H
#define GP100_PSYCHE_DELAY_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/*
 * Psyche Delay: a stereo delay whose feedback loop shifts pitch (up, down,
 * reversed) by sweeping the read position of two crossfaded heads per
 * channel. Checked against a model
 * of it that is kept outside this repository.
 */
/* Heads reach back at most 2 x Time plus the interpolation kernel: 2 s Time
 * needs 176400 frames + a few. Sized to fit in the space the other delays
 * already take (about 1.4 MB), so Psyche adds no memory. */
#define GP100_PSYCHE_DELAY_FRAMES 176512u
#define GP100_PSYCHE_DELAY_MAX_TIME_MS 2000.0f
#define GP100_PSYCHE_DELAY_MIN_TIME_MS 10.0f

typedef struct gp100_psyche_params {
    float mix;      /* 0..1 */
    float time_ms;  /* delay period */
    float feedback; /* 0..1 */
    float cross;    /* 0..1, 1 = ping-pong */
    int pitch;      /* semitones, -12..12 */
    float detune;   /* semitones, -0.5..0.5 */
    bool reverse;
    float spread;   /* 0..1, right delay = 1 - spread / 2 of the left */
    bool stereo_reverse;
    bool stereo_detune;
} gp100_psyche_params_t;

typedef struct gp100_psyche_delay {
    /* Smoothed values: dry, wet, cross, feedback, speeds (L0, L1, R), input. */
    float current[8];
    float target[8];
    float ratio_left, ratio_right;
    float frac[4];
    int32_t delay_int[4];
    bool active[4];
    float phase[2], phase_step[2], amplitude[2];
    float delay_target[2];
    float wet_last[2];
    uint32_t write_index;
    uint32_t filled;       /* frames written since switched on */
    bool running;          /* false while off */
    bool configured;
    float line[GP100_PSYCHE_DELAY_FRAMES][2];
} gp100_psyche_delay_t;

/* Clears the state, except the line, and jumps to the given settings. The line must be zero: the caller clears
 * the whole state before the first reset, as for every delay. */
bool gp100_psyche_delay_reset(gp100_psyche_delay_t *delay,
                              const gp100_psyche_params_t *params);

/* Processes interleaved stereo in place. When not enabled nothing runs and
 * the audio passes untouched; switching on again starts with no echoes. */
bool gp100_psyche_delay_process(gp100_psyche_delay_t *delay,
                                const gp100_psyche_params_t *params,
                                float *interleaved_stereo,
                                size_t frame_count,
                                bool enabled);

#ifdef __cplusplus
}
#endif

#endif
