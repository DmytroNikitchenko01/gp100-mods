#include "vintage_wah.h"

#include "fixed_wah_internal.h"

#include <math.h>
#include <stdint.h>
#include <string.h>

#define VINTAGE_WAH_CONTROL_SCALE 0.01f
#define VINTAGE_WAH_CONTROL_STEP 0x1.a36e2ep-14f
#define VINTAGE_WAH_SAMPLE_RATE 44100.0f
#define VINTAGE_WAH_RANGE_RAMP_FRAMES 882u      /* 20 ms */

static float move_toward(float current, float target)
{
    if (current < target) {
        current += VINTAGE_WAH_CONTROL_STEP;
        return current > target ? target : current;
    }
    if (current > target) {
        current -= VINTAGE_WAH_CONTROL_STEP;
        return current < target ? target : current;
    }
    return target;
}

static float process_filter(
    const gp100_biquad_coefficients_t *coefficients,
    gp100_biquad_channel_state_t *state,
    float input)
{
    float output = (input * coefficients->b0 +
                    state->x1 * coefficients->b1 +
                    state->x2 * coefficients->b2 -
                    state->y1 * coefficients->a1 -
                    state->y2 * coefficients->a2) / coefficients->a0;

    state->x2 = state->x1;
    state->x1 = input;
    state->y2 = state->y1;
    state->y1 = output;
    return output;
}

static void configure_input_filter(gp100_vintage_wah_t *wah,
                                   float omega)
{
    float sine = sinf(omega);
    float cosine = cosf(omega);
    float alpha = sine / 1.414f;

    wah->input_filter_coefficients.b0 = (cosine + 1.0f) * 0.5f;
    wah->input_filter_coefficients.b1 = -1.0f - cosine;
    wah->input_filter_coefficients.b2 =
        wah->input_filter_coefficients.b0;
    wah->input_filter_coefficients.a0 = alpha + 1.0f;
    wah->input_filter_coefficients.a1 = cosine * -2.0f;
    wah->input_filter_coefficients.a2 = 1.0f - alpha;
}

static bool range_valid(float range)
{
    return range >= 0.0f && range <= 99.0f;
}

static float sweep_of(float range)
{
    return range < 0.5f ? range * 0.4f : range * 1.6f - 0.6f;
}

/* The wah filter's angle at a sweep position: its cutoff, sine and cosine. */
static void set_angle(gp100_vintage_wah_t *wah,
                      float sweep_position,
                      float cutoff_low_hz,
                      float cutoff_span_hz)
{
    float omega;

    wah->sweep_position = sweep_position;
    wah->cutoff_hz = sweep_position * cutoff_span_hz + cutoff_low_hz;
    omega = wah->cutoff_hz / VINTAGE_WAH_SAMPLE_RATE * 6.2831855f;
    wah->sine = sinf(omega);
    wah->cosine = cosf(omega);
}

__attribute__((cold)) bool gp100_fixed_wah_reset(gp100_vintage_wah_t *wah,
                                float range,
                                uint8_t resonance,
                                uint8_t output_level,
                                float input_omega)
{
    if (wah == NULL || !range_valid(range) || resonance > 99u ||
        output_level > 99u) {
        return false;
    }
    memset(wah, 0, sizeof(*wah));
    wah->range = range * VINTAGE_WAH_CONTROL_SCALE;
    wah->target_range = wah->range;
    wah->target_resonance =
        (float)resonance * VINTAGE_WAH_CONTROL_SCALE;
    wah->current_resonance = wah->target_resonance;
    wah->target_output_level =
        (float)output_level * VINTAGE_WAH_CONTROL_SCALE;
    wah->current_output_level = wah->target_output_level;
    configure_input_filter(wah, input_omega);
    wah->configured = true;
    return true;
}

bool gp100_fixed_wah_process(gp100_vintage_wah_t *wah,
                                  float range,
                                  uint8_t resonance,
                                  uint8_t output_level,
                                  float resonance_blend,
                                  float dry_mix,
                                  float cutoff_low_hz,
                                  float cutoff_span_hz,
                                  float wet_gain,
                                  float *interleaved_stereo,
                                  size_t frame_count,
                                  bool enabled)
{
    size_t frame;
    float coefficient_resonance = NAN;
    float target_range;
    float start_sweep;
    float start_sine;
    float start_cosine;
    float sweep_step = 0.0f;
    float sine_step = 0.0f;
    float cosine_step = 0.0f;
    float sweep_position;
    float sine;
    float cosine;
    bool moving;

    if (wah == NULL || !wah->configured || !range_valid(range) ||
        resonance > 99u || output_level > 99u ||
        (frame_count != 0u && interleaved_stereo == NULL) ||
        frame_count > SIZE_MAX / 2u) {
        return false;
    }
    target_range = range * VINTAGE_WAH_CONTROL_SCALE;
    wah->target_resonance =
        (float)resonance * VINTAGE_WAH_CONTROL_SCALE;
    wah->target_output_level =
        (float)output_level * VINTAGE_WAH_CONTROL_SCALE;

    /* A new RANGE glides there in a straight line over 20 ms. Within a block the sweep position and the filter
     * angle's sine and cosine move linearly between their exact values at the block's ends, so sinf and cosf run
     * once per block while it moves and not at all while it is still. */
    if (!wah->angle_valid) {
        set_angle(wah, sweep_of(wah->range), cutoff_low_hz, cutoff_span_hz);
        wah->angle_valid = true;
    }
    if (target_range != wah->target_range) {
        wah->target_range = target_range;
        wah->range_step = fabsf(target_range - wah->range) *
                          (1.0f / (float)VINTAGE_WAH_RANGE_RAMP_FRAMES);
    }
    start_sweep = wah->sweep_position;
    start_sine = wah->sine;
    start_cosine = wah->cosine;
    moving = wah->range != wah->target_range && frame_count != 0u;
    if (moving) {
        const float step = wah->range_step * (float)frame_count;
        const float inverse_frames = 1.0f / (float)frame_count;

        if (fabsf(wah->target_range - wah->range) <= step) {
            wah->range = wah->target_range;
        } else {
            wah->range += wah->target_range > wah->range ? step : -step;
        }
        set_angle(wah, sweep_of(wah->range), cutoff_low_hz, cutoff_span_hz);
        sweep_step = (wah->sweep_position - start_sweep) * inverse_frames;
        sine_step = (wah->sine - start_sine) * inverse_frames;
        cosine_step = (wah->cosine - start_cosine) * inverse_frames;
    }
    sweep_position = start_sweep;
    sine = start_sine;
    cosine = start_cosine;

    for (frame = 0u; frame < frame_count; ++frame) {
        float input;
        float conditioned;
        float resonance_high;
        float resonance_low;
        float effective_resonance;
        float alpha;
        float wet;
        float output;

        wah->current_resonance = move_toward(
            wah->current_resonance, wah->target_resonance);
        wah->current_output_level = move_toward(
            wah->current_output_level, wah->target_output_level);
        if (!enabled) {
            continue;
        }

        input = (interleaved_stereo[frame * 2u] + interleaved_stereo[frame * 2u + 1u]) * 0.5f;
        conditioned = process_filter(&wah->input_filter_coefficients,
                                     &wah->input_filter_state, input);
        if (moving) {
            const float done = (float)(frame + 1u);

            sweep_position = start_sweep + sweep_step * done;
            sine = start_sine + sine_step * done;
            cosine = start_cosine + cosine_step * done;
        }
        /* While RANGE is still, the coefficients only change with Q. */
        if (moving || wah->current_resonance != coefficient_resonance) {
            coefficient_resonance = wah->current_resonance;
            resonance_high = wah->current_resonance * 9.0f + 1.0f;
            resonance_low = (resonance_high - 1.0f) *
                            (1.0f - resonance_blend) + 1.0f;
            effective_resonance = resonance_low +
                (resonance_high - resonance_low) *
                (1.0f - sweep_position);
            alpha = sine / (effective_resonance * 2.0f);

            wah->wah_filter_coefficients.b0 = alpha * wet_gain;
            wah->wah_filter_coefficients.b1 = 0.0f;
            wah->wah_filter_coefficients.b2 = -alpha * wet_gain;
            wah->wah_filter_coefficients.a0 = alpha + 1.0f;
            wah->wah_filter_coefficients.a1 = cosine * -2.0f;
            wah->wah_filter_coefficients.a2 = 1.0f - alpha;
        }

        wet = process_filter(&wah->wah_filter_coefficients,
                             &wah->wah_filter_state, conditioned);
        output = (wet + input * 0.5f * dry_mix) *
                 wah->current_output_level;
        interleaved_stereo[frame * 2u] = output;
        interleaved_stereo[frame * 2u + 1u] = output;
    }
    return true;
}

__attribute__((cold)) bool gp100_vintage_wah_reset(gp100_vintage_wah_t *wah,
                                  float range,
                                  uint8_t resonance,
                                  uint8_t output_level)
{
    return gp100_fixed_wah_reset(
        wah, range, resonance, output_level, 0x1.a1d818p-6f);
}

bool gp100_vintage_wah_process(gp100_vintage_wah_t *wah,
                                    float range,
                                    uint8_t resonance,
                                    uint8_t output_level,
                                    float *interleaved_stereo,
                                    size_t frame_count,
                                    bool enabled)
{
    return gp100_fixed_wah_process(
        wah, range, resonance, output_level,
        0.8f, 0.68f, 440.0f, 1840.0f, 7.4989f,
        interleaved_stereo, frame_count, enabled);
}
