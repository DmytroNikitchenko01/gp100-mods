#include "strum_pitch.h"

#include <math.h>
#include <stddef.h>
#include <string.h>

#define PI 3.14159265359f
#define HISTORY_MASK (GP100_STRUM_HISTORY - 1u)
#define HIGHEST_HZ 1350.0f       /* above it the tuner's low-pass takes the partials away */
#define QUIET 1.0e-7f            /* mean square of the look: -70 dB full scale */
#define STOPPED 0.03f            /* power at the end of the look beside that of its first quarter: strings let ring keep a tenth or more */
#define SOUNDING_DB (-15.0f)
#define ALONE 0.004f             /* -24 dB beside the loudest string; strings that rang had -15 dB or more, all but some of the two highest */
#define ALONE_HZ 8.0f            /* two partials nearer than this run into each other under the window */
#define COARSE_CENTS 3.0f
#define COARSE_ROUNDS 3u         /* the first one with the strings before it only */
#define FINE_ROUNDS 2u
#define FINE_CENTS 1.5f
#define FINE_RANGE 7.5f
#define USUAL_STIFFNESS 1.0e-4f  /* f(h) = h f sqrt(1 + stiffness h^2) */
#define RIDGE 1.0e-3f            /* keeps two partials at the same place from cancelling each other */
#define ALL_PARTIALS GP100_STRUM_ALL_PARTIALS
#define KERNEL_STEPS GP100_STRUM_KERNEL_STEPS
#define KERNEL_REACH GP100_STRUM_KERNEL_REACH
#define HEARD 0.01f           /* power beside the loudest string: a quieter one is not taken out of the others */

static float sinc(float x)
{
    return fabsf(x) < 1.0e-4f ? 1.0f : sinf(PI * x) / (PI * x);
}

/* The product of two partials under the squared Hann window, 1 for the same one; `apart` in 1 / length of the window. */
static void make_kernel(float *kernel)
{
    for (uint32_t i = 0u; i < KERNEL_STEPS * KERNEL_REACH + 2u; ++i) {
        const float u = (float)i / (float)KERNEL_STEPS;

        kernel[i] = (0.375f * sinc(u) + 0.25f * (sinc(u - 1.0f) + sinc(u + 1.0f)) +
                     0.0625f * (sinc(u - 2.0f) + sinc(u + 2.0f))) / 0.375f;
    }
}

static float product(const float *kernel, float hz_a, float hz_b)
{
    const float apart = fabsf(hz_a - hz_b) * ((float)GP100_STRUM_WINDOW / GP100_STRUM_RATE_HZ) * (float)KERNEL_STEPS;
    const uint32_t i = (uint32_t)apart;

    return i >= KERNEL_STEPS * KERNEL_REACH ? 0.0f : kernel[i] + (apart - (float)i) * (kernel[i + 1u] - kernel[i]);
}

static float partial_hz(const gp100_strum_t *strum, uint32_t string, uint32_t partial, float cents, float stiffness)
{
    const float h = (float)(partial + 1u);

    return strum->hz[string] * exp2f(cents / 1200.0f) * h * sqrtf((1.0f + stiffness * h * h) / (1.0f + stiffness));
}

/* The spectrum of the windowed sound at `hz`, from the blocks around the nearest partial. */
static void spectrum(const gp100_strum_t *strum, uint32_t string, uint32_t partial, float hz, float out[2])
{
    const float (*part)[2] = strum->part[string][partial];
    const float turn = 2.0f * PI * (hz - strum->part_hz[string][partial]) / GP100_STRUM_RATE_HZ;
    const float step_c = cosf(turn * (float)GP100_STRUM_BLOCK);
    const float step_s = -sinf(turn * (float)GP100_STRUM_BLOCK);
    const float start = 0.5f * (float)(GP100_STRUM_WINDOW - GP100_STRUM_BLOCK) * turn;
    float c = cosf(start);
    float s = sinf(start);
    float re = 0.0f;
    float im = 0.0f;
    const float lost = 1.0f / sinc(turn * (float)GP100_STRUM_BLOCK / (2.0f * PI));

    for (uint32_t i = 0u; i < GP100_STRUM_BLOCKS; ++i) {
        const float next = c * step_c - s * step_s;

        re += part[i][0] * c - part[i][1] * s;
        im += part[i][0] * s + part[i][1] * c;
        s = c * step_s + s * step_c;
        c = next;
    }
    out[0] = re * lost;
    out[1] = im * lost;
}

/* In place; only the lower half is read and written. */
static void cholesky(float *m, uint32_t size, uint32_t stride)
{
    for (uint32_t j = 0u; j < size; ++j) {
        float *row = m + j * stride;
        float diagonal = row[j];

        for (uint32_t k = 0u; k < j; ++k) {
            diagonal -= row[k] * row[k];
        }
        row[j] = 1.0f / sqrtf(diagonal > 1.0e-6f ? diagonal : 1.0e-6f);
        for (uint32_t i = j + 1u; i < size; ++i) {
            float *below = m + i * stride;
            float sum = below[j];

            for (uint32_t k = 0u; k < j; ++k) {
                sum -= below[k] * row[k];
            }
            below[j] = sum * row[j];
        }
    }
}

static void gather_others(gp100_strum_t *strum, uint32_t string, uint32_t known)
{
    float loudest = 0.0f;

    for (uint32_t s = 0u; s < known; ++s) {
        loudest = strum->score[s] > loudest ? strum->score[s] : loudest;
    }
    strum->other_count = 0u;
    for (uint32_t s = 0u; s < known; ++s) {
        for (uint32_t p = 0u; s != string && strum->score[s] >= HEARD * loudest && p < strum->partial_count[s]; ++p) {
            const uint32_t n = strum->other_count++;

            strum->other_hz[n] = partial_hz(strum, s, p, strum->cents[s], strum->stiffness[s]);
            spectrum(strum, s, p, strum->other_hz[n], strum->other_value[n]);
            for (uint32_t i = 0u; i < n; ++i) {
                strum->other_lower[n][i] = product(strum->kernel, strum->other_hz[n], strum->other_hz[i]);
            }
            strum->other_lower[n][n] = 1.0f + RIDGE;
        }
    }
    cholesky(&strum->other_lower[0][0], strum->other_count, ALL_PARTIALS);
    for (uint32_t i = 0u; i < strum->other_count; ++i) {
        for (uint32_t c = 0u; c < 2u; ++c) {
            float sum = strum->other_value[i][c];

            for (uint32_t k = 0u; k < i; ++k) {
                sum -= strum->other_lower[i][k] * strum->other_value[k][c];
            }
            strum->other_value[i][c] = sum * strum->other_lower[i][i];
        }
    }
}

/* How much of the sound the string explains when it is `cents` off, beside what the others explain. */
static float explains(gp100_strum_t *strum, uint32_t string, float cents, float stiffness)
{
    const uint32_t count = strum->partial_count[string];
    float hz[GP100_STRUM_PARTIALS];
    float (*const across)[ALL_PARTIALS] = strum->across;
    float own[GP100_STRUM_PARTIALS][GP100_STRUM_PARTIALS];
    float value[GP100_STRUM_PARTIALS][2];
    float score = 0.0f;

    for (uint32_t p = 0u; p < count; ++p) {
        uint32_t first = strum->other_count;

        hz[p] = partial_hz(strum, string, p, cents, stiffness);
        spectrum(strum, string, p, hz[p], value[p]);
        for (uint32_t i = 0u; i < strum->other_count; ++i) {
            float sum = product(strum->kernel, hz[p], strum->other_hz[i]);

            if (first == strum->other_count && sum == 0.0f) {
                across[p][i] = 0.0f;
                continue;
            }
            first = i < first ? i : first;
            for (uint32_t k = first; k < i; ++k) {
                sum -= strum->other_lower[i][k] * across[p][k];
            }
            across[p][i] = sum * strum->other_lower[i][i];
            value[p][0] -= across[p][i] * strum->other_value[i][0];
            value[p][1] -= across[p][i] * strum->other_value[i][1];
        }
        for (uint32_t q = 0u; q <= p; ++q) {
            float sum = p == q ? 1.0f + RIDGE : product(strum->kernel, hz[p], hz[q]);

            for (uint32_t i = first; i < strum->other_count; ++i) {
                sum -= across[p][i] * across[q][i];
            }
            own[p][q] = sum;
        }
    }
    cholesky(&own[0][0], count, GP100_STRUM_PARTIALS);
    for (uint32_t p = 0u; p < count; ++p) {
        for (uint32_t c = 0u; c < 2u; ++c) {
            float sum = value[p][c];

            for (uint32_t k = 0u; k < p; ++k) {
                sum -= own[p][k] * value[k][c];
            }
            value[p][c] = sum * own[p][p];
            score += value[p][c] * value[p][c];
        }
    }
    return score;
}

/* The best place between `from` and `to`, between the steps by a parabola. */
static float search(gp100_strum_t *strum, uint32_t string, float from, float to, float step, float stiffness, float *best_score)
{
    float last = 0.0f;
    float best = -1.0f;
    float place = from;
    float around[2] = {0.0f, 0.0f};
    bool next = false;

    for (float cents = from; cents <= to + 0.01f; cents += step) {
        const float score = explains(strum, string, cents, stiffness);

        if (next) {
            around[1] = score;
            next = false;
        }
        if (score > best) {
            best = score;
            place = cents;
            around[0] = last;
            around[1] = 0.0f;
            next = true;
        }
        last = score;
    }
    *best_score = best;
    if (around[0] > 0.0f && around[1] > 0.0f) {
        const float bend = around[0] - 2.0f * best + around[1];

        place += bend < 0.0f ? 0.5f * step * (around[0] - around[1]) / bend : 0.0f;
    }
    return place;
}

/* The sound around the string's partials, shifted down to 0 Hz. */
static void split(gp100_strum_t *strum, uint32_t string)
{
    for (uint32_t p = 0u; p < strum->partial_count[string]; ++p) {
        const float hz = partial_hz(strum, string, p, 0.0f, USUAL_STIFFNESS);
        const float turn = 2.0f * PI * hz / GP100_STRUM_RATE_HZ;
        const float step_c = cosf(turn);
        const float step_s = -sinf(turn);
        const float *x = strum->sound;

        strum->part_hz[string][p] = hz;
        for (uint32_t block = 0u; block < GP100_STRUM_BLOCKS; ++block) {
            /* Begun anew for every block: the rounding of a long row of turns would be heard as noise. */
            const float turns = ((float)(block * GP100_STRUM_BLOCK) - 0.5f * (float)(GP100_STRUM_WINDOW - 1u)) * hz / GP100_STRUM_RATE_HZ;
            const float at = -2.0f * PI * (turns - floorf(turns));
            float c = cosf(at);
            float s = sinf(at);
            float re = 0.0f;
            float im = 0.0f;

            for (uint32_t i = 0u; i < GP100_STRUM_BLOCK; ++i) {
                const float turned = c * step_c - s * step_s;

                re += *x * c;
                im += *x * s;
                s = c * step_s + s * step_c;
                c = turned;
                ++x;
            }
            strum->part[string][p][block][0] = re;
            strum->part[string][p][block][1] = im;
        }
    }
}

void gp100_strum_reset(gp100_strum_t *strum)
{
    memset(strum, 0, offsetof(gp100_strum_t, sound));
    make_kernel(strum->kernel);
}

void gp100_strum_take(gp100_strum_t *strum, const gp100_tuner_pitch_t *pitch, bool attack)
{
    const uint32_t end = pitch->written;

    if (end - strum->taken > GP100_TUNER_PITCH_HISTORY - 64u) {      /* the tuner was opened anew, or the main loop was away for long */
        strum->taken = end & ~1u;
        strum->picked = false;
        strum->step = 0u;
    }
    /* Strings that beat with each other rise again, which the tuner takes for a new pick. While the first look at a strum still collects its
     * sound that does not count: it would begin anew, and a strum could end without an answer. A look under way has its sound already. */
    if (attack && !(strum->picked && strum->since_pick >= GP100_STRUM_AFTER_PICK && strum->since_pick < GP100_STRUM_AFTER_PICK + GP100_STRUM_WINDOW)) {
        strum->picked = true;
        strum->since_pick = 0u;
        strum->since_look = GP100_STRUM_AGAIN;
    }
    while (end - strum->taken >= 2u) {
        strum->history[strum->written++ & HISTORY_MASK] = pitch->history[strum->taken & (GP100_TUNER_PITCH_HISTORY - 1u)];
        strum->taken += 2u;
        ++strum->since_pick;
        ++strum->since_look;
    }
}

static bool begin(gp100_strum_t *strum, const float *hz, uint8_t string_count)
{
    const uint32_t from = strum->written - GP100_STRUM_WINDOW;
    float energy = 0.0f;
    float early = 0.0f;
    float late = 0.0f;

    strum->since_look = 0u;
    for (uint32_t i = 0u; i < GP100_STRUM_WINDOW; ++i) {
        const float x = strum->history[(from + i) & HISTORY_MASK];
        const float hann = 0.5f - 0.5f * cosf(2.0f * PI * ((float)i + 0.5f) / (float)GP100_STRUM_WINDOW);

        energy += x * x;
        early += i < GP100_STRUM_WINDOW / 4u ? x * x : 0.0f;
        late += i >= GP100_STRUM_WINDOW - GP100_STRUM_WINDOW / 16u ? 4.0f * x * x : 0.0f;
        strum->sound[i] = x * hann * hann;
    }
    if (energy < QUIET * (float)GP100_STRUM_WINDOW || late < STOPPED * early) {   /* a hand on the strings: what was found stays */
        strum->picked = false;
        return false;
    }
    strum->string_count = string_count;
    for (uint32_t s = 0u; s < string_count; ++s) {
        const uint32_t fit = (uint32_t)(HIGHEST_HZ / hz[s]);

        strum->hz[s] = hz[s];
        strum->partial_count[s] = (uint8_t)(fit > GP100_STRUM_PARTIALS ? GP100_STRUM_PARTIALS : fit < 1u ? 1u : fit);
        strum->cents[s] = 0.0f;
        strum->stiffness[s] = USUAL_STIFFNESS;
    }
    return true;
}

/* The power of the string's partials that no louder string has near the same place, or -1 when it has fewer than two of them. The sound of
 * one string can pass for partials of another (B3 is the third of E2), but not for the ones between them. */
static float alone(const gp100_strum_t *strum, uint32_t string)
{
    float power = 0.0f;
    uint32_t found = 0u;

    for (uint32_t p = 0u; p < strum->partial_count[string]; ++p) {
        const float hz = partial_hz(strum, string, p, strum->cents[string], strum->stiffness[string]);
        bool shared = false;
        float value[2];

        for (uint32_t s = 0u; s < strum->string_count && !shared; ++s) {
            for (uint32_t q = 0u; strum->score[s] > strum->score[string] && q < strum->partial_count[s] && !shared; ++q) {
                shared = fabsf(partial_hz(strum, s, q, strum->cents[s], strum->stiffness[s]) - hz) < ALONE_HZ;
            }
        }
        if (!shared) {
            spectrum(strum, string, p, hz, value);
            power += value[0] * value[0] + value[1] * value[1];
            ++found;
        }
    }
    return found < 2u ? -1.0f : power;
}

bool gp100_strum_step(gp100_strum_t *strum, const float *hz, uint8_t string_count, gp100_strum_result_t *result)
{
    static const float stiffnesses[] = {0.3e-4f, 0.7e-4f, 1.2e-4f, 2.0e-4f, 3.2e-4f};
    uint32_t work = strum->step;
    const uint32_t count = strum->string_count;
    uint32_t round;
    uint32_t string;

    if (work == 0u) {
        if (strum->picked && string_count != 0u && string_count <= GP100_STRUM_STRINGS && strum->since_look >= GP100_STRUM_AGAIN &&
            strum->since_pick >= GP100_STRUM_AFTER_PICK + GP100_STRUM_WINDOW) {
            if (begin(strum, hz, string_count)) {
                strum->step = 1u;
            }
        }
        return false;
    }
    --work;
    ++strum->step;
    if (work < count) {
        split(strum, work);
        return false;
    }
    work -= count;
    string = work % count;
    round = work / count;
    gather_others(strum, string, round == 0u ? string : count);
    if (round < COARSE_ROUNDS) {
        strum->cents[string] = search(strum, string, -GP100_STRUM_RANGE_CENTS, GP100_STRUM_RANGE_CENTS, COARSE_CENTS,
                                      strum->stiffness[string], &strum->score[string]);
    } else {
        const float around = strum->cents[string];
        float best = -1.0f;

        for (uint32_t i = 0u; i < sizeof(stiffnesses) / sizeof(stiffnesses[0]); ++i) {
            float score;
            const float cents = search(strum, string, around - FINE_RANGE, around + FINE_RANGE, FINE_CENTS, stiffnesses[i], &score);

            if (score > best) {
                best = score;
                strum->cents[string] = cents;
                strum->stiffness[string] = stiffnesses[i];
            }
        }
        strum->score[string] = best;
    }
    if (string + 1u < count || round + 1u < COARSE_ROUNDS + FINE_ROUNDS) {
        return false;
    }
    strum->step = 0u;
    result->string_count = (uint8_t)count;
    result->sounding = 0u;
    {
        float loudest = 1.0e-12f;

        for (uint32_t s = 0u; s < count; ++s) {
            loudest = strum->score[s] > loudest ? strum->score[s] : loudest;
        }
        for (uint32_t s = 0u; s < count; ++s) {
            result->cents[s] = strum->cents[s];
            result->level[s] = 10.0f * log10f(strum->score[s] / loudest + 1.0e-9f);
            if (result->level[s] > SOUNDING_DB) {
                const float own = alone(strum, s);

                result->sounding |= (uint8_t)((own < 0.0f || own > ALONE * loudest ? 1u : 0u) << s);
            }
        }
    }
    return true;
}
