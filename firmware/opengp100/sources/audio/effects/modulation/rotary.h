#ifndef GP100_ROTARY_H
#define GP100_ROTARY_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/*
 * Rotary: a rotating speaker (horn + drum).
 * Stereo out. All controls are 0..1 except speed_fast (a switch).
 */
#define GP100_ROTARY_CONTROL_FRAMES 64u   /* the rotor and gain controls update once per 64 frames */
#define GP100_ROTARY_LINE 128u

typedef struct gp100_rotary_params {
    bool fast;
    float mix;          /* wet */
    float balance;      /* 0 drum (bass) .. 1 horn (treble) */
    float distance;     /* microphone distance: closer = stronger effect */
    float spread;       /* angle between the two microphones */
    float horn_slow, horn_fast, drum_slow, drum_fast;
    float accel;        /* how fast the rotors change speed */
} gp100_rotary_params_t;

typedef struct gp100_rotary {
    gp100_rotary_params_t applied;
    /* Rotor control (reference names in brackets). */
    float trbl_slow_hz, trbl_fast_hz, bass_slow_hz, bass_fast_hz;
    float trbl_target, bass_target, trbl_accel, bass_accel;
    float trbl_spread, bass_spread;
    float trbl_speed, trbl_phase, bass_speed, bass_phase;
    float tick_acc;
    float balance, pan, dist;
    int gain_counter;
    float wet_target, wet, wet_step;
    int wet_counter;
    bool wet_changed;
    unsigned frame_in_block;
    /* Crossover in front of the rotors. */
    float xa[4], xs[4];
    /* Delay lines (horn, drum) and their write index. */
    float horn_line[GP100_ROTARY_LINE];
    float drum_line[GP100_ROTARY_LINE];
    uint32_t write;
    /* Per-lane gains and their per-sample steps: horn (tg, tm) and drum (bg, bm). */
    float tg[4], tg_step[4], tm[4], tm_step[4];
    float bg[4], bg_step[4], bm[4], bm_step[4];
    /* Horn lane filters. */
    float tf_y[4], tf_s[4];
    /* LFOs: horn mic A, horn mic B, drum mic A, drum mic B. */
    float lfo[4], lfo_step[4];
} gp100_rotary_t;

void gp100_rotary_reset(gp100_rotary_t *rotary, const gp100_rotary_params_t *params);
/* Off = audio untouched (instant, like the other effects). */
void gp100_rotary_process(gp100_rotary_t *rotary, const gp100_rotary_params_t *params,
                          float *interleaved_stereo, size_t frame_count, bool enabled);

#ifdef __cplusplus
}
#endif

#endif
