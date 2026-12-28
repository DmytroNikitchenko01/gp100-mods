#include "effect_picker.h"

#include "edit_screen.h"

#include "audio/effects/builder/fx_slots.h"

#include <ctype.h>

typedef struct effect_span {
    gp100_effect_family_t family;
    uint8_t first;
    uint8_t count; /* Zero selects the whole family, but for our own effects (extra_effects.h): prepare_choices adds those. */
} effect_span_t;

typedef struct effect_group {
    const char *name;
    const effect_span_t *spans;
    size_t span_count;
} effect_group_t;

static const effect_span_t dynamics[] = {
    {GP100_EFFECT_PRE_FX, 0, 2},                    /* COMP, COMP4 */
    {GP100_EFFECT_PRE_FX, GP100_PRE_FX_STUDIO_COMP, 1},
    {GP100_EFFECT_PRE_FX, GP100_PRE_FX_LIMITTER, 1},
    {GP100_EFFECT_NOISE_REDUCTION, 0, 0}
};
static const effect_span_t drive[] = {
    {GP100_EFFECT_PRE_FX, 2, 2},                    /* Boost, 14 Boost */
    {GP100_EFFECT_PRE_FX, 13, 1},                   /* Saturate */
    {GP100_EFFECT_DISTORTION, 0, 17},
    {GP100_EFFECT_DISTORTION, GP100_DISTORTION_MUFF, 1}
};
static const effect_span_t wah[] = {
    {GP100_EFFECT_PRE_FX, 5, 4},
    {GP100_EFFECT_PRE_FX, 14, 1},                   /* Step Filter */
    {GP100_EFFECT_PRE_FX, GP100_PRE_FX_BALLS, 1},
    {GP100_EFFECT_PRE_FX, GP100_PRE_FX_ENVELOPE, 1},
    {GP100_EFFECT_PRE_FX, GP100_PRE_FX_C_WAH2, 1}
};
static const effect_span_t pitch[] = {
    {GP100_EFFECT_PRE_FX, 9, 4},                    /* OCTA through Hammy */
    {GP100_EFFECT_PRE_FX, GP100_PRE_FX_OCTB, 1},
    {GP100_EFFECT_MODULATION, 3, 1}                /* Detune */
};
static const effect_span_t tone[] = {
    {GP100_EFFECT_EQUALIZER, 0, 0},
    {GP100_EFFECT_PRE_FX, 4, 1}                     /* AC Sim */
};
static const effect_span_t modulation[] = {
    {GP100_EFFECT_MODULATION, 0, 3},                /* Choruses */
    {GP100_EFFECT_MODULATION, 4, 8},                /* Flanger through Bias Trem */
    {GP100_EFFECT_MODULATION, GP100_MODULATION_ROTARY, 1},
    {GP100_EFFECT_PRE_FX, 15, 1}                    /* Ring Mod */
};
static const effect_span_t amp[] = {{GP100_EFFECT_AMPLIFIER, 0, 0}};
/* OG100: the effects that only OpenGP100 has. The extras are also listed in their old groups (the stock-style
 * shelves), NAM only here. Names are sorted by the picker, so the order below does not matter. */
static const effect_span_t og100[] = {
    {GP100_EFFECT_PRE_FX, GP100_PRE_FX_NAM, 1},
    {GP100_EFFECT_PRE_FX, GP100_PRE_FX_STUDIO_COMP, 1},
    {GP100_EFFECT_PRE_FX, GP100_PRE_FX_LIMITTER, 1},
    {GP100_EFFECT_PRE_FX, GP100_PRE_FX_OCTB, 1},
    {GP100_EFFECT_PRE_FX, GP100_PRE_FX_BALLS, 1},
    {GP100_EFFECT_PRE_FX, GP100_PRE_FX_ENVELOPE, 1},
    {GP100_EFFECT_DISTORTION, GP100_DISTORTION_MUFF, 1},
    {GP100_EFFECT_DELAY, GP100_DELAY_PSYCHE, 1},
    {GP100_EFFECT_PRE_FX, GP100_PRE_FX_C_WAH2, 1},
    {GP100_EFFECT_MODULATION, GP100_MODULATION_ROTARY, 1}
};
static const effect_span_t cab[] = {{GP100_EFFECT_CABINET, 0, 0}};
static const effect_span_t delay[] = {{GP100_EFFECT_DELAY, 0, 0}};
static const effect_span_t reverb[] = {{GP100_EFFECT_REVERB, 0, 0}};
/* Only the filled slots are offered (prepare_choices skips the others). */
static const effect_span_t user[] = {{GP100_EFFECT_MODULATION, GP100_MODULATION_USER_FX, GP100_USER_FX_COUNT}};

#define GROUP(name, spans) {name, spans, sizeof(spans) / sizeof((spans)[0])}
static const effect_group_t groups[GP100_EFFECT_GROUP_COUNT] = {
    [GP100_EFFECT_GROUP_DYNAMICS] = GROUP("Dynamics", dynamics),
    [GP100_EFFECT_GROUP_DRIVE] = GROUP("Drive", drive),
    [GP100_EFFECT_GROUP_WAH] = GROUP("Wah", wah),
    [GP100_EFFECT_GROUP_PITCH] = GROUP("Pitch", pitch),
    [GP100_EFFECT_GROUP_TONE] = GROUP("Tone", tone),
    [GP100_EFFECT_GROUP_MODULATION] = GROUP("Modulation", modulation),
    [GP100_EFFECT_GROUP_AMP] = GROUP("AMP", amp),
    [GP100_EFFECT_GROUP_OG100] = GROUP("OG100", og100),
    [GP100_EFFECT_GROUP_CAB] = GROUP("Cab", cab),
    [GP100_EFFECT_GROUP_DELAY] = GROUP("Delay", delay),
    [GP100_EFFECT_GROUP_REVERB] = GROUP("Reverb", reverb),
    [GP100_EFFECT_GROUP_USER] = GROUP("User", user)
};
#undef GROUP

/* Every algorithm once, plus the OG100 extras that are listed a second time. */
#define OG100_REPEATS (11u + GP100_EXTRA_EFFECT_COUNT)
static gp100_picker_effect_t choices[GP100_TOTAL_EFFECT_ALGORITHMS + OG100_REPEATS];
static size_t group_offsets[GP100_EFFECT_GROUP_COUNT + 1u];
static bool choices_ready;
static uint32_t choices_generation;   /* user effect slots the list was built from */

static size_t span_count(const effect_span_t *span)
{
    return span->count != 0u ? span->count
                             : gp100_effect_algorithm_count(span->family) - gp100_extra_count(span->family);
}

static bool name_precedes(const char *name, const char *other)
{
    while (*name != '\0' && *other != '\0') {
        const int first = tolower((unsigned char)*name++);
        const int second = tolower((unsigned char)*other++);
        if (first != second) {
            return first < second;
        }
    }
    return *name == '\0' && *other != '\0';
}

static void insert_choice(size_t first, size_t end, gp100_picker_effect_t effect)
{
    char user_name[GP100_EDIT_SCREEN_USER_NAME_BYTES];
    const char *name = gp100_edit_screen_model_name(effect.family, effect.algorithm, user_name);
    size_t position = end;
    while (position > first) {
        const gp100_picker_effect_t previous = choices[position - 1u];
        char previous_user_name[GP100_EDIT_SCREEN_USER_NAME_BYTES];
        const char *previous_name = gp100_edit_screen_model_name(
            previous.family, previous.algorithm, previous_user_name);
        if (!name_precedes(name, previous_name)) {
            break;
        }
        choices[position--] = previous;
    }
    choices[position] = effect;
}

/* Whether our own effect stands in this group: on its shelf, and all of them on OG100. */
static bool extra_belongs(const gp100_extra_effect_t *extra, size_t group)
{
    static const uint8_t shelves[] = {
        [GP100_EXTRA_DYNAMICS] = GP100_EFFECT_GROUP_DYNAMICS, [GP100_EXTRA_DRIVE] = GP100_EFFECT_GROUP_DRIVE,
        [GP100_EXTRA_WAH] = GP100_EFFECT_GROUP_WAH, [GP100_EXTRA_PITCH] = GP100_EFFECT_GROUP_PITCH,
        [GP100_EXTRA_TONE] = GP100_EFFECT_GROUP_TONE, [GP100_EXTRA_MODULATION] = GP100_EFFECT_GROUP_MODULATION,
        [GP100_EXTRA_DELAY] = GP100_EFFECT_GROUP_DELAY, [GP100_EXTRA_REVERB] = GP100_EFFECT_GROUP_REVERB
    };
    return group == GP100_EFFECT_GROUP_OG100 || shelves[extra->shelf] == group;
}

static void prepare_choices(void)
{
    if (choices_ready && choices_generation == gp100_fx_slots_generation()) {
        return;
    }
    choices_generation = gp100_fx_slots_generation();
    /* Build the index. The enabled models are fixed for this firmware build; only the user effect slots come and go. */
    size_t next = 0u;
    for (size_t group = 0u; group < GP100_EFFECT_GROUP_COUNT; ++group) {
        const size_t first = next;
        for (size_t i = 0u; i < groups[group].span_count; ++i) {
            const effect_span_t *span = &groups[group].spans[i];
            const size_t end = span->first + span_count(span);
            for (size_t model = span->first; model < end; ++model) {
                unsigned user_slot;
                if (span->family == GP100_EFFECT_MODULATION && gp100_fx_slot_for_algorithm(model, &user_slot) &&
                    gp100_fx_slot_info(user_slot)->state != GP100_FX_SLOT_OK) {
                    continue;   /* empty, refused or damaged slots are not offered */
                }
                if (gp100_effect_available(span->family, model)) {
                    insert_choice(first, next, (gp100_picker_effect_t){span->family, (uint16_t)model});
                    ++next;
                }
            }
        }
        for (size_t f = 0u; f < GP100_EFFECT_FAMILY_COUNT; ++f) {
            const gp100_effect_family_t family = (gp100_effect_family_t)f;
            const size_t count = gp100_effect_algorithm_count(family);
            for (size_t model = count - gp100_extra_count(family); model < count; ++model) {
                const gp100_extra_effect_t *extra = gp100_extra_effect(family, model);
                if (extra != NULL && extra_belongs(extra, group)) {
                    insert_choice(first, next, (gp100_picker_effect_t){family, (uint16_t)model});
                    ++next;
                }
            }
        }
        group_offsets[group + 1u] = next;
    }
    choices_ready = true;
}

const char *gp100_effect_picker_group_name(gp100_effect_group_t group)
{
    return (unsigned)group < GP100_EFFECT_GROUP_COUNT ? groups[group].name : NULL;
}

size_t gp100_effect_picker_count(gp100_effect_group_t group)
{
    if ((unsigned)group >= GP100_EFFECT_GROUP_COUNT) {
        return 0u;
    }
    prepare_choices();
    return group_offsets[group + 1u] - group_offsets[group];
}

bool gp100_effect_picker_at(gp100_effect_group_t group, size_t index,
                            gp100_picker_effect_t *effect)
{
    if (effect == NULL || index >= gp100_effect_picker_count(group)) {
        return false;
    }
    *effect = choices[group_offsets[group] + index];
    return true;
}

bool gp100_effect_picker_find(gp100_picker_effect_t effect,
                              gp100_effect_group_t *group, uint16_t *index)
{
    if (group == NULL || index == NULL) {
        return false;
    }
    /* The two distortion-family boosts share the Pre FX models' DSP and controls. */
    if (effect.family == GP100_EFFECT_DISTORTION &&
        (effect.algorithm == 17u || effect.algorithm == 18u)) {
        effect = (gp100_picker_effect_t){GP100_EFFECT_PRE_FX, (uint16_t)(effect.algorithm - 15u)};
    }
    prepare_choices();
    /* An effect's own group wins over OG100, which lists the extras a second time (NAM is only there). */
    bool found = false;
    for (size_t g = 0u; g < GP100_EFFECT_GROUP_COUNT; ++g) {
        const size_t first = group_offsets[g];
        for (size_t i = first; i < group_offsets[g + 1u]; ++i) {
            if (effect.family == choices[i].family && effect.algorithm == choices[i].algorithm) {
                *group = (gp100_effect_group_t)g;
                *index = (uint16_t)(i - first);
                if (g != GP100_EFFECT_GROUP_OG100) {
                    return true;
                }
                found = true;
            }
        }
    }
    return found;
}
