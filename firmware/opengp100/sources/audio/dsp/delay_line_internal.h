#ifndef GP100_DELAY_LINE_INTERNAL_H
#define GP100_DELAY_LINE_INTERNAL_H

#include <math.h>
#include <stdbool.h>
#include <stddef.h>

/* A clear resets the cursor and full flag. Samples ahead of the cursor
 * read as zero until the ring has been written once. */
static inline void gp100_delay_write(float *line,
                                         size_t length,
                                         size_t *cursor,
                                         bool *full,
                                         float sample)
{
    line[*cursor] = sample;
    ++*cursor;
    if (*cursor == length) {
        *cursor = 0u;
        *full = true;
    }
}

/* Read behind the supplied cursor. Delay is in [1, length] samples. */
static inline float gp100_delay_read_linear_valid(const float *line,
                                                      size_t length,
                                                      size_t cursor,
                                                      float delay,
                                                      bool full)
{
    const size_t whole = (size_t)delay;
    const float fraction = delay - (float)whole;
    const size_t newer = cursor >= whole ? cursor - whole
                                         : cursor + length - whole;
    const size_t older = newer == 0u ? length - 1u : newer - 1u;
    const float now = full || newer < cursor ? line[newer] : 0.0f;
    const float previous = full || older < cursor ? line[older] : 0.0f;

    return now * (1.0f - fraction) + previous * fraction;
}

static inline float gp100_delay_read_linear(const float *line,
                                                size_t length,
                                                size_t cursor,
                                                float delay)
{
    return gp100_delay_read_linear_valid(line, length, cursor, delay, true);
}

/* The change per sample that takes a delay to its target: `glide` of the distance, and at the end a slow walk (17 cents)
 * onto the target itself. The plain exponential glide stopped where its step rounded to nothing, up to 34 samples short
 * and between two samples, and from then on every repeat went through the interpolation's low pass. */
static inline float gp100_delay_glide(float *current,
                                      float target,
                                      float glide,
                                      size_t frames)
{
    const float distance = target - *current;
    const float size = fabsf(distance);
    float step = size * glide;

    /* The last stretch, where a step of a 64th of it would round to nothing: 0.7 of a sample at 4 s. */
    if (size < fmaxf(0.125f, target * 4.0e-6f) || frames == 0u) {
        *current = target;
        return 0.0f;
    }
    if (step < 0.01f) {
        step = 0.01f;
        if (step * (float)frames > size) {
            step = size / (float)frames;
        }
    }
    return copysignf(step, distance);
}

/* The feedback for a FdBk value in a loop whose filters peak at `peak`: as set up to a loop gain of 0.97, above it
 * the loop gain approaches 0.99, so the echoes never grow. */
static inline float gp100_delay_stable_feedback(float feedback, float peak)
{
    const float gain = feedback * peak;
    const float over = (gain - 0.97f) * 50.0f;

    return over <= 0.0f ? feedback
                        : (0.97f + 0.02f * over / (1.0f + over)) / peak;
}

/* Tape: 0.3 % third harmonic at a peak of 0.3, 4 % at 1, and never above 1. */
static inline float gp100_tape_saturate(float input)
{
    const float x = fminf(fmaxf(input, -1.5f), 1.5f); /* two instructions; branches cost more */

    return x - x * x * x * (4.0f / 27.0f);
}

#endif
