#include "global_equalizer.h"

#include <math.h>
#include <stdint.h>
#include <string.h>

#define GP100_GLOBAL_EQ_TWO_PI 6.2831853071795864769f
#define GP100_GLOBAL_EQ_CUT_Q 0.71f
#define GP100_GLOBAL_EQ_GAIN_STEP 0.0001f
#define GP100_GLOBAL_EQ_GAIN_TARGET 0.5f
#define GLIDE_CHUNK_FRAMES 8u

enum global_filter_index {
    GLOBAL_FILTER_LOW_CUT = 0,
    GLOBAL_FILTER_BAND_1,
    GLOBAL_FILTER_BAND_2,
    GLOBAL_FILTER_BAND_3,
    GLOBAL_FILTER_BAND_4,
    GLOBAL_FILTER_HIGH_CUT
};

static float word_as_float(uint32_t word)
{
    float value;

    memcpy(&value, &word, sizeof(value));
    return value;
}

static bool decode_state(
    const gp100_sysex_global_state_t *state,
    float parameters[GP100_SYSEX_GLOBAL_PARAMETER_COUNT])
{
    size_t index;

    if (state == NULL || parameters == NULL) {
        return false;
    }
    for (index = 0u; index < GP100_SYSEX_GLOBAL_PARAMETER_COUNT;
         ++index) {
        parameters[index] = word_as_float(state->parameters[index]);
        if (!gp100_global_eq_parameter_value_valid(
                (gp100_global_eq_parameter_t)index,
                parameters[index])) {
            return false;
        }
    }
    return true;
}

static void set_cut_coefficients(gp100_biquad_coefficients_t *output,
                                 float frequency_hz,
                                 bool high_pass)
{
    const float angle = frequency_hz /
                        GP100_GLOBAL_EQUALIZER_SAMPLE_RATE *
                        GP100_GLOBAL_EQ_TWO_PI;
    const float cosine = cosf(angle);
    const float alpha = sinf(angle) /
                        (2.0f * GP100_GLOBAL_EQ_CUT_Q);

    if (high_pass) {
        output->b0 = (1.0f + cosine) * 0.5f;
        output->b1 = -(1.0f + cosine);
        output->b2 = output->b0;
    } else {
        output->b0 = (1.0f - cosine) * 0.5f;
        output->b1 = 1.0f - cosine;
        output->b2 = output->b0;
    }
    output->a0 = 1.0f + alpha;
    output->a1 = -2.0f * cosine;
    output->a2 = 1.0f - alpha;
}

static void set_peak_coefficients(gp100_biquad_coefficients_t *output,
                                  float frequency_hz,
                                  float q,
                                  float gain_db)
{
    const float angle = frequency_hz /
                        GP100_GLOBAL_EQUALIZER_SAMPLE_RATE *
                        GP100_GLOBAL_EQ_TWO_PI;
    const float amplitude = powf(10.0f, gain_db / 40.0f);
    const float alpha = sinf(angle) / (2.0f * q);
    const float cosine = cosf(angle);

    output->b0 = 1.0f + alpha * amplitude;
    output->b1 = -2.0f * cosine;
    output->b2 = 1.0f - alpha * amplitude;
    output->a0 = 1.0f + alpha / amplitude;
    output->a1 = output->b1;
    output->a2 = 1.0f - alpha / amplitude;
}

/* Divide by a0 here, once per settings change, instead of every sample:
 * gp100_stereo_biquad_process() runs a0 == 1 without a division. */
static void normalize(gp100_biquad_coefficients_t *coefficients)
{
    const float a0 = coefficients->a0;

    coefficients->b0 /= a0;
    coefficients->b1 /= a0;
    coefficients->b2 /= a0;
    coefficients->a1 /= a0;
    coefficients->a2 /= a0;
    coefficients->a0 = 1.0f;
}

void gp100_global_equalizer_reset(
    gp100_global_equalizer_t *equalizer)
{
    if (equalizer != NULL) {
        memset(equalizer, 0, sizeof(*equalizer));
    }
}

bool gp100_global_equalizer_configure(
    gp100_global_equalizer_t *equalizer,
    const gp100_sysex_global_state_t *state)
{
    gp100_global_equalizer_t next;
    float parameters[GP100_SYSEX_GLOBAL_PARAMETER_COUNT];
    size_t band;
    size_t index;

    if (equalizer == NULL || !decode_state(state, parameters)) {
        return false;
    }
    next = *equalizer;
    if (!next.configured) {
        gp100_global_equalizer_reset(&next);
    }
    next.enabled = parameters[GP100_GLOBAL_EQ_ENABLE] != 0.0f;
    set_cut_coefficients(
        &next.coefficients[GLOBAL_FILTER_LOW_CUT],
        parameters[GP100_GLOBAL_EQ_LOW_CUT_FREQUENCY],
        true);
    set_cut_coefficients(
        &next.coefficients[GLOBAL_FILTER_HIGH_CUT],
        parameters[GP100_GLOBAL_EQ_HIGH_CUT_FREQUENCY],
        false);
    /* The cuts run at every value, also at their OFF ends (19 Hz and
     * 20001 Hz), as the factory's do. */
    next.filter_active[GLOBAL_FILTER_LOW_CUT] = true;
    next.filter_active[GLOBAL_FILTER_HIGH_CUT] = true;
    for (band = 0u; band < 4u; ++band) {
        index = GP100_GLOBAL_EQ_BAND_1_FREQUENCY + band * 3u;
        /* A band at 0 dB is the identity (b == a): skipped once its history
         * is the identity's (gp100_global_equalizer_process). */
        next.filter_active[GLOBAL_FILTER_BAND_1 + band] =
            parameters[index + 2u] != 0.0f;
        set_peak_coefficients(
            &next.coefficients[GLOBAL_FILTER_BAND_1 + band],
            parameters[index], parameters[index + 1u],
            parameters[index + 2u]);
    }
    for (index = 0u; index < GP100_GLOBAL_EQUALIZER_FILTER_COUNT; ++index) {
        normalize(&next.coefficients[index]);
    }
    memcpy(next.parameters, parameters, sizeof(parameters));
    next.configured = true;
    *equalizer = next;
    return true;
}

void gp100_global_equalizer_take(
    gp100_global_equalizer_t *equalizer,
    const gp100_global_equalizer_t *next)
{
    if (equalizer->wet_frames != 0u &&
        memcmp(equalizer->coefficients, next->coefficients, sizeof(equalizer->coefficients)) != 0) {
        if (equalizer->glide_frames == 0u) {
            memcpy(equalizer->gliding, equalizer->coefficients, sizeof(equalizer->gliding));
        }
        equalizer->glide_frames = GP100_GLOBAL_EQUALIZER_FADE_FRAMES;
    }
    memcpy(equalizer->coefficients, next->coefficients, sizeof(equalizer->coefficients));
    memcpy(equalizer->parameters, next->parameters, sizeof(equalizer->parameters));
    memcpy(equalizer->filter_active, next->filter_active, sizeof(equalizer->filter_active));
    equalizer->enabled = next->enabled;
    equalizer->configured = true;
}

/* Whether the history is that of the identity (y == x), as a 0 dB band
 * leaves it once anything an earlier gain left in it has died away. */
static bool history_is_identity(const gp100_stereo_biquad_t *filter)
{
    size_t channel;

    for (channel = 0u; channel < 2u; ++channel) {
        const gp100_biquad_channel_state_t *state = &filter->channel[channel];

        if (state->y1 != state->x1 || state->y2 != state->x2) {
            return false;
        }
    }
    return true;
}

/* After a 0 dB band ran: once the difference between its output and input
 * history is down to rounding (5e-5 of the signal, -86 dB, or below a 24-bit
 * step), make it the identity, so the band is skipped from the next block.
 * A band whose rounding noise stays above that keeps running. */
static void settle_to_identity(gp100_stereo_biquad_t *filter)
{
    size_t channel;

    for (channel = 0u; channel < 2u; ++channel) {
        gp100_biquad_channel_state_t *state = &filter->channel[channel];
        const float tolerance =
            5e-5f * (fabsf(state->x1) + fabsf(state->x2)) + 1e-7f;

        if (fabsf(state->y1 - state->x1) <= tolerance &&
            fabsf(state->y2 - state->x2) <= tolerance) {
            state->y1 = state->x1;
            state->y2 = state->x2;
        }
    }
}

/* A skipped band passes its input unchanged. Keep the history it would have
 * as the identity (x == y), so that turning it on continues the signal
 * instead of starting from the history of the last time it ran. */
static void keep_identity_history(gp100_stereo_biquad_t *filter,
                                  const float *interleaved_stereo,
                                  size_t frame_count)
{
    size_t channel;

    for (channel = 0u; channel < 2u; ++channel) {
        gp100_biquad_channel_state_t *state = &filter->channel[channel];
        const float last =
            interleaved_stereo[(frame_count - 1u) * 2u + channel];
        const float before = frame_count >= 2u
            ? interleaved_stereo[(frame_count - 2u) * 2u + channel]
            : state->x1;

        state->x2 = before;
        state->y2 = before;
        state->x1 = last;
        state->y1 = last;
    }
}

static void step_towards(float *value, float target, float part)
{
    *value += (target - *value) * part;
}

/* The block while a setting moves: eight frames at a time, with coefficients on their way (between two stable filters
 * every one is stable) and with the part of the EQ between off and on. */
static bool process_moving(gp100_global_equalizer_t *equalizer, float *audio, size_t frame_count)
{
    if (equalizer->wet_frames == 0u) {
        /* Switched on: every filter starts as one that has passed its input through. */
        for (size_t filter = 0u; filter < GP100_GLOBAL_EQUALIZER_FILTER_COUNT; ++filter) {
            for (size_t side = 0u; side < 2u; ++side) {
                gp100_biquad_channel_state_t *state = &equalizer->filters[filter].channel[side];
                state->x1 = state->x2 = state->y1 = state->y2 = audio[side];
            }
        }
        equalizer->glide_frames = 0u;
    }
    for (size_t done = 0u; done < frame_count;) {
        const size_t frames = frame_count - done < GLIDE_CHUNK_FRAMES ? frame_count - done : GLIDE_CHUNK_FRAMES;
        const bool glides = equalizer->glide_frames > frames;
        float dry[GLIDE_CHUNK_FRAMES * 2u];

        if (glides) {
            const float part = (float)frames / (float)equalizer->glide_frames;

            for (size_t filter = 0u; filter < GP100_GLOBAL_EQUALIZER_FILTER_COUNT; ++filter) {
                gp100_biquad_coefficients_t *now = &equalizer->gliding[filter];
                const gp100_biquad_coefficients_t *target = &equalizer->coefficients[filter];

                step_towards(&now->b0, target->b0, part);
                step_towards(&now->b1, target->b1, part);
                step_towards(&now->b2, target->b2, part);
                step_towards(&now->a1, target->a1, part);
                step_towards(&now->a2, target->a2, part);
            }
        }
        equalizer->glide_frames = glides ? (uint8_t)(equalizer->glide_frames - frames) : 0u;
        for (size_t sample = 0u; sample < frames * 2u; ++sample) {
            dry[sample] = audio[sample];
        }
        for (size_t filter = 0u; filter < GP100_GLOBAL_EQUALIZER_FILTER_COUNT; ++filter) {
            if (!gp100_stereo_biquad_process(&equalizer->filters[filter],
                                             glides ? &equalizer->gliding[filter] : &equalizer->coefficients[filter],
                                             audio, frames)) {
                return false;
            }
        }
        for (size_t frame = 0u; frame < frames; ++frame) {
            if (equalizer->enabled && equalizer->wet_frames < GP100_GLOBAL_EQUALIZER_FADE_FRAMES) {
                ++equalizer->wet_frames;
            } else if (!equalizer->enabled && equalizer->wet_frames != 0u) {
                --equalizer->wet_frames;
            }
            const float x = (float)equalizer->wet_frames * (1.0f / (float)GP100_GLOBAL_EQUALIZER_FADE_FRAMES);
            const float wet = x * x * (3.0f - 2.0f * x);

            audio[2u * frame] = dry[2u * frame] + (audio[2u * frame] - dry[2u * frame]) * wet;
            audio[2u * frame + 1u] = dry[2u * frame + 1u] + (audio[2u * frame + 1u] - dry[2u * frame + 1u]) * wet;
        }
        audio += frames * 2u;
        done += frames;
    }
    return true;
}

bool gp100_global_equalizer_process(
    gp100_global_equalizer_t *equalizer,
    float *interleaved_stereo,
    size_t frame_count)
{
    size_t filter;

    if (equalizer == NULL || !equalizer->configured ||
        (frame_count != 0u && interleaved_stereo == NULL) ||
        frame_count > SIZE_MAX / 2u) {
        return false;
    }
    if (frame_count == 0u) {
        return true;
    }
    if (!equalizer->enabled && equalizer->wet_frames == 0u) {
        /* The gain that rises from zero is for the start of the pedal: switched on later, the EQ fades in. */
        equalizer->current_output_gain = GP100_GLOBAL_EQ_GAIN_TARGET;
        return true;
    }
    if (equalizer->enabled && equalizer->current_output_gain < GP100_GLOBAL_EQ_GAIN_TARGET) {
        /* That start: the EQ is all there, and what is still quiet needs no glide. */
        equalizer->wet_frames = GP100_GLOBAL_EQUALIZER_FADE_FRAMES;
        equalizer->glide_frames = 0u;
    }
    if (equalizer->glide_frames != 0u ||
        equalizer->wet_frames != (equalizer->enabled ? GP100_GLOBAL_EQUALIZER_FADE_FRAMES : 0u)) {
        return process_moving(equalizer, interleaved_stereo, frame_count);
    }
    for (filter = 0u; filter < GP100_GLOBAL_EQUALIZER_FILTER_COUNT;
         ++filter) {
        if (!equalizer->filter_active[filter] &&
            history_is_identity(&equalizer->filters[filter])) {
            keep_identity_history(&equalizer->filters[filter],
                                  interleaved_stereo, frame_count);
            continue;
        }
        if (!gp100_stereo_biquad_process(
                &equalizer->filters[filter],
                &equalizer->coefficients[filter],
                interleaved_stereo, frame_count)) {
            return false;
        }
        if (!equalizer->filter_active[filter]) {
            /* just set to 0 dB: it keeps running until what the old gain
             * left in its history has died away, as before, instead of
             * stopping at once (a click) */
            settle_to_identity(&equalizer->filters[filter]);
        }
    }
    /* The generic EQ targets 50% and doubles the result. The gain starts
     * at zero and advances only while Global EQ is enabled. */
    for (size_t frame = 0u;
         frame < frame_count && equalizer->current_output_gain < GP100_GLOBAL_EQ_GAIN_TARGET;
         ++frame) {
        equalizer->current_output_gain = fminf(
            equalizer->current_output_gain + GP100_GLOBAL_EQ_GAIN_STEP,
            GP100_GLOBAL_EQ_GAIN_TARGET);
        const float gain = 2.0f * equalizer->current_output_gain;
        interleaved_stereo[frame * 2u] *= gain;
        interleaved_stereo[frame * 2u + 1u] *= gain;
    }
    return true;
}
