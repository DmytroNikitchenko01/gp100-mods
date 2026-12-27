/* Bench driver: runs every effect algorithm through gp100_effect_processor on a fixed signal, hashes the output.
 * Built against a given libgp100_core.a and run in Unicorn (run.py). */
#include "audio/effects/effect_processor.h"
#include "audio/effects/effect_catalog.h"
#include <stdint.h>
#include <string.h>

#define FRAMES 64u
#define BLOCKS 12u
#define MAX_RESULTS 256u

typedef struct { uint32_t family, algorithm, hash, status, processed; } result_t;
volatile result_t g_results[MAX_RESULTS];
volatile uint32_t g_result_count;
volatile uint32_t g_only = UINT32_MAX;     /* alone.py: run this one only, with the same seed */
static uint8_t s_arena[3u * 1024u * 1024u] __attribute__((aligned(32)));
static gp100_effect_processor_t s_processor;
static float s_audio[FRAMES * 2u];

void __attribute__((noinline)) bench_mark(uint32_t id) { __asm volatile("" ::"r"(id) : "memory"); }
void __attribute__((noinline)) bench_done(void) { __asm volatile("" ::: "memory"); }

static uint32_t s_rng = 12345u;
static uint32_t rng(void) { s_rng = s_rng * 1664525u + 1013904223u; return s_rng; }

static float signal_at(uint32_t n, uint32_t channel)
{
    /* Two partials plus a little noise; level steps up over the run so drives see light and heavy input. */
    static const float level[4] = {0.05f, 0.2f, 0.5f, 0.9f};
    float phase1 = (float)((n * 7u) % 400u) / 400.f;           /* ~771 Hz */
    float phase2 = (float)((n * 3u + channel * 50u) % 441u) / 441.f;
    float tri1 = phase1 < .5f ? 4.f * phase1 - 1.f : 3.f - 4.f * phase1;
    float tri2 = phase2 < .5f ? 4.f * phase2 - 1.f : 3.f - 4.f * phase2;
    float noise = ((float)(rng() >> 9) / 8388608.f - .5f) * .02f;
    return level[(n / (FRAMES * 3u)) & 3u] * (.7f * tri1 + .3f * tri2) + noise;
}

static void set_parameters(gp100_effect_family_t family, size_t algorithm, gp100_effect_slot_state_t *slot, int random)
{
    size_t count = gp100_effect_parameter_count(family, algorithm);
    for (size_t i = 0; i < count; ++i) {
        gp100_parameter_rule_t rule;
        if (!gp100_effect_parameter_rule(family, algorithm, i, slot->parameters, &rule)) continue;
        float value = rule.default_value;
        if (random) {
            uint32_t span = (uint32_t)(rule.maximum - rule.minimum) + 1u;
            value = rule.minimum + (float)(rng() % (span ? span : 1u));
        }
        (void)gp100_effect_apply_parameter_change(family, algorithm, i, value, slot->parameters, NULL);
    }
}

int main(void)
{
    uint32_t n = 0;
    uint32_t id = 0;
    /* Our own effects (audio/effects/extra) come last: they must not shift the seeds of the others. */
    for (uint32_t run = 0; run < 2u * ((uint32_t)GP100_EFFECT_REVERB + 1u); ++run) {
        const uint32_t f = run % ((uint32_t)GP100_EFFECT_REVERB + 1u);
        const int extras = run > (uint32_t)GP100_EFFECT_REVERB;
        gp100_effect_family_t family = (gp100_effect_family_t)f;
        if (family == GP100_EFFECT_CABINET) continue;                 /* needs flash assets */
        size_t algorithms = gp100_effect_algorithm_count(family);
        for (size_t a = 0; a < algorithms && id < MAX_RESULTS; ++a) {
#ifdef GP100_USER_FX_COUNT   /* the player's own effects: empty here, and they would shift the seeds of what follows */
            if (family == GP100_EFFECT_MODULATION && a >= GP100_MODULATION_USER_FX &&
                a < GP100_MODULATION_USER_FX + GP100_USER_FX_COUNT) continue;
#endif
#ifdef GP100_EXTRA_EFFECT_COUNT
            if ((a >= algorithms - gp100_extra_count(family)) != (extras != 0)) continue;
#else
            if (extras) continue;
#endif
            if (!gp100_effect_available(family, a) || gp100_effect_algorithm_is_user_slot(family, a)) continue;
            if (g_only != UINT32_MAX && g_only != id) { ++id; continue; }
            size_t bytes = gp100_effect_processor_state_size_for(family, a);
            volatile result_t *r = &g_results[id];
            r->family = f; r->algorithm = (uint32_t)a; r->hash = 2166136261u; r->status = 0; r->processed = 0;
            if (bytes > sizeof(s_arena)) { r->status = 0xEE; ++id; continue; }
            gp100_effect_processor_reset(&s_processor);
            memset(s_arena, 0, bytes);
            gp100_effect_slot_state_t slot;
            memset(&slot, 0, sizeof(slot));
            slot.enabled = true; slot.algorithm_loaded = true; slot.algorithm_index = (uint16_t)a;
            slot.family = family; slot.instance_id = 0;
            set_parameters(family, a, &slot, 0);
            if (!gp100_effect_processor_bind(&s_processor, family, s_arena) ||
                !gp100_effect_processor_set_tempo_bpm(&s_processor, 120) ||
                !gp100_effect_processor_prepare_slot(&s_processor, family, &slot)) {
                r->status = 0xE1; ++id; continue;
            }
            s_rng = 12345u + id;
            n = 0;
            bench_mark(id * 2u);
            for (uint32_t b = 0; b < BLOCKS; ++b) {
                if (b == 4u || b == 8u) set_parameters(family, a, &slot, 1);   /* new knob values mid-run */
                for (uint32_t i = 0; i < FRAMES; ++i, ++n) {
                    s_audio[i * 2u] = signal_at(n, 0);
                    s_audio[i * 2u + 1u] = signal_at(n, 1);
                }
                gp100_effect_processor_result_t res =
                    gp100_effect_processor_process(&s_processor, family, &slot, s_audio, FRAMES);
                r->status |= 1u << (uint32_t)res;
                if (res == GP100_EFFECT_PROCESSOR_PROCESSED) r->processed++;
                uint32_t h = r->hash;
                const uint8_t *bytes8 = (const uint8_t *)s_audio;
                for (size_t k = 0; k < sizeof(s_audio); ++k) { h ^= bytes8[k]; h *= 16777619u; }
                r->hash = h;
            }
            bench_mark(id * 2u + 1u);
            ++id;
        }
    }
    g_result_count = id;
    bench_done();
    for (;;) {}
}
