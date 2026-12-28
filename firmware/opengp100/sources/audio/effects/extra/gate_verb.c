#include "audio/effects/extra/extra_effect.h"

#include <math.h>
#include <string.h>

#include "audio/effects/extra/tank.h"

/* The reverbs that do not decay as a room does: the gate of the AMS RMX16's NonLin programs (it holds, then dies at once), its Reverse
 * (it builds up, then stops) and a swoosh in between. Nothing here runs in a circle: four short all-passes smear the input and
 * 28 taps along one line play it back with the gains of the chosen shape. The taps and the curves are our own. The room hears both
 * sides of the input as one, as the RMX16 does; the dry signal stays stereo. A tap that both sides play with the same sign and one
 * they play with opposite signs cost one read each, so 28 taps make two different sides. */

enum { MIX, SHAPE, LENGTH, PRE_DELAY, DIFFUSION, TONE, TRAIL, SYNC, KNOBS };
enum { GATE, REVERSE, SWOOSH };

#define TAPS 28u
#define LINE 31232u /* 500 ms, 200 ms before it, and a block */
#define PIECE 32u   /* the shortest all-pass is 37 samples long */

static const uint8_t place[TAPS] = { /* of 256: where in its 28th of the length a tap lies; a search for an even level and tone */
    132, 106, 88, 202, 54, 87, 170, 98, 143, 113, 57, 142, 87, 73, 142, 92, 102, 170, 158, 61, 88, 231, 138, 231, 217, 133, 150, 63
};
#define MINUS UINT32_C(0x0F1896AC)
#define OPPOSITE UINT32_C(0x06EA568A)

typedef struct taps {
    float shape, length, pre_delay; /* the knobs these were made for */
    uint16_t at[TAPS];
    float gain[TAPS];
} taps_t;

typedef struct gate_verb {
    gp100_extra_line_t line, smear[4];
    taps_t taps;
    float low[2], tone;
    float dry, wet, diffusion;
    float smear_1[37], smear_2[89], smear_3[151], smear_4[241];
    float samples[LINE]; /* one write and 28 reads a sample, each a run of 64 in order */
} gate_verb_t;

static bool made_for(const taps_t *taps, const float *knobs)
{
    return taps->shape == knobs[SHAPE] && taps->length == knobs[LENGTH] && taps->pre_delay == knobs[PRE_DELAY];
}

static void make(taps_t *taps, const float *knobs)
{
    const int shape = (int)(knobs[SHAPE] + 0.5f);
    float energy = 0.0f;
    taps->shape = knobs[SHAPE];
    taps->length = knobs[LENGTH];
    taps->pre_delay = knobs[PRE_DELAY];
    for (uint32_t i = 0u; i < TAPS; ++i) {
        const float u = ((float)i + (float)place[i] * (1.0f / 256.0f)) * (1.0f / TAPS);
        const float db = shape == GATE ? -3.0f * u
                       : shape == REVERSE ? 30.0f * (u - 1.0f)
                       : u < 0.6f ? 40.0f * (u - 0.6f) : 30.0f * (0.6f - u);
        taps->at[i] = (uint16_t)((knobs[PRE_DELAY] + u * knobs[LENGTH]) * 44.1f);
        taps->gain[i] = powf(10.0f, db * 0.05f);
        energy += taps->gain[i] * taps->gain[i];
    }
    const float level = 1.0f / sqrtf(energy);
    for (uint32_t i = 0u; i < TAPS; ++i) {
        taps->gain[i] *= (MINUS >> i) & 1u ? -level : level;
    }
}

static void reset(void *state, const float *knobs)
{
    gate_verb_t *verb = state;
    memset(verb, 0, offsetof(gate_verb_t, smear_1));
    make(&verb->taps, knobs);
    verb->dry = gp100_tank_dry(knobs[MIX]);
    verb->wet = gp100_tank_wet(knobs[MIX]);
    verb->diffusion = 0.4f + 0.003f * knobs[DIFFUSION];
    verb->tone = gp100_tank_pole(knobs[TONE]);
}

/* wet[0]: what both sides share, wet[1]: what they play with opposite signs. */
static void play(const gate_verb_t *verb, float wet[2][64], size_t frames)
{
    memset(wet, 0, 2u * 64u * sizeof(float));
    for (uint32_t i = 0u; i < TAPS; ++i) {
        gp100_tank_add(&verb->line, verb->samples, LINE, verb->taps.at[i], verb->taps.gain[i], wet[(OPPOSITE >> i) & 1u], frames);
    }
}

static void process(void *state, const float *knobs, float *audio, size_t frame_count, bool on)
{
    gate_verb_t *verb = state;
    const float share = 1.0f / (float)frame_count;
    const float dry = gp100_tank_follow(verb->dry, gp100_tank_dry(knobs[MIX]));
    const float wet = gp100_tank_follow(verb->wet, gp100_tank_wet(knobs[MIX]));
    const float dry_slope = (dry - verb->dry) * share, wet_slope = (wet - verb->wet) * share;
    float mono[64], out[2][64];

    (void)on;
    verb->tone = gp100_tank_follow(verb->tone, gp100_tank_pole(knobs[TONE]));
    for (size_t i = 0u; i < frame_count; ++i) {
        verb->low[0] += verb->tone * (0.5f * (audio[2u * i] + audio[2u * i + 1u]) - verb->low[0]);
        verb->low[1] += verb->tone * (verb->low[0] - verb->low[1]);
        mono[i] = verb->low[1];
    }
    for (size_t start = 0u; start < frame_count; start += PIECE) {
        const size_t frames = frame_count - start < PIECE ? frame_count - start : PIECE;
        const float diffusion = 0.4f + 0.003f * knobs[DIFFUSION];
        verb->diffusion += 0.03f * (diffusion - verb->diffusion); /* 24 ms: an all-pass clicks when its gain jumps */
        if (fabsf(diffusion - verb->diffusion) < 1e-4f) {
            verb->diffusion = diffusion;
        }
        gp100_tank_allpass(&verb->smear[0], verb->smear_1, 37u, 37u, verb->diffusion, &mono[start], frames);
        gp100_tank_allpass(&verb->smear[1], verb->smear_2, 89u, 89u, verb->diffusion, &mono[start], frames);
        gp100_tank_allpass(&verb->smear[2], verb->smear_3, 151u, 151u, verb->diffusion, &mono[start], frames);
        gp100_tank_allpass(&verb->smear[3], verb->smear_4, 241u, 241u, verb->diffusion, &mono[start], frames);
    }
    gp100_tank_write(&verb->line, verb->samples, LINE, mono, frame_count);
    play(verb, out, frame_count);
    if (!made_for(&verb->taps, knobs)) { /* a block of both, one going, one coming */
        float next[2][64];
        make(&verb->taps, knobs);
        play(verb, next, frame_count);
        for (size_t i = 0u; i < frame_count; ++i) {
            const float t = (float)(i + 1u) * share;
            const float part = t * t * (3.0f - 2.0f * t);
            out[0][i] += part * (next[0][i] - out[0][i]);
            out[1][i] += part * (next[1][i] - out[1][i]);
        }
    }
    for (size_t i = 0u; i < frame_count; ++i) {
        verb->dry += dry_slope;
        verb->wet += wet_slope;
        audio[2u * i] = verb->dry * audio[2u * i] + verb->wet * (out[0][i] + out[1][i]);
        audio[2u * i + 1u] = verb->dry * audio[2u * i + 1u] + verb->wet * (out[0][i] - out[1][i]);
    }
    verb->dry = dry;
    verb->wet = wet;
}

static const char *const shapes[] = {"Gate", "Reverse", "Swoosh"};
static const gp100_extra_parameter_t parameters[KNOBS] = {
    [MIX] = {"Mix", 0.0f, 100.0f, 35.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [SHAPE] = {"Shape", 0.0f, 2.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, shapes},
    [LENGTH] = {"Length", 80.0f, 500.0f, 250.0f, 5.0f, GP100_EXTRA_MS, 1u + SYNC, NULL},
    [PRE_DELAY] = {"PreDly", 0.0f, 200.0f, 0.0f, 0.0f, GP100_EXTRA_MS, 0u, NULL},
    [DIFFUSION] = {"Diffuse", 0.0f, 100.0f, 65.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [TONE] = {"Tone", 1000.0f, 12000.0f, 6000.0f, 250.0f, GP100_EXTRA_HZ, 0u, NULL},
    [TRAIL] = {"Trail", 0.0f, 1.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, NULL},
    [SYNC] = {"Sync", 0.0f, 1.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, NULL}
};

const gp100_extra_effect_t gp100_extra_gate_verb = {
    .id = UINT32_C(0x4f470260), .name = "Gated Reverb", .short_name = "GateV",
    .shelf = GP100_EXTRA_REVERB, .flags = GP100_EXTRA_HAS_LINES, .cost = 13u,
    .parameter_count = KNOBS, .parameters = parameters,
    .state_bytes = sizeof(gate_verb_t),
    .color = GP100_EXTRA_RGB(120, 60, 140),
    /* a tail that is cut off */
    .glyph = {0x4000, 0x6A80, 0x7FC0, 0x7FE0, 0x7FE0, 0x7FE0, 0x7FE0, 0x7FE0, 0x7FFF},
    .reset = reset, .process = process
};
