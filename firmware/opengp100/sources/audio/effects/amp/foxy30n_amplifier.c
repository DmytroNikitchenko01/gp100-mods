#include "foxy30n_amplifier.h"

#include "power_envelope_internal.h"
#include "audio/dsp/knob_ramp_internal.h"

#include <math.h>
#include <string.h>

typedef struct foxy30n_coefficients
{
    float b[3];
    float a[3];
    size_t order;
} foxy30n_coefficients_t;

static float control_curve(uint8_t value, float exponent)
{
    float index = floorf((float)value * 2.55f) - 2.f;
    if (index < 0.f)
        index = 0.f;
    if (index > 251.f)
        index = 251.f;
    return floorf(powf(index / 251.f, exponent) * 10000.f) * .0001f;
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

static float filter(gp100_foxy30n_filter_t *state,
                    foxy30n_coefficients_t coefficients, float input)
{
    float output = coefficients.b[0] * input;
    size_t i;
    for (i = 0u; i < coefficients.order; ++i)
        output += coefficients.b[i + 1u] * state->x[i] -
                  coefficients.a[i + 1u] * state->y[i];
    output /= coefficients.a[0];
    for (i = 2u; i != 0u; --i)
    {
        state->x[i] = state->x[i - 1u];
        state->y[i] = state->y[i - 1u];
    }
    state->x[0] = input;
    state->y[0] = output;
    return output;
}

static foxy30n_coefficients_t normal_volume_coefficients(float volume)
{
    return (foxy30n_coefficients_t){
        {volume * .9997588f, volume * -.9997588f, 0.f},
        {1.f, -.9995177f, 0.f},
        1u};
}

static foxy30n_coefficients_t bright_volume_coefficients(float volume)
{
    float square = volume * volume;
    return (foxy30n_coefficients_t){
        {square - volume * 1.022676f, square * -2.f + volume * 2.f,
         square - volume * .9773243f},
        {square - volume * .9997588f - .02292244f,
         square * -2.f + volume * 2.f - .00001094019f,
         square - volume * 1.000241f + .0229115f},
        2u};
}

static float cut_filter_scale(float cut)
{
    return powf(10.f, (15.f - cut * 50.f) / 20.f);
}

static foxy30n_coefficients_t cut_filter_coefficients(float scale)
{
    float tangent = tanf(.284951717f);
    float forward = 2.f / (scale + 1.f);
    float reverse = 2.f / (1.f / scale + 1.f);
    float den = (tangent + forward) * (tangent + 1.f);
    return (foxy30n_coefficients_t){
        {(tangent + reverse) * (tangent - 1.f) / den,
         ((tangent + reverse) * (tangent + 1.f) +
          (tangent - reverse) * (tangent - 1.f)) /
             den,
         (tangent - reverse) * (tangent + 1.f) / den},
        {1.f,
         ((tangent + forward) * (tangent - 1.f) +
          (tangent - forward) * (tangent + 1.f)) /
             den,
         (tangent - forward) * (tangent - 1.f) / den},
        2u};
}

static float output_shelf_scale(float cut)
{
    return powf(10.f, cut * -13.f / 40.f);
}

static foxy30n_coefficients_t output_shelf_coefficients(float scale)
{
    const float frequency = 1.42475855f;
    float k = sinf(frequency) / 1.414f;
    float shared = -2.f * cosf(frequency);
    return (foxy30n_coefficients_t){{k * scale + 1.f, shared, 1.f - k * scale},
                                    {k / scale + 1.f, shared, 1.f - k / scale},
                                    2u};
}

/* The power stage (gp100_clean_stage_block) bends sooner while the note is loud, and the level is evened out after it. */
static float stage_drive(float envelope)
{
    return envelope * 1.5f + .3f;
}

static float stage_level(float drive)
{
    return fmaxf(1.f / (drive * 3.f + 1.f), .17f);
}

/* One sample while the Bright switch turns: from one way to the other in 6 ms. */
static __attribute__((noinline)) float turn_bright(gp100_foxy30n_amplifier_t *amplifier, float signal, bool bright)
{
    /* The filter that comes in goes on from what the other one gave: no jump. */
    if (amplifier->bright_share == 0.0f)
        amplifier->bright_volume_filter = amplifier->normal_volume_filter;
    else if (amplifier->bright_share == 1.0f)
        amplifier->normal_volume_filter = amplifier->bright_volume_filter;
    const float plain =
        filter(&amplifier->normal_volume_filter,
               normal_volume_coefficients(amplifier->volume), signal);
    const float shine =
        filter(&amplifier->bright_volume_filter,
               bright_volume_coefficients(amplifier->volume), signal);
    amplifier->bright_share =
        gp100_switch_follow(amplifier->bright_share, bright);
    return plain + amplifier->bright_share * (shine - plain);
}

bool gp100_foxy30n_amplifier_reset(
    gp100_foxy30n_amplifier_t *amplifier, uint8_t volume, uint8_t cut,
    uint8_t master, bool bright)
{
    if (amplifier == NULL || volume > 99u || cut > 99u || master > 99u)
        return false;
    memset(amplifier, 0, sizeof(*amplifier));
    amplifier->volume = amplifier->volume_target = control_curve(volume, 2.f);
    amplifier->cut = amplifier->cut_target = control_curve(cut, 3.f);
    amplifier->master = amplifier->master_target = (float)master * .01f;
    amplifier->bright = bright;
    amplifier->bright_share = bright ? 1.0f : 0.0f;
    amplifier->configured = true;
    return true;
}

bool gp100_foxy30n_amplifier_process(
    gp100_foxy30n_amplifier_t *amplifier, uint8_t volume, uint8_t cut,
    uint8_t master, bool bright, float *audio, size_t frames, bool enabled)
{
    static const foxy30n_coefficients_t input[2] = {
        {{6.59388924f, -9.44703102f, 2.85672092f},
         {1.f, -1.42653096f, .427327514f},
         2u},
        {{9.44703102f, 8.1678772f, .8710531f},
         {1.f, .742128074f, .0126189f},
         2u}};
    static const foxy30n_coefficients_t envelope = {
        {GP100_ENVELOPE_10_MS_B0, 0.f, 0.f},
        {1.f, GP100_ENVELOPE_10_MS_A1, GP100_ENVELOPE_10_MS_A2},
        2u};
    size_t frame;
    /* Both CUT filters take a powf of the gliding CUT value. Redo the powf only when that value changes (every
     * sample while it glides, then never): the same value gives the same result, so the output is unchanged. */
    float cut_after;
    float cut_key = NAN;
    float cut_scale = 1.f;
    float shelf_scale = 1.f;
    if (amplifier == NULL || !amplifier->configured || volume > 99u ||
        cut > 99u || master > 99u || (frames != 0u && audio == NULL) ||
        frames > SIZE_MAX / 2u)
        return false;
    amplifier->volume_target = control_curve(volume, 2.f);
    amplifier->cut_target = control_curve(cut, 3.f);
    amplifier->master_target = (float)master * .01f;
    amplifier->bright = bright;
    const bool turning = amplifier->bright_share != (bright ? 1.0f : 0.0f);
    cut_after = amplifier->cut;
    for (frame = 0u; frame < frames; ++frame)
    {
        float signal;
        float level;
        amplifier->volume = glide(amplifier->volume, amplifier->volume_target);
        amplifier->cut = glide(amplifier->cut, amplifier->cut_target);
        amplifier->master = glide(amplifier->master, amplifier->master_target);
        if (!enabled)
        {
            amplifier->bright_share = bright ? 1.0f : 0.0f;
            continue;
        }
        if (!(amplifier->cut == cut_key))
        {
            cut_key = amplifier->cut;
            cut_scale = cut_filter_scale(cut_key);
        }
        signal = filter(&amplifier->input_filter[0], input[0],
                        audio[frame * 2u] * 1.1f);
        signal = filter(&amplifier->input_filter[1], input[1], signal);
        if (turning)
            signal = turn_bright(amplifier, signal, bright);
        else if (amplifier->bright)
            signal =
                filter(&amplifier->bright_volume_filter,
                       bright_volume_coefficients(amplifier->volume), signal);
        else
            signal =
                filter(&amplifier->normal_volume_filter,
                       normal_volume_coefficients(amplifier->volume), signal);
        signal *= amplifier->master;
        signal = filter(&amplifier->cut_filter,
                        cut_filter_coefficients(cut_scale), signal);
        level = filter(&amplifier->envelope_filter, envelope, fabsf(signal));
        amplifier->sag = gp100_power_sag(amplifier->sag, level);
        audio[frame * 2u] = signal;
        audio[frame * 2u + 1u] = stage_drive(amplifier->sag);
    }
    if (enabled)
        gp100_clean_stage_block(&amplifier->power_stage, audio, frames);
    /* The cut glides here once more, for the shelf after the stage. */
    cut_key = NAN;
    for (frame = 0u; frame < frames && enabled; ++frame)
    {
        float signal;
        cut_after = glide(cut_after, amplifier->cut_target);
        if (!(cut_after == cut_key))
        {
            cut_key = cut_after;
            shelf_scale = output_shelf_scale(cut_key);
        }
        signal = audio[frame * 2u] * .1f * stage_level(audio[frame * 2u + 1u]);
        signal = filter(&amplifier->output_shelf,
                        output_shelf_coefficients(shelf_scale), signal);
        signal *= 30.492f;
        audio[frame * 2u] = signal;
        audio[frame * 2u + 1u] = signal;
    }
    return true;
}
