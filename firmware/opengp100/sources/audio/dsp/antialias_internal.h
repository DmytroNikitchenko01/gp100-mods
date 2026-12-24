#ifndef GP100_ANTIALIAS_INTERNAL_H
#define GP100_ANTIALIAS_INTERNAL_H

#include <math.h>
#include <stddef.h>

/* The way into and through a 4x oversampled clipper with little aliasing. Two things limited the drives, and only both
 * together help (numpy model on guitar notes: 2 dB each alone, 15-30 dB together):
 *  - straight lines between the input samples leave images of the treble around 44.1 kHz (-27 dB for 8 kHz), and the
 *    clipper mixes them back into the audible range: gp100_upsample_four interpolates with 6 taps a phase instead;
 *  - a corner between two oversampled points folds: the clippers return the mean of the clipped signal along the line
 *    from one point to the next instead of its value at the end (first-order antiderivative antialiasing).
 * gp100_decimate_four_ring takes the result back down. */

/* Delay of upsampling, the mean and the 40-tap decimator (7.1 samples), for a dry path beside the clipper. */
#define GP100_CLIP_PATH_DELAY 7u

typedef struct gp100_upsample_four {
    float history[5];
    float last;
    float last_drive, last_decay; /* gp100_exp_clip_four: exp() at the last point, for the next call */
    float root[4];                /* gp100_smooth_curve_four: the same for its square roots */
} gp100_upsample_four_t;

/* points[0] is the last point of the call before, points[1..4] are the new ones. All zero (memset) is silence. */
static inline void gp100_upsample_four(gp100_upsample_four_t *state, float input, float points[5])
{
    /* Kaiser window, beta 5, corner 0.9 * 22.05 kHz: within 0.2 dB to 10 kHz, images of 0-9 kHz below -58 dB. */
    static const float c[2][6] = {
        {0.00392231f, -0.04904049f, 0.18281734f, 0.88000159f, -0.00781560f, -0.00988515f},
        {0.00948771f, -0.09005077f, 0.44966666f, 0.71398090f, -0.09178284f, 0.00869834f}};
    const float x1 = state->history[0], x2 = state->history[1], x3 = state->history[2];
    const float x4 = state->history[3], x5 = state->history[4];
    points[0] = state->last;
    points[1] = input * c[0][0] + x1 * c[0][1] + x2 * c[0][2] + x3 * c[0][3] + x4 * c[0][4] + x5 * c[0][5];
    points[2] = input * c[1][0] + x1 * c[1][1] + x2 * c[1][2] + x3 * c[1][3] + x4 * c[1][4] + x5 * c[1][5];
    points[3] = input * c[1][5] + x1 * c[1][4] + x2 * c[1][3] + x3 * c[1][2] + x4 * c[1][1] + x5 * c[1][0];
    points[4] = input * c[0][5] + x1 * c[0][4] + x2 * c[0][3] + x3 * c[0][2] + x4 * c[0][1] + x5 * c[0][0];
    state->history[4] = x4;
    state->history[3] = x3;
    state->history[2] = x2;
    state->history[1] = x1;
    state->history[0] = input;
    state->last = points[4];
}

typedef struct gp100_dry_delay {
    float data[GP100_CLIP_PATH_DELAY];
    unsigned position;
} gp100_dry_delay_t;

/* The dry signal `samples` ago (at most GP100_CLIP_PATH_DELAY), in step with the clipped one: added early it combs (at 1-5 kHz). */
static inline float gp100_dry_delay(gp100_dry_delay_t *delay, float input, unsigned samples)
{
    const unsigned position = delay->position;
    const float output = delay->data[position];
    delay->data[position] = input;
    delay->position = position + 1u >= samples ? 0u : position + 1u;
    return output;
}

/* Mean of max(x, 0) along a line from a to b. There is a division only when the line crosses zero, and then by at least
 * the larger of the two values: no cancellation in float. */
static inline float gp100_ramp_mean(float a, float b)
{
    if (a <= 0.0f && b <= 0.0f) return 0.0f;
    if (a >= 0.0f && b >= 0.0f) return 0.5f * (a + b);
    return a > b ? 0.5f * a * a / (a - b) : 0.5f * b * b / (b - a);
}

/* Clip at +-limit. */
static inline void gp100_hard_clip_four(const float points[5], float limit, float samples[4])
{
    size_t i;
    for (i = 0u; i < 4u; ++i) {
        const float a = points[i], b = points[i + 1u];
        samples[i] = 0.5f * (a + b);
        if (fabsf(a) > limit || fabsf(b) > limit)
            samples[i] += gp100_ramp_mean(-a - limit, -b - limit) - gp100_ramp_mean(a - limit, b - limit);
    }
}

/* A smooth curve as a sum of weight * u / sqrt(1 + u^2), u = x * slope - offset, given as the mean along each line. The mean is
 * exact and needs no division by the step: (ua + ub) / (sqrt(1 + ua^2) + sqrt(1 + ub^2)). The curves of the factory, written in
 * |x|, had a kink in their curvature at zero that kept soft notes dirty; these have none. */
typedef struct gp100_smooth_term {
    float weight, slope, offset;
} gp100_smooth_term_t;

static inline void gp100_smooth_clip_four(const float points[5], const gp100_smooth_term_t *terms, size_t count,
                                          float samples[4])
{
    size_t i, k;
    for (i = 0u; i < 4u; ++i) samples[i] = 0.0f;
    for (k = 0u; k < count; ++k) {
        const float weight = terms[k].weight, slope = terms[k].slope, offset = terms[k].offset;
        float u = points[0] * slope - offset;
        float root = sqrtf(1.0f + u * u);
        #pragma GCC unroll 4
        for (i = 0u; i < 4u; ++i) {
            const float next = points[i + 1u] * slope - offset;
            const float next_root = sqrtf(1.0f + next * next);
            samples[i] += weight * (u + next) / (root + next_root);
            u = next;
            root = next_root;
        }
    }
}

/* gp100_smooth_clip_four for a curve whose slopes and offsets never change (the weights may) and points straight from
 * gp100_upsample_four: the roots at points[0] are those of the last call, and two or three terms share a division. Roots and
 * divisions are nearly all of the cost on a Cortex-M7 (14 cycles each): 16 instead of 27 for three terms. */
static inline void gp100_smooth_curve_four(gp100_upsample_four_t *state, const float points[5],
                                           const gp100_smooth_term_t *terms, size_t count, float samples[4])
{
    float u[4], root[4];
    size_t i, k;
    for (k = 0u; k < count; ++k) {
        u[k] = points[0] * terms[k].slope - terms[k].offset;
        root[k] = state->root[k] != 0.0f ? state->root[k] : sqrtf(1.0f + u[k] * u[k]);
    }
    #pragma GCC unroll 4
    for (i = 0u; i < 4u; ++i) {
        float top[4], bottom[4];
        #pragma GCC unroll 4
        for (k = 0u; k < count; ++k) {
            const float next = points[i + 1u] * terms[k].slope - terms[k].offset;
            const float next_root = sqrtf(1.0f + next * next);
            top[k] = terms[k].weight * (u[k] + next);
            bottom[k] = root[k] + next_root;
            u[k] = next;
            root[k] = next_root;
        }
        samples[i] = 0.0f;
        for (k = 0u; k + 3u <= count && count != 4u; k += 3u)
            samples[i] += ((top[k] * bottom[k + 1u] + top[k + 1u] * bottom[k]) * bottom[k + 2u] +
                           top[k + 2u] * (bottom[k] * bottom[k + 1u])) / (bottom[k] * bottom[k + 1u] * bottom[k + 2u]);
        for (; k + 2u <= count; k += 2u)
            samples[i] += (top[k] * bottom[k + 1u] + top[k + 1u] * bottom[k]) / (bottom[k] * bottom[k + 1u]);
        if (k < count) samples[i] += top[k] / bottom[k];
    }
    for (k = 0u; k < count; ++k) state->root[k] = root[k];
}

/* A diode-like clipper: positive * (1 - exp(-x * positive_drive)) above zero, the negative pair below. */
static inline void gp100_exp_clip_four(gp100_upsample_four_t *state, const float points[5],
                                       float positive_drive, float positive,
                                       float negative_drive, float negative, float samples[4])
{
    float x = points[0];
    float drive = x < 0.0f ? negative_drive : positive_drive;
    float level = x < 0.0f ? -negative : positive;
    float decay = state->last_drive == drive ? state->last_decay : expf(-fabsf(x) * drive);
    size_t i;
    for (i = 0u; i < 4u; ++i) {
        const float next = points[i + 1u];
        const float next_drive = next < 0.0f ? negative_drive : positive_drive;
        const float next_level = next < 0.0f ? -negative : positive;
        const float next_decay = expf(-fabsf(next) * next_drive);
        const float length = fabsf(next - x);
        if ((x < 0.0f) == (next < 0.0f)) {
            const float turn = length * drive;
            /* A short step: the decays differ too little for the quotient, and their mean is exact enough. */
            const float mean = turn < 0.03f ? 0.5f * (decay + next_decay) : fabsf(decay - next_decay) / turn;
            samples[i] = level * (1.0f - mean);
        } else {
            /* Through zero: the areas on both sides, |x| - (1 - decay) / drive each, over the whole step. */
            samples[i] = length < 0.001f
                ? 0.5f * (level * (1.0f - decay) + next_level * (1.0f - next_decay))
                : (level * (fabsf(x) - (1.0f - decay) / drive) +
                   next_level * (fabsf(next) - (1.0f - next_decay) / next_drive)) / length;
        }
        x = next;
        drive = next_drive;
        level = next_level;
        decay = next_decay;
    }
    state->last_drive = drive;
    state->last_decay = decay;
}

#endif
