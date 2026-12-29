#ifndef GP100_EXTRA_TANK_H
#define GP100_EXTRA_TANK_H

#include <math.h>
#include <stdbool.h>

#include "audio/effects/extra/extra_line.h"

/* What our own delays and reverbs share: a plate reverb "tank", block-wise work on long lines, and a few small helpers. */

/* ---- small helpers, all inline ---- */

/* One step per block towards a knob's value: about 7 ms with full blocks. Run straight from the old value to the new one within the block. */
static inline float gp100_tank_follow(float now, float target)
{
    const float next = now + (target - now) * 0.2f;
    return next == now || fabsf(target - next) < 1e-4f ? target : next;
}

/* The Mix knob as in the other delays and reverbs: up to 50 the effect joins the full dry signal, above it the dry one goes away. */
static inline float gp100_tank_wet(float mix)
{
    return mix < 50.0f ? mix * 0.02f : 1.0f;
}

static inline float gp100_tank_dry(float mix)
{
    return mix < 50.0f ? 1.0f : 2.0f - mix * 0.02f;
}

/* The step of a one-pole low-pass with its corner at `hz`. */
static inline float gp100_tank_pole(float hz)
{
    return 1.0f - expf(hz * (-6.2831853f / 44100.0f));
}

/* What goes into a feedback line: straight up to 1, never above 2. */
static inline float gp100_tank_guard(float x)
{
    const float over = fabsf(x) - 1.0f;
    return over <= 0.0f ? x : copysignf(1.0f + over / (1.0f + over), x);
}

/* White noise, -1 .. 1. `seed` must not be 0. */
static inline float gp100_tank_noise(uint32_t *seed)
{
    uint32_t x = *seed;
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    *seed = x;
    return (float)(int32_t)x * 0x1p-31f;
}

/* Finds the start of a note: the level is suddenly twice what it was, or what lies above 4 kHz one and a half times. The treble tells a
 * new note from one that still rings, since it dies much sooner than the rest. On made-up strings, clean and driven, notes of equal
 * loudness every 0.3 s: 91 of 111 found (we made them without a pick's noise, so a real one is easier), none too many. `since` counts the samples from the last start, up to 2^31. */
typedef struct gp100_tank_onset {
    float dull[2];                         /* two low-passes: what they leave over is the treble */
    float fast, slow, bright_fast, bright_slow;
    uint32_t since;
} gp100_tank_onset_t;

static inline void gp100_tank_onset_reset(gp100_tank_onset_t *onset)
{
    *onset = (gp100_tank_onset_t){.since = 0x7fffffffu};
}

/* True in the sample a note starts; then deaf for 80 ms. Nothing starts below -50 dBFS. */
static inline bool gp100_tank_onset(gp100_tank_onset_t *onset, float left, float right)
{
    const float peak = fmaxf(fabsf(left), fabsf(right));
    const float in = 0.6f * left + 0.4f * right; /* uneven, so that opposite sides do not cancel out */
    onset->dull[0] += 0.4344f * (in - onset->dull[0]);
    const float over = in - onset->dull[0];
    onset->dull[1] += 0.4344f * (over - onset->dull[1]);
    const float bright = fabsf(over - onset->dull[1]);
    onset->fast += (peak > onset->fast ? 0.02242f : 0.001133f) * (peak - onset->fast); /* 1 and 20 ms */
    onset->slow += (onset->fast > onset->slow ? 0.001133f : 0.0001134f) * (onset->fast - onset->slow); /* 20 and 200 ms */
    onset->bright_fast += (bright > onset->bright_fast ? 0.02242f : 0.001133f) * (bright - onset->bright_fast);
    onset->bright_slow += 0.000756f * (onset->bright_fast - onset->bright_slow); /* 30 ms */
    onset->since += onset->since < 0x7fffffffu ? 1u : 0u;
    if (onset->since >= 3528u && onset->fast > 0.00316f &&
        (onset->fast > 2.0f * onset->slow || (onset->bright_fast > 1.5f * onset->bright_slow &&
                                              onset->bright_fast > 0.0002f))) {
        onset->since = 0u;
        return true;
    }
    return false;
}

/* ---- blocks on long lines ----
 * A line here may have any size, not only a power of two, and is written a block at a time, so its cache misses come in rows.
 * `frames` <= 64 everywhere. What was not written since the line's reset reads as silence. */

void gp100_tank_write(gp100_extra_line_t *line, float *samples, uint32_t size, const float *in, size_t frames);

/* out[i] += gain x what was written `delay` samples before in[i], after that block was written (0 = in[i] itself).
 * delay + frames <= size. Before the block is written, ask for delay - frames instead. */
void gp100_tank_add(const gp100_extra_line_t *line, const float *samples, uint32_t size, uint32_t delay, float gain,
                    float *out, size_t frames);

/* An all-pass of `delay` samples, in place. frames <= delay <= size. */
void gp100_tank_allpass(gp100_extra_line_t *line, float *samples, uint32_t size, uint32_t delay, float gain, float *audio,
                        size_t frames);

/* The same with a delay that runs straight from `from` to `to`. frames <= both, both < size - 1. */
void gp100_tank_allpass_moving(gp100_extra_line_t *line, float *samples, uint32_t size, float from, float to, float gain,
                               float *audio, size_t frames);

/* ---- the tank ----
 * J. Dattorro's plate (Effect Design, part 1, J. Audio Eng. Soc. 45, 1997): four all-passes smear a mono input, then it runs round a
 * figure of eight of two halves, each a moving all-pass, a delay, a damping low-pass, an all-pass and a delay. Seven taps make
 * each output side. All lengths are the paper's, scaled from 29,761 Hz to 44.1 kHz. */

enum {
    GP100_TANK_IN_1 = 210, GP100_TANK_IN_2 = 159, GP100_TANK_IN_3 = 562, GP100_TANK_IN_4 = 410,
    GP100_TANK_MOVE = 40, /* room for the modulation */
    GP100_TANK_AP_A = 996, GP100_TANK_LONG_A = 6598, GP100_TANK_AP2_A = 2667, GP100_TANK_END_A = 5512,
    GP100_TANK_AP_B = 1345, GP100_TANK_LONG_B = 6249, GP100_TANK_AP2_B = 3936, GP100_TANK_END_B = 4687
};

typedef struct gp100_tank_half {
    gp100_extra_line_t moving, wide, second, end;
    float low; /* the damping low-pass */
    float at;  /* the moving all-pass's length now */
} gp100_tank_half_t;

typedef struct gp100_tank {
    gp100_extra_line_t input[4];
    gp100_tank_half_t half[2];
    uint32_t phase;
    float decay, level, damping; /* on their way */
    /* from here on only gp100_extra_line_reset, no clearing */
    float in_1[GP100_TANK_IN_1], in_2[GP100_TANK_IN_2], in_3[GP100_TANK_IN_3], in_4[GP100_TANK_IN_4];
    float moving_a[GP100_TANK_AP_A + GP100_TANK_MOVE], long_a[GP100_TANK_LONG_A + 64];
    float second_a[GP100_TANK_AP2_A + 64], end_a[GP100_TANK_END_A + 64];
    float moving_b[GP100_TANK_AP_B + GP100_TANK_MOVE], long_b[GP100_TANK_LONG_B + 64];
    float second_b[GP100_TANK_AP2_B + 64], end_b[GP100_TANK_END_B + 64];
} gp100_tank_t;

void gp100_tank_reset(gp100_tank_t *tank);

/* mono: the input, used up. left, right: the reverb alone, overwritten. seconds: time to -60 dB; damping: the step of a one-pole
 * low-pass (gp100_tank_pole), 1 = none; `seconds` may jump, it glides in here; move: how far the all-passes swing, 0 .. 24 samples. The level is held for a steady
 * sound whatever `seconds` is. */
void gp100_tank_process(gp100_tank_t *tank, float *mono, float *left, float *right, size_t frames, float seconds,
                        float damping, float move);

#endif
