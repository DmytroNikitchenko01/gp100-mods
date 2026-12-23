#ifndef GP100_PRESET_STORE_H
#define GP100_PRESET_STORE_H

#include "flash_update.h"
#include "preset_record.h"

#define GP100_PRESET_STORE_GROUP_SIZE 4u
/* Two regions of 25 groups: slots 0 to 99 and 100 to 199. Older versions know the first one, up to slot 98. */
#define GP100_PRESET_STORE_GROUP_COUNT 25u
#define GP100_PRESET_STORE_SLOTS \
    (GP100_PRESET_STORE_GROUP_COUNT * GP100_PRESET_STORE_GROUP_SIZE)
#define GP100_PRESET_STORE_BYTES \
    (GP100_PRESET_STORE_GROUP_COUNT * 2u * GP100_FLASH_SECTOR_SIZE)
#define GP100_PRESET_LEGACY_BYTES \
    (GP100_LEGACY_PRESETS * GP100_PRESET_RECORD_SIZE)

/* Pointers are mapped flash, beginning at GP100_PRESET_STORE_BASE, GP100_PRESET_STORE2_BASE and GP100_USER_PRESET_BASE. */
typedef struct gp100_preset_regions {
    const uint8_t *first;
    const uint8_t *second;
    const uint8_t *legacy;
} gp100_preset_regions_t;

bool gp100_preset_store_load(const gp100_preset_regions_t *regions,
                             uint16_t slot, gp100_preset_record_t *record);
bool gp100_preset_store_save(const gp100_preset_regions_t *regions,
                             const gp100_flash_update_hooks_t *hooks,
                             uint8_t workspace[GP100_FLASH_SECTOR_SIZE],
                             uint16_t slot, const gp100_preset_record_t *record);

#endif
