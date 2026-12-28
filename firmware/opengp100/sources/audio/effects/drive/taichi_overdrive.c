#include "taichi_overdrive.h"

#include "audio/dsp/oversample_block.h"

#include "audio/dsp/knob_follow_internal.h"
#include "audio/dsp/knob_ramp_internal.h"

#include <math.h>
#include <string.h>

typedef struct taichi_coefficients {
    float b0, b1, b2, a0, a1, a2;
} taichi_coefficients_t;

static bool parameters_valid(uint8_t gain, uint8_t tone,
                             uint8_t volume, uint8_t voice)
{
    return gain <= 99u && tone <= 99u && volume <= 99u && voice <= 99u;
}

/* Both factory Voice tables are truncated to four decimal places. The init
 * table uses x^(3/2); the processing table uses sqrt(x). */
static float voice_curve(uint8_t raw)
{
    unsigned index = (unsigned)((float)raw * 2.55f);
    float active;
    float shaped;
    if (index <= 2u) return 0.0f;
    if (index >= 253u) return 1.0f;
    active = (float)(index - 2u) / 251.0f;
    shaped = sqrtf(active);
    return floorf(shaped * 10000.0f) * 0.0001f;
}

static float glide(float current, float target)
{
    if (current < target) return fminf(current + 0.005f, target);
    if (current > target) return fmaxf(current - 0.005f, target);
    return target;
}

static taichi_coefficients_t input_coefficients(float gain, float voice)
{
    float gain2 = gain * gain;
    float gv = gain * voice;
    float gain2_voice = gain2 * voice;
    taichi_coefficients_t c;
    c.b0 = voice * 0.01841169f - gain * 0.9797574f +
           gv * 0.0621118f - gain2_voice * 0.08032641f + gain2 -
           0.02228306f;
    c.b1 = gain * 0.1771311f - voice * 0.0003213056f -
           gv * 0.1606528f + gain2_voice * 0.1606528f -
           gain2 * 0.1767181f - 0.00006041945f;
    c.b2 = gain * 0.8034524f - voice * 0.01809038f +
           gv * 0.09854101f - gain2_voice * 0.08032641f -
           gain2 * 0.8232819f + 0.02151577f;
    c.a0 = voice * 0.01841169f - gain * 0.0690272f +
           gv * 0.0621118f - gain2_voice * 0.08032641f +
           gain2 * 0.08926978f - 0.0204616f;
    c.a1 = c.b1;
    c.a2 = gv * 0.09854101f - voice * 0.01809038f -
           gain * 0.1072779f - gain2_voice * 0.08032641f +
           gain2 * 0.08744832f + 0.01969431f;
    return c;
}

static float biquad(gp100_taichi_biquad_state_t *state,
                    taichi_coefficients_t c, float input)
{
    float output = (input * c.b0 + state->x1 * c.b1 + state->x2 * c.b2 -
                    state->y1 * c.a1 - state->y2 * c.a2) / c.a0;
    state->x2 = state->x1;
    state->x1 = input;
    state->y2 = state->y1;
    state->y1 = output;
    return output;
}

/* Both halves leave zero with the slope 1.13 (the factory: 1 and 1.28): a corner there
 * distorts the softest note as much as a loud one. */
static const gp100_diode_clip_t clip = {1.13f, 1.0f, 1.13f / 1.6f, 1.6f, 1.0f, 0.0f};

static float output_filter(gp100_taichi_overdrive_t *effect,
                           float input)
{
    const float b = -0.0687143505f;
    float a0 = effect->tone - 1.268714f;
    float a1 = 1.131286f - effect->tone;
    float output = (input * b + effect->output_x1 * b -
                    effect->output_y1 * a1) / a0;
    effect->output_x1 = input;
    effect->output_y1 = output;
    return output;
}

bool gp100_taichi_overdrive_reset(gp100_taichi_overdrive_t *effect,
                                       uint8_t gain, uint8_t tone,
                                       uint8_t volume, uint8_t voice)
{
    if (effect == NULL || !parameters_valid(gain, tone, volume, voice))
        return false;
    memset(effect, 0, sizeof(*effect));
    effect->gain = (float)gain * 0.01f;
    effect->tone = (float)tone * 0.01f;
    effect->volume = effect->volume_target = (float)volume * 0.01f;
    effect->voice = voice_curve(voice);
    effect->voice_target = effect->voice;
    effect->configured = true;
    return true;
}

bool gp100_taichi_overdrive_process(
    gp100_taichi_overdrive_t *effect, uint8_t gain, uint8_t tone,
    uint8_t volume, uint8_t voice, float *audio, size_t frames, bool enabled)
{
    size_t frame, start, end;
    if (effect == NULL || !effect->configured ||
        !parameters_valid(gain, tone, volume, voice) ||
        (frames != 0u && audio == NULL) || frames > SIZE_MAX / 2u)
        return false;
    effect->volume_target = (float)volume * 0.01f;
    effect->voice_target = voice_curve(voice);
    const float volume_before = effect->volume;
    effect->volume = glide(effect->volume, effect->volume_target);
    const float gain_target = (float)gain * 0.01f;
    const float tone_target = (float)tone * 0.01f;
    if (!enabled) {
        /* Off: the knobs sit at their targets, so switching on does not glide them in. */
        effect->gain = gain_target;
        effect->tone = tone_target;
        effect->voice = effect->voice_target;
        gp100_dc_blocker_rescale(&effect->dc_blocker, volume_before, effect->volume);
        return true;
    }
    if (frames == 0u) return true;
    gp100_gain_ramp_t volume_ramp = gp100_gain_ramp(volume_before, effect->volume, frames);
    taichi_coefficients_t input_filter =
        input_coefficients(effect->gain, effect->voice);
    for (start = 0u; start < frames; start = end) {
        if (effect->gain != gain_target || effect->voice != effect->voice_target) {
            effect->gain = gp100_knob_follow(effect->gain, gain_target);
            effect->voice = gp100_knob_follow(effect->voice, effect->voice_target);
            input_filter = input_coefficients(effect->gain, effect->voice);
        }
        effect->tone = gp100_knob_follow(effect->tone, tone_target);
        end = gp100_knob_run_end(start, frames, effect->gain != gain_target || effect->voice != effect->voice_target || effect->tone != tone_target);
        for (frame = start; frame < end; ++frame) {
            const float input = audio[frame * 2u];
            audio[frame * 2u] = biquad(&effect->input_filter, input_filter, input);
            audio[frame * 2u + 1u] = input;
        }
        gp100_diode_clip_block(&effect->upsampler, &effect->oversample_history, &clip, &audio[start * 2u], end - start);
        for (frame = start; frame < end; ++frame) {
            float output = audio[frame * 2u] +
                           gp100_dry_delay(&effect->dry_delay, audio[frame * 2u + 1u], GP100_CLIP_PATH_DELAY) * 1.5f;
            output = output_filter(effect, output);
            output *= gp100_gain_ramp_next(&volume_ramp) * 0.21f;
            /* The asymmetric clipper leaves DC (-18 dB re the note) that nothing after it removes. */
            output = gp100_dc_block(&effect->dc_blocker, output);
            audio[frame * 2u] = output;
            audio[frame * 2u + 1u] = output;
        }
    }
    return true;
}
