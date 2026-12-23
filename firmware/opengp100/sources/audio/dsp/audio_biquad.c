#include "audio_biquad.h"

#include <stdint.h>
#include <string.h>

const gp100_biquad_coefficients_t
    GP100_PRE_CHAIN_BIQUAD_COEFFICIENTS = {
        0x1.5bf20ap-2f,
        -0x1.044d52p-3f,
        0x1.82dbe8p-9f,
        0x1.000000p+0f,
        -0x1.f7d2d8p-1f,
        0x1.97531ep-3f
    };

const gp100_biquad_coefficients_t
    GP100_POST_CHAIN_BIQUAD_COEFFICIENTS = {
        0x1.000000p+0f,
        -0x1.f7d2d8p-1f,
        0x1.97531ep-3f,
        0x1.5bf20ap-2f,
        -0x1.044d52p-3f,
        0x1.82dbe8p-9f
    };

void gp100_stereo_biquad_reset(gp100_stereo_biquad_t *filter)
{
    if (filter != NULL) {
        memset(filter, 0, sizeof(*filter));
    }
}

/* Coefficients and both histories live in locals for the whole block: the
 * stores to the audio buffer may alias the structures, so through pointers
 * GCC reloaded all ten every sample. Both channels advance in one pass, so
 * their recursions overlap. Same expression, same order, per sample.
 * noinline, noclone: the pre/post wrappers and Global EQ share one copy in
 * ITCM. */
__attribute__((noinline, noclone)) bool gp100_stereo_biquad_process(
    gp100_stereo_biquad_t *filter,
    const gp100_biquad_coefficients_t *coefficients,
    float *interleaved_stereo,
    size_t frame_count)
{
    size_t frame;

    if (filter == NULL || coefficients == NULL ||
        (frame_count != 0u && interleaved_stereo == NULL) ||
        frame_count > SIZE_MAX / 2u ||
        coefficients->a0 == 0.0f) {
        return false;
    }
    const float b0 = coefficients->b0;
    const float b1 = coefficients->b1;
    const float b2 = coefficients->b2;
    const float a0 = coefficients->a0;
    const float a1 = coefficients->a1;
    const float a2 = coefficients->a2;
    gp100_biquad_channel_state_t left = filter->channel[0];
    gp100_biquad_channel_state_t right = filter->channel[1];

    if (a0 == 1.0f) {
        /* Normalized coefficients (Global EQ): x / 1.0f == x, so this is
         * the loop below, bit for bit, without its two divisions. */
        for (frame = 0u; frame < frame_count; ++frame) {
            const size_t sample = frame * 2u;
            const float input_left = interleaved_stereo[sample];
            const float input_right = interleaved_stereo[sample + 1u];
            const float output_left =
                input_left * b0 + left.x1 * b1 + left.x2 * b2 -
                left.y1 * a1 - left.y2 * a2;
            const float output_right =
                input_right * b0 + right.x1 * b1 + right.x2 * b2 -
                right.y1 * a1 - right.y2 * a2;

            left.x2 = left.x1;
            left.x1 = input_left;
            left.y2 = left.y1;
            left.y1 = output_left;
            right.x2 = right.x1;
            right.x1 = input_right;
            right.y2 = right.y1;
            right.y1 = output_right;
            interleaved_stereo[sample] = output_left;
            interleaved_stereo[sample + 1u] = output_right;
        }
    } else {
        for (frame = 0u; frame < frame_count; ++frame) {
            const size_t sample = frame * 2u;
            const float input_left = interleaved_stereo[sample];
            const float input_right = interleaved_stereo[sample + 1u];
            const float output_left =
                (input_left * b0 + left.x1 * b1 + left.x2 * b2 -
                 left.y1 * a1 - left.y2 * a2) /
                a0;
            const float output_right =
                (input_right * b0 + right.x1 * b1 + right.x2 * b2 -
                 right.y1 * a1 - right.y2 * a2) /
                a0;

            left.x2 = left.x1;
            left.x1 = input_left;
            left.y2 = left.y1;
            left.y1 = output_left;
            right.x2 = right.x1;
            right.x1 = input_right;
            right.y2 = right.y1;
            right.y1 = output_right;
            interleaved_stereo[sample] = output_left;
            interleaved_stereo[sample + 1u] = output_right;
        }
    }
    filter->channel[0] = left;
    filter->channel[1] = right;
    return true;
}

void gp100_audio_boundaries_reset(
    gp100_audio_boundaries_t *boundaries)
{
    if (boundaries != NULL) {
        gp100_stereo_biquad_reset(&boundaries->pre_chain);
        gp100_stereo_biquad_reset(&boundaries->post_chain);
    }
}

bool gp100_audio_boundaries_process_pre(
    gp100_audio_boundaries_t *boundaries,
    float *interleaved_stereo,
    size_t frame_count)
{
    return boundaries != NULL &&
        gp100_stereo_biquad_process(
            &boundaries->pre_chain,
            &GP100_PRE_CHAIN_BIQUAD_COEFFICIENTS,
            interleaved_stereo, frame_count);
}

/* The binding feeds the pre filter the guitar's left ADC channel on both
 * sides, and two equal inputs give two equal outputs and histories. So one
 * recursion is enough: it reads the left channel, writes both and leaves the
 * right history equal to the left. The pre coefficients have a0 == 1 and
 * x / 1.0f == x, so the division is left out. Bit for bit the result of
 * gp100_audio_boundaries_process_pre() on the same input. */
bool gp100_audio_boundaries_process_pre_dual_mono(
    gp100_audio_boundaries_t *boundaries,
    float *interleaved_stereo,
    size_t frame_count)
{
    const gp100_biquad_coefficients_t *coefficients =
        &GP100_PRE_CHAIN_BIQUAD_COEFFICIENTS;
    const float b0 = coefficients->b0;
    const float b1 = coefficients->b1;
    const float b2 = coefficients->b2;
    const float a1 = coefficients->a1;
    const float a2 = coefficients->a2;
    gp100_biquad_channel_state_t state;
    size_t frame;

    if (boundaries == NULL ||
        (frame_count != 0u && interleaved_stereo == NULL) ||
        frame_count > SIZE_MAX / 2u) {
        return false;
    }
    state = boundaries->pre_chain.channel[0];
    for (frame = 0u; frame < frame_count; ++frame) {
        const float input = interleaved_stereo[frame * 2u];
        const float output =
            input * b0 + state.x1 * b1 + state.x2 * b2 -
            state.y1 * a1 - state.y2 * a2;

        state.x2 = state.x1;
        state.x1 = input;
        state.y2 = state.y1;
        state.y1 = output;
        interleaved_stereo[frame * 2u] = output;
        interleaved_stereo[frame * 2u + 1u] = output;
    }
    boundaries->pre_chain.channel[0] = state;
    boundaries->pre_chain.channel[1] = state;
    return true;
}

bool gp100_audio_boundaries_process_post(
    gp100_audio_boundaries_t *boundaries,
    float *interleaved_stereo,
    size_t frame_count)
{
    return boundaries != NULL &&
        gp100_stereo_biquad_process(
            &boundaries->post_chain,
            &GP100_POST_CHAIN_BIQUAD_COEFFICIENTS,
            interleaved_stereo, frame_count);
}
