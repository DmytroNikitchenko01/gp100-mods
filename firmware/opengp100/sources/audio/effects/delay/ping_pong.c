#include "ping_pong.h"

#include "audio/dsp/delay_line_internal.h"

#include "audio/effects/effect_catalog.h"

#include <math.h>
#include <string.h>

#define PING_PONG_CONTROL_GLIDE 0x1.db8cdap-13f

static bool parameters_valid(uint8_t mix,
                             uint8_t feedback,
                             float time,
                             bool tempo_sync,
                             uint16_t tempo_period_ms)
{
    bool time_valid = isfinite(time) &&
        (tempo_sync ? time >= 0.0f && time <= 10.0f
                    : time >= 20.0f && time <= 4000.0f);

    return mix <= 99u && feedback <= 99u && time_valid &&
           (!tempo_sync || tempo_period_ms != 0u);
}

/* The echoes pass the colour filters (low pass 8.8 kHz Q 1.0, high pass
 * 400 Hz Q 0.8) twice per round trip, which peaks +2.5 dB at 6.6 kHz, so
 * from FdBk 75 the loop gain passed 1 and the echoes grew into the clamp.
 * Where FdBk x that peak would pass the knee, the returning echo goes
 * through one more filter before FdBk: a peaking cut (times a scale from
 * FdBk 92), per FdBk the least cut, mostly 4 .. 9 kHz, that keeps the loop
 * gain at every frequency below the knee curve, which approaches 0.99
 * (0.97 + 0.02 x / (1 + x)). Coefficients b0 b1 b2 a1 a2 (a0 = 1); each row
 * also holds every lower FdBk below 0.989. Up to FdBk 72 the loop is the
 * original one. */
#define PING_PONG_CAP_FIRST 73u
#define PING_PONG_CAP_KNEE 0.97f
#define PING_PONG_LOOP_PEAK 1.3357f /* |H|^2 at 6.6 kHz, rounded up */
static const float ping_pong_cap[27][5] = {
    {0x1.ffe7e6p-1f, -0x1.d2488cp-1f, 0x1.2f1bdp-1f, -0x1.d2488cp-1f, 0x1.2f03b6p-1f}, /* 73 */
    {0x1.ff1786p-1f, -0x1.d1e96cp-1f, 0x1.2f45ecp-1f, -0x1.d1e96cp-1f, 0x1.2e5d74p-1f}, /* 74 */
    {0x1.fdfaacp-1f, -0x1.d166cap-1f, 0x1.2f7e72p-1f, -0x1.d166cap-1f, 0x1.2d791ep-1f}, /* 75 */
    {0x1.fcc3f4p-1f, -0x1.d0d78p-1f, 0x1.2fbab6p-1f, -0x1.d0d78p-1f, 0x1.2c7eaap-1f}, /* 76 */
    {0x1.fb8312p-1f, -0x1.d042a8p-1f, 0x1.2ff76ep-1f, -0x1.d042a8p-1f, 0x1.2b7a8p-1f}, /* 77 */
    {0x1.fa3e36p-1f, -0x1.cfab1p-1f, 0x1.303352p-1f, -0x1.cfab1p-1f, 0x1.2a7188p-1f}, /* 78 */
    {0x1.f8f7dap-1f, -0x1.cf11dap-1f, 0x1.306dep-1f, -0x1.cf11dap-1f, 0x1.2965bap-1f}, /* 79 */
    {0x1.f7b02ap-1f, -0x1.ce7714p-1f, 0x1.30a70cp-1f, -0x1.ce7714p-1f, 0x1.285736p-1f}, /* 80 */
    {0x1.f6638ep-1f, -0x1.cdd908p-1f, 0x1.30df66p-1f, -0x1.cdd908p-1f, 0x1.2742f6p-1f}, /* 81 */
    {0x1.f5044ep-1f, -0x1.cd3114p-1f, 0x1.311914p-1f, -0x1.cd3114p-1f, 0x1.261d64p-1f}, /* 82 */
    {0x1.f40e82p-1f, -0x1.e67bdep-1f, 0x1.3573ecp-1f, -0x1.e67bdep-1f, 0x1.29826ep-1f}, /* 83 */
    {0x1.f2cb4p-1f, -0x1.e5d6b6p-1f, 0x1.35a45ap-1f, -0x1.e5d6b6p-1f, 0x1.286f9ap-1f}, /* 84 */
    {0x1.f186c8p-1f, -0x1.e52feep-1f, 0x1.35d34ep-1f, -0x1.e52feep-1f, 0x1.275a16p-1f}, /* 85 */
    {0x1.f040bcp-1f, -0x1.e48756p-1f, 0x1.3600cep-1f, -0x1.e48756p-1f, 0x1.26418ap-1f}, /* 86 */
    {0x1.ee7678p-1f, -0x1.e398a4p-1f, 0x1.363de4p-1f, -0x1.e398a4p-1f, 0x1.24b45cp-1f}, /* 87 */
    {0x1.ec386ep-1f, -0x1.d5124ep-1f, 0x1.20509ep-1f, -0x1.d5124ep-1f, 0x1.0c890ap-1f}, /* 88 */
    {0x1.ea6a54p-1f, -0x1.d4261p-1f, 0x1.20959ap-1f, -0x1.d4261p-1f, 0x1.0affeep-1f}, /* 89 */
    {0x1.e8e9b4p-1f, -0x1.f9df4p-1f, 0x1.3b4792p-1f, -0x1.f9df4p-1f, 0x1.243146p-1f}, /* 90 */
    {0x1.e768f8p-1f, -0x1.f9049ep-1f, 0x1.3b6cbep-1f, -0x1.f9049ep-1f, 0x1.22d5b6p-1f}, /* 91 */
    {0x1.e50b44p-1f, -0x1.ea1264p-1f, 0x1.2607d6p-1f, -0x1.ea1264p-1f, 0x1.0b131ap-1f}, /* 92 */
    {0x1.e17dfap-1f, -0x1.b52b2cp-1f, 0x1.ebe9e4p-2f, -0x1.b52b2cp-1f, 0x1.aee5d8p-2f}, /* 93 */
    {0x1.ddca52p-1f, -0x1.b2d732p-1f, 0x1.eb91cep-2f, -0x1.b3ee3p-1f, 0x1.aac6fp-2f}, /* 94 */
    {0x1.d8575p-1f, -0x1.a30c56p-1f, 0x1.c1e928p-2f, -0x1.a85a42p-1f, 0x1.843efap-2f}, /* 95 */
    {0x1.d3fcfap-1f, -0x1.a983fcp-1f, 0x1.e023dcp-2f, -0x1.b46d1ep-1f, 0x1.ac6d58p-2f}, /* 96 */
    {0x1.cf2fc2p-1f, -0x1.a52684p-1f, 0x1.db3758p-2f, -0x1.b46ce2p-1f, 0x1.ac6c94p-2f}, /* 97 */
    {0x1.ca7168p-1f, -0x1.a0d066p-1f, 0x1.d64592p-2f, -0x1.b4745ap-1f, 0x1.ac857p-2f}, /* 98 */
    {0x1.c53f18p-1f, -0x1.9217aap-1f, 0x1.afabdcp-2f, -0x1.a85f3ap-1f, 0x1.844f7ep-2f}, /* 99 */
};

static void initialize_color(gp100_ping_pong_t *echo)
{
    float angle = 0x1.40f83ap+0f;
    float sine = sinf(angle);
    float cosine = cosf(angle);
    gp100_ping_pong_coefficients_t *low =
        &echo->color_coefficients[0];
    gp100_ping_pong_coefficients_t *high =
        &echo->color_coefficients[1];

    low->b[0] = (1.0f - cosine) * 0.5f;
    low->b[1] = 1.0f - cosine;
    low->b[2] = low->b[0];
    low->a[0] = sine * 0.5f + 1.0f;
    low->a[1] = cosine * -2.0f;
    low->a[2] = 1.0f - sine * 0.5f;

    angle = 0x1.d2dd6ap-5f;
    sine = sinf(angle);
    cosine = cosf(angle);
    high->b[0] = (cosine + 1.0f) * 0.5f;
    high->b[1] = -1.0f - cosine;
    high->b[2] = high->b[0];
    high->a[0] = sine / 1.6f + 1.0f;
    high->a[1] = cosine * -2.0f;
    high->a[2] = 1.0f - sine / 1.6f;
}

/* GCC keeps this a call (two per frame); inlined it is cheaper. */
static inline __attribute__((always_inline)) float delay_sample(
    gp100_ping_pong_t *echo, size_t path, float input)
{

    if (input > 2.0f) {
        input = 2.0f;
    } else if (input < -2.0f) {
        input = -2.0f;
    }
    gp100_delay_write(echo->delay_line[path], GP100_PING_PONG_SAMPLES,
                           &echo->write_index[path], &echo->delay_full[path], input);
    return gp100_delay_read_linear_valid(
        echo->delay_line[path], GP100_PING_PONG_SAMPLES,
        echo->write_index[path], echo->current_delay_samples, echo->delay_full[path]);
}

static float filter_sample(gp100_ping_pong_filter_t *state,
                           const gp100_ping_pong_coefficients_t *c,
                           float input)
{
    float output = (input * c->b[0] + state->x[0] * c->b[1] +
                    state->x[1] * c->b[2] - state->y[0] * c->a[1] -
                    state->y[1] * c->a[2]) / c->a[0];

    state->x[1] = state->x[0];
    state->x[0] = input;
    state->y[1] = state->y[0];
    state->y[0] = output;
    return output;
}

static float color_sample(gp100_ping_pong_t *echo,
                          size_t path,
                          float input)
{
    input = filter_sample(&echo->color[path][0],
                          &echo->color_coefficients[0], input);
    return filter_sample(&echo->color[path][1],
                         &echo->color_coefficients[1], input);
}

/* Row of ping_pong_cap for the largest feedback of this block, 0 below the
 * knee. */
static size_t cap_row(float feedback)
{
    float row;

    if (!(feedback * PING_PONG_LOOP_PEAK > PING_PONG_CAP_KNEE)) {
        return 0u;
    }
    row = ceilf(feedback * 100.0f - 0.001f);
    if (row < (float)PING_PONG_CAP_FIRST) {
        return PING_PONG_CAP_FIRST;
    }
    return row > 99.0f ? 99u : (size_t)row;
}

static void select_cap(gp100_ping_pong_t *echo, size_t row)
{
    if (row == echo->cap_row) {
        return;
    }
    if (row != 0u) {
        memcpy(echo->cap_coefficients, ping_pong_cap[row - PING_PONG_CAP_FIRST],
               sizeof(echo->cap_coefficients));
        if (echo->cap_row == 0u) {
            /* start from a steady state at the returning sample */
            echo->cap_state[0] = echo->cap_state[1] = echo->loop_output[0];
            echo->cap_state[2] = echo->cap_state[3] = echo->loop_output[0];
        }
    }
    echo->cap_row = row;
}

/* c and state are the frame loop's local copies, so they stay in
 * registers. */
static inline __attribute__((always_inline)) float cap_sample(
    const float c[5], float state[4], float input) /* x1 x2 y1 y2 */
{
    float output = input * c[0] + state[0] * c[1] + state[1] * c[2] -
                   state[2] * c[3] - state[3] * c[4];

    state[1] = state[0];
    state[0] = input;
    state[3] = state[2];
    state[2] = output;
    return output;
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

bool gp100_ping_pong_reset(gp100_ping_pong_t *echo,
                                uint8_t mix,
                                uint8_t feedback,
                                float time,
                                bool tempo_sync,
                                bool trail)
{
    if (echo == NULL ||
        !parameters_valid(mix, feedback, time, tempo_sync, 1u)) {
        return false;
    }
    memset(echo, 0, offsetof(gp100_ping_pong_t, delay_line));
    echo->target_mix = echo->current_mix = (float)mix * 0.01f;
    echo->target_feedback = echo->current_feedback =
        (float)feedback * 0.01f;
    /* In Sync the tempo is not known here: the first block sets the time. */
    echo->current_delay_samples = tempo_sync ? 0.0f :
        gp100_effect_delay_samples((uint32_t)time, tempo_sync, 1u);
    echo->target_delay_samples = echo->current_delay_samples;
    initialize_color(echo);
    echo->tempo_sync = tempo_sync;
    echo->trail = trail;
    echo->configured = true;
    return true;
}

/* The frame loop, built twice: with the cap in the loop and without it. */
static inline __attribute__((always_inline)) void process_frames(
    gp100_ping_pong_t *echo, float *audio, size_t frames, bool enabled,
    bool trail, float mix_delta, float feedback_delta, float time_delta,
    bool capped)
{
    size_t frame;
    float cap_c[5];
    float cap_s[4];

    if (capped) {
        memcpy(cap_c, echo->cap_coefficients, sizeof(cap_c));
        memcpy(cap_s, echo->cap_state, sizeof(cap_s));
    }
    for (frame = 0u; frame < frames; ++frame) {
        float dry_left = audio[frame * 2u];
        float dry_right = audio[frame * 2u + 1u];
        float path_input[2];

        echo->current_mix += mix_delta;
        echo->current_feedback += feedback_delta;
        echo->current_delay_samples += time_delta;

        if (!enabled && !trail) {
            continue;
        }
        path_input[0] = echo->loop_output[1];
        if (capped) {
            path_input[1] = cap_sample(cap_c, cap_s, echo->loop_output[0]) *
                            echo->current_feedback;
        } else {
            path_input[1] = echo->loop_output[0] * echo->current_feedback;
        }
        if (enabled) {
            path_input[1] += (dry_left + dry_right) * 0.25f;
        }
        echo->loop_output[0] = color_sample(
            echo, 0u, delay_sample(echo, 0u, path_input[0]));
        echo->loop_output[1] = color_sample(
            echo, 1u, delay_sample(echo, 1u, path_input[1]));

        audio[frame * 2u] = mix_sample(
            dry_left, echo->loop_output[1], echo->current_mix,
            enabled, trail);
        audio[frame * 2u + 1u] = mix_sample(
            dry_right, echo->loop_output[0], echo->current_mix,
            enabled, trail);
    }
    if (capped) {
        memcpy(echo->cap_state, cap_s, sizeof(cap_s));
    }
}

bool gp100_ping_pong_process(gp100_ping_pong_t *echo,
                                  uint8_t mix,
                                  uint8_t feedback,
                                  float time,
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

    if (echo == NULL || !echo->configured ||
        !parameters_valid(mix, feedback, time, tempo_sync,
                          tempo_period_ms) ||
        (frames != 0u && audio == NULL) || frames > SIZE_MAX / 2u) {
        return false;
    }
    echo->target_mix = (float)mix * 0.01f;
    echo->target_feedback = (float)feedback * 0.01f;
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
                PING_PONG_CONTROL_GLIDE;
    feedback_delta = (echo->target_feedback - echo->current_feedback) *
                     PING_PONG_CONTROL_GLIDE;
    time_delta = gp100_delay_glide(&echo->current_delay_samples,
                                   echo->target_delay_samples,
                                   PING_PONG_CONTROL_GLIDE, frames);
    /* the cap of the largest feedback this block reaches */
    select_cap(echo, cap_row(feedback_delta > 0.0f
                                 ? echo->current_feedback +
                                       feedback_delta * (float)frames
                                 : echo->current_feedback));

    if (frames != 0u && !enabled && !trail && echo->rings_active) {
        memset(echo->delay_full, 0, sizeof(echo->delay_full));
        memset(echo->write_index, 0, sizeof(echo->write_index));
        memset(echo->loop_output, 0, sizeof(echo->loop_output));
        memset(echo->cap_state, 0, sizeof(echo->cap_state));
    }
    if (frames != 0u) {
        echo->rings_active = enabled || trail;
    }
    if (echo->cap_row != 0u) {
        process_frames(echo, audio, frames, enabled, trail, mix_delta,
                       feedback_delta, time_delta, true);
    } else {
        process_frames(echo, audio, frames, enabled, trail, mix_delta,
                       feedback_delta, time_delta, false);
    }
    return true;
}
