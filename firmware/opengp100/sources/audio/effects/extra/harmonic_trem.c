#include "audio/effects/extra/extra_effect.h"

#include <math.h>

#include "audio/dsp/lfo_internal.h"

/* The tremolo of the brown Fender amplifiers (1960-63): the lows and the highs swell in turn. Two first-order filters split the
 * signal, one below 0.21 x X-Over, one above X-Over, as in the amplifier (153 and 723 Hz): the gap between them scoops the middle,
 * which is part of the sound. Mode Both is a plain tremolo without the filters. */

enum { RATE, DEPTH, SHAPE, CROSS, MODE, LEVEL, SYNC, KNOBS };
enum { MODE_HARMONIC, MODE_BRIGHT, MODE_PLAIN };

#define STRIDE 16u /* samples between two values of the LFO; the gains run straight from one to the next */
#define LOW_CORNER 0.21f

typedef struct harmonic_trem {
    uint32_t phase;
    float low[2], high[2]; /* the one-pole low-passes at both corners, left and right */
    float low_gain, high_gain;
    float plain;  /* 1 = Both: the unfiltered signal; glides, so that the switch does not click */
    bool running; /* the gains start at their first values */
} harmonic_trem_t;

static void reset(void *state, const float *knobs)
{
    harmonic_trem_t *trem = state;
    (void)knobs;
    *trem = (harmonic_trem_t){0};
}

static void process(void *state, const float *knobs, float *audio, size_t frame_count, bool on)
{
    harmonic_trem_t *trem = state;
    const uint32_t step = gp100_lfo_increment(knobs[RATE] * (1.0f / 44100.0f)) * STRIDE;
    const float depth = knobs[DEPTH] * 0.01f;
    const float drive = 1.0f + knobs[SHAPE] * 0.05f; /* 0 = a sine, 100 = nearly a square; the peaks stay at 1 */
    const float level = 2.0f * powf(10.0f, knobs[LEVEL] * 0.05f);
    const float low_pole = 1.0f - expf(-6.2831853f / 44100.0f * LOW_CORNER * knobs[CROSS]);
    const float high_pole = 1.0f - expf(-6.2831853f / 44100.0f * knobs[CROSS]);
    const int mode = (int)knobs[MODE];

    (void)on;
    for (size_t start = 0u; start < frame_count; start += STRIDE) {
        const size_t frames = frame_count - start < STRIDE ? frame_count - start : STRIDE;
        const float sine = gp100_lfo_sine(trem->phase) * drive;
        const float wave = sine / sqrtf(1.0f + (1.0f - 1.0f / (drive * drive)) * sine * sine);
        const float low_target = level * (0.5f + 0.5f * depth * wave);
        const float high_target = mode == MODE_HARMONIC ? level * (0.5f - 0.5f * depth * wave)
                                  : mode == MODE_BRIGHT ? level * 0.5f : low_target;
        const float plain_target = mode == MODE_PLAIN ? 1.0f : 0.0f;
        if (!trem->running) {
            trem->low_gain = low_target;
            trem->high_gain = high_target;
            trem->plain = plain_target;
            trem->running = true;
        }
        trem->plain += 0.05f * (plain_target - trem->plain);
        const float plain = trem->plain;
        const float low_slope = (low_target - trem->low_gain) * (1.0f / STRIDE);
        const float high_slope = (high_target - trem->high_gain) * (1.0f / STRIDE);
        float low_gain = trem->low_gain, high_gain = trem->high_gain;

        for (size_t i = start; i < start + frames; ++i) {
            low_gain += low_slope;
            high_gain += high_slope;
            for (size_t side = 0u; side < 2u; ++side) {
                const float in = audio[2u * i + side];
                trem->low[side] += low_pole * (in - trem->low[side]);
                trem->high[side] += high_pole * (in - trem->high[side]);
                const float split = low_gain * trem->low[side] + high_gain * (in - trem->high[side]);
                audio[2u * i + side] = split + plain * (low_gain * in - split);
            }
        }
        trem->low_gain = low_gain;
        trem->high_gain = high_gain;
        trem->phase += step;
    }
}

static const char *const modes[] = {"Harm", "Low", "Both"};
static const gp100_extra_parameter_t parameters[KNOBS] = {
    [RATE] = {"Rate", 0.1f, 12.0f, 4.0f, 0.1f, GP100_EXTRA_HZ, 1u + SYNC, NULL},
    [DEPTH] = {"Depth", 0.0f, 100.0f, 70.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [SHAPE] = {"Shape", 0.0f, 100.0f, 0.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [CROSS] = {"X-Over", 200.0f, 1500.0f, 720.0f, 20.0f, GP100_EXTRA_HZ, 0u, NULL},
    [MODE] = {"Mode", 0.0f, 2.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, modes},
    [LEVEL] = {"Level", -12.0f, 12.0f, 2.0f, 0.0f, GP100_EXTRA_DB, 0u, NULL},
    [SYNC] = {"Sync", 0.0f, 1.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, NULL}
};

const gp100_extra_effect_t gp100_extra_harmonic_trem = {
    .id = UINT32_C(0x4f470220), .name = "Harmonic Trem", .short_name = "HTrem",
    .shelf = GP100_EXTRA_MODULATION, .cost = 3u,
    .parameter_count = KNOBS, .parameters = parameters,
    .state_bytes = sizeof(harmonic_trem_t),
    .color = GP100_EXTRA_RGB(190, 134, 82),
    .glyph = {0x0C18, 0x1224, 0x2142, 0x4081, 0x0000, 0x4081, 0x2142, 0x1224, 0x0C18},
    .reset = reset, .process = process
};
