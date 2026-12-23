#include "preset_store.h"
#include "flash_commit.h"
#include "patch_chain.h"

#include <string.h>

#define PRESET_STORE_TAG UINT32_C(0x3150474f) /* OGP1 */
#define GROUP_PAYLOAD_BYTES \
    (GP100_PRESET_STORE_GROUP_SIZE * GP100_PRESET_RECORD_SIZE)
#define GROUP_SECTOR_BYTES (2u * GP100_FLASH_SECTOR_SIZE)

_Static_assert(GROUP_PAYLOAD_BYTES <=
    GP100_FLASH_SECTOR_SIZE - GP100_FLASH_PAGE_SIZE,
    "One sector must fit a preset group and its commit page");
_Static_assert(GP100_USER_PRESETS <= 2u * GP100_PRESET_STORE_SLOTS,
    "Every slot needs a place in one of the regions");

/* What a group holds before anything was saved in it. */
static void copy_legacy(const gp100_preset_regions_t *regions, uint16_t slot, uint8_t *record)
{
    if (slot < GP100_LEGACY_PRESETS) {
        memcpy(record, regions->legacy + slot * GP100_PRESET_RECORD_SIZE, GP100_PRESET_RECORD_SIZE);
    } else {
        memset(record, UINT8_MAX, GP100_PRESET_RECORD_SIZE);
    }
}

static const uint8_t *latest_group(const uint8_t *group, uint32_t *generation)
{
    const uint8_t *second = group + GP100_FLASH_SECTOR_SIZE;
    uint32_t first_generation;
    uint32_t second_generation;
    const bool first_valid = gp100_flash_commit_read(
        group, GROUP_PAYLOAD_BYTES, PRESET_STORE_TAG, &first_generation);
    const bool second_valid = gp100_flash_commit_read(
        second, GROUP_PAYLOAD_BYTES, PRESET_STORE_TAG, &second_generation);

    if (second_valid && (!first_valid ||
            gp100_flash_generation_newer(second_generation, first_generation))) {
        *generation = second_generation;
        return second;
    }
    if (first_valid) {
        *generation = first_generation;
        return group;
    }
    return NULL;
}

bool gp100_preset_store_load(const gp100_preset_regions_t *regions,
                             uint16_t slot, gp100_preset_record_t *record)
{
    uint32_t generation;

    if (regions == NULL || regions->first == NULL || regions->second == NULL ||
        regions->legacy == NULL || record == NULL || slot >= GP100_USER_PRESETS) {
        return false;
    }
    const uint8_t *group = latest_group(
        (slot < GP100_PRESET_STORE_SLOTS ? regions->first : regions->second) +
        (slot % GP100_PRESET_STORE_SLOTS / GP100_PRESET_STORE_GROUP_SIZE) * GROUP_SECTOR_BYTES, &generation);
    if (group == NULL) {
        copy_legacy(regions, slot, record->bytes);
    } else {
        memcpy(record->bytes, group + (slot % GP100_PRESET_STORE_GROUP_SIZE) * GP100_PRESET_RECORD_SIZE,
               sizeof(record->bytes));
    }
    return gp100_patch_validate_stored(record);
}

bool gp100_preset_store_save(const gp100_preset_regions_t *regions,
                             const gp100_flash_update_hooks_t *hooks,
                             uint8_t workspace[GP100_FLASH_SECTOR_SIZE],
                             uint16_t slot, const gp100_preset_record_t *record)
{
    uint32_t generation = 0u;

    if (regions == NULL || regions->first == NULL || regions->second == NULL ||
        regions->legacy == NULL || hooks == NULL ||
        hooks->read == NULL || hooks->erase_sector == NULL ||
        hooks->program_page == NULL ||
        workspace == NULL || slot >= GP100_USER_PRESETS ||
        !gp100_patch_validate_stored(record)) {
        return false;
    }
    gp100_preset_record_t stored = *record;
    gp100_patch_compact(&stored);
    const bool in_first = slot < GP100_PRESET_STORE_SLOTS;
    const uint8_t *region = in_first ? regions->first : regions->second;
    const size_t group_index = slot % GP100_PRESET_STORE_SLOTS / GP100_PRESET_STORE_GROUP_SIZE;
    const size_t group_offset = group_index * GROUP_SECTOR_BYTES;
    const uint8_t *first = region + group_offset;
    const uint8_t *current = latest_group(first, &generation);
    const size_t record_offset =
        (slot % GP100_PRESET_STORE_GROUP_SIZE) * GP100_PRESET_RECORD_SIZE;

    if (current == NULL) {
        const uint16_t start = (uint16_t)(slot - slot % GP100_PRESET_STORE_GROUP_SIZE);
        for (uint16_t i = 0u; i < GP100_PRESET_STORE_GROUP_SIZE; ++i) {
            copy_legacy(regions, (uint16_t)(start + i), workspace + i * GP100_PRESET_RECORD_SIZE);
        }
    } else {
        if (memcmp(current + record_offset, stored.bytes, sizeof(stored)) == 0) {
            return true;
        }
        memcpy(workspace, current, GROUP_PAYLOAD_BYTES);
    }
    memcpy(workspace + record_offset, stored.bytes, sizeof(stored));

    const size_t target_offset = group_offset +
        (current == first ? GP100_FLASH_SECTOR_SIZE : 0u);
    const uint32_t address = (in_first ? GP100_PRESET_STORE_BASE : GP100_PRESET_STORE2_BASE) +
        (uint32_t)target_offset;
    if (!gp100_flash_bytes_are_erased(region + target_offset, GP100_FLASH_SECTOR_SIZE) &&
        !hooks->erase_sector(hooks->context, address)) {
        return false;
    }
    return gp100_flash_commit_write(hooks, address, workspace, GROUP_PAYLOAD_BYTES,
                                    PRESET_STORE_TAG, generation + 1u);
}
