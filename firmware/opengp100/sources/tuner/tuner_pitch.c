#include "tuner_pitch.h"

#include <math.h>
#include <string.h>

#define HISTORY_MASK (GP100_TUNER_PITCH_HISTORY - 1u)
#define FIRST_SAMPLES 256u          /* 23 ms after the attack: the first look */
#define SILENCE_ENERGY 2.5e-9f      /* mean square of a hop: -86 dB full scale */
#define QUIET_ENERGY 1.0e-5f        /* -50 dB: below this it can be hum instead of a string */
#define FADED 3.0e-5f               /* a note 45 dB below its loudest is over */
#define MUCH_FADED 3.0e-2f          /* 15 dB below: what does not fit the note may be hum */
#define ATTACK_RATIO 3.0f           /* a hop this much stronger than the ones before it is a new note */
#define RESTART_RATIO 12.0f
#define CLEAR 0.80f                 /* similarity one period later; 1 = the same */
#define FIRST_PEAK 0.90f            /* the shortest lag that is nearly as similar as the best one is the period */
#define PERIODS 8.0f                /* at least this much of a known note; more once it has lasted */
#define SHORTEST_WINDOW 384u
#define LONG_WINDOW 1024u
#define TWO_PI 6.28318530718f

/* Butterworth, second order each, 44.1 kHz: high-pass 20 Hz, then a fourth-order low-pass at 1500 Hz. */
typedef struct {
    float b0, b1, b2, a1, a2;
} section_t;
static const section_t sections[3] = {
    {0.997987116f, -1.995974231f, 0.997987116f, -1.995970180f, 0.995978283f},
    {0.009511299f, 0.019022598f, 0.009511299f, -1.634270817f, 0.672316012f},
    {0.010521074f, 0.021042148f, 0.010521074f, -1.807774542f, 0.849858837f},
};

void gp100_tuner_pitch_reset(gp100_tuner_pitch_t *pitch)
{
    memset(pitch, 0, sizeof(*pitch));
}

void gp100_tuner_pitch_feed(gp100_tuner_pitch_t *pitch, const float *samples, size_t frames, size_t stride)
{
    uint32_t written = pitch->written;

    for (size_t frame = 0u; frame < frames; ++frame) {
        float x = samples[frame * stride];

        for (size_t i = 0u; i < 3u; ++i) {
            const section_t *s = &sections[i];
            float *z = pitch->filter[i];
            const float y = s->b0 * x + z[0];

            z[0] = s->b1 * x - s->a1 * y + z[1];
            z[1] = s->b2 * x - s->a2 * y;
            x = y;
        }
        if (++pitch->phase == GP100_TUNER_PITCH_DECIMATION) {
            pitch->phase = 0u;
            pitch->history[written++ & HISTORY_MASK] = x;
        }
    }
    pitch->written = written;
}

static float dot(const float *a, const float *b, size_t count)
{
    float s0 = 0.0f;
    float s1 = 0.0f;
    float s2 = 0.0f;
    float s3 = 0.0f;
    size_t i = 0u;

    for (; i + 4u <= count; i += 4u) {
        s0 += a[i] * b[i];
        s1 += a[i + 1u] * b[i + 1u];
        s2 += a[i + 2u] * b[i + 2u];
        s3 += a[i + 3u] * b[i + 3u];
    }
    for (; i < count; ++i) {
        s0 += a[i] * b[i];
    }
    return s0 + s1 + s2 + s3;
}

/* similarity[lag] = 2 sum(x[n] x[n + lag]) / sum(x[n]^2 + x[n + lag]^2) over `width` samples: 1 where the signal repeats. */
static void compare(float *similarity, const float *x, size_t width, size_t lags)
{
    const float energy = dot(x, x, width);
    float shifted = energy;

    similarity[0] = 1.0f;
    for (size_t lag = 1u; lag <= lags; ++lag) {
        shifted += x[width + lag - 1u] * x[width + lag - 1u] - x[lag - 1u] * x[lag - 1u];
        const float sum = energy + shifted;
        similarity[lag] = sum > 0.0f ? 2.0f * dot(x, x + lag, width) / sum : 0.0f;
    }
}

/* Top of the parabola through a peak and its neighbours: the lag between the samples, and its height. */
static float peak_position(const float *s, size_t lag, float *height)
{
    const float slope = 0.5f * (s[lag + 1u] - s[lag - 1u]);
    const float bend = s[lag - 1u] - 2.0f * s[lag] + s[lag + 1u];
    float offset = bend < 0.0f ? -slope / bend : 0.0f;

    offset = offset > 0.5f ? 0.5f : offset < -0.5f ? -0.5f : offset;
    *height = s[lag] + 0.5f * slope * offset;
    return (float)lag + offset;
}

/* The period in samples, or 0. */
static float find_period(const float *s, size_t lags)
{
    float positions[64];
    float heights[64];
    size_t count = 0u;
    size_t lag = 1u;
    float highest = 0.0f;

    while (lag < lags && s[lag] > 0.0f) {       /* the slope down from lag 0 */
        ++lag;
    }
    /* One peak per stretch above zero. */
    while (lag < lags && count < sizeof(heights) / sizeof(heights[0])) {
        size_t best = 0u;

        while (lag < lags && s[lag] <= 0.0f) {
            ++lag;
        }
        for (; lag < lags && s[lag] > 0.0f; ++lag) {
            if (s[lag] > s[lag - 1u] && s[lag] >= s[lag + 1u] && (best == 0u || s[lag] > s[best])) {
                best = lag;
            }
        }
        if (best >= GP100_TUNER_PITCH_MIN_LAG) {
            positions[count] = peak_position(s, best, &heights[count]);
            highest = heights[count] > highest ? heights[count] : highest;
            ++count;
        }
    }
    if (highest < CLEAR) {
        return 0.0f;
    }
    for (size_t i = 0u; i < count; ++i) {
        if (heights[i] >= FIRST_PEAK * highest) {
            return positions[i];
        }
    }
    return 0.0f;
}

/* The strength of one partial and how far its phase runs ahead of `frequency` (cycles per sample) in `shift` samples. */
static float partial_drift(const float *x, size_t count, size_t shift, float frequency, float *power)
{
    const size_t width = count - shift;
    const float step_re = cosf(TWO_PI * frequency);
    const float step_im = -sinf(TWO_PI * frequency);
    const float hann_re = cosf(TWO_PI / (float)width);
    const float hann_im = sinf(TWO_PI / (float)width);
    float re = 1.0f;
    float im = 0.0f;
    float c = hann_re;                          /* cos and sin of the window's own turn, half a sample in */
    float s = hann_im;
    float sum[4] = {0.0f, 0.0f, 0.0f, 0.0f};

    for (size_t i = 0u; i < width; ++i) {
        const float window = 1.0f - c;
        const float a = window * x[i];
        const float b = window * x[i + shift];
        float next;

        sum[0] += a * re;
        sum[1] += a * im;
        sum[2] += b * re;
        sum[3] += b * im;
        next = re * step_re - im * step_im;
        im = re * step_im + im * step_re;
        re = next;
        next = c * hann_re - s * hann_im;
        s = c * hann_im + s * hann_re;
        c = next;
    }
    /* Both sums turn with the oscillator's phase at their first sample; the second one started `shift` samples later. */
    const float turn = TWO_PI * (frequency * (float)shift - floorf(frequency * (float)shift));
    const float later_re = sum[2] * cosf(turn) + sum[3] * sinf(turn);
    const float later_im = sum[3] * cosf(turn) - sum[2] * sinf(turn);

    *power = sum[0] * sum[0] + sum[1] * sum[1] + sum[2] * sum[2] + sum[3] * sum[3];
    return atan2f(later_im * sum[0] - later_re * sum[1], later_re * sum[0] + later_im * sum[1]) / TWO_PI;
}

/* A string's overtones are a little sharp (more so the higher they are), and they pull the period with them. The note is
 * the fundamental: its frequency is how fast its phase moves on between two looks a quarter of the window apart. A bass
 * string's fundamental can be faint, so the second and third partial help out as far as they are the stronger ones.
 * 0 when none of the three is there: a fading note mixed with hum repeats at a period that is neither's. */
static float refine_period(const float *x, size_t count, float period)
{
    const size_t shift = count / 4u;
    float frequency = 0.0f;
    float weight = 0.0f;

    for (unsigned partial = 1u; partial <= 3u; ++partial) {
        const float expected = (float)partial / period;
        float power;
        float drift;

        if (expected > 0.25f) {
            break;
        }
        drift = partial_drift(x, count, shift, expected, &power) / (float)shift;
        /* A real partial is within 1 % of its place. */
        if (fabsf(drift) < 0.01f * expected) {
            power /= (float)(partial * partial);
            frequency += power * (expected + drift) / (float)partial;
            weight += power;
        }
    }
    return weight > 0.0f ? weight / frequency : 0.0f;
}

/* What a pickup hears while no string sounds loud enough: the mains (50 or 60 Hz and the first overtones), or, under a
 * note that fades, a mix of both that repeats at some multiple of the note's period. The pitch the note had is fine. */
static bool is_leftover(float period, float heard)
{
    const float hz = (float)GP100_TUNER_PITCH_RATE_HZ / period;

    if (heard > 0.0f) {
        if (fabsf(period - heard) < 0.03f * heard) {
            return false;
        }
        if (period > heard) {
            return true;
        }
    }
    for (unsigned overtone = 1u; overtone <= 4u; ++overtone) {
        const float base = hz / (float)overtone;
        if (fabsf(base - 50.0f) < 0.7f || fabsf(base - 60.0f) < 0.7f) {
            return true;
        }
    }
    return false;
}

/* Follows the loudness of one hop: where a note begins, and whether it still sounds. */
static void follow_level(gp100_tuner_pitch_t *pitch, uint32_t first, bool *attack)
{
    float energy = 0.0f;
    float before = pitch->hop_energy[0];
    float ratio;

    for (uint32_t i = 0u; i < GP100_TUNER_PITCH_HOP; ++i) {
        const float x = pitch->history[(first + i) & HISTORY_MASK];
        energy += x * x;
    }
    energy /= (float)GP100_TUNER_PITCH_HOP;
    for (size_t i = 1u; i < GP100_TUNER_PITCH_HOPS; ++i) {
        before = pitch->hop_energy[i] > before ? pitch->hop_energy[i] : before;
    }
    memmove(&pitch->hop_energy[1], &pitch->hop_energy[0], (GP100_TUNER_PITCH_HOPS - 1u) * sizeof(float));
    pitch->hop_energy[0] = energy;
    /* The first periods of a low string grow; only a much stronger hop starts it again. */
    ratio = first - pitch->start < GP100_TUNER_PITCH_HOPS * GP100_TUNER_PITCH_HOP ? RESTART_RATIO : ATTACK_RATIO;
    if (energy > SILENCE_ENERGY && energy > ratio * before) {
        pitch->start = first;
        pitch->period = 0.0f;
        pitch->heard = 0.0f;
        pitch->loudest = 0.0f;
        *attack = true;
    }
    pitch->loudest = energy > pitch->loudest ? energy : pitch->loudest;
    before = energy > before ? energy : before;
    pitch->silent = before < SILENCE_ENERGY || before < FADED * pitch->loudest;
}

gp100_tuner_pitch_result_t gp100_tuner_pitch_read(gp100_tuner_pitch_t *pitch, float *hz, bool *attack)
{
    const uint32_t written = pitch->written;
    uint32_t count;
    uint32_t enough;
    bool quiet;

    *attack = false;
    if (written - pitch->analyzed < (pitch->period > 0.0f ? 2u : 1u) * GP100_TUNER_PITCH_HOP) {
        return GP100_TUNER_PITCH_WAIT;
    }
    if (written - pitch->analyzed > GP100_TUNER_PITCH_WINDOW) {     /* the main loop was away for long */
        pitch->analyzed = written - GP100_TUNER_PITCH_HOP;
    }
    while (written - pitch->analyzed >= GP100_TUNER_PITCH_HOP) {
        follow_level(pitch, pitch->analyzed, attack);
        pitch->analyzed += GP100_TUNER_PITCH_HOP;
    }
    if (pitch->silent) {
        pitch->period = 0.0f;
        return GP100_TUNER_PITCH_SILENCE;
    }

    quiet = pitch->hop_energy[0] < QUIET_ENERGY || pitch->hop_energy[0] < MUCH_FADED * pitch->loudest;
    count = pitch->analyzed - pitch->start;
    if (count < FIRST_SAMPLES) {
        return GP100_TUNER_PITCH_UNCLEAR;
    }
    /* The window grows with the note, but only half as fast: the attack, which is a little sharp, falls out of it.
     * Beyond 93 ms it would only show a turn of the tuning peg later. */
    enough = (uint32_t)(PERIODS * pitch->period);
    enough = enough < SHORTEST_WINDOW ? SHORTEST_WINDOW : enough;
    enough = enough < LONG_WINDOW && enough < count / 2u ? (count / 2u < LONG_WINDOW ? count / 2u : LONG_WINDOW) : enough;
    count = pitch->period > 0.0f && count > enough ? enough : count;
    count = count > GP100_TUNER_PITCH_WINDOW ? GP100_TUNER_PITCH_WINDOW : count;
    count &= ~7u;
    /* The newest samples in order. What the callback adds meanwhile overwrites samples older than the longest window. */
    for (uint32_t i = 0u; i < count; ++i) {
        pitch->window[i] = pitch->history[(pitch->analyzed - count + i) & HISTORY_MASK];
    }
    /* Twice the longest period is enough to find the note; the whole window then says how high it is exactly. */
    const size_t compared = count > 2u * GP100_TUNER_PITCH_MAX_LAG ? 2u * GP100_TUNER_PITCH_MAX_LAG : count;
    const size_t lags = compared / 2u;
    compare(pitch->similarity, pitch->window + (count - compared), lags, lags);
    pitch->period = find_period(pitch->similarity, lags);
    if (!(pitch->period > 0.0f)) {
        /* A steady note that stops repeating: another string was struck, no louder than this one. */
        if (pitch->heard > 0.0f && !quiet && pitch->analyzed - pitch->start > GP100_TUNER_PITCH_HISTORY) {
            pitch->heard = 0.0f;
            pitch->start = pitch->analyzed - 2u * GP100_TUNER_PITCH_HOP;
            *attack = true;
        }
        return GP100_TUNER_PITCH_UNCLEAR;
    }
    pitch->period = refine_period(pitch->window, count, pitch->period);
    if (!(pitch->period > 0.0f)) {
        return GP100_TUNER_PITCH_UNCLEAR;
    }
    *hz = (float)GP100_TUNER_PITCH_RATE_HZ / pitch->period;
    if (quiet && is_leftover(pitch->period, pitch->heard)) {
        pitch->period = 0.0f;
        return GP100_TUNER_PITCH_SILENCE;
    }
    pitch->heard = pitch->period;
    return GP100_TUNER_PITCH_FOUND;
}
