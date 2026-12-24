/* The fade of a slot switched on or off (effect_transition.c). */
#include "audio/effects/effect_processor.h"

#include "audio/effects/effect_catalog.h"

#include <assert.h>
#include <math.h>
#include <string.h>

#define FRAMES 64u
#define FADE_BLOCKS (GP100_EFFECT_FADE_FRAMES / FRAMES)

static gp100_effect_processor_storage_t s_storage;
static gp100_effect_processor_t s_processor;
static size_t s_frame;

static void load(gp100_effect_family_t family, size_t algorithm, gp100_effect_slot_state_t *slot)
{
    memset(slot, 0, sizeof(*slot));
    slot->enabled = true;
    slot->algorithm_loaded = true;
    slot->algorithm_index = (uint16_t)algorithm;
    slot->family = family;
    for (size_t index = 0u; index < gp100_effect_parameter_count(family, algorithm); ++index) {
        gp100_parameter_rule_t rule;
        assert(gp100_effect_parameter_rule(family, algorithm, index, slot->parameters, &rule));
        slot->parameters[rule.storage_slot] = rule.default_value;
    }
}

static void set(gp100_effect_family_t family, gp100_effect_slot_state_t *slot, size_t index, float value)
{
    gp100_parameter_rule_t rule;
    assert(gp100_effect_parameter_rule(family, slot->algorithm_index, index, slot->parameters, &rule));
    slot->parameters[rule.storage_slot] = value;
}

static float minimum(gp100_effect_family_t family, const gp100_effect_slot_state_t *slot, size_t index)
{
    gp100_parameter_rule_t rule;
    assert(gp100_effect_parameter_rule(family, slot->algorithm_index, index, slot->parameters, &rule));
    return rule.minimum;
}

static void *storage(gp100_effect_family_t family)
{
    switch (family) {
    case GP100_EFFECT_PRE_FX: return &s_storage.pre_fx;
    case GP100_EFFECT_DISTORTION: return &s_storage.distortion;
    case GP100_EFFECT_AMPLIFIER: return &s_storage.amplifier;
    case GP100_EFFECT_MODULATION: return &s_storage.modulation;
    case GP100_EFFECT_DELAY: return &s_storage.delay;
    case GP100_EFFECT_REVERB: return &s_storage.reverb;
    case GP100_EFFECT_NOISE_REDUCTION: return &s_storage.noise_reduction;
    case GP100_EFFECT_EQUALIZER: return &s_storage.equalizer;
    default: return &s_storage.cabinet;
    }
}

static void start(gp100_effect_family_t family, const gp100_effect_slot_state_t *slot)
{
    gp100_effect_processor_reset(&s_processor);
    assert(gp100_effect_processor_bind(&s_processor, family, storage(family)));
    assert(gp100_effect_processor_set_tempo_bpm(&s_processor, 120u));
    assert(gp100_effect_processor_prepare_slot(&s_processor, family, slot));
    s_frame = 0u;
}

/* A 233 Hz tone (amplitude `level`, 0 for silence) through the slot; `input` receives the block's input. */
static gp100_effect_processor_result_t block(gp100_effect_family_t family, const gp100_effect_slot_state_t *slot,
                                             float level, float *audio, float *input)
{
    for (size_t frame = 0u; frame < FRAMES; ++frame, ++s_frame) {
        const float value = level * sinf(6.2831853f * 233.08f * (float)s_frame / 44100.0f);
        audio[frame * 2u] = audio[frame * 2u + 1u] = value;
        if (input != NULL) {
            input[frame * 2u] = input[frame * 2u + 1u] = value;
        }
    }
    return gp100_effect_processor_process(&s_processor, family, slot, audio, FRAMES);
}

/* The largest second difference of the left channel over `frames` frames, from `history` on (two frames
 * before the first are taken from `history`). */
static float corner(const float *history, size_t frames)
{
    float largest = 0.0f;
    for (size_t frame = 2u; frame < frames; ++frame) {
        const float d = fabsf(history[frame * 2u] - 2.0f * history[frame * 2u - 2u] + history[frame * 2u - 4u]);
        largest = d > largest ? d : largest;
    }
    return largest;
}

/* Switching off and on again adds no corner sharper than the steady signal (input or output) has, the
 * slot counts each call once, and once faded out it passes its input unchanged. */
static void check_switch(gp100_effect_family_t family, size_t algorithm)
{
    enum { RUN = 24, OFF = 2 * FADE_BLOCKS + 4, TOTAL = RUN + OFF + RUN };
    static float output[TOTAL * FRAMES * 2u];
    static float input[TOTAL * FRAMES * 2u];
    gp100_effect_slot_state_t slot;
    float steady = 0.0f;

    load(family, algorithm, &slot);
    start(family, &slot);
    for (size_t b = 0u; b < TOTAL; ++b) {
        const uint32_t processed = s_processor.processed_blocks;
        const uint32_t bypassed = s_processor.bypassed_blocks;
        slot.enabled = b < RUN || b >= RUN + OFF;
        const gp100_effect_processor_result_t result =
            block(family, &slot, 0.25f, &output[b * FRAMES * 2u], &input[b * FRAMES * 2u]);
        assert(result == (slot.enabled ? GP100_EFFECT_PROCESSOR_PROCESSED : GP100_EFFECT_PROCESSOR_BYPASSED));
        assert(s_processor.processed_blocks == processed + (slot.enabled ? 1u : 0u));
        assert(s_processor.bypassed_blocks == bypassed + (slot.enabled ? 0u : 1u));
        if (b >= RUN + FADE_BLOCKS && b < RUN + OFF) {
            assert(memcmp(&output[b * FRAMES * 2u], &input[b * FRAMES * 2u], FRAMES * 2u * sizeof(float)) == 0);
        }
    }
    steady = corner(&output[8u * FRAMES * 2u], (RUN - 8u) * FRAMES);
    const float dry = corner(&input[8u * FRAMES * 2u], (RUN - 8u) * FRAMES);
    steady = dry > steady ? dry : steady;
    assert(corner(&output[(RUN - 1u) * FRAMES * 2u], (FADE_BLOCKS + 2u) * FRAMES) <= 1.5f * steady);
    /* An amplifier's filters stood still while it was off, so its input jumps when it comes back. The jump arrives with the delay
     * of the oversampled stage (7 samples), when the fade is a little further up. */
    assert(corner(&output[(RUN + OFF - 1u) * FRAMES * 2u], (FADE_BLOCKS + 2u) * FRAMES) <=
           (family == GP100_EFFECT_AMPLIFIER ? 1.6f : 1.5f) * steady);
}

/* The largest first difference of the left channel over `frames` frames from `history` on. */
static float jump(const float *history, size_t frames)
{
    float largest = 0.0f;
    for (size_t frame = 1u; frame < frames; ++frame) {
        const float d = fabsf(history[frame * 2u] - history[frame * 2u - 2u]);
        largest = d > largest ? d : largest;
    }
    return largest;
}

/* Switched off and back on within one fade: the fade turns back where it is, without a step (the gain
 * bends there: its slope changes sign), and once it is back the slot plays exactly what it would have
 * played had it never been switched. */
static void check_undo(gp100_effect_family_t family, size_t algorithm)
{
    enum { RUN = 24, TOTAL = RUN + 2 * FADE_BLOCKS + 8 };
    static float reference[TOTAL * FRAMES * 2u];
    static float output[TOTAL * FRAMES * 2u];
    static float input[TOTAL * FRAMES * 2u];
    gp100_effect_slot_state_t slot;

    load(family, algorithm, &slot);
    start(family, &slot);
    for (size_t b = 0u; b < TOTAL; ++b) {
        (void)block(family, &slot, 0.25f, &reference[b * FRAMES * 2u], NULL);
    }
    start(family, &slot);
    for (size_t b = 0u; b < TOTAL; ++b) {
        slot.enabled = b != RUN; /* one block off: half way down, then back up */
        (void)block(family, &slot, 0.25f, &output[b * FRAMES * 2u], &input[b * FRAMES * 2u]);
    }
    assert(s_processor.transition[family].settled == GP100_EFFECT_SETTLED_ON);
    assert(memcmp(output, reference, RUN * FRAMES * 2u * sizeof(float)) == 0);
    assert(memcmp(&output[(RUN + FADE_BLOCKS) * FRAMES * 2u], &reference[(RUN + FADE_BLOCKS) * FRAMES * 2u],
                  (TOTAL - RUN - FADE_BLOCKS) * FRAMES * 2u * sizeof(float)) == 0);
    float steady = jump(&reference[8u * FRAMES * 2u], (RUN - 8u) * FRAMES);
    const float dry = jump(&input[8u * FRAMES * 2u], (RUN - 8u) * FRAMES);
    steady = dry > steady ? dry : steady;
    assert(jump(&output[(RUN - 1u) * FRAMES * 2u], (FADE_BLOCKS + 2u) * FRAMES) <= 1.5f * steady);
}

/* Switched off and on again over silence, an effect with delay lines plays nothing it held before. */
static void check_nothing_replays(gp100_effect_family_t family, size_t algorithm, int trail_index)
{
    gp100_effect_slot_state_t slot;
    float audio[FRAMES * 2u];

    load(family, algorithm, &slot);
    if (trail_index >= 0) {
        set(family, &slot, (size_t)trail_index, 0.0f);
    }
    start(family, &slot);
    for (size_t b = 0u; b < 40u; ++b) {
        (void)block(family, &slot, 0.5f, audio, NULL);
    }
    slot.enabled = false;
    for (size_t b = 0u; b < FADE_BLOCKS + 2u; ++b) {
        (void)block(family, &slot, 0.0f, audio, NULL);
    }
    slot.enabled = true;
    for (size_t b = 0u; b < 80u; ++b) {
        assert(block(family, &slot, 0.0f, audio, NULL) == GP100_EFFECT_PROCESSOR_PROCESSED);
        for (size_t sample = 0u; sample < FRAMES * 2u; ++sample) {
            assert(audio[sample] == 0.0f);
        }
    }
}

/* Prepared again while it fades out (a cabinet reload prepares every slot without a preset change), an
 * effect with delay lines still restarts: nothing it held plays when it comes back on. `blocks` = how many
 * blocks of the fade ran before the preparation (0: switched off, not processed since). */
static void check_prepared_while_leaving(gp100_effect_family_t family, size_t algorithm, int trail_index,
                                         size_t blocks)
{
    gp100_effect_slot_state_t slot;
    float audio[FRAMES * 2u];

    load(family, algorithm, &slot);
    if (trail_index >= 0) {
        set(family, &slot, (size_t)trail_index, 0.0f);
    }
    start(family, &slot);
    for (size_t b = 0u; b < 40u; ++b) {
        (void)block(family, &slot, 0.5f, audio, NULL);
    }
    slot.enabled = false;
    for (size_t b = 0u; b < blocks; ++b) {
        (void)block(family, &slot, 0.0f, audio, NULL);
    }
    assert(s_processor.transition[family].settled != GP100_EFFECT_SETTLED_OFF);
    assert(gp100_effect_processor_prepare_slot(&s_processor, family, &slot));
    (void)block(family, &slot, 0.0f, audio, NULL);
    slot.enabled = true;
    for (size_t b = 0u; b < 80u; ++b) {
        assert(block(family, &slot, 0.0f, audio, NULL) == GP100_EFFECT_PROCESSOR_PROCESSED);
        for (size_t sample = 0u; sample < FRAMES * 2u; ++sample) {
            assert(audio[sample] == 0.0f);
        }
    }
}

static unsigned thirty(const gp100_effect_slot_state_t *slots, size_t index)
{
    (void)slots;
    (void)index;
    return 30u;
}

int main(void)
{
    gp100_effect_slot_state_t slot;
    float audio[FRAMES * 2u];
    float input[FRAMES * 2u];

    check_switch(GP100_EFFECT_DISTORTION, 1u);   /* Scream OD */
    check_switch(GP100_EFFECT_AMPLIFIER, 1u);    /* Bellman 59N */
    check_switch(GP100_EFFECT_MODULATION, 0u);   /* A-Chorus */
    check_switch(GP100_EFFECT_MODULATION, 6u);   /* Phaser */
    check_switch(GP100_EFFECT_PRE_FX, 10u);      /* Pitch */
    check_undo(GP100_EFFECT_DISTORTION, 1u);     /* Scream OD */
    check_undo(GP100_EFFECT_MODULATION, 0u);     /* A-Chorus */
    check_undo(GP100_EFFECT_PRE_FX, 10u);        /* Pitch */

    check_nothing_replays(GP100_EFFECT_MODULATION, 0u, -1);  /* A-Chorus: restarts */
    check_nothing_replays(GP100_EFFECT_MODULATION, 3u, -1);  /* Detune */
    check_nothing_replays(GP100_EFFECT_MODULATION, 12u, -1); /* Rotary */
    check_nothing_replays(GP100_EFFECT_PRE_FX, 10u, -1);     /* Pitch */
    check_nothing_replays(GP100_EFFECT_DELAY, 6u, 3);        /* Slapback, Trail off: its echo filter too */

    check_prepared_while_leaving(GP100_EFFECT_MODULATION, 0u, -1, 0u); /* A-Chorus, just switched off */
    check_prepared_while_leaving(GP100_EFFECT_MODULATION, 0u, -1, 1u); /* half way down */
    check_prepared_while_leaving(GP100_EFFECT_PRE_FX, 10u, -1, 1u);    /* Pitch */
    check_prepared_while_leaving(GP100_EFFECT_DELAY, 6u, 3, 1u);       /* Slapback, Trail off */

    /* Trail on: the tail rings on after the fade, and its input fades instead of stopping. */
    load(GP100_EFFECT_DELAY, 1u, &slot);                 /* P-Echo */
    set(GP100_EFFECT_DELAY, &slot, 1u, minimum(GP100_EFFECT_DELAY, &slot, 1u)); /* the echo comes soon */
    set(GP100_EFFECT_DELAY, &slot, 4u, 1.0f);            /* Trail */
    start(GP100_EFFECT_DELAY, &slot);
    for (size_t b = 0u; b < 40u; ++b) {
        (void)block(GP100_EFFECT_DELAY, &slot, 0.25f, audio, NULL);
    }
    slot.enabled = false;
    {
        float difference = 0.0f;
        for (size_t b = 0u; b < FADE_BLOCKS + 4u; ++b) {
            assert(block(GP100_EFFECT_DELAY, &slot, 0.25f, audio, input) == GP100_EFFECT_PROCESSOR_BYPASSED);
            if (b >= FADE_BLOCKS) {
                for (size_t sample = 0u; sample < FRAMES * 2u; ++sample) {
                    difference = fmaxf(difference, fabsf(audio[sample] - input[sample]));
                }
            }
        }
        assert(difference > 0.01f);
        assert(s_processor.transition[GP100_EFFECT_DELAY].settled == GP100_EFFECT_SETTLED_OFF);
    }

    /* An effect error in the middle of a fade (here P-Echo refusing a Time that is not a number) leaves the
     * block's input as it came, not the faded input the effect was about to get. */
    load(GP100_EFFECT_DELAY, 1u, &slot);                 /* P-Echo */
    set(GP100_EFFECT_DELAY, &slot, 4u, 1.0f);            /* Trail on: the input fades */
    start(GP100_EFFECT_DELAY, &slot);
    for (size_t b = 0u; b < 20u; ++b) {
        (void)block(GP100_EFFECT_DELAY, &slot, 0.25f, audio, NULL);
    }
    slot.enabled = false;
    (void)block(GP100_EFFECT_DELAY, &slot, 0.25f, audio, NULL);
    assert(s_processor.transition[GP100_EFFECT_DELAY].settled == GP100_EFFECT_MOVING);
    set(GP100_EFFECT_DELAY, &slot, 1u, NAN);
    assert(block(GP100_EFFECT_DELAY, &slot, 0.25f, audio, input) == GP100_EFFECT_PROCESSOR_ERROR);
    assert(memcmp(audio, input, sizeof(audio)) == 0);

    /* The slots still running while switched off (fading out, or waiting for their restart), which the CPU
     * limit has to count. */
    load(GP100_EFFECT_MODULATION, 0u, &slot);            /* A-Chorus */
    start(GP100_EFFECT_MODULATION, &slot);
    for (size_t b = 0u; b < 4u; ++b) {
        (void)block(GP100_EFFECT_MODULATION, &slot, 0.25f, audio, NULL);
    }
    assert(gp100_effect_transition_leaving(&s_processor, 1u, &slot, 1u, UINT32_MAX) == 0u); /* on: counted as on */
    slot.enabled = false;
    assert(gp100_effect_transition_leaving(&s_processor, 1u, &slot, 1u, UINT32_MAX) == 1u); /* switched, not run yet */
    for (size_t b = 0u; b < FADE_BLOCKS; ++b) {
        (void)block(GP100_EFFECT_MODULATION, &slot, 0.25f, audio, NULL);
        assert(gp100_effect_transition_leaving(&s_processor, 1u, &slot, 1u, UINT32_MAX) == 1u); /* fading, then restart */
    }
    (void)block(GP100_EFFECT_MODULATION, &slot, 0.25f, audio, NULL);
    assert(s_processor.transition[GP100_EFFECT_MODULATION].settled == GP100_EFFECT_SETTLED_OFF);
    assert(gp100_effect_transition_leaving(&s_processor, 1u, &slot, 1u, UINT32_MAX) == 0u);
    /* Over the limit only while the leaving slot and one that is on (here a block that comes back) both
     * run: 30 + 30 against 45 must stop the leaving one; within 76 it fades. */
    {
        gp100_effect_slot_state_t pair[2];
        pair[0] = slot;
        pair[0].enabled = true;
        (void)block(GP100_EFFECT_MODULATION, &pair[0], 0.25f, audio, NULL);
        pair[0].enabled = false;
        load(GP100_EFFECT_DELAY, 1u, &pair[1]);
        pair[1].instance_id = 1u;                         /* runs on another processor */
        assert(gp100_effect_transition_over_budget(&s_processor, 1u, pair, 2u, 45u, thirty) == 1u);
        assert(gp100_effect_transition_over_budget(&s_processor, 1u, pair, 2u, 76u, thirty) == 0u);
        pair[1].enabled = false;                          /* nothing comes back: the leaving one fits */
        assert(gp100_effect_transition_over_budget(&s_processor, 1u, pair, 2u, 45u, thirty) == 0u);
        assert(gp100_effect_transition_leaving(&s_processor, 1u, pair, 2u,
                                               1u << GP100_EFFECT_NOISE_REDUCTION) == 0u); /* not a gate */
        for (size_t b = 0u; b < FADE_BLOCKS + 1u; ++b) {
            (void)block(GP100_EFFECT_MODULATION, &pair[0], 0.25f, audio, NULL);
        }
        pair[1].enabled = true;
        assert(gp100_effect_transition_over_budget(&s_processor, 1u, pair, 2u, 45u, thirty) == 0u); /* settled */
    }
    slot.enabled = true;
    (void)block(GP100_EFFECT_MODULATION, &slot, 0.25f, audio, NULL);
    slot.enabled = false;
    gp100_effect_transition_cut_slots(&s_processor, 1u, &slot, 1u, 1u);
    (void)block(GP100_EFFECT_MODULATION, &slot, 0.25f, audio, NULL);       /* the cut's restart */
    assert(gp100_effect_transition_leaving(&s_processor, 1u, &slot, 1u, UINT32_MAX) == 0u);

    /* EQ: switched on, a steady input comes out steady (the bands start from its level), not with what the
     * bands held when switched off. */
    load(GP100_EFFECT_EQUALIZER, 0u, &slot);
    set(GP100_EFFECT_EQUALIZER, &slot, 0u, 50.0f);
    start(GP100_EFFECT_EQUALIZER, &slot);
    for (size_t b = 0u; b < 20u; ++b) {
        (void)block(GP100_EFFECT_EQUALIZER, &slot, 0.5f, audio, NULL);
    }
    slot.enabled = false;
    for (size_t b = 0u; b < FADE_BLOCKS + 2u; ++b) {
        (void)block(GP100_EFFECT_EQUALIZER, &slot, 0.5f, audio, NULL);
    }
    slot.enabled = true;
    {
        float previous = 0.3f;
        for (size_t b = 0u; b < FADE_BLOCKS + 2u; ++b) {
            for (size_t sample = 0u; sample < FRAMES * 2u; ++sample) {
                audio[sample] = 0.3f;
            }
            assert(gp100_effect_processor_process(&s_processor, GP100_EFFECT_EQUALIZER, &slot, audio, FRAMES) ==
                   GP100_EFFECT_PROCESSOR_PROCESSED);
            for (size_t frame = 0u; frame < FRAMES; ++frame) {
                assert(fabsf(audio[frame * 2u] - 0.3f) < 0.01f);
                assert(fabsf(audio[frame * 2u] - previous) < 1e-3f);
                previous = audio[frame * 2u];
            }
        }
    }

    /* A slot cut (switched off for the CPU limit) passes its input from the next block on, and so does one
     * whose fade is cut short by a preparation (a preset change). */
    load(GP100_EFFECT_MODULATION, 0u, &slot);
    start(GP100_EFFECT_MODULATION, &slot);
    for (size_t b = 0u; b < 10u; ++b) {
        (void)block(GP100_EFFECT_MODULATION, &slot, 0.25f, audio, NULL);
    }
    slot.enabled = false;
    gp100_effect_transition_cut_slots(&s_processor, 1u, &slot, 1u, 1u); /* instance 0 */
    assert(block(GP100_EFFECT_MODULATION, &slot, 0.25f, audio, input) == GP100_EFFECT_PROCESSOR_BYPASSED);
    assert(memcmp(audio, input, sizeof(audio)) == 0);
    slot.enabled = true;
    for (size_t b = 0u; b < 10u; ++b) {
        (void)block(GP100_EFFECT_MODULATION, &slot, 0.25f, audio, NULL);
    }
    slot.enabled = false;
    (void)block(GP100_EFFECT_MODULATION, &slot, 0.25f, audio, NULL);
    assert(s_processor.transition[GP100_EFFECT_MODULATION].settled == GP100_EFFECT_MOVING);
    assert(gp100_effect_processor_prepare_slot(&s_processor, GP100_EFFECT_MODULATION, &slot));
    assert(block(GP100_EFFECT_MODULATION, &slot, 0.25f, audio, input) == GP100_EFFECT_PROCESSOR_BYPASSED);
    assert(memcmp(audio, input, sizeof(audio)) == 0);

    /* Not loaded yet: the first block starts as switched, with no fade. */
    load(GP100_EFFECT_MODULATION, 9u, &slot);              /* Sine Trem */
    slot.enabled = false;
    start(GP100_EFFECT_MODULATION, &slot);
    assert(block(GP100_EFFECT_MODULATION, &slot, 0.25f, audio, input) == GP100_EFFECT_PROCESSOR_BYPASSED);
    assert(memcmp(audio, input, sizeof(audio)) == 0);
    return 0;
}
