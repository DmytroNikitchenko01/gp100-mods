#include "audio/effects/extra/circuit.h"
#include "audio/effects/extra/extra_effects.h"

#include <assert.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* The drives of this folder compute one side when both hear the same (gp100_circuit_sides). It must not be heard, not in the last bit:
 * mono, stereo and mono again, with knobs that move, against drives that always compute both sides. Those are made by
 * giving the other side another signal, which has no way into the side that is looked at. */

enum { FRAMES = 64, BLOCKS = 900 };

#define DECLARE(name) extern const gp100_extra_effect_t gp100_extra_##name;
GP100_EXTRA_DISTORTION_LIST(DECLARE)
#define ADDRESS(name) &gp100_extra_##name,
static const gp100_extra_effect_t *const drives[] = {GP100_EXTRA_DISTORTION_LIST(ADDRESS)};

static uint32_t seed;

static uint32_t next_random(void)
{
    seed = seed * 1664525u + 1013904223u;
    return seed >> 8;
}

static float noise(void)
{
    return (float)next_random() * 0x1p-23f - 1.0f;
}

typedef enum { MONO, STEREO, SILENCE, NEGATIVE_ZERO } input_t;

/* A new input every few blocks, long mono stretches between, so that one side is computed most of the time. */
static input_t input_of(unsigned block)
{
    if (block < 100u || (block >= 220u && block < 420u)) {
        return MONO;
    }
    if (block < 220u) {
        return block % 9u < 4u ? STEREO : MONO; /* back and forth before the sides can meet */
    }
    if (block < 520u) {
        return block < 430u ? STEREO : SILENCE; /* the difference dies away */
    }
    if (block == 700u) {
        return NEGATIVE_ZERO; /* 0 on one side, -0 on the other */
    }
    return block >= 800u && block < 803u ? STEREO : MONO;
}

static void test_drive(const gp100_extra_effect_t *drive)
{
    enum { TESTED, LEFT, RIGHT, RUNS };
    void *state[RUNS];
    float knobs[GP100_EXTRA_MAX_PARAMETERS];
    float loudest = 0.0f;

    for (unsigned run = 0u; run < RUNS; ++run) {
        state[run] = calloc(1u, drive->state_bytes);
        assert(state[run] != NULL);
    }
    for (size_t i = 0u; i < drive->parameter_count; ++i) {
        knobs[i] = drive->parameters[i].default_value;
    }
    for (unsigned run = 0u; run < RUNS; ++run) {
        drive->reset(state[run], knobs);
    }
    seed = 1u;
    for (unsigned block = 0u; block < BLOCKS; ++block) {
        const input_t input = input_of(block);
        const size_t frames = block % 50u == 49u ? 16u : FRAMES;
        float audio[RUNS][FRAMES * 2];

        if (block % 40u == 20u) {
            const gp100_extra_parameter_t *knob = &drive->parameters[next_random() % drive->parameter_count];
            knobs[knob - drive->parameters] =
                knob->minimum + (float)(next_random() % (uint32_t)(knob->maximum - knob->minimum + 1.0f));
        }
        if (block == 600u) { /* a preset change: from rest again */
            for (unsigned run = 0u; run < RUNS; ++run) {
                drive->reset(state[run], knobs);
            }
        }
        for (size_t i = 0u; i < frames; ++i) {
            const float wave = 0.4f * sinf((float)(block * FRAMES + i) * 0.031f) + 0.05f * noise();
            const float left = input == SILENCE || input == NEGATIVE_ZERO ? 0.0f : wave;
            const float right = input == STEREO ? 0.7f * wave + 0.1f * noise() : input == NEGATIVE_ZERO ? -0.0f : left;

            audio[TESTED][2u * i] = audio[LEFT][2u * i] = left;
            audio[TESTED][2u * i + 1u] = audio[RIGHT][2u * i + 1u] = right;
            audio[LEFT][2u * i + 1u] = left + 0.25f;
            audio[RIGHT][2u * i] = right + 0.25f;
        }
        for (unsigned run = 0u; run < RUNS; ++run) {
            drive->process(state[run], knobs, audio[run], frames, true);
        }
        for (size_t i = 0u; i < frames; ++i) {
            if (memcmp(&audio[TESTED][2u * i], &audio[LEFT][2u * i], sizeof(float)) != 0 ||
                memcmp(&audio[TESTED][2u * i + 1u], &audio[RIGHT][2u * i + 1u], sizeof(float)) != 0) {
                fprintf(stderr, "%s: block %u, frame %zu differs\n", drive->short_name, block, i);
                exit(1);
            }
            loudest = fmaxf(loudest, fabsf(audio[TESTED][2u * i]));
        }
    }
    assert(loudest > 0.01f);
    for (unsigned run = 0u; run < RUNS; ++run) {
        free(state[run]);
    }
}

static void test_sides(void)
{
    float audio[4] = {0.5f, 0.5f, 0.0f, 0.0f};
    float left[2] = {1.0f, 2.0f}, right[2] = {1.0f, 3.0f};
    bool follows = false;

    assert(gp100_circuit_sides(&follows, left, right, sizeof(left), audio, 2u) == 2u); /* the states differ */
    right[1] = 2.0f;
    assert(gp100_circuit_sides(&follows, left, right, sizeof(left), audio, 2u) == 1u);
    left[0] = 7.0f; /* the left side went on alone */
    assert(gp100_circuit_sides(&follows, left, right, sizeof(left), audio, 2u) == 1u);
    assert(right[0] == 1.0f);
    audio[3] = -0.0f; /* not the same bits */
    assert(gp100_circuit_sides(&follows, left, right, sizeof(left), audio, 2u) == 2u);
    assert(!follows && right[0] == 7.0f && right[1] == 2.0f);
}

int main(void)
{
    test_sides();
    for (size_t i = 0u; i < sizeof(drives) / sizeof(drives[0]); ++i) {
        test_drive(drives[i]);
    }
    return 0;
}
