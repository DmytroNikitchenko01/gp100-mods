#include "step_filter.h"

#include "audio/effects/effect_catalog.h"

#include <math.h>
#include <string.h>

#define STEP_FILTER_SAMPLE_RATE 44100.0f
#define STEP_FILTER_TWO_PI 6.2831855f
#define STEP_FILTER_GLIDE_FRAMES 128u   /* 2.9 ms from one step to the next: a leap in one sample clicks */

/* The peak of the band pass. A riff at the defaults is as loud as bypass: with the factory's 7.0795 it was 4.9 dB louder. */
#define STEP_FILTER_GAIN 4.03f

static bool parameters_valid(uint8_t step_1,
                             uint8_t step_2,
                             uint8_t step_3,
                             uint8_t step_4,
                             float rate,
                             bool tempo_sync)
{
    return step_1 <= 99u && step_2 <= 99u && step_3 <= 99u &&
           step_4 <= 99u && isfinite(rate) &&
           (tempo_sync ? rate >= 0.0f && rate <= 10.0f
                       : rate >= 0.1f && rate <= 10.0f);
}

static void set_parameters(gp100_step_filter_t *filter,
                           uint8_t step_1,
                           uint8_t step_2,
                           uint8_t step_3,
                           uint8_t step_4,
                           bool tempo_sync)
{
    filter->steps[0] = (float)step_1 * 0.01f;
    filter->steps[1] = (float)step_2 * 0.01f;
    filter->steps[2] = (float)step_3 * 0.01f;
    filter->steps[3] = (float)step_4 * 0.01f;
    filter->tempo_sync = tempo_sync;
}

static float biquad(gp100_biquad_channel_state_t *state,
                    float input,
                    float b0,
                    float b1,
                    float b2,
                    float a0,
                    float a1,
                    float a2)
{
    float output = (input * b0 + state->x1 * b1 + state->x2 * b2 -
                    state->y1 * a1 - state->y2 * a2) / a0;

    state->x2 = state->x1;
    state->x1 = input;
    state->y2 = state->y1;
    state->y1 = output;
    return output;
}

static float input_high_pass(gp100_step_filter_t *filter, float input)
{
    const float omega = STEP_FILTER_TWO_PI * 100.0f / STEP_FILTER_SAMPLE_RATE;
    float sine = sinf(omega);
    float cosine = cosf(omega);

    return biquad(&filter->input_high_pass, input,
                  (cosine + 1.0f) * 0.5f, -1.0f - cosine,
                  (cosine + 1.0f) * 0.5f, sine / 1.414f + 1.0f,
                  -2.0f * cosine, 1.0f - sine / 1.414f);
}

/* The sine and cosine of the band pass's angle at a step position. The sample loop computes them once per step, and
 * position, sine and cosine go to the new values in a straight line. */
static void band_pass_terms(float position, float *sine, float *cosine)
{
    float cutoff_hz = position * 1680.0f + 420.0f;
    float omega = (cutoff_hz / STEP_FILTER_SAMPLE_RATE) * STEP_FILTER_TWO_PI;
    *sine = sinf(omega);
    *cosine = cosf(omega);
}

static float dynamic_band_pass(gp100_step_filter_t *filter,
                               float input,
                               float position,
                               float sine,
                               float cosine)
{
    float alpha;

    alpha = sine / ((2.0f + (1.0f - position) * 4.0f) * 2.0f);
    return biquad(&filter->band_pass, input,
                  alpha * STEP_FILTER_GAIN, 0.0f, -alpha * STEP_FILTER_GAIN,
                  alpha + 1.0f, -2.0f * cosine, 1.0f - alpha);
}

static void aim_at(gp100_step_filter_t *filter, float step)
{
    const float per_frame = 1.0f / (float)STEP_FILTER_GLIDE_FRAMES;

    filter->selected_step = step;
    filter->cutoff_hz = step * 1680.0f + 420.0f;
    band_pass_terms(step, &filter->target_sine, &filter->target_cosine);
    filter->position_step = (step - filter->position) * per_frame;
    filter->sine_step = (filter->target_sine - filter->sine) * per_frame;
    filter->cosine_step = (filter->target_cosine - filter->cosine) * per_frame;
    filter->glide_left = STEP_FILTER_GLIDE_FRAMES;
}

static void arrive(gp100_step_filter_t *filter)
{
    filter->position = filter->selected_step;
    filter->sine = filter->target_sine;
    filter->cosine = filter->target_cosine;
    filter->glide_left = 0u;
}

static float cycle_increment(float rate,
                             bool tempo_sync,
                             uint16_t tempo_period_ms)
{
    if (!tempo_sync) {
        return rate / STEP_FILTER_SAMPLE_RATE;
    }
    if (tempo_period_ms == 0u) {
        return 0.0f;
    }
    return 1.0f / ((float)tempo_period_ms * 44.1f *
                   gp100_effect_tempo_beats_for_rate(rate));
}

bool gp100_step_filter_reset(gp100_step_filter_t *filter,
                                  uint8_t step_1,
                                  uint8_t step_2,
                                  uint8_t step_3,
                                  uint8_t step_4,
                                  float rate,
                                  bool tempo_sync)
{
    if (filter == NULL || !parameters_valid(
            step_1, step_2, step_3, step_4, rate, tempo_sync)) {
        return false;
    }
    memset(filter, 0, sizeof(*filter));
    set_parameters(filter, step_1, step_2, step_3, step_4, tempo_sync);
    aim_at(filter, filter->steps[0]);
    arrive(filter);
    filter->configured = true;
    return true;
}

bool gp100_step_filter_process(gp100_step_filter_t *filter,
                                    uint8_t step_1,
                                    uint8_t step_2,
                                    uint8_t step_3,
                                    uint8_t step_4,
                                    float rate,
                                    bool tempo_sync,
                                    uint16_t tempo_period_ms,
                                    float *interleaved_stereo,
                                    size_t frame_count,
                                    bool enabled)
{
    float cycle_increment_delta;
    size_t frame;

    if (filter == NULL || !filter->configured || !parameters_valid(
            step_1, step_2, step_3, step_4, rate, tempo_sync) ||
        (tempo_sync && tempo_period_ms == 0u) ||
        (frame_count != 0u && interleaved_stereo == NULL) ||
        frame_count > SIZE_MAX / 2u) {
        return false;
    }
    set_parameters(filter, step_1, step_2, step_3, step_4, tempo_sync);
    filter->target_cycle_increment =
        cycle_increment(rate, tempo_sync, tempo_period_ms);
    if (!enabled || filter->current_cycle_increment == 0.0f) {
        /* After a reset (a preset load) and while off, the rate is the set one at once: the pattern starts on
         * time, and a Rate moved while off does not glide in when the filter comes on. */
        filter->current_cycle_increment = filter->target_cycle_increment;
    }
    cycle_increment_delta =
        (filter->target_cycle_increment - filter->current_cycle_increment) *
        0.00022676f;
    for (frame = 0u; frame < frame_count; ++frame) {
        float phase;
        float step;
        float output;

        if (!enabled) {
            continue;
        }
        filter->current_cycle_increment += cycle_increment_delta;
        /* The pattern position is a phase in cycles (0..1): a new Rate changes how fast it moves, not where it is. */
        phase = filter->phase;
        step = filter->steps[(unsigned)(phase > 0.25f) +
                             (unsigned)(phase > 0.5f) +
                             (unsigned)(phase > 0.75f)];
        filter->phase += filter->current_cycle_increment;
        if (filter->phase >= 1.0f) {
            filter->phase -= 1.0f;
        }
        output = input_high_pass(filter, (interleaved_stereo[frame * 2u] +
                                          interleaved_stereo[frame * 2u + 1u]) * 0.5f);
        if (step != filter->selected_step) {
            aim_at(filter, step);
        }
        if (filter->glide_left > 1u) {
            filter->position += filter->position_step;
            filter->sine += filter->sine_step;
            filter->cosine += filter->cosine_step;
            --filter->glide_left;
        } else if (filter->glide_left == 1u) {
            arrive(filter);
        }
        output = dynamic_band_pass(filter, output, filter->position,
                                   filter->sine, filter->cosine);
        interleaved_stereo[frame * 2u] = output;
        interleaved_stereo[frame * 2u + 1u] = output;
    }
    return true;
}
