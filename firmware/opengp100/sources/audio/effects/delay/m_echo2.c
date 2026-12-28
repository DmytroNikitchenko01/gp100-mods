#include "m_echo2.h"

#include "audio/dsp/delay_line_internal.h"
#include "audio/effects/effect_catalog.h"

#include <math.h>
#include <string.h>

#define M_ECHO2_CONTROL_GLIDE 0x1.db8cdap-13f
/* Peak gain of the loop's low pass at any Tone. */
#define M_ECHO2_LOOP_PEAK 1.0284f
#define M_ECHO2_MOD_PHASE_STEP 0x1.757dep-12f

static bool parameters_valid(uint8_t mix,
                             float time,
                             uint8_t feedback,
                             uint8_t tone,
                             bool tempo_sync,
                             uint16_t tempo_period_ms)
{
    bool time_valid = isfinite(time) &&
        (tempo_sync ? time >= 0.0f && time <= 10.0f
                    : time >= 20.0f && time <= 4000.0f);

    return mix <= 99u && feedback <= 99u && tone <= 99u && time_valid &&
           (!tempo_sync || tempo_period_ms != 0u);
}

static void update_tone(gp100_m_echo2_t *echo)
{
    float cutoff = echo->tone * echo->tone * 4000.0f + 1000.0f;
    float tangent = tanf(cutoff * 3.1415927f / 44100.0f);
    float squared = tangent * tangent;
    float norm = 1.0f /
        (squared * 0.8071068f + tangent + 0.8071068f);

    echo->filter_b[0] = squared * 0.8071068f * norm;
    echo->filter_b[1] = echo->filter_b[0] * 2.0f;
    echo->filter_b[2] = echo->filter_b[0];
    echo->filter_a[0] = (squared - 1.0f) * 1.6142136f * norm;
    echo->filter_a[1] =
        (squared * 0.8071068f - tangent + 0.8071068f) * norm;
}

static float filter_sample(gp100_m_echo2_t *echo,
                           gp100_m_echo2_filter_t *state,
                           float input)
{
    float output = input * echo->filter_b[0] +
                   state->x[0] * echo->filter_b[1] +
                   state->x[1] * echo->filter_b[2] -
                   state->y[0] * echo->filter_a[0] -
                   state->y[1] * echo->filter_a[1];

    state->x[1] = state->x[0];
    state->x[0] = input;
    state->y[1] = state->y[0];
    state->y[0] = output;
    return output;
}

static size_t wrapped_index(size_t write, size_t delay, size_t length)
{
    return write >= delay ? write - delay : write + length - delay;
}

static float read_tap(const gp100_m_echo2_t *echo, float whole, float fraction)
{
    const size_t newer = wrapped_index(echo->tap_write, (size_t)whole, GP100_M_ECHO2_SAMPLES);
    const size_t older = newer == 0u ? GP100_M_ECHO2_SAMPLES - 1u : newer - 1u;
    const float now = echo->tap_full || newer < echo->tap_write ? echo->tap_line[newer] : 0.0f;
    const float before = echo->tap_full || older < echo->tap_write ? echo->tap_line[older] : 0.0f;

    return now * (1.0f - fraction) + before * fraction;
}

static float process_graph(gp100_m_echo2_t *echo, float input, bool time_moves)
{
    /* Only the taps at 1/4 and 4/4 of Time reach the output; the 2/4 and 3/4
     * taps only fed their own filters, so they are not computed. */
    float delay_fraction = echo->current_delay_samples -
                           floorf(echo->current_delay_samples);
    const float quarter = echo->current_delay_samples * 0.25f;
    const float quarter_whole = floorf(quarter);
    const float offset = delay_fraction - (quarter - quarter_whole);
    float taps[4];
    float fixed_delayed;
    float mod_delay;
    float mod_fraction;
    float modded;
    float main_delay;
    float main_input;
    size_t index;
    size_t previous;

    gp100_delay_write(echo->tap_line, GP100_M_ECHO2_SAMPLES,
                           &echo->tap_write, &echo->tap_full, input);
    /* The first tap takes its fraction from the whole Time. While Time moves that made a sawtooth of up to a sample, so then it
     * keeps the offset it had and afterwards walks to the new one. */
    if (echo->tap_moves && !time_moves) {
        const float left = offset - echo->tap_offset;

        if (fabsf(left) > 1.0f / 256.0f) {
            echo->tap_offset += copysignf(1.0f / 256.0f, left);
        } else {
            echo->tap_moves = false;
        }
    }
    echo->tap_moves = echo->tap_moves || time_moves;
    if (!echo->tap_moves) {
        echo->tap_offset = offset;
    }
    taps[0] = read_tap(echo, echo->tap_moves ? floorf(quarter + echo->tap_offset) : quarter_whole,
                       echo->tap_moves ? quarter + echo->tap_offset - floorf(quarter + echo->tap_offset) : delay_fraction);
    taps[3] = read_tap(echo, floorf(echo->current_delay_samples), delay_fraction);
    taps[0] = filter_sample(echo, &echo->tap_filter[0], taps[0]);
    taps[3] = filter_sample(echo, &echo->tap_filter[3], taps[3]);
    echo->early_output = (taps[0] + taps[3]) * 0.5f;

    echo->early_line[echo->early_write] = echo->early_output;
    echo->early_write++;
    if (echo->early_write == GP100_M_ECHO2_EARLY_SAMPLES) {
        echo->early_write = 0u;
    }
    fixed_delayed = echo->early_line[echo->early_write];

    mod_delay = 56.5f *
                (sinf(echo->modulation_counter * M_ECHO2_MOD_PHASE_STEP) +
                 1.0f) * 0.5f + 10.0f;
    echo->modulation_counter += 1.0f;
    if (echo->modulation_counter > 17640.0f) {
        echo->modulation_counter = fmodf(echo->modulation_counter, 17640.0f);
    }
    echo->mod_line[echo->mod_write] = fixed_delayed;
    echo->mod_write++;
    if (echo->mod_write == GP100_M_ECHO2_MOD_SAMPLES) {
        echo->mod_write = 0u;
    }
    index = wrapped_index(echo->mod_write, (size_t)mod_delay,
                          GP100_M_ECHO2_MOD_SAMPLES);
    previous = index == 0u ? GP100_M_ECHO2_MOD_SAMPLES - 1u
                           : index - 1u;
    mod_fraction = mod_delay - floorf(mod_delay);
    modded = echo->mod_line[index] * (1.0f - mod_fraction) +
             echo->mod_line[previous] * mod_fraction;

    main_input = modded + echo->main_output * echo->current_feedback;
    if (main_input > 1.7f) {
        main_input = 1.7f;
    } else if (main_input < -1.7f) {
        main_input = -1.7f;
    }
    gp100_delay_write(echo->main_line, GP100_M_ECHO2_SAMPLES,
                           &echo->main_write, &echo->main_full, main_input);
    main_delay = echo->current_delay_samples * 0.5f;
    echo->main_output = gp100_delay_read_linear_valid(
        echo->main_line, GP100_M_ECHO2_SAMPLES,
        echo->main_write, main_delay, echo->main_full);
    echo->main_output = filter_sample(echo, &echo->main_filter,
                                      echo->main_output);
    return echo->main_output * 0.5f + echo->early_output;
}

static float mix_sample(float dry, float wet, float mix,
                        bool enabled, bool trail)
{
    if (mix < 0.5f) {
        return dry + wet * mix * 2.0f;
    }
    if (!enabled && trail) {
        return dry + wet;
    }
    return wet + dry * 2.0f * (1.0f - mix);
}

bool gp100_m_echo2_reset(gp100_m_echo2_t *echo,
                              uint8_t mix,
                              float time,
                              uint8_t feedback,
                              uint8_t tone,
                              bool tempo_sync,
                              bool trail)
{
    if (echo == NULL ||
        !parameters_valid(mix, time, feedback, tone, tempo_sync, 1u)) {
        return false;
    }
    memset(echo, 0, offsetof(gp100_m_echo2_t, tap_line));
    echo->target_mix = echo->current_mix = (float)mix * 0.01f;
    echo->target_feedback = echo->current_feedback =
        gp100_delay_stable_feedback((float)feedback * 0.01f,
                                    M_ECHO2_LOOP_PEAK);
    /* In Sync the tempo is not known here: the first block sets the time. */
    echo->current_delay_samples = tempo_sync ? 0.0f :
        gp100_effect_delay_samples((uint32_t)time, tempo_sync, 1u);
    echo->target_delay_samples = echo->current_delay_samples;
    echo->tone = (float)tone * 0.01f;
    echo->early_write = GP100_M_ECHO2_EARLY_SAMPLES - 1u;
    update_tone(echo);
    echo->tempo_sync = tempo_sync;
    echo->trail = trail;
    echo->configured = true;
    return true;
}

bool gp100_m_echo2_process(gp100_m_echo2_t *echo,
                                uint8_t mix,
                                float time,
                                uint8_t feedback,
                                uint8_t tone,
                                bool tempo_sync,
                                bool trail,
                                uint16_t tempo_period_ms,
                                float *audio,
                                size_t frames,
                                bool enabled)
{
    float mix_delta;
    float feedback_delta;
    float time_delta;
    const float tone_target = (float)tone * 0.01f;
    size_t frame;

    if (echo == NULL || !echo->configured ||
        !parameters_valid(mix, time, feedback, tone, tempo_sync,
                          tempo_period_ms) ||
        (frames != 0u && audio == NULL) || frames > SIZE_MAX / 2u) {
        return false;
    }
    echo->target_mix = (float)mix * 0.01f;
    echo->target_feedback = gp100_delay_stable_feedback((float)feedback * 0.01f,
                                    M_ECHO2_LOOP_PEAK);
    echo->target_delay_samples =
        gp100_effect_delay_samples((uint32_t)time, tempo_sync, tempo_period_ms);
    /* In Sync too the time glides to a new tempo or division, like a Time
     * change in free mode; only the first block starts at the target. */
    if (echo->current_delay_samples == 0.0f) {
        echo->current_delay_samples = echo->target_delay_samples;
    }
    echo->tempo_sync = tempo_sync;
    echo->trail = trail;
    mix_delta = (echo->target_mix - echo->current_mix) *
                M_ECHO2_CONTROL_GLIDE;
    feedback_delta = (echo->target_feedback - echo->current_feedback) *
                     M_ECHO2_CONTROL_GLIDE;
    time_delta = gp100_delay_glide(&echo->current_delay_samples,
                                   echo->target_delay_samples,
                                   M_ECHO2_CONTROL_GLIDE, frames);

    for (frame = 0u; frame < frames; ++frame) {
        const float left = audio[frame * 2u];
        const float right = audio[frame * 2u + 1u];
        float wet;

        echo->current_mix += mix_delta;
        echo->current_feedback += feedback_delta;
        echo->current_delay_samples += time_delta;
        if (echo->tone != tone_target && frame % 8u == 0u) {
            /* 9 ms: the filter clicks when its corner jumps. */
            const float next = echo->tone + (tone_target - echo->tone) * 0.02f;

            echo->tone = !enabled || fabsf(tone_target - next) < 1e-3f ? tone_target : next;
            update_tone(echo);
        }
        if (!enabled && !trail) {
            if (echo->rings_active) {
                echo->tap_full = false;
                echo->main_full = false;
                memset(echo->early_line, 0, sizeof(echo->early_line));
                memset(echo->mod_line, 0, sizeof(echo->mod_line));
                echo->tap_write = 0u;
                echo->main_write = 0u;
                echo->early_write = GP100_M_ECHO2_EARLY_SAMPLES - 1u;
                echo->mod_write = 0u;
                echo->rings_active = false;
            }
            continue;
        }
        echo->rings_active = true;
        wet = process_graph(echo, enabled ? (left + right) * 0.25f : 0.0f, time_delta != 0.0f);
        audio[frame * 2u] =
            mix_sample(left, wet, echo->current_mix, enabled, trail);
        audio[frame * 2u + 1u] =
            mix_sample(right, wet, echo->current_mix, enabled, trail);
    }
    return true;
}
