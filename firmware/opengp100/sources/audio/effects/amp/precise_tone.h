#ifndef GP100_PRECISE_TONE_H
#define GP100_PRECISE_TONE_H

#include <stddef.h>

/* A tone stack in double. Its poles lie at 5 to 30 Hz, that is within 0.005 of zero frequency's 1: the sum of its
 * coefficients is as small as the rounding of one of them in float, and the rounded history came back as a hiss and
 * rumble 55 to 60 dB under the note (33 in the Supro), louder and softer with it. The coefficients are computed once per
 * block; gp100_precise_tone_ramp walks from one block's to the next while a knob moves. */
typedef struct gp100_precise_tone
{
    double b[5];
    double a[5];
} gp100_precise_tone_t;

/* All zero (memset) is silence. */
typedef struct gp100_precise_tone_state
{
    double x[4];
    double y[4];
} gp100_precise_tone_state_t;

/* Divide by a[0] once instead of at every sample. */
gp100_precise_tone_t gp100_precise_tone_unit(gp100_precise_tone_t tone);

/* What to add to `from` at each of `frames` samples to arrive at `to`: a step of a whole block was heard on a fast sweep. */
gp100_precise_tone_t gp100_precise_tone_ramp(const gp100_precise_tone_t *from,
                                             const gp100_precise_tone_t *to, size_t frames);

static inline void gp100_precise_tone_add(gp100_precise_tone_t *tone, const gp100_precise_tone_t *ramp)
{
    size_t i;

#pragma GCC unroll 5
    for (i = 0u; i < 5u; ++i)
    {
        tone->b[i] += ramp->b[i];
        tone->a[i] += ramp->a[i];
    }
}

/* `order` is a constant, at most 4; `tone` comes from gp100_precise_tone_unit. */
static inline float gp100_precise_tone_process(gp100_precise_tone_state_t *state, const gp100_precise_tone_t *tone,
                                               size_t order, float input)
{
    double output = tone->b[0] * (double)input;
    size_t i;

#pragma GCC unroll 4
    for (i = 0u; i < order; ++i)
        output += tone->b[i + 1u] * state->x[i] - tone->a[i + 1u] * state->y[i];
#pragma GCC unroll 4
    for (i = order - 1u; i > 0u; --i)
    {
        state->x[i] = state->x[i - 1u];
        state->y[i] = state->y[i - 1u];
    }
    state->x[0] = (double)input;
    state->y[0] = output;
    return (float)output;
}

#endif
