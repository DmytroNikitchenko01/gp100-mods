#ifndef GP100_EXTRA_CIRCUIT_H
#define GP100_EXTRA_CIRCUIT_H

#include <math.h>
#include <stdbool.h>
#include <stddef.h>

#include "audio/dsp/decimation_internal.h"
#include "audio/dsp/oversample_block.h"

/* What the drives of this folder that follow a circuit have in common: filters from the circuit's own polynomials, the pot between
 * the inputs of an op-amp (Boss's "color mix" and tone controls), and the curve of a diode clipper, four times oversampled.
 * Voltages are those of the pedal, with 1 V at digital full scale. All states are at rest when zero. */

/* b0 + b1/z + b2/z^2 over 1 + a1/z + a2/z^2 */
typedef struct gp100_circuit_filter {
    float b0, b1, b2, a1, a2;
} gp100_circuit_filter_t;

/* (b[0] + b[1] s + b[2] s^2) / (a[0] + a[1] s + a[2] s^2), by the bilinear transform at 44.1 kHz. */
gp100_circuit_filter_t gp100_circuit_bilinear(const float b[3], const float a[3]);

/* Every second value of `audio`, one side of a stereo run, in place. */
void gp100_circuit_filter(const gp100_circuit_filter_t *filter, float memory[2], float *audio, size_t frames);

enum { GP100_CIRCUIT_LEGS = 3, GP100_CIRCUIT_POTS = 2 };

/* Up to two pots between the inputs of an op-amp that has the same resistor before its + input and in its feedback: with the
 * wiper at one end a leg pulls the input down (cut), at the other the feedback (boost), in the middle neither. The legs load each
 * other through the pots, as in the circuit. A leg is a capacitor with a gyrator, or an RC, to ground; its filter gives resistance *
 * its current. The first leg sits on the first pot, the one or two others on the second. */
typedef struct gp100_circuit_mix {
    const gp100_circuit_filter_t *legs[GP100_CIRCUIT_LEGS];
    unsigned leg_count; /* 2 or 3 */
    float pot_ratio;                          /* pot / resistor */
    float loading[GP100_CIRCUIT_POTS];        /* the wiper's voltage: (input - series * the legs' currents) * loading */
    float series[GP100_CIRCUIT_POTS];
    float cut[GP100_CIRCUIT_POTS], boost[GP100_CIRCUIT_POTS];
    float divide;
} gp100_circuit_mix_t;

/* turned[pot]: 0 = full cut, 0.5 = flat, 1 = full boost. */
void gp100_circuit_mix_set(gp100_circuit_mix_t *mix, const float turned[GP100_CIRCUIT_POTS]);
void gp100_circuit_mix(const gp100_circuit_mix_t *mix, float memory[GP100_CIRCUIT_LEGS][2], float *audio, size_t frames);

/* linear * x + weight * u / sqrt(1 + u^2) + even * (1 - 1 / sqrt(1 + u^2)), u = slope * x, x held within +-limit: fits a resistor
 * into a diode pair within a few 10 mV, and with `even` one whose halves differ. */
typedef struct gp100_circuit_curve {
    float linear, weight, slope, even, limit;
} gp100_circuit_curve_t;

/* The mean of the curve along the line from each point to the next, points[0 .. count] -> points[0 .. count - 1]: the harmonics
 * that would fold back are mostly averaged out. */
void gp100_circuit_curve(const gp100_circuit_curve_t *curve, float *points, size_t count);

/* A cheap soft limit for the places where a signal bends rather than snaps: a cubic from slope 1 to `above` or -`below`. */
static inline float gp100_circuit_soft(float x, float above, float below)
{
    const float limit = x > 0.0f ? above : below;
    const float t = fminf(fmaxf(x * (x > 0.0f ? 1.0f / above : 1.0f / below), -1.5f), 1.5f);

    return limit * t * (1.0f - (4.0f / 27.0f) * t * t);
}

/* One side's way up to 176.4 kHz and back. */
typedef struct gp100_circuit_over {
    gp100_upsample_four_t up;
    gp100_fir40_ring_t down;
} gp100_circuit_over_t;

enum { GP100_CIRCUIT_RUN = 16, GP100_CIRCUIT_POINTS = GP100_CIRCUIT_RUN * 4 + 1 };

/* The same for a filter whose numbers move with a knob. Its memory is made of the last two samples times the numbers, so new
 * numbers with the old memory give a jump, a large one where little of a loud input comes out. `before` is the filter of the run before
 * when it was another one, else NULL. At least two frames. */
typedef struct gp100_circuit_kept {
    float memory[2];
    float in[2], out[2];
} gp100_circuit_kept_t;

void gp100_circuit_filter_kept(const gp100_circuit_filter_t *filter, const gp100_circuit_filter_t *before,
                               gp100_circuit_kept_t *kept, float *audio, size_t frames);

/* The knobs' way to where they were turned, a step per run of 16 frames. Whether any moved. */
bool gp100_circuit_follow(float *now, const float *knobs, size_t count);

/* One side of the run, from `gain` on in equal steps. */
static inline void gp100_circuit_gain(float gain, float step, float *audio, size_t frames)
{
    for (size_t i = 0u; i < frames; ++i) {
        gain += step;
        audio[2u * i] *= gain;
    }
}

/* How many sides of the block a drive has to compute: 1 when both hear the same and are in the same state, so that both would give
 * the same to the last bit. Then the right side's state is left behind (`*follows`) and taken from the left one as soon as the two
 * hear different things. After stereo the states meet again when their difference has died away, after 0.1 s to
 * some seconds of playing; two that differ in the last bit can also stay so until the next reset. Until then it is 2.
 * `left` and `right`: all that one side remembers, `bytes` long, a whole number of words. `*follows` starts false. */
size_t gp100_circuit_sides(bool *follows, const void *left, void *right, size_t bytes, const float *audio, size_t frames);

/* With one side computed: the right samples become the left ones. */
static inline void gp100_circuit_copy_side(size_t sides, float *audio, size_t frames)
{
    if (sides == 1u) {
        for (size_t i = 0u; i < frames; ++i) {
            audio[2u * i + 1u] = audio[2u * i];
        }
    }
}

/* Level 0 .. 100 of the drives: 50 = 1, 100 = +12 dB, 0 = silence. */
static inline float gp100_circuit_level(float knob)
{
    return knob * knob * (1.0f / 2500.0f);
}

#endif
