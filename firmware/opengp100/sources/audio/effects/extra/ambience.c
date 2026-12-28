#include "audio/effects/extra/extra_effect.h"

#include <math.h>
#include <string.h>

#include "audio/effects/extra/tank.h"

/* The first reflections of a small room without its tail: air around the guitar that does not wash it out. Four short all-passes
 * smear the input, 24 taps between 5 and 74 ms (at Size 100) play it back, the later ones through a low-pass an octave further
 * down, as walls do. The times and signs are our own, picked for an even tone on each side and in mono. The room hears both sides of
 * the input as one, the dry signal stays stereo. Half of the taps are the same on both sides, half have opposite signs: that half is
 * the width. */

enum { MIX, SIZE, DECAY, TONE, LOW_CUT, WIDTH, TRAIL, KNOBS };

#define TAPS 24u
#define EARLY 12u  /* of them, before 30 ms */
#define LINE 6656u /* 74 ms at Size 200, and a block */
#define PIECE 32u  /* the shortest all-pass is 37 samples long */

static const uint16_t tenths[TAPS] = { /* of a millisecond */
    53, 61, 89, 97, 121, 139, 163, 173, 217, 233, 269, 281, 313, 347, 389, 401, 443, 479, 521, 553, 599, 643, 707, 737
};
#define MINUS UINT32_C(0x29A95D)
#define OPPOSITE UINT32_C(0xF089D6)

typedef struct taps {
    float size, decay; /* the knobs these were made for */
    uint16_t at[TAPS];
    float gain[TAPS];
} taps_t;

typedef struct ambience {
    gp100_extra_line_t line, smear[4];
    taps_t taps;
    float low_cut, low, late[2];
    float tone, late_tone, cut, width;
    float dry, wet;
    float smear_1[37], smear_2[89], smear_3[151], smear_4[241];
    float samples[LINE]; /* 26 KB: one write and 24 reads a sample, each a run of 64 in order */
} ambience_t;

static void make(taps_t *taps, const float *knobs)
{
    const float size = knobs[SIZE] * 0.01f;
    float energy = 0.0f;
    taps->size = knobs[SIZE];
    taps->decay = knobs[DECAY];
    for (uint32_t i = 0u; i < TAPS; ++i) {
        const float ms = 0.1f * size * (float)tenths[i];
        taps->at[i] = (uint16_t)(ms * 44.1f);
        taps->gain[i] = powf(10.0f, -3.0f * ms / knobs[DECAY]);
        energy += taps->gain[i] * taps->gain[i];
    }
    const float level = 1.0f / sqrtf(energy);
    for (uint32_t i = 0u; i < TAPS; ++i) {
        taps->gain[i] *= (MINUS >> i) & 1u ? -level : level;
    }
}

static void reset(void *state, const float *knobs)
{
    ambience_t *room = state;
    memset(room, 0, offsetof(ambience_t, smear_1));
    make(&room->taps, knobs);
    room->dry = gp100_tank_dry(knobs[MIX]);
    room->wet = gp100_tank_wet(knobs[MIX]);
    room->tone = gp100_tank_pole(knobs[TONE]);
    room->late_tone = gp100_tank_pole(knobs[TONE] * 0.5f);
    room->cut = gp100_tank_pole(knobs[LOW_CUT]);
    room->width = knobs[WIDTH] * 0.01f;
}

/* out[0], out[1]: the early taps both sides share and those with opposite signs; out[2], out[3]: the late ones. */
static void play(const ambience_t *room, float out[4][64], size_t frames)
{
    memset(out, 0, 4u * 64u * sizeof(float));
    for (uint32_t i = 0u; i < TAPS; ++i) {
        gp100_tank_add(&room->line, room->samples, LINE, room->taps.at[i], room->taps.gain[i],
                       out[((OPPOSITE >> i) & 1u) + (i < EARLY ? 0u : 2u)], frames);
    }
}

static void process(void *state, const float *knobs, float *audio, size_t frame_count, bool on)
{
    ambience_t *room = state;
    const float share = 1.0f / (float)frame_count;
    const float dry = gp100_tank_follow(room->dry, gp100_tank_dry(knobs[MIX]));
    const float wet = gp100_tank_follow(room->wet, gp100_tank_wet(knobs[MIX]));
    const float width = gp100_tank_follow(room->width, knobs[WIDTH] * 0.01f);
    const float dry_slope = (dry - room->dry) * share, wet_slope = (wet - room->wet) * share;
    const float width_slope = (width - room->width) * share;
    float mono[64], out[4][64];

    (void)on;
    const float tone = gp100_tank_follow(room->tone, gp100_tank_pole(knobs[TONE]));
    const float late_tone = gp100_tank_follow(room->late_tone, gp100_tank_pole(knobs[TONE] * 0.5f));
    const float tone_slope = (tone - room->tone) * share, late_slope = (late_tone - room->late_tone) * share;
    room->cut = gp100_tank_follow(room->cut, gp100_tank_pole(knobs[LOW_CUT]));
    for (size_t i = 0u; i < frame_count; ++i) {
        const float in = 0.5f * (audio[2u * i] + audio[2u * i + 1u]);
        room->low_cut += room->cut * (in - room->low_cut);
        room->tone += tone_slope;
        room->low += room->tone * (in - room->low_cut - room->low);
        mono[i] = room->low;
    }
    for (size_t start = 0u; start < frame_count; start += PIECE) {
        const size_t frames = frame_count - start < PIECE ? frame_count - start : PIECE;
        gp100_tank_allpass(&room->smear[0], room->smear_1, 37u, 37u, 0.5f, &mono[start], frames);
        gp100_tank_allpass(&room->smear[1], room->smear_2, 89u, 89u, 0.5f, &mono[start], frames);
        gp100_tank_allpass(&room->smear[2], room->smear_3, 151u, 151u, 0.5f, &mono[start], frames);
        gp100_tank_allpass(&room->smear[3], room->smear_4, 241u, 241u, 0.5f, &mono[start], frames);
    }
    gp100_tank_write(&room->line, room->samples, LINE, mono, frame_count);
    play(room, out, frame_count);
    if (room->taps.size != knobs[SIZE] || room->taps.decay != knobs[DECAY]) { /* a block of both, one going, one coming */
        float next[4][64];
        make(&room->taps, knobs);
        play(room, next, frame_count);
        for (size_t set = 0u; set < 4u; ++set) {
            for (size_t i = 0u; i < frame_count; ++i) {
                const float t = (float)(i + 1u) * share;
                out[set][i] += t * t * (3.0f - 2.0f * t) * (next[set][i] - out[set][i]);
            }
        }
    }
    for (size_t i = 0u; i < frame_count; ++i) {
        room->late_tone += late_slope;
        room->late[0] += room->late_tone * (out[2][i] - room->late[0]);
        room->late[1] += room->late_tone * (out[3][i] - room->late[1]);
        room->dry += dry_slope;
        room->wet += wet_slope;
        room->width += width_slope;
        const float middle = out[0][i] + room->late[0];
        const float side = room->width * (out[1][i] + room->late[1]);
        audio[2u * i] = room->dry * audio[2u * i] + room->wet * (middle + side);
        audio[2u * i + 1u] = room->dry * audio[2u * i + 1u] + room->wet * (middle - side);
    }
    room->dry = dry;
    room->wet = wet;
    room->width = width;
    room->tone = tone;
    room->late_tone = late_tone;
}

static const gp100_extra_parameter_t parameters[KNOBS] = {
    [MIX] = {"Mix", 0.0f, 100.0f, 30.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [SIZE] = {"Size", 50.0f, 200.0f, 100.0f, 5.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [DECAY] = {"Decay", 100.0f, 800.0f, 350.0f, 10.0f, GP100_EXTRA_MS, 0u, NULL},
    [TONE] = {"Tone", 1000.0f, 12000.0f, 6000.0f, 250.0f, GP100_EXTRA_HZ, 0u, NULL},
    [LOW_CUT] = {"LowCut", 20.0f, 500.0f, 120.0f, 10.0f, GP100_EXTRA_HZ, 0u, NULL},
    [WIDTH] = {"Width", 0.0f, 100.0f, 100.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [TRAIL] = {"Trail", 0.0f, 1.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, NULL}
};

const gp100_extra_effect_t gp100_extra_ambience = {
    .id = UINT32_C(0x4f470261), .name = "Ambience", .short_name = "Ambie",
    .shelf = GP100_EXTRA_REVERB, .flags = GP100_EXTRA_HAS_LINES, .cost = 9u,
    .parameter_count = KNOBS, .parameters = parameters,
    .state_bytes = sizeof(ambience_t),
    .color = GP100_EXTRA_RGB(96, 128, 134),
    /* a dot between two walls */
    .glyph = {0x4001, 0x4001, 0x4411, 0x4809, 0x48C9, 0x4809, 0x4411, 0x4001, 0x4001},
    .reset = reset, .process = process
};
