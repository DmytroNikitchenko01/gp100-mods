#include "yellow_overdrive.h"

#include "audio/dsp/oversample_block.h"
#include "audio/dsp/knob_ramp_internal.h"

#include <math.h>
#include <string.h>

typedef struct yellow_coefficients { float b0, b1, b2, a1, a2; }
    yellow_coefficients_t;

static float gain_curve(uint8_t raw)
{
    unsigned index = (unsigned)((float)raw * 2.55f);
    float x;
    if (index <= 2u) return 0.0f;
    if (index >= 253u) return 1.0f;
    x = (float)(index - 2u) / 251.0f;
    return floorf(x * sqrtf(x) * 10000.0f) * 0.0001f;
}

static float biquad(gp100_yellow_filter_t *state,
                    yellow_coefficients_t c, float input)
{
    float output = input * c.b0 + state->x1 * c.b1 + state->x2 * c.b2 -
                   state->y1 * c.a1 - state->y2 * c.a2;
    state->x2 = state->x1; state->x1 = input;
    state->y2 = state->y1; state->y1 = output;
    return output;
}

bool gp100_yellow_overdrive_reset(gp100_yellow_overdrive_t *effect,
                                       uint8_t gain, uint8_t volume)
{
    if (effect == NULL || gain > 99u || volume > 99u) return false;
    memset(effect, 0, sizeof(*effect));
    effect->gain = gain_curve(gain);
    effect->volume = effect->volume_target = (float)volume * 0.01f;
    effect->configured = true;
    return true;
}

bool gp100_yellow_overdrive_process(
    gp100_yellow_overdrive_t *effect, uint8_t gain, uint8_t volume,
    float *audio, size_t frames, bool enabled)
{
    static const yellow_coefficients_t input_c = {
        0.952528f, -1.53268039f, 0.580153704f,
        -1.54756904f, 0.572446227f
    };
    static const yellow_coefficients_t output_c = {
        -0.059255749f, -0.059255749f, 0.0f, -0.881488502f, 0.0f
    };
    size_t frame;
    if (effect == NULL || !effect->configured || gain > 99u || volume > 99u ||
        (frames != 0u && audio == NULL) || frames > SIZE_MAX / 2u) return false;
    effect->volume_target = (float)volume * 0.01f;
    const float volume_before = effect->volume;
    if (effect->volume < effect->volume_target)
        effect->volume = fminf(effect->volume + 0.005f, effect->volume_target);
    else if (effect->volume > effect->volume_target)
        effect->volume = fmaxf(effect->volume - 0.005f, effect->volume_target);
    if (!enabled) effect->gain = gain_curve(gain);
    if (!enabled || frames == 0u) return true;
    gp100_gain_ramp_t volume_ramp = gp100_gain_ramp(volume_before, effect->volume, frames);
    const float gain_target = gain_curve(gain);
    const float gain_before = effect->gain;
    effect->gain = gp100_gain_follow(effect->gain, gain_target);
    gp100_gain_ramp_t gain_ramp = gp100_gain_ramp(gain_before, effect->gain, frames);
    /* Both halves leave zero with the slope 1.35 (the factory: 1.4 and 1.3): a corner there
     * distorts the softest note as much as a loud one. */
    const gp100_diode_clip_t clip = {
        1.35f / 1.4f, 1.4f - effect->gain * 0.3f, 1.35f / 0.65f, 0.65f - effect->gain * 0.15f,
        0.995f, 0.5f * 0.004999995f};
    for (frame = 0u; frame < frames; ++frame) {
        yellow_coefficients_t drive;
        float conditioned;
        conditioned = biquad(&effect->input_filter, input_c, audio[frame * 2u]);
        const float gain_now = gp100_gain_ramp_next(&gain_ramp);
        drive = (yellow_coefficients_t){
            gain_now * 202.3787f + 7.678497f,
            gain_now * -202.3787f - 7.580857f,
            0.0f, -0.9023599f, 0.0f
        };
        audio[frame * 2u] = biquad(&effect->gain_filter, drive, conditioned) * 3.0f;
        audio[frame * 2u + 1u] = conditioned;
    }
    gp100_diode_clip_block(&effect->upsampler, &effect->oversample_history, &clip, audio, frames);
    for (frame = 0u; frame < frames; ++frame) {
        yellow_coefficients_t level;
        float output = audio[frame * 2u] +
                       gp100_dry_delay(&effect->dry_delay, audio[frame * 2u + 1u], GP100_CLIP_PATH_DELAY);
        output = biquad(&effect->output_filter[0], output_c, output);
        const float volume_now = gp100_gain_ramp_next(&volume_ramp);
        level = (yellow_coefficients_t){
            volume_now * 0.6797478f,
            volume_now * -0.6797478f,
            0.0f, -0.9984586f, 0.0f
        };
        output = biquad(&effect->output_filter[1], level, output);
        audio[frame * 2u] = output;
        audio[frame * 2u + 1u] = output;
    }
    return true;
}
