/* Bench driver for the cabinets, which driver.c leaves out: made-up impulses instead of the flash, 400 blocks per case, VOL turned
 * and the block switched off and on again on the way. Cases 0 .. 5: VOL alone (must not change). 6 and up: the knobs of
 * cab/cabinet_shape.h, when the build has them. Hash of the output as in driver.c. */
#include "audio/effects/cab/cabinet.h"
#include "audio/effects/effect_catalog.h"
#include "audio/effects/effect_processor.h"
#include <stdint.h>
#include <string.h>

#define FRAMES 64u
#define BLOCKS 400u

typedef struct { uint32_t family, algorithm, hash, status, processed; } result_t;
volatile result_t g_results[32];
volatile uint32_t g_result_count;
static uint8_t s_arena[256u * 1024u] __attribute__((aligned(32)));
static gp100_effect_processor_t s_processor;
static float s_audio[FRAMES * 2u];

void __attribute__((noinline)) bench_mark(uint32_t id) { __asm volatile("" ::"r"(id) : "memory"); }
void __attribute__((noinline)) bench_done(void) { __asm volatile("" ::: "memory"); }

static uint32_t next(uint32_t *seed) { *seed = *seed * 1664525u + 1013904223u; return *seed; }

/* A record made from its place in the flash: noise that dies away, some shorter than others. */
static bool read_asset(void *context, uint32_t flash_offset, uint8_t *destination, size_t size)
{
    uint32_t seed = flash_offset;
    const uint32_t taps = 300u + next(&seed) % 725u;
    (void)context;
    memset(destination, 0, size);
    for (uint32_t i = 0u; i < taps && 32u + 4u * i + 4u <= size; ++i) {
        const float fade = (float)(taps - i) / (float)taps;
        const int32_t tap = (int32_t)((float)((int32_t)next(&seed) >> 9) * fade * fade * fade);
        memcpy(destination + GP100_CABINET_NAME_SIZE + GP100_CABINET_RESERVED_SIZE + 4u * i, &tap, 4u);
    }
    return true;
}

int main(void)
{
    /* cabinet, then the knobs after VOL */
    static const float cases[][9] = {
        {0}, {7}, {13}, {21}, {39}, {45},
        {7, 40, 0, 0, 0, 0, 0, 0, 0},           /* 6: one filter */
        {7, 40, 30, 20, 50, 0, 0, 0, 0},        /* 7: all of them */
        {7, 0, 0, 0, 0, 14, 0, 0, 0},           /* 8: second cabinet */
        {7, 0, 0, 0, 0, 14, 10, 80, 0},         /* 9: spread */
        {7, 0, 0, 0, 0, 0, 0, 0, 50},           /* 10: room */
        {7, 40, 30, 20, 50, 14, 10, 80, 50},    /* 11: everything */
    };
    const uint32_t count = gp100_effect_parameter_count(GP100_EFFECT_CABINET, 0u) > 1u ? 12u : 6u;

    for (uint32_t id = 0u; id < count; ++id) {
        volatile result_t *r = &g_results[id];
        gp100_effect_slot_state_t slot;
        uint32_t seed = 99u + id;
        r->family = GP100_EFFECT_CABINET;
        r->algorithm = id;
        r->hash = 2166136261u;
        gp100_effect_processor_reset(&s_processor);
        memset(s_arena, 0, sizeof(s_arena));
        memset(&slot, 0, sizeof(slot));
        slot.enabled = slot.algorithm_loaded = true;
        slot.algorithm_index = (uint16_t)cases[id][0];
        slot.family = GP100_EFFECT_CABINET;
        slot.parameters[1] = 50.0f;
        for (uint32_t k = 1u; k < 9u; ++k) slot.parameters[1u + k] = cases[id][k];
        gp100_effect_processor_set_asset_reader(&s_processor, read_asset, NULL);
        if (gp100_effect_processor_state_size(GP100_EFFECT_CABINET) > sizeof(s_arena) ||
            !gp100_effect_processor_bind(&s_processor, GP100_EFFECT_CABINET, s_arena) ||
            !gp100_effect_processor_prepare_slot(&s_processor, GP100_EFFECT_CABINET, &slot)) {
            r->status = 0xE1;
            continue;
        }
        for (uint32_t b = 0u; b < BLOCKS; ++b) {
            if (b % 50u == 20u) slot.parameters[1] = (float)(next(&seed) % 100u);
            slot.enabled = b < 200u || b >= 210u;
            for (uint32_t i = 0u; i < FRAMES; ++i) {
                s_audio[2u * i] = s_audio[2u * i + 1u] = (float)((int32_t)next(&seed) >> 8) / 8388608.0f * (b % 4u ? 0.3f : 0.01f);
            }
            if (b == 300u) bench_mark(id * 2u);
            const gp100_effect_processor_result_t result =
                gp100_effect_processor_process(&s_processor, GP100_EFFECT_CABINET, &slot, s_audio, FRAMES);
            if (b == 300u) bench_mark(id * 2u + 1u);
            r->status |= 1u << (uint32_t)result;
            r->processed += result == GP100_EFFECT_PROCESSOR_PROCESSED;
            uint32_t h = r->hash;
            for (size_t k = 0u; k < sizeof(s_audio); ++k) { h ^= ((const uint8_t *)s_audio)[k]; h *= 16777619u; }
            r->hash = h;
        }
    }
    g_result_count = count;
    bench_done();
    for (;;) {}
}
