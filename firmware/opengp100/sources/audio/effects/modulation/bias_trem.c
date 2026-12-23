#include "bias_trem.h"

#include "audio/dsp/lfo_internal.h"
#include "audio/effects/effect_catalog.h"

#include <math.h>
#include <string.h>

#define BIAS_TREM_SAMPLE_RATE 44100.0f
#define BIAS_TREM_CONTROL_GLIDE 0x1.db8cdap-13f

static bool parameters_valid(uint8_t depth,
                             float rate,
                             uint8_t level,
                             bool tempo_sync,
                             uint8_t bias,
                             uint16_t tempo_period_ms)
{
    bool rate_valid = isfinite(rate) &&
        (tempo_sync ? rate >= 0.0f && rate <= 10.0f
                    : rate >= 0.1f && rate <= 10.0f);

    return depth <= 99u && level <= 99u && bias <= 99u && rate_valid &&
           (!tempo_sync || tempo_period_ms != 0u);
}

static float rate_step(float rate,
                       bool tempo_sync,
                       uint16_t tempo_period_ms)
{
    if (tempo_sync) {
        return 1.0f / ((float)tempo_period_ms * 44.1f *
                       gp100_effect_tempo_beats_for_rate(rate));
    }
    return rate / BIAS_TREM_SAMPLE_RATE;
}

/* Bias 0..99 clips the LFO at 1..0.2575 and scales it back to +-1. */
static float inverse_limit(uint8_t bias)
{
    return 1.0f / ((1.0f - (float)bias * 0.01f) * 0.75f + 0.25f);
}

bool gp100_bias_trem_reset(gp100_bias_trem_t *tremolo,
                                uint8_t depth,
                                float rate,
                                uint8_t level,
                                bool tempo_sync,
                                uint8_t bias)
{
    if (tremolo == NULL ||
        !parameters_valid(depth, rate, level, tempo_sync, bias, 1u)) {
        return false;
    }
    memset(tremolo, 0, sizeof(*tremolo));
    tremolo->target_depth = (float)depth * 0.01f;
    tremolo->current_depth = tremolo->target_depth;
    tremolo->target_level = (float)level * 0.01f;
    tremolo->current_level = tremolo->target_level;
    tremolo->target_inverse_limit = inverse_limit(bias);
    tremolo->current_inverse_limit = tremolo->target_inverse_limit;
    tremolo->rate_selector = (uint8_t)rate;
    tremolo->tempo_sync = tempo_sync;
    tremolo->configured = true;
    return true;
}

bool gp100_bias_trem_process(gp100_bias_trem_t *tremolo,
                                  uint8_t depth,
                                  float rate,
                                  uint8_t level,
                                  bool tempo_sync,
                                  uint8_t bias,
                                  uint16_t tempo_period_ms,
                                  float *restrict interleaved_stereo,
                                  size_t frame_count,
                                  bool enabled)
{
    float depth_delta;
    float rate_delta;
    float level_delta;
    float limit_delta;
    size_t frame;

    if (tremolo == NULL || !tremolo->configured ||
        !parameters_valid(depth, rate, level, tempo_sync, bias,
                          tempo_period_ms) ||
        (frame_count != 0u && interleaved_stereo == NULL) ||
        frame_count > SIZE_MAX / 2u) {
        return false;
    }
    tremolo->target_depth = (float)depth * 0.01f;
    tremolo->target_rate_step = rate_step(rate, tempo_sync, tempo_period_ms);
    tremolo->target_level = (float)level * 0.01f;
    tremolo->target_inverse_limit = inverse_limit(bias);
    tremolo->rate_selector = (uint8_t)rate;
    tremolo->tempo_sync = tempo_sync;
    if (tremolo->current_rate_step == 0.0f) {
        /* After a reset the LFO starts at its rate instead of gliding up from 0. */
        tremolo->current_rate_step = tremolo->target_rate_step;
    }
    if (!enabled) {
        /* Off: a knob moved now is in place when the block comes back on. */
        tremolo->current_depth = tremolo->target_depth;
        tremolo->current_rate_step = tremolo->target_rate_step;
        tremolo->current_level = tremolo->target_level;
        tremolo->current_inverse_limit = tremolo->target_inverse_limit;
    }
    depth_delta = (tremolo->target_depth - tremolo->current_depth) *
                  BIAS_TREM_CONTROL_GLIDE;
    rate_delta = (tremolo->target_rate_step - tremolo->current_rate_step) *
                 BIAS_TREM_CONTROL_GLIDE;
    level_delta = (tremolo->target_level - tremolo->current_level) *
                  BIAS_TREM_CONTROL_GLIDE;
    limit_delta = (tremolo->target_inverse_limit -
                   tremolo->current_inverse_limit) * BIAS_TREM_CONTROL_GLIDE;

    for (frame = 0u; frame < frame_count; ++frame) {
        float input;
        float lfo;
        float modulated;
        float output;

        if (!enabled) {
            continue;
        }
        tremolo->current_depth += depth_delta;
        tremolo->current_rate_step += rate_delta;
        tremolo->current_level += level_delta;
        tremolo->current_inverse_limit += limit_delta;
        input = interleaved_stereo[frame * 2u];
        /* a square wave: the sign of sin(2 pi phase) */
        lfo = (int32_t)tremolo->lfo_phase > 0 ? 1.0f : -1.0f;
        tremolo->square_sum +=
            lfo - tremolo->square_history[tremolo->square_index];
        tremolo->square_history[tremolo->square_index] = lfo;
        tremolo->square_index++;
        if (tremolo->square_index == 50u) {
            tremolo->square_index = 0u;
        }
        /* clip at +-limit and scale back to +-1 */
        lfo = tremolo->square_sum * 0.02f * tremolo->current_inverse_limit;
        tremolo->lfo_phase +=
            gp100_lfo_increment(tremolo->current_rate_step);
        if (lfo > 1.0f) {
            lfo = 1.0f;
        } else if (lfo < -1.0f) {
            lfo = -1.0f;
        }
        modulated = ((1.0f - tremolo->current_depth) * input +
                     input * (lfo + 1.0f) * 0.5f *
                         tremolo->current_depth) * tremolo->current_level;
        /* The old output biquad (b = -a but for one coefficient) was -1
         * within 1.4e-5 at every frequency. */
        output = modulated * -2.0f;
        interleaved_stereo[frame * 2u] = output;
        interleaved_stereo[frame * 2u + 1u] = output;
    }
    return true;
}
