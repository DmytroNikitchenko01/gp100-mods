#include "effect_transition.h"

#include "builder/fx_builder.h"
#include "builder/fx_slots.h"
#include "extra/extra_run.h"
#include "effect_catalog.h"
#include "effect_processor.h"

#include <stddef.h>
#include <string.h>

/* Switching a block on or off fades between its input (dry) and its output over GP100_EFFECT_FADE_FRAMES.
 * The effect runs as switched on for the whole fade, so the fade costs what the block costs when on.
 *
 * Switching off, Trail off, and every effect without Trail: the output fades,
 *     out = dry + g * (effect(dry) - dry).
 * Switching off with Trail on: what enters the effect fades, out = effect(g * dry) + (1 - g) * dry. With g = 0
 * that is what the effect plays when off with Trail on (the dry plus its tail), so the tail rings on.
 * Switching on an effect that plays its input back later (delays, reverbs, the choruses, Detune, Flanger,
 * Vibrato, Rotary, user effects and the pitch shifters) fades its input the same way: the delayed copy of a note already
 * sounding then grows instead of starting with a step one delay later, and a ringing tail is not cut.
 *
 * What the modulation effects and pitch shifters hold must not play again when they come back on, so once
 * faded out they restart: the next block resets them as a preset change does. So do delays with Trail off
 * (see cleanup_for). Delays with Trail on and reverbs keep doing what they do when off. Switched on, every
 * EQ band starts from the history of a filter that has been passing the input through.
 * This code runs only while a block fades or restarts, so it lives outside ITCM. */

#define CHUNK_FRAMES 64u
/* Where the output fades, its first frames stay silent: switched on, an amplifier or a drive meets a wave that is somewhere else
 * than when it was switched off, and its gain makes a crack of that jump, gone after some 30 frames. */
#define DEAF_FRAMES 32u

_Static_assert(sizeof(gp100_effect_slot_state_t) ==
                   offsetof(gp100_effect_slot_state_t, parameters) + GP100_PARAMETERS_PER_FAMILY * sizeof(float),
               "run() copies a slot field by field: add the new field there");

enum {
    CLEANUP_NONE = 0u,
    CLEANUP_RESTART = 1u /* reset the block in its next block */
};

static float s_dry[CHUNK_FRAMES * 2u];
static float s_gain[CHUNK_FRAMES];

static bool loaded(const gp100_effect_processor_t *processor, gp100_effect_family_t family,
                   uint16_t algorithm)
{
    bool is_loaded;
    uint16_t loaded_algorithm;

    if ((processor->recall_initialize_mask & (UINT16_C(1) << family)) != 0u) {
        return false;
    }
    switch (family) {
    case GP100_EFFECT_PRE_FX:
        is_loaded = processor->pre_fx_loaded;
        loaded_algorithm = processor->pre_fx_algorithm;
        break;
    case GP100_EFFECT_DISTORTION:
        is_loaded = processor->distortion_loaded;
        loaded_algorithm = processor->distortion_algorithm;
        break;
    case GP100_EFFECT_AMPLIFIER:
        is_loaded = processor->amplifier_loaded;
        loaded_algorithm = processor->amplifier_algorithm;
        break;
    case GP100_EFFECT_NOISE_REDUCTION:
        is_loaded = processor->noise_reduction_loaded;
        loaded_algorithm = processor->noise_reduction_algorithm;
        break;
    case GP100_EFFECT_CABINET:
        is_loaded = processor->cabinet_loaded;
        loaded_algorithm = processor->cabinet_algorithm;
        break;
    case GP100_EFFECT_EQUALIZER:
        is_loaded = processor->equalizer_loaded;
        loaded_algorithm = processor->equalizer_algorithm;
        break;
    case GP100_EFFECT_MODULATION:
        is_loaded = processor->modulation_loaded;
        loaded_algorithm = processor->modulation_algorithm;
        break;
    case GP100_EFFECT_DELAY:
        is_loaded = processor->delay_loaded;
        loaded_algorithm = processor->delay_algorithm;
        break;
    case GP100_EFFECT_REVERB:
        is_loaded = processor->reverb_loaded;
        loaded_algorithm = processor->reverb_algorithm;
        break;
    default:
        return false;
    }
    return is_loaded && loaded_algorithm == algorithm;
}

static bool trail_on(gp100_effect_family_t family, const gp100_effect_slot_state_t *slot)
{
    if (family != GP100_EFFECT_DELAY && family != GP100_EFFECT_REVERB) {
        return false;
    }
    const gp100_extra_effect_t *extra = gp100_extra_effect(family, slot->algorithm_index);
    if (extra != NULL) {
        return gp100_extra_trail_on(extra, slot->parameters);
    }
    const size_t count = gp100_effect_parameter_count(family, slot->algorithm_index);
    for (size_t index = 0u; index < count; ++index) {
        const char *name = gp100_effect_parameter_name(family, slot->algorithm_index, index);
        uint8_t storage;
        if (name != NULL && strcmp(name, "Trail") == 0 &&
            gp100_effect_parameter_storage_slot(family, slot->algorithm_index, index, &storage)) {
            return slot->parameters[storage] >= 0.5f;
        }
    }
    return false;
}

/* Switches the slot fade leaves as they were:
 *   - the Limitter crossfades to its look-ahead output itself, and the user amps ramp their wet signal;
 *   - Sweet and 999 Echo filter their dry signal while they run, also when off with Trail on, so off with
 *     Trail on is not the dry signal the fade would end on. */
static bool fades_itself(gp100_effect_family_t family, const gp100_effect_slot_state_t *slot)
{
    const uint16_t algorithm = slot->algorithm_index;
    const gp100_extra_effect_t *extra = gp100_extra_effect(family, algorithm);
    if (extra != NULL) {
        return (extra->flags & GP100_EXTRA_ALWAYS_RUNS) != 0u;
    }
    return (family == GP100_EFFECT_PRE_FX && algorithm == GP100_PRE_FX_LIMITTER) ||
           (family == GP100_EFFECT_AMPLIFIER && algorithm >= 46u && algorithm <= 50u) ||
           (family == GP100_EFFECT_DELAY && (algorithm == 0u || algorithm == 4u) && trail_on(family, slot));
}

/* Effects that play their input back later: their input fades in when they are switched on. */
static bool has_lines(gp100_effect_family_t family, uint16_t algorithm)
{
    const gp100_extra_effect_t *extra = gp100_extra_effect(family, algorithm);
    if (extra != NULL) {
        return (extra->flags & GP100_EXTRA_HAS_LINES) != 0u;
    }
    switch (family) {
    case GP100_EFFECT_PRE_FX:
        return algorithm >= 9u && algorithm <= 12u; /* OCTA, Pitch, P-Bend, Hammy */
    case GP100_EFFECT_MODULATION:
        return algorithm <= 5u || algorithm == GP100_MODULATION_ROTARY ||
               gp100_fx_slot_for_algorithm(algorithm, NULL); /* choruses, Detune, Flanger, Vibrato, user effects */
    case GP100_EFFECT_DELAY:
    case GP100_EFFECT_REVERB:
        return true;
    default:
        return false;
    }
}

/* What is left to do once a block has faded out. A delay with Trail off clears its lines itself but keeps
 * the filters on its echoes, which would ring out their last value when it comes back on; its reset clears
 * only that state (the lines count as empty), so it restarts too. Psyche starts empty by itself. Our own effects all
 * restart, but for one that is still ringing out. */
static uint8_t cleanup_for(gp100_effect_family_t family, const gp100_effect_slot_state_t *slot)
{
    if (gp100_extra_effect(family, slot->algorithm_index) != NULL) {
        return trail_on(family, slot) || fades_itself(family, slot) ? CLEANUP_NONE : CLEANUP_RESTART;
    }
    switch (family) {
    case GP100_EFFECT_PRE_FX:
    case GP100_EFFECT_MODULATION:
        return has_lines(family, slot->algorithm_index) ? CLEANUP_RESTART : CLEANUP_NONE;
    case GP100_EFFECT_DELAY:
        return slot->algorithm_index != GP100_DELAY_PSYCHE && !trail_on(family, slot) ? CLEANUP_RESTART
                                                                                       : CLEANUP_NONE;
    default:
        return CLEANUP_NONE;
    }
}

static void cleanup(gp100_effect_processor_t *processor, gp100_effect_family_t family,
                    gp100_effect_transition_t *transition)
{
    if (transition->cleanup == CLEANUP_RESTART) {
        /* process_slot resets it before it runs */
        if (family != GP100_EFFECT_PRE_FX && family != GP100_EFFECT_MODULATION) {
            gp100_extra_restart(processor, family); /* any family: delays, and our own effects */
        } else if (family == GP100_EFFECT_PRE_FX) {
            processor->pre_fx_loaded = false;
        } else if (family == GP100_EFFECT_MODULATION &&
                   gp100_fx_slot_for_algorithm(processor->modulation_algorithm, NULL)) {
            /* from its own copy: the recipe in the slot may be another one by now, with more memory */
            gp100_fx_builder_restart((gp100_fx_builder_t *)(void *)processor->modulation);
        } else {
            processor->modulation_loaded = false;
        }
        transition->cleanup = CLEANUP_NONE;
    }
}

/* Runs the effect as it always runs when on or off. */
static gp100_effect_processor_result_t run(gp100_effect_processor_t *processor, gp100_effect_family_t family,
                                           const gp100_effect_slot_state_t *slot, bool on, float *audio,
                                           size_t frames)
{
    gp100_effect_transition_t *transition = &processor->transition[family];
    const uint8_t settled = transition->settled;
    gp100_effect_slot_state_t running;
    const gp100_effect_slot_state_t *use = slot;
    gp100_effect_processor_result_t result;

    if (slot->enabled != on) {
        /* Field by field: a struct copy would be a call to newlib-nano's byte-wise memcpy. */
        running.enabled = on;
        running.algorithm_loaded = slot->algorithm_loaded;
        running.algorithm_index = slot->algorithm_index;
        running.family = slot->family;
        running.instance_id = slot->instance_id;
        for (size_t index = 0u; index < GP100_PARAMETERS_PER_FAMILY; ++index) {
            running.parameters[index] = slot->parameters[index];
        }
        use = &running;
    }
    transition->settled = on ? GP100_EFFECT_SETTLED_ON : GP100_EFFECT_SETTLED_OFF;
    result = gp100_effect_processor_process(processor, family, use, audio, frames);
    transition->settled = settled;
    return result;
}

static void start_on(gp100_effect_processor_t *processor, gp100_effect_family_t family, const float *audio,
                     size_t frames)
{
    if (family == GP100_EFFECT_EQUALIZER && frames != 0u) {
        /* A peaking band passes a steady input unchanged. */
        for (size_t band = 0u; band < GP100_EQUALIZER_BAND_COUNT; ++band) {
            gp100_equalizer_band_t *b = &processor->equalizer->bands[band];
            b->state.x1 = b->state.x2 = b->state.y1 = b->state.y2 = audio[0];
            b->state_right.x1 = b->state_right.x2 = b->state_right.y1 = b->state_right.y2 = audio[1];
        }
    }
}

static gp100_effect_processor_result_t step(gp100_effect_processor_t *processor, gp100_effect_family_t family,
                                            const gp100_effect_slot_state_t *slot, float *audio, size_t frames)
{
    gp100_effect_transition_t *transition = &processor->transition[family];
    const bool on = slot->enabled;
    gp100_effect_processor_result_t result;
    uint32_t position = transition->position;

    if (on != transition->target) {
        /* A new switch, or one undone before its fade ended (then the fade turns back from where it is). */
        const bool at_rest = position == (transition->target ? GP100_EFFECT_FADE_FRAMES : 0u);
        transition->target = on;
        if (at_rest) {
            transition->fade_input = on ? has_lines(family, slot->algorithm_index) : trail_on(family, slot);
        }
        if (on) {
            cleanup(processor, family, transition);
            if (at_rest) {
                start_on(processor, family, audio, frames);
            }
        }
    }
    if (on ? position >= GP100_EFFECT_FADE_FRAMES : position == 0u) {
        /* Faded out: the effect runs as off, and what it must not replay is cleared meanwhile (a restart
         * happens inside this run, so the block is not left unloaded for the next one). */
        if (!on) {
            cleanup(processor, family, transition);
        }
        result = run(processor, family, slot, on, audio, frames);
        transition->settled = on ? GP100_EFFECT_SETTLED_ON
                            : transition->cleanup == CLEANUP_NONE ? GP100_EFFECT_SETTLED_OFF
                                                                  : GP100_EFFECT_MOVING;
        return result;
    }

    const bool fade_input = transition->fade_input;
    for (size_t frame = 0u; frame < frames; ++frame) {
        if (on) {
            position += position < GP100_EFFECT_FADE_FRAMES ? 1u : 0u;
        } else {
            position -= position != 0u ? 1u : 0u;
        }
        const float t = fade_input ? (float)position * (1.0f / (float)GP100_EFFECT_FADE_FRAMES)
                        : position <= DEAF_FRAMES ? 0.0f
                        : (float)(position - DEAF_FRAMES) * (1.0f / (float)(GP100_EFFECT_FADE_FRAMES - DEAF_FRAMES));
        s_gain[frame] = t * t * (3.0f - 2.0f * t);
    }
    /* A loop, not memcpy (newlib-nano's copies a byte at a time): this file is built without
     * -ftree-loop-distribute-patterns (cmake/core.cmake). */
    for (size_t sample = 0u; sample < frames * 2u; ++sample) {
        s_dry[sample] = audio[sample];
    }
    if (fade_input) {
        for (size_t frame = 0u; frame < frames; ++frame) {
            audio[frame * 2u] *= s_gain[frame];
            audio[frame * 2u + 1u] *= s_gain[frame];
        }
    }
    result = run(processor, family, slot, true, audio, frames);
    if (result != GP100_EFFECT_PROCESSOR_PROCESSED) {
        /* The block passes its input as it came, not faded. */
        for (size_t sample = 0u; sample < frames * 2u; ++sample) {
            audio[sample] = s_dry[sample];
        }
        return result;
    }
    if (fade_input) {
        for (size_t frame = 0u; frame < frames; ++frame) {
            const float rest = 1.0f - s_gain[frame];
            audio[frame * 2u] += rest * s_dry[frame * 2u];
            audio[frame * 2u + 1u] += rest * s_dry[frame * 2u + 1u];
        }
    } else {
        for (size_t frame = 0u; frame < frames; ++frame) {
            const float gain = s_gain[frame];
            const float left = s_dry[frame * 2u];
            const float right = s_dry[frame * 2u + 1u];
            audio[frame * 2u] = left + gain * (audio[frame * 2u] - left);
            audio[frame * 2u + 1u] = right + gain * (audio[frame * 2u + 1u] - right);
        }
    }
    transition->position = (uint16_t)position;
    if (on && position == GP100_EFFECT_FADE_FRAMES) {
        transition->settled = GP100_EFFECT_SETTLED_ON;
    } else if (!on && position == 0u) {
        transition->cleanup = cleanup_for(family, slot);
        transition->settled = transition->cleanup == CLEANUP_NONE ? GP100_EFFECT_SETTLED_OFF : GP100_EFFECT_MOVING;
    } else {
        transition->settled = GP100_EFFECT_MOVING;
    }
    return result;
}

gp100_effect_processor_result_t gp100_effect_transition_process(gp100_effect_processor_t *processor,
                                                                gp100_effect_family_t family,
                                                                const gp100_effect_slot_state_t *slot,
                                                                float *interleaved_stereo, size_t frame_count)
{
    gp100_effect_transition_t *transition = &processor->transition[family];
    const uint32_t processed = processor->processed_blocks;
    const uint32_t bypassed = processor->bypassed_blocks;
    size_t done = 0u;

    if (!loaded(processor, family, slot->algorithm_index) || fades_itself(family, slot)) {
        /* A block that starts from a reset, or fades by itself, starts as it is. */
        gp100_effect_transition_settle(transition, slot->enabled);
        return gp100_effect_processor_process(processor, family, slot, interleaved_stereo, frame_count);
    }
    do {
        const size_t frames = frame_count - done < CHUNK_FRAMES ? frame_count - done : CHUNK_FRAMES;
        const gp100_effect_processor_result_t result =
            step(processor, family, slot, interleaved_stereo + 2u * done, frames);
        if (result != GP100_EFFECT_PROCESSOR_PROCESSED && result != GP100_EFFECT_PROCESSOR_BYPASSED) {
            return result;
        }
        done += frames;
    } while (done < frame_count);
    /* Count the call once, as on or off like the slot, however it was run. */
    processor->processed_blocks = processed + (slot->enabled ? 1u : 0u);
    processor->bypassed_blocks = bypassed + (slot->enabled ? 0u : 1u);
    return slot->enabled ? GP100_EFFECT_PROCESSOR_PROCESSED : GP100_EFFECT_PROCESSOR_BYPASSED;
}

void gp100_effect_transition_prepared(gp100_effect_processor_t *processor, gp100_effect_family_t family,
                                      const gp100_effect_slot_state_t *slot)
{
    gp100_effect_transition_t *transition = &processor->transition[family];

    /* Preparation runs while the engine is muted: a fade in progress ends at once, cleanup included. A
     * slot switched off that has not finished its fade gets the cleanup it would have got at its end. */
    if (!slot->enabled && transition->settled != GP100_EFFECT_SETTLED_OFF &&
        transition->cleanup == CLEANUP_NONE) {
        transition->cleanup = cleanup_for(family, slot);
    }
    cleanup(processor, family, transition);
    gp100_effect_transition_settle(transition, slot->enabled);
}

void gp100_effect_transition_cut(gp100_effect_processor_t *processor, gp100_effect_family_t family,
                                 const gp100_effect_slot_state_t *slot)
{
    if ((unsigned)family >= GP100_EFFECT_FAMILY_COUNT) {
        return;
    }
    gp100_effect_transition_t *transition = &processor->transition[family];
    if (transition->settled == GP100_EFFECT_SETTLED_OFF) {
        return;
    }
    gp100_effect_transition_settle(transition, false);
    if (!loaded(processor, family, slot->algorithm_index)) {
        return; /* it starts from a reset when it comes back */
    }
    transition->cleanup = cleanup_for(family, slot);
    transition->settled = transition->cleanup == CLEANUP_NONE ? GP100_EFFECT_SETTLED_OFF : GP100_EFFECT_MOVING;
}

void gp100_effect_transition_cut_slots(gp100_effect_processor_t *processors, size_t processor_count,
                                       const gp100_effect_slot_state_t *slots, size_t slot_count, uint32_t mask)
{
    for (size_t index = 0u; index < slot_count && index < 32u; ++index) {
        const gp100_effect_slot_state_t *slot = &slots[index];
        if ((mask & (UINT32_C(1) << index)) != 0u && slot->algorithm_loaded &&
            slot->instance_id < processor_count) {
            gp100_effect_transition_cut(&processors[slot->instance_id], slot->family, slot);
        }
    }
}

uint32_t gp100_effect_transition_leaving(const gp100_effect_processor_t *processors, size_t processor_count,
                                         const gp100_effect_slot_state_t *slots, size_t slot_count,
                                         uint32_t families)
{
    uint32_t leaving = 0u;

    for (size_t index = 0u; index < slot_count && index < 32u; ++index) {
        const gp100_effect_slot_state_t *slot = &slots[index];
        if (!slot->enabled && slot->algorithm_loaded && slot->instance_id < processor_count &&
            (unsigned)slot->family < GP100_EFFECT_FAMILY_COUNT &&
            (families & (UINT32_C(1) << slot->family)) != 0u &&
            processors[slot->instance_id].transition[slot->family].settled != GP100_EFFECT_SETTLED_OFF) {
            leaving |= UINT32_C(1) << index;
        }
    }
    return leaving;
}

uint32_t gp100_effect_transition_over_budget(const gp100_effect_processor_t *processors, size_t processor_count,
                                             const gp100_effect_slot_state_t *slots, size_t slot_count,
                                             unsigned budget,
                                             unsigned (*cost)(const gp100_effect_slot_state_t *slots, size_t index))
{
    const uint32_t leaving = gp100_effect_transition_leaving(processors, processor_count, slots, slot_count,
                                                             UINT32_MAX);
    unsigned running = 0u;

    if (leaving == 0u) {
        return 0u;
    }
    for (size_t index = 0u; index < slot_count && index < 32u; ++index) {
        const gp100_effect_slot_state_t *slot = &slots[index];
        if (slot->algorithm_loaded && (slot->enabled || (leaving & (UINT32_C(1) << index)) != 0u)) {
            running += cost(slots, index);
        }
    }
    return running > budget ? leaving : 0u;
}
