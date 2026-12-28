#include "audio/effects/extra/extra_effect.h"

#include <math.h>

#include "audio/dsp/lfo_internal.h"
#include "audio/effects/extra/extra_line.h"

/* The Roland SDD-320 Dimension D and its pedal, the Boss DC-2: four fixed modes, two delays moved by one slow triangle, one
 * against the other, so what one side goes sharp the other goes flat and the chorus widens without a wobble. Delays,
 * swings and speeds of the modes are those of a published write-up of the circuit; each side hears its own delay, its own dry
 * signal and the other side's. The other side's delay, inverted and without its lows (Width), is our addition. */

enum { MODE, WIDTH, TONE, MIX, LEVEL, KNOBS };

#define LINE_SIZE 1024u
#define STRIDE 16u
#define KNOB_FOLLOW 0.05f /* of the way per STRIDE: 7 ms; at 0.2 the corners of the line clicked */
#define WET_GAIN 0.8f
#define HIGH_PASS 0.0113f  /* 80 Hz before the lines */
#define WIDTH_PASS 0.0418f /* 300 Hz for what crosses over */
#define GLIDE 0.0072f      /* per STRIDE: 50 ms, a new mode bends the pitch by a few cents instead of clicking */

typedef struct dimension {
    float samples[2][LINE_SIZE];
    gp100_extra_line_t line[2];
    uint32_t phase;
    float centre, swing;       /* samples */
    float delay[2];
    float own, other, wet, cross; /* the four gains on their way */
    float pole;
    float low[2], tone[2][2], cross_low[2];
} dimension_t;

/* Samples, samples, Hz and the gain of the side's own dry signal. */
static const struct { float centre, swing, rate, own; } modes[4] = {
    {441.0f, 88.2f, 0.25f, 1.0f},
    {330.75f, 110.25f, 0.25f, 1.0f},
    {330.75f, 66.15f, 0.5f, 1.0f},
    {330.75f, 66.15f, 0.5f, 0.3162f}
};

typedef struct gains {
    float own, other, wet, cross, pole;
} gains_t;

static gains_t gains_of(const float *knobs)
{
    const float level = 0.75f * powf(10.0f, knobs[LEVEL] * 0.05f);
    const float mix = knobs[MIX] * 0.01f;
    const float dry = level * (mix <= 0.5f ? 1.0f : 2.0f - 2.0f * mix); /* both full in the middle */
    const float wet = level * WET_GAIN * (mix >= 0.5f ? 1.0f : 2.0f * mix);
    const float own = modes[(int)knobs[MODE]].own;
    /* Both dry signals on each side: together as loud as one, so a mono guitar keeps its level. */
    return (gains_t){.own = 0.7f * own * dry, .other = 0.3f * dry, .wet = wet, .cross = -0.007f * knobs[WIDTH] * wet,
                     .pole = 1.0f - expf(-6.2831853f * 1.4f / 44100.0f * knobs[TONE])};
}

static void reset(void *state, const float *knobs)
{
    dimension_t *chorus = state;
    const gains_t to = gains_of(knobs);
    const int mode = (int)knobs[MODE];
    for (size_t side = 0u; side < 2u; ++side) {
        gp100_extra_line_reset(&chorus->line[side]);
        chorus->low[side] = 0.0f;
        chorus->tone[side][0] = 0.0f;
        chorus->tone[side][1] = 0.0f;
        chorus->cross_low[side] = 0.0f;
        chorus->delay[side] = modes[mode].centre;
    }
    chorus->phase = 0u;
    chorus->centre = modes[mode].centre;
    chorus->swing = modes[mode].swing;
    chorus->own = to.own;
    chorus->other = to.other;
    chorus->wet = to.wet;
    chorus->cross = to.cross;
    chorus->pole = to.pole;
}

static void process(void *state, const float *knobs, float *audio, size_t frame_count, bool on)
{
    dimension_t *chorus = state;
    const gains_t to = gains_of(knobs);
    const int mode = (int)knobs[MODE];
    const uint32_t step = gp100_lfo_increment(modes[mode].rate * (1.0f / 44100.0f));

    (void)on;
    for (size_t start = 0u; start < frame_count; start += STRIDE) {
        const size_t frames = frame_count - start < STRIDE ? frame_count - start : STRIDE;
        const float per_frame = 1.0f / (float)frames;
        chorus->phase += step * (uint32_t)frames;
        chorus->centre += GLIDE * (modes[mode].centre - chorus->centre);
        chorus->swing += GLIDE * (modes[mode].swing - chorus->swing);
        chorus->pole += KNOB_FOLLOW * (to.pole - chorus->pole);

        const float move = chorus->swing * gp100_lfo_triangle(chorus->phase);
        const float slope[2] = {(chorus->centre + move - chorus->delay[0]) * per_frame,
                                (chorus->centre - move - chorus->delay[1]) * per_frame};
        /* The gains go in a straight line through each stride. */
        const float own_slope = KNOB_FOLLOW * (to.own - chorus->own) * per_frame;
        const float other_slope = KNOB_FOLLOW * (to.other - chorus->other) * per_frame;
        const float wet_slope = KNOB_FOLLOW * (to.wet - chorus->wet) * per_frame;
        const float cross_slope = KNOB_FOLLOW * (to.cross - chorus->cross) * per_frame;
        const float pole = chorus->pole;

        for (size_t i = start; i < start + frames; ++i) {
            const float in[2] = {audio[2u * i], audio[2u * i + 1u]};
            float wet[2], crossed[2];
            chorus->own += own_slope;
            chorus->other += other_slope;
            chorus->wet += wet_slope;
            chorus->cross += cross_slope;
            for (size_t side = 0u; side < 2u; ++side) {
                chorus->low[side] += HIGH_PASS * (in[side] - chorus->low[side]);
                gp100_extra_line_write(&chorus->line[side], chorus->samples[side], LINE_SIZE, in[side] - chorus->low[side]);
                chorus->delay[side] += slope[side];
                const float late = gp100_extra_line_cubic(&chorus->line[side], chorus->samples[side], LINE_SIZE,
                                                          chorus->delay[side]);
                chorus->tone[side][0] += pole * (late - chorus->tone[side][0]);
                chorus->tone[side][1] += pole * (chorus->tone[side][0] - chorus->tone[side][1]);
                wet[side] = chorus->tone[side][1];
                chorus->cross_low[side] += WIDTH_PASS * (wet[side] - chorus->cross_low[side]);
                crossed[side] = wet[side] - chorus->cross_low[side];
            }
            audio[2u * i] = chorus->own * in[0] + chorus->other * in[1] + chorus->wet * wet[0] + chorus->cross * crossed[1];
            audio[2u * i + 1u] = chorus->own * in[1] + chorus->other * in[0] + chorus->wet * wet[1] + chorus->cross * crossed[0];
        }
    }
}

static const gp100_extra_parameter_t parameters[KNOBS] = {
    [MODE] = {"Mode", 0.0f, 3.0f, 1.0f, 0.0f, GP100_EXTRA_LIST, 0u, (const char *const[]){"1", "2", "3", "4"}},
    [WIDTH] = {"Width", 0.0f, 100.0f, 50.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [TONE] = {"Tone", 3000.0f, 12000.0f, 7000.0f, 500.0f, GP100_EXTRA_HZ, 0u, NULL},
    [MIX] = {"Mix", 0.0f, 100.0f, 50.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [LEVEL] = {"Level", -12.0f, 12.0f, 0.0f, 0.0f, GP100_EXTRA_DB, 0u, NULL}
};

const gp100_extra_effect_t gp100_extra_dimension = {
    .id = UINT32_C(0x4f470224), .name = "Roland Dimension D", .short_name = "DimD",
    .shelf = GP100_EXTRA_MODULATION, .flags = GP100_EXTRA_HAS_LINES, .cost = 5u,
    .parameter_count = KNOBS, .parameters = parameters,
    .state_bytes = sizeof(dimension_t),
    .color = GP100_EXTRA_RGB(150, 160, 196),
    .glyph = {0x0000, 0x3FFE, 0x2002, 0x2DDA, 0x2DDA, 0x2002, 0x3FFE, 0x0000, 0x0000},
    .reset = reset, .process = process
};
