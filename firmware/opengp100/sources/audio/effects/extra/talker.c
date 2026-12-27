#include "audio/effects/extra/extra_effect.h"

#include <math.h>

#include "audio/dsp/lfo_internal.h"

/* A talking filter, as the talk box, the Boss Humanizer or the EHX Talking Machine: a soft clipper for the harmonics a vowel
 * needs, then three band passes at the formants of a male voice. The sound glides from Vowel1 to Vowel2: with the loudness
 * (Env), by itself (LFO) or by Pos, which an expression pedal can move (Pedal). The formants are the averages of Peterson and
 * Barney (1952) with the levels Csound's talk box example gives them; those are halved in dB, or the upper two are not
 * heard on a guitar, and the widths are estimates. */

enum { VOWEL1, VOWEL2, MODE, SENS, RATE, POSITION, DRIVE, MIX, LEVEL, SYNC, KNOBS };
enum { MODE_ENVELOPE, MODE_LFO, MODE_PEDAL };

#define FORMANTS 3u
#define STRIDE 16u
#define MOVE 0.0239f      /* per STRIDE: 15 ms for the mouth */
#define ENV_ATTACK 0.0702f /* per STRIDE: 5 ms */
#define ENV_RELEASE 0.00242f /* 150 ms */
#define INPUT_LOW_PASS 0.5095f /* 5 kHz before the clipper */

/* log2 of the formants in Hz and of their levels (half the dB): ee, eh, ah, aw, oo, er. */
static const struct { float pitch[FORMANTS], level[FORMANTS]; } vowels[6] = {
    {{8.0768f, 11.1612f, 11.5555f}, {-0.3322f, -1.9932f, -2.3253f}},
    {{9.0498f, 10.8455f, 11.2761f}, {-0.1661f, -1.4118f, -1.9932f}},
    {{9.5118f, 10.0901f, 11.2527f}, {-0.0830f, -0.4152f, -2.3253f}},
    {{9.1548f, 9.7142f, 11.2348f}, {0.0f, -0.5813f, -2.8237f}},
    {{8.2288f, 9.7649f, 11.1293f}, {-0.2491f, -1.5779f, -3.5712f}},
    {{8.9366f, 10.3987f, 10.7228f}, {-0.4152f, -1.2457f, -1.6610f}}
};
static const float damping[FORMANTS] = {0.2f, 0.1f, 0.0714f}; /* 1 / Q */

typedef struct talker {
    uint32_t phase;
    float peak, envelope, position;
    float pitch[FORMANTS], level[FORMANTS]; /* what the mouth does now, in octaves */
    float gain[FORMANTS], drive, dry, wet;  /* on their way */
    float smooth[2], clip_in[2], clip_root[2];
    float first[2][FORMANTS], second[2][FORMANTS];
} talker_t;

/* 2^x for -8 < x < 20, within 0.02 %. */
static float power_of_two(float x)
{
    const uint32_t whole = (uint32_t)(x + 8.0f);
    const float t = x + 8.0f - (float)whole;
    const float part = 1.0f + t * (0.6931472f + t * (0.2402265f + t * (0.0555041f + t * (0.0096181f + t * 0.0015041f))));
    return part * (float)(1u << whole) * (1.0f / 256.0f);
}

typedef struct targets {
    float drive, dry, wet;
} targets_t;

static targets_t targets_of(const float *knobs)
{
    const float level = powf(10.0f, knobs[LEVEL] * 0.05f), mix = knobs[MIX] * 0.01f;
    const float drive = powf(10.0f, knobs[DRIVE] * 0.05f);
    /* The clipper makes a quiet signal louder by its drive and a loud one not: about half of it is taken back. */
    return (targets_t){.drive = drive, .dry = level * (1.0f - mix), .wet = level * mix * 3.2f / sqrtf(drive)};
}

static void mouth(talker_t *talker, const float *knobs)
{
    const size_t from = (size_t)knobs[VOWEL1], to = (size_t)knobs[VOWEL2];
    for (size_t k = 0u; k < FORMANTS; ++k) {
        talker->pitch[k] = vowels[from].pitch[k] + talker->position * (vowels[to].pitch[k] - vowels[from].pitch[k]);
        talker->level[k] = vowels[from].level[k] + talker->position * (vowels[to].level[k] - vowels[from].level[k]);
    }
}

static void reset(void *state, const float *knobs)
{
    talker_t *talker = state;
    const targets_t to = targets_of(knobs);
    *talker = (talker_t){.drive = to.drive, .dry = to.dry, .wet = to.wet, .clip_root = {1.0f, 1.0f}};
    talker->position = (int)knobs[MODE] == MODE_PEDAL ? knobs[POSITION] * 0.01f : 0.0f;
    mouth(talker, knobs);
    for (size_t k = 0u; k < FORMANTS; ++k) {
        talker->gain[k] = power_of_two(talker->level[k]) * damping[k];
    }
}

static void process(void *state, const float *knobs, float *audio, size_t frame_count, bool on)
{
    talker_t *talker = state;
    const targets_t to = targets_of(knobs);
    const int mode = (int)knobs[MODE];
    const uint32_t step = gp100_lfo_increment(knobs[RATE] * (1.0f / 44100.0f));
    const float sens = powf(10.0f, knobs[SENS] * 0.02f - 0.3f); /* -6 .. +34 dB */
    const size_t from = (size_t)knobs[VOWEL1], aim = (size_t)knobs[VOWEL2];

    (void)on;
    for (size_t start = 0u; start < frame_count; start += STRIDE) {
        const size_t frames = frame_count - start < STRIDE ? frame_count - start : STRIDE;
        const float per_frame = 1.0f / (float)frames;
        float peak = 0.0f, wanted;

        for (size_t i = start; i < start + frames; ++i) {
            const float loudness = fabsf(audio[2u * i] + audio[2u * i + 1u]);
            peak = loudness > peak ? loudness : peak;
        }
        peak *= 0.5f * sens;
        peak = peak > 1.0f ? 1.0f : peak;
        talker->envelope += (peak > talker->envelope ? ENV_ATTACK : ENV_RELEASE) * (peak - talker->envelope);
        talker->phase += step * (uint32_t)frames;
        wanted = mode == MODE_ENVELOPE ? talker->envelope
                 : mode == MODE_LFO ? 0.5f - 0.5f * gp100_lfo_sine(talker->phase + 0x40000000u)
                                    : knobs[POSITION] * 0.01f;
        talker->position += (mode == MODE_LFO ? 0.2f : MOVE * 2.0f) * (wanted - talker->position);

        float g[FORMANTS], a1[FORMANTS], gain[FORMANTS], gain_slope[FORMANTS];
        for (size_t k = 0u; k < FORMANTS; ++k) {
            const float pitch = vowels[from].pitch[k] + talker->position * (vowels[aim].pitch[k] - vowels[from].pitch[k]);
            const float level = vowels[from].level[k] + talker->position * (vowels[aim].level[k] - vowels[from].level[k]);
            talker->pitch[k] += MOVE * 4.0f * (pitch - talker->pitch[k]); /* another vowel chosen: no step */
            talker->level[k] += MOVE * 4.0f * (level - talker->level[k]);
            const float x = power_of_two(talker->pitch[k]) * (3.1415927f / 44100.0f);
            const float x2 = x * x;
            g[k] = x * (1.0f + x2 * (0.3333333f + x2 * 0.1333333f)); /* tan x */
            a1[k] = 1.0f / (1.0f + g[k] * (g[k] + damping[k]));
            gain[k] = talker->gain[k];
            talker->gain[k] = power_of_two(talker->level[k]) * damping[k];
            gain_slope[k] = (talker->gain[k] - gain[k]) * per_frame;
        }
        const float drive_slope = 0.2f * (to.drive - talker->drive) * per_frame;
        const float dry_slope = 0.2f * (to.dry - talker->dry) * per_frame;
        const float wet_slope = 0.2f * (to.wet - talker->wet) * per_frame;
        const float drive_from = talker->drive, dry_from = talker->dry, wet_from = talker->wet;

        for (size_t side = 0u; side < 2u; ++side) {
            float drive = drive_from, dry = dry_from, wet = wet_from;
            float smooth = talker->smooth[side], u = talker->clip_in[side], root = talker->clip_root[side];
            float gains[FORMANTS] = {gain[0], gain[1], gain[2]};
            float *first = talker->first[side], *second = talker->second[side];
            for (size_t i = start; i < start + frames; ++i) {
                const float in = audio[2u * i + side];
                float voice = 0.0f;
                drive += drive_slope;
                dry += dry_slope;
                wet += wet_slope;
                smooth += INPUT_LOW_PASS * (in - smooth);
                /* u / sqrt(1 + u^2), as its mean on the way from the last sample to this one: that keeps the aliases down. */
                const float next = drive * smooth;
                const float next_root = sqrtf(1.0f + next * next);
                const float clipped = (u + next) / (root + next_root);
                u = next;
                root = next_root;
                #pragma GCC unroll 3
                for (size_t k = 0u; k < FORMANTS; ++k) {
                    const float high = (clipped - (g[k] + damping[k]) * first[k] - second[k]) * a1[k];
                    const float band = g[k] * high + first[k];
                    const float low = g[k] * band + second[k];
                    first[k] = g[k] * high + band;
                    second[k] = g[k] * band + low;
                    gains[k] += gain_slope[k];
                    /* The middle one inverted: in step with its neighbours it would leave a hole below it. */
                    voice += k == 1u ? -gains[k] * band : gains[k] * band;
                }
                audio[2u * i + side] = dry * in + wet * voice;
            }
            talker->smooth[side] = smooth;
            talker->clip_in[side] = u;
            talker->clip_root[side] = root;
            talker->drive = drive;
            talker->dry = dry;
            talker->wet = wet;
        }
    }
}

static const char *const vowel_names[] = {"EE", "EH", "AH", "AW", "OO", "ER"};
static const char *const modes[] = {"Env", "LFO", "Pedal"};
static const gp100_extra_parameter_t parameters[KNOBS] = {
    [VOWEL1] = {"Vowel1", 0.0f, 5.0f, 4.0f, 0.0f, GP100_EXTRA_LIST, 0u, vowel_names},
    [VOWEL2] = {"Vowel2", 0.0f, 5.0f, 2.0f, 0.0f, GP100_EXTRA_LIST, 0u, vowel_names},
    [MODE] = {"Mode", 0.0f, 2.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, modes},
    [SENS] = {"Sens", 0.0f, 100.0f, 50.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [RATE] = {"Rate", 0.1f, 8.0f, 1.0f, 0.1f, GP100_EXTRA_HZ, 1u + SYNC, NULL},
    [POSITION] = {"Pos", 0.0f, 100.0f, 0.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [DRIVE] = {"Drive", 0.0f, 30.0f, 12.0f, 0.0f, GP100_EXTRA_DB, 0u, NULL},
    [MIX] = {"Mix", 0.0f, 100.0f, 100.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [LEVEL] = {"Level", -12.0f, 12.0f, 0.0f, 0.0f, GP100_EXTRA_DB, 0u, NULL},
    [SYNC] = {"Sync", 0.0f, 1.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, NULL}
};

const gp100_extra_effect_t gp100_extra_talker = {
    .id = UINT32_C(0x4f470235), .name = "Talk Box", .short_name = "Talk",
    .shelf = GP100_EXTRA_WAH, .cost = 5u,
    .parameter_count = KNOBS, .parameters = parameters,
    .state_bytes = sizeof(talker_t),
    .color = GP100_EXTRA_RGB(204, 70, 96),
    .glyph = {0x0000, 0x0630, 0x1FFC, 0x7007, 0x4FF9, 0x3006, 0x1C1C, 0x07F0, 0x0000},
    .reset = reset, .process = process
};
