/* The Test Drive's car (audio/engine/car_engine.c): the guitar fades out, the engine stays bounded and stops.
 * The engine keeps its state between calls, so the steps below run in order. */
#include "audio/engine/car_engine.h"

#include <math.h>
#include <stdio.h>
#include <string.h>

#define CHECK(condition) do { if (!(condition)) { fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #condition); return 1; } } while (0)

#define BLOCK 64u
#define RATE 44100.0f

static float audio[2u * BLOCK];

static void block(float level)
{
    for (size_t i = 0u; i < 2u * BLOCK; ++i) {
        audio[i] = level;
    }
    gp100_car_engine_add(audio, BLOCK);
}

/* Runs `seconds` of silence through; returns the loudest sample, or -1 if any was not a number. */
static float run(float seconds)
{
    float peak = 0.0f;
    for (size_t n = (size_t)(seconds * RATE) / BLOCK; n != 0u; --n) {
        block(0.0f);
        for (size_t i = 0u; i < 2u * BLOCK; ++i) {
            if (!isfinite(audio[i])) {
                return -1.0f;
            }
            peak = fmaxf(peak, fabsf(audio[i]));
        }
    }
    return peak;
}

int main(void)
{
    /* Never started: not a bit changes. */
    CHECK(!gp100_car_engine_active());
    for (size_t i = 0u; i < 2u * BLOCK; ++i) {
        audio[i] = i % 3u == 0u ? -0.0f : 0.7f * sinf((float)i);
    }
    float before[2u * BLOCK];
    memcpy(before, audio, sizeof(audio));
    gp100_car_engine_add(audio, BLOCK);
    CHECK(memcmp(before, audio, sizeof(audio)) == 0);
    gp100_car_engine_add(NULL, BLOCK);

    /* The guitar is gone in 30 ms, without a step. */
    gp100_car_engine_mute_guitar(true);
    CHECK(gp100_car_engine_active());
    float last = 0.5f;
    for (size_t n = 0u; n < (size_t)(0.05f * RATE) / BLOCK; ++n) {
        block(0.5f);
        for (size_t i = 0u; i < BLOCK; ++i) {
            CHECK(audio[2u * i] >= 0.0f && audio[2u * i] <= last && last - audio[2u * i] < 0.001f);
            last = audio[2u * i];
        }
    }
    CHECK(last == 0.0f && gp100_car_engine_rpm() == 0.0f);

    /* Started with the foot still down: it cranks, fires and idles, and does not rev. */
    gp100_car_engine_set_pedal(1.0f);
    gp100_car_engine_switch(true);
    CHECK(gp100_car_engine_cranking());
    float peak = run(0.4f);
    CHECK(peak > 0.01f && peak < 0.9f && gp100_car_engine_cranking());
    CHECK(run(0.4f) >= 0.0f && !gp100_car_engine_cranking());
    CHECK(run(0.6f) >= 0.0f);                                   /* 1.0 s after the first firing: still waiting */
    CHECK(gp100_car_engine_rpm() < 2300.0f);
    CHECK(run(2.0f) >= 0.0f);                                   /* 1.2 s are over: the foot counts */
    CHECK(gp100_car_engine_rpm() > 6000.0f);
    peak = run(1.0f);
    CHECK(peak > 0.02f && peak < 0.9f);                         /* flat out, and bounded */
    gp100_car_engine_set_pedal(-3.0f);
    CHECK(run(4.0f) >= 0.0f && fabsf(gp100_car_engine_rpm() - GP100_CAR_ENGINE_IDLE_RPM) < 200.0f);

    /* Off: it runs down and falls silent; the guitar stays out until the screen closes. */
    gp100_car_engine_switch(false);
    CHECK(run(3.0f) >= 0.0f && run(0.5f) == 0.0f && gp100_car_engine_rpm() == 0.0f);
    CHECK(gp100_car_engine_active());
    block(0.5f);
    CHECK(audio[0] == 0.0f);

    /* A second start, where the foot lifts before it revs. */
    gp100_car_engine_set_pedal(1.0f);
    gp100_car_engine_switch(true);
    CHECK(run(0.2f) >= 0.0f);
    gp100_car_engine_set_pedal(0.0f);
    CHECK(run(0.1f) >= 0.0f);
    gp100_car_engine_set_pedal(1.0f);
    CHECK(run(1.0f) >= 0.0f && gp100_car_engine_rpm() > 3000.0f);   /* revs well before the 1.2 s */

    /* Closing the screen: the guitar comes back without a step, then nothing is left to do. */
    gp100_car_engine_switch(false);
    CHECK(run(4.0f) >= 0.0f);
    gp100_car_engine_mute_guitar(false);
    last = 0.0f;
    for (size_t n = 0u; n < (size_t)(0.05f * RATE) / BLOCK; ++n) {
        block(0.5f);
        for (size_t i = 0u; i < BLOCK; ++i) {
            CHECK(audio[2u * i] >= last && audio[2u * i] - last < 0.001f);
            last = audio[2u * i];
        }
    }
    CHECK(last == 0.5f);
    CHECK(!gp100_car_engine_active());
    block(0.5f);
    CHECK(audio[0] == 0.5f && audio[2u * BLOCK - 1u] == 0.5f);
    return 0;
}
