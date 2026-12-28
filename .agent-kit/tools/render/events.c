/* Host library of clicklab.py: one block of the chain on this PC, with knobs, the on/off switch and the tempo changed at given
 * blocks. Built by clicklab.py against the libgp100_core.a of a render.py-like build. */
#include "audio/effects/builder/fx_slots.h"
#include "audio/effects/effect_catalog.h"
#include "audio/effects/effect_processor.h"

#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#define FRAMES 64u
#define API __attribute__((visibility("default")))

typedef struct event { int32_t block, kind, index; float value; } event_t; /* kind 0 knob, 1 on/off, 2 tempo in BPM */

static uint8_t s_blob[4096];
static size_t s_blob_length;

static const uint8_t *read_slot(uint8_t slot, size_t *size)
{
    if (slot != 0u || s_blob_length == 0u) return NULL;
    *size = sizeof(s_blob);
    return s_blob;
}

/* Puts a recipe of the Effect builder into user slot 0 (Modulation 13). */
API int lab_recipe(const uint8_t *blob, size_t length)
{
    memset(s_blob, 0xff, sizeof(s_blob));
    if (length > sizeof(s_blob)) return 0;
    memcpy(s_blob, blob, length);
    s_blob_length = length;
    gp100_fx_slots_set_reader(read_slot);
    return gp100_fx_slot_info(0u)->state == GP100_FX_SLOT_OK;
}

API int lab_algorithms(int family) { return (int)gp100_effect_algorithm_count((gp100_effect_family_t)family); }
API const char *lab_name(int family, int algorithm) { return gp100_effect_algorithm_name((gp100_effect_family_t)family, (size_t)algorithm); }
API int lab_parameters(int family, int algorithm) { return (int)gp100_effect_parameter_count((gp100_effect_family_t)family, (size_t)algorithm); }
API const char *lab_parameter(int family, int algorithm, int index, const float *values, float *range)
{
    float stored[GP100_PARAMETERS_PER_FAMILY] = {0};
    gp100_parameter_rule_t rule;
    const size_t count = gp100_effect_parameter_count((gp100_effect_family_t)family, (size_t)algorithm);
    for (size_t k = 0u; values != NULL && k < count; ++k) {
        uint8_t at;
        if (gp100_effect_parameter_storage_slot((gp100_effect_family_t)family, (size_t)algorithm, k, &at)) stored[at] = values[k];
    }
    if (!gp100_effect_parameter_rule((gp100_effect_family_t)family, (size_t)algorithm, (size_t)index, stored, &rule)) return NULL;
    range[0] = rule.minimum;
    range[1] = rule.maximum;
    range[2] = rule.default_value;
    return gp100_effect_parameter_name((gp100_effect_family_t)family, (size_t)algorithm, (size_t)index);
}

/* values: the start knobs in order (NaN: the default). stereo: input in, output out. Returns 0, or what failed. */
API int lab_run(int family, int algorithm, const float *values, int bpm, int start_on, const event_t *events, int count,
                float *stereo, int blocks)
{
    const gp100_effect_family_t fam = (gp100_effect_family_t)family;
    const size_t alg = (size_t)algorithm;
    static gp100_effect_processor_t processor;
    gp100_effect_slot_state_t slot;
    const size_t bytes = gp100_effect_processor_state_size_for(fam, alg);
    void *arena = NULL;
    int result = 0, next = 0;

    if (posix_memalign(&arena, 64u, bytes + 64u) != 0) return 1;
    memset(arena, 0, bytes + 64u);
    gp100_effect_processor_reset(&processor);
    memset(&slot, 0, sizeof(slot));
    slot.enabled = start_on != 0;
    slot.algorithm_loaded = true;
    slot.algorithm_index = (uint16_t)alg;
    slot.family = fam;
    for (int pass = 0; pass < 2; ++pass) {
        for (size_t k = 0u; k < gp100_effect_parameter_count(fam, alg); ++k) {
            gp100_parameter_rule_t rule;
            if (!gp100_effect_parameter_rule(fam, alg, k, slot.parameters, &rule)) continue;
            if (pass == 0) {
                (void)gp100_effect_apply_parameter_change(fam, alg, k, rule.default_value, slot.parameters, NULL);
            } else if (values[k] == values[k] &&
                       !gp100_effect_apply_parameter_change(fam, alg, k, values[k], slot.parameters, NULL)) {
                result = 100 + (int)k;
            }
        }
    }
    if (!gp100_effect_processor_bind(&processor, fam, arena) ||
        !gp100_effect_processor_set_tempo_bpm(&processor, (uint16_t)bpm) ||
        !gp100_effect_processor_prepare_slot(&processor, fam, &slot)) result = 2;
    for (int block = 0; block < blocks && result == 0; ++block) {
        for (; next < count && events[next].block <= block; ++next) {
            const event_t *e = &events[next];
            if (e->kind == 1) slot.enabled = e->value >= 0.5f;
            else if (e->kind == 2) (void)gp100_effect_processor_set_tempo_bpm(&processor, (uint16_t)e->value);
            else if (!gp100_effect_apply_parameter_change(fam, alg, (size_t)e->index, e->value, slot.parameters, NULL)) result = 200 + e->index;
        }
        const gp100_effect_processor_result_t r =
            gp100_effect_processor_process(&processor, fam, &slot, stereo + (size_t)block * FRAMES * 2u, FRAMES);
        if (r != GP100_EFFECT_PROCESSOR_PROCESSED && r != GP100_EFFECT_PROCESSOR_BYPASSED) result = 3;
    }
    free(arena);
    return result;
}
