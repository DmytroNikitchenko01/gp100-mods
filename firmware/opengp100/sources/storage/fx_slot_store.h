#ifndef GP100_FX_SLOT_STORE_H
#define GP100_FX_SLOT_STORE_H

/* Flash slots for the user's effect-builder recipes (blobs, audio/effects/builder/fx_builder.h). One 4 KB sector per slot,
 * the blob (<= 4 KB, self-describing: magic, length, CRC-32) at the start of it, an erased sector = empty slot.
 * The area (0x6a9000..0x6b9000) lies behind the stock cabinet bank (update section 2 ends at 0x6a8500) and before the
 * user-amp bank (0x6c0000); the stock flash dump has it blank, the updater never writes it and the factory-reset plan
 * does not list it, so updates and factory resets keep the slots (like the NAM captures).
 * VERIFY BEFORE FLASHING A REAL PEDAL: nothing has written this area on a real pedal yet. */

#include <stdint.h>

#define GP100_FX_SLOT_BASE UINT32_C(0x006a9000)
#define GP100_FX_SLOT_COUNT 16u
#define GP100_FX_SLOT_BYTES 0x1000u
#define GP100_FX_SLOT_END (GP100_FX_SLOT_BASE + GP100_FX_SLOT_COUNT * GP100_FX_SLOT_BYTES)
#define GP100_FX_SLOT_ADDRESS(slot) (GP100_FX_SLOT_BASE + (uint32_t)(slot) * GP100_FX_SLOT_BYTES)

#endif
