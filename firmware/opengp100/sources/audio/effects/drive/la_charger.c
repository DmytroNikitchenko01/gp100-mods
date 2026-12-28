#include "la_charger.h"

#include "audio/dsp/oversample_block.h"

#include "audio/effects/taper_curves.h"

#include "audio/dsp/decimation_internal.h"
#include "audio/dsp/knob_follow_internal.h"
#include "audio/dsp/knob_ramp_internal.h"

#include <math.h>
#include <string.h>

typedef struct charger_coefficients { float b0, b1, b2, a0, a1, a2; }
    charger_coefficients_t;

static float filter(gp100_la_charger_filter_t *state,
                    charger_coefficients_t c, float input)
{
    float output = (input * c.b0 + state->x1 * c.b1 +
                    state->x2 * c.b2 - state->y1 * c.a1 -
                    state->y2 * c.a2) / c.a0;
    state->x2 = state->x1; state->x1 = input;
    state->y2 = state->y1; state->y1 = output;
    return output;
}

/* The factory's rational curve, within 0.35 dB. */
static const gp100_smooth_term_t curve[3] = {
    {-0.5342f, 2.41838f, 0.0f}, {2.3544f, 0.8132726f, 0.0f}, {0.2502f, 0.02051093f, 0.0f}};

static void gain_coefficients(float gain_value, charger_coefficients_t c[2])
{
    c[0] = (charger_coefficients_t){
        gain_value * 108.822f + 1.1337868f,
        0.111133784f - gain_value * 1.90198f,
        gain_value * -106.92001f - 1.0226531f,
        gain_value + 1.1337868f,
        0.111133784f - gain_value * 1.90198f,
        gain_value * 0.90198f - 1.0226531f};
    c[1] = (charger_coefficients_t){
        1.01833f, 0.0f, -1.01833f,
        gain_value - 1.1011338f,
        1.9757365f - gain_value * 1.796334f,
        gain_value * 0.796334f - 0.87506455f};
}

static charger_coefficients_t tone_coefficients(float tone_value)
{
    return (charger_coefficients_t){
        0.009777979f, 0.0019324298f, -0.007845549f,
        tone_value + 0.038526412f,
        tone_value * -1.8960314f - 0.017027885f,
        tone_value * 0.89603144f - 0.01763367f};
}

bool gp100_la_charger_reset(gp100_la_charger_t *effect,
                                 uint8_t gain, uint8_t tone, uint8_t volume)
{
    if (effect == NULL || gain > 99u || tone > 99u || volume > 99u)
        return false;
    memset(effect, 0, sizeof(*effect));
    effect->gain = (float)gain * 0.008f;
    effect->volume = gp100_taper_value(gp100_taper_log_a, volume);
    effect->tone = 1.0f - (float)tone * 0.01f;
    effect->configured = true;
    return true;
}

bool gp100_la_charger_process(gp100_la_charger_t *effect,
                                   uint8_t gain, uint8_t tone,
                                   uint8_t volume, float *audio,
                                   size_t frames, bool enabled)
{
    static const charger_coefficients_t post[3] = {
        {0.984099984f, -1.91050005f, 0.929600000f,
         1.0f, -1.91050005f, 0.913600028f},
        {0.986299992f, -1.85430002f, 0.880100012f,
         1.0f, -1.85430002f, 0.866400003f},
        {1.42770004f, -1.68710005f, 0.614300013f,
         1.0f, -0.999000013f, 0.353899986f}
    };
    float gain_target, tone_target, volume_target;
    charger_coefficients_t gain_c[2], tone_c;
    size_t n, start, end;
    if (effect == NULL || !effect->configured || gain > 99u || tone > 99u ||
        volume > 99u || (frames != 0u && audio == NULL) ||
        frames > SIZE_MAX / 2u) return false;
    gain_target = (float)gain * 0.008f;
    tone_target = 1.0f - (float)tone * 0.01f;
    volume_target = gp100_taper_value(gp100_taper_log_a, volume);
    gain_coefficients(effect->gain, gain_c);
    tone_c = tone_coefficients(effect->tone);
    if (!enabled) {
        /* Off: the knobs sit at their targets, so switching on does not glide them in. */
        effect->gain = gain_target;
        effect->volume = volume_target;
        effect->tone = tone_target;
        return true;
    }
    for (start = 0u; start < frames; start = end) {
        if (effect->gain != gain_target) {
            effect->gain = gp100_knob_follow(effect->gain, gain_target);
            gain_coefficients(effect->gain, gain_c);
        }
        const float volume_before = effect->volume;
        if (effect->volume != volume_target) {
            effect->volume = gp100_knob_follow(effect->volume, volume_target);
        }
        if (effect->tone != tone_target) {
            effect->tone = gp100_knob_follow(effect->tone, tone_target);
            tone_c = tone_coefficients(effect->tone);
        }
        end = gp100_knob_run_end(start, frames, effect->gain != gain_target || effect->volume != volume_target ||
                                 effect->tone != tone_target);
        gp100_gain_ramp_t volume_ramp = gp100_gain_ramp(volume_before, effect->volume, end - start);
        for (n = start; n < end; ++n) {
            float output;
            output = filter(&effect->gain_filter[0], gain_c[0], audio[n * 2u]);
            output = filter(&effect->gain_filter[1], gain_c[1], output);
            audio[n * 2u] = output;
        }
        gp100_smooth_curve_block(&effect->upsampler, &effect->oversample_history, curve, &audio[start * 2u], end - start);
        for (n = start; n < end; ++n) {
            float output = audio[n * 2u];
            output = filter(&effect->post_filter[0], post[0], output);
            output = filter(&effect->post_filter[1], post[1], output);
            output = filter(&effect->post_filter[2], post[2], output);
            output = filter(&effect->tone_filter, tone_c, output);
            output *= gp100_gain_ramp_next(&volume_ramp);
            audio[n * 2u] = output;
            audio[n * 2u + 1u] = output;
        }
    }
    return true;
}
