#include "factory_reset_plan.h"
#include "flash_layout.h"
#include "device_identity.h"
#include "preset_store.h"
#include "expression_calibration_record.h"
#include "protocol/midi/sysex/vendor_sysex_user_amp.h"

#define GP100_RESET_CABINET_START UINT32_C(0x006e0000)
#define GP100_RESET_CABINET_SECTORS 32u
#define GP100_RESET_SETTINGS_START UINT32_C(0x007f0000)
#define GP100_RESET_SETTINGS_SECTORS 9u
#define GP100_RESET_GENRE_START UINT32_C(0x007f9000)
#define GP100_RESET_GENRE_SECTORS 5u
#define GP100_RESET_USER_AMP_DESCRIPTOR_START UINT32_C(0x006c0000)
#define GP100_RESET_USER_AMP_DESCRIPTOR_SECTORS 1u
#define GP100_RESET_USER_AMP_BLOB_SECTORS \
    ((GP100_SYSEX_USER_AMP_SLOT_COUNT * GP100_SYSEX_USER_AMP_BLOB_BYTES + \
      GP100_FACTORY_RESET_SECTOR_BYTES - 1u) / GP100_FACTORY_RESET_SECTOR_BYTES)
#define GP100_RESET_CALIBRATION_SECTORS \
    (GP100_EXPRESSION_CALIBRATION_FLASH_BYTES / GP100_FACTORY_RESET_SECTOR_BYTES)

#define GP100_RESET_PRESET_FIRST_STEP \
    GP100_RESET_CABINET_SECTORS
#define GP100_RESET_SETTINGS_FIRST_STEP \
    (GP100_RESET_PRESET_FIRST_STEP + GP100_RESET_PRESET_SECTORS)
#define GP100_RESET_GENRE_FIRST_STEP \
    (GP100_RESET_SETTINGS_FIRST_STEP + \
     GP100_RESET_SETTINGS_SECTORS)
#define GP100_RESET_DESCRIPTOR_FIRST_STEP \
    (GP100_RESET_GENRE_FIRST_STEP + GP100_RESET_GENRE_SECTORS)
#define GP100_RESET_PRESET2_FIRST_STEP \
    (GP100_RESET_DESCRIPTOR_FIRST_STEP + GP100_RESET_USER_AMP_DESCRIPTOR_SECTORS)
#define GP100_RESET_PRESET2_SECTORS \
    (GP100_PRESET_STORE_BYTES / GP100_FACTORY_RESET_SECTOR_BYTES)

_Static_assert(
    GP100_RESET_PRESET2_FIRST_STEP + GP100_RESET_PRESET2_SECTORS ==
        GP100_FACTORY_RESET_SECTOR_STEPS,
    "Valeton's factory-reset ranges are 167 sectors; the presets from P101 on follow");
_Static_assert(GP100_FACTORY_RESET_SECTOR_STEPS + GP100_RESET_USER_AMP_BLOB_SECTORS +
               GP100_RESET_CALIBRATION_SECTORS == GP100_FULL_USER_RESET_SECTOR_STEPS,
               "Full reset must include the extra user stores");
_Static_assert(GP100_EXPRESSION_CALIBRATION_FLASH_BASE +
               GP100_EXPRESSION_CALIBRATION_FLASH_BYTES <= GP100_DEVICE_RECORD_FLASH_OFFSET,
               "Full reset must preserve the device record");

bool gp100_factory_reset_sector_address(
    size_t step,
    uint32_t *address)
{
    if (address == NULL || step >= GP100_FACTORY_RESET_SECTOR_STEPS) {
        return false;
    }
    if (step < GP100_RESET_PRESET_FIRST_STEP) {
        *address = GP100_RESET_CABINET_START +
                   (uint32_t)step * GP100_FACTORY_RESET_SECTOR_BYTES;
    } else if (step < GP100_RESET_SETTINGS_FIRST_STEP) {
        *address = GP100_RESET_PRESET_START +
                   (uint32_t)(step - GP100_RESET_PRESET_FIRST_STEP) *
                       GP100_FACTORY_RESET_SECTOR_BYTES;
    } else if (step < GP100_RESET_GENRE_FIRST_STEP) {
        *address = GP100_RESET_SETTINGS_START +
                   (uint32_t)(step - GP100_RESET_SETTINGS_FIRST_STEP) *
                       GP100_FACTORY_RESET_SECTOR_BYTES;
    } else if (step < GP100_RESET_DESCRIPTOR_FIRST_STEP) {
        *address = GP100_RESET_GENRE_START +
                   (uint32_t)(step - GP100_RESET_GENRE_FIRST_STEP) *
                       GP100_FACTORY_RESET_SECTOR_BYTES;
    } else if (step < GP100_RESET_PRESET2_FIRST_STEP) {
        *address = GP100_RESET_USER_AMP_DESCRIPTOR_START;
    } else {
        *address = GP100_PRESET_STORE2_BASE +
                   (uint32_t)(step - GP100_RESET_PRESET2_FIRST_STEP) *
                       GP100_FACTORY_RESET_SECTOR_BYTES;
    }
    return true;
}

bool gp100_full_user_reset_sector_address(size_t step, uint32_t *address)
{
    if (step < GP100_FACTORY_RESET_SECTOR_STEPS) {
        return gp100_factory_reset_sector_address(step, address);
    }
    if (address == NULL || step >= GP100_FULL_USER_RESET_SECTOR_STEPS) {
        return false;
    }
    step -= GP100_FACTORY_RESET_SECTOR_STEPS;
    if (step < GP100_RESET_USER_AMP_BLOB_SECTORS) {
        *address = GP100_USER_AMP_BLOB_FLASH_BASE +
            (uint32_t)step * GP100_FACTORY_RESET_SECTOR_BYTES;
    } else {
        *address = GP100_EXPRESSION_CALIBRATION_FLASH_BASE +
            (uint32_t)(step - GP100_RESET_USER_AMP_BLOB_SECTORS) *
            GP100_FACTORY_RESET_SECTOR_BYTES;
    }
    return true;
}
