#include "audio/effects/extra/extra_effect.h"

#include <math.h>

#include "audio/dsp/knob_follow_internal.h"
#include "audio/dsp/lfo_internal.h"

/* A phaser after the EHX Small Stone: four equal all-pass stages and the Color switch, which moves the sweep down and turns the
 * feedback up. The two notches lie at 0.414 and 2.414 x the corner of the stages. The corners swept (300 Hz - 6 kHz, with
 * Color 40 Hz - 2.5 kHz) are those of a published software model of the pedal, not a measurement; how far Feedbk goes and the
 * high-pass in the loop are ours. The loop has no extra sample of delay, so the notches stay where the stages put them. */

enum { RATE, DEPTH, FEEDBACK, COLOR, STEREO, LEVEL, SYNC, KNOBS };

#define STRIDE GP100_KNOB_STRIDE
#define LOOP_HIGH_PASS 0.02115f /* 1 - exp(-2 pi 150 Hz / 44.1 kHz) */

typedef struct small_phase {
    uint32_t phase;
    float low, octaves, feedback, level, spread; /* the knobs on their way; the sweep in octaves above 1 Hz */
    float pole[2];                               /* the all-pass coefficient, left and right */
    float stage[2][4];
    float loop_low[2];
} small_phase_t;

typedef struct targets {
    float low, octaves, feedback, level, spread;
} targets_t;

static targets_t targets_of(const float *knobs)
{
    const bool color = knobs[COLOR] >= 0.5f;
    const float octaves = color ? 5.965784f : 4.321928f; /* log2(2500 / 40), log2(6000 / 300) */
    const float depth = knobs[DEPTH] * 0.01f;
    return (targets_t){
        .low = (color ? 5.321928f : 8.228819f) + 0.5f * (1.0f - depth) * octaves,
        .octaves = depth * octaves,
        .feedback = knobs[FEEDBACK] * (color ? 0.007f : 0.0009f),
        .level = 0.5f * powf(10.0f, knobs[LEVEL] * 0.05f),
        .spread = knobs[STEREO] * (1.0f / 360.0f)
    };
}

/* 2^x for 0 <= x < 30, within 0.02 %. */
static float power_of_two(float x)
{
    const uint32_t whole = (uint32_t)x;
    const float t = x - (float)whole;
    const float part = 1.0f + t * (0.6931472f + t * (0.2402265f + t * (0.0555041f + t * (0.0096181f + t * 0.0015041f))));
    return part * (float)(1u << whole);
}

/* The all-pass coefficient for a corner given in octaves above 1 Hz. */
static float pole_at(float octaves)
{
    const float x = power_of_two(octaves) * (3.1415927f / 44100.0f);
    const float x2 = x * x;
    const float t = x * (1.0f + x2 * (0.3333333f + x2 * (0.1333333f + x2 * 0.0539683f)));
    return (t - 1.0f) / (t + 1.0f);
}

static float sweep(const small_phase_t *phaser, uint32_t phase)
{
    const float triangle = gp100_lfo_triangle(phase);
    const float wave = 0.85f * triangle + 0.15f * gp100_lfo_sine(phase); /* a triangle with softened tips */
    return pole_at(phaser->low + phaser->octaves * (0.5f + 0.5f * wave));
}

static void reset(void *state, const float *knobs)
{
    small_phase_t *phaser = state;
    const targets_t to = targets_of(knobs);
    *phaser = (small_phase_t){.low = to.low, .octaves = to.octaves, .feedback = to.feedback, .level = to.level,
                              .spread = to.spread};
    phaser->pole[0] = sweep(phaser, 0u);
    phaser->pole[1] = sweep(phaser, (uint32_t)(to.spread * 4294967296.0f));
}

/* As gp100_knob_follow, but 7 ms instead of 1.5: a jump of a level or the feedback on a low note clicked. */
static float follow(float now, float target)
{
    const float next = now + (target - now) * 0.025f;
    return next == now || fabsf(target - next) <= 1e-4f * fabsf(target) + 1e-6f ? target : next;
}

static void process(void *state, const float *knobs, float *audio, size_t frame_count, bool on)
{
    small_phase_t *phaser = state;
    const uint32_t step = gp100_lfo_increment(knobs[RATE] * (1.0f / 44100.0f));
    const targets_t to = targets_of(knobs);

    (void)on;
    for (size_t start = 0u; start < frame_count; start += STRIDE) {
        const size_t frames = frame_count - start < STRIDE ? frame_count - start : STRIDE;
        const float per_frame = 1.0f / (float)frames;
        const float level_from = phaser->level, feedback_from = phaser->feedback;
        phaser->low = follow(phaser->low, to.low);
        phaser->octaves = follow(phaser->octaves, to.octaves);
        phaser->feedback = follow(phaser->feedback, to.feedback);
        phaser->level = follow(phaser->level, to.level);
        phaser->spread = follow(phaser->spread, to.spread);
        phaser->phase += step * (uint32_t)frames;
        const float level_slope = (phaser->level - level_from) * per_frame;
        const float loop_slope = (phaser->feedback - feedback_from) * (1.0f - LOOP_HIGH_PASS) * per_frame;

        for (size_t side = 0u; side < 2u; ++side) {
            const uint32_t phase = phaser->phase + (side != 0u ? (uint32_t)(phaser->spread * 4294967296.0f) : 0u);
            const float slope = (sweep(phaser, phase) - phaser->pole[side]) * per_frame;
            float level = level_from;
            float loop = feedback_from * (1.0f - LOOP_HIGH_PASS);
            float c = phaser->pole[side], low = phaser->loop_low[side];
            float s0 = phaser->stage[side][0], s1 = phaser->stage[side][1];
            float s2 = phaser->stage[side][2], s3 = phaser->stage[side][3];

            for (size_t i = start; i < start + frames; ++i) {
                const float in = audio[2u * i + side];
                c += slope;
                level += level_slope;
                loop += loop_slope;
                /* The output of the four stages is c^4 x their input + what their states hold: solved for the loop. */
                const float c2 = c * c;
                const float held = ((c * s0 + s1) * c + s2) * c + s3;
                const float gain = c2 * c2;
                const float out = (gain * (in - loop * low) + held) / (1.0f - loop * gain);
                const float x0 = in + loop * (out - low);
                const float x1 = c * x0 + s0;
                const float x2 = c * x1 + s1;
                const float x3 = c * x2 + s2;
                const float x4 = c * x3 + s3;
                s0 = x0 - c * x1;
                s1 = x1 - c * x2;
                s2 = x2 - c * x3;
                s3 = x3 - c * x4;
                low += LOOP_HIGH_PASS * (x4 - low);
                audio[2u * i + side] = level * (in + x4);
            }
            phaser->pole[side] = c;
            phaser->loop_low[side] = low;
            phaser->stage[side][0] = s0;
            phaser->stage[side][1] = s1;
            phaser->stage[side][2] = s2;
            phaser->stage[side][3] = s3;
        }
    }
}

static const gp100_extra_parameter_t parameters[KNOBS] = {
    [RATE] = {"Rate", 0.05f, 8.0f, 0.4f, 0.05f, GP100_EXTRA_HZ, 1u + SYNC, NULL},
    [DEPTH] = {"Depth", 0.0f, 100.0f, 100.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [FEEDBACK] = {"Feedbk", 0.0f, 100.0f, 70.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [COLOR] = {"Color", 0.0f, 1.0f, 1.0f, 0.0f, GP100_EXTRA_LIST, 0u, NULL},
    [STEREO] = {"Stereo", 0.0f, 180.0f, 0.0f, 5.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [LEVEL] = {"Level", -12.0f, 12.0f, 1.0f, 0.0f, GP100_EXTRA_DB, 0u, NULL},
    [SYNC] = {"Sync", 0.0f, 1.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, NULL}
};

const gp100_extra_effect_t gp100_extra_small_phase = {
    .id = UINT32_C(0x4f470222), .name = "EHX Small Stone", .short_name = "SmStn",
    .shelf = GP100_EXTRA_MODULATION, .cost = 4u,
    .parameter_count = KNOBS, .parameters = parameters,
    .state_bytes = sizeof(small_phase_t),
    .color = GP100_EXTRA_RGB(232, 116, 44),
    .glyph = {0x0000, 0x07F0, 0x1C1C, 0x3006, 0x6003, 0x3006, 0x1C1C, 0x07F0, 0x0000},
    .reset = reset, .process = process
};
