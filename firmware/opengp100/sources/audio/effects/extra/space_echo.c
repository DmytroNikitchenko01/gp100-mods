#include "audio/effects/extra/extra_effect.h"

#include <math.h>
#include <string.h>

#include "audio/dsp/delay_line_internal.h"
#include "audio/dsp/lfo_internal.h"
#include "audio/effects/extra/tank.h"

/* The Roland RE-201 Space Echo: a tape loop with three playback heads, the second and third at two and three times the way of the
 * first, seven ways to combine them (in the order of the Boss RE-202), and a small reverb beside it. Time is the first head's. The
 * tape takes its time to a new speed: 1.89 s to slower, 1.07 s to faster, as measured on a Space Echo (Downing and Terjesen, Univ. of
 * Rochester 2016), and so does its drift, which stays below 1 Hz. The Tone knob turns around 750 Hz as the original's Bass and
 * Treble do. Filters, saturation and the amount of drift are estimates; the reverb is a plate, not the original's spring. */

enum { MIX, TIME, FEEDBACK, HEADS, TONE, WOW, REVERB, TRAIL, SYNC, KNOBS };

#define LINE 65536u /* 1.49 s; the last head is at 1.44 s at most, plus the drift */
#define SLOWER (1.0f / (1.89f * 44100.0f))
#define FASTER (1.0f / (1.07f * 44100.0f))

typedef struct space_echo {
    gp100_extra_line_t line[2];
    uint32_t seed, turn;
    float delay, drift[3], swing;
    float head[3], loop, out; /* the heads' switches, and what their sum is worth in the loop and outside */
    float high[2], low[2][2], tilt[2];
    float dry, wet, reverb, bass, treble;
    bool tank_runs;
    float samples[2][LINE]; /* per sample: one read per side and head that is on, one write per side; the tank's come on top */
    gp100_tank_t tank;
} space_echo_t;

/* Bit n: head n + 1. */
static const uint8_t heads[] = {1, 2, 4, 3, 6, 5, 7};

static uint32_t heads_of(const float *knobs)
{
    return heads[(uint32_t)(knobs[HEADS] + 0.5f)];
}

static float heads_on(uint32_t set)
{
    return (float)((set & 1u) + ((set >> 1) & 1u) + (set >> 2));
}

static float loop_of(const float *knobs)
{
    /* All heads can meet in phase, so the loop is held to their number: an echo train that dies with one head dies with all three. */
    return knobs[FEEDBACK] * 0.01f / heads_on(heads_of(knobs));
}

static void reset(void *state, const float *knobs)
{
    space_echo_t *echo = state;
    const uint32_t set = heads_of(knobs);
    memset(echo, 0, offsetof(space_echo_t, samples));
    gp100_tank_reset(&echo->tank);
    echo->seed = 0x1D872B41u;
    echo->delay = roundf(knobs[TIME] * 44.1f);
    for (size_t h = 0u; h < 3u; ++h) {
        echo->head[h] = (float)((set >> h) & 1u);
    }
    echo->loop = loop_of(knobs);
    echo->out = 1.0f / sqrtf(heads_on(set));
    echo->dry = gp100_tank_dry(knobs[MIX]);
    echo->wet = gp100_tank_wet(knobs[MIX]);
    echo->reverb = knobs[REVERB] * 0.01f;
    echo->bass = powf(10.0f, knobs[TONE] * -0.045f);
    echo->treble = powf(10.0f, knobs[TONE] * 0.045f);
}

static void process(void *state, const float *knobs, float *audio, size_t frame_count, bool on)
{
    space_echo_t *echo = state;
    const float share = 1.0f / (float)frame_count;
    const uint32_t set = heads_of(knobs);
    const float target = roundf(knobs[TIME] * 44.1f);
    const float delay_slope = gp100_delay_glide(&echo->delay, target, target > echo->delay ? SLOWER : FASTER, frame_count);
    const float dry = gp100_tank_follow(echo->dry, gp100_tank_dry(knobs[MIX]));
    const float wet = gp100_tank_follow(echo->wet, gp100_tank_wet(knobs[MIX]));
    const float loop = gp100_tank_follow(echo->loop, loop_of(knobs));
    const float out = gp100_tank_follow(echo->out, 1.0f / sqrtf(heads_on(set)));
    const float reverb = gp100_tank_follow(echo->reverb, knobs[REVERB] * 0.01f);
    const float dry_slope = (dry - echo->dry) * share, wet_slope = (wet * out - echo->wet * echo->out) * share;
    const float loop_slope = (loop - echo->loop) * share, reverb_slope = (reverb - echo->reverb) * share;
    const float bass = gp100_tank_follow(echo->bass, powf(10.0f, knobs[TONE] * -0.045f));
    const float treble = gp100_tank_follow(echo->treble, powf(10.0f, knobs[TONE] * 0.045f));
    const float bass_slope = (bass - echo->bass) * share, treble_slope = (treble - echo->treble) * share;
    const bool tank_runs = reverb > 0.0f || echo->reverb > 0.0f;
    float gain = echo->wet * echo->out;
    float head_gain[3], head_slope[3];
    float mono[64], plate[2][64];

    (void)on;
    if (tank_runs) {
        if (!echo->tank_runs) {
            gp100_tank_reset(&echo->tank); /* it stood still: nothing old may come out */
        }
        for (size_t i = 0u; i < frame_count; ++i) {
            mono[i] = 0.5f * (audio[2u * i] + audio[2u * i + 1u]) * (echo->tank_runs ? 1.0f : (float)i * share);
        }
        gp100_tank_process(&echo->tank, mono, plate[0], plate[1], frame_count, 1.8f, 0.473f, 8.0f);
    }
    echo->tank_runs = tank_runs;

    /* The drift, in samples of the first head: 0.5 % of speed at Wow 100, and 0.15 % at 8 Hz. */
    echo->drift[0] += 0.0091f * (gp100_tank_noise(&echo->seed) - echo->drift[0]);
    echo->drift[1] += 0.0091f * (echo->drift[0] - echo->drift[1]);
    echo->drift[2] += 0.0091f * (echo->drift[1] - echo->drift[2]);
    echo->turn += gp100_lfo_increment(8.0f / 44100.0f) * (uint32_t)frame_count;
    const float swing = fminf(fmaxf(knobs[WOW] * (8.7f * echo->drift[2] + 0.013f * gp100_lfo_sine(echo->turn)), -100.0f), 100.0f);
    const float swing_slope = (swing - echo->swing) * share;

    for (size_t h = 0u; h < 3u; ++h) {
        const float next = gp100_tank_follow(echo->head[h], (float)((set >> h) & 1u));
        head_gain[h] = echo->head[h];
        head_slope[h] = (next - echo->head[h]) * share;
        echo->head[h] = next;
    }

    for (size_t i = 0u; i < frame_count; ++i) {
        float sum[2] = {0.0f, 0.0f};
        echo->dry += dry_slope;
        gain += wet_slope;
        echo->loop += loop_slope;
        echo->reverb += reverb_slope;
        echo->delay += delay_slope;
        echo->swing += swing_slope;
        echo->bass += bass_slope;
        echo->treble += treble_slope;
        for (size_t h = 0u; h < 3u; ++h) {
            if (head_gain[h] != 0.0f || head_slope[h] != 0.0f) {
                /* a speed error reaches the farther heads in proportion */
                const float at = (echo->delay + echo->swing) * (float)(h + 1u);
                head_gain[h] += head_slope[h];
                sum[0] += head_gain[h] * gp100_extra_line_linear(&echo->line[0], echo->samples[0], LINE, at);
                sum[1] += head_gain[h] * gp100_extra_line_linear(&echo->line[1], echo->samples[1], LINE, at);
            }
        }
        for (size_t side = 0u; side < 2u; ++side) {
            const float in = audio[2u * i + side];
            echo->low[side][0] += 0.473f * (sum[side] - echo->low[side][0]); /* 4.5 kHz, twice */
            echo->low[side][1] += 0.473f * (echo->low[side][0] - echo->low[side][1]);
            echo->high[side] += 0.01274f * (echo->low[side][1] - echo->high[side]); /* 90 Hz */
            const float played = echo->low[side][1] - echo->high[side];
            gp100_extra_line_write(&echo->line[side], echo->samples[side], LINE, gp100_tape_saturate(in + echo->loop * played));
            echo->tilt[side] += 0.1014f * (played - echo->tilt[side]); /* 750 Hz */
            const float toned = echo->bass * echo->tilt[side] + echo->treble * (played - echo->tilt[side]);
            audio[2u * i + side] = echo->dry * in + gain * toned + (tank_runs ? echo->reverb * plate[side][i] : 0.0f);
        }
    }
    echo->dry = dry;
    echo->wet = wet;
    echo->loop = loop;
    echo->out = out;
    echo->reverb = reverb;
    echo->swing = swing;
    echo->bass = bass;
    echo->treble = treble;
}

static const char *const head_sets[] = {"1", "2", "3", "1+2", "2+3", "1+3", "1+2+3"};
static const gp100_extra_parameter_t parameters[KNOBS] = {
    [MIX] = {"Mix", 0.0f, 100.0f, 35.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [TIME] = {"Time", 50.0f, 480.0f, 150.0f, 0.0f, GP100_EXTRA_MS, 1u + SYNC, NULL},
    [FEEDBACK] = {"FdBk", 0.0f, 110.0f, 40.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [HEADS] = {"Heads", 0.0f, 6.0f, 6.0f, 0.0f, GP100_EXTRA_LIST, 0u, head_sets},
    [TONE] = {"Tone", -10.0f, 10.0f, 0.0f, 0.0f, GP100_EXTRA_SIGNED, 0u, NULL},
    [WOW] = {"Wow", 0.0f, 100.0f, 30.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [REVERB] = {"Reverb", 0.0f, 100.0f, 20.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [TRAIL] = {"Trail", 0.0f, 1.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, NULL},
    [SYNC] = {"Sync", 0.0f, 1.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, NULL}
};

const gp100_extra_effect_t gp100_extra_space_echo = {
    .id = UINT32_C(0x4f470253), .name = "Roland RE-201", .short_name = "RE201",
    .shelf = GP100_EXTRA_DELAY, .flags = GP100_EXTRA_HAS_LINES, .cost = 12u,
    .parameter_count = KNOBS, .parameters = parameters,
    .state_bytes = sizeof(space_echo_t),
    .color = GP100_EXTRA_RGB(44, 118, 78),
    /* a tape over three heads */
    .glyph = {0x3FFE, 0x4001, 0x4001, 0x3FFE, 0x0000, 0x39CE, 0x39CE, 0x39CE, 0x1084},
    .reset = reset, .process = process
};
