#include "settings_store.h"
#include "flash_commit.h"

#include <string.h>

#define SETTINGS_STORE_SLOT_COUNT \
    (GP100_SETTINGS_STORE_BYTES / GP100_SETTINGS_STORE_SLOT_BYTES)
#define SETTINGS_WRITE_DELAY_TICKS 10u
#define SETTINGS_WRITE_NOW_TICKS 1u
#define SETTINGS_WRITE_REST_TICKS 500u
#define SETTINGS_FORK_TUNER_BYTES (GP100_SETTINGS_OUTPUTS_RECORD_SIZE + GP100_SETTINGS_TUNER_BYTES)

_Static_assert(GP100_SETTINGS_TUNER_RECORD_SIZE <= GP100_FLASH_PAGE_SIZE,
    "One page must fit the settings payload");
_Static_assert(GP100_SETTINGS_SECTOR_COUNT >= 2u,
    "Settings rollover needs a sector outside the current copy");

static const struct {
    size_t size;
    uint32_t tag;
} settings_formats[] = {
    {GP100_SETTINGS_RECORD_SIZE,          UINT32_C(0x3153474f)}, /* OGS1 */
    {GP100_SETTINGS_LIMITER_RECORD_SIZE,  UINT32_C(0x3253474f)}, /* OGS2 */
    {GP100_SETTINGS_OUTPUT_RECORD_SIZE,   UINT32_C(0x3353474f)}, /* OGS3 */
    {GP100_SETTINGS_EXTENDED_RECORD_SIZE, UINT32_C(0x3453474f)}, /* OGS4 */
    {GP100_SETTINGS_TEMPO_RECORD_SIZE,    UINT32_C(0x3553474f)}, /* OGS5 */
    {GP100_SETTINGS_BALANCE_RECORD_SIZE,  UINT32_C(0x3653474f)}, /* OGS6 */
    {GP100_SETTINGS_OUTPUTS_RECORD_SIZE,  UINT32_C(0x3753474f)}, /* OGS7 */
    {GP100_SETTINGS_TUNER_RECORD_SIZE,    UINT32_C(0x3853474f)}  /* OGS8 */
};

#define SETTINGS_FORMAT_COUNT (sizeof(settings_formats) / sizeof(settings_formats[0]))

static size_t find_latest(const uint8_t *region, uint32_t *generation,
                          size_t *record_size)
{
    size_t latest = SETTINGS_STORE_SLOT_COUNT;

    for (size_t slot = 0u; slot < SETTINGS_STORE_SLOT_COUNT; ++slot) {
        const uint8_t *candidate = region + slot * GP100_SETTINGS_STORE_SLOT_BYTES;
        uint32_t sequence;
        size_t format = 0u;

        for (; format < SETTINGS_FORMAT_COUNT; ++format) {
            if (gp100_flash_commit_read(candidate, settings_formats[format].size,
                                        settings_formats[format].tag, &sequence)) {
                break;
            }
        }
        size_t size;
        if (format != SETTINGS_FORMAT_COUNT) {
            size = settings_formats[format].size;
        } else if (gp100_flash_commit_read(candidate, GP100_SETTINGS_CLICK_RECORD_SIZE,
                                           settings_formats[SETTINGS_FORMAT_COUNT - 1u].tag, &sequence)) {
            /* An OGS8 without the tuner's part, as development builds after 0.6.0 wrote it: read, never written. */
            size = GP100_SETTINGS_CLICK_RECORD_SIZE;
        } else if (gp100_flash_commit_read(candidate, SETTINGS_FORK_TUNER_BYTES,
                                           settings_formats[SETTINGS_FORMAT_COUNT - 1u].tag, &sequence)) {
            /* The OGS8 of the fork's 0.19.0 to 0.21.0: the tuner's part where the clicks are now. Read, never written. */
            size = SETTINGS_FORK_TUNER_BYTES;
        } else {
            continue;
        }
        if (latest == SETTINGS_STORE_SLOT_COUNT ||
            gp100_flash_generation_newer(sequence, *generation)) {
            latest = slot;
            *generation = sequence;
            if (record_size != NULL) {
                *record_size = size;
            }
        }
    }
    return latest;
}

bool gp100_settings_store_load(const uint8_t *region, const uint8_t *legacy,
                               gp100_settings_record_t *record)
{
    uint32_t generation;
    size_t record_size;

    if (region == NULL || record == NULL) {
        return false;
    }
    const size_t latest = find_latest(region, &generation, &record_size);
    if (latest != SETTINGS_STORE_SLOT_COUNT) {
        memset(record, 0, sizeof(*record));
        const uint8_t *stored = region + latest * GP100_SETTINGS_STORE_SLOT_BYTES;
        if (record_size == SETTINGS_FORK_TUNER_BYTES) {
            memcpy(record->bytes + GP100_SETTINGS_TUNER_OFFSET, stored + GP100_SETTINGS_OUTPUTS_RECORD_SIZE,
                   GP100_SETTINGS_TUNER_BYTES);
            record_size = GP100_SETTINGS_OUTPUTS_RECORD_SIZE;
        }
        memcpy(record->bytes, stored, record_size);
        return true;
    }
    /* First boot after stock firmware: a new install, so Global BPM starts on (as in the factory settings). */
    if (!gp100_settings_find_latest_compatible(legacy,
            GP100_SETTINGS_FLASH_BYTES, record, NULL, NULL, NULL)) {
        return false;
    }
    (void)gp100_settings_set_i16(record, GP100_SETTINGS_TEMPO_SOURCE, 1);
    gp100_settings_update_crc(record);
    return true;
}

bool gp100_settings_store_has_record(const uint8_t *region)
{
    uint32_t generation;
    return region != NULL && find_latest(region, &generation, NULL) != SETTINGS_STORE_SLOT_COUNT;
}

static bool append_settings(const uint8_t *region,
                            const gp100_flash_update_hooks_t *hooks,
                            const gp100_settings_record_t *record)
{
    static const uint8_t default_extension[GP100_SETTINGS_TUNER_RECORD_SIZE -
                                           GP100_SETTINGS_RECORD_SIZE] = {0};
    uint32_t generation = 0u;
    const size_t latest = find_latest(region, &generation, NULL);
    const bool has_current = latest != SETTINGS_STORE_SLOT_COUNT;
    const size_t sector_end = has_current
        ? (latest / GP100_SETTINGS_STORE_SLOTS_PER_SECTOR + 1u) *
            GP100_SETTINGS_STORE_SLOTS_PER_SECTOR
        : GP100_SETTINGS_STORE_SLOTS_PER_SECTOR;
    size_t slot = has_current ? latest + 1u : 0u;

    /* Skip torn slots until we can append a full pair of erased pages. */
    for (; slot < sector_end; ++slot) {
        if (gp100_flash_bytes_are_erased(
                region + slot * GP100_SETTINGS_STORE_SLOT_BYTES,
                GP100_SETTINGS_STORE_SLOT_BYTES)) {
            break;
        }
    }
    if (slot == sector_end) {
        /* Reclaim only the next sector. The current record remains intact. */
        slot = has_current ? sector_end % SETTINGS_STORE_SLOT_COUNT : 0u;
        const size_t offset = slot * GP100_SETTINGS_STORE_SLOT_BYTES;
        if (!gp100_flash_bytes_are_erased(region + offset, GP100_FLASH_SECTOR_SIZE) &&
            !hooks->erase_sector(hooks->context,
                                  GP100_SETTINGS_STORE_BASE + (uint32_t)offset)) {
            return false;
        }
    }
    /* Write the oldest format that can hold all non-default settings. */
    size_t format = SETTINGS_FORMAT_COUNT - 1u;
    while (format != 0u) {
        const size_t previous_size = settings_formats[format - 1u].size;
        if (memcmp(record->bytes + previous_size, default_extension,
                   settings_formats[format].size - previous_size) != 0) {
            break;
        }
        --format;
    }
    return gp100_flash_commit_write(hooks, GP100_SETTINGS_STORE_BASE +
        (uint32_t)(slot * GP100_SETTINGS_STORE_SLOT_BYTES), record->bytes,
        settings_formats[format].size, settings_formats[format].tag, generation + 1u);
}

size_t gp100_settings_store_prepare(const uint8_t *region, const gp100_flash_update_hooks_t *hooks)
{
    uint32_t generation;
    size_t erased = 0u;

    if (region == NULL || hooks == NULL || hooks->erase_sector == NULL) {
        return 0u;
    }
    const size_t latest = find_latest(region, &generation, NULL);
    if (latest == SETTINGS_STORE_SLOT_COUNT) {
        return 0u;
    }
    for (size_t sector = 0u; sector < GP100_SETTINGS_SECTOR_COUNT; ++sector) {
        const size_t offset = sector * GP100_FLASH_SECTOR_SIZE;
        if (sector != latest / GP100_SETTINGS_STORE_SLOTS_PER_SECTOR &&
            !gp100_flash_bytes_are_erased(region + offset, GP100_FLASH_SECTOR_SIZE)) {
            if (!hooks->erase_sector(hooks->context, GP100_SETTINGS_STORE_BASE + (uint32_t)offset)) {
                break;
            }
            ++erased;
        }
    }
    return erased;
}

static size_t next_sector_offset(const uint8_t *region)
{
    uint32_t generation;
    const size_t latest = find_latest(region, &generation, NULL);

    return latest == SETTINGS_STORE_SLOT_COUNT ? SIZE_MAX :
        (latest / GP100_SETTINGS_STORE_SLOTS_PER_SECTOR + 1u) % GP100_SETTINGS_SECTOR_COUNT * GP100_FLASH_SECTOR_SIZE;
}

bool gp100_settings_store_next_sector_ready(const uint8_t *region)
{
    const size_t offset = region != NULL ? next_sector_offset(region) : SIZE_MAX;
    return offset == SIZE_MAX || gp100_flash_bytes_are_erased(region + offset, GP100_FLASH_SECTOR_SIZE);
}

bool gp100_settings_store_erase_next_sector(const uint8_t *region, const gp100_flash_update_hooks_t *hooks)
{
    if (gp100_settings_store_next_sector_ready(region)) {
        return true;
    }
    return hooks != NULL && hooks->erase_sector != NULL &&
        hooks->erase_sector(hooks->context, GP100_SETTINGS_STORE_BASE + (uint32_t)next_sector_offset(region));
}

void gp100_settings_writer_mark_dirty(gp100_settings_writer_t *writer)
{
    writer->dirty_countdown = SETTINGS_WRITE_DELAY_TICKS;
}

void gp100_settings_writer_mark_dirty_now(gp100_settings_writer_t *writer)
{
    writer->dirty_countdown = SETTINGS_WRITE_NOW_TICKS;
}

void gp100_settings_writer_mark_dirty_at_rest(gp100_settings_writer_t *writer)
{
    writer->dirty_countdown = SETTINGS_WRITE_REST_TICKS;
}

gp100_settings_writer_result_t gp100_settings_writer_service(
    gp100_settings_writer_t *writer, gp100_settings_record_t *record,
    const uint8_t *region, const gp100_flash_update_hooks_t *hooks)
{
    if (writer == NULL || record == NULL || region == NULL || hooks == NULL ||
        hooks->read == NULL || hooks->erase_sector == NULL ||
        hooks->program_page == NULL || writer->dirty_countdown > SETTINGS_WRITE_REST_TICKS) {
        return GP100_SETTINGS_WRITER_INVALID;
    }
    if (writer->dirty_countdown == 0u) {
        return GP100_SETTINGS_WRITER_IDLE;
    }
    if (writer->dirty_countdown > 1u) {
        --writer->dirty_countdown;
        return GP100_SETTINGS_WRITER_WAITING;
    }

    gp100_settings_record_t next_record = *record;
    gp100_settings_update_crc(&next_record);
    if (!append_settings(region, hooks, &next_record)) {
        writer->dirty_countdown = SETTINGS_WRITE_DELAY_TICKS;
        return GP100_SETTINGS_WRITER_IO_ERROR;
    }
    *record = next_record;
    writer->dirty_countdown = 0u;
    return GP100_SETTINGS_WRITER_WRITTEN;
}
