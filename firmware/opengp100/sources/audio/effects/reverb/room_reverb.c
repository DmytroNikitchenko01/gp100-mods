#include "room_reverb.h"

#include "audio/dsp/delay_line_internal.h"
#include "audio/dsp/lfo_internal.h"
#include "audio/dsp/pitch_window_internal.h"
#include "reverb_fdn_internal.h"

#include <math.h>
#include <stddef.h>
#include <string.h>

#define ROOM_CONTROL_GLIDE (10.0f / 44100.0f)
#define ROOM_LFO_STEP (2048.0f / 44100.0f)
#define ROOM_CHUNK_FRAMES 64u
#define ROOM_INPUT_DIFFUSER_GAIN 0.7f
#define ROOM_LINE_DIFFUSER_GAIN 0.45f
/* An all-pass holds the sound a little longer than its length: measured on the decay time. */
#define ROOM_DIFFUSED_LENGTH 1.04f
/* One pole at 100 Hz: what is below only builds up into mud. */
#define ROOM_LOW_CUT 0.01414f
/* Delay memory cleared per bypassed block after switching off without trails. */
#define ROOM_CLEAR_BYTES_PER_BLOCK 4096u
/* The same after switching on again before that is done: the network waits, so there is time for more. */
#define ROOM_CLEAR_BYTES_PER_WAITING_BLOCK 16384u

typedef gp100_room_biquad_coefficients_t room_biquad_coefficients_t;

static const gp100_reverb_fdn_profile_t room_profile = {
    {1327u, 1709u, 3347u, 3089u},
    0.75f, 0.0f,
    -0.05f, -0.05f,
    0.125450000166893f, 0.0232948027551174f,
    0.7123792767524719f,
    1.0f,
    0.015f, 1.0f,
    false, false, false, false, false, false, false,
    {641u, 821u, 1049u, 1223u}, 12.0f, 0.7f, 0.7f,
    true
};

/* The input diffusers of every reverb, in samples: 3 to 13 ms. */
static const uint16_t input_diffuser_samples[GP100_REVERB_DIFFUSERS] = {211u, 157u, 563u, 409u};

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

/* How much longer the way round the network is with the all-passes in it than with the lines alone. */
static float loop_stretch(const gp100_reverb_fdn_profile_t *profile)
{
    float lines = 0.0f;
    float diffusers = 0.0f;
    size_t line;

    for (line = 0u; line < GP100_REVERB_LINES; ++line) {
        lines += (float)profile->delay_samples[line];
        diffusers += (float)profile->line_diffuser_samples[line];
    }
    return (lines + diffusers) * ROOM_DIFFUSED_LENGTH / lines;
}

/* What runs only when a knob turns is built for size: all of this file lives in the ITCM. */
#define ROOM_RARE __attribute__((cold, noinline))

static ROOM_RARE room_biquad_coefficients_t diffusion_coefficients(
    const gp100_reverb_fdn_profile_t *profile,
    float damping,
    float lo_end,
    float hi_end)
{
    /* In the loop the shelves act once per round: with a longer way round they are as much deeper. */
    const float rounds = profile->filter_output_sum ? 1.0f
                                                    : loop_stretch(profile);
    const float shelf_a = powf(10.0f, rounds * (
        profile->dynamic_shelf_filter
            ? -0.3f + hi_end * 0.003f
            : (profile->dynamic_damping
            ? (-0.5f - damping * 5.0f) / 20.0f
            : (profile->dynamic_tone
                ? -(1.0f - damping) * 3.0f / 20.0f
                : profile->shelf_a_exponent))));
    const float shelf_b = powf(10.0f, rounds * (
        profile->dynamic_shelf_filter
            ? (profile->shimmer_input ? -0.3f : -0.125f) +
              lo_end * 0.003f
            : profile->shelf_b_exponent));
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

static ROOM_RARE room_biquad_coefficients_t output_coefficients(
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

/* The gain of each line for a decay per mean line without all-passes: every line loses the same per second, so the
 * decay time is that of the knob and no line rings on after the others. */
static ROOM_RARE void line_gains(gp100_room_reverb_t *reverb,
                       const gp100_reverb_fdn_profile_t *profile)
{
    float mean = 0.0f;
    size_t line;

    for (line = 0u; line < GP100_REVERB_LINES; ++line) {
        mean += (float)profile->delay_samples[line] * 0.25f;
    }
    for (line = 0u; line < GP100_REVERB_LINES; ++line) {
        const float length = (float)profile->delay_samples[line] +
                             (float)profile->line_diffuser_samples[line];

        reverb->line_gain_target[line] = powf(reverb->decay, length * ROOM_DIFFUSED_LENGTH / mean) *
            (profile->full_matrix ? 0.5f : 0.7071f);
    }
    reverb->line_gain_decay = reverb->decay;
}

/* A multiplication takes the processor six cycles until the next step can use it, but it starts one every cycle. So each
 * pass works on four samples side by side: the short loops below are unrolled, their arrays live in registers. (Eight
 * are 10 % faster still, but take 1 KB more of the ITCM.)
 * The rings lie in the SDRAM and do not fit the data cache, whose lines hold eight samples: while a pass works it asks
 * for the lines of the ring that comes after its own (`ahead`), so the fetches run beside the arithmetic. */
#define ROOM_GROUP_FRAMES 4u
#define ROOM_CACHE_LINE_FRAMES 8u
#define ROOM_EACH(i) for (size_t i = 0u; i < ROOM_GROUP_FRAMES; ++i)

/* A chunk that does not start on a line touches one more: called before the loop. */
static inline __attribute__((always_inline)) void fetch_last(const float *ahead)
{
    __builtin_prefetch(ahead + ROOM_CHUNK_FRAMES);
}

/* A Schroeder all-pass over a block: y = g x + (1 - g^2) (x[-n] - g x[-2n] + ...). */
static __attribute__((noinline)) void diffuse(float *restrict ring,
                                              size_t length,
                                              size_t *cursor,
                                              float gain,
                                              float *restrict audio,
                                              size_t frames,
                                              const float *ahead)
{
    size_t at = *cursor;

    fetch_last(ahead);
    while (frames != 0u) {
        const size_t run = length - at < frames ? length - at : frames;
        float *restrict stored_at = ring + at;
        size_t left = run;

        for (; left >= ROOM_GROUP_FRAMES; left -= ROOM_GROUP_FRAMES) {
            float delayed[ROOM_GROUP_FRAMES];
            float stored[ROOM_GROUP_FRAMES];

            __builtin_prefetch(ahead);
            ahead += ROOM_GROUP_FRAMES;
            ROOM_EACH(i) delayed[i] = stored_at[i];
            ROOM_EACH(i) stored[i] = audio[i] - delayed[i] * gain;
            ROOM_EACH(i) delayed[i] += stored[i] * gain;
            ROOM_EACH(i) stored_at[i] = stored[i];
            ROOM_EACH(i) audio[i] = delayed[i];
            audio += ROOM_GROUP_FRAMES;
            stored_at += ROOM_GROUP_FRAMES;
        }
        for (; left != 0u; --left) {
            const float delayed = *stored_at;
            const float stored = *audio - delayed * gain;

            *audio++ = delayed + stored * gain;
            *stored_at++ = stored;
        }
        frames -= run;
        at = at + run == length ? 0u : at + run;
    }
    *cursor = at;
}

/* Read a block from a ring before the block's input is written over the oldest samples: frame n is what was written
 * `delay` samples before position `cursor` + n. The delay moves in a straight line and stays above a chunk; `cursor` may
 * be `length`. While its whole part stays the same the samples lie one after the other, and only the fraction moves. */
static __attribute__((noinline)) void read_moving(const float *restrict ring,
                                                  size_t length,
                                                  size_t cursor,
                                                  float delay,
                                                  float delay_step,
                                                  float *restrict output,
                                                  size_t frames,
                                                  const float *ahead)
{
    const float speed = fabsf(delay_step);

    fetch_last(ahead);
    while (frames != 0u) {
        const size_t whole = (size_t)delay;
        const size_t newer = cursor >= whole ? cursor - whole
                                             : cursor + length - whole;
        const float *restrict from;
        float fraction = delay - (float)whole;
        const float room = delay_step > 0.0f ? 1.0f - fraction : fraction;
        float previous;
        size_t run = frames;
        size_t left;

        /* `cursor` == `length` and whole == 0 cannot meet: the delay is above a chunk. */
        previous = ring[newer == 0u ? length - 1u : newer - 1u];
        from = ring + newer;
        if (speed * (float)run > room) {
            run = (size_t)(room / speed) + 1u;
            run = run < frames ? run : frames;
        }
        run = run < length - newer ? run : length - newer;
        for (left = run; left >= ROOM_GROUP_FRAMES; left -= ROOM_GROUP_FRAMES) {
            float now[ROOM_GROUP_FRAMES];
            float moved[ROOM_GROUP_FRAMES];

            __builtin_prefetch(ahead);
            ahead += ROOM_GROUP_FRAMES;
            ROOM_EACH(i) now[i] = from[i];
            ROOM_EACH(i) moved[i] = (i == 0u ? previous : now[i - 1u]) - now[i];
            ROOM_EACH(i) {
                now[i] += moved[i] * fraction;
                fraction += delay_step;
            }
            previous = from[ROOM_GROUP_FRAMES - 1u];
            ROOM_EACH(i) output[i] = now[i];
            from += ROOM_GROUP_FRAMES;
            output += ROOM_GROUP_FRAMES;
        }
        for (; left != 0u; --left) {
            const float now = *from++;

            *output++ = now + (previous - now) * fraction;
            previous = now;
            fraction += delay_step;
        }
        delay += delay_step * (float)run;
        cursor += run;
        if (cursor > length) {
            cursor -= length;
        }
        frames -= run;
    }
}

/* The same filter over two blocks, two frames at a time. Only the last step of a sum waits for the output before it. */
static __attribute__((noinline)) void filter_two_blocks(
    gp100_room_biquad_state_t *state,
    const room_biquad_coefficients_t *coefficients,
    float *restrict a, float *restrict b, size_t frames,
    const float *ahead)
{
    const room_biquad_coefficients_t c = *coefficients;
    float ax1 = state[0].x1;
    float ax2 = state[0].x2;
    float ay1 = state[0].y1;
    float ay2 = state[0].y2;
    float bx1 = state[1].x1;
    float bx2 = state[1].x2;
    float by1 = state[1].y1;
    float by2 = state[1].y2;

    fetch_last(ahead);
    for (; frames >= 2u; frames -= 2u) {
        const float a0 = a[0];
        const float b0 = b[0];
        const float a1 = a[1];
        const float b1 = b[1];

        if ((frames & 6u) == 0u) {
            __builtin_prefetch(ahead);
            ahead += ROOM_CACHE_LINE_FRAMES;
        }
        ay2 = a0 * c.b0 + ax1 * c.b1 + ax2 * c.b2 - ay2 * c.a2;
        by2 = b0 * c.b0 + bx1 * c.b1 + bx2 * c.b2 - by2 * c.a2;
        ax2 = a1 * c.b0 + a0 * c.b1 + ax1 * c.b2 - ay1 * c.a2;
        bx2 = b1 * c.b0 + b0 * c.b1 + bx1 * c.b2 - by1 * c.a2;
        ay2 -= ay1 * c.a1;
        by2 -= by1 * c.a1;
        ay1 = ax2 - ay2 * c.a1;
        by1 = bx2 - by2 * c.a1;
        ax2 = a0;
        ax1 = a1;
        bx2 = b0;
        bx1 = b1;
        *a++ = ay2;
        *b++ = by2;
        *a++ = ay1;
        *b++ = by1;
    }
    if (frames != 0u) {
        const float a0 = *a;
        const float b0 = *b;

        *a = a0 * c.b0 + ax1 * c.b1 + ax2 * c.b2 - ay2 * c.a2 - ay1 * c.a1;
        *b = b0 * c.b0 + bx1 * c.b1 + bx2 * c.b2 - by2 * c.a2 - by1 * c.a1;
        ax2 = ax1;
        ax1 = a0;
        ay2 = ay1;
        ay1 = *a;
        bx2 = bx1;
        bx1 = b0;
        by2 = by1;
        by1 = *b;
    }
    state[0].x1 = ax1;
    state[0].x2 = ax2;
    state[0].y1 = ay1;
    state[0].y2 = ay2;
    state[1].x1 = bx1;
    state[1].x2 = bx2;
    state[1].y1 = by1;
    state[1].y2 = by2;
}

/* output = a + b * gain; output may be a. */
static __attribute__((noinline)) void add_scaled(float *output, const float *a, const float *b,
                                                 float gain, size_t frames)
{
    for (; frames >= ROOM_GROUP_FRAMES; frames -= ROOM_GROUP_FRAMES) {
        float sum[ROOM_GROUP_FRAMES];

        ROOM_EACH(i) sum[i] = a[i] + b[i] * gain;
        ROOM_EACH(i) output[i] = sum[i];
        output += ROOM_GROUP_FRAMES;
        a += ROOM_GROUP_FRAMES;
        b += ROOM_GROUP_FRAMES;
    }
    for (; frames != 0u; --frames) {
        *output++ = *a++ + *b++ * gain;
    }
}

/* What one line gets: two lines, the input, and a limit. */
static __attribute__((noinline)) void write_line(float *restrict ring, size_t length, size_t *cursor,
                                                 const float *restrict first, float first_gain,
                                                 const float *restrict second, float second_gain,
                                                 const float *restrict injection, size_t frames)
{
    size_t at = *cursor;

    while (frames != 0u) {
        const size_t run = length - at < frames ? length - at : frames;
        float *restrict to = ring + at;
        size_t left = run;

        /* vmaxnm/vminnm: the same value as a compare chain for every number (only a NaN would differ). */
        for (; left >= ROOM_GROUP_FRAMES; left -= ROOM_GROUP_FRAMES) {
            float sum[ROOM_GROUP_FRAMES];

            ROOM_EACH(i) sum[i] = first[i] * first_gain;
            ROOM_EACH(i) sum[i] += second[i] * second_gain;
            ROOM_EACH(i) sum[i] += injection[i];
            ROOM_EACH(i) sum[i] = fmaxf(sum[i], -1.7f);
            ROOM_EACH(i) to[i] = fminf(sum[i], 1.7f);
            to += ROOM_GROUP_FRAMES;
            first += ROOM_GROUP_FRAMES;
            second += ROOM_GROUP_FRAMES;
            injection += ROOM_GROUP_FRAMES;
        }
        for (; left != 0u; --left) {
            const float sum = *first++ * first_gain + *second++ * second_gain + *injection++;

            *to++ = fminf(fmaxf(sum, -1.7f), 1.7f);
        }
        frames -= run;
        at = at + run == length ? 0u : at + run;
    }
    *cursor = at;
}

static float predelay_samples(const gp100_reverb_fdn_profile_t *profile,
                              float current_predelay, float lfo_phase)
{
    const float lfo = gp100_lfo_sine(
        (uint32_t)(int32_t)(lfo_phase * 1048576.0f) << 1u);

    if (profile->predelay_knob) {
        /* The read needs a chunk and two samples at least, 1.5 ms: 0 on the knob is that. */
        return current_predelay * 4410.0f + (float)ROOM_CHUNK_FRAMES + 2.0f +
               (1.0f - lfo) * profile->predelay_mod_depth * 2205.0f;
    }
    return current_predelay * 4410.0f +
           (1.0f - lfo * profile->predelay_mod_depth) * 2205.0f;
}

/* Two grains 4096 samples long under a sine window, read with linear interpolation. Not inlined: in the loop that all
 * ten reverbs share, the register pressure made the other nine slower. */
static __attribute__((noinline)) float shimmer_pitch_process(
    gp100_room_reverb_t *reverb,
    float input)
{
    float *const pitch_buffer = &reverb->ring[GP100_ROOM_RING_SAMPLES -
                                              GP100_SHIMMER_PITCH_SAMPLES];
    float shifted = 0.0f;
    float output;
    size_t write = reverb->pitch_write;
    size_t grain;

    pitch_buffer[write] = input;
    write++;
    if (write == GP100_SHIMMER_PITCH_SAMPLES) {
        write = 0u;
    }
    reverb->pitch_write = write;
    for (grain = 0u; grain < 2u; ++grain) {
        uint32_t phase = reverb->pitch_phase[grain];
        size_t offset;
        size_t current;
        size_t previous;
        float fraction;
        float sample;
        float window;

        phase = (phase + GP100_PITCH_PHASE_LIMIT - 256u) %
                GP100_PITCH_PHASE_LIMIT;
        reverb->pitch_phase[grain] = phase;
        offset = (size_t)(phase >> 8u);
        current = (write + GP100_SHIMMER_PITCH_SAMPLES - offset) %
                  GP100_SHIMMER_PITCH_SAMPLES;
        previous = current == 0u ? GP100_SHIMMER_PITCH_SAMPLES - 1u
                                 : current - 1u;
        fraction = (float)(phase & 0xffu) / 256.0f;
        sample = pitch_buffer[current] * (1.0f - fraction) +
                 pitch_buffer[previous] * fraction;
        window = gp100_pitch_window_value(reverb->pitch_window, phase);
        shifted += sample * window;
    }
    shifted = shifted * 1.5f / 32768.0f;
    output = shifted * 0.5347844362258911f +
             reverb->pitch_previous_input * 0.5347844362258911f -
             reverb->pitch_previous_output * 0.06956888735294342f;
    reverb->pitch_previous_input = shifted;
    reverb->pitch_previous_output = output;
    return output;
}

typedef struct mix_gains {
    float dry;
    float wet;
} mix_gains_t;

/* Below the middle the dry signal is whole, above it the wet one. */
static mix_gains_t mix_gains(float mix, bool enabled, bool trail)
{
    mix_gains_t gains = {1.0f, 1.0f};

    if (mix < 0.5f) {
        gains.wet = mix * 2.0f;
    } else if (enabled || !trail) {
        gains.dry = 2.0f * (1.0f - mix);
    }
    return gains;
}

/* Which two lines feed each line, and their signs. */
typedef struct line_pair {
    uint8_t first;
    uint8_t second;
    float first_sign;
    float second_sign;
} line_pair_t;

static const line_pair_t sparse_pairs[GP100_REVERB_LINES] = {
    {1u, 2u, 1.0f, 1.0f}, {0u, 3u, -1.0f, -1.0f},
    {0u, 3u, 1.0f, -1.0f}, {1u, 2u, 1.0f, -1.0f}
};

/* After line[0..1] and line[2..3] became their sums and differences. */
static const line_pair_t hadamard_pairs[GP100_REVERB_LINES] = {
    {0u, 2u, 1.0f, 1.0f}, {1u, 3u, 1.0f, 1.0f},
    {0u, 2u, 1.0f, -1.0f}, {1u, 3u, 1.0f, -1.0f}
};

/* Frames over which the input comes in after a wait for clear_histories(). */
#define ROOM_INPUT_FADE 128u

/* What each line gets while Decay is on its way: a step in the lines' gains would run round the network as a click. In
 * steps of 8 frames, 14 ms to 95 %. */
static ROOM_RARE void write_lines_moving(gp100_room_reverb_t *reverb, const gp100_reverb_fdn_profile_t *profile,
                                         float *const ring[GP100_REVERB_LINES], const line_pair_t *pair,
                                         float line[GP100_REVERB_LINES][ROOM_CHUNK_FRAMES], const float *injection,
                                         size_t frames)
{
    size_t index;

    reverb->line_gain_moves = false;
    for (index = 0u; index < GP100_REVERB_LINES; ++index) {
        const float target = reverb->line_gain_target[index];
        float gain = reverb->line_gain[index];

        for (size_t at = 0u; at < frames; at += 8u) {
            const float next = gain + (target - gain) * 0.04f;

            gain = next == gain || fabsf(target - next) < 1e-4f ? target : next;
            write_line(ring[index], profile->delay_samples[index], &reverb->fdn_write[index],
                       line[pair[index].first] + at, gain * pair[index].first_sign,
                       line[pair[index].second] + at, gain * pair[index].second_sign,
                       injection + at, frames - at < 8u ? frames - at : 8u);
        }
        reverb->line_gain[index] = gain;
        if (gain != target) {
            reverb->line_gain_moves = true;
        }
    }
}

/* A chunk goes through the network one stage after the other: every ring is longer than a chunk, so what a stage reads
 * was written before. Each loop has few values to keep and walks one ring, which costs less than all stages in one loop. */
static void process_chunk(gp100_room_reverb_t *reverb,
                          const gp100_reverb_fdn_profile_t *profile,
                          float mix_delta,
                          float predelay_delta,
                          float *restrict audio,
                          size_t frames,
                          bool enabled)
{
    float line[GP100_REVERB_LINES][ROOM_CHUNK_FRAMES];
    float wet[2][ROOM_CHUNK_FRAMES];
    float injection[ROOM_CHUNK_FRAMES];
    float *ring[GP100_REVERB_LINES];
    float *next_ring = reverb->ring;
    /* Neither changes before the pre-delay is read. */
    const float predelay_start = predelay_samples(profile, reverb->current_predelay,
                                                  reverb->lfo_phase);
    const float *predelay_from;
    const float span = (float)frames;
    const float reciprocal = 1.0f / span;
    const bool trail = reverb->trail;
    const line_pair_t *const pair = profile->full_matrix ? hadamard_pairs
                                                         : sparse_pairs;
    size_t frame;
    size_t index;

    /* Where the pre-delay is read, to fetch it in time. */
    index = (size_t)predelay_start;
    predelay_from = reverb->predelay + reverb->predelay_write +
                    (reverb->predelay_write >= index ? 0u : GP100_ROOM_PREDELAY_SAMPLES) - index;

    /* What comes out of the lines and their all-passes. */
    {
        const uint32_t phase = reverb->line_lfo_phase;
        const uint32_t phase_end = phase + gp100_lfo_increment(
            profile->line_mod_rate * span * (1.0f / 44100.0f));

        for (index = 0u; index < GP100_REVERB_LINES; ++index) {
            const size_t length = profile->delay_samples[index];
            const uint32_t quarter = (uint32_t)index << 30u;
            const float centre = (float)length - profile->line_mod_depth;
            const float start = centre + profile->line_mod_depth *
                gp100_lfo_sine(phase + quarter);
            const float end = centre + profile->line_mod_depth *
                gp100_lfo_sine(phase_end + quarter);

            ring[index] = next_ring;
            next_ring += length;
            read_moving(ring[index], length, reverb->fdn_write[index],
                        start, (end - start) * reciprocal, line[index], frames,
                        next_ring + reverb->line_diffuser_write[index]);
            {
                float *const diffuser = next_ring;

                next_ring += profile->line_diffuser_samples[index];
                diffuse(diffuser, profile->line_diffuser_samples[index],
                        &reverb->line_diffuser_write[index],
                        ROOM_LINE_DIFFUSER_GAIN, line[index], frames,
                        index + 1u < GP100_REVERB_LINES
                            ? next_ring + reverb->fdn_write[index + 1u] + ROOM_CACHE_LINE_FRAMES
                            : predelay_from);
            }
        }
        reverb->line_lfo_phase = phase_end;
    }
    if (!profile->filter_output_sum) {
        filter_two_blocks(&reverb->diffusion_filter[0], &reverb->diffusion_coefficients,
                          line[0], line[1], frames, predelay_from);
        filter_two_blocks(&reverb->diffusion_filter[2], &reverb->diffusion_coefficients,
                          line[2], line[3], frames,
                          reverb->predelay + reverb->predelay_write);
    }
    add_scaled(wet[0], line[0], line[2], 1.0f, frames);
    add_scaled(wet[1], line[1], line[3], 1.0f, frames);
    if (profile->shimmer_input) {
        injection[0] = reverb->diffusion_filter[0].y1 +
                       reverb->diffusion_filter[1].y1;
    }
    if (profile->filter_output_sum) {
        filter_two_blocks(&reverb->diffusion_filter[0], &reverb->diffusion_coefficients,
                          wet[0], wet[1], frames, predelay_from);
    }

    /* What goes in. Switched off with Trail On, the network runs on silence: what is still in the pre-delay (and the
     * shimmer's buffers) plays out into the tail instead of coming back when the effect is switched on again. */
    if (profile->shimmer_input) {
        /* The shifter is linear and the network takes the mid, so one shifter on the mid replaces one per channel. */
        float previous = injection[0];

        for (frame = 0u; frame < frames; ++frame) {
            const float input = enabled
                ? audio[frame * 2u] + audio[frame * 2u + 1u] : 0.0f;
            const float shifted = shimmer_pitch_process(
                reverb, (input + previous) * 0.5f);

            previous = wet[0][frame] + wet[1][frame];
            injection[frame] = input * 0.5f * 0.6f + shifted * 0.4f;
        }
    } else {
        for (frame = 0u; frame < frames; ++frame) {
            injection[frame] = enabled
                ? (audio[frame * 2u] + audio[frame * 2u + 1u]) * 0.5f : 0.0f;
        }
    }
    if (reverb->input_fade != 0u) {
        for (frame = 0u; frame < frames && reverb->input_fade != 0u; ++frame, --reverb->input_fade) {
            const float part = 1.0f - (float)reverb->input_fade * (1.0f / ROOM_INPUT_FADE);

            injection[frame] *= part * part * (3.0f - 2.0f * part);
        }
    }
    {
        /* One copy at the level of two that do not add up in phase. */
        const float direct = profile->predelay_knob ? 0.0f : 1.0f;
        const float gain = 0.15f * reverb->injection_gain * (profile->predelay_knob ? 1.41421356f : 1.0f);
        const float *const diffuser = next_ring + reverb->input_diffuser_write[0];
        float delayed[ROOM_CHUNK_FRAMES];
        size_t write = reverb->predelay_write;
        float low = reverb->injection_low;

        reverb->current_predelay += predelay_delta * span;
        reverb->lfo_phase += profile->predelay_mod_rate * ROOM_LFO_STEP * span;
        if (reverb->lfo_phase >= 2048.0f) {
            reverb->lfo_phase -= 2048.0f;
        }
        read_moving(reverb->predelay, GP100_ROOM_PREDELAY_SAMPLES, write + 1u, predelay_start,
                    (predelay_samples(profile, reverb->current_predelay,
                                      reverb->lfo_phase) - predelay_start) * reciprocal,
                    delayed, frames, reverb->predelay + write);
        for (frame = 0u; frame < frames; ++frame) {
            const float input = injection[frame];
            const float sum = (input * direct + delayed[frame]) * gain;

            if (frame % ROOM_CACHE_LINE_FRAMES == 0u) {
                __builtin_prefetch(diffuser + frame);
            }
            reverb->predelay[write] = input;
            if (++write == GP100_ROOM_PREDELAY_SAMPLES) {
                write = 0u;
            }
            low += (sum - low) * ROOM_LOW_CUT;
            injection[frame] = sum - low;
        }
        reverb->predelay_write = write;
        reverb->injection_low = low;
    }
    for (index = 0u; index < GP100_REVERB_DIFFUSERS; ++index) {
        if (index + 1u == GP100_REVERB_DIFFUSERS && profile->early_gain != 0.0f) {
            add_scaled(wet[1], wet[1], injection, profile->early_gain, frames);
        }
        {
            float *const diffuser = next_ring;

            next_ring += input_diffuser_samples[index];
            diffuse(diffuser, input_diffuser_samples[index],
                    &reverb->input_diffuser_write[index],
                    ROOM_INPUT_DIFFUSER_GAIN, injection, frames,
                    index + 1u < GP100_REVERB_DIFFUSERS
                        ? next_ring + reverb->input_diffuser_write[index + 1u]
                        : audio);
        }
    }
    if (profile->early_gain != 0.0f) {
        add_scaled(wet[0], wet[0], injection, profile->early_gain, frames);
    }

    /* Round again. The Hadamard matrix is two rounds of sums and differences: the first here, the second below. */
    if (profile->full_matrix) {
        for (frame = 0u; frame < frames; ++frame) {
            const float s0 = line[0][frame];
            const float s1 = line[1][frame];
            const float s2 = line[2][frame];
            const float s3 = line[3][frame];

            line[0][frame] = s0 + s1;
            line[1][frame] = s0 - s1;
            line[2][frame] = s2 + s3;
            line[3][frame] = s2 - s3;
        }
    }
    if (reverb->line_gain_moves) {
        write_lines_moving(reverb, profile, ring, pair, line, injection, frames);
    } else for (index = 0u; index < GP100_REVERB_LINES; ++index) {
        const float gain = reverb->line_gain[index];

        write_line(ring[index], profile->delay_samples[index], &reverb->fdn_write[index],
                   line[pair[index].first], gain * pair[index].first_sign,
                   line[pair[index].second], gain * pair[index].second_sign,
                   injection, frames);
    }

    if (!profile->skip_output_filter) {
        filter_two_blocks(reverb->output_filter, &reverb->output_coefficients,
                          wet[0], wet[1], frames, audio);
    }
    {
        const float mix_end = reverb->current_mix + mix_delta * span;
        const mix_gains_t from = mix_gains(reverb->current_mix, enabled, trail);
        const mix_gains_t to = mix_gains(mix_end, enabled, trail);
        const float dry_step = (to.dry - from.dry) * reciprocal;
        const float wet_step = (to.wet - from.wet) * reciprocal;
        const float left_gain = profile->left_output_gain;
        float dry = from.dry;
        float wet_gain = from.wet;

        reverb->current_mix = mix_end;
        for (frame = 0u; frame + 2u <= frames; frame += 2u) {
            const float dry0 = dry + dry_step;
            const float wet0 = wet_gain + wet_step;
            const float left0 = wet[0][frame] * left_gain;
            const float left1 = wet[0][frame + 1u] * left_gain;
            const float out0 = audio[0] * dry0;
            const float out1 = audio[1] * dry0;
            float out2;
            float out3;

            dry += dry_step * 2.0f;
            wet_gain += wet_step * 2.0f;
            out2 = audio[2] * dry;
            out3 = audio[3] * dry;
            audio[0] = out0 + left0 * wet0;
            audio[1] = out1 + wet[1][frame] * wet0;
            audio[2] = out2 + left1 * wet_gain;
            audio[3] = out3 + wet[1][frame + 1u] * wet_gain;
            audio += 4;
        }
        if (frame < frames) {
            audio[0] = audio[0] * to.dry + wet[0][frame] * left_gain * to.wet;
            audio[1] = audio[1] * to.dry + wet[1][frame] * to.wet;
        }
    }
}

_Static_assert(offsetof(gp100_room_reverb_t, ring) ==
                   offsetof(gp100_room_reverb_t, predelay) +
                   sizeof(((gp100_room_reverb_t *)0)->predelay),
               "the pre-delay and the rings are one region");

/* Zero the next `budget` bytes of the delay memory still to clear. */
static void clear_histories(gp100_room_reverb_t *reverb, size_t budget)
{
    const size_t total = sizeof(reverb->predelay) + sizeof(reverb->ring);

    if (reverb->clear_pending) {
        const size_t at = reverb->clear_offset;
        const size_t count = total - at < budget ? total - at : budget;

        memset((uint8_t *)reverb->predelay + at, 0, count);
        reverb->clear_offset = at + count;
        reverb->clear_pending = reverb->clear_offset < total;
    }
}

/* Everything but the delay memory is reset at once; the memory follows in clear_histories(), a part per bypassed
 * block. Clearing it all in one block (100-134 KB, byte by byte in newlib's memset) took 410-541k instructions. The
 * output is the same: the effect stays bypassed while the clear runs. Switched on again (or Trail On) before it is done,
 * the network waits for the rest, at most 8 blocks (12 ms), and only the dry signal plays: finishing it in that one
 * block took 15 % of the block on top of everything else. */
static void clear_network(gp100_room_reverb_t *reverb, bool pitch_shift)
{
    memset(reverb->diffusion_filter, 0, sizeof(reverb->diffusion_filter));
    memset(reverb->output_filter, 0, sizeof(reverb->output_filter));
    memset(reverb->feedback_state, 0, sizeof(reverb->feedback_state));
    memset(reverb->fdn_write, 0, sizeof(reverb->fdn_write));
    memset(reverb->line_diffuser_write, 0, sizeof(reverb->line_diffuser_write));
    memset(reverb->input_diffuser_write, 0, sizeof(reverb->input_diffuser_write));
    reverb->injection_low = 0.0f;
    reverb->line_lfo_phase = 0u;
    reverb->predelay_write = 0u;
    reverb->lfo_phase = 0.0f;
    reverb->history_written = false;
    reverb->clear_pending = true;
    reverb->clear_offset = 0u;
    if (pitch_shift) {
        reverb->pitch_previous_input = 0.0f;
        reverb->pitch_previous_output = 0.0f;
        reverb->pitch_write = 0u;
        reverb->pitch_phase[0] = 0u;
        reverb->pitch_phase[1] = GP100_PITCH_PHASE_LIMIT / 2u;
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
        reverb->pitch_phase[1] = GP100_PITCH_PHASE_LIMIT / 2u;
        gp100_pitch_build_window(reverb->pitch_window);
    }
    line_gains(reverb, profile);
    memcpy(reverb->line_gain, reverb->line_gain_target, sizeof(reverb->line_gain));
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
    float mix_delta;
    float predelay_delta;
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
        reverb->injection_gain = sqrtf(loop_stretch(profile));
        reverb->coefficient_damping = damping;
        reverb->coefficient_lo_end = lo_end;
        reverb->coefficient_hi_end = hi_end;
        reverb->coefficients_valid = true;
    }
    reverb->trail = trail;
    mix_delta = (reverb->target_mix - reverb->current_mix) *
                ROOM_CONTROL_GLIDE;
    predelay_delta = (reverb->target_predelay -
                      reverb->current_predelay) * ROOM_CONTROL_GLIDE;
    if (reverb->line_gain_decay != reverb->decay) {
        line_gains(reverb, profile);
        reverb->line_gain_moves = true;
    }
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
        if (reverb->line_gain_moves) {
            memcpy(reverb->line_gain, reverb->line_gain_target, sizeof(reverb->line_gain));
            reverb->line_gain_moves = false;
        }
        clear_histories(reverb, ROOM_CLEAR_BYTES_PER_BLOCK);
        return true;
    }
    clear_histories(reverb, ROOM_CLEAR_BYTES_PER_WAITING_BLOCK);
    if (reverb->clear_pending) {
        /* What an empty network plays: the dry signal at its gain. The slot's fade-in passes meanwhile, so the input
         * gets one of its own afterwards. */
        reverb->input_fade = ROOM_INPUT_FADE;
        for (frame = 0u; frame < frames; ++frame) {
            float dry;

            reverb->current_mix += mix_delta;
            reverb->current_predelay += predelay_delta;
            dry = mix_gains(reverb->current_mix, enabled, trail).dry;
            audio[frame * 2u] *= dry;
            audio[frame * 2u + 1u] *= dry;
        }
        return true;
    }
    if (frames != 0u) {
        reverb->bypass_cleared = false;
    }
    for (frame = 0u; frame < frames; frame += ROOM_CHUNK_FRAMES) {
        const size_t left = frames - frame;

        process_chunk(reverb, profile, mix_delta, predelay_delta,
                      audio + frame * 2u,
                      left < ROOM_CHUNK_FRAMES ? left : ROOM_CHUNK_FRAMES,
                      enabled);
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
