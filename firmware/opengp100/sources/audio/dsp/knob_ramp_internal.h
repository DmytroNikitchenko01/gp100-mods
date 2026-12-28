#ifndef GP100_KNOB_RAMP_INTERNAL_H
#define GP100_KNOB_RAMP_INTERNAL_H

#include <stdbool.h>
#include <stddef.h>

/* A gain that moves once a block, spread over the block's samples: a step every 64 samples is a buzz at 690 Hz while
 * a knob turns. At rest the step is 0 and every sample gets exactly the gain. */
typedef struct gp100_gain_ramp {
    float now;
    float step;
} gp100_gain_ramp_t;

static inline gp100_gain_ramp_t gp100_gain_ramp(float before, float after, size_t frames)
{
    return (gp100_gain_ramp_t){before, before == after ? 0.0f : (after - before) / (float)frames};
}

static inline float gp100_gain_ramp_next(gp100_gain_ramp_t *ramp)
{
    ramp->now += ramp->step;
    return ramp->now;
}

/* For a gain that a knob would otherwise set at once: a quarter of the way there per block (a time constant of 5 ms),
 * to be spread with gp100_gain_ramp. Lands exactly. */
static inline float gp100_gain_follow(float current, float target)
{
    const float rest = target - current;
    const float near = 1e-4f + 1e-4f * (target < 0.0f ? -target : target);

    return rest < near && rest > -near ? target : current + 0.25f * rest;
}

/* Both together, for a number that a knob sets once per block: `now` is kept from block to block, 0 = not set yet. While
 * the effect is off (glide false) it is in place at once. */
static inline gp100_gain_ramp_t gp100_gain_ramp_to(float *now, float target, bool glide, size_t frames)
{
    const float before = glide && *now != 0.0f ? *now : target;

    *now = gp100_gain_follow(before, target);
    return gp100_gain_ramp(before, *now, frames);
}

/* A switch between two ways through an effect (Bright, Mode ...): the share of the new way, 0 .. 1, a sample further.
 * 6 ms from end to end, and exactly 0 or 1 there, so an effect that runs only one way at the ends sounds as before. */
#define GP100_SWITCH_STEP (1.0f / 256.0f)

static inline float gp100_switch_follow(float share, bool on)
{
    if (on) {
        return share < 1.0f ? share + GP100_SWITCH_STEP : 1.0f;
    }
    return share > 0.0f ? share - GP100_SWITCH_STEP : 0.0f;
}

#endif
