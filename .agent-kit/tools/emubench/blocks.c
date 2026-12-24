/* Per-block driver: runs ONE algorithm for many blocks on a test tone, one bench mark per block, so run.py reports the
 * instructions of every block (the worst block is what the chain limit must cover). Built by emubench.py --blocks. */
#include "audio/effects/effect_processor.h"
#include "audio/effects/effect_catalog.h"
#include <math.h>
#include <stdint.h>
#include <string.h>
#ifndef FAMILY
#define FAMILY 0
#endif
#ifndef ALGORITHM
#define ALGORITHM 10
#endif
#define FRAMES 64u
#ifndef BLOCKS
#define BLOCKS 200u
#endif
typedef struct { uint32_t family, algorithm, hash, status, processed; } result_t;
volatile result_t g_results[BLOCKS];
volatile uint32_t g_result_count;
static uint8_t s_arena[3u * 1024u * 1024u] __attribute__((aligned(32)));
static gp100_effect_processor_t s_processor;
static float s_audio[FRAMES * 2u];
static uint32_t s_rng = 12345u;
static uint32_t rng(void) { s_rng = s_rng * 1664525u + 1013904223u; return s_rng; }
/* the pedal bench's signal (hwbench/firmware/hw_bench.c): two triangles, a level step every 3 blocks, a little noise */
static float bench_signal_at(uint32_t n, uint32_t channel)
{
    static const float level[4] = {0.05f, 0.2f, 0.5f, 0.9f};
    float phase1 = (float)((n * 7u) % 400u) / 400.f;
    float phase2 = (float)((n * 3u + channel * 50u) % 441u) / 441.f;
    float tri1 = phase1 < .5f ? 4.f * phase1 - 1.f : 3.f - 4.f * phase1;
    float tri2 = phase2 < .5f ? 4.f * phase2 - 1.f : 3.f - 4.f * phase2;
    float noise = ((float)(rng() >> 9) / 8388608.f - .5f) * .02f;
    return level[(n / (FRAMES * 3u)) & 3u] * (.7f * tri1 + .3f * tri2) + noise;
}
/* GLIDE: like the pedal bench's glide phase, new random knobs every 8 blocks */
static void set_knobs(gp100_effect_family_t family, gp100_effect_slot_state_t *slot, int random)
{
    for (size_t i = 0; i < gp100_effect_parameter_count(family, ALGORITHM); ++i) {
        gp100_parameter_rule_t rule;
        if (!gp100_effect_parameter_rule(family, ALGORITHM, i, slot->parameters, &rule)) continue;
        float value = rule.default_value;
        if (random) {
            uint32_t span = (uint32_t)(rule.maximum - rule.minimum) + 1u;
            value = rule.minimum + (float)(rng() % (span ? span : 1u));
        }
        (void)gp100_effect_apply_parameter_change(family, ALGORITHM, i, value, slot->parameters, NULL);
    }
}
void __attribute__((noinline)) bench_mark(uint32_t id) { __asm volatile("" ::"r"(id) : "memory"); }
void __attribute__((noinline)) bench_done(void) { __asm volatile("" ::: "memory"); }
int main(void)
{
    gp100_effect_family_t family = (gp100_effect_family_t)FAMILY;
    gp100_effect_slot_state_t slot;
    uint32_t n = 0;
    memset(&slot, 0, sizeof(slot));
    slot.enabled = true; slot.algorithm_loaded = true; slot.algorithm_index = ALGORITHM; slot.family = family;
    set_knobs(family, &slot, 0);
    gp100_effect_processor_reset(&s_processor);
    if (!gp100_effect_processor_bind(&s_processor, family, s_arena) || !gp100_effect_processor_set_tempo_bpm(&s_processor, 120) ||
        !gp100_effect_processor_prepare_slot(&s_processor, family, &slot)) { g_result_count = 0; bench_done(); for (;;) {} }
    for (uint32_t b = 0; b < BLOCKS; ++b) {
#ifdef GLIDE
        if (b % 8u == 0u) set_knobs(family, &slot, 1);
        for (uint32_t i = 0; i < FRAMES; ++i, ++n) {
            s_audio[2u * i] = bench_signal_at(n, 0);
            s_audio[2u * i + 1u] = bench_signal_at(n, 1);
        }
#else
        for (uint32_t i = 0; i < FRAMES; ++i, ++n) {
            /* a plucked-string-like tone: 196 Hz with two partials, decaying and re-struck every 0.5 s */
            float t = (float)(n % 22050u) / 44100.f;
            float v = expf(-3.f * t) * (0.5f * sinf(6.2831853f * 196.f * (float)n / 44100.f) +
                                        0.2f * sinf(6.2831853f * 392.f * (float)n / 44100.f));
            s_audio[2u * i] = s_audio[2u * i + 1u] = v;
        }
#endif
        bench_mark(2u * b);
        (void)gp100_effect_processor_process(&s_processor, family, &slot, s_audio, FRAMES);
        bench_mark(2u * b + 1u);
        g_results[b].family = FAMILY; g_results[b].algorithm = b; g_results[b].hash = 0; g_results[b].status = 0;
        g_results[b].processed = 1;
    }
    g_result_count = BLOCKS;
    bench_done();
    for (;;) {}
}
