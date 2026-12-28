#include "audio/effects/extra/extra_effect.h"

#include <math.h>
#include <string.h>

#include "audio/dsp/lfo_internal.h"
#include "audio/effects/extra/tank.h"

/* An old player in front of the amplifier: a cassette deck, a record or a small radio, then a cheap sampler. The signal runs through a
 * short line whose length drifts (wow and flutter), a soft saturation and the machine's narrow band, is held at a low sample rate
 * without a filter (the aliases are the sound) and rounded to a few bits. Noise comes only while something plays. After the Lo-Fi
 * of the Strymon TimeLine in what it offers; bands and depths are ours, only the record's 0.55 Hz (33 1/3 turns a minute) is given.
 * Both sides run on the same tape, so they wobble together. */

enum { TYPE, WOBBLE, RATE, BITS, NOISE, MIX, LEVEL, KNOBS };
enum { TAPE, VINYL, RADIO, TYPES };

#define LINE 512u      /* of 11.6 ms */
#define CENTRE 200.0f  /* the line's length at rest: 4.5 ms */
#define FULL_SCALE 0.5f /* of the sampler: a guitar uses it well */

typedef struct biquad {
    float b0, b1, b2, a1, a2;
} biquad_t;

typedef struct lofi {
    gp100_extra_line_t line[2];
    uint32_t seed, turn;
    float drift[3], delay; /* the wobble: three low-passes on noise, and the length now */
    float memory[2][3][2];
    float held[2], clock;
    float envelope, click;
    float dry, wet, noise, fade;
    uint32_t type;         /* the one that plays: a new one starts when `fade` has reached 0 */
    biquad_t band[3];
    float samples[2][LINE];
} lofi_t;

/* R. Bristow-Johnson's second-order high-pass (kind 0), low-pass (1) and bell (2, `gain` = the square root of its height). */
static biquad_t design(int kind, float hz, float q, float gain)
{
    const float w = hz * (6.2831853f / 44100.0f);
    const float c = cosf(w), alpha = sinf(w) / (2.0f * q);
    if (kind == 2) {
        const float scale = 1.0f / (1.0f + alpha / gain);
        return (biquad_t){(1.0f + alpha * gain) * scale, -2.0f * c * scale, (1.0f - alpha * gain) * scale,
                          -2.0f * c * scale, (1.0f - alpha / gain) * scale};
    }
    const float scale = 1.0f / (1.0f + alpha);
    const float side = (kind == 0 ? 0.5f + 0.5f * c : 0.5f - 0.5f * c) * scale;
    return (biquad_t){side, kind == 0 ? -2.0f * side : 2.0f * side, side, -2.0f * c * scale, (1.0f - alpha) * scale};
}

static void load(lofi_t *lofi, uint32_t type)
{
    static const float bands[TYPES][5] = { /* high-pass, low-pass, bell at, its q, the root of its height */
        {60.0f, 9000.0f, 1200.0f, 0.7f, 1.0f}, {40.0f, 12000.0f, 180.0f, 0.7f, 1.12f}, {350.0f, 3200.0f, 1400.0f, 1.0f, 1.41f}
    };
    const float *band = bands[type];
    lofi->type = type;
    lofi->band[0] = design(0, band[0], 0.707f, 1.0f);
    lofi->band[1] = design(1, band[1], 0.707f, 1.0f);
    lofi->band[2] = design(2, band[2], band[3], band[4]);
}

static uint32_t type_of(const float *knobs)
{
    return (uint32_t)(knobs[TYPE] + 0.5f);
}

static float level_of(const float *knobs)
{
    return powf(10.0f, knobs[LEVEL] * 0.05f);
}

static void reset(void *state, const float *knobs)
{
    lofi_t *lofi = state;
    memset(lofi, 0, offsetof(lofi_t, samples));
    lofi->seed = 0x2545F491u;
    lofi->delay = CENTRE;
    lofi->dry = gp100_tank_dry(knobs[MIX]) * level_of(knobs);
    lofi->wet = gp100_tank_wet(knobs[MIX]) * level_of(knobs);
    lofi->noise = knobs[NOISE] * 0.01f;
    lofi->fade = 1.0f;
    load(lofi, type_of(knobs));
}

/* Where the wobble has the line now, once per block. The speed error is the slope of this: 0.5 % at most on tape (drift below 1 Hz, as
 * measured on a Space Echo) plus 0.15 % at 9 Hz, 0.4 % on the record. */
static float wobble(lofi_t *lofi, float amount)
{
    lofi->drift[0] += 0.0091f * (gp100_tank_noise(&lofi->seed) - lofi->drift[0]);
    lofi->drift[1] += 0.0091f * (lofi->drift[0] - lofi->drift[1]);
    lofi->drift[2] += 0.0091f * (lofi->drift[1] - lofi->drift[2]);
    lofi->turn += gp100_lfo_increment(lofi->type == VINYL ? 0.5556f / 44100.0f : 9.0f / 44100.0f) * 64u;
    const float swing = lofi->type == TAPE ? 870.0f * lofi->drift[2] + 1.2f * gp100_lfo_sine(lofi->turn)
                      : lofi->type == VINYL ? 51.0f * gp100_lfo_sine(lofi->turn) + 60.0f * lofi->drift[2] : 0.0f;
    return CENTRE + fminf(fmaxf(amount * swing, -150.0f), 150.0f);
}

static void process(void *state, const float *knobs, float *audio, size_t frame_count, bool on)
{
    lofi_t *lofi = state;
    const float share = 1.0f / (float)frame_count;
    const float step = FULL_SCALE * powf(2.0f, 1.0f - knobs[BITS]);
    const float per_step = 1.0f / step;
    const float speed = knobs[RATE] * (1.0f / 44100.0f);

    (void)on;
    if (lofi->fade <= 0.0f) {
        load(lofi, type_of(knobs));
    }
    const float level = level_of(knobs);
    const float dry = gp100_tank_follow(lofi->dry, gp100_tank_dry(knobs[MIX]) * level);
    const float wet = gp100_tank_follow(lofi->wet, gp100_tank_wet(knobs[MIX]) * level);
    const float noise = gp100_tank_follow(lofi->noise, knobs[NOISE] * 0.01f);
    const float fade = lofi->type == type_of(knobs) ? fminf(lofi->fade + 0.25f, 1.0f) : fmaxf(lofi->fade - 0.25f, 0.0f);
    const float to = wobble(lofi, knobs[WOBBLE] * 0.01f);
    const float dry_slope = (dry - lofi->dry) * share, wet_slope = (wet - lofi->wet) * share;
    const float fade_slope = (fade - lofi->fade) * share, delay_slope = (to - lofi->delay) * share;
    const float hiss = noise * (lofi->type == VINYL ? 0.004f : 0.0173f); /* -40 dBFS on tape and radio */
    const float click_chance = lofi->type == VINYL ? 1.0f - 0.00027f * noise : 2.0f; /* of 2: 6 a second at 100 */

    for (size_t i = 0u; i < frame_count; ++i) {
        const float peak = fmaxf(fabsf(audio[2u * i]), fabsf(audio[2u * i + 1u]));
        lofi->envelope += (peak > lofi->envelope ? 0.01f : 0.000113f) * (peak - lofi->envelope); /* 2 and 200 ms */
        const float playing = fminf(lofi->envelope * 20.0f, 1.0f);
        const float chance = gp100_tank_noise(&lofi->seed);
        if (chance > click_chance) {
            const float size = gp100_tank_noise(&lofi->seed);
            lofi->click = 0.3f * size * size * size;
        }
        lofi->click *= 0.93f; /* 0.3 ms */
        lofi->clock += speed;
        const bool take = lofi->clock >= 1.0f;
        lofi->clock -= take ? 1.0f : 0.0f;
        lofi->dry += dry_slope;
        lofi->wet += wet_slope;
        lofi->fade += fade_slope;
        lofi->delay += delay_slope;
        for (size_t side = 0u; side < 2u; ++side) {
            const float in = audio[2u * i + side];
            gp100_extra_line_write(&lofi->line[side], lofi->samples[side], LINE, in);
            float x = gp100_extra_line_cubic(&lofi->line[side], lofi->samples[side], LINE, lofi->delay);
            x = x / sqrtf(1.0f + 1.5f * x * x);
            x += playing * (hiss * gp100_tank_noise(&lofi->seed) + (side == 0u ? 1.0f : 0.7f) * lofi->click);
            for (size_t f = 0u; f < 3u; ++f) {
                const biquad_t *c = &lofi->band[f];
                float *m = lofi->memory[side][f];
                const float y = c->b0 * x + m[0];
                m[0] = c->b1 * x - c->a1 * y + m[1];
                m[1] = c->b2 * x - c->a2 * y;
                x = y;
            }
            if (take) {
                lofi->held[side] = step * roundf(x * per_step);
            }
            audio[2u * i + side] = lofi->dry * in + lofi->wet * lofi->fade * lofi->held[side];
        }
    }
    lofi->dry = dry;
    lofi->wet = wet;
    lofi->noise = noise;
    lofi->fade = fade;
    lofi->delay = to;
}

static const char *const types[] = {"Tape", "Vinyl", "Radio"};
static const gp100_extra_parameter_t parameters[KNOBS] = {
    [TYPE] = {"Type", 0.0f, 2.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, types},
    [WOBBLE] = {"Wobble", 0.0f, 100.0f, 35.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [RATE] = {"Rate", 2000.0f, 44100.0f, 22000.0f, 500.0f, GP100_EXTRA_HZ, 0u, NULL},
    [BITS] = {"Bits", 4.0f, 16.0f, 12.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [NOISE] = {"Noise", 0.0f, 100.0f, 15.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [MIX] = {"Mix", 0.0f, 100.0f, 100.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [LEVEL] = {"Level", -12.0f, 12.0f, 0.0f, 0.0f, GP100_EXTRA_DB, 0u, NULL}
};

const gp100_extra_effect_t gp100_extra_lofi = {
    .id = UINT32_C(0x4f470226), .name = "Lo-Fi Player", .short_name = "LoFi",
    .shelf = GP100_EXTRA_MODULATION, .flags = GP100_EXTRA_HAS_LINES, .cost = 6u,
    .parameter_count = KNOBS, .parameters = parameters,
    .state_bytes = sizeof(lofi_t),
    .color = GP100_EXTRA_RGB(150, 104, 72),
    /* a cassette */
    .glyph = {0x7FFF, 0x4001, 0x4E39, 0x5145, 0x5145, 0x4E39, 0x4001, 0x47F1, 0x7FFF},
    .reset = reset, .process = process
};
