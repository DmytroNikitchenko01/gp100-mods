#include "preset_order.h"

#include "flash_commit.h"

#include <string.h>

#define PRESET_ORDER_TAG UINT32_C(0x3152474f) /* OGR1 */
#define PRESET_ORDER_LONG_TAG UINT32_C(0x3252474f) /* OGR2 */

_Static_assert(sizeof(gp100_preset_order_t) <= GP100_FLASH_PAGE_SIZE,
               "The preset order must fit in one flash page");

uint16_t gp100_preset_order_position(const gp100_preset_order_t *order,
                                    uint16_t slot)
{
    for (uint16_t position = 0u; position < GP100_USER_PRESETS; ++position) {
        if (order->slots[position] == slot) {
            return position;
        }
    }
    return GP100_USER_PRESETS;
}

uint16_t gp100_preset_order_move_position(uint16_t position, uint16_t from,
                                         uint16_t to)
{
    if (position == from) {
        return to;
    }
    if (from < position && position <= to) {
        return (uint16_t)(position - 1u);
    }
    if (to <= position && position < from) {
        return (uint16_t)(position + 1u);
    }
    return position;
}

bool gp100_preset_order_move(gp100_preset_order_t *order, uint16_t from,
                             uint16_t to)
{
    if (order == NULL || from >= GP100_USER_PRESETS ||
        to >= GP100_USER_PRESETS) {
        return false;
    }
    const gp100_preset_order_t before = *order;
    for (uint16_t position = 0u; position < GP100_USER_PRESETS; ++position) {
        order->slots[gp100_preset_order_move_position(position, from, to)] =
            before.slots[position];
    }
    return true;
}

static bool valid_order(const uint8_t *slots, size_t count)
{
    bool seen[GP100_USER_PRESETS] = {false};
    for (size_t i = 0u; i < count; ++i) {
        const uint8_t slot = slots[i];
        if (slot >= count || seen[slot]) {
            return false;
        }
        seen[slot] = true;
    }
    return true;
}

static const uint8_t *latest_order(const uint8_t *region, uint32_t *generation, size_t *count)
{
    static const struct { uint32_t tag; size_t count; } formats[] = {
        {PRESET_ORDER_TAG, GP100_LEGACY_PRESETS}, {PRESET_ORDER_LONG_TAG, GP100_USER_PRESETS}
    };
    const uint8_t *latest = NULL;
    for (size_t offset = 0u; offset < GP100_PRESET_ORDER_BYTES;
         offset += GP100_FLASH_SECTOR_SIZE) {
        const uint8_t *candidate = region + offset;
        for (size_t i = 0u; i < sizeof(formats) / sizeof(formats[0]); ++i) {
            uint32_t sequence;
            if (gp100_flash_commit_read(candidate, formats[i].count,
                                        formats[i].tag, &sequence) &&
                valid_order(candidate, formats[i].count) &&
                (latest == NULL || gp100_flash_generation_newer(sequence, *generation))) {
                latest = candidate;
                *generation = sequence;
                *count = formats[i].count;
            }
        }
    }
    return latest;
}

void gp100_preset_order_load(const uint8_t *region, gp100_preset_order_t *order)
{
    uint32_t generation;
    size_t count = 0u;
    const uint8_t *latest = region == NULL ? NULL : latest_order(region, &generation, &count);
    for (size_t i = 0u; i < GP100_USER_PRESETS; ++i) {
        order->slots[i] = latest != NULL && i < count ? latest[i] : (uint8_t)i;
    }
}

bool gp100_preset_order_save(const uint8_t *region,
                             const gp100_flash_update_hooks_t *hooks,
                             const gp100_preset_order_t *order)
{
    if (region == NULL || hooks == NULL || hooks->read == NULL ||
        hooks->erase_sector == NULL || hooks->program_page == NULL ||
        order == NULL || !valid_order(order->slots, GP100_USER_PRESETS)) {
        return false;
    }
    gp100_preset_order_t stored;
    gp100_preset_order_load(region, &stored);
    uint32_t generation = 0u;
    size_t count = 0u;
    const uint8_t *latest = latest_order(region, &generation, &count);
    if (latest != NULL && memcmp(stored.slots, order->slots, sizeof(order->slots)) == 0) {
        return true;
    }
    count = GP100_USER_PRESETS;
    while (count > GP100_LEGACY_PRESETS && order->slots[count - 1u] == count - 1u) {
        --count;
    }
    const bool old_format = count == GP100_LEGACY_PRESETS;
    const uint32_t offset = latest == region ? GP100_FLASH_SECTOR_SIZE : 0u;
    const uint32_t address = GP100_PRESET_ORDER_BASE + offset;
    if (!gp100_flash_bytes_are_erased(region + offset, GP100_FLASH_SECTOR_SIZE) &&
        !hooks->erase_sector(hooks->context, address)) {
        return false;
    }
    return gp100_flash_commit_write(hooks, address, order->slots,
                                    old_format ? GP100_LEGACY_PRESETS : GP100_USER_PRESETS,
                                    old_format ? PRESET_ORDER_TAG : PRESET_ORDER_LONG_TAG,
                                    generation + 1u);
}
