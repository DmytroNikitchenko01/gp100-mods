#include "audio/effects/extra/extra_effect.h"

#include <math.h>

#include "audio/dsp/knob_follow_internal.h"
#include "audio/dsp/lfo_internal.h"
#include "audio/effects/extra/extra_line.h"

/* A flanger after the EHX Electric Mistress. Its triangle moves the clock of the delay chip, not the delay, so the notches travel
 * evenly in Hz and the sweep lingers at the top. Matrix is the pedal's Filter Matrix: the sweep stands still where Manual puts
 * it. The delays (0.8-6 ms, 1-10 ms in Matrix), the triangle and its speeds were measured by a user on a Deluxe Electric Mistress.
 * Thru is ours: tape flanging, the dry signal 2 ms late and the delay inverted, so they cancel where they meet. */

enum { RATE, RANGE, COLOR, MODE, MANUAL, MIX, LEVEL, SYNC, KNOBS };
enum { MODE_FLANGE, MODE_MATRIX, MODE_THRU };

#define LINE_SIZE 512u
#define STRIDE GP100_KNOB_STRIDE
#define THRU_DELAY 88.0f      /* samples: 2 ms */
#define LOOP_LOW_PASS 0.6312f /* 1 - exp(-2 pi 7 kHz / 44.1 kHz) */

typedef struct flanger {
    float samples[2][LINE_SIZE]; /* what goes into the delay: the input and the feedback */
    float dry_samples[2][LINE_SIZE];
    gp100_extra_line_t line[2], dry_line[2];
    uint32_t phase;
    float slow_clock, fast_clock; /* 1 / delay at both ends of the sweep, on their way */
    float thru, feedback, dry, wet;
    float delay;
    float loop[2];
} flanger_t;

typedef struct targets {
    float slow_clock, fast_clock, thru, feedback, dry, wet;
} targets_t;

static targets_t targets_of(const float *knobs)
{
    const int mode = (int)knobs[MODE];
    const float level = powf(10.0f, knobs[LEVEL] * 0.05f);
    const float mix = knobs[MIX] * 0.01f;
    const float fast = 1.0f / 35.28f;  /* 0.8 ms */
    const float slow = 1.0f / 264.6f;  /* 6 ms */
    targets_t to = {
        .thru = mode == MODE_THRU ? 1.0f : 0.0f,
        .feedback = knobs[COLOR] * (mode == MODE_THRU ? 0.0035f : 0.007f),
        .dry = level * (1.0f - mix) * 1.3f,
        .wet = level * mix * 1.3f
    };
    if (mode == MODE_MATRIX) {
        to.slow_clock = powf(10.0f, knobs[MANUAL] * 0.01f) * (1.0f / 441.0f); /* 10 .. 1 ms */
        to.fast_clock = to.slow_clock;
    } else if (mode == MODE_THRU) {
        /* Around the 2 ms of the dry signal, so every sweep passes through it: 1.2 .. 6.7 ms at the widest. */
        const float swing = 0.1f + knobs[RANGE] * 0.006f;
        to.fast_clock = (1.0f + swing) / THRU_DELAY;
        to.slow_clock = (1.0f - swing) / THRU_DELAY;
    } else {
        to.fast_clock = fast;
        to.slow_clock = fast - knobs[RANGE] * 0.01f * (fast - slow); /* narrowed from below, as in the pedal */
    }
    return to;
}

static float delay_of(const flanger_t *flanger)
{
    const float up = 0.5f + 0.5f * gp100_lfo_triangle(flanger->phase);
    return 1.0f / (flanger->slow_clock + up * (flanger->fast_clock - flanger->slow_clock));
}

static void reset(void *state, const float *knobs)
{
    flanger_t *flanger = state;
    const targets_t to = targets_of(knobs);
    flanger->phase = 0u;
    flanger->slow_clock = to.slow_clock;
    flanger->fast_clock = to.fast_clock;
    flanger->thru = to.thru;
    flanger->feedback = to.feedback;
    flanger->dry = to.dry;
    flanger->wet = to.wet;
    flanger->delay = delay_of(flanger);
    for (size_t side = 0u; side < 2u; ++side) {
        gp100_extra_line_reset(&flanger->line[side]);
        gp100_extra_line_reset(&flanger->dry_line[side]);
        flanger->loop[side] = 0.0f;
    }
}

/* As gp100_knob_follow, but 7 ms instead of 1.5: a jump of a level or the feedback on a low note clicked. */
static float follow(float now, float target)
{
    const float next = now + (target - now) * 0.025f;
    return next == now || fabsf(target - next) <= 1e-4f * fabsf(target) + 1e-6f ? target : next;
}

static void process(void *state, const float *knobs, float *audio, size_t frame_count, bool on)
{
    flanger_t *flanger = state;
    const targets_t to = targets_of(knobs);
    const uint32_t step = gp100_lfo_increment(knobs[RATE] * (1.0f / 44100.0f));

    (void)on;
    for (size_t start = 0u; start < frame_count; start += STRIDE) {
        const size_t frames = frame_count - start < STRIDE ? frame_count - start : STRIDE;
        const float per_frame = 1.0f / (float)frames;
        const float thru_from = flanger->thru, dry_from = flanger->dry, wet_from = flanger->wet;
        const float feedback_from = flanger->feedback;
        flanger->phase += step * (uint32_t)frames;
        /* The delay itself takes longer over a new setting (20 ms): it bends the pitch while it moves. */
        flanger->slow_clock += 0.009f * (to.slow_clock - flanger->slow_clock);
        flanger->fast_clock += 0.009f * (to.fast_clock - flanger->fast_clock);
        flanger->thru = follow(flanger->thru, to.thru);
        flanger->feedback = follow(flanger->feedback, to.feedback);
        flanger->dry = follow(flanger->dry, to.dry);
        flanger->wet = follow(flanger->wet, to.wet);

        const float delay_slope = (delay_of(flanger) - flanger->delay) * per_frame;
        const float thru_slope = (flanger->thru - thru_from) * per_frame;
        const float dry_slope = (flanger->dry - dry_from) * per_frame;
        const float wet_slope = (flanger->wet - wet_from) * per_frame;
        const float feedback_slope = (flanger->feedback - feedback_from) * per_frame;

        for (size_t side = 0u; side < 2u; ++side) {
            float delay = flanger->delay, thru = thru_from, dry = dry_from, wet = wet_from, loop = flanger->loop[side];
            float feedback = feedback_from;
            for (size_t i = start; i < start + frames; ++i) {
                const float in = audio[2u * i + side];
                delay += delay_slope;
                thru += thru_slope;
                dry += dry_slope;
                wet += wet_slope;
                feedback += feedback_slope;
                gp100_extra_line_write(&flanger->dry_line[side], flanger->dry_samples[side], LINE_SIZE, in);
                const float late = gp100_extra_line_read(&flanger->dry_line[side], flanger->dry_samples[side], LINE_SIZE,
                                                         (uint32_t)THRU_DELAY + 1u);
                /* Read before this sample is written, so that it can hold the feedback: `delay` is the true delay. */
                const float flanged = gp100_extra_line_cubic(&flanger->line[side], flanger->samples[side], LINE_SIZE, delay);
                loop += LOOP_LOW_PASS * (flanged - loop);
                gp100_extra_line_write(&flanger->line[side], flanger->samples[side], LINE_SIZE, in + feedback * loop);
                audio[2u * i + side] = dry * (in + thru * (late - in)) + wet * (1.0f - 2.0f * thru) * flanged;
            }
            flanger->loop[side] = loop;
        }
        flanger->delay += delay_slope * (float)frames;
    }
}

static const char *const modes[] = {"Flange", "Matrix", "Thru"};
static const gp100_extra_parameter_t parameters[KNOBS] = {
    [RATE] = {"Rate", 0.05f, 10.0f, 0.25f, 0.05f, GP100_EXTRA_HZ, 1u + SYNC, NULL},
    [RANGE] = {"Range", 0.0f, 100.0f, 80.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [COLOR] = {"Color", 0.0f, 100.0f, 50.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [MODE] = {"Mode", 0.0f, 2.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, modes},
    [MANUAL] = {"Manual", 0.0f, 100.0f, 50.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [MIX] = {"Mix", 0.0f, 100.0f, 50.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [LEVEL] = {"Level", -12.0f, 12.0f, 0.0f, 0.0f, GP100_EXTRA_DB, 0u, NULL},
    [SYNC] = {"Sync", 0.0f, 1.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, NULL}
};

const gp100_extra_effect_t gp100_extra_matrix_flanger = {
    .id = UINT32_C(0x4f470223), .name = "Electric Mistress", .short_name = "EMist",
    .shelf = GP100_EXTRA_MODULATION, .flags = GP100_EXTRA_HAS_LINES, .cost = 5u,
    .parameter_count = KNOBS, .parameters = parameters,
    .state_bytes = sizeof(flanger_t),
    .color = GP100_EXTRA_RGB(110, 190, 150),
    .glyph = {0x4001, 0x6003, 0x5005, 0x4809, 0x4411, 0x4221, 0x4141, 0x4081, 0x0000},
    .reset = reset, .process = process
};
