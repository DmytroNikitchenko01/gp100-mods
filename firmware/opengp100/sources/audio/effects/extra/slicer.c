#include "audio/effects/extra/extra_effect.h"

#include <math.h>

#include "audio/dsp/lfo_internal.h"

/* A pattern gate in the manner of the Boss SL-2 / SL-20: a pattern of 16 steps opens and closes the signal. Rate is the
 * speed of the steps (with Sync, their note value: 1/16 makes one bar of a pattern). Duty is how much of a step sounds, Attack
 * lifts the start of each one. The patterns and times are ours. After a second of silence the pattern starts again with the
 * next note, so it can be played in time without a tempo. */

enum { PATTERN, RATE, DUTY, ATTACK, PAN, MIX, LEVEL, SYNC, KNOBS };

#define OPEN_STEP (1.0f / 66.0f)   /* 1.5 ms */
#define CLOSE_STEP (1.0f / 176.0f) /* 4 ms */
#define PUNCH_DECAY 0.9990934f     /* 25 ms */
#define PUNCH_GAIN 1.818f          /* +9 dB at Attack 100 */
#define GAIN_FOLLOW 0.08f          /* 0.3 ms: rounds the punch */
#define KNOB_FOLLOW 0.0156f        /* 1.5 ms */
#define QUIET 0.00316f             /* -50 dB */
#define LOUD 0.0063f               /* -44 dB */
#define REST_SAMPLES 44100u

/* Bit 15 is the first step. */
static const uint16_t patterns[] = {
    0xAAAA, 0xCCCC, 0xEEEE, 0xBBBB, 0x9292, 0xDADA, 0x9228, 0xB6B6, 0xFCFC, 0x8A8B
};

typedef struct slicer {
    uint32_t phase; /* within the step */
    uint32_t step;
    uint32_t rest;  /* samples without a note */
    uint32_t side;  /* Pan: where this step sounds */
    float gate[2], punch[2], gain[2];
    float dry, wet, attack; /* Mix, Level and Attack on their way */
    bool open[2];
} slicer_t;

static float wet_of(const float *knobs)
{
    return knobs[MIX] * 0.01f * powf(10.0f, knobs[LEVEL] * 0.05f);
}

static float dry_of(const float *knobs)
{
    return (1.0f - knobs[MIX] * 0.01f) * powf(10.0f, knobs[LEVEL] * 0.05f);
}

static float attack_of(const float *knobs)
{
    return knobs[ATTACK] * (0.01f * PUNCH_GAIN);
}

static void reset(void *state, const float *knobs)
{
    const float dry = dry_of(knobs);
    *(slicer_t *)state = (slicer_t){.dry = dry, .wet = wet_of(knobs), .attack = attack_of(knobs), .gain = {dry, dry}};
}

static void process(void *state, const float *knobs, float *audio, size_t frame_count, bool on)
{
    slicer_t *slicer = state;
    const uint32_t speed = gp100_lfo_increment(knobs[RATE] * (1.0f / 44100.0f));
    const uint32_t duty = (uint32_t)(knobs[DUTY] * (0.01f * 16777216.0f)); /* of 2^24 */
    const uint32_t pattern = patterns[(uint32_t)knobs[PATTERN] - 1u];
    const float attack = attack_of(knobs);
    const bool pan = knobs[PAN] >= 0.5f;
    const float wet = wet_of(knobs), dry = dry_of(knobs);

    (void)on;
    for (size_t i = 0u; i < frame_count; ++i) {
        const float loudness = fabsf(audio[2u * i]) + fabsf(audio[2u * i + 1u]);
        if (loudness < 2.0f * QUIET) {
            slicer->rest += slicer->rest < REST_SAMPLES;
        } else if (slicer->rest < REST_SAMPLES) {
            slicer->rest = 0u;
        } else if (loudness > 2.0f * LOUD) {
            slicer->rest = 0u;
            slicer->phase = 0u;
            slicer->step = 0u;
            slicer->side = 0u;
        }

        slicer->dry += KNOB_FOLLOW * (dry - slicer->dry);
        slicer->wet += KNOB_FOLLOW * (wet - slicer->wet);
        slicer->attack += KNOB_FOLLOW * (attack - slicer->attack);
        const bool sounds = ((pattern >> (15u - slicer->step)) & 1u) != 0u && (slicer->phase >> 8) < duty;
        for (uint32_t side = 0u; side < 2u; ++side) {
            const bool open = sounds && (!pan || side == slicer->side);
            if (open && !slicer->open[side]) {
                slicer->punch[side] = 1.0f;
            }
            slicer->open[side] = open;
            float gate = slicer->gate[side] + (open ? OPEN_STEP : -CLOSE_STEP);
            gate = gate > 1.0f ? 1.0f : gate < 0.0f ? 0.0f : gate;
            slicer->gate[side] = gate;
            slicer->punch[side] *= PUNCH_DECAY;
            const float shape = gate * gate * (3.0f - 2.0f * gate) * (1.0f + slicer->attack * slicer->punch[side]);
            const float target = slicer->dry + slicer->wet * shape;
            slicer->gain[side] += GAIN_FOLLOW * (target - slicer->gain[side]);
            audio[2u * i + side] *= slicer->gain[side];
        }

        const uint32_t next = slicer->phase + speed;
        if (next < slicer->phase) {
            slicer->side ^= (pattern >> (15u - slicer->step)) & 1u;
            slicer->step = (slicer->step + 1u) & 15u;
        }
        slicer->phase = next;
    }
}

static const gp100_extra_parameter_t parameters[KNOBS] = {
    [PATTERN] = {"Pattern", 1.0f, 10.0f, 1.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [RATE] = {"Rate", 1.0f, 20.0f, 8.0f, 0.1f, GP100_EXTRA_HZ, 1u + SYNC, NULL},
    [DUTY] = {"Duty", 10.0f, 100.0f, 60.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [ATTACK] = {"Attack", 0.0f, 100.0f, 30.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [PAN] = {"Pan", 0.0f, 1.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, NULL},
    [MIX] = {"Mix", 0.0f, 100.0f, 100.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [LEVEL] = {"Level", -12.0f, 12.0f, 3.0f, 0.0f, GP100_EXTRA_DB, 0u, NULL},
    [SYNC] = {"Sync", 0.0f, 1.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, NULL}
};

const gp100_extra_effect_t gp100_extra_slicer = {
    .id = UINT32_C(0x4f470221), .name = "Pattern Slicer", .short_name = "Slice",
    .shelf = GP100_EXTRA_MODULATION, .cost = 3u,
    .parameter_count = KNOBS, .parameters = parameters,
    .state_bytes = sizeof(slicer_t),
    .color = GP100_EXTRA_RGB(214, 214, 206),
    .glyph = {0x7777, 0x7777, 0x7777, 0x7777, 0x7777, 0x7777, 0x7777, 0x7777, 0x7777},
    .reset = reset, .process = process
};
