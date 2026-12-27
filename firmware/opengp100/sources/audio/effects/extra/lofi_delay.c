#include "audio/effects/extra/extra_effect.h"

#include <math.h>
#include <string.h>

#include "audio/dsp/delay_line_internal.h"
#include "audio/dsp/lfo_internal.h"
#include "audio/effects/extra/tank.h"

/* The first digital delays, made worse on purpose: a low sample rate without an anti-alias filter and few bits sit inside the loop,
 * so every repeat is rougher than the last. After the Lo-Fi machine of the Strymon TimeLine (750 Hz .. 96 kHz, 4 .. 32 bits); the
 * loop's filters are ours. The bits round towards zero: rounding to the nearest could lift a quiet repeat for ever, this way
 * the echoes end in true silence. */

enum { MIX, TIME, FEEDBACK, RATE, BITS, TONE, WOBBLE, TRAIL, SYNC, KNOBS };

#define LINE 65536u /* 1.49 s */
#define GLIDE 0.000227f /* 100 ms */
#define FULL_SCALE 0.5f

typedef struct lofi_delay {
    gp100_extra_line_t line[2];
    uint32_t turn;
    float delay, swing;
    float low[2], high[2], held[2], clock;
    float dry, wet, feedback, low_pole;
    float samples[2][LINE]; /* two reads and two writes a sample, all in order */
} lofi_delay_t;

static void reset(void *state, const float *knobs)
{
    lofi_delay_t *echo = state;
    memset(echo, 0, offsetof(lofi_delay_t, samples));
    echo->delay = roundf(knobs[TIME] * 44.1f);
    echo->dry = gp100_tank_dry(knobs[MIX]);
    echo->wet = gp100_tank_wet(knobs[MIX]);
    echo->feedback = knobs[FEEDBACK] * 0.01f;
    echo->low_pole = gp100_tank_pole(knobs[TONE]);
}

static void process(void *state, const float *knobs, float *audio, size_t frame_count, bool on)
{
    lofi_delay_t *echo = state;
    const float share = 1.0f / (float)frame_count;
    const float step = FULL_SCALE * powf(2.0f, 1.0f - knobs[BITS]);
    const float per_step = 1.0f / step;
    const float speed = knobs[RATE] * (1.0f / 44100.0f);
    const float low_pole = gp100_tank_follow(echo->low_pole, gp100_tank_pole(knobs[TONE]));
    const float dry = gp100_tank_follow(echo->dry, gp100_tank_dry(knobs[MIX]));
    const float wet = gp100_tank_follow(echo->wet, gp100_tank_wet(knobs[MIX]));
    const float feedback = gp100_tank_follow(echo->feedback, knobs[FEEDBACK] * 0.01f);
    const float dry_slope = (dry - echo->dry) * share, wet_slope = (wet - echo->wet) * share;
    const float feedback_slope = (feedback - echo->feedback) * share;
    const float delay_slope = gp100_delay_glide(&echo->delay, roundf(knobs[TIME] * 44.1f), GLIDE, frame_count);

    /* 0.7 Hz; at 100 the speed is off by 0.6 % at most. It only makes the way longer, never shorter than Time. */
    echo->turn += gp100_lfo_increment(0.7f / 44100.0f) * (uint32_t)frame_count;
    const float swing = knobs[WOBBLE] * 0.6f * (1.0f - gp100_lfo_sine(echo->turn + 0x40000000u));
    const float swing_slope = (swing - echo->swing) * share;

    (void)on;
    for (size_t i = 0u; i < frame_count; ++i) {
        echo->dry += dry_slope;
        echo->wet += wet_slope;
        echo->feedback += feedback_slope;
        echo->delay += delay_slope;
        echo->swing += swing_slope;
        echo->clock += speed;
        const bool take = echo->clock >= 1.0f;
        echo->clock -= take ? 1.0f : 0.0f;
        for (size_t side = 0u; side < 2u; ++side) {
            const float in = audio[2u * i + side];
            const float old = gp100_extra_line_linear(&echo->line[side], echo->samples[side], LINE, echo->delay + echo->swing);
            echo->low[side] += low_pole * (old - echo->low[side]);
            echo->high[side] += 0.01133f * (echo->low[side] - echo->high[side]); /* 80 Hz */
            if (take) {
                echo->held[side] = step * truncf((echo->low[side] - echo->high[side]) * per_step);
            }
            gp100_extra_line_write(&echo->line[side], echo->samples[side], LINE,
                                   gp100_tank_guard(in + echo->feedback * echo->held[side]));
            audio[2u * i + side] = echo->dry * in + echo->wet * echo->held[side];
        }
    }
    echo->dry = dry;
    echo->wet = wet;
    echo->feedback = feedback;
    echo->low_pole = low_pole;
    echo->swing = swing;
}

static const gp100_extra_parameter_t parameters[KNOBS] = {
    [MIX] = {"Mix", 0.0f, 100.0f, 35.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [TIME] = {"Time", 20.0f, 1400.0f, 380.0f, 0.0f, GP100_EXTRA_MS, 1u + SYNC, NULL},
    [FEEDBACK] = {"FdBk", 0.0f, 95.0f, 40.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [RATE] = {"Rate", 2000.0f, 44100.0f, 11000.0f, 500.0f, GP100_EXTRA_HZ, 0u, NULL},
    [BITS] = {"Bits", 4.0f, 16.0f, 10.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [TONE] = {"Tone", 1000.0f, 12000.0f, 5000.0f, 250.0f, GP100_EXTRA_HZ, 0u, NULL},
    [WOBBLE] = {"Wobble", 0.0f, 100.0f, 20.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [TRAIL] = {"Trail", 0.0f, 1.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, NULL},
    [SYNC] = {"Sync", 0.0f, 1.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, NULL}
};

const gp100_extra_effect_t gp100_extra_lofi_delay = {
    .id = UINT32_C(0x4f470250), .name = "Lo-Fi Delay", .short_name = "LoFiD",
    .shelf = GP100_EXTRA_DELAY, .flags = GP100_EXTRA_HAS_LINES, .cost = 4u,
    .parameter_count = KNOBS, .parameters = parameters,
    .state_bytes = sizeof(lofi_delay_t),
    .color = GP100_EXTRA_RGB(108, 112, 74),
    /* a staircase wave that gets smaller */
    .glyph = {0x3800, 0x2800, 0x2838, 0x2828, 0x682A, 0x07EB, 0x0040, 0x0040, 0x0000},
    .reset = reset, .process = process
};
