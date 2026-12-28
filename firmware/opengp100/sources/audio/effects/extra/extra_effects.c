#include "audio/effects/extra/extra_effects.h"

#include "audio/effects/effect_catalog.h"
#include "gp100_effect_profile.h"

#if GP100_PROFILE_FULL
#define DECLARE(name) extern const gp100_extra_effect_t gp100_extra_##name;
GP100_EXTRA_PRE_FX_LIST(DECLARE)
GP100_EXTRA_DISTORTION_LIST(DECLARE)
GP100_EXTRA_MODULATION_LIST(DECLARE)
GP100_EXTRA_DELAY_LIST(DECLARE)
GP100_EXTRA_REVERB_LIST(DECLARE)

/* Each list ends with a NULL, so that an empty one is an array too. tools/effect_map.py reads these tables by name. */
#define ENTRY(name) &gp100_extra_##name,
static const gp100_extra_effect_t *const extra_pre_fx[] = {GP100_EXTRA_PRE_FX_LIST(ENTRY) NULL};
static const gp100_extra_effect_t *const extra_distortion[] = {GP100_EXTRA_DISTORTION_LIST(ENTRY) NULL};
static const gp100_extra_effect_t *const extra_modulation[] = {GP100_EXTRA_MODULATION_LIST(ENTRY) NULL};
static const gp100_extra_effect_t *const extra_delay[] = {GP100_EXTRA_DELAY_LIST(ENTRY) NULL};
static const gp100_extra_effect_t *const extra_reverb[] = {GP100_EXTRA_REVERB_LIST(ENTRY) NULL};

#define LIST(array) {array, sizeof(array) / sizeof((array)[0]) - 1u}
static const struct {
    const gp100_extra_effect_t *const *effects;
    size_t count;
} lists[GP100_EFFECT_FAMILY_COUNT] = {
    [GP100_EFFECT_PRE_FX] = LIST(extra_pre_fx),
    [GP100_EFFECT_DISTORTION] = LIST(extra_distortion),
    [GP100_EFFECT_MODULATION] = LIST(extra_modulation),
    [GP100_EFFECT_DELAY] = LIST(extra_delay),
    [GP100_EFFECT_REVERB] = LIST(extra_reverb)
};

size_t gp100_extra_count(gp100_effect_family_t family)
{
    return (unsigned)family < GP100_EFFECT_FAMILY_COUNT ? lists[family].count : 0u;
}

const gp100_extra_effect_t *gp100_extra_find(gp100_effect_family_t family, size_t algorithm_index)
{
    const size_t place = algorithm_index - gp100_extra_first[family];
    return place < lists[family].count && gp100_effect_available(family, algorithm_index)
        ? lists[family].effects[place] : NULL;
}
#else
/* A build with an effect profile (cmake/profiles) has none of these. */
size_t gp100_extra_count(gp100_effect_family_t family)
{
    (void)family;
    return 0u;
}

const gp100_extra_effect_t *gp100_extra_find(gp100_effect_family_t family, size_t algorithm_index)
{
    (void)family;
    (void)algorithm_index;
    return NULL;
}
#endif
