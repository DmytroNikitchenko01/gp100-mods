#include "audio/engine/audio_output.h"
#include "storage/patch_chain.h"
#include "storage/flash_commit.h"
#include "storage/preset_order.h"
#include "storage/preset_store.h"
#include "storage/settings_store.h"

#ifdef NDEBUG
#undef NDEBUG
#endif
#include <assert.h>
#include <stdio.h>
#include <string.h>

#define USER_BYTES (0x00800000u - GP100_USER_DATA_START)

typedef enum cut_phase {
    CUT_BEFORE,
    CUT_DURING,
    CUT_AFTER,
    CORRUPT_WRITE
} cut_phase_t;

typedef struct simulated_flash {
    uint8_t bytes[USER_BYTES];
    size_t operations;
    size_t erase_count;
    size_t cut_at;
    cut_phase_t phase;
    bool power_lost;
} simulated_flash_t;

static simulated_flash_t flash;
static uint8_t checkpoint[USER_BYTES];
static size_t power_cuts;

static uint8_t *at(uint32_t address)
{
    assert(address >= GP100_USER_DATA_START &&
           address < GP100_USER_DATA_START + USER_BYTES);
    return flash.bytes + (address - GP100_USER_DATA_START);
}

static bool read_flash(void *context, uint32_t address, uint8_t *data,
                       size_t size)
{
    assert(context == &flash && !flash.power_lost);
    memcpy(data, at(address), size);
    return true;
}

static bool erase_sector(void *context, uint32_t address)
{
    assert(context == &flash && !flash.power_lost);
    assert(address % GP100_FLASH_SECTOR_SIZE == 0u);
    assert((address >= GP100_PRESET_STORE_BASE &&
            address < GP100_PRESET_STORE_BASE + GP100_PRESET_STORE_BYTES) ||
           (address >= GP100_PRESET_STORE2_BASE &&
            address < GP100_PRESET_STORE2_BASE + GP100_PRESET_STORE_BYTES) ||
           (address >= GP100_PRESET_ORDER_BASE &&
            address < GP100_PRESET_ORDER_BASE + GP100_PRESET_ORDER_BYTES) ||
           (address >= GP100_SETTINGS_STORE_BASE &&
            address < GP100_SETTINGS_STORE_BASE + GP100_SETTINGS_STORE_BYTES));
    ++flash.erase_count;
    const bool cut = ++flash.operations == flash.cut_at;
    if (!cut || flash.phase != CUT_BEFORE) {
        const size_t length = cut && flash.phase == CUT_DURING
            ? GP100_FLASH_SECTOR_SIZE / 2u : GP100_FLASH_SECTOR_SIZE;
        memset(at(address), 0xff, length);
    }
    flash.power_lost = cut;
    return !cut;
}

static bool program_page(void *context, uint32_t address, const uint8_t *data,
                         size_t size)
{
    assert(context == &flash && !flash.power_lost);
    assert(address % GP100_FLASH_PAGE_SIZE == 0u && size == GP100_FLASH_PAGE_SIZE);
    assert((address >= GP100_PRESET_STORE_BASE &&
            address < GP100_PRESET_STORE_BASE + GP100_PRESET_STORE_BYTES) ||
           (address >= GP100_PRESET_STORE2_BASE &&
            address < GP100_PRESET_STORE2_BASE + GP100_PRESET_STORE_BYTES) ||
           (address >= GP100_PRESET_ORDER_BASE &&
            address < GP100_PRESET_ORDER_BASE + GP100_PRESET_ORDER_BYTES) ||
           (address >= GP100_SETTINGS_STORE_BASE &&
            address < GP100_SETTINGS_STORE_BASE + GP100_SETTINGS_STORE_BYTES));
    uint8_t *page = at(address);
    assert(gp100_flash_bytes_are_erased(page, size));
    const bool cut = ++flash.operations == flash.cut_at;

    if (!cut || flash.phase != CUT_BEFORE) {
        const size_t stride = cut && (flash.phase == CUT_DURING ||
                                     flash.phase == CORRUPT_WRITE) ? 2u : 1u;
        for (size_t i = 0u; i < size; i += stride) {
            page[i] &= data[i];
        }
    }
    flash.power_lost = cut && flash.phase != CORRUPT_WRITE;
    return !flash.power_lost;
}

static const gp100_flash_update_hooks_t hooks = {
    &flash, read_flash, erase_sector, program_page
};

static void reset_controller(size_t cut_at, cut_phase_t phase)
{
    flash.operations = 0u;
    flash.erase_count = 0u;
    flash.cut_at = cut_at;
    flash.phase = phase;
    flash.power_lost = false;
}

static void from_checkpoint(size_t cut_at, cut_phase_t phase)
{
    memcpy(flash.bytes, checkpoint, sizeof(checkpoint));
    reset_controller(cut_at, phase);
}

static gp100_preset_record_t make_preset(const char *name)
{
    gp100_preset_record_t record = {0};
    gp100_patch_init(&record);
    assert(gp100_preset_set_name(&record, name));
    gp100_preset_update_crc(&record);
    assert(gp100_patch_validate(&record));
    return record;
}

static gp100_preset_regions_t regions(void)
{
    return (gp100_preset_regions_t){at(GP100_PRESET_STORE_BASE), at(GP100_PRESET_STORE2_BASE),
                                    at(GP100_USER_PRESET_BASE)};
}

static bool save_preset(uint16_t slot, const gp100_preset_record_t *record)
{
    uint8_t workspace[GP100_FLASH_SECTOR_SIZE];
    const gp100_preset_regions_t where = regions();
    return gp100_preset_store_save(&where, &hooks, workspace, slot, record);
}

static bool load_preset(uint16_t slot, gp100_preset_record_t *record)
{
    const gp100_preset_regions_t where = regions();
    return gp100_preset_store_load(&where, slot, record);
}

static void expect_preset(uint16_t slot, const gp100_preset_record_t *expected)
{
    gp100_preset_record_t actual;
    assert(load_preset(slot, &actual));
    assert(memcmp(&actual, expected, sizeof(actual)) == 0);
}

static void check_legacy_presets(void)
{
    assert(memcmp(at(GP100_USER_PRESET_BASE),
        checkpoint + GP100_USER_PRESET_BASE - GP100_USER_DATA_START,
        GP100_PRESET_LEGACY_BYTES) == 0);
}

static void cut_preset_save(uint16_t slot, const gp100_preset_record_t *previous,
                            const gp100_preset_record_t *next, size_t erases)
{
    memcpy(checkpoint, flash.bytes, sizeof(checkpoint));
    reset_controller(0u, CUT_BEFORE);
    assert(save_preset(slot, next));
    assert(flash.erase_count == erases);
    const size_t steps = flash.operations;
    assert(steps >= 2u);

    gp100_preset_record_t neighbors[GP100_PRESET_STORE_GROUP_SIZE];
    bool present[GP100_PRESET_STORE_GROUP_SIZE];
    const uint16_t first_slot = slot - slot % GP100_PRESET_STORE_GROUP_SIZE;
    for (size_t i = 0u; i < GP100_PRESET_STORE_GROUP_SIZE; ++i) {
        present[i] = first_slot + i != slot &&
            load_preset((uint16_t)(first_slot + i), &neighbors[i]);
    }

    for (size_t step = 1u; step <= steps; ++step) {
        for (cut_phase_t phase = CUT_BEFORE; phase <= CUT_AFTER; ++phase) {
            from_checkpoint(step, phase);
            assert(!save_preset(slot, next) && flash.power_lost);
            ++power_cuts;
            reset_controller(0u, CUT_BEFORE);
            expect_preset(slot, step == steps && phase == CUT_AFTER ? next : previous);
            for (size_t i = 0u; i < GP100_PRESET_STORE_GROUP_SIZE; ++i) {
                if (present[i]) {
                    expect_preset((uint16_t)(first_slot + i), &neighbors[i]);
                }
            }
            check_legacy_presets();
            assert(save_preset(slot, next));
            expect_preset(slot, next);
        }
    }
    /* A successful write call with corrupt readback cannot publish the entry. */
    from_checkpoint(erases + 1u, CORRUPT_WRITE);
    assert(!save_preset(slot, next) && !flash.power_lost);
    assert(flash.operations == erases + 1u);
    expect_preset(slot, previous);
    from_checkpoint(0u, CUT_BEFORE);
    assert(save_preset(slot, next));
}

static void test_presets(void)
{
    const gp100_preset_record_t original = make_preset("Original");
    const gp100_preset_record_t neighbor = make_preset("Neighbor");
    const gp100_preset_record_t latest = make_preset("Latest");
    const gp100_preset_record_t next = make_preset("Next");
    const gp100_preset_record_t last = make_preset("Last");
    const uint16_t last_slot = GP100_LEGACY_PRESETS - 1u;
    memset(flash.bytes, 0xff, sizeof(flash.bytes));
    memcpy(at(GP100_USER_PRESET_BASE), &original, sizeof(original));
    memcpy(at(GP100_USER_PRESET_BASE) + GP100_PRESET_RECORD_SIZE,
           &neighbor, sizeof(neighbor));
    memcpy(at(GP100_USER_PRESET_BASE) + last_slot * GP100_PRESET_RECORD_SIZE,
           &last, sizeof(last));

    expect_preset(0u, &original);
    cut_preset_save(0u, &original, &latest, 0u);
    cut_preset_save(0u, &latest, &next, 0u);
    cut_preset_save(0u, &next, &latest, 1u);
    cut_preset_save(last_slot, &last, &next, 0u);
    expect_preset(1u, &neighbor);
    const size_t count = flash.operations;
    assert(save_preset(last_slot, &next) && flash.operations == count);
}

/* P100 and up: slot 99 shares the last group of the old region, the others start in what Valeton's factory presets left. */
static void test_more_presets(void)
{
    const gp100_preset_record_t old = make_preset("P99");
    const gp100_preset_record_t latest = make_preset("Latest");
    const gp100_preset_record_t next = make_preset("Next");
    const uint16_t last_slot = GP100_USER_PRESETS - 1u;
    gp100_preset_record_t record;
    memset(flash.bytes, 0xff, sizeof(flash.bytes));
    memset(at(GP100_PRESET_STORE2_BASE), 0x5a, GP100_USER_PRESET_BASE - GP100_PRESET_STORE2_BASE);
    memcpy(at(GP100_USER_PRESET_BASE) + (GP100_LEGACY_PRESETS - 1u) * GP100_PRESET_RECORD_SIZE, &old, sizeof(old));
    reset_controller(0u, CUT_BEFORE);
    for (uint16_t slot = GP100_LEGACY_PRESETS; slot < GP100_USER_PRESETS; ++slot) {
        assert(!load_preset(slot, &record));
    }
    assert(!load_preset(GP100_USER_PRESETS, &record) && !save_preset(GP100_USER_PRESETS, &next));

    assert(save_preset(GP100_LEGACY_PRESETS, &latest));
    cut_preset_save(GP100_LEGACY_PRESETS, &latest, &next, 0u);
    expect_preset(GP100_LEGACY_PRESETS - 1u, &old);
    for (uint16_t slot = 100u; slot <= last_slot; slot += last_slot - 100u) {
        assert(save_preset(slot, &latest));              /* over Valeton's data */
        assert(flash.erase_count > 0u);
        cut_preset_save(slot, &latest, &next, 1u);
        cut_preset_save(slot, &next, &latest, 1u);
        expect_preset(slot, &latest);
    }

    /* Every slot has a place of its own. */
    memset(flash.bytes, 0xff, sizeof(flash.bytes));
    reset_controller(0u, CUT_BEFORE);
    for (uint16_t slot = 0u; slot < GP100_USER_PRESETS; ++slot) {
        char name[] = "Slot 000";
        name[5] = (char)('0' + slot / 100u);
        name[6] = (char)('0' + slot / 10u % 10u);
        name[7] = (char)('0' + slot % 10u);
        record = make_preset(name);
        assert(save_preset(slot, &record));
    }
    for (uint16_t slot = 0u; slot < GP100_USER_PRESETS; ++slot) {
        assert(load_preset(slot, &record));
        assert(record.bytes[7] == '0' + slot / 100u && record.bytes[8] == '0' + slot / 10u % 10u &&
               record.bytes[9] == '0' + slot % 10u);
    }
}

static bool load_settings(gp100_settings_record_t *record)
{
    return gp100_settings_store_load(at(GP100_SETTINGS_STORE_BASE),
                                    at(GP100_SETTINGS_FLASH_BASE), record);
}

static void expect_settings(const gp100_settings_record_t *expected)
{
    gp100_settings_record_t actual;
    assert(load_settings(&actual));
    assert(memcmp(&actual, expected, sizeof(actual)) == 0);
}

static gp100_settings_writer_result_t write_settings(
    gp100_settings_record_t *record)
{
    gp100_settings_writer_t writer = {0};
    const uint8_t *region = at(GP100_SETTINGS_STORE_BASE);
    assert(gp100_settings_writer_service(&writer, record, region, &hooks) ==
           GP100_SETTINGS_WRITER_IDLE);
    gp100_settings_writer_mark_dirty(&writer);
    for (size_t tick = 0u; tick < 9u; ++tick) {
        assert(gp100_settings_writer_service(&writer, record, region, &hooks) ==
               GP100_SETTINGS_WRITER_WAITING);
    }
    return gp100_settings_writer_service(&writer, record, region, &hooks);
}

static void set_preset_selection(gp100_settings_record_t *record, int16_t slot)
{
    assert(gp100_settings_set_i16(record, GP100_SETTINGS_CURRENT_PRESET, slot));
    gp100_settings_update_crc(record);
}

static void cut_settings_save(const gp100_settings_record_t *previous,
                              gp100_settings_record_t *next, size_t erases)
{
    memcpy(checkpoint, flash.bytes, sizeof(checkpoint));
    reset_controller(0u, CUT_BEFORE);
    assert(write_settings(next) == GP100_SETTINGS_WRITER_WRITTEN);
    assert(flash.erase_count == erases && flash.operations == erases + 2u);
    const size_t steps = flash.operations;

    for (size_t step = 1u; step <= steps; ++step) {
        for (cut_phase_t phase = CUT_BEFORE; phase <= CUT_AFTER; ++phase) {
            from_checkpoint(step, phase);
            assert(write_settings(next) == GP100_SETTINGS_WRITER_IO_ERROR);
            assert(flash.power_lost);
            ++power_cuts;
            reset_controller(0u, CUT_BEFORE);
            expect_settings(step == steps && phase == CUT_AFTER ? next : previous);
            assert(memcmp(at(GP100_SETTINGS_FLASH_BASE),
                checkpoint + GP100_SETTINGS_FLASH_BASE - GP100_USER_DATA_START,
                GP100_SETTINGS_FLASH_BYTES) == 0);
            assert(write_settings(next) == GP100_SETTINGS_WRITER_WRITTEN);
            expect_settings(next);
        }
    }
    from_checkpoint(erases + 1u, CORRUPT_WRITE);
    assert(write_settings(next) == GP100_SETTINGS_WRITER_IO_ERROR);
    assert(!flash.power_lost && flash.operations == erases + 1u);
    expect_settings(previous);
    from_checkpoint(0u, CUT_BEFORE);
    assert(write_settings(next) == GP100_SETTINGS_WRITER_WRITTEN);
}

static void test_settings(void)
{
    gp100_settings_record_t legacy = {0};
    gp100_settings_record_t current;
    memset(flash.bytes, 0xff, sizeof(flash.bytes));
    assert(gp100_settings_set_i16(&legacy, GP100_SETTINGS_MASTER_VOLUME, 70));
    set_preset_selection(&legacy, 3);
    memcpy(at(GP100_SETTINGS_FLASH_BASE) +
               (GP100_SETTINGS_SLOT_COUNT - 1u) * GP100_SETTINGS_RECORD_SIZE,
           legacy.bytes, GP100_SETTINGS_RECORD_SIZE);
    {
        /* Stock settings only = a new install: Global BPM starts on, everything else is kept. */
        gp100_settings_record_t first_install = legacy;
        assert(gp100_settings_set_i16(&first_install, GP100_SETTINGS_TEMPO_SOURCE, 1));
        gp100_settings_update_crc(&first_install);
        expect_settings(&first_install);
        assert(!gp100_settings_store_has_record(at(GP100_SETTINGS_STORE_BASE)));
    }

    /* Simulate an OpenGP100 journal created before the limiter existed (an upgrade: Global BPM stays off). */
    reset_controller(0u, CUT_BEFORE);
    set_preset_selection(&legacy, 4);
    assert(gp100_flash_commit_write(&hooks, GP100_SETTINGS_STORE_BASE, legacy.bytes,
           GP100_SETTINGS_RECORD_SIZE, UINT32_C(0x3153474f), 1u));
    expect_settings(&legacy);
    assert(gp100_settings_store_has_record(at(GP100_SETTINGS_STORE_BASE)));

    current = legacy;
    assert(gp100_settings_set_i16(&current, GP100_SETTINGS_LIMITER_ENABLED, 1));
    assert(gp100_settings_set_i16(&current, GP100_SETTINGS_LIMITER_THRESHOLD_DB, 12));
    assert(gp100_settings_set_i16(&current, GP100_SETTINGS_LIMITER_CEILING_DB, -1));
    assert(gp100_settings_set_i16(&current, GP100_SETTINGS_LIMITER_RELEASE_DB_PER_SEC, 33));
    assert(!gp100_settings_equal(&current, &legacy));
    cut_settings_save(&legacy, &current, 0u);
    uint8_t *extension = at(GP100_SETTINGS_STORE_BASE + GP100_SETTINGS_STORE_SLOT_BYTES +
                            GP100_SETTINGS_RECORD_SIZE);
    *extension ^= 1u;
    expect_settings(&legacy);
    *extension ^= 1u;
    expect_settings(&current);

    const gp100_settings_record_t limiter_only = current;
    assert(gp100_settings_set_i16(&current, GP100_SETTINGS_OUTPUT_LEFT, GP100_OUTPUT_CHAIN));
    assert(gp100_settings_set_i16(&current, GP100_SETTINGS_OUTPUT_RIGHT, GP100_OUTPUT_DRUMS));
    assert(!gp100_settings_equal(&current, &limiter_only));
    cut_settings_save(&limiter_only, &current, 0u);
    uint8_t *routing = at(GP100_SETTINGS_STORE_BASE + 2u * GP100_SETTINGS_STORE_SLOT_BYTES +
                          GP100_SETTINGS_OUTPUT_LEFT);
    *routing ^= 1u;
    expect_settings(&limiter_only);
    *routing ^= 1u;
    expect_settings(&current);

    const size_t slots = GP100_SETTINGS_STORE_BYTES / GP100_SETTINGS_STORE_SLOT_BYTES;
    const gp100_settings_record_t routing_only = current;
    const uint8_t limits[] = {61u, 30u, 1u};
    memcpy(current.bytes + GP100_SETTINGS_DSP_OFFSET, limits, sizeof(limits));
    assert(!gp100_settings_equal(&current, &routing_only));
    cut_settings_save(&routing_only, &current, 0u);
    expect_settings(&current);

    /* OGS5: the global tempo (source + BPM) is kept across power cycles. */
    const gp100_settings_record_t dsp_only = current;
    assert(gp100_settings_set_i16(&current, GP100_SETTINGS_TEMPO_SOURCE, 1));
    assert(gp100_settings_set_i16(&current, GP100_SETTINGS_GLOBAL_BPM, 87));
    assert(!gp100_settings_equal(&current, &dsp_only));
    cut_settings_save(&dsp_only, &current, 0u);
    uint8_t *tempo_byte = at(GP100_SETTINGS_STORE_BASE + 4u * GP100_SETTINGS_STORE_SLOT_BYTES +
                             GP100_SETTINGS_GLOBAL_BPM);
    *tempo_byte ^= 1u;                       /* a torn extension is rejected: the older record wins */
    expect_settings(&dsp_only);
    *tempo_byte ^= 1u;
    expect_settings(&current);
    {
        int16_t source = 0, bpm = 0;
        assert(gp100_settings_get_i16(&current, GP100_SETTINGS_TEMPO_SOURCE, &source) && source == 1);
        assert(gp100_settings_get_i16(&current, GP100_SETTINGS_GLOBAL_BPM, &bpm) && bpm == 87);
    }

    /* OGS6: the output balance; back at centre, the record is an OGS5 again. */
    const gp100_settings_record_t tempo_only = current;
    assert(gp100_settings_set_i16(&current, GP100_SETTINGS_OUTPUT_BALANCE, -7));
    assert(!gp100_settings_equal(&current, &tempo_only));
    cut_settings_save(&tempo_only, &current, 0u);
    uint8_t *balance_byte = at(GP100_SETTINGS_STORE_BASE + 5u * GP100_SETTINGS_STORE_SLOT_BYTES +
                               GP100_SETTINGS_OUTPUT_BALANCE);
    *balance_byte ^= 1u;
    expect_settings(&tempo_only);
    *balance_byte ^= 1u;
    expect_settings(&current);
    {
        int16_t balance = 0;
        assert(gp100_settings_get_i16(&current, GP100_SETTINGS_OUTPUT_BALANCE, &balance) && balance == -7);
    }

    /* OGS7: a second set of output settings. The first switch copies the jacks' set, with the cabinets on. */
    const gp100_settings_record_t one_output = current;
    int16_t word = 0;
    assert(gp100_settings_set_i16(&current, GP100_SETTINGS_NO_CAB_LEFT, 1));
    assert(gp100_settings_set_i16(&current, GP100_SETTINGS_MASTER_VOLUME, 80));
    gp100_settings_update_crc(&current);
    const gp100_settings_record_t jacks = current;
    assert(!gp100_settings_phones_active(&current) && !gp100_settings_has_two_outputs(&current));
    gp100_settings_switch_output(&current);
    assert(gp100_settings_phones_active(&current) && gp100_settings_has_two_outputs(&current) &&
           gp100_settings_validate(&current) && !gp100_settings_equal(&current, &jacks));
    assert(gp100_settings_get_i16(&current, GP100_SETTINGS_NO_CAB_LEFT, &word) && word == 0);
    assert(gp100_settings_get_i16(&current, GP100_SETTINGS_OUTPUT_BALANCE, &word) && word == -7);
    assert(gp100_settings_get_i16(&current, GP100_SETTINGS_MASTER_VOLUME, &word) && word == 80);
    /* What is changed now belongs to the phones. */
    gp100_sysex_global_state_t eq;
    assert(gp100_settings_set_i16(&current, GP100_SETTINGS_OUTPUT_BALANCE, 9));
    assert(gp100_settings_set_i16(&current, GP100_SETTINGS_MASTER_VOLUME, 33));
    assert(gp100_settings_get_global_eq(&current, &eq));
    eq.parameters[0] ^= UINT32_C(0x3f800000);
    assert(gp100_settings_set_global_eq(&current, &eq));
    gp100_settings_update_crc(&current);
    cut_settings_save(&one_output, &current, 0u);
    const gp100_settings_record_t phones = current;
    /* Back on the jacks, everything is as it was. */
    gp100_settings_switch_output(&current);
    assert(!gp100_settings_phones_active(&current) && gp100_settings_has_two_outputs(&current) &&
           memcmp(current.bytes, jacks.bytes, GP100_SETTINGS_BALANCE_RECORD_SIZE) == 0);
    gp100_settings_switch_output(&current);
    assert(gp100_settings_equal(&current, &phones));
    /* The set that waits is repaired like the one that plays, and the one that plays is left alone. */
    (void)gp100_settings_normalize(&current, 9u);          /* this test's record is made up: make it sound first */
    assert(gp100_settings_normalize(&current, 9u) == GP100_SETTINGS_REPAIR_NONE);
    const gp100_settings_record_t sound = current;
    current.bytes[GP100_SETTINGS_OUTPUTS_OFFSET + 4u + 4u * 2u + 1u] = 3u;      /* its balance: far outside */
    assert(gp100_settings_normalize(&current, 9u) == GP100_SETTINGS_REPAIR_OUTPUT);
    assert(memcmp(current.bytes, sound.bytes, GP100_SETTINGS_BALANCE_RECORD_SIZE) == 0);
    gp100_settings_switch_output(&current);
    assert(gp100_settings_get_i16(&current, GP100_SETTINGS_OUTPUT_BALANCE, &word) && word == 0);
    current = phones;

    for (size_t slot = 7u; slot < slots; ++slot) {
        set_preset_selection(&current, (int16_t)(slot + 4u));
        reset_controller(0u, CUT_BEFORE);
        assert(write_settings(&current) == GP100_SETTINGS_WRITER_WRITTEN);
        assert(flash.operations == 2u && flash.erase_count == 0u);
    }
    const gp100_settings_record_t previous = current;
    set_preset_selection(&current, 0);
    cut_settings_save(&previous, &current, 1u);
    expect_settings(&current);
    assert(memcmp(at(GP100_SETTINGS_STORE_BASE) + GP100_FLASH_SECTOR_SIZE,
                  checkpoint + GP100_SETTINGS_STORE_BASE - GP100_USER_DATA_START +
                      GP100_FLASH_SECTOR_SIZE,
                  GP100_SETTINGS_STORE_BYTES - GP100_FLASH_SECTOR_SIZE) == 0);
}

static void expect_order(const gp100_preset_order_t *expected)
{
    gp100_preset_order_t actual;
    gp100_preset_order_load(at(GP100_PRESET_ORDER_BASE), &actual);
    assert(memcmp(actual.slots, expected->slots, sizeof(actual.slots)) == 0);
}

static void cut_order_save(const gp100_preset_order_t *previous,
                            const gp100_preset_order_t *next, size_t erases)
{
    const uint8_t *region = at(GP100_PRESET_ORDER_BASE);
    const size_t start = (size_t)(region - flash.bytes);
    const size_t end = start + GP100_PRESET_ORDER_BYTES;
    memcpy(checkpoint, flash.bytes, sizeof(checkpoint));
    reset_controller(0u, CUT_BEFORE);
    assert(gp100_preset_order_save(region, &hooks, next));
    assert(flash.erase_count == erases && flash.operations == erases + 2u);
    const size_t steps = flash.operations;

    for (size_t step = 1u; step <= steps; ++step) {
        for (cut_phase_t phase = CUT_BEFORE; phase <= CUT_AFTER; ++phase) {
            from_checkpoint(step, phase);
            assert(!gp100_preset_order_save(region, &hooks, next) && flash.power_lost);
            ++power_cuts;
            reset_controller(0u, CUT_BEFORE);
            expect_order(step == steps && phase == CUT_AFTER ? next : previous);
            assert(gp100_preset_order_save(region, &hooks, next));
            expect_order(next);
            assert(memcmp(flash.bytes, checkpoint, start) == 0);
            assert(memcmp(flash.bytes + end, checkpoint + end, USER_BYTES - end) == 0);
        }
    }
    from_checkpoint(erases + 1u, CORRUPT_WRITE);
    assert(!gp100_preset_order_save(region, &hooks, next) && !flash.power_lost);
    expect_order(previous);
    from_checkpoint(0u, CUT_BEFORE);
    assert(gp100_preset_order_save(region, &hooks, next));
}

/* A knob that is being turned must not write at every step (each write silences the audio): one write, half a second after
 * the last change. What must be in the flash at once is written on the next tick, with everything that still waits. */
static void test_settings_wait_for_rest(void)
{
    const uint8_t *region = at(GP100_SETTINGS_STORE_BASE);
    gp100_settings_writer_t writer = {0};
    gp100_settings_record_t record = {0};

    memset(flash.bytes, 0xff, sizeof(flash.bytes));
    reset_controller(0u, CUT_BEFORE);
    for (int16_t volume = 0; volume < 60; ++volume) {
        assert(gp100_settings_set_i16(&record, GP100_SETTINGS_MASTER_VOLUME, volume));
        gp100_settings_writer_mark_dirty_at_rest(&writer);
        for (size_t tick = 0u; tick < 400u; ++tick) {
            assert(gp100_settings_writer_service(&writer, &record, region, &hooks) == GP100_SETTINGS_WRITER_WAITING);
        }
    }
    assert(!gp100_settings_store_has_record(region));
    for (size_t tick = 400u; tick < 499u; ++tick) {
        assert(gp100_settings_writer_service(&writer, &record, region, &hooks) == GP100_SETTINGS_WRITER_WAITING);
    }
    assert(gp100_settings_writer_service(&writer, &record, region, &hooks) == GP100_SETTINGS_WRITER_WRITTEN);
    assert(gp100_settings_writer_service(&writer, &record, region, &hooks) == GP100_SETTINGS_WRITER_IDLE);
    expect_settings(&record);

    assert(gp100_settings_set_i16(&record, GP100_SETTINGS_MASTER_VOLUME, 33));
    gp100_settings_writer_mark_dirty_at_rest(&writer);
    assert(gp100_settings_writer_service(&writer, &record, region, &hooks) == GP100_SETTINGS_WRITER_WAITING);
    set_preset_selection(&record, 7);
    gp100_settings_writer_mark_dirty(&writer);
    for (size_t tick = 0u; tick < 9u; ++tick) {
        assert(gp100_settings_writer_service(&writer, &record, region, &hooks) == GP100_SETTINGS_WRITER_WAITING);
    }
    assert(gp100_settings_writer_service(&writer, &record, region, &hooks) == GP100_SETTINGS_WRITER_WRITTEN);
    expect_settings(&record);
}

/* The start erases what is not needed, and none of the next 64 writes erases. Later the next sector alone is erased ahead: with
 * that no write ever erases, and the current record survives a power cut in any of it. */
static void test_settings_prepared_at_start(void)
{
    const uint8_t *region = at(GP100_SETTINGS_STORE_BASE);
    gp100_settings_writer_t writer = {0};
    gp100_settings_record_t record = {0};

    memset(flash.bytes, 0xff, sizeof(flash.bytes));
    reset_controller(0u, CUT_BEFORE);
    assert(gp100_settings_store_prepare(region, &hooks) == 0u && flash.erase_count == 0u);
    memset(at(GP100_SETTINGS_STORE_BASE), 0x5a, GP100_SETTINGS_STORE_BYTES);
    assert(gp100_settings_store_prepare(region, &hooks) == 0u && flash.erase_count == 0u);   /* no record: hands off */
    memset(flash.bytes, 0xff, sizeof(flash.bytes));
    for (int16_t write = 0; write < 200; ++write) {
        set_preset_selection(&record, write % 198);
        assert(write_settings(&record) == GP100_SETTINGS_WRITER_WRITTEN);
    }
    assert(flash.erase_count > 0u);
    memcpy(checkpoint, flash.bytes, sizeof(checkpoint));
    reset_controller(0u, CUT_BEFORE);
    assert(gp100_settings_store_prepare(region, &hooks) == GP100_SETTINGS_SECTOR_COUNT - 1u);
    expect_settings(&record);
    for (size_t step = 1u; step < GP100_SETTINGS_SECTOR_COUNT; ++step) {
        for (cut_phase_t phase = CUT_BEFORE; phase <= CUT_AFTER; ++phase) {
            from_checkpoint(step, phase);
            (void)gp100_settings_store_prepare(region, &hooks);
            ++power_cuts;
            reset_controller(0u, CUT_BEFORE);
            expect_settings(&record);
        }
    }
    (void)gp100_settings_store_prepare(region, &hooks);
    assert(gp100_settings_store_prepare(region, &hooks) == 0u);
    reset_controller(0u, CUT_BEFORE);
    for (int16_t write = 0; write < 64; ++write) {
        set_preset_selection(&record, write);
        gp100_settings_writer_mark_dirty_now(&writer);
        assert(gp100_settings_writer_service(&writer, &record, region, &hooks) == GP100_SETTINGS_WRITER_WRITTEN);
        expect_settings(&record);
    }
    assert(flash.erase_count == 0u);

    unsigned ahead = 0u;
    for (int16_t write = 0; write < 300; ++write) {
        const size_t before = flash.erase_count;
        const bool ready = gp100_settings_store_next_sector_ready(region);
        assert(gp100_settings_store_erase_next_sector(region, &hooks));
        assert(flash.erase_count == before + (ready ? 0u : 1u) && gp100_settings_store_next_sector_ready(region));
        ahead += ready ? 0u : 1u;
        expect_settings(&record);
        const size_t erased = flash.erase_count;
        set_preset_selection(&record, write % 198);
        gp100_settings_writer_mark_dirty_now(&writer);
        assert(gp100_settings_writer_service(&writer, &record, region, &hooks) == GP100_SETTINGS_WRITER_WRITTEN);
        assert(flash.erase_count == erased);
        expect_settings(&record);
    }
    assert(ahead >= 30u);
    while (gp100_settings_store_next_sector_ready(region)) {
        set_preset_selection(&record, (int16_t)(flash.erase_count % 198u));
        assert(write_settings(&record) == GP100_SETTINGS_WRITER_WRITTEN);
    }
    memcpy(checkpoint, flash.bytes, sizeof(checkpoint));
    for (cut_phase_t phase = CUT_BEFORE; phase <= CUT_AFTER; ++phase) {
        from_checkpoint(1u, phase);
        (void)gp100_settings_store_erase_next_sector(region, &hooks);
        ++power_cuts;
        reset_controller(0u, CUT_BEFORE);
        expect_settings(&record);
    }
}

static void test_preset_order(void)
{
    memset(flash.bytes, 0xff, sizeof(flash.bytes));
    reset_controller(0u, CUT_BEFORE);
    const gp100_preset_record_t moved = make_preset("Move me");
    const gp100_preset_record_t neighbor = make_preset("Neighbor");
    assert(save_preset(6u, &moved) && save_preset(1u, &neighbor));
    gp100_settings_record_t settings = {0};
    set_preset_selection(&settings, 6);
    assert(write_settings(&settings) == GP100_SETTINGS_WRITER_WRITTEN);

    gp100_preset_order_t original;
    gp100_preset_order_load(at(GP100_PRESET_ORDER_BASE), &original);
    for (uint16_t slot = 0u; slot < GP100_USER_PRESETS; ++slot) {
        assert(original.slots[slot] == slot);
    }
    gp100_preset_order_t reordered = original;
    assert(gp100_preset_order_move(&reordered, 6u, 1u));
    assert(reordered.slots[0] == 0u && reordered.slots[1] == 6u &&
           reordered.slots[2] == 1u && reordered.slots[6] == 5u && reordered.slots[7] == 7u);
    assert(gp100_preset_order_position(&reordered, 6u) == 1u);
    assert(gp100_preset_order_position(&reordered, 1u) == 2u);
    cut_order_save(&original, &reordered, 0u);
    expect_preset(reordered.slots[1], &moved);
    expect_preset(reordered.slots[2], &neighbor);
    expect_settings(&settings);

    gp100_preset_order_t last = reordered;
    assert(gp100_preset_order_move(&last, 1u, GP100_LEGACY_PRESETS - 1u));
    assert(last.slots[1] == 1u && last.slots[GP100_LEGACY_PRESETS - 1u] == 6u);
    cut_order_save(&reordered, &last, 0u);
    cut_order_save(&last, &original, 1u);
    /* Up to here the format an older version reads; with a slot from P100 on it is the long one, and back. */
    uint32_t generation;
    assert(gp100_flash_commit_read(at(GP100_PRESET_ORDER_BASE), GP100_LEGACY_PRESETS, UINT32_C(0x3152474f), &generation));
    gp100_preset_order_t far = original;
    assert(gp100_preset_order_move(&far, 2u, GP100_USER_PRESETS - 1u));
    assert(far.slots[2] == 3u && far.slots[GP100_USER_PRESETS - 1u] == 2u);
    cut_order_save(&original, &far, 1u);
    cut_order_save(&far, &original, 1u);
    const size_t operations = flash.operations;
    assert(gp100_preset_order_save(at(GP100_PRESET_ORDER_BASE), &hooks, &original));
    assert(flash.operations == operations);
    last.slots[0] = last.slots[1];
    assert(!gp100_preset_order_save(at(GP100_PRESET_ORDER_BASE), &hooks, &last));
    expect_order(&original);
    expect_settings(&settings);
}

static void test_drum_settings_checkpoint(void)
{
    gp100_settings_record_t saved = {0};
    gp100_settings_record_t live = {0};
    memset(flash.bytes, 0xff, sizeof(flash.bytes));
    reset_controller(0u, CUT_BEFORE);

    assert(gp100_settings_set_i16(&live, GP100_SETTINGS_DRUM_GENRE, 1));
    assert(gp100_settings_set_i16(&live, GP100_SETTINGS_DRUM_STYLE, 12));
    assert(gp100_settings_set_i16(&live, GP100_SETTINGS_DRUM_STYLE_IN_GENRE, 1));
    assert(gp100_settings_set_i16(&live, GP100_SETTINGS_DRUM_TEMPO, 120));
    assert(gp100_settings_set_i16(&live, GP100_SETTINGS_DRUM_VOLUME, 51));
    assert(gp100_settings_set_i16(&live, GP100_SETTINGS_MASTER_VOLUME, 70));
    set_preset_selection(&live, 3);

    gp100_settings_record_t background = live;
    assert(gp100_settings_copy_drums(&background, &saved));
    assert(!gp100_settings_copy_drums(&background, &saved));
    assert(write_settings(&background) == GP100_SETTINGS_WRITER_WRITTEN);
    expect_settings(&background);
    int16_t value;
    assert(gp100_settings_get_i16(&background, GP100_SETTINGS_CURRENT_PRESET, &value) && value == 3);
    assert(gp100_settings_get_i16(&background, GP100_SETTINGS_MASTER_VOLUME, &value) && value == 70);
    assert(gp100_settings_get_i16(&background, GP100_SETTINGS_DRUM_VOLUME, &value) && value == 0);

    assert(gp100_settings_copy_drums(&background, &live));
    assert(!gp100_settings_copy_drums(&background, &live));
    assert(write_settings(&background) == GP100_SETTINGS_WRITER_WRITTEN);
    expect_settings(&live);
    saved = background;
    assert(gp100_settings_set_i16(&live, GP100_SETTINGS_DRUM_VOLUME, 47));
    expect_settings(&saved);
    assert(gp100_settings_copy_drums(&background, &live));
    assert(write_settings(&background) == GP100_SETTINGS_WRITER_WRITTEN);
    gp100_settings_update_crc(&live);
    expect_settings(&live);
    assert(!gp100_settings_copy_drums(&background, &live));
}

static void test_device_backup(const char *path)
{
    FILE *file = fopen(path, "rb");
    assert(file != NULL);
    assert(fread(flash.bytes, 1u, sizeof(flash.bytes), file) == sizeof(flash.bytes));
    assert(fgetc(file) == EOF && fclose(file) == 0);
    gp100_preset_record_t original;
    assert(load_preset(0u, &original));
    assert(memcmp(&original, at(GP100_USER_PRESET_BASE), sizeof(original)) == 0);
    gp100_preset_record_t edited = original;
    assert(gp100_preset_set_name(&edited, "Cut Test"));
    gp100_preset_update_crc(&edited);
    cut_preset_save(0u, &original, &edited, 0u);
    puts("Verified saved preset from device backup and simulated its first save.");
}

/* OGS8: the count-in's clicks. Untouched or default values are written in the older format; a wrong value is repaired. */
static void test_click_settings(void)
{
    gp100_settings_record_t record = {0};
    int16_t word = 0;

    memset(flash.bytes, 0xff, sizeof(flash.bytes));
    reset_controller(0u, CUT_BEFORE);
    assert(gp100_settings_set_i16(&record, GP100_SETTINGS_MASTER_VOLUME, 70));
    assert(gp100_settings_set_i16(&record, GP100_SETTINGS_CLICK_FIRST, GP100_SETTINGS_CLICK_FIRST_DEFAULT));
    assert(gp100_settings_set_i16(&record, GP100_SETTINGS_CLICK_VOLUME, 100));
    gp100_settings_update_crc(&record);
    assert(write_settings(&record) == GP100_SETTINGS_WRITER_WRITTEN);
    expect_settings(&record);
    for (size_t i = 0u; i < GP100_SETTINGS_CLICK_BYTES; ++i) assert(record.bytes[GP100_SETTINGS_CLICK_OFFSET + i] == 0u);
    assert(gp100_settings_get_i16(&record, GP100_SETTINGS_CLICK_OTHER, &word) && word == GP100_SETTINGS_CLICK_OTHER_DEFAULT);

    const gp100_settings_record_t before = record;
    assert(gp100_settings_set_i16(&record, GP100_SETTINGS_CLICK_OTHER, 3));
    assert(gp100_settings_set_i16(&record, GP100_SETTINGS_CLICK_VOLUME, 180));
    gp100_settings_update_crc(&record);
    assert(!gp100_settings_equal(&record, &before));
    cut_settings_save(&before, &record, 0u);
    assert(gp100_settings_get_i16(&record, GP100_SETTINGS_CLICK_VOLUME, &word) && word == 180);

    (void)gp100_settings_normalize(&record, 9u);
    assert(gp100_settings_set_i16(&record, GP100_SETTINGS_CLICK_FIRST, 14));
    assert(gp100_settings_set_i16(&record, GP100_SETTINGS_CLICK_VOLUME, 201));
    assert(gp100_settings_normalize(&record, 9u) == GP100_SETTINGS_REPAIR_RHYTHM);
    assert(gp100_settings_get_i16(&record, GP100_SETTINGS_CLICK_FIRST, &word) && word == GP100_SETTINGS_CLICK_FIRST_DEFAULT);
    assert(gp100_settings_get_i16(&record, GP100_SETTINGS_CLICK_VOLUME, &word) && word == GP100_SETTINGS_CLICK_VOLUME_DEFAULT);
    assert(gp100_settings_get_i16(&record, GP100_SETTINGS_CLICK_OTHER, &word) && word == 3);
}

static void put_settings(size_t slot, const gp100_settings_record_t *record, size_t size, uint32_t tag, uint32_t generation)
{
    assert(gp100_flash_commit_write(&hooks, GP100_SETTINGS_STORE_BASE + (uint32_t)(slot * GP100_SETTINGS_STORE_SLOT_BYTES),
                                    record->bytes, size, tag, generation));
}

static bool stored_as(size_t slot, size_t size, uint32_t tag)
{
    uint32_t generation;
    return gp100_flash_commit_read(at(GP100_SETTINGS_STORE_BASE) + slot * GP100_SETTINGS_STORE_SLOT_BYTES, size, tag, &generation);
}

/* One OGS8: OGS7, then the count-in's bytes, then the tuner's. Builds between 0.6.0 and the release wrote two other ones:
 * the count-in's alone (235 bytes) and the tuner's alone at the count-in's place (247 bytes, the fork's 0.19.0 to 0.21.0).
 * Both are read, each part goes to its place, and neither is written. */
static void test_settings_formats(void)
{
    const uint32_t ogs7 = UINT32_C(0x3753474f), ogs8 = UINT32_C(0x3853474f);
    const size_t his_size = GP100_SETTINGS_OUTPUTS_RECORD_SIZE + GP100_SETTINGS_TUNER_BYTES;
    gp100_settings_record_t old = {0}, ours, his, loaded;
    int16_t word = 0;

    assert(GP100_SETTINGS_OUTPUTS_RECORD_SIZE == 0xe5u && GP100_SETTINGS_CLICK_RECORD_SIZE == 0xebu && his_size == 0xf7u &&
           GP100_SETTINGS_TUNER_RECORD_SIZE == 0xfdu);
    memset(flash.bytes, 0xff, sizeof(flash.bytes));
    reset_controller(0u, CUT_BEFORE);
    assert(gp100_settings_set_i16(&old, GP100_SETTINGS_MASTER_VOLUME, 70));
    gp100_settings_update_crc(&old);
    put_settings(0u, &old, GP100_SETTINGS_OUTPUTS_RECORD_SIZE, ogs7, 1u);
    expect_settings(&old);                                                /* OGS7 */

    ours = old;
    assert(gp100_settings_set_i16(&ours, GP100_SETTINGS_CLICK_VOLUME, 180));
    gp100_settings_update_crc(&ours);
    put_settings(1u, &ours, GP100_SETTINGS_CLICK_RECORD_SIZE, ogs8, 2u);
    expect_settings(&ours);                                               /* the count-in's alone */

    his = old;
    his.bytes[GP100_SETTINGS_OUTPUTS_RECORD_SIZE] = 3u;                   /* his capo, where the count-in's first sound is */
    his.bytes[GP100_SETTINGS_OUTPUTS_RECORD_SIZE + 1u] = 2u;              /* his view: all strings */
    put_settings(2u, &his, his_size, ogs8, 3u);
    assert(load_settings(&loaded));
    assert(loaded.bytes[GP100_SETTINGS_TUNER_OFFSET] == 3u && loaded.bytes[GP100_SETTINGS_TUNER_OFFSET + 1u] == 2u);
    for (size_t i = 0u; i < GP100_SETTINGS_CLICK_BYTES; ++i) assert(loaded.bytes[GP100_SETTINGS_CLICK_OFFSET + i] == 0u);
    assert(gp100_settings_get_i16(&loaded, GP100_SETTINGS_MASTER_VOLUME, &word) && word == 70);

    loaded = ours;
    loaded.bytes[GP100_SETTINGS_TUNER_OFFSET] = 2u;                       /* capo */
    gp100_settings_update_crc(&loaded);
    assert(write_settings(&loaded) == GP100_SETTINGS_WRITER_WRITTEN);     /* behind the three, in the whole OGS8 */
    assert(stored_as(3u, GP100_SETTINGS_TUNER_RECORD_SIZE, ogs8));
    expect_settings(&loaded);

    /* The count-in alone is written in the whole OGS8 too, never in the short one. */
    assert(write_settings(&ours) == GP100_SETTINGS_WRITER_WRITTEN);
    assert(stored_as(4u, GP100_SETTINGS_TUNER_RECORD_SIZE, ogs8) && !stored_as(4u, GP100_SETTINGS_CLICK_RECORD_SIZE, ogs8));
    expect_settings(&ours);
    assert(gp100_settings_get_i16(&ours, GP100_SETTINGS_CLICK_VOLUME, &word) && word == 180);

    /* That record alone is the pedal's settings too. */
    memset(flash.bytes, 0xff, sizeof(flash.bytes));
    reset_controller(0u, CUT_BEFORE);
    put_settings(0u, &his, his_size, ogs8, 1u);
    assert(gp100_settings_store_has_record(at(GP100_SETTINGS_STORE_BASE)) && load_settings(&loaded));
    assert(loaded.bytes[GP100_SETTINGS_TUNER_OFFSET] == 3u);
}

int main(int argc, char **argv)
{
    assert(argc == 1 || argc == 2);
    test_presets();
    test_more_presets();
    test_settings();
    test_settings_wait_for_rest();
    test_click_settings();
    test_settings_formats();
    test_settings_prepared_at_start();
    test_preset_order();
    test_drum_settings_checkpoint();
    if (argc == 2) {
        test_device_backup(argv[1]);
    }
    printf("Passed %zu simulated power cuts plus readback errors.\n", power_cuts);
    return 0;
}
