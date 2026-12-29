#ifndef GP100_EXTRA_EFFECTS_H
#define GP100_EXTRA_EFFECTS_H

#include "audio/effects/extra/extra_effect.h"

/* Our own effects, by family. A line's place is the effect's number behind the family's other effects (and in the app's
 * data), so a new one goes to the end of its list and none is ever taken out. gp100_extra_NAME is the descriptor in NAME.c.
 * Dynamics, wah, pitch and tone all belong to the Pre FX family; the shelf in the picker is the descriptor's own. */
#define GP100_EXTRA_PRE_FX_LIST(X) \
    X(para_eq) X(tilt_eq) X(opto_comp) X(slow_swell) X(env_filter) X(talker) X(key_harmony) \
    X(mono_synth) X(input_level)
#define GP100_EXTRA_DISTORTION_LIST(X) \
    X(octave_fuzz) X(blues_drive) X(oxide_drive) X(treble_boost) X(chainsaw) X(metal_area)
#define GP100_EXTRA_MODULATION_LIST(X) \
    X(harmonic_trem) X(slicer) X(small_phase) X(matrix_flanger) X(dimension) X(ensemble) X(lofi)
#define GP100_EXTRA_DELAY_LIST(X) \
    X(lofi_delay) X(duck_delay) X(memory_echo) X(space_echo) X(grain_delay)
#define GP100_EXTRA_REVERB_LIST(X) \
    X(gate_verb) X(ambience) X(swell_verb) X(bloom) X(freeze)

#define GP100_EXTRA_ONE(name) +1
#define GP100_EXTRA_EFFECT_COUNT (0u                                                                                    \
    GP100_EXTRA_PRE_FX_LIST(GP100_EXTRA_ONE) GP100_EXTRA_DISTORTION_LIST(GP100_EXTRA_ONE) \
    GP100_EXTRA_MODULATION_LIST(GP100_EXTRA_ONE) GP100_EXTRA_DELAY_LIST(GP100_EXTRA_ONE)                                \
    GP100_EXTRA_REVERB_LIST(GP100_EXTRA_ONE))

/* How many of a family's effects are in these lists: always its last ones. */
size_t gp100_extra_count(gp100_effect_family_t family);

/* The descriptor of an effect by its number in the catalog, NULL for every other effect and for one this firmware was built
 * without. */
const gp100_extra_effect_t *gp100_extra_find(gp100_effect_family_t family, size_t algorithm_index);

/* Inline: it is asked several times for every block of every effect, and nearly always the answer is no. */
extern const uint8_t gp100_extra_first[GP100_EFFECT_FAMILY_COUNT]; /* the number of the first one, by family */
static inline const gp100_extra_effect_t *gp100_extra_effect(gp100_effect_family_t family, size_t algorithm_index)
{
    return (unsigned)family < GP100_EFFECT_FAMILY_COUNT && algorithm_index >= gp100_extra_first[family]
        ? gp100_extra_find(family, algorithm_index) : NULL;
}

#endif
