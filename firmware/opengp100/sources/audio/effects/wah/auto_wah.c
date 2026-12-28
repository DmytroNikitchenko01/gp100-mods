#include "auto_wah.h"

#include "audio/effects/effect_catalog.h"
#include "audio/dsp/knob_ramp_internal.h"

#include <math.h>
#include <stdint.h>
#include <string.h>

#define AUTO_WAH_CONTROL_SCALE 0.01f
#define AUTO_WAH_SMOOTHING_STEP 0x1.db8cdap-13f
#define AUTO_WAH_SAMPLE_RATE 44100.0f

/* A riff at the defaults as loud as bypass: with the factory's 5 it was 6.1 dB quieter. */
#define AUTO_WAH_LEVEL 10.1f

static bool parameters_valid(uint8_t depth,
                             float rate,
                             uint8_t output_level,
                             uint8_t low,
                             uint8_t resonance,
                             uint8_t high,
                             bool tempo_sync,
                             uint16_t tempo_period_ms)
{
    return depth <= 99u && output_level <= 99u && low <= 99u &&
           resonance <= 99u && high <= 99u &&
           rate >= 0.0f &&
           ((!tempo_sync && rate <= 99.0f) ||
            (tempo_sync && rate <= 10.0f && tempo_period_ms != 0u));
}

/* The LFO is a triangle: the phase runs 0..1 and back, so one cycle takes 2 / phase_step samples. */
static float phase_step(float rate,
                        bool tempo_sync,
                        uint16_t tempo_period_ms)
{
    if (tempo_sync) {
        float period_samples = (float)tempo_period_ms * 44.1f;

        return 1.0f / (period_samples * gp100_effect_tempo_beats((uint8_t)rate) * 0.5f);
    }
    /* Rate is in Hz (0.1..10): one sweep up and down per period. */
    return rate * (2.0f / AUTO_WAH_SAMPLE_RATE);
}

static void set_immediate_parameters(gp100_auto_wah_t *wah,
                                     uint8_t low,
                                     uint8_t resonance,
                                     uint8_t high)
{
    wah->low_hz = (float)low * AUTO_WAH_CONTROL_SCALE * 300.0f + 200.0f;
    wah->high_hz = (float)high * AUTO_WAH_CONTROL_SCALE * 4000.0f + 1000.0f;
    wah->target_resonance = (float)resonance * 9.0f * AUTO_WAH_CONTROL_SCALE + 1.0f;
}

static float process_filter(gp100_auto_wah_t *wah, float input)
{
    gp100_biquad_channel_state_t *state = &wah->filter_state;
    const gp100_biquad_coefficients_t *c = &wah->filter_coefficients;
    float output = (input * c->b0 + state->x1 * c->b1 +
                    state->x2 * c->b2 - state->y1 * c->a1 -
                    state->y2 * c->a2) / c->a0;

    state->x2 = state->x1;
    state->x1 = input;
    state->y2 = state->y1;
    state->y1 = output;
    return output;
}

bool gp100_auto_wah_reset(gp100_auto_wah_t *wah,
                               uint8_t depth,
                               float rate,
                               uint8_t output_level,
                               uint8_t low,
                               uint8_t resonance,
                               uint8_t high,
                               bool tempo_sync)
{
    if (wah == NULL || !parameters_valid(depth, rate, output_level, low,
                                          resonance, high, tempo_sync, 1u)) {
        return false;
    }
    memset(wah, 0, sizeof(*wah));
    wah->target_depth = (float)depth * AUTO_WAH_CONTROL_SCALE;
    wah->current_depth = wah->target_depth;
    wah->target_output_level =
        (float)output_level * AUTO_WAH_CONTROL_SCALE;
    wah->current_output_level = wah->target_output_level;
    wah->phase_direction = 1.0f;
    wah->rate = (uint8_t)rate;
    wah->tempo_sync = tempo_sync;
    set_immediate_parameters(wah, low, resonance, high);
    wah->resonance = wah->target_resonance;
    wah->configured = true;
    return true;
}

bool gp100_auto_wah_process(gp100_auto_wah_t *wah,
                                 uint8_t depth,
                                 float rate,
                                 uint8_t output_level,
                                 uint8_t low,
                                 uint8_t resonance,
                                 uint8_t high,
                                 bool tempo_sync,
                                 uint16_t tempo_period_ms,
                                 float *interleaved_stereo,
                                 size_t frame_count,
                                 bool enabled)
{
    float depth_delta;
    float phase_step_delta;
    float output_level_delta;
    size_t frame;

    if (wah == NULL || !wah->configured ||
        !parameters_valid(depth, rate, output_level, low, resonance, high,
                          tempo_sync, tempo_period_ms) ||
        (frame_count != 0u && interleaved_stereo == NULL) ||
        frame_count > SIZE_MAX / 2u) {
        return false;
    }

    wah->target_depth = (float)depth * AUTO_WAH_CONTROL_SCALE;
    wah->target_phase_step = phase_step(rate, tempo_sync, tempo_period_ms);
    wah->target_output_level =
        (float)output_level * AUTO_WAH_CONTROL_SCALE;
    wah->rate = (uint8_t)rate;
    wah->tempo_sync = tempo_sync;
    set_immediate_parameters(wah, low, resonance, high);

    if (!enabled) {
        /* off: knobs moved now are in place when the wah comes on */
        wah->current_depth = wah->target_depth;
        wah->current_output_level = wah->target_output_level;
        wah->resonance = wah->target_resonance;
    }
    if (!enabled || !wah->phase_step_set) {
        /* The sweep also starts at its rate after a reset (a preset load), instead of gliding up from 0. Reset
         * cannot set it: a synced rate needs the tempo. */
        wah->current_phase_step = wah->target_phase_step;
        wah->phase_step_set = true;
    }
    depth_delta = (wah->target_depth - wah->current_depth) *
                  AUTO_WAH_SMOOTHING_STEP;
    phase_step_delta = (wah->target_phase_step - wah->current_phase_step) *
                       AUTO_WAH_SMOOTHING_STEP;
    output_level_delta =
        (wah->target_output_level - wah->current_output_level) *
        AUTO_WAH_SMOOTHING_STEP;

    const float resonance_before = wah->resonance;
    const float resonance_after = gp100_gain_follow(resonance_before, wah->target_resonance);
    gp100_gain_ramp_t resonance_ramp = gp100_gain_ramp(resonance_before, resonance_after, frame_count);

    for (frame = 0u; frame < frame_count; ++frame) {
        float input;
        float tangent;
        float tangent_squared;
        float denominator;
        float wet;
        float output;

        if (!enabled) {
            continue;
        }
        wah->current_depth += depth_delta;
        wah->current_phase_step += phase_step_delta;
        wah->current_output_level += output_level_delta;
        wah->resonance = gp100_gain_ramp_next(&resonance_ramp);
        wah->phase += wah->phase_direction * wah->current_phase_step;
        if (wah->phase >= 1.0f) {
            wah->phase_direction = -1.0f;
            wah->phase = 1.0f;
        } else if (wah->phase < 0.0f) {
            wah->phase_direction = 1.0f;
            wah->phase = 0.0f;
        }

        wah->cutoff_hz = wah->low_hz +
            (wah->high_hz - wah->low_hz) * wah->phase * wah->current_depth;
        tangent = tanf(wah->cutoff_hz * 3.1415927f /
                       AUTO_WAH_SAMPLE_RATE);
        tangent_squared = tangent * tangent;
        denominator = tangent + tangent_squared * wah->resonance +
                      wah->resonance;
        wah->filter_coefficients.b0 = tangent / denominator;
        wah->filter_coefficients.b1 = 0.0f;
        wah->filter_coefficients.b2 = -wah->filter_coefficients.b0;
        wah->filter_coefficients.a0 = 1.0f;
        wah->filter_coefficients.a1 =
            wah->resonance * 2.0f * (tangent_squared - 1.0f) /
            denominator;
        wah->filter_coefficients.a2 =
            (tangent_squared * wah->resonance - tangent +
             wah->resonance) / denominator;

        input = (interleaved_stereo[frame * 2u] + interleaved_stereo[frame * 2u + 1u]) * 0.5f;
        wet = process_filter(wah, input);
        output = wet * AUTO_WAH_LEVEL * wah->current_output_level;
        interleaved_stereo[frame * 2u] = output;
        interleaved_stereo[frame * 2u + 1u] = output;
    }
    if (enabled) {
        wah->resonance = resonance_after;
    }
    return true;
}
