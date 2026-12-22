#include "patch_chain.h"

#include "audio/effects/effect_catalog.h"
#include "audio/effects/effect_processor.h"

#include <math.h>
#include <string.h>

/* A chain is stored in one of two ways. The byte at CHAIN_HEADER says which.
 *
 * Version 1, up to 8 effects: the order at CHAIN_ORDER (block ids), then 8 places of BLOCK_SIZE bytes, one for each id.
 * The flash holds every chain that fits like this (gp100_patch_compact), so earlier versions can load it.
 *
 * Version 2, up to GP100_PATCH_MAX_BLOCKS effects: the blocks one after another in chain order from PACKED_START, and
 * zeros after the last one. A block is
 *   byte 0   id (5 bits), enabled (bit 5), footswitches (bits 6 and 7)
 *   byte 1   family + 1 (4 bits), number of values (4 bits)
 *   byte 2   index in algorithm_groups of the upper 24 bits of the algorithm id
 *   byte 3   the lower 8 bits of the algorithm id
 *   values   u16 le each: 10 x value + 10000 (knobs have steps of 1 or 0.1 and stay within -1000 .. 5000)
 * A chain within the power limit always has room (tests/app/test_patch_chain.c, test_room). */
enum {
    CHAIN_HEADER = 0x00e,
    CHAIN_VERSION = 1,
    CHAIN_VERSION_PACKED = 2,
    CHAIN_COUNT = CHAIN_HEADER + 1,
    CHAIN_ORDER = CHAIN_HEADER + 2,
    BLOCK_START = 0x020,
    BLOCK_SIZE = 68,
    BLOCK_ALGORITHM = 4,
    BLOCK_PARAMETERS = 8,
    FIXED_BLOCKS = 8,
    CHAIN_END = BLOCK_START + FIXED_BLOCKS * BLOCK_SIZE,
    PACKED_START = CHAIN_ORDER,
    PACKED_HEAD = 4,
    PACKED_ID = 0x1f,
    PACKED_ENABLED = 0x20,
    PACKED_FOOTSWITCHES = 6,           /* shift */
    PACKED_VALUE_ZERO = 10000,
    /* Existing native presets leave this space zeroed. */
    EXP_START = CHAIN_END,
    EXP_BYTES = 12,
    EXP_TAG = 0xa1,
    EXP_BLOCK_ID = 1,
    EXP_FOOTSWITCH = 3,
    EXP_HEEL = 4,
    EXP_TOE = 8,
    COMMON_FIELDS_START = 0x272,
    CHAIN_MAGIC = 0x308,
    /* Limits in the same units as the charges. Standalone: the chain may fill most of the block. While the host streams USB
     * audio the USB interrupts take a part of it. Measured on the pedal with the computer playing and recording: 8 random
     * chains charged 67 or 68 had no late block and peaked at 78 to 88 % of the block; at 72, 3 of 8 failed (peaks up to
     * 97 %, late blocks). */
    CPU_BUDGET_STANDALONE = 76,        /* default and maximum saved limit */
    CPU_BUDGET_USB_AUDIO = 65,
    CPU_NEVER_FITS = 255,              /* charge of a block that must never fit (a second NAM, an unknown effect) */
};

_Static_assert(CHAIN_ORDER + FIXED_BLOCKS <= BLOCK_START,
               "Block order must fit in the chain header");
_Static_assert(GP100_PATCH_MAX_BLOCKS <= PACKED_ID + 1, "A block id has 5 bits");
_Static_assert(GP100_EFFECT_FAMILY_COUNT < 16 && GP100_PARAMETERS_PER_FAMILY < 16, "Family and values share a byte");
_Static_assert(EXP_START + EXP_BYTES <= 0x260,
               "Chain and expression assignment must fit before common preset fields");
_Static_assert(sizeof(float) == 4u, "Patch parameters use IEEE binary32");

static uint32_t read_word(const uint8_t *source)
{
    return (uint32_t)source[0] | (uint32_t)source[1] << 8 |
           (uint32_t)source[2] << 16 | (uint32_t)source[3] << 24;
}

static void write_word(uint8_t *destination, uint32_t word)
{
    for (size_t i = 0; i < 4; ++i) {
        destination[i] = (uint8_t)(word >> (8u * i));
    }
}

static size_t block_offset(size_t id)
{
    return BLOCK_START + id * BLOCK_SIZE;
}

/* Version 2 stores the index: only add at the end. */
static const uint32_t algorithm_groups[] = {
    0x00000000u, 0x01000000u, 0x03000000u, 0x04000000u, 0x05000000u, 0x07000000u, 0x08000000u,
    0x0a000000u, 0x0a100000u, 0x0b000000u, 0x0c000000u, 0x0f000000u, 0x4f470000u,
};
#define ALGORITHM_GROUPS (sizeof(algorithm_groups) / sizeof(algorithm_groups[0]))

/* A block as it is stored, known to this build or not. */
typedef struct stored_block {
    uint8_t id;
    uint8_t family;                    /* + 1 */
    bool enabled;
    uint8_t footswitches;
    uint32_t algorithm;
    uint32_t values[GP100_PARAMETERS_PER_FAMILY];   /* binary32 */
} stored_block_t;

bool gp100_patch_is_native(const gp100_preset_record_t *preset)
{
    return preset != NULL && preset->bytes[CHAIN_MAGIC] == 'O' &&
           preset->bytes[CHAIN_MAGIC + 1] == 'G';
}

void gp100_patch_init(gp100_preset_record_t *preset)
{
    memset(&preset->bytes[CHAIN_HEADER], 0, COMMON_FIELDS_START - CHAIN_HEADER);
    preset->bytes[CHAIN_HEADER] = CHAIN_VERSION;
    preset->bytes[CHAIN_MAGIC] = 'O';
    preset->bytes[CHAIN_MAGIC + 1] = 'G';
    gp100_preset_update_crc(preset);
}

size_t gp100_patch_count(const gp100_preset_record_t *preset)
{
    return gp100_patch_is_native(preset) ? preset->bytes[CHAIN_COUNT] : 0u;
}

static bool is_packed(const gp100_preset_record_t *preset)
{
    return preset->bytes[CHAIN_HEADER] == CHAIN_VERSION_PACKED;
}

static size_t packed_size(const uint8_t *record)
{
    return PACKED_HEAD + 2u * (size_t)(record[1] >> 4);
}

/* Where the block at this position starts, or where the next one would (position == count). 0 = the chain is damaged. */
static size_t packed_offset(const gp100_preset_record_t *preset, size_t position)
{
    size_t offset = PACKED_START;
    for (size_t i = 0; i < position; ++i) {
        const uint8_t *record = &preset->bytes[offset];
        if (offset + PACKED_HEAD > CHAIN_END || (record[1] & 15u) == 0u ||
            offset + packed_size(record) > CHAIN_END) {
            return 0u;
        }
        offset += packed_size(record);
    }
    return offset;
}

/* Where the block with this id is stored, or 0. */
static size_t find_record(const gp100_preset_record_t *preset, uint8_t id)
{
    if (!is_packed(preset)) {
        return id < FIXED_BLOCKS && preset->bytes[block_offset(id)] != 0u ? block_offset(id) : 0u;
    }
    size_t offset = PACKED_START;
    for (size_t i = 0; i < preset->bytes[CHAIN_COUNT]; ++i) {
        const uint8_t *record = &preset->bytes[offset];
        if (offset + PACKED_HEAD > CHAIN_END || (record[1] & 15u) == 0u ||
            offset + packed_size(record) > CHAIN_END) {
            return 0u;
        }
        if ((record[0] & PACKED_ID) == id) {
            return offset;
        }
        offset += packed_size(record);
    }
    return 0u;
}

/* The block stored at `offset`, from find_record or packed_offset. False for 0 and for a record that makes no sense. */
static bool read_stored(const gp100_preset_record_t *preset, size_t offset, stored_block_t *block)
{
    if (offset == 0u) {
        return false;
    }
    const uint8_t *record = &preset->bytes[offset];
    memset(block, 0, sizeof(*block));
    if (!is_packed(preset)) {
        if (record[0] == 0u || (record[1] & ~7u) != 0u) {
            return false;
        }
        block->id = (uint8_t)((offset - BLOCK_START) / BLOCK_SIZE);
        block->family = record[0];
        block->enabled = (record[1] & 1u) != 0u;
        block->footswitches = record[1] >> 1;
        block->algorithm = read_word(record + BLOCK_ALGORITHM);
        for (size_t i = 0; i < GP100_PARAMETERS_PER_FAMILY; ++i) {
            block->values[i] = read_word(record + BLOCK_PARAMETERS + 4u * i);
        }
        return true;
    }
    if (offset + PACKED_HEAD > CHAIN_END || (record[1] & 15u) == 0u || offset + packed_size(record) > CHAIN_END) {
        return false;
    }
    block->id = record[0] & PACKED_ID;
    block->family = record[1] & 15u;
    block->enabled = (record[0] & PACKED_ENABLED) != 0u;
    block->footswitches = record[0] >> PACKED_FOOTSWITCHES;
    block->algorithm = record[2] < ALGORITHM_GROUPS ? algorithm_groups[record[2]] | record[3] : UINT32_MAX;
    for (size_t i = 0; i < (size_t)(record[1] >> 4); ++i) {
        const uint8_t *value = record + PACKED_HEAD + 2u * i;
        const float number = (float)((int32_t)(value[0] | value[1] << 8) - PACKED_VALUE_ZERO) / 10.0f;
        memcpy(&block->values[i], &number, sizeof(number));
    }
    return true;
}

/* Put a block in the place of `old_size` bytes at `offset` (0: before what is there). NULL only removes. */
static bool write_packed(gp100_preset_record_t *preset, size_t offset, size_t old_size, const stored_block_t *block)
{
    uint8_t record[PACKED_HEAD + 2u * GP100_PARAMETERS_PER_FAMILY];
    size_t size = 0u;
    const size_t end = packed_offset(preset, preset->bytes[CHAIN_COUNT]);
    if (offset == 0u || end == 0u) {
        return false;
    }
    if (block != NULL) {
        size_t group = 0u;
        while (group < ALGORITHM_GROUPS && algorithm_groups[group] != (block->algorithm & ~UINT32_C(0xff))) {
            ++group;
        }
        if (group == ALGORITHM_GROUPS || block->family > 15u) {
            return false;
        }
        /* All values of a known effect have their place from the start: a knob never needs more room. */
        const gp100_effect_family_t family = (gp100_effect_family_t)(block->family - 1u);
        const int algorithm = gp100_effect_algorithm_index(family, block->algorithm);
        size_t values = GP100_PARAMETERS_PER_FAMILY;
        while (values != 0u && block->values[values - 1u] == 0u &&
               (algorithm < 0 || gp100_effect_parameter_index_for_storage_slot(
                   family, (size_t)algorithm, (uint8_t)(values - 1u)) < 0)) {
            --values;
        }
        record[0] = (uint8_t)(block->id | (block->enabled ? PACKED_ENABLED : 0) |
                              block->footswitches << PACKED_FOOTSWITCHES);
        record[1] = (uint8_t)(block->family | values << 4);
        record[2] = (uint8_t)group;
        record[3] = (uint8_t)block->algorithm;
        for (size_t i = 0; i < values; ++i) {
            float value;
            memcpy(&value, &block->values[i], sizeof(value));
            if (!isfinite(value)) {
                return false;
            }
            value = fminf(fmaxf(roundf(value * 10.0f) + (float)PACKED_VALUE_ZERO, 0.0f), (float)UINT16_MAX);
            record[PACKED_HEAD + 2u * i] = (uint8_t)((uint32_t)value & 0xffu);
            record[PACKED_HEAD + 2u * i + 1u] = (uint8_t)((uint32_t)value >> 8);
        }
        size = packed_size(record);
    }
    if (end - old_size + size > CHAIN_END) {
        return false;
    }
    memmove(&preset->bytes[offset + size], &preset->bytes[offset + old_size], end - offset - old_size);
    memcpy(&preset->bytes[offset], record, size);
    if (size < old_size) {
        memset(&preset->bytes[end - old_size + size], 0, old_size - size);
    }
    return true;
}

static void write_fixed(gp100_preset_record_t *preset, const stored_block_t *block)
{
    uint8_t *record = &preset->bytes[block_offset(block->id)];
    record[0] = block->family;
    record[1] = (uint8_t)(block->footswitches << 1 | block->enabled);
    write_word(record + BLOCK_ALGORITHM, block->algorithm);
    for (size_t i = 0; i < GP100_PARAMETERS_PER_FAMILY; ++i) {
        write_word(record + BLOCK_PARAMETERS + 4u * i, block->values[i]);
    }
}

/* From version 1 to version 2. The ids stay. False = an effect this build does not know cannot be packed. */
static bool pack_chain(gp100_preset_record_t *preset)
{
    gp100_preset_record_t packed = *preset;
    const size_t count = preset->bytes[CHAIN_COUNT];
    memset(&packed.bytes[PACKED_START], 0, CHAIN_END - PACKED_START);
    packed.bytes[CHAIN_HEADER] = CHAIN_VERSION_PACKED;
    packed.bytes[CHAIN_COUNT] = 0u;
    for (size_t i = 0; i < count; ++i) {
        stored_block_t block;
        if (!read_stored(preset, find_record(preset, preset->bytes[CHAIN_ORDER + i]), &block) ||
            !write_packed(&packed, packed_offset(&packed, i), 0u, &block)) {
            return false;
        }
        ++packed.bytes[CHAIN_COUNT];
    }
    *preset = packed;
    return true;
}

void gp100_patch_compact(gp100_preset_record_t *preset)
{
    if (!gp100_patch_is_native(preset) || !is_packed(preset) || preset->bytes[CHAIN_COUNT] > FIXED_BLOCKS) {
        return;
    }
    gp100_preset_record_t fixed = *preset;
    const size_t count = preset->bytes[CHAIN_COUNT];
    uint32_t used = 0u;
    for (size_t i = 0; i < count; ++i) {
        used |= UINT32_C(1) << (preset->bytes[packed_offset(preset, i)] & PACKED_ID);
    }
    memset(&fixed.bytes[CHAIN_ORDER], 0, CHAIN_END - CHAIN_ORDER);
    fixed.bytes[CHAIN_HEADER] = CHAIN_VERSION;
    for (size_t i = 0; i < count; ++i) {
        stored_block_t block;
        if (!read_stored(preset, packed_offset(preset, i), &block) || block.algorithm == UINT32_MAX) {
            return;
        }
        if (block.id >= FIXED_BLOCKS) {
            const uint8_t id = block.id;
            block.id = 0u;
            while ((used & (UINT32_C(1) << block.id)) != 0u) {
                ++block.id;
            }
            used |= UINT32_C(1) << block.id;
            if (preset->bytes[EXP_START] == EXP_TAG && preset->bytes[EXP_START + EXP_BLOCK_ID] == id) {
                fixed.bytes[EXP_START + EXP_BLOCK_ID] = block.id;
            }
        }
        fixed.bytes[CHAIN_ORDER + i] = block.id;
        write_fixed(&fixed, &block);
    }
    gp100_preset_update_crc(&fixed);
    *preset = fixed;
}

static bool expression_targets(const gp100_preset_record_t *preset, uint8_t id)
{
    return preset->bytes[EXP_START] == EXP_TAG &&
           preset->bytes[EXP_START + EXP_BLOCK_ID] == id;
}

static bool read_block_at(const gp100_preset_record_t *preset, size_t offset, gp100_patch_block_t *block)
{
    stored_block_t stored;
    if (!read_stored(preset, offset, &stored)) {
        return false;
    }
    const gp100_effect_family_t family = (gp100_effect_family_t)(stored.family - 1u);
    const int algorithm = gp100_effect_algorithm_index(family, stored.algorithm);
    *block = (gp100_patch_block_t){
        .id = stored.id, .family = family,
        .algorithm = algorithm < 0 ? GP100_PATCH_UNKNOWN_ALGORITHM : (uint16_t)algorithm,
        .enabled = stored.enabled,
        .footswitches = stored.footswitches
    };
    if (block->footswitches == 0u && expression_targets(preset, stored.id) &&
        preset->bytes[EXP_START + EXP_FOOTSWITCH] == 1u) {
        block->footswitches = GP100_PATCH_FOOTSWITCH_EXP;
    }
    if (block->algorithm == GP100_PATCH_UNKNOWN_ALGORITHM) {
        return true; /* Leave model ID and parameter words opaque in the record. */
    }
    memcpy(block->parameters, stored.values, sizeof(block->parameters));
    for (size_t i = 0; i < GP100_PARAMETERS_PER_FAMILY; ++i) {
        if (!isfinite(block->parameters[i])) {
            return false;
        }
    }
    return true;
}

static bool read_block(const gp100_preset_record_t *preset, uint8_t id, gp100_patch_block_t *block)
{
    return read_block_at(preset, find_record(preset, id), block);
}

static void toggle_block(gp100_preset_record_t *preset, uint8_t id)
{
    const size_t offset = find_record(preset, id);
    if (offset != 0u && is_packed(preset)) {
        preset->bytes[offset] ^= PACKED_ENABLED;
    } else if (offset != 0u) {
        preset->bytes[offset + 1u] ^= 1u;
    }
}

bool gp100_patch_block_at(const gp100_preset_record_t *preset, size_t position,
                          gp100_patch_block_t *block)
{
    if (block == NULL || position >= gp100_patch_count(preset) || position >= GP100_PATCH_MAX_BLOCKS) {
        return false;
    }
    if (is_packed(preset)) {
        return read_block_at(preset, packed_offset(preset, position), block);
    }
    return position < FIXED_BLOCKS && read_block(preset, preset->bytes[CHAIN_ORDER + position], block);
}

bool gp100_patch_expression_get(const gp100_preset_record_t *preset,
                                 gp100_patch_expression_t *assignment,
                                 gp100_patch_block_t *block)
{
    if (!gp100_patch_is_native(preset) || preset->bytes[EXP_START] != EXP_TAG) {
        return false;
    }
    const uint8_t *data = preset->bytes + EXP_START;
    gp100_patch_block_t target;
    gp100_patch_expression_t value = {.block_id = data[EXP_BLOCK_ID], .parameter = data[2]};
    if (!read_block(preset, value.block_id, &target)) {
        return false;
    }
    const size_t count = target.algorithm == GP100_PATCH_UNKNOWN_ALGORITHM
        ? GP100_PARAMETERS_PER_FAMILY : gp100_effect_parameter_count(target.family, target.algorithm);
    if (value.parameter >= count) {
        return false;
    }
    const uint32_t heel = read_word(data + EXP_HEEL);
    const uint32_t toe = read_word(data + EXP_TOE);
    memcpy(&value.heel, &heel, sizeof(heel));
    memcpy(&value.toe, &toe, sizeof(toe));
    if (!isfinite(value.heel) || !isfinite(value.toe)) {
        return false;
    }
    if (assignment != NULL) {
        *assignment = value;
    }
    if (block != NULL) {
        *block = target;
    }
    return true;
}

bool gp100_patch_expression_set(gp100_preset_record_t *preset,
                                const gp100_patch_expression_t *assignment)
{
    if (!gp100_patch_is_native(preset)) {
        return false;
    }
    uint8_t *data = preset->bytes + EXP_START;
    if (assignment == NULL) {
        memset(data, 0, EXP_BYTES);
        (void)gp100_preset_set_expression_pedal_target(preset, GP100_EXPRESSION_PEDAL_VOLUME);
    } else {
        gp100_patch_block_t block;
        gp100_parameter_rule_t rule;
        if (!read_block(preset, assignment->block_id, &block) ||
            !gp100_effect_parameter_rule(block.family, block.algorithm,
                 assignment->parameter, block.parameters, &rule) ||
            !(assignment->heel >= rule.minimum && assignment->heel <= rule.maximum) ||
            !(assignment->toe >= rule.minimum && assignment->toe <= rule.maximum)) {
            return false;
        }
        if (data[0] != EXP_TAG) {
            (void)gp100_preset_set_expression_pedal_target(preset, GP100_EXPRESSION_PEDAL_VOLUME);
        }
        uint32_t heel;
        uint32_t toe;
        memcpy(&heel, &assignment->heel, sizeof(heel));
        memcpy(&toe, &assignment->toe, sizeof(toe));
        /* This byte was reserved in existing presets. Keep the switch choice
         * when editing the same pedal, and drop it when moving the link. */
        data[EXP_FOOTSWITCH] = block.footswitches == GP100_PATCH_FOOTSWITCH_EXP;
        data[0] = EXP_TAG;
        data[EXP_BLOCK_ID] = assignment->block_id;
        data[2] = assignment->parameter;
        write_word(data + EXP_HEEL, heel);
        write_word(data + EXP_TOE, toe);
    }
    gp100_preset_update_crc(preset);
    return true;
}

bool gp100_patch_expression_set_mode(gp100_preset_record_t *preset,
                                      gp100_expression_pedal_target_t mode)
{
    if (!gp100_patch_is_native(preset)) {
        return gp100_preset_set_expression_pedal_target(preset, mode);
    }
    gp100_patch_block_t block;
    gp100_expression_pedal_target_t previous;
    const bool assigned = gp100_patch_expression_get(preset, NULL, &block);
    if (!assigned && mode == GP100_EXPRESSION_PEDAL_EFFECT) {
        mode = GP100_EXPRESSION_PEDAL_VOLUME;
    }
    if (!gp100_preset_expression_pedal_target(preset, &previous) ||
        !gp100_preset_set_expression_pedal_target(preset, mode)) {
        return false;
    }
    if (assigned && previous != mode && block.footswitches == GP100_PATCH_FOOTSWITCH_EXP) {
        toggle_block(preset, block.id);
    }
    return true;
}

static void clear_expression_for_block(gp100_preset_record_t *preset, uint8_t id)
{
    if (expression_targets(preset, id)) {
        (void)gp100_patch_expression_set(preset, NULL);
    }
}

/* Store a block of this build in its place, or as a new one at `position` of a version 2 chain. */
static bool write_block(gp100_preset_record_t *preset, const gp100_patch_block_t *block, uint32_t algorithm,
                        size_t position)
{
    stored_block_t stored = {
        .id = block->id, .family = (uint8_t)block->family + 1u, .enabled = block->enabled,
        .footswitches = block->footswitches & (GP100_PATCH_FOOTSWITCH_EXP - 1u), .algorithm = algorithm
    };
    memcpy(stored.values, block->parameters, sizeof(stored.values));
    if (!is_packed(preset)) {
        write_fixed(preset, &stored);
        return true;
    }
    const size_t offset = find_record(preset, block->id);
    return offset != 0u ? write_packed(preset, offset, packed_size(&preset->bytes[offset]), &stored)
                        : write_packed(preset, packed_offset(preset, position), 0u, &stored);
}

size_t gp100_patch_state_bytes(gp100_effect_family_t family, size_t algorithm)
{
    const size_t size = gp100_effect_processor_state_size_for(family, algorithm);
    return (size + GP100_PATCH_DSP_ALIGNMENT - 1u) &
           ~(size_t)(GP100_PATCH_DSP_ALIGNMENT - 1u);
}

/* Charges use units of 10,000 cycles per 64-frame block on the 600 MHz board (a block has 87). Every effect is
 * measured alone on the pedal, and its charge is the higher of two numbers, rounded up: its median block with both
 * caches flushed before it, as after the other blocks of a full chain, and its worst block while the knobs move. An
 * effect up to 0.1 over a whole unit is not rounded up: another build of the same code moves the numbers by more. The
 * budget leaves 11 units for the engine (3.7 with an empty chain), transport and variation.
 * Exceptions: Pitch has one unit more than its last measurement (4.0; 4.4 to 5.7 in other builds) and Ping Pong
 * counts the extra filter it runs from FdBk 73 up. Cabinet: an IR that keeps all 16 partitions; the first cabinet of
 * a chain (3.9) has its state in DTCM, the others (13.6) wait for SDRAM when other blocks have used the cache. User amp
 * profiles have a fixed conservative charge. NAM (tone3000 float kernel) is an ESTIMATE until the pedal measures it: at
 * 44.1 kHz the owner measured 42.7 % of a block last, 46.7 % peak without USB audio (base load 9 % included, so 29.3 and
 * 32.8 units; charged 35). At 48.1 kHz (nam_rate.h) it runs 8 % more instructions on average and 11 % more in the worst
 * block (emulator): 31.7 and 36.5, charged 39 with the same margin. The charge is
 * the standalone cost; the USB audio limit is lower because of the USB interrupts. Only one NAM block per chain: its
 * ring buffers (116 KB) fill most of the free cacheable OCRAM (192 KB), and two networks would need 78 units. */
static unsigned cpu_cost(const gp100_patch_block_t *block)
{
#if defined(GP100_NAM_UNLIMITED)
    if (block->family == GP100_EFFECT_PRE_FX && block->algorithm == GP100_PRE_FX_NAM) {
        return 0u;   /* test build: NAM blocks are never refused for their CPU use */
    }
#endif
    static const uint8_t pre_fx[] = {
        4, 5, 5, 2, 5, 4, 3, 2, 2, 4, 5, 3,
        9, 5, 3, 3, [GP100_PRE_FX_LIMITTER] = 3, [GP100_PRE_FX_OCTB] = 4,
        [GP100_PRE_FX_BALLS] = 6, [GP100_PRE_FX_ENVELOPE] = 3,
        [GP100_PRE_FX_STUDIO_COMP] = 3,
        [GP100_PRE_FX_NAM] = 39, [GP100_PRE_FX_C_WAH2] = 3,
    };
    static const uint8_t distortion[] = {
        19, 8, 5, 7, 7, 10, 8, 7, 8, 8, 11, 2,
        10, 7, 9, 6, 10, 5, 2, [GP100_DISTORTION_MUFF] = 15,
    };
    static const uint8_t amplifier[] = {
        9, 10, 9, 10, 13, 10, 5, 7, 8, 11, 7, 12,
        16, 10, 11, 11, 12, 11, 15, 10, 7, 11, 10, 12,
        8, 9, 9, 8, 9, 10, 8, 8, 11, 11, 10, 7,
        11, 10, 9, 7, 4, 3, 9, 3, 11, 4,
    };
    static const uint8_t noise_reduction[] = {
        1, 2,
    };
    static const uint8_t cabinet[] = {
        4,
    };
    static const uint8_t equalizer[] = {
        3, 3, 3,
    };
    static const uint8_t modulation[] = {
        4, 4, 3, 3, 3, 4, 2, 3, 1, 2, 2, 2, 5,
    };
    static const uint8_t delay[] = {
        7, 3, 5, 3, 4, 4, 3, 5, 5, 4, 5, 3, 16,
    };
    static const uint8_t reverb[] = {
        4, 4, 4, 4, 4, 4, 4, 4, 4, 5,
    };
    static const struct {
        const uint8_t *costs;
        size_t count;
    } profiles[] = {
        { pre_fx, sizeof(pre_fx) },
        { distortion, sizeof(distortion) },
        { amplifier, sizeof(amplifier) },
        { noise_reduction, sizeof(noise_reduction) },
        { cabinet, sizeof(cabinet) },
        { equalizer, sizeof(equalizer) },
        { modulation, sizeof(modulation) },
        { delay, sizeof(delay) },
        { reverb, sizeof(reverb) },
    };

    if (block->family == GP100_EFFECT_CABINET) {
        return cabinet[0];
    }
    if (block->family == GP100_EFFECT_AMPLIFIER &&
        block->algorithm >= sizeof(amplifier)) {
        return 35u;
    }
    return block->algorithm < profiles[block->family].count
        ? profiles[block->family].costs[block->algorithm] : (unsigned)CPU_NEVER_FITS;
}

#define NEXT_CABINET_COST 14u

unsigned gp100_patch_next_cabinet_cpu_cost(void)
{
    return NEXT_CABINET_COST;
}

static bool s_usb_audio;
static unsigned s_budget_standalone = CPU_BUDGET_STANDALONE;
static unsigned s_budget_usb_audio = CPU_BUDGET_USB_AUDIO;

bool gp100_patch_set_budgets(unsigned standalone, unsigned usb_audio)
{
    if (standalone < 8u || standalone > 200u || usb_audio < 8u || usb_audio > standalone) {
        return false;
    }
    s_budget_standalone = standalone;
    s_budget_usb_audio = usb_audio;
    return true;
}

bool gp100_patch_limits_valid(const uint8_t *limits)
{
    /* Never persist the higher experimental budgets. */
    return limits[0] <= CPU_BUDGET_STANDALONE && limits[1] >= 8u &&
           limits[1] <= limits[0] && limits[2] <= 1u;
}

void gp100_patch_restore_limits(const uint8_t *limits)
{
    if (gp100_patch_limits_valid(limits)) {
        (void)gp100_patch_set_budgets(limits[0], limits[2] ? limits[0] : limits[1]);
    } else {
        (void)gp100_patch_set_budgets(CPU_BUDGET_STANDALONE, CPU_BUDGET_USB_AUDIO);
    }
}

void gp100_patch_set_usb_audio(bool streaming)
{
    s_usb_audio = streaming;
}

bool gp100_patch_usb_audio(void)
{
    return s_usb_audio;
}

unsigned gp100_patch_cpu_budget(void)
{
    return s_usb_audio ? s_budget_usb_audio : s_budget_standalone;
}

unsigned gp100_patch_cpu_budget_standalone(void)
{
    return s_budget_standalone;
}

unsigned gp100_patch_cpu_budget_usb_audio(void)
{
    return s_budget_usb_audio;
}

unsigned gp100_patch_effect_cpu_cost(gp100_effect_family_t family, size_t algorithm)
{
    const gp100_patch_block_t block = {.family = family, .algorithm = (uint16_t)algorithm};
    return (unsigned)family < GP100_EFFECT_FAMILY_COUNT ? cpu_cost(&block) : (unsigned)CPU_NEVER_FITS;
}

size_t gp100_patch_fast_cabinet(const gp100_effect_slot_state_t slots[GP100_PATCH_MAX_BLOCKS])
{
    size_t i = 0;
    while (i < GP100_PATCH_MAX_BLOCKS &&
           !(slots[i].algorithm_loaded && slots[i].family == GP100_EFFECT_CABINET &&
             gp100_effect_available(GP100_EFFECT_CABINET, slots[i].algorithm_index))) {
        ++i;
    }
    return i;
}

unsigned gp100_patch_slot_cpu_cost(const gp100_effect_slot_state_t slots[GP100_PATCH_MAX_BLOCKS], size_t index)
{
    const gp100_effect_slot_state_t *slot = &slots[index];
    return slot->family == GP100_EFFECT_CABINET && index != gp100_patch_fast_cabinet(slots)
        ? NEXT_CABINET_COST : gp100_patch_effect_cpu_cost(slot->family, slot->algorithm_index);
}

static bool is_nam(const gp100_patch_block_t *block)
{
    return block->family == GP100_EFFECT_PRE_FX && block->algorithm == GP100_PRE_FX_NAM;
}

/* Total CPU charge of the chain (0 for a chain that cannot be read). Only one NAM block can run (its ring buffers
 * need most of the fast memory, see nam.h), so every further NAM block is charged more than any budget: the chain then counts
 * as over budget and no edit may add another one. Only the first cabinet has the fast memory. */
unsigned gp100_patch_chain_cpu(const gp100_preset_record_t *preset)
{
    unsigned cpu = 0;
    bool nam_seen = false;
    bool cabinet_seen = false;
    if (!gp100_patch_is_native(preset)) {
        return 0u;
    }
    for (size_t i = 0; i < gp100_patch_count(preset); ++i) {
        gp100_patch_block_t block;
        if (gp100_patch_block_at(preset, i, &block) && block.algorithm != GP100_PATCH_UNKNOWN_ALGORITHM) {
#if defined(GP100_NAM_UNLIMITED)
            cpu += cpu_cost(&block);
#else
            cpu += is_nam(&block) && nam_seen ? (unsigned)CPU_NEVER_FITS :
                block.family == GP100_EFFECT_CABINET && cabinet_seen ? NEXT_CABINET_COST : cpu_cost(&block);
#endif
            nam_seen |= is_nam(&block);
            cabinet_seen |= block.family == GP100_EFFECT_CABINET;
        }
    }
    return cpu;
}

size_t gp100_patch_shed_slots(gp100_effect_slot_state_t slots[GP100_PATCH_MAX_BLOCKS], unsigned budget)
{
    size_t shed = 0;
    for (;;) {
        unsigned total = 0;
        unsigned cost[GP100_PATCH_MAX_BLOCKS] = {0};
        for (size_t i = 0; i < GP100_PATCH_MAX_BLOCKS; ++i) {
            if (slots[i].enabled && slots[i].algorithm_loaded) {
                cost[i] = gp100_patch_slot_cpu_cost(slots, i);
                total += cost[i];
            }
        }
        if (total <= budget) {
            return shed;
        }
        /* Switch off the cheapest block that is enough on its own; if none is, the heaviest and look again. A tie
         * switches off the later block. */
        const unsigned excess = total - budget;
        size_t pick = GP100_PATCH_MAX_BLOCKS;
        size_t heaviest = GP100_PATCH_MAX_BLOCKS;
        for (size_t i = 0; i < GP100_PATCH_MAX_BLOCKS; ++i) {
            if (cost[i] == 0u) {
                continue;
            }
            if (heaviest == GP100_PATCH_MAX_BLOCKS || cost[i] >= cost[heaviest]) {
                heaviest = i;
            }
            if (cost[i] >= excess && (pick == GP100_PATCH_MAX_BLOCKS || cost[i] <= cost[pick])) {
                pick = i;
            }
        }
        if (pick == GP100_PATCH_MAX_BLOCKS) {
            pick = heaviest;
        }
        if (pick == GP100_PATCH_MAX_BLOCKS) {
            return shed;   /* nothing left that costs anything */
        }
        slots[pick].enabled = false;
        ++shed;
    }
}

static gp100_patch_result_t validate_chain(const gp100_preset_record_t *preset)
{
    if (!gp100_patch_is_native(preset) ||
        (preset->bytes[CHAIN_HEADER] != CHAIN_VERSION && !is_packed(preset)) ||
        gp100_patch_count(preset) > (is_packed(preset) ? GP100_PATCH_MAX_BLOCKS : (size_t)FIXED_BLOCKS)) {
        return GP100_PATCH_INVALID;
    }
    size_t memory = 0;
    uint32_t seen = 0;
    for (size_t i = 0; i < gp100_patch_count(preset); ++i) {
        gp100_patch_block_t block;
        if (!gp100_patch_block_at(preset, i, &block) ||
            (seen & (UINT32_C(1) << block.id)) != 0u) {
            return GP100_PATCH_INVALID;
        }
        seen |= UINT32_C(1) << block.id;
        if (block.algorithm != GP100_PATCH_UNKNOWN_ALGORITHM) {
            memory += gp100_patch_state_bytes(block.family, block.algorithm);
        }
    }
    const unsigned cpu = gp100_patch_chain_cpu(preset);
    for (size_t id = 0; id < FIXED_BLOCKS && !is_packed(preset); ++id) {
        if ((preset->bytes[block_offset(id)] != 0u) !=
            ((seen & (UINT32_C(1) << id)) != 0u)) {
            return GP100_PATCH_INVALID;
        }
    }
    if (memory > GP100_PATCH_DSP_BYTES) {
        return GP100_PATCH_MEMORY_LIMIT;
    }
    return cpu > gp100_patch_cpu_budget() ? GP100_PATCH_CPU_LIMIT : GP100_PATCH_OK;
}

bool gp100_patch_validate(const gp100_preset_record_t *preset)
{
    return validate_chain(preset) == GP100_PATCH_OK &&
           gp100_preset_validate(preset) == GP100_PRESET_VALID;
}

/* Same, but a chain over the CPU budget is still readable: the budget is enforced when effects are added, and
 * the charges are estimates that change between builds, so a preset saved earlier must keep loading and saving. */
bool gp100_patch_validate_stored(const gp100_preset_record_t *preset)
{
    const gp100_patch_result_t result = validate_chain(preset);
    return (result == GP100_PATCH_OK || result == GP100_PATCH_CPU_LIMIT) &&
           gp100_preset_validate(preset) == GP100_PRESET_VALID;
}

static bool initialize_algorithm(gp100_patch_block_t *block,
                                 gp100_effect_family_t family, size_t algorithm,
                                 uint32_t *algorithm_id)
{
    gp100_preset_record_t defaults = {0};
    if (!gp100_effect_available(family, algorithm) ||
        !gp100_effect_algorithm_id(family, algorithm, algorithm_id) ||
        !gp100_preset_select_algorithm(&defaults, family, algorithm)) {
        return false;
    }
    block->family = family;
    block->algorithm = (uint16_t)algorithm;
    for (size_t i = 0; i < GP100_PARAMETERS_PER_FAMILY; ++i) {
        if (!gp100_preset_parameter(&defaults, family, i, &block->parameters[i])) {
            return false;
        }
    }
    return true;
}

static gp100_patch_result_t commit_candidate(gp100_preset_record_t *preset,
                                             gp100_preset_record_t *candidate)
{
    gp100_patch_result_t result = validate_chain(candidate);
    /* An edit that does not make an over-budget chain more expensive (turning a knob, switching a block off,
     * removing one) is allowed. */
    if (result == GP100_PATCH_CPU_LIMIT && gp100_patch_chain_cpu(candidate) <= gp100_patch_chain_cpu(preset)) {
        result = GP100_PATCH_OK;
    }
    if (result == GP100_PATCH_OK) {
        gp100_preset_update_crc(candidate);
        *preset = *candidate;
    }
    return result;
}

gp100_patch_result_t gp100_patch_insert(gp100_preset_record_t *preset,
                                        size_t position,
                                        gp100_effect_family_t family,
                                        size_t algorithm)
{
    if (!gp100_patch_is_native(preset) || position > gp100_patch_count(preset)) {
        return GP100_PATCH_INVALID;
    }
    const size_t count = gp100_patch_count(preset);
    if (count >= GP100_PATCH_MAX_BLOCKS) {
        return GP100_PATCH_FULL;
    }

    gp100_patch_block_t block = {.family = family, .enabled = true};
    uint32_t algorithm_id;
    if (!initialize_algorithm(&block, family, algorithm, &algorithm_id)) {
        return GP100_PATCH_INVALID;
    }
    gp100_preset_record_t candidate = *preset;
    if (count == FIXED_BLOCKS && !is_packed(preset) && !pack_chain(&candidate)) {
        return GP100_PATCH_INVALID;
    }
    const size_t ids = is_packed(&candidate) ? GP100_PATCH_MAX_BLOCKS : (size_t)FIXED_BLOCKS;
    while (block.id < ids && find_record(&candidate, block.id) != 0u) {
        ++block.id;
    }
    if (block.id == ids) {
        return GP100_PATCH_INVALID;
    }
    if (!is_packed(&candidate)) {
        uint8_t *order = &candidate.bytes[CHAIN_ORDER + position];
        memmove(order + 1, order, count - position);
        *order = block.id;
    }
    if (!write_block(&candidate, &block, algorithm_id, position)) {
        return GP100_PATCH_FULL;
    }
    ++candidate.bytes[CHAIN_COUNT];
    return commit_candidate(preset, &candidate);
}

gp100_patch_result_t gp100_patch_replace(gp100_preset_record_t *preset,
                                         size_t position,
                                         gp100_effect_family_t family,
                                         size_t algorithm)
{
    gp100_patch_block_t block;
    uint32_t algorithm_id;
    if (!gp100_patch_block_at(preset, position, &block) ||
        !initialize_algorithm(&block, family, algorithm, &algorithm_id)) {
        return GP100_PATCH_INVALID;
    }
    gp100_preset_record_t candidate = *preset;
    clear_expression_for_block(&candidate, block.id);
    if (!write_block(&candidate, &block, algorithm_id, position)) {
        return GP100_PATCH_FULL;
    }
    return commit_candidate(preset, &candidate);
}

bool gp100_patch_remove(gp100_preset_record_t *preset, size_t position)
{
    gp100_patch_block_t block;
    if (gp100_patch_count(preset) > GP100_PATCH_MAX_BLOCKS ||
        !gp100_patch_block_at(preset, position, &block)) {
        return false;
    }
    clear_expression_for_block(preset, block.id);
    if (is_packed(preset)) {
        const size_t offset = packed_offset(preset, position);
        if (!write_packed(preset, offset, packed_size(&preset->bytes[offset]), NULL)) {
            return false;
        }
        --preset->bytes[CHAIN_COUNT];
    } else {
        uint8_t *order = &preset->bytes[CHAIN_ORDER + position];
        memmove(order, order + 1, gp100_patch_count(preset) - position - 1u);
        --preset->bytes[CHAIN_COUNT];
        preset->bytes[CHAIN_ORDER + gp100_patch_count(preset)] = 0u;
        memset(&preset->bytes[block_offset(block.id)], 0, BLOCK_SIZE);
    }
    gp100_preset_update_crc(preset);
    return true;
}

bool gp100_patch_move(gp100_preset_record_t *preset, size_t from, size_t to)
{
    const size_t count = gp100_patch_count(preset);
    if (count > GP100_PATCH_MAX_BLOCKS || from >= count || to >= count) {
        return false;
    }
    if (is_packed(preset)) {
        const size_t source = packed_offset(preset, from);
        const size_t end = packed_offset(preset, count);
        uint8_t record[PACKED_HEAD + 2u * GP100_PARAMETERS_PER_FAMILY];
        if (source == 0u || end == 0u) {
            return false;
        }
        const size_t size = packed_size(&preset->bytes[source]);
        memcpy(record, &preset->bytes[source], size);
        memmove(&preset->bytes[source], &preset->bytes[source + size], end - source - size);
        const size_t target = packed_offset(preset, to);
        memmove(&preset->bytes[target + size], &preset->bytes[target], end - size - target);
        memcpy(&preset->bytes[target], record, size);
        gp100_preset_update_crc(preset);
        return true;
    }
    uint8_t *order = &preset->bytes[CHAIN_ORDER];
    const uint8_t id = order[from];
    if (from < to) {
        memmove(order + from, order + from + 1u, to - from);
    } else if (from > to) {
        memmove(order + to + 1u, order + to, from - to);
    }
    order[to] = id;
    gp100_preset_update_crc(preset);
    return true;
}

bool gp100_patch_update(gp100_preset_record_t *preset,
                        const gp100_patch_block_t *block)
{
    if (!gp100_patch_is_native(preset) || block == NULL ||
        block->id >= GP100_PATCH_MAX_BLOCKS || block->footswitches > GP100_PATCH_FOOTSWITCH_EXP) {
        return false;
    }
    const bool linked = expression_targets(preset, block->id);
    if (block->footswitches == GP100_PATCH_FOOTSWITCH_EXP && !linked) {
        return false;
    }
    stored_block_t saved;
    if (!read_stored(preset, find_record(preset, block->id), &saved) || saved.family != (uint8_t)block->family + 1u) {
        return false;
    }
    if (block->algorithm == GP100_PATCH_UNKNOWN_ALGORITHM) {
        if (gp100_effect_algorithm_index(block->family, saved.algorithm) >= 0) {
            return false;
        }
        /* Only the flags: the rest of a block this build does not know stays as it is. */
        uint8_t *record = &preset->bytes[find_record(preset, block->id)];
        const uint8_t switches = block->footswitches & (GP100_PATCH_FOOTSWITCH_EXP - 1u);
        if (is_packed(preset)) {
            record[0] = (uint8_t)(block->id | (block->enabled ? PACKED_ENABLED : 0) | switches << PACKED_FOOTSWITCHES);
        } else {
            record[1] = (uint8_t)(switches << 1 | block->enabled);
        }
    } else {
        uint32_t algorithm;
        if (!gp100_effect_algorithm_id(block->family, block->algorithm, &algorithm) ||
            saved.algorithm != algorithm) {
            return false;
        }
        for (size_t i = 0; i < GP100_PARAMETERS_PER_FAMILY; ++i) {
            if (!isfinite(block->parameters[i])) {
                return false;
            }
        }
        if (!write_block(preset, block, algorithm, 0u)) {
            return false;
        }
    }
    if (linked) {
        preset->bytes[EXP_START + EXP_FOOTSWITCH] = block->footswitches == GP100_PATCH_FOOTSWITCH_EXP;
    }
    gp100_preset_update_crc(preset);
    return true;
}

bool gp100_patch_toggle_footswitch(gp100_preset_record_t *preset, size_t footswitch)
{
    bool changed = false;
    if (!gp100_patch_is_native(preset) || footswitch >= 2u) {
        return false;
    }
    for (size_t i = 0; i < gp100_patch_count(preset); ++i) {
        gp100_patch_block_t block;
        if (gp100_patch_block_at(preset, i, &block) &&
            (block.footswitches & (1u << footswitch)) != 0u) {
            toggle_block(preset, block.id);
            changed = true;
        }
    }
    if (changed) {
        gp100_preset_update_crc(preset);
    }
    return changed;
}
