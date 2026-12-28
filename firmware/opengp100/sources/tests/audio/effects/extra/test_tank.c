#include "audio/effects/extra/tank.h"

#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* The block-wise work on long lines against the same thing written sample by sample, bit for bit: any size of the ring, any delay, any
 * block, from an empty line on, so that the ring's end falls everywhere in a block. */

enum { LONGEST = 700, FRAMES = 64 };

typedef struct plain {
    uint32_t next, filled, size;
    float samples[LONGEST];
} plain_t;

static uint32_t seed = 1u;

static uint32_t next_random(uint32_t below)
{
    seed = seed * 1664525u + 1013904223u;
    return (seed >> 8) % below;
}

static float noise(void)
{
    return (float)next_random(1u << 20) * 0x1p-19f - 1.0f;
}

static float plain_read(const plain_t *line, uint32_t back)
{
    return back <= line->filled ? line->samples[(line->next + line->size - back) % line->size] : 0.0f;
}

static void plain_write(plain_t *line, float value)
{
    line->samples[line->next] = value;
    line->next = (line->next + 1u) % line->size;
    line->filled += line->filled < line->size ? 1u : 0u;
}

static void same(const float *a, const float *b, size_t count, const char *what)
{
    if (memcmp(a, b, count * sizeof(*a)) != 0) {
        fprintf(stderr, "%s differs\n", what);
        exit(1);
    }
}

static void test_line(uint32_t size)
{
    static float samples[3][LONGEST];
    static plain_t plain[3];
    gp100_extra_line_t line[3];
    const uint32_t delay = size > FRAMES ? FRAMES + next_random(size - FRAMES + 1u) : size;
    const uint32_t most = size < FRAMES ? size : FRAMES;
    float at = (float)delay;

    memset(plain, 0, sizeof(plain));
    for (unsigned i = 0u; i < 3u; ++i) {
        plain[i].size = size;
        gp100_extra_line_reset(&line[i]);
        for (size_t k = 0u; k < LONGEST; ++k) {
            samples[i][k] = 1.0e6f; /* what was not written since the reset must not be heard */
        }
    }
    for (unsigned block = 0u; block < 60u; ++block) {
        const size_t frames = block % 3u == 0u ? 1u + next_random(most) : most;
        float in[FRAMES], out[FRAMES], wanted[FRAMES];

        for (size_t i = 0u; i < frames; ++i) {
            in[i] = noise();
            out[i] = wanted[i] = noise();
            plain_write(&plain[0], in[i]);
        }
        gp100_tank_write(&line[0], samples[0], size, in, frames);
        if (frames < size) {
            const uint32_t tap = next_random(size - (uint32_t)frames + 1u);
            for (size_t i = 0u; i < frames; ++i) {
                wanted[i] += 0.7f * plain_read(&plain[0], tap + (uint32_t)(frames - i));
            }
            gp100_tank_add(&line[0], samples[0], size, tap, 0.7f, out, frames);
            same(out, wanted, frames, "gp100_tank_add");
        }

        for (size_t i = 0u; i < frames; ++i) {
            const float old = plain_read(&plain[1], delay);
            const float now = in[i] - 0.6f * old;
            out[i] = in[i];
            wanted[i] = 0.6f * now + old;
            plain_write(&plain[1], now);
        }
        gp100_tank_allpass(&line[1], samples[1], size, delay, 0.6f, out, frames);
        same(out, wanted, frames, "gp100_tank_allpass");

        if (size > 2u * FRAMES + 4u) {
            const float to = (float)(FRAMES + next_random(size - FRAMES - 2u)) + 0.25f;
            const float slope = (to - at) / (float)frames;
            float from = at < (float)(size - 2u) ? at : (float)(size - 2u);

            at = from;
            for (size_t i = 0u; i < frames; ++i) {
                const uint32_t whole = (uint32_t)from;
                const float part = from - (float)whole;
                const float newer = plain[2].samples[(plain[2].next + size - whole) % size];
                const float older = plain[2].samples[(plain[2].next + size - whole - 1u) % size];
                const float old = whole < plain[2].filled ? newer + part * (older - newer) : 0.0f;
                const float now = in[i] - 0.6f * old;
                out[i] = in[i];
                wanted[i] = 0.6f * now + old;
                plain_write(&plain[2], now);
                from += slope;
            }
            gp100_tank_allpass_moving(&line[2], samples[2], size, at, to, 0.6f, out, frames);
            same(out, wanted, frames, "gp100_tank_allpass_moving");
            at = to;
        }
    }
}

int main(void)
{
    for (uint32_t size = 37u; size <= LONGEST; ++size) {
        test_line(size);
    }
    return 0;
}
