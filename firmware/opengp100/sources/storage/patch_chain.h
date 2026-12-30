#ifndef GP100_PATCH_CHAIN_H
#define GP100_PATCH_CHAIN_H

#include "preset_record.h"
#include "audio/effects/effect_runtime.h"

/* GP100_PATCH_MAX_BLOCKS (preset_record.h): a chain of up to GP100_PATCH_V1_BLOCKS is stored with one fixed
 * 68-byte place per block (chain version 1), a longer one with packed blocks (version 2). Both in the same record. */
#define GP100_PATCH_V1_BLOCKS 8u
/* Where a record holds its chain (from, to); the expression links come behind it. */
#define GP100_PATCH_CHAIN_BEGIN 0x00eu
#define GP100_PATCH_CHAIN_END 0x240u
#define GP100_PATCH_UNKNOWN_ALGORITHM UINT16_MAX
/* The effect memory pool: nine delays with any other effects that fit the power limit. One plain number, also used by
 * linker/gp100_flexspi.ld and the sim. */
#define GP100_PATCH_DSP_POOL 0x00e00000
#define GP100_PATCH_DSP_BYTES ((size_t)GP100_PATCH_DSP_POOL)
#define GP100_PATCH_DSP_ALIGNMENT 8u
#define GP100_PATCH_FOOTSWITCH_EXP (1u << GP100_STOMP_FOOTSWITCH_COUNT)

typedef struct gp100_patch_block {
    uint8_t id;
    gp100_effect_family_t family;
    uint16_t algorithm;
    bool enabled;
    uint8_t footswitches;
    float parameters[GP100_PARAMETERS_PER_FAMILY];
} gp100_patch_block_t;

/* MIDI switches (issue #58): an effect can be on one of them, 0 = none. CC GP100_PATCH_MIDI_SWITCH_CC is switch 1. */
#define GP100_PATCH_MIDI_SWITCHES 15u
#define GP100_PATCH_MIDI_SWITCH_CC 102u
#define GP100_PATCH_EXPRESSION_LINKS 3u     /* knobs that the expression pedal can move at once */
#define GP100_PATCH_ANY_KNOB 0xffu

typedef struct gp100_patch_expression {
    uint8_t block_id;
    uint8_t parameter;
    float heel;
    float toe;
} gp100_patch_expression_t;

typedef enum gp100_patch_result {
    GP100_PATCH_OK,
    GP100_PATCH_FULL,
    GP100_PATCH_CPU_LIMIT,
    GP100_PATCH_MEMORY_LIMIT,
    GP100_PATCH_INVALID,
    GP100_PATCH_EXPRESSION_FULL     /* only from the editor on the pedal: all links are taken */
} gp100_patch_result_t;

/* Name, tempo and levels use the common record fields. The chain has its own
 * magic, version, slot identities and parameter encoding. */
void gp100_patch_init(gp100_preset_record_t *preset);
bool gp100_patch_is_native(const gp100_preset_record_t *preset);
bool gp100_patch_validate(const gp100_preset_record_t *preset);
/* Like gp100_patch_validate, but a chain over the CPU budget is accepted (loading and saving stored presets). */
bool gp100_patch_validate_stored(const gp100_preset_record_t *preset);
/* A stored preset with more than 8 effects from 0.11 to 0.17 of DmytroNikitchenko's fork, whose packed blocks look different:
 * brings it into the form of this firmware. True = it was one. Any other preset stays as it is. */
bool gp100_patch_import(gp100_preset_record_t *preset);
size_t gp100_patch_count(const gp100_preset_record_t *preset);
bool gp100_patch_block_at(const gp100_preset_record_t *preset, size_t position,
                          gp100_patch_block_t *block);
/* Which of the first `count` presets hold the modulation effect `algorithm`: their positions, at most `capacity`. */
size_t gp100_patch_modulation_usage(bool (*load)(void *context, uint16_t position, gp100_preset_record_t *preset),
                                    uint16_t count, uint16_t algorithm, uint16_t *positions, size_t capacity);
/* One of the pedal's links, 0 to GP100_PATCH_EXPRESSION_LINKS - 1, and its effect. False = none there, or its knob is gone. */
bool gp100_patch_expression_at(const gp100_preset_record_t *preset, size_t index,
                               gp100_patch_expression_t *assignment,
                               gp100_patch_block_t *block);
/* The number of the link onto this knob (GP100_PATCH_ANY_KNOB: the first onto this effect); GP100_PATCH_EXPRESSION_LINKS = none. */
size_t gp100_patch_expression_find(const gp100_preset_record_t *preset, uint8_t block_id, uint8_t parameter);
/* The first link and, if requested, its effect. False = the pedal moves no knob. */
bool gp100_patch_expression_get(const gp100_preset_record_t *preset,
                                 gp100_patch_expression_t *assignment,
                                 gp100_patch_block_t *block);
/* Puts a link at `index`, or behind the others when there are fewer; a link of another number onto the same knob goes. NULL removes
 * the link, and those behind it move up. False = not possible (four links, a value out of range, over the CPU limit): unchanged. */
bool gp100_patch_expression_set_at(gp100_preset_record_t *preset, size_t index,
                                   const gp100_patch_expression_t *assignment);
bool gp100_patch_expression_clear_block(gp100_preset_record_t *preset, uint8_t block_id);
/* The first link; the others stay. NULL clears all of them and returns the expression pedal to volume mode. */
bool gp100_patch_expression_set(gp100_preset_record_t *preset,
                                const gp100_patch_expression_t *assignment);
/* Update the active mode and flip the linked effect that has the toe switch (one at most). */
bool gp100_patch_expression_set_mode(gp100_preset_record_t *preset,
                                      gp100_expression_pedal_target_t mode);
/* The CPU budget of a chain and what one effect is charged against it (units of 10,000 cycles per 64-frame block).
 * The budget depends on whether the host is streaming USB audio (the application tells us each main-loop pass): the USB
 * interrupts take about a quarter of the cycles, so that limit is much lower. Edits are checked against the current one. */
void gp100_patch_set_usb_audio(bool streaming);
bool gp100_patch_usb_audio(void);
/* Saved editor configuration. Full power uses the standalone budget for both paths. */
bool gp100_patch_limits_valid(const uint8_t *limits);
void gp100_patch_restore_limits(const uint8_t *limits);
/* Experiments: change both limits until power-off (standalone 8..200, USB audio 8..standalone). False = refused. */
bool gp100_patch_set_budgets(unsigned standalone, unsigned usb_audio);
unsigned gp100_patch_cpu_budget(void);              /* the current limit */
unsigned gp100_patch_cpu_budget_standalone(void);
unsigned gp100_patch_cpu_budget_usb_audio(void);
unsigned gp100_patch_chain_cpu(const gp100_preset_record_t *preset);
/* Safety net for what actually runs: switch off enabled blocks of a copy of the running slots (the cheapest one that is
 * enough, else the heaviest) until the charge fits the budget. Returns how many were switched off. The stored preset is never changed by this, so a heavy
 * standalone preset cannot freeze the pedal when USB audio starts (and it comes back when streaming stops). */
size_t gp100_patch_shed_slots(gp100_effect_slot_state_t slots[GP100_PATCH_MAX_BLOCKS], unsigned budget);
/* The charge of an effect on its own. A chain with several cabinets costs more than the sum: see the next two. */
unsigned gp100_patch_effect_cpu_cost(gp100_effect_family_t family, size_t algorithm);
/* The slot whose cabinet gets the fast memory (DTCM has room for one): the first one, or GP100_PATCH_MAX_BLOCKS. */
size_t gp100_patch_fast_cabinet(const gp100_effect_slot_state_t slots[GP100_PATCH_MAX_BLOCKS]);
/* The charge of a loaded slot in its chain: every cabinet but the fast one works from SDRAM and is charged for it. */
unsigned gp100_patch_slot_cpu_cost(const gp100_effect_slot_state_t slots[GP100_PATCH_MAX_BLOCKS], size_t index);
/* What a chain is charged for each cabinet after the first. */
unsigned gp100_patch_next_cabinet_cpu_cost(void);
/* The second cabinet a slot of the family Cabinet asks for: 0 = none. */
unsigned gp100_patch_second_cabinet(const gp100_effect_slot_state_t *slot);
/* What a cabinet's other knobs add to its charge while they are not at 0: `count` lines of storage slots (one bit each: any of
 * them) and what they cost. */
typedef struct gp100_patch_cabinet_cost {
    uint16_t slots;
    uint8_t cost;
} gp100_patch_cabinet_cost_t;
const gp100_patch_cabinet_cost_t *gp100_patch_cabinet_costs(size_t *count);
size_t gp100_patch_state_bytes(gp100_effect_family_t family, size_t algorithm);

gp100_patch_result_t gp100_patch_insert(gp100_preset_record_t *preset,
                                        size_t position,
                                        gp100_effect_family_t family,
                                        size_t algorithm);
gp100_patch_result_t gp100_patch_replace(gp100_preset_record_t *preset,
                                         size_t position,
                                         gp100_effect_family_t family,
                                         size_t algorithm);
bool gp100_patch_remove(gp100_preset_record_t *preset, size_t position);
bool gp100_patch_move(gp100_preset_record_t *preset, size_t from, size_t to);
/* gp100_patch_update for turned knobs: a cabinet's can cost more, so it is refused when the chain has no room for that. */
gp100_patch_result_t gp100_patch_turn(gp100_preset_record_t *preset, const gp100_patch_block_t *block);
bool gp100_patch_update(gp100_preset_record_t *preset,
                        const gp100_patch_block_t *block);
/* The MIDI switch (1 to GP100_PATCH_MIDI_SWITCHES) that switches this effect, 0 = none. */
unsigned gp100_patch_midi_switch(const gp100_preset_record_t *preset, uint8_t block_id);
/* False = no such effect or switch: unchanged. */
bool gp100_patch_set_midi_switch(gp100_preset_record_t *preset, uint8_t block_id, unsigned midi_switch);
/* Every effect on this MIDI switch on or off. True = something changed. */
bool gp100_patch_apply_midi_switch(gp100_preset_record_t *preset, unsigned midi_switch, bool enabled);
bool gp100_patch_toggle_footswitch(gp100_preset_record_t *preset,
                                   size_t footswitch);

#endif
