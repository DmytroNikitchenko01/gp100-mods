/* Host tool: prints every effect family, algorithm and parameter (index, storage slot, name, range) as JSON. Parameters that
 * are a switch or a list on the pedal also get "choices" (the pedal's own texts, one per value from min to max), and
 * a knob whose number says little (a cabinet's cuts) gets "texts", what the pedal shows for each value; parameters that turn into
 * note values when a Sync switch is on get "sync": {that switch's slot, the note values}.
 * Every algorithm also gets "short" (its name in the chain on the pedal) and "cost" (what the pedal charges it against
 * "cpu_budget", the chain limit); one of our own (audio/effects/extra) gets "extra": true. The picker's groups are listed under "groups" (the pedal's own shelves, in its order, each
 * effect as {family, index}).
 * The Editor tab uses this (src/gp100mods/data/opengp100_params.json) so its labels come from the firmware itself.
 * Build and run (from sources/, after a host build that made libgp100_core.a):
 *   gcc -I. tools/dump_effect_catalog.c <host-build>/libgp100_core.a -lm -o dump_effect_catalog && ./dump_effect_catalog */
#include "audio/effects/effect_catalog.h"
#include "audio/effects/cab/cabinet.h"
#include "audio/effects/nam/nam.h"
#include "storage/patch_chain.h"
#include "ui/screens/effect_picker.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void quote(const char *s)
{
    putchar('"');
    for (; s != NULL && *s != '\0'; ++s) {
        if (*s == '"' || *s == '\\') putchar('\\');
        putchar(*s);
    }
    putchar('"');
}

#define MAX_LIST_SPAN 5.0f   /* wider whole-number ranges are knobs even when the pedal adds a unit to them */

static void choices(const char *key, gp100_effect_family_t family, size_t a, size_t p, const gp100_parameter_rule_t *rule,
                    const float *stored)
{
    printf("\"%s\":[", key);
    for (long v = (long)rule->minimum; v <= (long)rule->maximum; ++v) {
        char text[32];
        if (gp100_effect_format_parameter_value(family, a, p, (float)v, stored, text, sizeof(text)) < 0) exit(1);
        if (v != (long)rule->minimum) putchar(',');
        quote(text);
    }
    putchar(']');
}

/* A list on the pedal: a few whole numbers that it shows as words rather than as the numbers themselves. */
static bool is_list(gp100_effect_family_t family, size_t a, size_t p, const gp100_parameter_rule_t *rule)
{
    if (family == GP100_EFFECT_PRE_FX && a == GP100_PRE_FX_NAM && p == GP100_NAM_CAPTURE) return true;   /* names, not units */
    if (family == GP100_EFFECT_CABINET && p == GP100_CABINET_SECOND) return true;
    const gp100_extra_effect_t *extra = gp100_extra_effect(family, a);
    if (extra != NULL) return extra->parameters[p].unit == GP100_EXTRA_LIST;       /* it says so itself */
    char text[32], number[32];
    if (rule->minimum != (float)(long)rule->minimum || rule->maximum != (float)(long)rule->maximum ||
        rule->maximum - rule->minimum > MAX_LIST_SPAN) return false;
    if (gp100_effect_format_parameter_value(family, a, p, rule->maximum, NULL, text, sizeof(text)) < 0) exit(1);
    snprintf(number, sizeof(number), "%ld", (long)rule->maximum);
    return strcmp(text, number) != 0;
}

static void tempo_sync(gp100_effect_family_t family, size_t a, size_t p, const gp100_parameter_rule_t *base)
{
    const uint16_t slots = gp100_effect_tempo_sync_selector_slots(family, a);
    for (unsigned slot = 0; slot < GP100_PARAMETERS_PER_FAMILY; ++slot) {
        float stored[GP100_PARAMETERS_PER_FAMILY] = {0};
        gp100_parameter_rule_t synced;
        if ((slots & (1u << slot)) == 0u) continue;
        stored[slot] = 1.0f;
        if (!gp100_effect_parameter_rule(family, a, p, stored, &synced) ||
            (synced.minimum == base->minimum && synced.maximum == base->maximum)) continue;
        printf(",\"sync\":{\"slot\":%u,\"default\":%g,", slot, synced.default_value);
        choices("choices", family, a, p, &synced, stored);
        putchar('}');
    }
}

int main(void)
{
    printf("{\"cpu_budget\":%u,\"cpu_budget_usb\":%u,\"cpu_next_cabinet\":%u,\"cpu_cabinet_knobs\":[",
           gp100_patch_cpu_budget_standalone(), gp100_patch_cpu_budget_usb_audio(),
           gp100_patch_next_cabinet_cpu_cost());
    size_t lines;
    const gp100_patch_cabinet_cost_t *knobs = gp100_patch_cabinet_costs(&lines);
    for (size_t i = 0; i < lines; ++i) {        /* what a cabinet costs more when any knob in these storage slots is not at 0 */
        printf("%s{\"slots\":[", i ? "," : "");
        for (unsigned slot = 0, n = 0; slot < 16u; ++slot) {
            if (knobs[i].slots >> slot & 1u) printf("%s%u", n++ ? "," : "", slot);
        }
        printf("],\"cost\":%u}", knobs[i].cost);
    }
    printf("],\"groups\":[");
    for (size_t g = 0; g < GP100_EFFECT_GROUP_COUNT; ++g) {
        printf("%s{\"name\":", g ? "," : "");
        quote(gp100_effect_picker_group_name((gp100_effect_group_t)g));
        printf(",\"effects\":[");
        for (size_t i = 0; i < gp100_effect_picker_count((gp100_effect_group_t)g); ++i) {
            gp100_picker_effect_t e;
            (void)gp100_effect_picker_at((gp100_effect_group_t)g, i, &e);
            printf("%s{\"family\":%d,\"index\":%u}", i ? "," : "", (int)e.family, (unsigned)e.algorithm);
        }
        printf("]}");
    }
    printf("],\"families\":[");
    for (size_t f = 0; f < GP100_EFFECT_FAMILY_COUNT; ++f) {
        const gp100_effect_family_t family = (gp100_effect_family_t)f;
        printf("%s{\"id\":%zu,\"name\":", f ? "," : "", f);
        quote(gp100_effect_family_name(family));
        printf(",\"algorithms\":[");
        for (size_t a = 0; a < gp100_effect_algorithm_count(family); ++a) {
            uint32_t id = 0;
            (void)gp100_effect_algorithm_id(family, a, &id);
            printf("%s{\"index\":%zu,\"id\":%u,\"name\":", a ? "," : "", a, id);
            quote(gp100_effect_algorithm_name(family, a));
            printf(",\"short\":");
            quote(gp100_effect_algorithm_short_name(family, a));
            if (gp100_extra_effect(family, a) != NULL) printf(",\"extra\":true");
            printf(",\"cost\":%u,\"available\":%s,\"user_slot\":%s,\"params\":[",
                   gp100_patch_effect_cpu_cost(family, a),
                   gp100_effect_available(family, a) ? "true" : "false",
                   gp100_effect_algorithm_is_user_slot(family, a) ? "true" : "false");
            for (size_t p = 0; p < gp100_effect_parameter_count(family, a); ++p) {
                gp100_parameter_rule_t rule;
                uint8_t slot = 0;
                const char *name = gp100_effect_parameter_name(family, a, p);
                if (!gp100_effect_parameter_rule(family, a, p, NULL, &rule) ||
                    !gp100_effect_parameter_storage_slot(family, a, p, &slot)) {
                    continue;
                }
                printf("%s{\"index\":%zu,\"slot\":%u,\"name\":", p ? "," : "", p, slot);
                quote(name);
                printf(",\"min\":%g,\"max\":%g,\"default\":%g", rule.minimum, rule.maximum, rule.default_value);
                /* Every cabinet has the same knobs: their long lists are written with the first one. */
                if (family == GP100_EFFECT_CABINET && a != 0u) {
                    putchar('}');
                    continue;
                }
                if (is_list(family, a, p, &rule)) {
                    putchar(',');
                    choices("choices", family, a, p, &rule, NULL);
                } else if (family == GP100_EFFECT_CABINET && (p == GP100_CABINET_LOW_CUT || p == GP100_CABINET_HIGH_CUT)) {
                    putchar(',');
                    choices("texts", family, a, p, &rule, NULL);
                }
                tempo_sync(family, a, p, &rule);
                putchar('}');
            }
            printf("]}");
        }
        printf("]}");
    }
    printf("]}\n");
    return 0;
}
