#include "audio/effects/extra/extra_effect.h"

#include <math.h>

#include "audio/dsp/lfo_internal.h"
#include "audio/effects/extra/extra_line.h"

/* The ensemble of the string machines (Solina, Roland RS-202): three delays, each moved by a slow and a fast sine, a third of a
 * cycle apart, so that together they never bend the pitch. The speeds (0.66 and 6.25 Hz, kept in that proportion) and the three
 * phases are those of the RS-202; no source gave the delay and the depths, so they are estimates: at full Depth the slow
 * sine bends the pitch by 12 cents. Left hears the first and the middle delay, right the third and the middle one. */

enum { RATE, DEPTH, SHIMMER, TONE, MIX, LEVEL, SYNC, KNOBS };

#define LINE_SIZE 512u
#define STRIDE 16u
#define KNOB_FOLLOW 0.05f /* of the way per STRIDE: 7 ms; at 0.2 the corners of the line clicked */
#define CENTRE 220.5f     /* 5 ms */
#define SLOW_SWING 73.5f  /* 1.67 ms at Depth 100 */
#define FAST_SWING 11.5f  /* 0.26 ms at Shimmer 100 */
#define FAST_RATIO 9.47f
#define THIRD 1431655765u /* a third of a cycle */
#define MIDDLE 0.7f

typedef struct ensemble {
    float samples[2][LINE_SIZE];
    gp100_extra_line_t line[2];
    uint32_t slow, fast;
    float depth, shimmer, dry, wet, pole; /* on their way */
    float delay[3];
    float tone[2][2];
} ensemble_t;

typedef struct targets {
    float depth, shimmer, dry, wet, pole;
} targets_t;

static targets_t targets_of(const float *knobs)
{
    const float level = powf(10.0f, knobs[LEVEL] * 0.05f);
    const float mix = knobs[MIX] * 0.01f;
    return (targets_t){
        .depth = knobs[DEPTH] * (0.01f * SLOW_SWING),
        .shimmer = knobs[SHIMMER] * (0.01f * FAST_SWING),
        .dry = level * sqrtf(1.0f - mix),
        .wet = level * sqrtf(mix) * 0.85f, /* two delays, not in step */
        .pole = 1.0f - expf(-6.2831853f * 1.4f / 44100.0f * knobs[TONE])
    };
}

static float delay_of(const ensemble_t *chorus, size_t voice)
{
    const uint32_t offset = (uint32_t)voice * THIRD;
    return CENTRE + chorus->depth * gp100_lfo_sine(chorus->slow + offset) +
           chorus->shimmer * gp100_lfo_sine(chorus->fast + offset);
}

static void reset(void *state, const float *knobs)
{
    ensemble_t *chorus = state;
    const targets_t to = targets_of(knobs);
    chorus->slow = 0u;
    chorus->fast = 0u;
    chorus->depth = to.depth;
    chorus->shimmer = to.shimmer;
    chorus->dry = to.dry;
    chorus->wet = to.wet;
    chorus->pole = to.pole;
    for (size_t side = 0u; side < 2u; ++side) {
        gp100_extra_line_reset(&chorus->line[side]);
        chorus->tone[side][0] = 0.0f;
        chorus->tone[side][1] = 0.0f;
    }
    for (size_t voice = 0u; voice < 3u; ++voice) {
        chorus->delay[voice] = delay_of(chorus, voice);
    }
}

static void process(void *state, const float *knobs, float *audio, size_t frame_count, bool on)
{
    ensemble_t *chorus = state;
    const targets_t to = targets_of(knobs);
    const uint32_t slow_step = gp100_lfo_increment(knobs[RATE] * (1.0f / 44100.0f));
    const uint32_t fast_step = gp100_lfo_increment(knobs[RATE] * (FAST_RATIO / 44100.0f));

    (void)on;
    for (size_t start = 0u; start < frame_count; start += STRIDE) {
        const size_t frames = frame_count - start < STRIDE ? frame_count - start : STRIDE;
        const float per_frame = 1.0f / (float)frames;
        float slope[3];
        chorus->slow += slow_step * (uint32_t)frames;
        chorus->fast += fast_step * (uint32_t)frames;
        chorus->depth += 0.02f * (to.depth - chorus->depth);
        chorus->shimmer += 0.02f * (to.shimmer - chorus->shimmer);
        chorus->pole += KNOB_FOLLOW * (to.pole - chorus->pole);
        for (size_t voice = 0u; voice < 3u; ++voice) {
            slope[voice] = (delay_of(chorus, voice) - chorus->delay[voice]) * per_frame;
        }
        const float dry_slope = KNOB_FOLLOW * (to.dry - chorus->dry) * per_frame;
        const float wet_slope = KNOB_FOLLOW * (to.wet - chorus->wet) * per_frame;
        const float pole = chorus->pole;
        const float dry_from = chorus->dry, wet_from = chorus->wet;

        for (size_t side = 0u; side < 2u; ++side) {
            const size_t outer = side == 0u ? 0u : 2u;
            float far = chorus->delay[outer], middle = chorus->delay[1];
            float dry = dry_from, wet = wet_from;
            float first = chorus->tone[side][0], second = chorus->tone[side][1];
            for (size_t i = start; i < start + frames; ++i) {
                const float in = audio[2u * i + side];
                gp100_extra_line_write(&chorus->line[side], chorus->samples[side], LINE_SIZE, in);
                far += slope[outer];
                middle += slope[1];
                dry += dry_slope;
                wet += wet_slope;
                const float late = gp100_extra_line_cubic(&chorus->line[side], chorus->samples[side], LINE_SIZE, far) +
                    MIDDLE * gp100_extra_line_cubic(&chorus->line[side], chorus->samples[side], LINE_SIZE, middle);
                first += pole * (late - first);
                second += pole * (first - second);
                audio[2u * i + side] = dry * in + wet * second;
            }
            chorus->tone[side][0] = first;
            chorus->tone[side][1] = second;
            chorus->delay[outer] = far;
            chorus->dry = dry;
            chorus->wet = wet;
        }
        chorus->delay[1] += slope[1] * (float)frames;
    }
}

static const gp100_extra_parameter_t parameters[KNOBS] = {
    [RATE] = {"Rate", 0.2f, 2.0f, 0.66f, 0.02f, GP100_EXTRA_HZ, 1u + SYNC, NULL},
    [DEPTH] = {"Depth", 0.0f, 100.0f, 60.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [SHIMMER] = {"Shimmer", 0.0f, 100.0f, 50.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [TONE] = {"Tone", 3000.0f, 12000.0f, 7000.0f, 500.0f, GP100_EXTRA_HZ, 0u, NULL},
    [MIX] = {"Mix", 0.0f, 100.0f, 60.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [LEVEL] = {"Level", -12.0f, 12.0f, 0.0f, 0.0f, GP100_EXTRA_DB, 0u, NULL},
    [SYNC] = {"Sync", 0.0f, 1.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, NULL}
};

const gp100_extra_effect_t gp100_extra_ensemble = {
    .id = UINT32_C(0x4f470225), .name = "String Ensemble", .short_name = "Ensmb",
    .shelf = GP100_EXTRA_MODULATION, .flags = GP100_EXTRA_HAS_LINES, .cost = 6u,
    .parameter_count = KNOBS, .parameters = parameters,
    .state_bytes = sizeof(ensemble_t),
    .color = GP100_EXTRA_RGB(156, 92, 52),
    .glyph = {0x1800, 0x2403, 0x4204, 0x1988, 0x2453, 0x4224, 0x1988, 0x2450, 0x4220},
    .reset = reset, .process = process
};
