/* Host tool for levels.py: which knobs of an effect only change its volume, and does the effect treat a loud and a soft sound alike?
 *
 *   levels SOUND.f32 PART PARTS     (mono float32 at 44.1 kHz, peak 0.25; every PARTS-th algorithm from PART on)
 *
 * One JSON object per line and algorithm. "linear" = what is left (dB) when the output for a four times louder input, divided by four, is taken from
 * the output: the worst of all knobs at their defaults and each one at five places. Per knob: "rest" = what is left of the output with the knob
 * at its end after taking away the output with its default, times the best factor; for knobs that seem to change only the volume it is the
 * worst of the loud input and every other knob at both ends, and "gain" = the factors at 0, 1/20 ... 20/20 of its range against the default. */
#include "audio/effects/effect_catalog.h"
#include "audio/effects/effect_processor.h"

#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define FRAMES 64u
#define SKIP 22050u
#define POINTS 20

static float *g_in;
static size_t g_frames;

static int g_other = -1;          /* one more knob that is not at its default */
static float g_other_value;

/* knob < 0: all defaults */
static int run(gp100_effect_family_t fam, size_t a, int knob, float value, float scale, void *arena, size_t bytes, float *out)
{
    static gp100_effect_processor_t processor;
    gp100_effect_slot_state_t slot;
    size_t k, n;

    memset(arena, 0, bytes);
    memset(&processor, 0, sizeof(processor));
    gp100_effect_processor_reset(&processor);
    memset(&slot, 0, sizeof(slot));
    slot.enabled = slot.algorithm_loaded = true;
    slot.algorithm_index = (uint16_t)a;
    slot.family = fam;
    for (k = 0; k < gp100_effect_parameter_count(fam, a); ++k) {
        gp100_parameter_rule_t rule;
        if (gp100_effect_parameter_rule(fam, a, k, slot.parameters, &rule)) {
            (void)gp100_effect_apply_parameter_change(fam, a, k, rule.default_value, slot.parameters, NULL);
        }
    }
    if (g_other >= 0 && !gp100_effect_apply_parameter_change(fam, a, (size_t)g_other, g_other_value, slot.parameters, NULL)) return 0;
    if (knob >= 0 && !gp100_effect_apply_parameter_change(fam, a, (size_t)knob, value, slot.parameters, NULL)) return 0;
    if (!gp100_effect_processor_bind(&processor, fam, arena) || !gp100_effect_processor_set_tempo_bpm(&processor, 120) ||
        !gp100_effect_processor_prepare_slot(&processor, fam, &slot)) return 0;
    for (n = 0; n + FRAMES <= g_frames; n += FRAMES) {
        for (k = 0; k < FRAMES; ++k) out[2u * (n + k)] = out[2u * (n + k) + 1u] = g_in[n + k] * scale;
        if (gp100_effect_processor_process(&processor, fam, &slot, out + 2u * n, FRAMES) != GP100_EFFECT_PROCESSOR_PROCESSED) return 0;
    }
    return 1;
}

/* What is left of y after x * times is taken away, in dB */
static double against(const float *x, const float *y, float times)
{
    double left = 0, all = 0;
    for (size_t i = 2u * SKIP; i < 2u * (g_frames - g_frames % FRAMES); ++i) {
        const double d = (double)y[i] - (double)x[i] * times;
        left += d * d;
        all += (double)y[i] * y[i] + 1e-14;
    }
    return 10 * log10(fmax(left / all, 1e-14));
}

/* y = factor * x + rest */
static double fit(const float *x, const float *y, double *rest)
{
    double xx = 0, xy = 0, yy = 0, g, r;
    for (size_t i = 2u * SKIP; i < 2u * (g_frames - g_frames % FRAMES); ++i) {
        xx += (double)x[i] * x[i];
        xy += (double)x[i] * y[i];
        yy += (double)y[i] * y[i];
    }
    g = xx > 0 ? xy / xx : 0;
    r = yy > 1e-9 ? (yy - g * xy) / yy : xx > 1e-9 ? 1 : 0;       /* both silent: nothing is left */
    *rest = 10 * log10(r > 1e-14 ? r : 1e-14);
    return g;
}

static int rule_of(gp100_effect_family_t family, size_t a, size_t k, gp100_parameter_rule_t *rule)
{
    float parameters[64] = {0};
    for (size_t j = 0; j < gp100_effect_parameter_count(family, a); ++j) {
        if (gp100_effect_parameter_rule(family, a, j, parameters, rule)) {
            (void)gp100_effect_apply_parameter_change(family, a, j, rule->default_value, parameters, NULL);
        }
    }
    return gp100_effect_parameter_rule(family, a, k, parameters, rule);
}

int main(int argc, char **argv)
{
    FILE *f = argc == 4 ? fopen(argv[1], "rb") : NULL;
    int part, parts, count = 0;
    if (!f) return 2;
    fseek(f, 0, SEEK_END);
    g_frames = (size_t)ftell(f) / 4u;
    rewind(f);
    g_in = malloc(g_frames * 4u);
    if (fread(g_in, 4, g_frames, f) != g_frames) return 2;
    part = atoi(argv[2]);
    parts = atoi(argv[3]);
    float *base = malloc(g_frames * 8u), *out = malloc(g_frames * 8u), *one = malloc(g_frames * 8u);
    for (int fam = 0; fam < (int)GP100_EFFECT_FAMILY_COUNT; ++fam) {
        for (size_t a = 0; a < 128u; ++a) {
            const gp100_effect_family_t family = (gp100_effect_family_t)fam;
            double rest, g;
            if (!gp100_effect_available(family, a) || count++ % parts != part) continue;
            const size_t bytes = gp100_effect_processor_state_size_for(family, a), knobs = gp100_effect_parameter_count(family, a);
            void *memory = malloc(bytes + 128u), *arena = (void *)(((uintptr_t)memory + 63u) / 64u * 64u);
            if (!run(family, a, -1, 0, 1, arena, bytes, base)) {
                printf("{\"family\":%d,\"index\":%zu,\"failed\":true}\n", fam, a);
                free(memory);
                continue;
            }
            gp100_parameter_rule_t rule, other;
            double linear = run(family, a, -1, 0, 4, arena, bytes, out) ? against(base, out, 4) : 0, factor;
            for (size_t k = 0; k < knobs; ++k) {
                if (!rule_of(family, a, k, &rule)) continue;
                for (int step = 0; step < 5; ++step) {
                    const float value = rule.minimum + (rule.maximum - rule.minimum) * (float)step / 4;
                    if (!run(family, a, (int)k, value, 1, arena, bytes, one) || !run(family, a, (int)k, value, 4, arena, bytes, out)) continue;
                    linear = fmax(linear, against(one, out, 4));
                }
            }
            printf("{\"family\":%d,\"index\":%zu,\"linear\":%.1f,\"knobs\":[", fam, a, linear);
            for (size_t k = 0; k < knobs; ++k) {
                if (!rule_of(family, a, k, &rule)) continue;
                g = run(family, a, (int)k, rule.maximum, 1, arena, bytes, out) ? fit(base, out, &rest) : (rest = 0, 0);
                const int pure = rest < -40 && fabs(g - 1) > .02;
                double worst = rest, spread = 0;
                if (pure) {
                    if (run(family, a, -1, 0, 4, arena, bytes, one) && run(family, a, (int)k, rule.maximum, 4, arena, bytes, out)) {
                        factor = fit(one, out, &rest);
                        worst = fmax(worst, rest);
                        spread = fmax(spread, fabs(20 * log10(factor / g)));
                    }
                    for (size_t j = 0; j < knobs; ++j) {
                        if (j == k || !rule_of(family, a, j, &other)) continue;
                        for (int end = 0; end < 2; ++end) {
                            g_other = (int)j;
                            g_other_value = end ? other.maximum : other.minimum;
                            if (run(family, a, -1, 0, 1, arena, bytes, one) && run(family, a, (int)k, rule.maximum, 1, arena, bytes, out)) {
                                factor = fit(one, out, &rest);
                                worst = fmax(worst, rest);
                                if (factor > 0) spread = fmax(spread, fabs(20 * log10(factor / g)));
                            }
                            g_other = -1;
                        }
                    }
                    rest = worst;
                }
                printf("%s{\"knob\":%zu,\"min\":%g,\"max\":%g,\"default\":%g,\"rest\":%.1f,\"end\":%.4f,\"spread\":%.2f", k ? "," : "", k, rule.minimum, rule.maximum,
                       rule.default_value, rest, g, spread);
                if (pure) {
                    printf(",\"gain\":[");
                    for (int p = 0; p <= POINTS; ++p) {
                        g = run(family, a, (int)k, rule.minimum + (rule.maximum - rule.minimum) * (float)p / POINTS, 1, arena, bytes, out)
                            ? fit(base, out, &rest) : 0;
                        printf("%s%.4f", p ? "," : "", g);
                    }
                    printf("]");
                }
                printf("}");
            }
            printf("]}\n");
            fflush(stdout);
            free(memory);
        }
    }
    return 0;
}
