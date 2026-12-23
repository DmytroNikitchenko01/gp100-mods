#ifndef GP100_C_WAH2_H
#define GP100_C_WAH2_H

#include <stdbool.h>
#include <stddef.h>

#ifdef __cplusplus
extern "C" {
#endif

/*
 * C-Wah2: a Cry Baby wah model.
 * Mono in (L+R)/2, the same signal on both outputs. Range 0..99 is the pedal
 * (heel..toe), VOL 0..99 with 50 = unity level.
 */
#define GP100_C_WAH2_RAMP_FRAMES 896u   /* 14 blocks of 64 frames: a 20 ms ramp at 44.1 kHz */

typedef struct gp100_c_wah2 {
    /* Smoothed controls: 0 hp mix, 1 dry, 2 notch mix, 3 wet gain, 4 w (rad/s), 5 Q, 6 notch Q, (7 unused) */
    float current[8];
    float step[8];
    float target[8];
    unsigned ramp_frames;
    bool coefficients_dirty;
    float pedal;            /* last applied Range */
    float gain;             /* output gain (VOL) at the end of the last block, gliding to gain_target */
    float gain_target;
    float gain_rate;        /* per frame */
    bool gain_set;
    float k;                /* bilinear constant, prewarped at 3428 Hz */
    /* Lanes: 0 = 1st-order high-pass, 2 = fixed 3.43 kHz band-pass, 3 = sweeping band-pass. Lane 1 is unused. */
    float in[4], in1[4], in2[4];
    float out1[4], out2[4];
    float b[4], norm[4], a1[4], a2[4];
    float sq[4];
} gp100_c_wah2_t;

void gp100_c_wah2_reset(gp100_c_wah2_t *wah, float range);
/* Off = audio untouched (instant, like the other effects). */
void gp100_c_wah2_process(gp100_c_wah2_t *wah, float range, float volume,
                          float *interleaved_stereo, size_t frame_count, bool enabled);

#ifdef __cplusplus
}
#endif

#endif
