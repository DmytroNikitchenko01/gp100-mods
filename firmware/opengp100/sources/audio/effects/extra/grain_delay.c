#include "audio/effects/extra/extra_effect.h"

#include <math.h>
#include <string.h>

#include "audio/dsp/delay_line_internal.h"
#include "audio/dsp/lfo_internal.h"
#include "audio/effects/extra/tank.h"

/* A delay that plays its line back in small pieces, as the Red Panda Particle and the Ice machine of the Strymon TimeLine do: each grain
 * may be transposed, start a little elsewhere, run backwards and lie to one side. Four grains overlap, each fading in and out with a
 * raised cosine a quarter of a grain after the last; four such windows always add up to two, so half of the sum can never be louder than
 * the loudest sample in the line, and the feedback cannot run away whatever the grains do. With Scatter 0 and Pitch 0 it is
 * a plain delay. The two sides have lines of their own; a grain plays both. */

enum { MIX, TIME, FEEDBACK, SIZE, SCATTER, PITCH, BACKWARDS, TRAIL, SYNC, KNOBS };

#define LINE 131072u /* 2.97 s; the farthest start is at 2.4 s */
#define GRAINS 4u
#define QUARTER 0x40000000u

typedef struct grain {
    float at, drift;  /* samples back, and by how much that changes per sample: 1 - the speed */
    float side[2];    /* its gain left and right */
} grain_t;

typedef struct grain_delay {
    gp100_extra_line_t line[2];
    uint32_t seed, turn; /* turn: the place in the first grain's window; the others are a quarter apart */
    grain_t grain[GRAINS];
    float low[2], high[2];
    float dry, wet, feedback;
    float samples[2][LINE]; /* two writes a sample and eight reads, each in order; a grain two octaves up reads four times as far */
} grain_delay_t;

/* In ms. Transposed or reversed grains from evenly spaced places can cancel each other, so those always scatter a little. */
static float scatter_of(const float *knobs)
{
    const bool plain = (uint32_t)(knobs[PITCH] + 0.5f) == 2u && knobs[BACKWARDS] < 0.5f;
    return plain ? knobs[SCATTER] : fmaxf(knobs[SCATTER], 15.0f);
}

/* A new grain. Its middle, not its start, lies at Time. */
static void launch(grain_delay_t *echo, grain_t *grain, const float *knobs, float size)
{
    static const float speeds[] = {0.5f, 0.749154f, 1.0f, 1.498307f, 2.0f, 4.0f};
    const float up = speeds[(uint32_t)(knobs[PITCH] + 0.5f)];
    const bool back = 50.0f + 50.0f * gp100_tank_noise(&echo->seed) < knobs[BACKWARDS] - 0.01f;
    const float scatter = scatter_of(knobs) * 44.1f * (0.5f + 0.5f * gp100_tank_noise(&echo->seed));
    const float lean = gp100_tank_noise(&echo->seed) * fminf(knobs[SCATTER] * 0.02f, 0.8f);
    grain->drift = back ? 1.0f + up : 1.0f - up;
    grain->at = roundf(knobs[TIME] * 44.1f) + scatter - 0.5f * size * grain->drift;
    grain->at = fmaxf(grain->at, fmaxf(0.0f, -size * grain->drift) + 8.0f); /* never past the newest sample */
    grain->at = fminf(grain->at, (float)LINE - 16.0f - fmaxf(0.0f, size * grain->drift));
    grain->side[0] = 1.0f - fmaxf(lean, 0.0f);
    grain->side[1] = 1.0f + fminf(lean, 0.0f);
}

static void reset(void *state, const float *knobs)
{
    grain_delay_t *echo = state;
    memset(echo, 0, offsetof(grain_delay_t, samples));
    echo->seed = 0x3C6EF372u;
    for (size_t g = 0u; g < GRAINS; ++g) {
        launch(echo, &echo->grain[g], knobs, knobs[SIZE] * 44.1f);
    }
    echo->dry = gp100_tank_dry(knobs[MIX]);
    echo->wet = gp100_tank_wet(knobs[MIX]);
    echo->feedback = knobs[FEEDBACK] * 0.01f;
}

static void process(void *state, const float *knobs, float *audio, size_t frame_count, bool on)
{
    grain_delay_t *echo = state;
    const float share = 1.0f / (float)frame_count;
    const float size = knobs[SIZE] * 44.1f;
    const uint32_t step = gp100_lfo_increment(1.0f / size);
    /* Grains from different places do not add up as one sound does: that costs up to 4 dB, given back outside the loop. */
    const float lost = 1.0f + 0.6f * fminf(scatter_of(knobs) * 0.05f, 1.0f);
    const float dry = gp100_tank_follow(echo->dry, gp100_tank_dry(knobs[MIX]));
    const float wet = gp100_tank_follow(echo->wet, gp100_tank_wet(knobs[MIX]) * lost);
    const float feedback = gp100_tank_follow(echo->feedback, knobs[FEEDBACK] * 0.01f);
    const float dry_slope = (dry - echo->dry) * share, wet_slope = (wet - echo->wet) * share;
    const float feedback_slope = (feedback - echo->feedback) * share;

    (void)on;
    for (size_t i = 0u; i < frame_count; ++i) {
        const uint32_t before = echo->turn;
        float sum[2] = {0.0f, 0.0f};
        echo->turn += step;
        const float c = gp100_lfo_sine(echo->turn + QUARTER), s = gp100_lfo_sine(echo->turn);
        const float window[GRAINS] = {0.25f - 0.25f * c, 0.25f - 0.25f * s, 0.25f + 0.25f * c, 0.25f + 0.25f * s};
        for (uint32_t g = 0u; g < GRAINS; ++g) {
            /* its window starts where turn passes g quarters */
            grain_t *grain = &echo->grain[g];
            if (echo->turn - g * QUARTER < before - g * QUARTER) {
                launch(echo, grain, knobs, size);
            }
            grain->at = fminf(fmaxf(grain->at + grain->drift, 2.0f), (float)LINE - 4.0f);
            sum[0] += window[g] * grain->side[0] *
                      gp100_extra_line_linear(&echo->line[0], echo->samples[0], LINE, grain->at);
            sum[1] += window[g] * grain->side[1] *
                      gp100_extra_line_linear(&echo->line[1], echo->samples[1], LINE, grain->at);
        }
        echo->dry += dry_slope;
        echo->wet += wet_slope;
        echo->feedback += feedback_slope;
        for (size_t side = 0u; side < 2u; ++side) {
            const float in = audio[2u * i + side];
            echo->low[side] += 0.5747f * (sum[side] - echo->low[side]); /* 6 kHz */
            echo->high[side] += 0.01695f * (echo->low[side] - echo->high[side]); /* 120 Hz */
            const float back = echo->low[side] - echo->high[side];
            gp100_extra_line_write(&echo->line[side], echo->samples[side], LINE, gp100_tank_guard(in + echo->feedback * back));
            audio[2u * i + side] = echo->dry * in + echo->wet * sum[side];
        }
    }
    echo->dry = dry;
    echo->wet = wet;
    echo->feedback = feedback;
}

static const char *const pitches[] = {"-12", "-5", "0", "+7", "+12", "+24"};
static const gp100_extra_parameter_t parameters[KNOBS] = {
    [MIX] = {"Mix", 0.0f, 100.0f, 40.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [TIME] = {"Time", 50.0f, 1200.0f, 400.0f, 0.0f, GP100_EXTRA_MS, 1u + SYNC, NULL},
    [FEEDBACK] = {"FdBk", 0.0f, 90.0f, 35.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [SIZE] = {"Size", 30.0f, 300.0f, 120.0f, 5.0f, GP100_EXTRA_MS, 0u, NULL},
    [SCATTER] = {"Scatter", 0.0f, 300.0f, 60.0f, 5.0f, GP100_EXTRA_MS, 0u, NULL},
    [PITCH] = {"Pitch", 0.0f, 5.0f, 4.0f, 0.0f, GP100_EXTRA_LIST, 0u, pitches},
    [BACKWARDS] = {"Reverse", 0.0f, 100.0f, 0.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [TRAIL] = {"Trail", 0.0f, 1.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, NULL},
    [SYNC] = {"Sync", 0.0f, 1.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, NULL}
};

const gp100_extra_effect_t gp100_extra_grain_delay = {
    .id = UINT32_C(0x4f470254), .name = "Grain Delay", .short_name = "Grain",
    .shelf = GP100_EXTRA_DELAY, .flags = GP100_EXTRA_HAS_LINES, .cost = 8u,
    .parameter_count = KNOBS, .parameters = parameters,
    .state_bytes = sizeof(grain_delay_t),
    .color = GP100_EXTRA_RGB(198, 142, 48),
    /* scattered grains */
    .glyph = {0x0018, 0x6018, 0x6300, 0x0306, 0x0C06, 0x0C60, 0x3060, 0x3003, 0x0183},
    .reset = reset, .process = process
};
