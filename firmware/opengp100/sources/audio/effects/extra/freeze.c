#include "audio/effects/extra/extra_effect.h"

#include <math.h>
#include <string.h>

#include "audio/dsp/lfo_internal.h"
#include "audio/effects/extra/tank.h"

/* Holds a note or chord for as long as the block is on, like the Electro-Harmonix Freeze: strum, switch on, play over it. In Hold it
 * takes what sounds at the switch, in Auto every new note or chord takes over. The dry signal is never touched.
 *
 * How the original does it is not known; this way is ours. The effect always listens. At the switch it keeps the last 0.25 to 0.44 s,
 * without the first 60 ms of the note, and plays grains of 186 ms out of it, each fading into the next for half its length. Where the
 * next one starts is searched: of 2048 places the one that best continues the wave that is playing, so no partial cancels itself
 * (with places by chance a held note wavers by 4 dB). Each grain is levelled, so the decay of the note does not repeat. Left and right
 * play different grains; what is kept is the sum of both sides. */

enum { MODE, LEVEL, ATTACK, RELEASE, TONE, KNOBS };

#define RING 32768u
#define GRAIN 8192u
#define HOP 4096u
#define SEARCH 2048u
#define SKIP 2646u           /* 60 ms: the pick */
#define LEAST (GRAIN + SEARCH)
#define MOST 19200u
#define COARSE 8u            /* the search works on every 8 samples' mean ... */
#define COARSE_STEPS (SEARCH / COARSE)
#define FINE_STEPS 17u       /* ... then sample by sample around the best */
#define FINE_WINDOW 512u

typedef struct tape {
    uint32_t next; /* samples written since the start */
    float mean, energy;
    float coarse[RING / COARSE];
    float power[RING / 64u];
    float samples[RING];
} tape_t;

typedef struct grain {
    uint32_t start;
    float gain, slope;
} grain_t;

typedef struct reader {
    grain_t now, last;
    uint32_t at;             /* 0 .. HOP */
    bool first;
    uint32_t step, from, best;
    float score, target_power;
    float low;
} reader_t;

typedef struct freeze {
    gp100_tank_onset_t onset;
    uint32_t seed;
    uint32_t record;         /* the tape that listens; the other one plays */
    uint32_t start, places;  /* what is kept: its first sample, and how many places a grain can start at */
    float loudness;
    bool was_on, waiting, playing;
    float swell, change;     /* Attack and Release; the dip in which a new sound takes over */
    float level, tone;
    reader_t reader[2];
    tape_t tape[2];          /* one write a sample, two reads for each side, all in order; not cleared by the reset */
} freeze_t;

static float level_of(const float *knobs)
{
    return knobs[LEVEL] * 0.014f; /* 50 = 3 dB below what was played */
}

static void clear(tape_t *tape)
{
    tape->next = 0u;
    tape->mean = 0.0f;
    tape->energy = 0.0f;
}

static void reset(void *state, const float *knobs)
{
    freeze_t *freeze = state;
    memset(freeze, 0, offsetof(freeze_t, tape));
    gp100_tank_onset_reset(&freeze->onset);
    freeze->seed = 0x6C078965u;
    freeze->change = 1.0f;
    freeze->level = level_of(knobs);
    freeze->tone = gp100_tank_pole(knobs[TONE]);
    clear(&freeze->tape[0]);
    clear(&freeze->tape[1]);
}

static void listen(tape_t *tape, float in)
{
    const uint32_t at = tape->next & (RING - 1u);
    tape->samples[at] = in;
    tape->mean += in;
    tape->energy += in * in;
    if ((at & (COARSE - 1u)) == COARSE - 1u) {
        tape->coarse[at / COARSE] = tape->mean * (1.0f / COARSE);
        tape->mean = 0.0f;
    }
    if ((at & 63u) == 63u) {
        tape->power[at / 64u] = tape->energy * (1.0f / 64.0f);
        tape->energy = 0.0f;
    }
    ++tape->next;
}

/* The mean power of `count` pieces of 64 samples from sample `from` on. */
static float power_of(const tape_t *tape, uint32_t from, uint32_t count)
{
    float sum = 1e-9f;
    for (uint32_t i = 0u; i < count; ++i) {
        sum += tape->power[(from / 64u + i) & (RING / 64u - 1u)];
    }
    return sum / (float)count;
}

static grain_t grain_at(const freeze_t *freeze, const tape_t *tape, uint32_t start)
{
    const float first = fminf(freeze->loudness / sqrtf(power_of(tape, start, HOP / 64u)), 8.0f);
    const float second = fminf(freeze->loudness / sqrtf(power_of(tape, start + HOP, HOP / 64u)), 8.0f);
    const float slope = (second - first) * (1.0f / HOP);
    return (grain_t){start, fmaxf(first - slope * (0.5f * HOP), 0.3f * first), slope};
}

static uint32_t chance(freeze_t *freeze, uint32_t below)
{
    return (uint32_t)((0.5f + 0.4999f * gp100_tank_noise(&freeze->seed)) * (float)below);
}

static void aim(freeze_t *freeze, reader_t *reader)
{
    reader->step = 0u;
    reader->score = -9.0f;
    reader->from = freeze->start + (chance(freeze, freeze->places - SEARCH + 1u) & ~(COARSE - 1u));
    reader->best = reader->from;
}

/* How well every `step`th of the `count` values from `b` on goes with those from `a` on; the more, the better. */
static float likeness(const float *line, uint32_t mask, uint32_t a, uint32_t b, uint32_t count, uint32_t step)
{
    float both = 0.0f, power = 1e-9f;
    for (uint32_t i = 0u; i < count; i += step) {
        const float y = line[(b + i) & mask];
        both += line[(a + i) & mask] * y;
        power += y * y;
    }
    return both / sqrtf(power);
}

/* A few places a block, so that the search is over (43 + 17 blocks) before the grain is needed (64). */
static void search(const tape_t *tape, reader_t *reader, size_t frames)
{
    const uint32_t goes_on = reader->now.start + HOP;
    for (size_t n = (frames * 6u + 63u) / 64u; n != 0u && reader->step < COARSE_STEPS; --n, ++reader->step) {
        const uint32_t place = reader->from + reader->step * COARSE;
        const float score = likeness(tape->coarse, RING / COARSE - 1u, goes_on / COARSE, place / COARSE, HOP / COARSE,
                                     2u);
        if (score > reader->score) {
            reader->score = score;
            reader->best = place;
        }
        if (reader->step == COARSE_STEPS - 1u) {
            reader->step = COARSE_STEPS;
            reader->from = reader->best;
            reader->score = -9.0f;
            return;
        }
    }
    if (reader->step >= COARSE_STEPS && reader->step < COARSE_STEPS + FINE_STEPS) {
        const uint32_t place = reader->from + (reader->step - COARSE_STEPS) - FINE_STEPS / 2u;
        const uint32_t middle = (HOP - FINE_WINDOW) / 2u;
        const float score = likeness(tape->samples, RING - 1u, goes_on + middle, place + middle, FINE_WINDOW, 1u);
        if (score > reader->score) {
            reader->score = score;
            reader->best = place;
        }
        ++reader->step;
    }
}

/* Takes the last sound off the listening tape, if there is enough of one. */
static bool take(freeze_t *freeze)
{
    const tape_t *tape = &freeze->tape[freeze->record];
    const uint32_t note = freeze->onset.since > SKIP ? freeze->onset.since - SKIP : 0u;
    uint32_t length = tape->next < note ? tape->next : note;
    length = (length < MOST ? length : MOST) & ~63u;
    if (length < LEAST + 64u) {
        return false;
    }
    const uint32_t start = (tape->next & ~63u) - length;
    const float power = power_of(tape, start, length / 64u);
    if (power < 1e-7f) { /* -70 dBFS */
        return false;
    }
    freeze->start = start + COARSE; /* room for the fine search */
    freeze->places = length - GRAIN - 2u * COARSE;
    freeze->loudness = sqrtf(power);
    freeze->record ^= 1u;
    clear(&freeze->tape[freeze->record]);
    for (size_t side = 0u; side < 2u; ++side) {
        reader_t *reader = &freeze->reader[side];
        const uint32_t first = freeze->start + chance(freeze, freeze->places);
        *reader = (reader_t){.now = grain_at(freeze, tape, first), .first = true, .low = reader->low};
        aim(freeze, reader);
    }
    return true;
}

static void process(void *state, const float *knobs, float *audio, size_t frame_count, bool on)
{
    freeze_t *freeze = state;
    const float share = 1.0f / (float)frame_count;
    const bool follows = knobs[MODE] >= 0.5f;

    if (on && !freeze->was_on) {
        freeze->waiting = true;
    }
    for (size_t i = 0u; i < frame_count; ++i) {
        listen(&freeze->tape[freeze->record], 0.5f * (audio[2u * i] + audio[2u * i + 1u]));
        if (gp100_tank_onset(&freeze->onset, audio[2u * i], audio[2u * i + 1u]) && on && follows) {
            freeze->waiting = true;
        }
    }
    freeze->was_on = on;
    freeze->waiting = freeze->waiting && on;

    /* The next sound comes in when the last one is out of the way: 23 ms down, 23 ms up. */
    float change = fminf(freeze->change + (float)frame_count * (1.0f / 1024.0f), 1.0f);
    if (freeze->waiting) {
        const uint32_t since = freeze->onset.since;
        const bool enough = since >= SKIP + LEAST + 64u && freeze->tape[freeze->record].next >= LEAST + 64u;
        change = enough && freeze->playing ? fmaxf(freeze->change - (float)frame_count * (1.0f / 1024.0f), 0.0f) : change;
        if (enough && (!freeze->playing || freeze->change <= 0.0f)) {
            if (take(freeze)) {
                if (!freeze->playing) {
                    freeze->swell = 0.0f;
                }
                freeze->change = 0.0f;
                change = (float)frame_count * (1.0f / 1024.0f);
                freeze->playing = true;
                freeze->waiting = false;
            }
        }
    }
    if (!freeze->playing) {
        freeze->change = 1.0f;
        freeze->level = level_of(knobs);
        freeze->tone = gp100_tank_pole(knobs[TONE]);
        return;
    }

    /* Attack and Release: to 95 % of the way in their time. */
    const float pace = 1.0f - expf(-3.0f * (float)frame_count / (44.1f * (on ? knobs[ATTACK] : knobs[RELEASE])));
    float swell = freeze->swell + pace * ((on ? 1.0f : 0.0f) - freeze->swell);
    if (!on && swell < 1e-4f) {
        swell = 0.0f;
        freeze->playing = false;
    }
    const float level = gp100_tank_follow(freeze->level, level_of(knobs));
    const float tone_to = gp100_tank_follow(freeze->tone, gp100_tank_pole(knobs[TONE]));
    const float tone_slope = (tone_to - freeze->tone) * share;
    const float from = freeze->level * freeze->swell * freeze->change;
    const float gain_slope = (level * swell * change - from) * share;
    const tape_t *tape = &freeze->tape[freeze->record ^ 1u];

    for (size_t side = 0u; side < 2u; ++side) {
        reader_t *reader = &freeze->reader[side];
        float gain = from, tone = freeze->tone;
        for (size_t i = 0u; i < frame_count; ++i) {
            if (reader->at == HOP) {
                reader->last = reader->now;
                reader->now = grain_at(freeze, tape, reader->best);
                reader->at = 0u;
                reader->first = false;
                aim(freeze, reader);
            }
            const uint32_t at = reader->at++;
            const float now = tape->samples[(reader->now.start + at) & (RING - 1u)] *
                              (reader->now.gain + reader->now.slope * (float)at);
            float out = now;
            if (!reader->first) {
                const uint32_t then = at + HOP;
                const float last = tape->samples[(reader->last.start + then) & (RING - 1u)] *
                                   (reader->last.gain + reader->last.slope * (float)then);
                /* half a cosine from 0 to 1 */
                const float part = 0.5f + 0.5f * gp100_lfo_sine(0xC0000000u + at * (0x80000000u / HOP));
                out = last + part * (now - last);
            }
            tone += tone_slope;
            reader->low += tone * (out - reader->low);
            gain += gain_slope;
            audio[2u * i + side] += gain * reader->low;
        }
        search(tape, reader, frame_count);
    }
    freeze->tone = tone_to;
    freeze->level = level;
    freeze->swell = swell;
    freeze->change = change;
}

static const char *const modes[] = {"Hold", "Auto"};
static const gp100_extra_parameter_t parameters[KNOBS] = {
    [MODE] = {"Mode", 0.0f, 1.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, modes},
    [LEVEL] = {"Level", 0.0f, 100.0f, 50.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [ATTACK] = {"Attack", 10.0f, 4000.0f, 100.0f, 10.0f, GP100_EXTRA_MS, 0u, NULL},
    [RELEASE] = {"Release", 50.0f, 10000.0f, 500.0f, 50.0f, GP100_EXTRA_MS, 0u, NULL},
    [TONE] = {"Tone", 800.0f, 12000.0f, 5000.0f, 200.0f, GP100_EXTRA_HZ, 0u, NULL}
};

const gp100_extra_effect_t gp100_extra_freeze = {
    .id = UINT32_C(0x4f470264), .name = "EHX Freeze", .short_name = "Freez",
    .shelf = GP100_EXTRA_REVERB, .flags = GP100_EXTRA_ALWAYS_RUNS, .cost = 11u,
    .parameter_count = KNOBS, .parameters = parameters,
    .state_bytes = sizeof(freeze_t),
    .color = GP100_EXTRA_RGB(98, 170, 206),
    /* a snowflake */
    .glyph = {0x0080, 0x12A4, 0x09C8, 0x0490, 0x3FFE, 0x0490, 0x09C8, 0x12A4, 0x0080},
    .reset = reset, .process = process
};
