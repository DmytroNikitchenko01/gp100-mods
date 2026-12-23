#ifndef GP100_DECIMATION_INTERNAL_H
#define GP100_DECIMATION_INTERNAL_H

#include <stddef.h>
#include <string.h>

/* The 40-tap reconstruction filter shared by the factory waveshapers.
 * Supply four oversampled values from oldest to newest. */
static inline float gp100_decimate_four(float history[40],
                                             const float samples[4])
{
    static const float coefficients[40] = {
        -0.0011f, -0.0007f, 0.0001f, 0.0015f, 0.0032f,
        0.0048f, 0.0053f, 0.0034f, -0.0016f, -0.0092f,
        -0.0175f, -0.0233f, -0.0227f, -0.0123f, 0.0097f,
        0.0421f, 0.0807f, 0.1193f, 0.1504f, 0.1678f,
        0.1678f, 0.1504f, 0.1193f, 0.0807f, 0.0421f,
        0.0097f, -0.0123f, -0.0227f, -0.0233f, -0.0175f,
        -0.0092f, -0.0016f, 0.0034f, 0.0053f, 0.0048f,
        0.0032f, 0.0015f, 0.0001f, -0.0007f, -0.0011f
    };
    float output = 0.0f;
    size_t index;

    memmove(&history[4], history, 36u * sizeof(float));
    for (index = 0u; index < 4u; ++index) {
        history[index] = samples[3u - index];
    }
    for (index = 40u; index > 0u; --index) {
        output += history[index - 1u] * coefficients[index - 1u];
    }
    return output;
}

/* The same 40-value history without the 36-float shift per input sample: every value is stored twice, at k and
 * k + 40, so the newest 40 values are always contiguous, newest first, in data[position .. position + 39].
 * All zero (memset) is the empty history. */
typedef struct gp100_fir40_ring {
    float data[80];
    unsigned position;
} gp100_fir40_ring_t;

/* Store four oversampled values (oldest to newest). Returns the window, newest first: exactly what history[]
 * holds in gp100_decimate_four after its shift. */
static inline const float *gp100_fir40_push_four(gp100_fir40_ring_t *ring,
                                                 const float samples[4])
{
    unsigned position = ring->position >= 4u ? ring->position - 4u
                                             : ring->position + 36u;
    size_t index;

    for (index = 0u; index < 4u; ++index) {
        ring->data[position + index] = samples[3u - index];
        ring->data[position + index + 40u] = samples[3u - index];
    }
    ring->position = position;
    return &ring->data[position];
}

/* gp100_decimate_four on a ring: the same products added in the same order, so the same result. */
static inline float gp100_decimate_four_ring(gp100_fir40_ring_t *ring,
                                             const float samples[4])
{
    static const float coefficients[40] = {
        -0.0011f, -0.0007f, 0.0001f, 0.0015f, 0.0032f,
        0.0048f, 0.0053f, 0.0034f, -0.0016f, -0.0092f,
        -0.0175f, -0.0233f, -0.0227f, -0.0123f, 0.0097f,
        0.0421f, 0.0807f, 0.1193f, 0.1504f, 0.1678f,
        0.1678f, 0.1504f, 0.1193f, 0.0807f, 0.0421f,
        0.0097f, -0.0123f, -0.0227f, -0.0233f, -0.0175f,
        -0.0092f, -0.0016f, 0.0034f, 0.0053f, 0.0048f,
        0.0032f, 0.0015f, 0.0001f, -0.0007f, -0.0011f
    };
    const float *history = gp100_fir40_push_four(ring, samples);
    float output = 0.0f;
    size_t index;

    /* Constant offsets instead of a 5-instruction loop per tap. */
    #pragma GCC unroll 40
    for (index = 40u; index > 0u; --index) {
        output += history[index - 1u] * coefficients[index - 1u];
    }
    return output;
}

#endif
