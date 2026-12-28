#include "audio/effects/extra/extra_effect.h"

#include <math.h>
#include <string.h>

#include "audio/dsp/lfo_internal.h"
#include "audio/effects/extra/tank.h"

/* A reverb that opens like a flower, after the Bloom machine of the Strymon BigSky: a chain of all-passes swells up behind the note
 * and feeds a plate, with a feedback of its own round the chain. Eight all-passes in a row pass every pitch equally, but the energy
 * comes out as a hump whose middle lies at the sum of their lengths: that sum is Length. The note itself comes through 35 dB
 * down. Lengths and gains are ours. The room hears both sides of the input as one, the dry signal stays stereo. */

enum { MIX, LENGTH, FEEDBACK, DECAY, TONE, MODULATION, TRAIL, SYNC, KNOBS };

#define STAGES 8u
#define FULL_MS 409.8f /* the lengths below together */
#define RETURN 1500u   /* the feedback's own way, at the full length */
#define STAGE_GAIN 0.6f

static const uint16_t lengths[STAGES] = {1013, 1361, 1693, 2053, 2441, 2803, 3169, 3541};

typedef struct bloom {
    gp100_extra_line_t stage[STAGES], back;
    uint32_t turn;
    float swing[2];
    float length;      /* the knob the chain runs at: a new one starts once `open` has reached 0 */
    float open;
    float dry, wet, feedback, damping;
    gp100_tank_t tank;
    float samples[1013 + 1361 + 1693 + 2053 + 2441 + 2803 + 3169 + 3541 + STAGES * 32u]; /* the stages, one behind the other */
    float return_samples[RETURN + 64u];
} bloom_t;

static void reset(void *state, const float *knobs)
{
    bloom_t *bloom = state;
    memset(bloom, 0, offsetof(bloom_t, tank));
    gp100_tank_reset(&bloom->tank);
    bloom->length = knobs[LENGTH];
    bloom->open = 1.0f;
    bloom->dry = gp100_tank_dry(knobs[MIX]);
    bloom->wet = gp100_tank_wet(knobs[MIX]);
    bloom->feedback = knobs[FEEDBACK] * 0.01f;
    bloom->damping = gp100_tank_pole(knobs[TONE]);
}

static void process(void *state, const float *knobs, float *audio, size_t frame_count, bool on)
{
    bloom_t *bloom = state;
    const float share = 1.0f / (float)frame_count;

    (void)on;
    if (bloom->open <= 0.0f && bloom->length != knobs[LENGTH]) {
        for (size_t s = 0u; s < STAGES; ++s) {
            gp100_extra_line_reset(&bloom->stage[s]);
        }
        gp100_extra_line_reset(&bloom->back);
        bloom->length = knobs[LENGTH];
    }
    const float scale = bloom->length * (1.0f / FULL_MS);
    const float open = bloom->length == knobs[LENGTH] ? fminf(bloom->open + 0.125f, 1.0f) : fmaxf(bloom->open - 0.125f, 0.0f);
    const float dry = gp100_tank_follow(bloom->dry, gp100_tank_dry(knobs[MIX]));
    const float wet = gp100_tank_follow(bloom->wet, gp100_tank_wet(knobs[MIX]));
    const float feedback = gp100_tank_follow(bloom->feedback, knobs[FEEDBACK] * 0.01f);
    const float open_slope = (open - bloom->open) * share, feedback_slope = (feedback - bloom->feedback) * share;
    const float dry_slope = (dry - bloom->dry) * share, wet_slope = (wet - bloom->wet) * share;
    const uint32_t return_length = (uint32_t)(scale * (float)RETURN);
    float chain[64], out[2][64];

    bloom->damping = gp100_tank_follow(bloom->damping, gp100_tank_pole(knobs[TONE]));
    memset(chain, 0, sizeof(chain));
    gp100_tank_add(&bloom->back, bloom->return_samples, RETURN + 64u, return_length - (uint32_t)frame_count, 1.0f, chain,
                   frame_count);
    for (size_t i = 0u; i < frame_count; ++i) {
        const float in = 0.5f * (audio[2u * i] + audio[2u * i + 1u]);
        const float part = (float)(i + 1u);
        chain[i] = (bloom->open + open_slope * part) * in + (bloom->feedback + feedback_slope * part) * chain[i];
    }
    bloom->turn += gp100_lfo_increment(0.5f / 44100.0f) * (uint32_t)frame_count;
    float *samples = bloom->samples;
    for (size_t s = 0u; s < STAGES; ++s) {
        const uint32_t size = lengths[s] + 32u;
        const float length = floorf(scale * (float)lengths[s]);
        if (s == 2u || s == 5u) { /* 0.5 Hz, up to 24 samples */
            const size_t which = s == 2u ? 0u : 1u;
            const float swing = knobs[MODULATION] * 0.24f * gp100_lfo_sine(bloom->turn + (uint32_t)which * 0x40000000u);
            const float next = gp100_tank_follow(bloom->swing[which], swing);
            gp100_tank_allpass_moving(&bloom->stage[s], samples, size, length + bloom->swing[which], length + next, STAGE_GAIN,
                                      chain, frame_count);
            bloom->swing[which] = next;
        } else {
            gp100_tank_allpass(&bloom->stage[s], samples, size, (uint32_t)length, STAGE_GAIN, chain, frame_count);
        }
        samples += size;
    }
    gp100_tank_write(&bloom->back, bloom->return_samples, RETURN + 64u, chain, frame_count);
    for (size_t i = 0u; i < frame_count; ++i) {
        chain[i] *= bloom->open + open_slope * (float)(i + 1u);
    }
    gp100_tank_process(&bloom->tank, chain, out[0], out[1], frame_count, knobs[DECAY] * 0.001f, bloom->damping,
                       knobs[MODULATION] * 0.2f);
    for (size_t i = 0u; i < frame_count; ++i) {
        bloom->dry += dry_slope;
        bloom->wet += wet_slope;
        audio[2u * i] = bloom->dry * audio[2u * i] + bloom->wet * out[0][i];
        audio[2u * i + 1u] = bloom->dry * audio[2u * i + 1u] + bloom->wet * out[1][i];
    }
    bloom->open = open;
    bloom->dry = dry;
    bloom->wet = wet;
    bloom->feedback = feedback;
}

static const gp100_extra_parameter_t parameters[KNOBS] = {
    [MIX] = {"Mix", 0.0f, 100.0f, 35.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [LENGTH] = {"Length", 100.0f, 400.0f, 290.0f, 5.0f, GP100_EXTRA_MS, 1u + SYNC, NULL},
    [FEEDBACK] = {"FdBk", 0.0f, 75.0f, 30.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [DECAY] = {"Decay", 500.0f, 15000.0f, 3500.0f, 100.0f, GP100_EXTRA_MS, 0u, NULL},
    [TONE] = {"Tone", 1000.0f, 12000.0f, 5000.0f, 250.0f, GP100_EXTRA_HZ, 0u, NULL},
    [MODULATION] = {"Mod", 0.0f, 100.0f, 30.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [TRAIL] = {"Trail", 0.0f, 1.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, NULL},
    [SYNC] = {"Sync", 0.0f, 1.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, NULL}
};

const gp100_extra_effect_t gp100_extra_bloom = {
    .id = UINT32_C(0x4f470263), .name = "Bloom Reverb", .short_name = "Bloom",
    .shelf = GP100_EXTRA_REVERB, .flags = GP100_EXTRA_HAS_LINES, .cost = 11u,
    .parameter_count = KNOBS, .parameters = parameters,
    .state_bytes = sizeof(bloom_t),
    .color = GP100_EXTRA_RGB(196, 84, 128),
    /* a flower */
    .glyph = {0x0360, 0x06B0, 0x0490, 0x3BEE, 0x2492, 0x3BEE, 0x0490, 0x06B0, 0x0360},
    .reset = reset, .process = process
};
