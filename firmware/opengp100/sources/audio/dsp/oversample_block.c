#include "audio/dsp/oversample_block.h"

/* gp100_decimate_four_ring from the newest value to the oldest. */
static inline float decimate_four_rising(gp100_fir40_ring_t *ring, const float samples[4])
{
    static const float coefficients[40] = {
        -0.0011f, -0.0007f, 0.0001f, 0.0015f, 0.0032f, 0.0048f, 0.0053f, 0.0034f, -0.0016f, -0.0092f,
        -0.0175f, -0.0233f, -0.0227f, -0.0123f, 0.0097f, 0.0421f, 0.0807f, 0.1193f, 0.1504f, 0.1678f,
        0.1678f, 0.1504f, 0.1193f, 0.0807f, 0.0421f, 0.0097f, -0.0123f, -0.0227f, -0.0233f, -0.0175f,
        -0.0092f, -0.0016f, 0.0034f, 0.0053f, 0.0048f, 0.0032f, 0.0015f, 0.0001f, -0.0007f, -0.0011f
    };
    const float *history = gp100_fir40_push_four(ring, samples);
    float output = 0.0f;
    size_t index;

    #pragma GCC unroll 40
    for (index = 0u; index < 40u; ++index) {
        output += coefficients[index] * history[index];
    }
    return output;
}

void gp100_upsample_four_block(gp100_upsample_four_t *state, const float *audio, size_t frames, float *points)
{
    gp100_upsample_four_t local = *state; /* in registers for the run */
    size_t n;

    for (n = 0u; n < frames; ++n) {
        gp100_upsample_four(&local, audio[n * 2u], &points[n * 4u]);
    }
    *state = local;
}

/* Not inlined into the stages below: they call it once for some samples, as the effects do. */
__attribute__((noinline))
void gp100_decimate_four_block(gp100_fir40_ring_t *ring, const float *samples, float *audio, size_t frames)
{
    size_t n;

    for (n = 0u; n < frames; ++n) {
        audio[n * 2u] = gp100_decimate_four_ring(ring, &samples[n * 4u]);
    }
}

__attribute__((noinline))
void gp100_decimate_four_rising_block(gp100_fir40_ring_t *ring, const float *samples, float *audio, size_t frames)
{
    size_t n;

    for (n = 0u; n < frames; ++n) {
        audio[n * 2u] = decimate_four_rising(ring, &samples[n * 4u]);
    }
}

void gp100_hard_clip_block(gp100_upsample_four_t *upsampler, gp100_fir40_ring_t *ring, float limit,
                           float *audio, size_t frames)
{
    gp100_upsample_four_t local = *upsampler; /* in registers for the run */
    float samples[GP100_OVERSAMPLE_CHUNK * 4u];

    while (frames > 0u) {
        const size_t count = frames < GP100_OVERSAMPLE_CHUNK ? frames : GP100_OVERSAMPLE_CHUNK;
        size_t n;

        for (n = 0u; n < count; ++n) {
            float points[5];

            gp100_upsample_four(&local, audio[n * 2u], points);
            gp100_hard_clip_four(points, limit, &samples[n * 4u]);
        }
        gp100_decimate_four_block(ring, samples, audio, count);
        audio += count * 2u;
        frames -= count;
    }
    *upsampler = local;
}

/* gp100_smooth_curve_four for three terms without an offset. The sums are written in the order in which GCC fused their
 * products when the terms were constants in each drive. */
static inline void smooth_curve_three(gp100_upsample_four_t *state, const float points[5],
                                      const gp100_smooth_term_t terms[3], float samples[4])
{
    float u[3], root[3];
    size_t i, k;

    for (k = 0u; k < 3u; ++k) {
        u[k] = points[0] * terms[k].slope;
        root[k] = state->root[k] != 0.0f ? state->root[k] : sqrtf(1.0f + u[k] * u[k]);
    }
    #pragma GCC unroll 4
    for (i = 0u; i < 4u; ++i) {
        float top[3], bottom[3];

        #pragma GCC unroll 3
        for (k = 0u; k < 3u; ++k) {
            const float next = points[i + 1u] * terms[k].slope;
            const float next_root = sqrtf(1.0f + next * next);

            top[k] = terms[k].weight * (u[k] + next);
            bottom[k] = root[k] + next_root;
            u[k] = next;
            root[k] = next_root;
        }
        samples[i] = (top[2] * (bottom[0] * bottom[1]) +
                      (top[1] * bottom[0] + top[0] * bottom[1]) * bottom[2]) / (bottom[0] * bottom[1] * bottom[2]);
    }
    for (k = 0u; k < 3u; ++k) state->root[k] = root[k];
}

void gp100_smooth_curve_block(gp100_upsample_four_t *upsampler, gp100_fir40_ring_t *ring,
                              const gp100_smooth_term_t terms[3], float *audio, size_t frames)
{
    gp100_upsample_four_t local = *upsampler; /* in registers for the run */
    float samples[GP100_OVERSAMPLE_CHUNK * 4u];

    while (frames > 0u) {
        const size_t count = frames < GP100_OVERSAMPLE_CHUNK ? frames : GP100_OVERSAMPLE_CHUNK;
        size_t n;

        for (n = 0u; n < count; ++n) {
            float points[5];

            gp100_upsample_four(&local, audio[n * 2u], points);
            smooth_curve_three(&local, points, terms, &samples[n * 4u]);
        }
        gp100_decimate_four_block(ring, samples, audio, count);
        audio += count * 2u;
        frames -= count;
    }
    *upsampler = local;
}

void gp100_diode_clip_block(gp100_upsample_four_t *upsampler, gp100_fir40_ring_t *ring, const gp100_diode_clip_t *clip,
                            float *audio, size_t frames)
{
    const gp100_diode_clip_t c = *clip;
    gp100_upsample_four_t local = *upsampler; /* in registers for the run */
    float samples[GP100_OVERSAMPLE_CHUNK * 4u];

    while (frames > 0u) {
        const size_t count = frames < GP100_OVERSAMPLE_CHUNK ? frames : GP100_OVERSAMPLE_CHUNK;
        size_t n, i;

        for (n = 0u; n < count; ++n) {
            float *const shaped = &samples[n * 4u];
            float points[5];

            gp100_upsample_four(&local, audio[n * 2u], points);
            gp100_exp_clip_four(&local, points, c.positive_drive, c.positive, c.negative_drive, c.negative, shaped);
            if (c.through != 0.0f) {
                for (i = 0u; i < 4u; ++i) {
                    shaped[i] = shaped[i] * c.wet + (points[i] + points[i + 1u]) * c.through;
                }
            }
        }
        gp100_decimate_four_rising_block(ring, samples, audio, count);
        audio += count * 2u;
        frames -= count;
    }
    *upsampler = local;
}
