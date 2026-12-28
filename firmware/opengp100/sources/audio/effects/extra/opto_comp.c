#include "audio/effects/extra/extra_effect.h"

#include <math.h>

#include "audio/dsp/knob_follow_internal.h"

/* A levelling amplifier with a light cell, after the Teletronix LA-2A: about 10 ms attack, half of the gain back after about 60 ms,
 * the rest in half a second after a short peak and in several seconds after long, deep reduction (those figures are the
 * maker's). The law behind them is ours: the wanted reduction goes half to a fast memory and half to a slow one, whose release grows
 * with what it holds. Both sides share one reduction, so the picture stays in place. */

enum { PEAK, GAIN, MODE, EMPHASIS, MIX, KNOBS };

#define STRIDE 8u          /* samples between two values of the gain; it runs straight from one to the next */
#define KNEE 10.0f         /* dB */
#define SECONDS(t) (1.0f / (44100.0f / (float)STRIDE * (t))) /* one step of a memory with that time constant, for steps << 1 */
#define ATTACK SECONDS(0.0075f)
#define FAST_RELEASE SECONDS(0.018f)
#define DETECTOR (1.0f / (44100.0f * 0.0025f))
#define EMPHASIS_POLE 0.1328f /* 1 kHz */
#define SINE_PEAK 1.5708f     /* of a sine: its peak over the mean of its size */

typedef struct opto_comp {
    float detector;
    float shelf[2];
    float fast, slow; /* reduction, dB */
    float wet, dry;
    float makeup; /* on its way to where Gain and Mix are */
} opto_comp_t;

static float log2_fast(float value) /* within 0.01, value > 0 */
{
    union { float f; uint32_t u; } bits = {value};
    const float exponent = (float)((int32_t)(bits.u >> 23) - 127);

    bits.u = (bits.u & 0x007fffffu) | 0x3f800000u;
    return exponent + (-0.33582878f * bits.f + 2.0f) * bits.f - 1.65871022f;
}

static float exp2_fast(float value) /* within 0.02 %, -100 < value <= 0 */
{
    const int32_t whole = (int32_t)value - 1;
    const float part = value - (float)whole;
    union { uint32_t u; float f; } scale = {(uint32_t)(whole + 127) << 23};

    return scale.f * (1.0f + part * (0.695797f + part * (0.224494f + part * 0.079440f)));
}

static float reduction(float over, float slope)
{
    if (over <= -0.5f * KNEE) {
        return 0.0f;
    }
    return over < 0.5f * KNEE ? slope * (over + 0.5f * KNEE) * (over + 0.5f * KNEE) * (0.5f / KNEE) : slope * over;
}

static void targets(const float *knobs, float *wet, float *dry)
{
    *wet = knobs[MIX] * 0.01f * powf(10.0f, knobs[GAIN] * 0.05f);
    *dry = 1.0f - knobs[MIX] * 0.01f;
}

static void reset(void *state, const float *knobs)
{
    opto_comp_t *comp = state;

    *comp = (opto_comp_t){0};
    targets(knobs, &comp->wet, &comp->dry);
    comp->makeup = comp->wet;
}

static void process(void *state, const float *knobs, float *audio, size_t frame_count, bool on)
{
    opto_comp_t *comp = state;
    const float threshold = -0.5f * knobs[PEAK];
    const float slope = knobs[MODE] >= 0.5f ? 0.9f : 2.0f / 3.0f; /* 10:1 and 3:1 */
    const float boost = powf(10.0f, knobs[EMPHASIS] * 0.05f) - 1.0f;
    float makeup, dry_target;

    (void)on;
    targets(knobs, &makeup, &dry_target);
    for (size_t start = 0u; start < frame_count; start += STRIDE) {
        const size_t frames = frame_count - start < STRIDE ? frame_count - start : STRIDE;
        float *run = &audio[2u * start];
        float half, wet, dry, wet_step, dry_step;

        for (size_t i = 0u; i < frames; ++i) {
            float size[2];
            for (size_t side = 0u; side < 2u; ++side) {
                const float in = run[2u * i + side];
                comp->shelf[side] += EMPHASIS_POLE * (in - comp->shelf[side]);
                size[side] = fabsf(in + boost * (in - comp->shelf[side]));
            }
            comp->detector += DETECTOR * (fmaxf(size[0], size[1]) - comp->detector);
        }
        half = 0.5f * reduction(6.0206f * log2_fast(comp->detector * SINE_PEAK + 1e-6f) - threshold, slope);
        comp->fast += (half - comp->fast) * (half > comp->fast ? ATTACK : FAST_RELEASE);
        comp->slow += (half - comp->slow) *
            (half > comp->slow ? ATTACK : SECONDS(1.0f) * 3.0f / (0.5f + 0.45f * fminf(comp->slow, 10.0f)));
        comp->makeup = gp100_knob_follow(comp->makeup, makeup);
        wet = comp->makeup * exp2_fast((comp->fast + comp->slow) * -0.16609640f);
        wet_step = (wet - comp->wet) / (float)frames;
        dry_step = (dry_target - comp->dry) * 0.0625f / (float)frames;
        dry = comp->dry;
        for (size_t i = 0u; i < frames; ++i) {
            comp->wet += wet_step;
            dry += dry_step;
            run[2u * i] *= comp->wet + dry;
            run[2u * i + 1u] *= comp->wet + dry;
        }
        comp->wet = wet;
        comp->dry = fabsf(dry_target - dry) < 1e-5f ? dry_target : dry;
    }
}

static const char *const modes[] = {"Comp", "Limit"};
static const gp100_extra_parameter_t parameters[KNOBS] = {
    [PEAK] = {"Peak", 0.0f, 100.0f, 40.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [GAIN] = {"Gain", 0.0f, 24.0f, 5.0f, 0.0f, GP100_EXTRA_DB, 0u, NULL},
    [MODE] = {"Mode", 0.0f, 1.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, modes},
    [EMPHASIS] = {"Emph", 0.0f, 10.0f, 0.0f, 0.0f, GP100_EXTRA_DB, 0u, NULL},
    [MIX] = {"Mix", 0.0f, 100.0f, 100.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL}
};

const gp100_extra_effect_t gp100_extra_opto_comp = {
    .id = UINT32_C(0x4f470232), .name = "Opto Comp", .short_name = "Opto",
    .shelf = GP100_EXTRA_DYNAMICS, .cost = 3u,
    .parameter_count = KNOBS, .parameters = parameters,
    .state_bytes = sizeof(opto_comp_t),
    .color = GP100_EXTRA_RGB(176, 178, 172),
    .glyph = {0x07F0, 0x1808, 0x2046, 0x4081, 0x4101, 0x4201, 0x0400, 0x0E00, 0x0400},
    .reset = reset, .process = process
};
