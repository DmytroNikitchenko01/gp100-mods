#include "psyche_delay.h"

#include <math.h>
#include <stddef.h>
#include <string.h>

#define SAMPLE_RATE 44100.0f
#define FRAMES GP100_PSYCHE_DELAY_FRAMES
#define WINDOW_OFFSET 0.4999f /* gains of a head pair add up to just under 1 */
#define WINDOW_MIN_HZ 0.5f
#define READ_REACH 8u /* frames a head reads around its position (stretched kernel) */

enum { DRY, WET, CROSS, FEEDBACK, SPEED_L0, SPEED_L1, SPEED_R, INPUT };

/* Interpolation kernel: three-lobe cubic, x in [0, 3). */
static inline float kernel(float x)
{
    if (x < 1.0f) {
        return (x * 1.3333334f - 2.3333332f) * x * x + 1.0f;
    }
    if (x < 2.0f) {
        return ((3.0f - x * 0.5833333f) * x - 4.9166665f) * x + 2.5f;
    }
    if (x < 3.0f) {
        return ((x * 0.083333336f - 0.6666667f) * x + 1.75f) * x - 1.5f;
    }
    return 0.0f;
}

/* The kernel's three pieces, as in kernel(). */
static inline float kernel0(float x)
{
    return (x * 1.3333334f - 2.3333332f) * x * x + 1.0f;
}

static inline float kernel1(float x)
{
    return ((3.0f - x * 0.5833333f) * x - 4.9166665f) * x + 2.5f;
}

static inline float kernel2(float x)
{
    return ((x * 0.083333336f - 0.6666667f) * x + 1.75f) * x - 1.5f;
}

/* Signal at a fractional distance from the head, with the kernel stretched
 * when the head moves faster than real time so that it does not alias.
 * Away from the ends of the line no tap wraps, and x only grows along each
 * side, so each kernel piece covers one run of taps: the same taps in the
 * same order as calling kernel() per tap. */
static float read_head(const gp100_psyche_delay_t *d, uint32_t base,
                       float frac, float scale, unsigned channel)
{
    float acc = 0.0f;
    float x = frac * scale;

    if (base >= READ_REACH && base + READ_REACH < FRAMES) {
        const float *ahead = &d->line[base + 1u][channel];
        const float *behind = &d->line[base][channel];

        while (x < 1.0f) {
            acc += kernel0(x) * *ahead;
            ahead += 2;
            x += scale;
        }
        while (x < 2.0f) {
            acc += kernel1(x) * *ahead;
            ahead += 2;
            x += scale;
        }
        while (x < 3.0f) {
            acc += kernel2(x) * *ahead;
            ahead += 2;
            x += scale;
        }
        x = (1.0f - frac) * scale;
        while (x < 1.0f) {
            acc += kernel0(x) * *behind;
            behind -= 2;
            x += scale;
        }
        while (x < 2.0f) {
            acc += kernel1(x) * *behind;
            behind -= 2;
            x += scale;
        }
        while (x < 3.0f) {
            acc += kernel2(x) * *behind;
            behind -= 2;
            x += scale;
        }
        return acc * scale;
    }
    if (x < 3.0f) {
        uint32_t index = base;
        do {
            if (++index == FRAMES) {
                index = 0u;
            }
            acc += kernel(x) * d->line[index][channel];
            x += scale;
        } while (x < 3.0f);
    }
    x = (1.0f - frac) * scale;
    if (x < 3.0f) {
        uint32_t index = base;
        do {
            acc += kernel(x) * d->line[index][channel];
            x += scale;
            index = (index == 0u ? FRAMES : index) - 1u;
        } while (x < 3.0f);
    }
    return acc * scale;
}

/* Pitch ratio for a shift in semitones, interpolated between steps of
 * a fifth of a semitone like the original's lookup. */
static float shift_ratio(float semitones)
{
    const float position =
        (semitones - 36.37630081f) * 5.0f + 1381.88159180f; /* = 5 * st + 1200 */
    const float whole = floorf(position);
    const float low = exp2f((whole - 1200.0f) / 60.0f);
    const float high = exp2f((whole + 1.0f - 1200.0f) / 60.0f);

    return low + (position - whole) * (high - low);
}

static bool params_valid(const gp100_psyche_params_t *p)
{
    return p != NULL && isfinite(p->mix) && isfinite(p->time_ms) &&
           isfinite(p->feedback) && isfinite(p->cross) &&
           isfinite(p->detune) && isfinite(p->spread) &&
           p->time_ms >= GP100_PSYCHE_DELAY_MIN_TIME_MS &&
           p->time_ms <= GP100_PSYCHE_DELAY_MAX_TIME_MS &&
           p->pitch >= -12 && p->pitch <= 12;
}

static float clamp01(float v)
{
    return v < 0.0f ? 0.0f : (v > 1.0f ? 1.0f : v);
}

/* Turns the knobs into the values the loop uses. */
static void derive(gp100_psyche_delay_t *d, const gp100_psyche_params_t *p,
                   bool enabled)
{
    const float w = clamp01(p->mix);
    const float wet_amount = (1.0f - w) * (1.0f - w);
    const float v = (float)p->pitch + p->detune;
    const float ratio_l = shift_ratio(v);
    const float ratio_r = p->stereo_detune ? ratio_l
                                           : shift_ratio((float)p->pitch);
    const float speed_l = (p->reverse ? ratio_l : -ratio_l) + 1.0f;
    const float speed_r =
        ((p->reverse == p->stereo_reverse) ? -ratio_r : ratio_r) + 1.0f;
    const float period[2] = {
        p->time_ms, p->time_ms * (1.0f - clamp01(p->spread) * 0.5f)};
    const float speed[2] = {speed_l, speed_r};

    d->target[DRY] = (w * w * 0.26795f - 1.26795f) * w * w + 1.0f;
    d->target[WET] = (wet_amount * 0.26795f - 1.26795f) * wet_amount + 1.0f;
    d->target[CROSS] = clamp01(p->cross);
    d->target[FEEDBACK] = clamp01(p->feedback);
    d->target[SPEED_L0] = d->target[SPEED_L1] = speed_l;
    d->target[SPEED_R] = speed_r;
    d->target[INPUT] = enabled ? 1.0f : 0.0f;
    d->ratio_left = ratio_l;
    d->ratio_right = ratio_r;
    for (unsigned side = 0u; side < 2u; ++side) {
        const float length = 500.0f * fabsf(speed[side]);
        const float sign = speed[side] >= 0.0f ? 1.0f : -1.0f;
        float rate = length / period[side];

        if (rate < WINDOW_MIN_HZ) {
            rate = WINDOW_MIN_HZ;
        }
        d->phase_step[side] = rate * (4.0f / SAMPLE_RATE);
        d->delay_target[side] =
            (period[side] - (length / rate) * sign) * (SAMPLE_RATE * 0.001f);
    }
}

static void start_heads(gp100_psyche_delay_t *d)
{
    for (unsigned head = 0u; head < 4u; ++head) {
        const float target = d->delay_target[head >> 1];
        d->delay_int[head] = (int32_t)target;
        d->frac[head] = target - (float)d->delay_int[head];
        d->active[head] = true;
    }
}

bool gp100_psyche_delay_reset(gp100_psyche_delay_t *d,
                              const gp100_psyche_params_t *p)
{
    if (d == NULL || !params_valid(p)) {
        return false;
    }
    /* The line is not cleared here: like every delay, Psyche gets its state cleared before it is bound
     * (GP100_AudioBindingPrepareEffects), and clearing its 1.4 MB again doubled a preset change's work. */
    memset(d, 0, offsetof(gp100_psyche_delay_t, line));
    derive(d, p, true);
    memcpy(d->current, d->target, sizeof(d->current));
    d->amplitude[0] = d->amplitude[1] = 0.5f;
    start_heads(d);
    d->filled = GP100_PSYCHE_DELAY_FRAMES; /* the line is all zeros */
    d->running = true;
    d->configured = true;
    return true;
}

bool gp100_psyche_delay_process(gp100_psyche_delay_t *d,
                                const gp100_psyche_params_t *p,
                                float *audio, size_t frames, bool enabled)
{
    float step[8];
    float head_scale[4];

    if (d == NULL || !d->configured || !params_valid(p) ||
        (frames != 0u && audio == NULL)) {
        return false;
    }
    /* Off: the dry signal passes untouched and nothing runs, like the other
     * delays with Trail off. */
    if (!enabled) {
        d->running = false;
        return true;
    }
    derive(d, p, true);
    if (frames == 0u) {
        return true;
    }
    if (!d->running) {
        /* Switched on: start empty. Old audio in the line is not cleared
         * (1 MB), the heads just do not read behind the switch-on point. */
        d->running = true;
        d->filled = 0u;
        d->wet_last[0] = d->wet_last[1] = 0.0f;
        memcpy(d->current, d->target, sizeof(d->current));
        d->current[DRY] = 1.0f;
        d->current[WET] = 0.0f;
        d->current[INPUT] = 0.0f;
        start_heads(d);
    }
    for (unsigned i = 0u; i < 8u; ++i) {
        step[i] = (d->target[i] - d->current[i]) / (float)frames;
    }
    /* The ratios are fixed for the block: one division per head, not per
     * head and frame. */
    for (unsigned head = 0u; head < 4u; ++head) {
        float scale = 1.0f;

        if (head > 1u || d->ratio_left <= 1.0f) {
            if (d->ratio_right > 1.0f) {
                scale = 1.0f / d->ratio_right;
            }
        } else {
            scale = 1.0f / d->ratio_left;
        }
        head_scale[head] = scale;
    }

    for (size_t frame = 0u; frame < frames; ++frame) {
        const float in[2] = {audio[frame * 2u], audio[frame * 2u + 1u]};
        float gain[4];
        float head_out[4] = {0.0f, 0.0f, 0.0f, 0.0f};
        float wet[2];
        float written[2];
        uint32_t base[4];

        for (unsigned i = 0u; i < 8u; ++i) {
            d->current[i] += step[i];
        }
        /* Two sawtooth phases drive the crossfade windows. */
        for (unsigned side = 0u; side < 2u; ++side) {
            d->phase[side] += d->phase_step[side];
            if (d->phase[side] > 1.0f) {
                d->phase[side] -= 2.0f;
                d->amplitude[side] = -d->amplitude[side];
            }
            {
                const float window =
                    (d->phase[side] * d->phase[side] - 1.0f) *
                    d->amplitude[side];
                gain[side * 2u] = window + WINDOW_OFFSET;
                gain[side * 2u + 1u] = WINDOW_OFFSET - window;
            }
        }
        /* A head that has faded out jumps back to the start delay. */
        for (unsigned head = 0u; head < 4u; ++head) {
            if (gain[head] <= 0.0f) {
                gain[head] = 0.0f;
                d->active[head] = false;
            } else if (!d->active[head]) {
                const float target = d->delay_target[head >> 1];
                d->active[head] = true;
                d->delay_int[head] = (int32_t)target;
                d->frac[head] = target - (float)d->delay_int[head];
            }
        }
        for (unsigned head = 0u; head < 4u; ++head) {
            const float speed = d->current[SPEED_L0 + (head == 1u ? 1u :
                                           (head >= 2u ? 2u : 0u))];
            const float moved = speed + d->frac[head];
            const float whole = floorf(moved);

            d->frac[head] = moved - whole;
            d->delay_int[head] += (int32_t)whole;
            {
                int32_t at = (int32_t)d->write_index - d->delay_int[head];
                while (at < 0) {
                    at += (int32_t)FRAMES;
                }
                while (at >= (int32_t)FRAMES) {
                    at -= (int32_t)FRAMES;
                }
                base[head] = (uint32_t)at;
            }
        }

        /* Write: the loop feeds the last wet output back, crossed over. */
        {
            const float cross = d->current[CROSS];
            const float feedback = d->current[FEEDBACK];
            const float input = d->current[INPUT];

            for (unsigned c = 0u; c < 2u; ++c) {
                const float own = d->wet_last[c];
                const float other = d->wet_last[c ^ 1u];
                float v = ((other - own) * cross + own) * feedback +
                          input * in[c];

                written[c] = v > 2.0f ? 2.0f : (v < -2.0f ? -2.0f : v);
            }
            if (d->filled < GP100_PSYCHE_DELAY_FRAMES) {
                ++d->filled;
            }
        }
        if (++d->write_index == FRAMES) {
            d->write_index = 0u;
        }
        d->line[d->write_index][0] = written[0];
        d->line[d->write_index][1] = written[1];

        for (unsigned head = 0u; head < 4u; ++head) {
            if (gain[head] <= 0.0f) {
                continue;
            }
            /* After switch-on, skip a head whose reach leaves the part written
             * since then (behind it, or just ahead of the write point). */
            if (d->filled < GP100_PSYCHE_DELAY_FRAMES &&
                ((uint32_t)d->delay_int[head] + READ_REACH > d->filled ||
                 d->delay_int[head] < (int32_t)READ_REACH)) {
                continue;
            }
            head_out[head] = gain[head] *
                read_head(d, base[head], d->frac[head], head_scale[head],
                          head >> 1);
        }
        wet[0] = head_out[0] + head_out[1];
        wet[1] = head_out[2] + head_out[3];
        d->wet_last[0] = wet[0];
        d->wet_last[1] = wet[1];

        audio[frame * 2u] = d->current[DRY] * in[0] + d->current[WET] * wet[0];
        audio[frame * 2u + 1u] =
            d->current[DRY] * in[1] + d->current[WET] * wet[1];
    }
    return true;
}
