#include "audio/effects/extra/extra_effect.h"

#include <math.h>
#include <string.h>

#include "audio/dsp/delay_line_internal.h"
#include "audio/effects/extra/tank.h"

/* A clean delay that steps back while you play and comes up in the gaps: the dynamic delay of the TC Electronic 2290. The louder side
 * of the input is measured (2 ms up, 60 ms down). Above Thresh the echoes go down by up to Depth, all of it 9 dB further up,
 * within 15 ms; when the playing stops they return with the time constant Release. The feedback is not touched, so what was
 * played under the notes is still there afterwards. The TC D-Two's knobs have the ranges -40 .. 0 dB, 20 ms .. 7 s and 0 .. 60 dB;
 * the detector's times are ours. */

enum { MIX, TIME, FEEDBACK, DEPTH, THRESHOLD, RELEASE, TONE, TRAIL, SYNC, KNOBS };

#define LINE 131072u /* 2.97 s */
#define GLIDE 0.000227f /* of the way to a new time, per sample: 100 ms */

typedef struct duck_delay {
    gp100_extra_line_t line[2];
    float delay, low[2], high[2];
    float level;            /* of the input */
    float duck_db, gain;    /* what is taken off the echoes, and the gain they had last */
    float dry, feedback, low_pole;
    float samples[2][LINE]; /* two reads and two writes a sample, all in order */
} duck_delay_t;

static void reset(void *state, const float *knobs)
{
    duck_delay_t *duck = state;
    memset(duck, 0, offsetof(duck_delay_t, samples));
    duck->delay = roundf(knobs[TIME] * 44.1f);
    duck->dry = gp100_tank_dry(knobs[MIX]);
    duck->gain = gp100_tank_wet(knobs[MIX]);
    duck->feedback = knobs[FEEDBACK] * 0.01f;
    duck->low_pole = gp100_tank_pole(knobs[TONE]);
}

static void process(void *state, const float *knobs, float *audio, size_t frame_count, bool on)
{
    duck_delay_t *duck = state;
    const float share = 1.0f / (float)frame_count;
    const float over = (20.0f * log10f(duck->level + 1e-6f) - knobs[THRESHOLD]) * (1.0f / 9.0f);
    const float goal = knobs[DEPTH] * fminf(fmaxf(over, 0.0f), 1.0f);
    const float time = goal > duck->duck_db ? 0.015f : knobs[RELEASE] * 0.001f;
    duck->duck_db += (1.0f - expf(-(float)frame_count / (44100.0f * time))) * (goal - duck->duck_db);

    const float dry = gp100_tank_follow(duck->dry, gp100_tank_dry(knobs[MIX]));
    const float gain = gp100_tank_follow(duck->gain, gp100_tank_wet(knobs[MIX]) * powf(10.0f, duck->duck_db * -0.05f));
    const float feedback = gp100_tank_follow(duck->feedback, knobs[FEEDBACK] * 0.01f);
    const float dry_slope = (dry - duck->dry) * share, gain_slope = (gain - duck->gain) * share;
    const float feedback_slope = (feedback - duck->feedback) * share;
    const float delay_slope = gp100_delay_glide(&duck->delay, roundf(knobs[TIME] * 44.1f), GLIDE, frame_count);
    const float low_pole = gp100_tank_follow(duck->low_pole, gp100_tank_pole(knobs[TONE]));
    float level = duck->level;

    (void)on;
    for (size_t i = 0u; i < frame_count; ++i) {
        const float peak = fmaxf(fabsf(audio[2u * i]), fabsf(audio[2u * i + 1u]));
        level += (peak > level ? 0.01128f : 0.000378f) * (peak - level);
        duck->dry += dry_slope;
        duck->gain += gain_slope;
        duck->feedback += feedback_slope;
        duck->delay += delay_slope;
        for (size_t side = 0u; side < 2u; ++side) {
            const float in = audio[2u * i + side];
            const float echo = gp100_extra_line_linear(&duck->line[side], duck->samples[side], LINE, duck->delay);
            duck->low[side] += low_pole * (echo - duck->low[side]);
            duck->high[side] += 0.01133f * (duck->low[side] - duck->high[side]); /* 80 Hz */
            const float wet = duck->low[side] - duck->high[side];
            gp100_extra_line_write(&duck->line[side], duck->samples[side], LINE, gp100_tank_guard(in + duck->feedback * wet));
            audio[2u * i + side] = duck->dry * in + duck->gain * wet;
        }
    }
    duck->level = level;
    duck->dry = dry;
    duck->gain = gain;
    duck->feedback = feedback;
    duck->low_pole = low_pole;
}

static const gp100_extra_parameter_t parameters[KNOBS] = {
    [MIX] = {"Mix", 0.0f, 100.0f, 40.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [TIME] = {"Time", 20.0f, 2000.0f, 400.0f, 0.0f, GP100_EXTRA_MS, 1u + SYNC, NULL},
    [FEEDBACK] = {"FdBk", 0.0f, 95.0f, 35.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [DEPTH] = {"Depth", 0.0f, 40.0f, 15.0f, 0.0f, GP100_EXTRA_DB, 0u, NULL},
    [THRESHOLD] = {"Thresh", -60.0f, -20.0f, -36.0f, 0.0f, GP100_EXTRA_DB, 0u, NULL},
    [RELEASE] = {"Release", 50.0f, 2000.0f, 350.0f, 10.0f, GP100_EXTRA_MS, 0u, NULL},
    [TONE] = {"Tone", 1000.0f, 12000.0f, 7000.0f, 250.0f, GP100_EXTRA_HZ, 0u, NULL},
    [TRAIL] = {"Trail", 0.0f, 1.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, NULL},
    [SYNC] = {"Sync", 0.0f, 1.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, NULL}
};

const gp100_extra_effect_t gp100_extra_duck_delay = {
    .id = UINT32_C(0x4f470251), .name = "Ducking Delay", .short_name = "Duck",
    .shelf = GP100_EXTRA_DELAY, .flags = GP100_EXTRA_HAS_LINES, .cost = 4u,
    .parameter_count = KNOBS, .parameters = parameters,
    .state_bytes = sizeof(duck_delay_t),
    .color = GP100_EXTRA_RGB(58, 92, 128),
    /* a loud note, then echoes that grow into the gap */
    .glyph = {0x6000, 0x6003, 0x6003, 0x6033, 0x6033, 0x6333, 0x6333, 0x7B33, 0x7FFF},
    .reset = reset, .process = process
};
