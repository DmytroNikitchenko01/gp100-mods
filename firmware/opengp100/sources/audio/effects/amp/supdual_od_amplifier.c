#include "supdual_od_amplifier.h"

#include <math.h>
#include <string.h>

typedef struct supdual_coefficients
{
    float b[4];
    float a[4];
    size_t order;
} supdual_coefficients_t;

static float normalized_index(uint8_t raw)
{
    float index = floorf((float)raw * 2.55f) - 2.0f;
    if (index < 0.0f)
        index = 0.0f;
    if (index > 251.0f)
        index = 251.0f;
    return index / 251.0f;
}

static float volume_curve(uint8_t raw)
{
    float x = normalized_index(raw);
    float x2 = x * x;
    float x4 = x2 * x2;
    float x7 = x4 * x2 * x;
    return floorf((.5f * x + .5f * x7) * 10000.0f) * .0001f;
}

static float linear_curve(uint8_t raw)
{
    return floorf(normalized_index(raw) * 10000.0f) * .0001f;
}

static float glide(float current, float target)
{
    /* 1/1024 of the distance per sample (23 ms); lands when a step no
     * longer moves it. */
    float distance = target - current;
    float next;
    if (fabsf(distance) < 1e-6f)
        return target;
    next = current + distance * (1.f / 1024.f);
    return next == current ? target : next;
}

/* The glide of a whole block in one step, for coefficients that are computed once per block. */
static float glide_block(float current, float target, size_t frames)
{
    float next = current + (target - current) * fminf((float)frames * (1.f / 1024.f), 1.f);
    return next == current || fabsf(target - next) < 1e-6f ? target : next;
}

static float filter(gp100_supdual_od_filter_t *state,
                    supdual_coefficients_t coefficients, float input)
{
    float output = coefficients.b[0] * input;
    size_t i;
    for (i = 0u; i < coefficients.order; ++i)
    {
        output += coefficients.b[i + 1u] * state->x[i];
        output -= coefficients.a[i + 1u] * state->y[i];
    }
    output /= coefficients.a[0];
    if (coefficients.order > 2u)
    {
        state->x[2] = state->x[1];
        state->y[2] = state->y[1];
    }
    if (coefficients.order > 1u)
    {
        state->x[1] = state->x[0];
        state->y[1] = state->y[0];
    }
    state->x[0] = input;
    state->y[0] = output;
    return output;
}

static gp100_precise_tone_t tone_coefficients(double tone)
{
    const double squared = tone * tone;
    return gp100_precise_tone_unit((gp100_precise_tone_t){
        {squared * -.9054494 + tone * .960216 + .04297302,
         squared * 2.716348 - tone * 2.871068 - .1222946,
         squared * -2.716348 + tone * 2.861505 + .1156907,
         squared * .9054494 - tone * .9506529 - .03636912},
        {tone + .04300836, tone * -2.983279 - .1223249,
         tone * 2.966593 + .1156554, tone * -.9833139 - .03633875}});
}

/* One channel behind the common input filters and interpolation: its volume, the tube, its tone. */
static float process_channel(gp100_supdual_od_channel_t *channel, const float points[5], float volume,
                             const gp100_precise_tone_t *tone)
{
    /* A linear 1/.7159 and .7779 at the volume of the knob. */
    const float shaped = gp100_smooth_tube_curve(&channel->history, points, volume * (129200.f / 92490.f),
                                                 100500.f / 129200.f);

    return gp100_precise_tone_process(&channel->tone, tone, 3u, shaped);
}

static bool controls_valid(uint8_t volume_1, uint8_t tone_1, uint8_t volume_2,
                           uint8_t tone_2, uint8_t output)
{
    return volume_1 <= 99u && tone_1 <= 99u && volume_2 <= 99u &&
           tone_2 <= 99u && output <= 99u;
}

__attribute__((cold)) bool gp100_supdual_od_amplifier_reset(
    gp100_supdual_od_amplifier_t *amplifier, uint8_t volume_1,
    uint8_t tone_1, uint8_t volume_2, uint8_t tone_2, uint8_t output)
{
    if (amplifier == NULL ||
        !controls_valid(volume_1, tone_1, volume_2, tone_2, output))
        return false;
    memset(amplifier, 0, sizeof(*amplifier));
    amplifier->volume_1 = amplifier->volume_1_target = volume_curve(volume_1);
    amplifier->tone_1 = amplifier->tone_1_target = 1.0f - volume_curve(tone_1);
    amplifier->volume_2 = amplifier->volume_2_target = volume_curve(volume_2);
    amplifier->tone_2 = amplifier->tone_2_target = 1.0f - linear_curve(tone_2);
    amplifier->output = amplifier->output_target = (float)output * .01f;
    amplifier->configured = true;
    return true;
}

bool gp100_supdual_od_amplifier_process(
    gp100_supdual_od_amplifier_t *amplifier, uint8_t volume_1,
    uint8_t tone_1, uint8_t volume_2, uint8_t tone_2, uint8_t output,
    float *audio, size_t frames, bool enabled)
{
    static const supdual_coefficients_t conditioning[2] = {
        {{.992346168f, -.992346168f, 0.f, 0.f},
         {1.f, -.984692395f, 0.f, 0.f},
         1u},
        {{-5.90077782f, 5.86108923f, 0.f, 0.f},
         {1.f, -.960311174f, 0.f, 0.f},
         1u}};
    gp100_precise_tone_t tone[2];
    gp100_precise_tone_t tone_ramp[2];
    bool tone_moves;
    size_t frame;
    if (amplifier == NULL || !amplifier->configured ||
        !controls_valid(volume_1, tone_1, volume_2, tone_2, output) ||
        (frames != 0u && audio == NULL) || frames > SIZE_MAX / 2u)
        return false;
    amplifier->volume_1_target = volume_curve(volume_1);
    amplifier->tone_1_target = 1.0f - volume_curve(tone_1);
    amplifier->volume_2_target = volume_curve(volume_2);
    amplifier->tone_2_target = 1.0f - linear_curve(tone_2);
    amplifier->output_target = (float)output * .01f;
    tone[0] = tone_coefficients(amplifier->tone_1);
    tone[1] = tone_coefficients(amplifier->tone_2);
    tone_moves = frames && (amplifier->tone_1 != amplifier->tone_1_target ||
                            amplifier->tone_2 != amplifier->tone_2_target);
    if (tone_moves)
    {
        gp100_precise_tone_t next[2];
        amplifier->tone_1 = glide_block(amplifier->tone_1, amplifier->tone_1_target, frames);
        amplifier->tone_2 = glide_block(amplifier->tone_2, amplifier->tone_2_target, frames);
        next[0] = tone_coefficients(amplifier->tone_1);
        next[1] = tone_coefficients(amplifier->tone_2);
        tone_ramp[0] = gp100_precise_tone_ramp(&tone[0], &next[0], frames);
        tone_ramp[1] = gp100_precise_tone_ramp(&tone[1], &next[1], frames);
    }
    for (frame = 0u; frame < frames; ++frame)
    {
        float points[5];
        float signal;
        float adaptive_gain;
        amplifier->volume_1 =
            glide(amplifier->volume_1, amplifier->volume_1_target);
        amplifier->volume_2 =
            glide(amplifier->volume_2, amplifier->volume_2_target);
        amplifier->output = glide(amplifier->output, amplifier->output_target);
        if (!enabled)
            continue;
        if (tone_moves)
        {
            gp100_precise_tone_add(&tone[0], &tone_ramp[0]);
            gp100_precise_tone_add(&tone[1], &tone_ramp[1]);
        }
        signal = filter(&amplifier->input_filter[0], conditioning[0], audio[frame * 2u] * 5.0f);
        signal = filter(&amplifier->input_filter[1], conditioning[1], signal);
        signal = gp100_smooth_tube_treble(amplifier->treble, .09f, signal);
        gp100_upsample_four(&amplifier->upsample, signal, points);
        signal = process_channel(&amplifier->channel[0], points, amplifier->volume_1, &tone[0]);
        signal += process_channel(&amplifier->channel[1], points, amplifier->volume_2, &tone[1]);
        adaptive_gain = (amplifier->volume_1 < .059100002f &&
                         amplifier->volume_2 < .059100002f)
                            ? 4.0f
                            : 2.8f;
        signal *= adaptive_gain * .5313672f * amplifier->output;
        audio[frame * 2u] = signal;
        audio[frame * 2u + 1u] = signal;
    }
    return true;
}
