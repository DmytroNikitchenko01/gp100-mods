#include "flex_overdrive.h"

#include "audio/effects/taper_curves.h"

#include "audio/dsp/knob_follow_internal.h"
#include "audio/dsp/knob_ramp_internal.h"

#include <math.h>
#include <string.h>

typedef struct flex_coefficients { float b0, b1, b2, a0, a1, a2; }
    flex_coefficients_t;

static float filter(gp100_flex_overdrive_filter_t *state,
                    flex_coefficients_t c, float input)
{
    float output = (input * c.b0 + state->x1 * c.b1 +
                    state->x2 * c.b2 - state->y1 * c.a1 -
                    state->y2 * c.a2) / c.a0;
    state->x2 = state->x1; state->x1 = input;
    state->y2 = state->y1; state->y1 = output;
    return output;
}

static float model_blend(float gain)
{
    float reciprocal = 1.0f / (gain * 10.0f + 1.0f);
    return 0.28669f - gain * 0.50126f + gain * gain * 0.15087f +
           reciprocal * 0.71538f - reciprocal * reciprocal * 0.002069f;
}

/* The two fitted curves between which Gain blends, one for each half of the wave, as one asymmetric smooth curve (within 0.6 dB):
 * only the weights differ. `rest` is what the offsets alone give, so silence stays silence. */
static float nonlinear_stage(gp100_flex_overdrive_t *effect,
                             float input, float blend)
{
    static const float weight_a[4] = {0.0977f, 0.2285f, 0.1712f, 0.3939f};
    static const float weight_b[4] = {0.1618f, 0.1194f, 0.2096f, 0.6490f};
    static const float slope[4] = {4.349717f, 2.753304f, 0.05344193f, 1.36407f};
    static const float offset[4] = {0.9512832f, -0.3292952f, -0.06897215f, -0.8083481f};
    const float rest = -0.2635338f + (-0.3482398f - -0.2635338f) * blend;
    gp100_smooth_term_t terms[4];
    float points[5], shaped[4];
    size_t i;
    for (i = 0u; i < 4u; ++i)
        terms[i] = (gp100_smooth_term_t){weight_a[i] + (weight_b[i] - weight_a[i]) * blend, slope[i], offset[i]};
    gp100_upsample_four(&effect->upsampler, input, points);
    gp100_smooth_curve_four(&effect->upsampler, points, terms, 4u, shaped);
    for (i = 0u; i < 4u; ++i) shaped[i] += rest;
    return gp100_decimate_four_ring(&effect->oversample_history, shaped);
}

static float glide(float current, float target)
{
    if (current < target) return fminf(current + 0.005f, target);
    if (current > target) return fmaxf(current - 0.005f, target);
    return target;
}

static flex_coefficients_t gain_coefficients(float gain_value)
{
    return (flex_coefficients_t){
        gain_value * 207.7543f + 1.976445f,
        gain_value * -207.7543f - 1.929335f, 0.0f,
        1.0f, -0.9528902f, 0.0f};
}

static flex_coefficients_t tone_coefficients(float tone_value)
{
    return (flex_coefficients_t){
        tone_value * tone_value * 0.10183299f -
            tone_value * 0.10183299f - 0.004531166f,
        -0.004276182f,
        tone_value * tone_value * -0.10183299f +
            tone_value * 0.10183299f + 0.00025498445f,
        tone_value * tone_value - tone_value * 0.9490835f - 0.09541255f,
        tone_value * tone_value * -1.796334f +
            tone_value * 1.796334f + 0.037937667f,
        tone_value * tone_value * 0.796334f -
            tone_value * 0.8472505f + 0.04892252f};
}

static inline __attribute__((always_inline)) float mode_stage(gp100_flex_overdrive_t *effect, uint8_t mode, float wet)
{
    static const flex_coefficients_t mode_one = {
        0.975000024f, -1.89569998f, 0.930100024f,
        1.0f, -1.89569998f, 0.905200005f};
    static const flex_coefficients_t mode_two_a = {
        0.997600019f, -1.98230004f, 0.986199975f,
        1.0f, -1.98230004f, 0.983900011f};
    static const flex_coefficients_t mode_two_b = {
        1.14769995f, -1.52540004f, 0.517899990f,
        1.0f, -1.52540004f, 0.665600002f};

    if (mode == 1u)
        wet = filter(&effect->mode_filter[0], mode_one, wet);
    else if (mode == 2u) {
        wet = filter(&effect->mode_filter[1], mode_two_a, wet);
        wet = filter(&effect->mode_filter[2], mode_two_b, wet) * 0.8f;
    }
    return wet;
}

/* The next mode starts from filters at rest; one chosen during a fade waits for its end. */
static void choose_mode(gp100_flex_overdrive_t *effect, uint8_t mode, bool at_once)
{
    if (at_once) {
        effect->mode_share = 1.0f;
    }
    if (mode == effect->mode || effect->mode_share < 1.0f) return;
    if (mode != 0u) {
        const size_t first = mode - 1u;
        for (size_t i = first; i < first + mode; ++i) {
            effect->mode_filter[i] = (gp100_flex_overdrive_filter_t){0};
        }
    }
    effect->mode_before = effect->mode;
    effect->mode = mode;
    effect->mode_share = at_once ? 1.0f : 0.0f;
}

bool gp100_flex_overdrive_reset(gp100_flex_overdrive_t *effect,
                                     uint8_t gain, uint8_t tone,
                                     uint8_t volume, uint8_t mode,
                                     uint8_t blend)
{
    if (effect == NULL || gain > 99u || tone > 99u || volume > 99u ||
        mode > 2u || blend > 99u) return false;
    memset(effect, 0, sizeof(*effect));
    effect->volume = effect->volume_target = gp100_taper_value(gp100_taper_log_a, volume);
    effect->blend = effect->blend_target = (float)blend * 0.01f;
    effect->gain = gp100_taper_value(gp100_taper_log_a, gain);
    effect->tone = gp100_taper_value(gp100_taper_linear, tone);
    effect->mode = effect->mode_before = mode;
    effect->mode_share = 1.0f;
    effect->configured = true;
    return true;
}

bool gp100_flex_overdrive_process(gp100_flex_overdrive_t *effect,
                                       uint8_t gain, uint8_t tone,
                                       uint8_t volume, uint8_t mode,
                                       uint8_t blend, float *audio,
                                       size_t frames, bool enabled)
{
    static const flex_coefficients_t input_c = {
        0.999886572f, -0.999886572f, 0.0f,
        1.0f, -0.999773324f, 0.0f};
    float gain_value, tone_value, transfer_blend;
    flex_coefficients_t gain_c, tone_c;
    size_t n, start;
    if (effect == NULL || !effect->configured || gain > 99u || tone > 99u ||
        volume > 99u || mode > 2u || blend > 99u ||
        (frames != 0u && audio == NULL) || frames > SIZE_MAX / 2u)
        return false;
    gain_value = gp100_taper_value(gp100_taper_log_a, gain);
    tone_value = gp100_taper_value(gp100_taper_linear, tone);
    transfer_blend = model_blend(effect->gain);
    gain_c = gain_coefficients(effect->gain);
    tone_c = tone_coefficients(effect->tone);
    effect->volume_target = gp100_taper_value(gp100_taper_log_a, volume);
    effect->blend_target = (float)blend * 0.01f;
    const float volume_before = effect->volume;
    effect->volume = glide(effect->volume, effect->volume_target);
    effect->blend = glide(effect->blend, effect->blend_target);
    choose_mode(effect, mode, !enabled);
    if (!enabled) {
        /* Off: the knobs sit at their targets, so switching on does not glide them in. */
        effect->gain = gain_value;
        effect->tone = tone_value;
        gp100_dc_blocker_rescale(&effect->dc_blocker, volume_before, effect->volume);
        return true;
    }
    gp100_gain_ramp_t volume_ramp = gp100_gain_ramp(volume_before, effect->volume, frames);
    for (start = 0u; start < frames; start += GP100_KNOB_STRIDE) {
        const size_t end = frames - start > GP100_KNOB_STRIDE ? start + GP100_KNOB_STRIDE : frames;
        if (effect->gain != gain_value) {
            effect->gain = gp100_knob_follow(effect->gain, gain_value);
            transfer_blend = model_blend(effect->gain);
            gain_c = gain_coefficients(effect->gain);
        }
        if (effect->tone != tone_value) {
            effect->tone = gp100_knob_follow(effect->tone, tone_value);
            tone_c = tone_coefficients(effect->tone);
        }
        for (n = start; n < end; ++n) {
            float dry, wet, output;
            dry = filter(&effect->input_filter, input_c, audio[n * 2u]);
            wet = filter(&effect->gain_filter, gain_c, dry) * 1.3f;
            wet = nonlinear_stage(effect, wet, transfer_blend);
            wet = filter(&effect->tone_filter, tone_c, wet);
            if (effect->mode_share < 1.0f) {
                const float before = mode_stage(effect, effect->mode_before, wet);
                wet = mode_stage(effect, effect->mode, wet);
                wet = before + effect->mode_share * (wet - before);
                effect->mode_share = gp100_switch_follow(effect->mode_share, true);
            } else {
                wet = mode_stage(effect, effect->mode, wet);
            }
            dry = gp100_dry_delay(&effect->dry_delay, dry, GP100_CLIP_PATH_DELAY);
            output = (dry * 4.0f * (1.0f - effect->blend) +
                      wet * effect->blend) * 0.8f * gp100_gain_ramp_next(&volume_ramp);
            /* The fitted clipper is asymmetric: its DC (-18 dB re the note) passes the tone and mode filters. */
            output = gp100_dc_block(&effect->dc_blocker, output);
            audio[n * 2u] = output;
            audio[n * 2u + 1u] = output;
        }
    }
    return true;
}
