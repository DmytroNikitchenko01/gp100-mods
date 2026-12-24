#include "equalizer.h"
#include "gp100_effect_profile.h"

#include <math.h>
#include <stdint.h>
#include <string.h>

#define GP100_TWO_PI 6.2831855f
/* One-pole glides, one step per 64-frame block: 1 - exp(-64 / (T * 44100)). */
#define GP100_EQ_BAND_GLIDE 0.0922f  /* band amplitude, T = 15 ms */
#define GP100_EQ_LEVEL_GLIDE 0.0356f /* output level, T = 40 ms */
/* After the last stereo block the right channel keeps its own histories for
 * 0.74 s: what still rings in it dies away first. The slowest band (EQ 2,
 * 50 Hz at -12 dB) needs a fraction of that for 100 dB. */
#define GP100_EQ_RIGHT_HOLD_FRAMES 32768u

#define GP100_EQ_1_INCLUDED ((GP100_PROFILE_EQUALIZER & 1u) != 0u)
#define GP100_EQ_2_INCLUDED ((GP100_PROFILE_EQUALIZER & 2u) != 0u)
#define GP100_EQ_MESS_INCLUDED ((GP100_PROFILE_EQUALIZER & 4u) != 0u)

static const float eq1_frequencies[GP100_EQUALIZER_BAND_COUNT] = {
    125.0f, 400.0f, 800.0f, 1600.0f, 4000.0f
};

static const float eq1_two_q[GP100_EQUALIZER_BAND_COUNT] = {
    1.414f, 1.76f, 1.76f, 2.334f, 1.414f
};

static const float eq2_frequencies[GP100_EQUALIZER_BAND_COUNT] = {
    50.0f, 120.0f, 400.0f, 800.0f, 2000.0f
};

static const float eq2_two_q[GP100_EQUALIZER_BAND_COUNT] = {
    1.414f, 1.414f, 1.238f, 1.414f, 1.414f
};

static bool gain_parameter_is_valid(float parameter)
{
    return parameter >= -50.0f && parameter <= 50.0f;
}

/* Coefficients divided by a0 for the band's current amplitude, so the
 * filter has no division per sample. noinline here and in glide_band():
 * small code, it runs from SDRAM through the I-cache. */
static __attribute__((noinline)) void update_normalized(
    gp100_equalizer_band_t *band)
{
    const float amplitude = band->amplitude;
    const float alpha = band->alpha;
    const float inverse = 1.0f / (1.0f + alpha / amplitude);

    band->normalized[0] = (1.0f + alpha * amplitude) * inverse;
    band->normalized[1] = band->minus_two_cos * inverse;
    band->normalized[2] = (1.0f - alpha * amplitude) * inverse;
    band->normalized[3] = (1.0f - alpha / amplitude) * inverse;
}

/* RBJ peaking filter. A gain change sets the amplitude the band glides to;
 * jump (reset) takes it at once. sin/cos only when the frequency or Q moves
 * (Mess EQ's upper bands); those small steps apply at once. */
static void set_peaking_coefficients(gp100_equalizer_band_t *band,
                                     float frequency_hz,
                                     float gain_db,
                                     float two_q,
                                     bool jump)
{
    if (jump || band->frequency_hz != frequency_hz ||
        band->two_q != two_q) {
        float angle = frequency_hz / GP100_EQUALIZER_SAMPLE_RATE *
                      GP100_TWO_PI;

        band->alpha = sinf(angle) / two_q;
        band->minus_two_cos = -2.0f * cosf(angle);
        band->frequency_hz = frequency_hz;
        band->two_q = two_q;
    }
    band->gain_db = gain_db;
    band->amplitude_target = powf(10.0f, gain_db / 40.0f);
    if (jump) {
        band->amplitude = band->amplitude_target;
    }
    update_normalized(band);
}

static void configure_standard_band(gp100_equalizer_t *equalizer,
                                    size_t band_index,
                                    float parameter,
                                    bool jump)
{
    const bool use_eq1 = GP100_EQ_1_INCLUDED &&
        (!GP100_EQ_2_INCLUDED || equalizer->type == GP100_EQUALIZER_1);
    const float *frequencies = use_eq1 ? eq1_frequencies : eq2_frequencies;
    const float *two_q = use_eq1 ? eq1_two_q : eq2_two_q;

    set_peaking_coefficients(&equalizer->bands[band_index],
                             frequencies[band_index], parameter * 0.24f,
                             two_q[band_index], jump);
}

static void configure_mess_band(gp100_equalizer_t *equalizer,
                                size_t band_index,
                                float parameter,
                                bool jump)
{
    float normalized = parameter * 0.01f + 0.5f;
    float frequency_hz;
    float gain_db;
    float two_q;

    switch (band_index) {
    case 0u:
        /* The real Mark's lowest slider ("80") sits at 88 Hz by its schematic. Valeton had 31 Hz, two octaves wide each way:
         * mostly rumble below the lowest string. The other bands agree with the schematic (372, 723, 1576 Hz), not with the
         * labels, as in the amp. */
        frequency_hz = 88.0f;
        gain_db = normalized * 24.0f - 12.0f;
        two_q = 1.424f;
        break;
    case 1u:
        frequency_hz = 370.0f;
        gain_db = normalized * 18.0f - 8.0f;
        two_q = 1.424f;
        break;
    case 2u:
        frequency_hz = normalized * 49.0f + 664.0f;
        gain_db = normalized * 20.0f - 10.0f;
        two_q = (0.727f - normalized * 0.245f) * 2.0f;
        break;
    case 3u:
        frequency_hz = normalized * 318.0f + 1446.0f;
        gain_db = normalized * 16.0f - 8.0f;
        two_q = 0.884f;
        break;
    default:
        frequency_hz = normalized * 352.0f + 5849.0f;
        gain_db = normalized * 20.0f - 10.0f;
        two_q = (0.923f - normalized * 0.241f) * 2.0f;
        break;
    }
    set_peaking_coefficients(&equalizer->bands[band_index], frequency_hz,
                             gain_db, two_q, jump);
}

static bool parameters_are_valid(gp100_equalizer_type_t type,
                                 const float *parameters)
{
    size_t band;

    const bool available = (GP100_EQ_1_INCLUDED && type == GP100_EQUALIZER_1) ||
                           (GP100_EQ_2_INCLUDED && type == GP100_EQUALIZER_2) ||
                           (GP100_EQ_MESS_INCLUDED && type == GP100_EQUALIZER_MESS);
    if (parameters == NULL || !available) {
        return false;
    }
    for (band = 0u; band < GP100_EQUALIZER_BAND_COUNT; ++band) {
        if (!gain_parameter_is_valid(parameters[band])) {
            return false;
        }
    }
    return type == GP100_EQUALIZER_MESS ||
           (parameters[5] >= 0.0f && parameters[5] <= 99.0f);
}

/* Takes the band knobs that moved. jump: their new gains at once, and so a
 * glide still under way (on reset, and while the EQ is off, so that nothing
 * glides in when it comes on). */
static void configure_changed_bands(gp100_equalizer_t *equalizer,
                                    const float *parameters,
                                    bool jump)
{
    size_t band;

    for (band = 0u; band < GP100_EQUALIZER_BAND_COUNT; ++band) {
        gp100_equalizer_band_t *settings = &equalizer->bands[band];

        if (equalizer->configured && settings->parameter == parameters[band]) {
            if (jump && settings->amplitude != settings->amplitude_target) {
                settings->amplitude = settings->amplitude_target;
                update_normalized(settings);
            }
            continue;
        }
        settings->parameter = parameters[band];
        if (GP100_EQ_MESS_INCLUDED && equalizer->type == GP100_EQUALIZER_MESS) {
            configure_mess_band(equalizer, band, parameters[band], jump);
        } else if (GP100_EQ_1_INCLUDED || GP100_EQ_2_INCLUDED) {
            configure_standard_band(equalizer, band, parameters[band], jump);
        }
    }
}

__attribute__((cold)) bool gp100_equalizer_reset(
    gp100_equalizer_t *equalizer,
    gp100_equalizer_type_t type,
    const float *parameters)
{
    if (equalizer == NULL || !parameters_are_valid(type, parameters)) {
        return false;
    }

    memset(equalizer, 0, sizeof(*equalizer));
    equalizer->type = type;
    equalizer->level = type == GP100_EQUALIZER_MESS
                           ? 1.0f
                           : parameters[5] * 0.01f;
    configure_changed_bands(equalizer, parameters, true);
    equalizer->configured = true;
    return true;
}

/* One step of a one-pole glide; lands on the target once within tolerance. */
static float glide(float value, float target, float coefficient,
                   float tolerance)
{
    const float difference = target - value;

    return fabsf(difference) < tolerance
               ? target
               : value + difference * coefficient;
}

static __attribute__((noinline)) void glide_band(gp100_equalizer_band_t *band)
{
    band->amplitude = glide(band->amplitude, band->amplitude_target,
                            GP100_EQ_BAND_GLIDE,
                            1e-5f * band->amplitude_target);
    update_normalized(band);
}

/* One band on one channel of the block (stride 2), in place. The four
 * coefficients and the history stay in registers for the whole block; the
 * band before has already run over the block, so its output is in samples[].
 * noinline: one copy of the loop for every band and both channels; it runs
 * from SDRAM through the I-cache. */
static __attribute__((noinline)) void run_band(
    const float *coefficients,
    gp100_biquad_channel_state_t *state,
    float *samples,
    size_t frame_count)
{
    const float b0 = coefficients[0];
    const float b1 = coefficients[1]; /* == a1 */
    const float b2 = coefficients[2];
    const float a2 = coefficients[3];
    float x1 = state->x1;
    float x2 = state->x2;
    float y1 = state->y1;
    float y2 = state->y2;
    size_t frame;

    for (frame = 0u; frame + 2u <= frame_count; frame += 2u) {
        /* two frames per pass, so the histories need no moves; in each,
         * the input term last: only it waits for the band before */
        const float first = samples[frame * 2u];
        const float y_first = (b1 * x1 + b2 * x2 - b1 * y1 - a2 * y2) +
                              b0 * first;
        const float second = samples[frame * 2u + 2u];
        const float y_second = (b1 * first + b2 * x1 - b1 * y_first -
                                a2 * y1) + b0 * second;

        samples[frame * 2u] = y_first;
        samples[frame * 2u + 2u] = y_second;
        x2 = first;
        x1 = second;
        y2 = y_first;
        y1 = y_second;
    }
    if (frame < frame_count) {
        const float value = samples[frame * 2u];
        const float y = (b1 * x1 + b2 * x2 - b1 * y1 - a2 * y2) + b0 * value;

        samples[frame * 2u] = y;
        x2 = x1;
        x1 = value;
        y2 = y1;
        y1 = y;
    }
    state->x1 = x1;
    state->x2 = x2;
    state->y1 = y1;
    state->y2 = y2;
}

/* The five bands in series on one channel of the block (stride 2), one band
 * over the whole block at a time, then the gain, which moves in a straight
 * line across the block. The result stays in samples[] and goes to copy[]
 * too (the same channel, or the other one for dual mono). right picks the
 * right channel's histories. noinline: one copy for both channels. */
static __attribute__((noinline)) void run_bands(
    gp100_equalizer_band_t *bands,
    bool right,
    float *samples,
    float *copy,
    size_t frame_count,
    float gain,
    float gain_step)
{
    size_t frame;
    size_t band;

    for (band = 0u; band < GP100_EQUALIZER_BAND_COUNT; ++band) {
        run_band(bands[band].normalized,
                 right ? &bands[band].state_right : &bands[band].state,
                 samples, frame_count);
    }
    for (frame = 0u; frame < frame_count; ++frame) {
        gain += gain_step;
        const float value = samples[frame * 2u] * gain;

        samples[frame * 2u] = value;
        copy[frame * 2u] = value;
    }
}

/* Whether both channels of the block are equal bit for bit. */
static bool is_dual_mono(const float *interleaved_stereo, size_t frame_count)
{
    size_t frame;

    for (frame = 0u; frame < frame_count; ++frame) {
        uint32_t left;
        uint32_t right;

        memcpy(&left, &interleaved_stereo[frame * 2u], sizeof(left));
        memcpy(&right, &interleaved_stereo[frame * 2u + 1u], sizeof(right));
        if (left != right) {
            return false;
        }
    }
    return true;
}

bool gp100_equalizer_process(
    gp100_equalizer_t *equalizer,
    const float *parameters,
    float *interleaved_stereo,
    size_t frame_count,
    bool enabled)
{
    size_t band;

    if (equalizer == NULL || !equalizer->configured ||
        !parameters_are_valid(equalizer->type, parameters) ||
        (frame_count != 0u && interleaved_stereo == NULL) ||
        frame_count > SIZE_MAX / 2u) {
        return false;
    }

    /* Mess EQ has no level knob: its gain stays 1 (x * 1.0f == x). */
    const bool scaled = equalizer->type != GP100_EQUALIZER_MESS;
    const float gain_before = scaled ? equalizer->level * 2.0f : 1.0f;

    if (scaled) {
        equalizer->level = enabled
            ? glide(equalizer->level, parameters[5] * 0.01f,
                    GP100_EQ_LEVEL_GLIDE, 0.0005f)
            : parameters[5] * 0.01f;
    }
    if (!enabled) {
        /* off: a knob moved now is in place when the EQ comes on */
        configure_changed_bands(equalizer, parameters, true);
        return true;
    }
    if (frame_count == 0u) {
        return true;
    }

    configure_changed_bands(equalizer, parameters, false);
    for (band = 0u; band < GP100_EQUALIZER_BAND_COUNT; ++band) {
        if (equalizer->bands[band].amplitude !=
            equalizer->bands[band].amplitude_target) {
            glide_band(&equalizer->bands[band]);
        }
    }
    {
        const float gain_after = scaled ? equalizer->level * 2.0f : 1.0f;
        const float gain_step = (gain_after - gain_before) / (float)frame_count;
        float *left = interleaved_stereo;
        float *right = interleaved_stereo + 1;

        const bool dual_mono = is_dual_mono(interleaved_stereo, frame_count);

        if (!dual_mono) {
            equalizer->right_hold = GP100_EQ_RIGHT_HOLD_FRAMES;
        }
        if (equalizer->right_hold == 0u) {
            /* the factory's route: filter the left channel, copy it */
            run_bands(equalizer->bands, false, left, right,
                      frame_count, gain_before, gain_step);
            for (band = 0u; band < GP100_EQUALIZER_BAND_COUNT; ++band) {
                equalizer->bands[band].state_right =
                    equalizer->bands[band].state;
            }
        } else {
            /* after a stereo effect: keep the image. When the input turns
             * dual mono, the right channel still rings with its own signal;
             * taking the left histories at once would be a click. */
            run_bands(equalizer->bands, false, left, left,
                      frame_count, gain_before, gain_step);
            run_bands(equalizer->bands, true, right, right,
                      frame_count, gain_before, gain_step);
            if (dual_mono) {
                equalizer->right_hold = equalizer->right_hold > frame_count
                    ? equalizer->right_hold - (uint32_t)frame_count : 0u;
            }
        }
    }
    return true;
}
