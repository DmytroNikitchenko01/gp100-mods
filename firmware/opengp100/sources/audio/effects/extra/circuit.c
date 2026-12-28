#include "audio/effects/extra/circuit.h"

#include <math.h>
#include <stdint.h>
#include <string.h>

#include "audio/dsp/knob_follow_internal.h"

gp100_circuit_filter_t gp100_circuit_bilinear(const float b[3], const float a[3])
{
    const float k = 88200.0f;
    const float b1 = b[1] * k, b2 = b[2] * k * k, a1 = a[1] * k, a2 = a[2] * k * k;
    const float scale = 1.0f / (a[0] + a1 + a2);

    return (gp100_circuit_filter_t){(b[0] + b1 + b2) * scale, 2.0f * (b[0] - b2) * scale, (b[0] - b1 + b2) * scale,
                                    2.0f * (a[0] - a2) * scale, (a[0] - a1 + a2) * scale};
}

void gp100_circuit_filter(const gp100_circuit_filter_t *filter, float memory[2], float *audio, size_t frames)
{
    const gp100_circuit_filter_t f = *filter;
    float s1 = memory[0], s2 = memory[1];

    for (size_t i = 0u; i < frames; ++i) {
        const float in = audio[2u * i];
        const float out = f.b0 * in + s1;
        s1 = f.b1 * in - f.a1 * out + s2;
        s2 = f.b2 * in - f.a2 * out;
        audio[2u * i] = out;
    }
    memory[0] = s1;
    memory[1] = s2;
}

/* All currents are in units of volts over the resistor. With i = g v + s for a leg, a pot's legs together draw G v + S from the
 * op-amp's inputs, 1 - x of it from the + side and x from the feedback. */
void gp100_circuit_mix_set(gp100_circuit_mix_t *mix, const float turned[GP100_CIRCUIT_POTS])
{
    float below = 1.0f;

    for (unsigned pot = 0u; pot < GP100_CIRCUIT_POTS; ++pot) {
        const float x = turned[pot], series = mix->pot_ratio * x * (1.0f - x);
        float g = 0.0f;

        for (unsigned leg = 0u; leg < mix->leg_count; ++leg) {
            g += (leg != 0u) == (pot != 0u) ? mix->legs[leg]->b0 : 0.0f;
        }
        mix->series[pot] = series;
        mix->loading[pot] = 1.0f / (1.0f + series * g);
        mix->cut[pot] = 1.0f - x;
        mix->boost[pot] = x;
        below += (1.0f - x) * g * mix->loading[pot];
    }
    mix->divide = 1.0f / below;
}

static inline __attribute__((always_inline)) void run_mix(const gp100_circuit_mix_t *mix, float memory[GP100_CIRCUIT_LEGS][2],
                                                           float *audio, size_t frames, unsigned legs)
{
    const float take0 = mix->cut[0] * mix->loading[0], take1 = mix->cut[1] * mix->loading[1], divide = mix->divide;
    const float series0 = mix->series[0], series1 = mix->series[1], loading0 = mix->loading[0], loading1 = mix->loading[1];
    const float boost0 = mix->boost[0], boost1 = mix->boost[1];
    gp100_circuit_filter_t f[GP100_CIRCUIT_LEGS];
    float s1[GP100_CIRCUIT_LEGS], s2[GP100_CIRCUIT_LEGS];

    #pragma GCC unroll 3
    for (unsigned leg = 0u; leg < legs; ++leg) {
        f[leg] = *mix->legs[leg];
        s1[leg] = memory[leg][0];
        s2[leg] = memory[leg][1];
    }
    for (size_t i = 0u; i < frames; ++i) {
        const float waiting1 = legs == 3u ? s1[1] + s1[2] : s1[1];
        const float in = (audio[2u * i] - take0 * s1[0] - take1 * waiting1) * divide;
        const float wiper0 = (in - series0 * s1[0]) * loading0, wiper1 = (in - series1 * waiting1) * loading1;
        float current1 = 0.0f, current0 = 0.0f;

        #pragma GCC unroll 3
        for (unsigned leg = 0u; leg < legs; ++leg) {
            const float v = leg == 0u ? wiper0 : wiper1;
            const float out = f[leg].b0 * v + s1[leg];

            s1[leg] = f[leg].b1 * v - f[leg].a1 * out + s2[leg];
            s2[leg] = f[leg].b2 * v - f[leg].a2 * out;
            if (leg == 0u) {
                current0 = out;
            } else {
                current1 += out;
            }
        }
        audio[2u * i] = in + boost0 * current0 + boost1 * current1;
    }
    #pragma GCC unroll 3
    for (unsigned leg = 0u; leg < legs; ++leg) {
        memory[leg][0] = s1[leg];
        memory[leg][1] = s2[leg];
    }
}

void gp100_circuit_mix(const gp100_circuit_mix_t *mix, float memory[GP100_CIRCUIT_LEGS][2], float *audio, size_t frames)
{
    if (mix->leg_count == 3u) {
        run_mix(mix, memory, audio, frames, 3u);
    } else {
        run_mix(mix, memory, audio, frames, 2u);
    }
}

void gp100_circuit_curve(const gp100_circuit_curve_t *curve, float *points, size_t count)
{
    const float half_linear = 0.5f * curve->linear, slope = curve->slope, weight = curve->weight, even = curve->even;
    const float limit = curve->limit;
    float x = fminf(fmaxf(points[0], -limit), limit);
    float u = x * slope;
    float root = sqrtf(1.0f + u * u);

    for (size_t i = 0u; i < count; ++i) {
        const float next = fminf(fmaxf(points[i + 1u], -limit), limit);
        const float next_u = next * slope;
        const float next_root = sqrtf(1.0f + next_u * next_u);
        const float sum = root + next_root;
        const float both = root * next_root;

        /* The odd term's mean is exact, (u + u') / (r + r'); the even one's is that of its two ends. */
        points[i] = half_linear * (x + next) + even +
            (weight * (u + next_u) * both - 0.5f * even * sum * sum) / (sum * both);
        x = next;
        u = next_u;
        root = next_root;
    }
}

void gp100_circuit_filter_kept(const gp100_circuit_filter_t *filter, const gp100_circuit_filter_t *before,
                               gp100_circuit_kept_t *kept, float *audio, size_t frames)
{
    if (before != NULL) {
        kept->memory[0] += (filter->b1 - before->b1) * kept->in[0] - (filter->a1 - before->a1) * kept->out[0] +
                           (filter->b2 - before->b2) * kept->in[1] - (filter->a2 - before->a2) * kept->out[1];
        kept->memory[1] += (filter->b2 - before->b2) * kept->in[0] - (filter->a2 - before->a2) * kept->out[0];
    }
    kept->in[0] = audio[2u * (frames - 1u)];
    kept->in[1] = audio[2u * (frames - 2u)];
    gp100_circuit_filter(filter, kept->memory, audio, frames);
    kept->out[0] = audio[2u * (frames - 1u)];
    kept->out[1] = audio[2u * (frames - 2u)];
}

bool gp100_circuit_follow(float *now, const float *knobs, size_t count)
{
    bool moved = false;

    for (size_t i = 0u; i < count; ++i) {
        if (now[i] != knobs[i]) {
            now[i] = gp100_knob_follow(now[i], knobs[i]);
            moved = true;
        }
    }
    return moved;
}

static uint32_t word_at(const void *memory, size_t index)
{
    uint32_t word;

    memcpy(&word, (const unsigned char *)memory + index * sizeof(word), sizeof(word));
    return word;
}

size_t gp100_circuit_sides(bool *follows, const void *left, void *right, size_t bytes, const float *audio, size_t frames)
{
    bool same = true;

    /* Bit for bit: 0 and -0 differ. Each loop ends at the first difference, so stereo costs next to nothing. */
    for (size_t i = 0u; i < frames && same; ++i) {
        same = word_at(audio, 2u * i) == word_at(audio, 2u * i + 1u);
    }
    if (!same) {
        if (*follows) {
            memcpy(right, left, bytes);
            *follows = false;
        }
        return 2u;
    }
    if (!*follows) {
        for (size_t i = 0u; i < bytes / sizeof(uint32_t) && same; ++i) {
            same = word_at(left, i) == word_at(right, i);
        }
        *follows = same;
    }
    return *follows ? 1u : 2u;
}
