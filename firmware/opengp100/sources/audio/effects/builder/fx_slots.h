#ifndef GP100_FX_SLOTS_H
#define GP100_FX_SLOTS_H

#include "audio/effects/builder/fx_builder.h"
#include "storage/fx_slot_store.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/*
 * The 16 user effect slots as the rest of the firmware sees them: the algorithm ids 0x4f470100 + slot (modulation
 * algorithms 13..28) get their name, knobs, ranges and cost from the recipe stored in the slot. The flash is read in place
 * through a reader (like the NAM captures); info is cached and rebuilt by gp100_fx_slots_changed().
 */
#define GP100_FX_SLOT_ID_BASE UINT32_C(0x4f470100)

typedef enum gp100_fx_slot_state {
    GP100_FX_SLOT_EMPTY = 0,
    GP100_FX_SLOT_OK,
    GP100_FX_SLOT_NEEDS_NEWER,   /* recipe from a newer app/firmware: the effect passes audio */
    GP100_FX_SLOT_BAD            /* damaged: the effect passes audio */
} gp100_fx_slot_state_t;

typedef struct gp100_fx_slot_info {
    uint8_t state;
    uint8_t cost;            /* charge units (patch_chain scale) */
    uint8_t group;           /* recipe group (family index); only modulation (6) is honoured for now */
    uint8_t control_count;
    uint16_t length;         /* blob bytes */
    uint32_t memory;         /* bytes of delay memory */
    char name[GP100_FXB_NAME_MAX + 1u];
    char short_name[GP100_FXB_SHORT_MAX + 1u];
    gp100_fxb_control_t control[GP100_FXB_MAX_CONTROLS];
    float step[GP100_FXB_MAX_CONTROLS];   /* one click of each knob */
} gp100_fx_slot_info_t;

/* Returns the slot's flash (GP100_FX_SLOT_BYTES long) or NULL. */
typedef const uint8_t *(*gp100_fx_slot_reader_t)(uint8_t slot, size_t *size);
void gp100_fx_slots_set_reader(gp100_fx_slot_reader_t reader);
/* A slot was written or erased: re-read every slot, and make running effects reload. */
void gp100_fx_slots_changed(void);
uint32_t gp100_fx_slots_generation(void);

/* slot >= GP100_FX_SLOT_COUNT gives an empty info. Never NULL. */
const gp100_fx_slot_info_t *gp100_fx_slot_info(unsigned slot);
/* The blob of a slot in state OK / NEEDS_NEWER / BAD, or NULL for an empty slot. */
const uint8_t *gp100_fx_slot_blob(unsigned slot, size_t *length);

/* Text shown for a slot: the recipe name, or "(empty)" / "Newer FW" / "Bad FX". */
const char *gp100_fx_slot_display_name(unsigned slot);
/* Knobs the effect shows: control_count for OK slots, 1 (a dummy "-") otherwise. */
size_t gp100_fx_slot_parameter_count(unsigned slot);
const char *gp100_fx_slot_parameter_name(unsigned slot, size_t index);
/* min/max/default of knob `index` in its own unit. */
bool gp100_fx_slot_parameter_range(unsigned slot, size_t index, float *minimum, float *maximum, float *def);
/* "4.0Hz", "50", ... like the other effects. Returns the text length, or -1. */
/* One click of a knob: 1, or finer for a small range (0..1: 0.01). */
float gp100_fx_slot_parameter_step(unsigned slot, size_t index);
int gp100_fx_slot_format_value(unsigned slot, size_t index, float value, char *output, size_t output_size);

/* Algorithm helpers: modulation index <-> slot. */
bool gp100_fx_slot_for_algorithm(size_t algorithm_index, unsigned *slot);

#ifdef __cplusplus
}
#endif

#endif
