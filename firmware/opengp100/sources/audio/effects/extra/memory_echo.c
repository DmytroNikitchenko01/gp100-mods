#include "audio/effects/extra/extra_effect.h"

#include <math.h>
#include <string.h>

#include "audio/dsp/delay_line_internal.h"
#include "audio/dsp/lfo_internal.h"
#include "audio/effects/extra/tank.h"

/* The Electro-Harmonix Deluxe Memory Man: two MN3005 bucket brigades (8192 stages) between the halves of an NE570 compander, up to
 * 550 ms, with a slow (chorus) or a fast (vibrato) swing on the clock. At 550 ms the clock is 7.4 kHz; such circuits filter at a
 * third to a half of it (Raffel and Smith, DAFx 2010), so the two low-passes here are the halves of a fourth-order Butterworth at
 * 2.8 kHz. The compander's averager has 10 kOhm x 1 uF = 10 ms, the bucket brigade's curve is that paper's third-order polynomial.
 * The speeds and depths of the swing are estimates: we found no measured ones. */

enum { MIX, TIME, FEEDBACK, GAIN, MODULATION, MODE, TRAIL, SYNC, KNOBS };

#define LINE 32768u     /* 743 ms */
#define GLIDE 0.000227f /* 100 ms */
#define REFERENCE 0.5f  /* the level at which the compander has a gain of 1 */
#define AVERAGE 0.002265f /* 10 ms */
#define MAX_GAIN 31.6f

typedef struct side_state {
    float into[2], out[2]; /* the filters' memories */
    float squeezed, spread; /* the compander's averages */
    float high;
} side_state_t;

typedef struct memory_echo {
    gp100_extra_line_t line[2];
    uint32_t turn;
    float delay, swing;
    side_state_t side[2];
    float dry, wet, feedback, gain;
    float samples[2][LINE]; /* two reads and two writes a sample, all in order */
} memory_echo_t;

static float gain_of(const float *knobs)
{
    return powf(10.0f, knobs[GAIN] * 0.05f);
}

static void reset(void *state, const float *knobs)
{
    memory_echo_t *echo = state;
    memset(echo, 0, offsetof(memory_echo_t, samples));
    echo->delay = roundf(knobs[TIME] * 44.1f);
    echo->dry = gp100_tank_dry(knobs[MIX]);
    echo->wet = gp100_tank_wet(knobs[MIX]);
    echo->feedback = knobs[FEEDBACK] * 0.01f;
    echo->gain = gain_of(knobs);
}

/* Second-order low-passes at 2.8 kHz with Q 0.541 (before the line) and 1.307 (behind it). */
static inline float low_pass(float x, float m[2], float b, float a1, float a2)
{
    const float y = b * x + m[0];
    m[0] = 2.0f * b * x - a1 * y + m[1];
    m[1] = b * x - a2 * y;
    return y;
}

static void process(void *state, const float *knobs, float *audio, size_t frame_count, bool on)
{
    memory_echo_t *echo = state;
    const float share = 1.0f / (float)frame_count;
    const bool vibrato = knobs[MODE] >= 0.5f;
    const float dry = gp100_tank_follow(echo->dry, gp100_tank_dry(knobs[MIX]));
    const float wet = gp100_tank_follow(echo->wet, gp100_tank_wet(knobs[MIX]));
    const float feedback = gp100_tank_follow(echo->feedback, knobs[FEEDBACK] * 0.01f);
    const float gain = gp100_tank_follow(echo->gain, gain_of(knobs));
    const float dry_slope = (dry - echo->dry) * share, wet_slope = (wet - echo->wet) * share;
    const float feedback_slope = (feedback - echo->feedback) * share, gain_slope = (gain - echo->gain) * share;
    const float delay_slope = gp100_delay_glide(&echo->delay, roundf(knobs[TIME] * 44.1f), GLIDE, frame_count);

    /* Chorus: 0.6 Hz, 8 cents each way at 100. Vibrato: 4.5 Hz, 15 cents. */
    echo->turn += gp100_lfo_increment(vibrato ? 4.5f / 44100.0f : 0.6f / 44100.0f) * (uint32_t)frame_count;
    const float swing = gp100_tank_follow(echo->swing, knobs[MODULATION] * (vibrato ? 0.17f : 0.54f) * gp100_lfo_sine(echo->turn));
    const float swing_slope = (swing - echo->swing) * share;

    (void)on;
    for (size_t i = 0u; i < frame_count; ++i) {
        echo->dry += dry_slope;
        echo->wet += wet_slope;
        echo->feedback += feedback_slope;
        echo->gain += gain_slope;
        echo->delay += delay_slope;
        echo->swing += swing_slope;
        for (size_t n = 0u; n < 2u; ++n) {
            side_state_t *side = &echo->side[n];
            const float in = audio[2u * i + n];

            float out = gp100_extra_line_cubic(&echo->line[n], echo->samples[n], LINE, echo->delay + echo->swing);
            side->spread += AVERAGE * (fabsf(out) - side->spread);
            out = low_pass(out * side->spread * (1.0f / REFERENCE), side->out, 0.0341810f, -1.6044542f, 0.7411781f);
            side->high += 0.005682f * (out - side->high); /* 40 Hz */
            out -= side->high;

            /* Gain drives the preamplifier into its rails and makes the echoes louder, as in the pedal. */
            const float driven = in * echo->gain;
            float x = driven / sqrtf(1.0f + driven * driven) + echo->feedback * out;
            x = low_pass(gp100_tank_guard(x), side->into, 0.0288931f, -1.3562420f, 0.4718144f);
            x *= side->squeezed * MAX_GAIN > REFERENCE ? REFERENCE / side->squeezed : MAX_GAIN;
            side->squeezed += AVERAGE * (fabsf(x) - side->squeezed);
            x = fminf(fmaxf(x, -1.0f), 1.0f);
            x -= x * x * (0.125f + x * (1.0f / 18.0f));
            gp100_extra_line_write(&echo->line[n], echo->samples[n], LINE, x);
            audio[2u * i + n] = echo->dry * in + echo->wet * out;
        }
    }
    echo->dry = dry;
    echo->wet = wet;
    echo->feedback = feedback;
    echo->gain = gain;
    echo->swing = swing;
}

static const char *const modes[] = {"Chorus", "Vibrato"};
static const gp100_extra_parameter_t parameters[KNOBS] = {
    [MIX] = {"Mix", 0.0f, 100.0f, 40.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [TIME] = {"Time", 30.0f, 550.0f, 350.0f, 0.0f, GP100_EXTRA_MS, 1u + SYNC, NULL},
    [FEEDBACK] = {"FdBk", 0.0f, 110.0f, 40.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [GAIN] = {"Gain", 0.0f, 18.0f, 0.0f, 0.0f, GP100_EXTRA_DB, 0u, NULL},
    [MODULATION] = {"Mod", 0.0f, 100.0f, 35.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [MODE] = {"Mode", 0.0f, 1.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, modes},
    [TRAIL] = {"Trail", 0.0f, 1.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, NULL},
    [SYNC] = {"Sync", 0.0f, 1.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, NULL}
};

const gp100_extra_effect_t gp100_extra_memory_echo = {
    .id = UINT32_C(0x4f470252), .name = "EHX Memory Man", .short_name = "MemMn",
    .shelf = GP100_EXTRA_DELAY, .flags = GP100_EXTRA_HAS_LINES, .cost = 6u,
    .parameter_count = KNOBS, .parameters = parameters,
    .state_bytes = sizeof(memory_echo_t),
    .color = GP100_EXTRA_RGB(176, 58, 60),
    /* a row of buckets */
    .glyph = {0x0000, 0x4A52, 0x7BDE, 0x0000, 0x4A52, 0x4A52, 0x4A52, 0x318C, 0x0000},
    .reset = reset, .process = process
};
