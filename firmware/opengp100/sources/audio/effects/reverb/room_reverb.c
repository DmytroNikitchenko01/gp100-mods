#include "room_reverb.h"

#include "audio/dsp/delay_line_internal.h"
#include "audio/dsp/pitch_window_internal.h"
#include "reverb_fdn_internal.h"

#include <math.h>
#include <stddef.h>
#include <string.h>

#define ROOM_CONTROL_GLIDE (10.0f / 44100.0f)
#define ROOM_LFO_STEP (2048.0f / 44100.0f)
#define ROOM_LFO_SCALE (6.2831853071795864769f / 2048.0f)
/* Delay memory cleared per bypassed block after switching off without trails. */
#define ROOM_CLEAR_BYTES_PER_BLOCK 4096u

typedef gp100_room_biquad_coefficients_t room_biquad_coefficients_t;

static const gp100_reverb_fdn_profile_t room_profile = {
    {1369.0f, 1849.0f, 3125.0f, 2809.0f},
    0.75f, 0.0f,
    -0.05f, -0.05f,
    0.125450000166893f, 0.0232948027551174f,
    0.7123792767524719f,
    1.0f,
    0.015f, 1.0f,
    false, false, false, false, false, false, false
};

/* Reachable entries from the shared factory decay table, in ten-thousandths, but entry 1: the factory's 0 made Decay 1
 * sound as Decay 0. 406 is where entries 2-30 put it: they follow 974 * (Decay - 0.82)^0.51 within +-38. */
static const uint16_t decay_taper[100] = {
    0, 406, 1093, 1411, 1785, 1996, 2275, 2444, 2677, 2822,
    3027, 3218, 3340, 3514, 3625, 3787, 3890, 4041, 4139, 4281,
    4418, 4507, 4638, 4723, 4848, 4929, 5049, 5127, 5243, 5318,
    5429, 5538, 5610, 5715, 5785, 5887, 5954, 6054, 6119, 6216,
    6311, 6374, 6467, 6529, 6620, 6679, 6768, 6827, 6914, 6971,
    7057, 7141, 7196, 7279, 7333, 7414, 7468, 7548, 7600, 7678,
    7756, 7807, 7883, 7934, 8009, 8058, 8132, 8181, 8253, 8302,
    8373, 8444, 8491, 8561, 8608, 8677, 8723, 8791, 8836, 8904,
    8971, 9015, 9081, 9125, 9190, 9233, 9298, 9340, 9404, 9446,
    9509, 9572, 9614, 9676, 9717, 9778, 9819, 9879, 9920, 9980};

static bool parameters_valid(uint8_t mix, uint8_t predelay, uint8_t decay)
{
    return mix <= 99u && predelay <= 100u && decay <= 99u;
}

static float decay_gain(uint8_t decay,
                        const gp100_reverb_fdn_profile_t *profile)
{
    const float taper = (float)decay_taper[decay] / 10000.0f;

    return taper * profile->decay_scale + profile->decay_offset;
}

static room_biquad_coefficients_t diffusion_coefficients(
    const gp100_reverb_fdn_profile_t *profile,
    float damping,
    float lo_end,
    float hi_end)
{
    const float shelf_a = powf(10.0f,
        profile->dynamic_shelf_filter
            ? -0.3f + hi_end * 0.003f
            : (profile->dynamic_damping
            ? (-0.5f - damping * 5.0f) / 20.0f
            : (profile->dynamic_tone
                ? -(1.0f - damping) * 3.0f / 20.0f
                : profile->shelf_a_exponent)));
    const float shelf_b = powf(10.0f,
        profile->dynamic_shelf_filter
            ? (profile->shimmer_input ? -0.3f : -0.125f) +
              lo_end * 0.003f
            : profile->shelf_b_exponent);
    const float low_warp = profile->dynamic_damping
        ? profile->low_warp_angle : tanf(profile->low_warp_angle);
    const float high_warp = tanf(profile->high_warp_angle);
    const float p0 = 2.0f / (shelf_a + 1.0f);
    const float p1 = 2.0f / (1.0f / shelf_a + 1.0f);
    const float q0 = 2.0f / (shelf_b + 1.0f);
    const float q1 = 2.0f / (1.0f / shelf_b + 1.0f);
    const float denominator = (low_warp + p0) *
                              (high_warp * q0 + 1.0f);
    room_biquad_coefficients_t coefficients;

    if (profile->dynamic_damping) {
        const float dynamic_denominator =
            (low_warp + p0) * 1.0510042f;

        coefficients.b0 = (low_warp + p1) * -0.9484042f /
                          dynamic_denominator;
        coefficients.b1 = ((low_warp + p1) * 1.0515958f +
                            (low_warp - p1) * -0.9484042f) /
                           dynamic_denominator;
        coefficients.b2 = (low_warp - p1) * 1.0515958f /
                          dynamic_denominator;
        coefficients.a1 = ((low_warp + p0) * -0.9489958f +
                            (low_warp - p0) * 1.0510042f) /
                           dynamic_denominator;
        coefficients.a2 = (low_warp - p0) * -0.9489958f /
                          dynamic_denominator;
        return coefficients;
    }

    coefficients.b0 = ((low_warp + p1) *
                       (high_warp * q1 - 1.0f)) / denominator;
    coefficients.b1 = ((low_warp + p1) *
                        (high_warp * q1 + 1.0f) +
                        (low_warp - p1) *
                        (high_warp * q1 - 1.0f)) / denominator;
    coefficients.b2 = ((low_warp - p1) *
                       (high_warp * q1 + 1.0f)) / denominator;
    coefficients.a1 = ((low_warp + p0) *
                        (high_warp * q0 - 1.0f) +
                        (low_warp - p0) *
                        (high_warp * q0 + 1.0f)) / denominator;
    coefficients.a2 = ((low_warp - p0) *
                       (high_warp * q0 - 1.0f)) / denominator;
    return coefficients;
}

static room_biquad_coefficients_t output_coefficients(
    const gp100_reverb_fdn_profile_t *profile)
{
    const float angle = profile->output_angle;
    const float sine = sinf(angle);
    const float cosine = cosf(angle);
    const float a0 = 1.0f + sine / 1.414f;
    room_biquad_coefficients_t coefficients;

    coefficients.b0 = (1.0f - cosine) * 0.5f / a0;
    coefficients.b1 = (1.0f - cosine) / a0;
    coefficients.b2 = coefficients.b0;
    coefficients.a1 = -2.0f * cosine / a0;
    coefficients.a2 = (1.0f - sine / 1.414f) / a0;
    return coefficients;
}

static float biquad_process(gp100_room_biquad_state_t *state,
                            room_biquad_coefficients_t coefficients,
                            float input)
{
    float output = input * coefficients.b0 + state->x1 * coefficients.b1 +
                   state->x2 * coefficients.b2 -
                   state->y1 * coefficients.a1 -
                   state->y2 * coefficients.a2;

    state->x2 = state->x1;
    state->x1 = input;
    state->y2 = state->y1;
    state->y1 = output;
    return output;
}

/* Each line is a ring exactly as long as its tap (every profile's taps are whole samples): the sample read back is the
 * one written `tap` - 1 samples earlier, as the linear read of the 4100-sample line returned (now * 1 + previous * 0),
 * and writing and reading walk the same cache lines. */
static inline float fdn_delay(gp100_room_reverb_t *reverb,
                              size_t line,
                              size_t tap,
                              float input)
{
    const size_t cursor = reverb->fdn_write[line];
    const size_t read = cursor + 1u == tap ? 0u : cursor + 1u;

    /* vmaxnm/vminnm: the same value as the compare chain for every number (only a NaN would differ). */
    input = fminf(fmaxf(input, -1.7f), 1.7f);
    reverb->fdn_line[line][cursor] = input;
    reverb->fdn_write[line] = read;
    return reverb->fdn_line[line][read];
}

static float predelay_process(
    gp100_room_reverb_t *reverb,
    const gp100_reverb_fdn_profile_t *profile,
    float current_predelay,
    float lfo_phase,
    float input)
{
    float lfo = sinf(lfo_phase * ROOM_LFO_SCALE);
    float delay = current_predelay * 4410.0f +
                  (1.0f - lfo * profile->predelay_mod_depth) * 2205.0f;
    float delayed;

    reverb->predelay[reverb->predelay_write] = input;
    reverb->predelay_write++;
    if (reverb->predelay_write == GP100_ROOM_PREDELAY_SAMPLES) {
        reverb->predelay_write = 0u;
    }
    delayed = gp100_delay_read_linear(
        reverb->predelay, GP100_ROOM_PREDELAY_SAMPLES,
        reverb->predelay_write, delay);
    return (input + delayed) * 0.5f;
}

/* Both channels' grains move in lockstep (the same phases and write cursor from every reset and clear on), so the
 * phase step, the read positions and the window are computed once for the pair; the arithmetic per channel is the
 * same. Not inlined: in the loop that all ten reverbs share, the register pressure made the other nine slower. */
static __attribute__((noinline)) void shimmer_pitch_process(
    gp100_room_reverb_t *reverb,
    float input_left,
    float input_right,
    float *output_left,
    float *output_right)
{
    float shifted[2] = {0.0f, 0.0f};
    float output[2];
    size_t write = reverb->pitch_write[0];
    size_t grain;
    size_t channel;

    reverb->pitch_buffer[0][write] = input_left;
    reverb->pitch_buffer[1][write] = input_right;
    write++;
    if (write == GP100_SHIMMER_PITCH_SAMPLES) {
        write = 0u;
    }
    reverb->pitch_write[0] = write;
    reverb->pitch_write[1] = write;
    for (grain = 0u; grain < 2u; ++grain) {
        uint32_t phase = reverb->pitch_phase[0][grain];
        size_t offset;
        size_t current;
        size_t previous;
        float fraction;
        float window;

        phase = (phase + GP100_PITCH_PHASE_LIMIT - 256u) %
                GP100_PITCH_PHASE_LIMIT;
        reverb->pitch_phase[0][grain] = phase;
        reverb->pitch_phase[1][grain] = phase;
        offset = (size_t)(phase >> 8u);
        current = (write + GP100_SHIMMER_PITCH_SAMPLES - offset) %
                  GP100_SHIMMER_PITCH_SAMPLES;
        previous = current == 0u ? GP100_SHIMMER_PITCH_SAMPLES - 1u
                                 : current - 1u;
        fraction = (float)(phase & 0xffu) / 256.0f;
        window = gp100_pitch_window_value(reverb->pitch_window, phase);
        for (channel = 0u; channel < 2u; ++channel) {
            const float sample = reverb->pitch_buffer[channel][current] *
                                 (1.0f - fraction) +
                                 reverb->pitch_buffer[channel][previous] * fraction;

            shifted[channel] += sample * window;
        }
    }
    for (channel = 0u; channel < 2u; ++channel) {
        const float scaled = shifted[channel] * 1.5f / 32768.0f;

        output[channel] = scaled * 0.5347844362258911f +
            reverb->pitch_previous_input[channel] * 0.5347844362258911f -
            reverb->pitch_previous_output[channel] * 0.06956888735294342f;
        reverb->pitch_previous_input[channel] = scaled;
        reverb->pitch_previous_output[channel] = output[channel];
    }
    *output_left = output[0];
    *output_right = output[1];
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

_Static_assert(offsetof(gp100_room_reverb_t, fdn_line) ==
                   offsetof(gp100_room_reverb_t, predelay) +
                   sizeof(((gp100_room_reverb_t *)0)->predelay),
               "the pre-delay and the FDN lines are one region");

/* Zero the next `budget` bytes of the delay memory still to clear: the pre-delay and the FDN lines, then the shimmer's
 * buffers. */
static void clear_histories(gp100_room_reverb_t *reverb, bool pitch_shift,
                            size_t budget)
{
    const size_t network = sizeof(reverb->predelay) + sizeof(reverb->fdn_line);
    const size_t total = network +
                         (pitch_shift ? sizeof(reverb->pitch_buffer) : 0u);

    while (reverb->clear_pending && budget != 0u) {
        const size_t at = reverb->clear_offset;
        const size_t end = at < network ? network : total;
        uint8_t *const base = at < network
            ? (uint8_t *)reverb->predelay + at
            : (uint8_t *)reverb->pitch_buffer + (at - network);
        const size_t count = end - at < budget ? end - at : budget;

        memset(base, 0, count);
        reverb->clear_offset = at + count;
        budget -= count;
        if (reverb->clear_offset >= total) {
            reverb->clear_pending = false;
        }
    }
}

/* Everything but the delay memory is reset at once; the memory follows in clear_histories(), a part per bypassed
 * block. Clearing it all in one block (100-134 KB, byte by byte in newlib's memset) took 410-541k instructions. The
 * output is the same: the effect stays bypassed while the clear runs, and switching it on, or Trail On, finishes the
 * clear first. */
static void clear_network(gp100_room_reverb_t *reverb, bool pitch_shift)
{
    memset(reverb->diffusion_filter, 0, sizeof(reverb->diffusion_filter));
    memset(reverb->output_filter, 0, sizeof(reverb->output_filter));
    memset(reverb->feedback_state, 0, sizeof(reverb->feedback_state));
    memset(reverb->fdn_write, 0, sizeof(reverb->fdn_write));
    reverb->predelay_write = 0u;
    reverb->lfo_phase = 0.0f;
    reverb->history_written = false;
    reverb->clear_pending = true;
    reverb->clear_offset = 0u;
    if (pitch_shift) {
        memset(reverb->pitch_previous_input, 0, sizeof(reverb->pitch_previous_input));
        memset(reverb->pitch_previous_output, 0, sizeof(reverb->pitch_previous_output));
        memset(reverb->pitch_write, 0, sizeof(reverb->pitch_write));
        reverb->pitch_phase[0][0] = 0u;
        reverb->pitch_phase[1][0] = 0u;
        reverb->pitch_phase[0][1] = GP100_PITCH_PHASE_LIMIT / 2u;
        reverb->pitch_phase[1][1] = GP100_PITCH_PHASE_LIMIT / 2u;
    }
}

bool gp100_reverb_fdn_reset(
    gp100_room_reverb_t *reverb,
    const gp100_reverb_fdn_profile_t *profile,
    uint8_t mix,
    uint8_t predelay,
    uint8_t decay,
    uint8_t damping,
    int8_t lo_end,
    int8_t hi_end,
    bool trail)
{
    if (reverb == NULL || !parameters_valid(mix, predelay, decay) ||
        ((profile->dynamic_damping || profile->dynamic_tone) &&
         damping > 99u) ||
        (profile->dynamic_shelf_filter &&
         (lo_end < -50 || lo_end > 50 ||
          hi_end < -50 || hi_end > 50))) {
        return false;
    }
    memset(reverb, 0, sizeof(*reverb));
    reverb->target_mix = reverb->current_mix = (float)mix * 0.01f;
    reverb->target_predelay = reverb->current_predelay =
        (float)predelay * 0.01f;
    reverb->decay = decay_gain(decay, profile);
    reverb->damping = (float)damping * 0.01f;
    reverb->lo_end = (float)lo_end;
    reverb->hi_end = (float)hi_end;
    if (profile->shimmer_input) {
        reverb->pitch_phase[0][1] = GP100_PITCH_PHASE_LIMIT / 2u;
        reverb->pitch_phase[1][1] = GP100_PITCH_PHASE_LIMIT / 2u;
        gp100_pitch_build_window(reverb->pitch_window);
    }
    reverb->trail = trail;
    reverb->bypass_cleared = profile->shimmer_input;
    reverb->configured = true;
    return true;
}

bool gp100_reverb_fdn_process(
    gp100_room_reverb_t *reverb,
    const gp100_reverb_fdn_profile_t *profile,
    uint8_t mix,
    uint8_t predelay,
    uint8_t decay,
    uint8_t damping,
    int8_t lo_end,
    int8_t hi_end,
    bool trail,
    float *audio,
    size_t frames,
    bool enabled)
{
    room_biquad_coefficients_t diffusion;
    room_biquad_coefficients_t output;
    float mix_delta;
    float predelay_delta;
    float feedback;
    size_t frame;

    if (reverb == NULL || !reverb->configured ||
        !parameters_valid(mix, predelay, decay) ||
        ((profile->dynamic_damping || profile->dynamic_tone) &&
         damping > 99u) ||
        (profile->dynamic_shelf_filter &&
         (lo_end < -50 || lo_end > 50 ||
          hi_end < -50 || hi_end > 50)) ||
        (frames != 0u && audio == NULL) || frames > SIZE_MAX / 2u) {
        return false;
    }
    reverb->target_mix = (float)mix * 0.01f;
    reverb->target_predelay = (float)predelay * 0.01f;
    reverb->decay = decay_gain(decay, profile);
    reverb->damping = (float)damping * 0.01f;
    reverb->lo_end = (float)lo_end;
    reverb->hi_end = (float)hi_end;
    if (!reverb->coefficients_valid ||
        reverb->coefficient_damping != damping ||
        reverb->coefficient_lo_end != lo_end ||
        reverb->coefficient_hi_end != hi_end) {
        if (!reverb->coefficients_valid) {
            reverb->output_coefficients = output_coefficients(profile);
        }
        reverb->diffusion_coefficients = diffusion_coefficients(
            profile, reverb->damping, reverb->lo_end, reverb->hi_end);
        reverb->coefficient_damping = damping;
        reverb->coefficient_lo_end = lo_end;
        reverb->coefficient_hi_end = hi_end;
        reverb->coefficients_valid = true;
    }
    diffusion = reverb->diffusion_coefficients;
    output = reverb->output_coefficients;
    reverb->trail = trail;
    mix_delta = (reverb->target_mix - reverb->current_mix) *
                ROOM_CONTROL_GLIDE;
    predelay_delta = (reverb->target_predelay -
                      reverb->current_predelay) * ROOM_CONTROL_GLIDE;
    feedback = reverb->decay * (profile->full_matrix ? 0.5f : 0.7071f);
    if (frames != 0u && (enabled || trail)) {
        reverb->history_written = true;
    }

    if (!enabled && !trail) {
        /* Bypassed without trails: the controls keep gliding, the network is cleared once. */
        for (frame = 0u; frame < frames; ++frame) {
            reverb->current_mix += mix_delta;
            reverb->current_predelay += predelay_delta;
            reverb->lfo_phase += profile->predelay_mod_rate * ROOM_LFO_STEP;
            if (reverb->lfo_phase >= 2048.0f) {
                reverb->lfo_phase -= 2048.0f;
            }
            if (!reverb->bypass_cleared) {
                if (reverb->history_written) {
                    clear_network(reverb, profile->shimmer_input);
                }
                /* Preserve the phase reset even when the histories are fresh. */
                reverb->lfo_phase = 0.0f;
                reverb->bypass_cleared = true;
            }
        }
        clear_histories(reverb, profile->shimmer_input,
                        ROOM_CLEAR_BYTES_PER_BLOCK);
        return true;
    }
    clear_histories(reverb, profile->shimmer_input, SIZE_MAX);
    {
        /* The state that every sample touches lives in locals: stores to the audio buffer and to the delay lines may
         * alias the struct, so through the pointer the compiler reloads all of it every sample. */
        const size_t tap0 = (size_t)profile->delay_samples[0];
        const size_t tap1 = (size_t)profile->delay_samples[1];
        const size_t tap2 = (size_t)profile->delay_samples[2];
        const size_t tap3 = (size_t)profile->delay_samples[3];
        const bool full_matrix = profile->full_matrix;
        const bool filter_output_sum = profile->filter_output_sum;
        const bool shimmer = profile->shimmer_input;
        const bool output_filter = !profile->skip_output_filter;
        const float mod_rate = profile->predelay_mod_rate;
        const float left_output_gain = profile->left_output_gain;
        gp100_room_biquad_state_t diffusion_state[4];
        gp100_room_biquad_state_t output_state[2];
        float state[4];
        float current_mix = reverb->current_mix;
        float current_predelay = reverb->current_predelay;
        float lfo_phase = reverb->lfo_phase;

        memcpy(diffusion_state, reverb->diffusion_filter, sizeof(diffusion_state));
        memcpy(output_state, reverb->output_filter, sizeof(output_state));
        memcpy(state, reverb->feedback_state, sizeof(state));
        if (frames != 0u) {
            reverb->bypass_cleared = false;
        }
        for (frame = 0u; frame < frames; ++frame) {
            float dry_left = audio[frame * 2u];
            float dry_right = audio[frame * 2u + 1u];
            float injection;
            float delayed[4];
            float wet_left;
            float wet_right;

            current_mix += mix_delta;
            current_predelay += predelay_delta;
            lfo_phase += mod_rate * ROOM_LFO_STEP;
            if (lfo_phase >= 2048.0f) {
                lfo_phase -= 2048.0f;
            }
            {
                /* Switched off with Trail On, the network runs on silence: what is still in the pre-delay (and the
                 * shimmer's buffers) plays out into the tail instead of coming back when the effect is switched on
                 * again. */
                const float in_left = enabled ? dry_left : 0.0f;
                const float in_right = enabled ? dry_right : 0.0f;
                float input = (in_left + in_right) * 0.5f;

                if (shimmer) {
                    float shifted_left;
                    float shifted_right;

                    shimmer_pitch_process(reverb,
                                          in_left + diffusion_state[0].y1,
                                          in_right + diffusion_state[1].y1,
                                          &shifted_left, &shifted_right);
                    input = ((in_left * 0.6f + shifted_left * 0.4f) +
                             (in_right * 0.6f + shifted_right * 0.4f)) * 0.5f;
                }
                injection = predelay_process(reverb, profile, current_predelay,
                                             lfo_phase, input) * 0.3f;
            }
            if (full_matrix) {
                const float s0 = state[0];
                const float s1 = state[1];
                const float s2 = state[2];
                const float s3 = state[3];

                delayed[0] = fdn_delay(reverb, 0u, tap0,
                                       feedback * (s0 + s1 + s2 + s3) +
                                       injection);
                delayed[1] = fdn_delay(reverb, 1u, tap1,
                                       feedback * (s0 - s1 + s2 - s3) +
                                       injection);
                delayed[2] = fdn_delay(reverb, 2u, tap2,
                                       feedback * (s0 + s1 - s2 - s3) +
                                       injection);
                delayed[3] = fdn_delay(reverb, 3u, tap3,
                                       feedback * (s0 - s1 - s2 + s3) +
                                       injection);
            } else {
                delayed[0] = fdn_delay(reverb, 0u, tap0,
                                       feedback * (state[1] + state[2]) +
                                       injection);
                delayed[1] = fdn_delay(reverb, 1u, tap1,
                                       -feedback * (state[0] + state[3]) +
                                       injection);
                delayed[2] = fdn_delay(reverb, 2u, tap2,
                                       feedback * (state[0] - state[3]) +
                                       injection);
                delayed[3] = fdn_delay(reverb, 3u, tap3,
                                       feedback * (state[1] - state[2]) +
                                       injection);
            }
            if (filter_output_sum) {
                memcpy(state, delayed, sizeof(delayed));
                wet_left = biquad_process(&diffusion_state[0],
                                          diffusion, delayed[0] + delayed[2]);
                wet_right = biquad_process(&diffusion_state[1],
                                           diffusion,
                                           delayed[1] + delayed[3]);
                wet_left *= left_output_gain;
            } else {
                state[0] = biquad_process(&diffusion_state[0],
                                          diffusion, delayed[0]);
                state[1] = biquad_process(&diffusion_state[1],
                                          diffusion, delayed[1]);
                state[2] = biquad_process(&diffusion_state[2],
                                          diffusion, delayed[2]);
                state[3] = biquad_process(&diffusion_state[3],
                                          diffusion, delayed[3]);
                wet_left = (state[0] + state[2]) * left_output_gain;
                wet_right = state[1] + state[3];
            }
            if (output_filter) {
                wet_left = biquad_process(&output_state[0], output,
                                          wet_left);
                wet_right = biquad_process(&output_state[1], output,
                                           wet_right);
            }
            audio[frame * 2u] = mix_sample(dry_left, wet_left,
                                           current_mix, enabled, trail);
            audio[frame * 2u + 1u] = mix_sample(dry_right, wet_right,
                                                current_mix,
                                                enabled, trail);
        }
        memcpy(reverb->diffusion_filter, diffusion_state, sizeof(diffusion_state));
        memcpy(reverb->output_filter, output_state, sizeof(output_state));
        memcpy(reverb->feedback_state, state, sizeof(state));
        reverb->current_mix = current_mix;
        reverb->current_predelay = current_predelay;
        reverb->lfo_phase = lfo_phase;
    }
    return true;
}

bool gp100_room_reverb_reset(gp100_room_reverb_t *reverb,
                                  uint8_t mix,
                                  uint8_t predelay,
                                  uint8_t decay,
                                  bool trail)
{
    return gp100_reverb_fdn_reset(reverb, &room_profile, mix,
                                       predelay, decay, 0u, 0, 0, trail);
}

bool gp100_room_reverb_process(gp100_room_reverb_t *reverb,
                                    uint8_t mix,
                                    uint8_t predelay,
                                    uint8_t decay,
                                    bool trail,
                                    float *audio,
                                    size_t frames,
                                    bool enabled)
{
    return gp100_reverb_fdn_process(reverb, &room_profile, mix,
                                         predelay, decay, 0u, 0, 0, trail,
                                         audio, frames, enabled);
}
