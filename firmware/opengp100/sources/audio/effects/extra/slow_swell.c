#include "audio/effects/extra/extra_effect.h"

#include <math.h>

#include "audio/dsp/knob_follow_internal.h"

/* Takes the attack off every note and lets it swell in, like a hand on the volume knob: after the Boss SG-1 Slow Gear. There a
 * detector lets the volume rise at the speed of its Attack knob and shuts it again within some 22 ms once the strings are quiet;
 * so it does here. The original needs that gap between two notes. Retrig, ours, starts a new swell at every new pick, also into a
 * note that still rings. Both sides swell together. */

enum { SENS, RISE, CURVE, RETRIG, LEVEL, KNOBS };

#define STRIDE 8u
#define PER_SECOND ((float)STRIDE / 44100.0f)
#define CLOSE_FALL (PER_SECOND / 0.022f)  /* the volume's way down when the gate shuts ... */
#define PICK_FALL (PER_SECOND / 0.0015f)  /* ... and before the swell of a new pick */
#define DEAF_STEPS 441u                   /* 80 ms after a start in which a new pick is not looked for */
#define NEW_PICK 2.0f                     /* the fast envelope over the slow one */
#define HIGH_PASS 0.0212f                 /* 150 Hz: a thumb on the strings does not open the gate */

typedef struct slow_swell {
    float low[2];
    float detector, average;
    float progress;  /* of the swell, 0 to 1 */
    float remainder; /* what is left of the volume before the swell began */
    float gain, level;
    float curve;
    uint16_t deaf;
    bool open;
} slow_swell_t;

static void reset(void *state, const float *knobs)
{
    slow_swell_t *swell = state;

    *swell = (slow_swell_t){.level = powf(10.0f, knobs[LEVEL] * 0.05f), .curve = knobs[CURVE] * 0.01f};
}

static float volume(const slow_swell_t *swell, float curve)
{
    const float p = swell->progress;

    /* 0 = a straight line, 50 = its square, 100 = its cube */
    return swell->remainder + (curve < 0.5f ? p * (1.0f + 2.0f * curve * (p - 1.0f))
                                            : p * p * (1.0f + (2.0f * curve - 1.0f) * (p - 1.0f)));
}

static void process(void *state, const float *knobs, float *audio, size_t frame_count, bool on)
{
    slow_swell_t *swell = state;
    const float open_at = powf(10.0f, -1.0f - 0.0225f * knobs[SENS]); /* -20 to -65 dB */
    const float rise = PER_SECOND * 1000.0f / knobs[RISE];
    const float level = powf(10.0f, knobs[LEVEL] * 0.05f);

    (void)on;
    for (size_t start = 0u; start < frame_count; start += STRIDE) {
        const size_t frames = frame_count - start < STRIDE ? frame_count - start : STRIDE;
        float *run = &audio[2u * start];
        float gain, step;

        swell->curve = gp100_knob_follow(swell->curve, knobs[CURVE] * 0.01f);
        const float curve = swell->curve;

        for (size_t i = 0u; i < frames; ++i) {
            float size[2], peak;
            for (size_t side = 0u; side < 2u; ++side) {
                const float in = run[2u * i + side];
                swell->low[side] += HIGH_PASS * (in - swell->low[side]);
                size[side] = fabsf(in - swell->low[side]);
            }
            peak = fmaxf(size[0], size[1]);
            swell->detector += (peak - swell->detector) * (peak > swell->detector ? 0.0224f : 0.00076f); /* 1 and 30 ms */
        }
        swell->average += (swell->detector - swell->average) * (PER_SECOND / 0.08f);
        if (swell->deaf != 0u) {
            --swell->deaf;
        }
        if (swell->open && swell->detector < 0.5f * open_at) {
            swell->open = false;
            swell->remainder = volume(swell, curve);
            swell->progress = 0.0f;
        } else if ((!swell->open && swell->detector > open_at) ||
                   (knobs[RETRIG] >= 0.5f && swell->open && swell->deaf == 0u && swell->detector > open_at &&
                    swell->detector > NEW_PICK * swell->average)) {
            swell->remainder = volume(swell, curve);
            swell->progress = 0.0f;
            swell->open = true;
            swell->deaf = DEAF_STEPS;
        }
        swell->remainder -= swell->remainder * (swell->open ? PICK_FALL : CLOSE_FALL);
        if (swell->open) {
            swell->progress = fminf(swell->progress + rise, 1.0f);
        }
        swell->level = gp100_knob_follow(swell->level, level);
        gain = swell->gain;
        step = (volume(swell, curve) * swell->level - gain) / (float)frames;
        for (size_t i = 0u; i < frames; ++i) {
            gain += step;
            run[2u * i] *= gain;
            run[2u * i + 1u] *= gain;
        }
        swell->gain = gain;
    }
}

static const gp100_extra_parameter_t parameters[KNOBS] = {
    [SENS] = {"Sens", 0.0f, 100.0f, 60.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [RISE] = {"Rise", 20.0f, 2000.0f, 300.0f, 10.0f, GP100_EXTRA_MS, 0u, NULL},
    [CURVE] = {"Curve", 0.0f, 100.0f, 40.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [RETRIG] = {"Retrig", 0.0f, 1.0f, 1.0f, 0.0f, GP100_EXTRA_LIST, 0u, NULL},
    [LEVEL] = {"Level", -12.0f, 12.0f, 3.0f, 0.0f, GP100_EXTRA_DB, 0u, NULL}
};

const gp100_extra_effect_t gp100_extra_slow_swell = {
    .id = UINT32_C(0x4f470233), .name = "Slow Swell", .short_name = "Swell",
    .shelf = GP100_EXTRA_DYNAMICS, .cost = 3u,
    .parameter_count = KNOBS, .parameters = parameters,
    .state_bytes = sizeof(slow_swell_t),
    .color = GP100_EXTRA_RGB(120, 176, 150),
    .glyph = {0x0003, 0x000F, 0x003C, 0x00F0, 0x03C0, 0x03C0, 0x00F0, 0x003C, 0x000F},
    .reset = reset, .process = process
};
