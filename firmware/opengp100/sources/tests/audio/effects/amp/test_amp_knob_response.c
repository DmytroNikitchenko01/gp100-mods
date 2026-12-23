/* Every amp: a knob turned from 10 % to 90 % of its range at once must
 * bring the output within 1 dB of a run that had the knob at 90 % all
 * along, from 70 ms after the turn on. UK 900 glides once per block and
 * is not covered. */
#include "audio/effects/effect_catalog.h"
#include "audio/effects/effect_processor.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define FRAMES 64u
#define BEFORE 207u /* blocks, 0.3 s */
#define AFTER 276u  /* blocks, 0.4 s */
#define WINDOW 256u
#define FROM 3072u /* samples after the turn, 70 ms */

static gp100_effect_processor_t processor;
static gp100_effect_slot_state_t slot;
static void *arena;
static size_t algorithm, position;
static float turned[AFTER * FRAMES], reference[AFTER * FRAMES];

static void set_knob(size_t index, float value)
{
    (void)gp100_effect_apply_parameter_change(GP100_EFFECT_AMPLIFIER,
                                              algorithm, index, value,
                                              slot.parameters, NULL);
}

static int start(size_t knob, float value)
{
    size_t k;
    gp100_effect_processor_reset(&processor);
    memset(arena, 0,
           gp100_effect_processor_state_size_for(GP100_EFFECT_AMPLIFIER,
                                                 algorithm));
    memset(&slot, 0, sizeof(slot));
    slot.enabled = true;
    slot.algorithm_loaded = true;
    slot.algorithm_index = (uint16_t)algorithm;
    slot.family = GP100_EFFECT_AMPLIFIER;
    for (k = 0u;
         k < gp100_effect_parameter_count(GP100_EFFECT_AMPLIFIER, algorithm);
         ++k) {
        gp100_parameter_rule_t rule;
        if (gp100_effect_parameter_rule(GP100_EFFECT_AMPLIFIER, algorithm, k,
                                        slot.parameters, &rule))
            set_knob(k, rule.default_value);
    }
    set_knob(knob, value);
    position = 0u;
    return gp100_effect_processor_bind(&processor, GP100_EFFECT_AMPLIFIER,
                                       arena) &&
           gp100_effect_processor_set_tempo_bpm(&processor, 120u) &&
           gp100_effect_processor_prepare_slot(&processor,
                                               GP100_EFFECT_AMPLIFIER, &slot);
}

static void run(float *out, size_t blocks)
{
    float block[FRAMES * 2u];
    size_t b, i;
    for (b = 0u; b < blocks; ++b) {
        for (i = 0u; i < FRAMES; ++i, ++position) {
            float x = .25f * (sinf(6.2831855f * 220.f * (float)position /
                                   44100.f) +
                              sinf(6.2831855f * 1000.f * (float)position /
                                   44100.f));
            block[2u * i] = block[2u * i + 1u] = x;
        }
        (void)gp100_effect_processor_process(&processor,
                                             GP100_EFFECT_AMPLIFIER, &slot,
                                             block, FRAMES);
        if (out != NULL)
            for (i = 0u; i < FRAMES; ++i)
                out[b * FRAMES + i] = block[2u * i];
    }
}

static double rms(const float *x)
{
    double sum = 0.;
    size_t i;
    for (i = 0u; i < WINDOW; ++i)
        sum += (double)x[i] * x[i];
    return sqrt(sum / WINDOW) + 1e-15;
}

int main(void)
{
    size_t count = gp100_effect_algorithm_count(GP100_EFFECT_AMPLIFIER);
    size_t largest = 0u, a;
    int failures = 0, checked = 0;
    for (a = 0u; a < count; ++a) {
        size_t size =
            gp100_effect_processor_state_size_for(GP100_EFFECT_AMPLIFIER, a);
        if (size > largest)
            largest = size;
    }
    arena = calloc(1u, largest);
    if (arena == NULL)
        return 1;
    for (algorithm = 0u; algorithm < count; ++algorithm) {
        const char *name =
            gp100_effect_algorithm_name(GP100_EFFECT_AMPLIFIER, algorithm);
        size_t knob;
        if (!gp100_effect_available(GP100_EFFECT_AMPLIFIER, algorithm) ||
            gp100_effect_algorithm_is_user_slot(GP100_EFFECT_AMPLIFIER,
                                                algorithm) ||
            (name != NULL && (strcmp(name, "UK 900") == 0 ||
                              strcmp(name, "Marshall JCM900") == 0)))
            continue;
        for (knob = 0u; knob < gp100_effect_parameter_count(
                                   GP100_EFFECT_AMPLIFIER, algorithm);
             ++knob) {
            gp100_parameter_rule_t rule;
            float from, to;
            size_t i;
            if (!gp100_effect_parameter_rule(GP100_EFFECT_AMPLIFIER,
                                             algorithm, knob, slot.parameters,
                                             &rule) ||
                rule.maximum - rule.minimum < 10.f)
                continue;
            from = roundf(rule.minimum + (rule.maximum - rule.minimum) * .1f);
            to = roundf(rule.minimum + (rule.maximum - rule.minimum) * .9f);
            if (!start(knob, to))
                return 2;
            run(NULL, BEFORE);
            run(reference, AFTER);
            if (!start(knob, from))
                return 2;
            run(NULL, BEFORE);
            set_knob(knob, to);
            run(turned, AFTER);
            ++checked;
            for (i = FROM; i + WINDOW <= AFTER * FRAMES; i += WINDOW) {
                double error =
                    20. * log10(rms(turned + i) / rms(reference + i));
                if (fabs(error) > 1.) {
                    printf("%s, knob %u: %.1f dB off %.0f ms after the turn\n",
                           name != NULL ? name : "?", (unsigned)knob, error,
                           (double)i * 1000. / 44100.);
                    ++failures;
                    break;
                }
            }
        }
    }
    free(arena);
    printf("%d knobs, %d slow\n", checked, failures);
    return checked > 0 && failures == 0 ? 0 : 3;
}
