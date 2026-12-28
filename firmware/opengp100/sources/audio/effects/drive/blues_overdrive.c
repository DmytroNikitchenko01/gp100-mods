#include "blues_overdrive.h"

#include "audio/dsp/oversample_block.h"

#include "audio/dsp/decimation_internal.h"
#include "audio/dsp/knob_follow_internal.h"
#include "audio/dsp/knob_ramp_internal.h"

#include <math.h>
#include <string.h>

typedef struct blues_coefficients {
    float b0, b1, b2, b3, a0, a1, a2, a3;
} blues_coefficients_t;

static const blues_coefficients_t intermediate_coefficients = {
    0.160844967f, -0.442408144f, 0.403395504f, -0.121832348f,
    1.0f, -2.7328186f, 2.46691561f, -0.734096706f
};

static const blues_coefficients_t output_coefficients = {
    1.00299072f, -1.99757326f, 0.994874597f, 0.0f,
    1.0f, -1.99757326f, 0.99786526f, 0.0f
};

static float coordinate(uint8_t raw)
{
    unsigned index = (unsigned)((float)raw * 2.55f);
    if (index <= 2u) return 0.0f;
    if (index >= 253u) return 1.0f;
    return (float)(index - 2u) / 251.0f;
}

static float gain_volume_curve(uint8_t raw)
{
    float x = coordinate(raw);
    float x2 = x * x;
    float x7 = x2 * x2 * x2 * x;
    return floorf((x + x7) * 5000.0f) * 0.0001f;
}

static float tone_curve(uint8_t raw)
{
    return floorf(coordinate(raw) * 10000.0f) * 0.0001f;
}

static float filter(gp100_blues_filter_t *s,
                    blues_coefficients_t c, float x)
{
    float y = (x * c.b0 + s->x1 * c.b1 + s->x2 * c.b2 + s->x3 * c.b3 -
               s->y1 * c.a1 - s->y2 * c.a2 - s->y3 * c.a3) / c.a0;
    s->x3 = s->x2; s->x2 = s->x1; s->x1 = x;
    s->y3 = s->y2; s->y2 = s->y1; s->y1 = y;
    return y;
}

static blues_coefficients_t gain_coefficients(float g, bool second)
{
    if (!second) return (blues_coefficients_t){
        g * 154.1058f + 14.52623f, g * -1.904054f - 0.07497578f,
        g * -152.2017f - 14.26609f, 0.0f, g + 1.052925f,
        g * -1.904054f - 0.07497578f, g * 0.9040537f - 0.7927873f, 0.0f};
    return (blues_coefficients_t){
        g * 52.27153f + 7.353357f, g * -1.989746f - 0.257996f,
        g * -50.28179f - 7.08606f, 0.0f, g + 0.5855147f,
        g * -1.989746f - 0.257996f, g * 0.9897457f - 0.3182178f, 0.0f};
}

static blues_coefficients_t tone_coefficients(float t)
{
    return (blues_coefficients_t){
        t * 0.5078752f + 0.03199012f,
        0.01467889f - t * 0.7827083f,
        t * 0.2748331f - 0.01731123f, 0.0f,
        1.0f, -1.397934f, 0.4566494f, 0.0f};
}

/* The first stage's soft clipper: x * 0.5 / sqrt(1 + (x * 0.5 / 1.15)^2), as the mean along the line from one point to
 * the next (exact: the antiderivative's difference, written without cancellation). The factory's fit had half this slope
 * at zero (0.26 against 0.52 at x = 1): quiet notes came out 6 dB lower and with crossover distortion, -36 dB at
 * -35 dBFS. From x = 1 up this curve is within 1.2 dB of it. */
static void soft_clip_four(const float points[5], float samples[4])
{
    const float slope = 0.5f, scale = (0.5f / 1.15f) * (0.5f / 1.15f);
    float root = sqrtf(1.0f + points[0] * points[0] * scale);
    size_t i;
    for (i = 0u; i < 4u; ++i) {
        const float next = sqrtf(1.0f + points[i + 1u] * points[i + 1u] * scale);
        samples[i] = slope * (points[i] + points[i + 1u]) / (root + next);
        root = next;
    }
}

static void soft_clip_stage(gp100_blues_overdrive_t *effect, float *audio, size_t frames)
{
    float points[GP100_OVERSAMPLE_CHUNK * 4u + 1u], samples[GP100_OVERSAMPLE_CHUNK * 4u];
    size_t start, i;
    for (start = 0u; start < frames; start += GP100_OVERSAMPLE_CHUNK) {
        const size_t count = frames - start < GP100_OVERSAMPLE_CHUNK ? frames - start : GP100_OVERSAMPLE_CHUNK;
        gp100_upsample_four_block(&effect->upsampler[0], &audio[start * 2u], count, points);
        for (i = 0u; i < count; ++i) soft_clip_four(&points[i * 4u], &samples[i * 4u]);
        gp100_decimate_four_block(&effect->oversample_history[0], samples, &audio[start * 2u], count);
    }
}

bool gp100_blues_overdrive_reset(gp100_blues_overdrive_t *e,
                                      uint8_t gain, uint8_t tone,
                                      uint8_t volume)
{
    if (e == NULL || gain > 99u || tone > 99u || volume > 99u) return false;
    memset(e, 0, sizeof(*e));
    e->gain = gain_volume_curve(gain);
    e->tone = tone_curve(tone);
    e->volume = e->volume_target = gain_volume_curve(volume);
    e->configured = true;
    return true;
}

bool gp100_blues_overdrive_process(
    gp100_blues_overdrive_t *e, uint8_t gain, uint8_t tone,
    uint8_t volume, float *audio, size_t frames, bool enabled)
{
    size_t n, start, end;
    if (e == NULL || !e->configured || gain > 99u || tone > 99u ||
        volume > 99u || (frames != 0u && audio == NULL) ||
        frames > SIZE_MAX / 2u) return false;
    e->volume_target = gain_volume_curve(volume);
    const float volume_before = e->volume;
    if (e->volume < e->volume_target)
        e->volume = fminf(e->volume + 0.005f, e->volume_target);
    else if (e->volume > e->volume_target)
        e->volume = fmaxf(e->volume - 0.005f, e->volume_target);
    const float gain_target = gain_volume_curve(gain);
    if (!enabled) {
        /* Off: the knobs sit at their targets, so switching on does not glide them in. */
        e->gain = gain_target;
        e->tone = tone_curve(tone);
        return true;
    }
    if (frames == 0u) return true;
    gp100_gain_ramp_t volume_ramp = gp100_gain_ramp(volume_before, e->volume, frames);
    const float tone_target = tone_curve(tone);
    blues_coefficients_t first_c = gain_coefficients(e->gain, false);
    blues_coefficients_t second_c = gain_coefficients(e->gain, true);
    blues_coefficients_t tone_c = tone_coefficients(e->tone);
    for (start = 0u; start < frames; start = end) {
        if (e->gain != gain_target) {
            e->gain = gp100_knob_follow(e->gain, gain_target);
            first_c = gain_coefficients(e->gain, false);
            second_c = gain_coefficients(e->gain, true);
        }
        if (e->tone != tone_target) {
            e->tone = gp100_knob_follow(e->tone, tone_target);
            tone_c = tone_coefficients(e->tone);
        }
        end = gp100_knob_run_end(start, frames, e->gain != gain_target || e->tone != tone_target);
        for (n = start; n < end; ++n) {
            float output;
            output = filter(&e->gain_filter[0], first_c, audio[n * 2u]);
            output = filter(&e->intermediate_filter, intermediate_coefficients,
                            output);
            audio[n * 2u] = output;
        }
        soft_clip_stage(e, &audio[start * 2u], end - start);
        for (n = start; n < end; ++n)
            audio[n * 2u] = filter(&e->gain_filter[1], second_c, audio[n * 2u]);
        gp100_hard_clip_block(&e->upsampler[1], &e->oversample_history[1], 4.0f, &audio[start * 2u], end - start);
        for (n = start; n < end; ++n) {
            float output = audio[n * 2u];
            output = filter(&e->tone_filter, tone_c, output);
            output = filter(&e->output_filter, output_coefficients, output);
            output *= gp100_gain_ramp_next(&volume_ramp) * 0.6f;
            audio[n * 2u] = output;
            audio[n * 2u + 1u] = output;
        }
    }
    return true;
}
