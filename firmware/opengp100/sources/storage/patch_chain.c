#include "patch_chain.h"

#include "audio/effects/builder/fx_slots.h"
#include "audio/effects/effect_catalog.h"
#include "audio/effects/effect_processor.h"

#include <math.h>
#include <string.h>

enum {
    CHAIN_HEADER = GP100_PATCH_CHAIN_BEGIN,
    CHAIN_VERSION = 1,
    CHAIN_VERSION_PACKED = 2,
    CHAIN_COUNT = CHAIN_HEADER + 1,
    CHAIN_ORDER = CHAIN_HEADER + 2,
    BLOCK_START = 0x020,
    BLOCK_SIZE = 68,
    BLOCK_ALGORITHM = 4,
    BLOCK_PARAMETERS = 8,
    CHAIN_END = BLOCK_START + GP100_PATCH_V1_BLOCKS * BLOCK_SIZE,
    /* Version 2 (more than 8 blocks): packed blocks in signal order from here to CHAIN_END, the rest zero. */
    PACKED_START = CHAIN_ORDER,
    PACKED_BYTES = CHAIN_END - PACKED_START,
    PACKED_HEADER = 6,
    PACKED_BLOCK_MAX = PACKED_HEADER + GP100_PARAMETERS_PER_FAMILY * 6,
    KNOB_STEPS = 8191,        /* the range of the 14-bit number in a knob word */
    KNOB_FLOAT = 0xe000,      /* escape: the four bytes after it are the exact float */
    /* Existing native presets leave this space zeroed. */
    EXP_START = CHAIN_END,
    EXP_BYTES = 12,
    EXP_TAG = 0xa1,
    EXP_BLOCK_ID = 1,
    EXP_FOOTSWITCH = 3,
    EXP_HEEL = 4,
    EXP_TOE = 8,
    /* The other links of the expression pedal: block id | EXP_MORE_LINKED, knob, heel, toe. Zero in presets from before 0.22. */
    EXP_MORE_START = EXP_START + EXP_BYTES,
    EXP_MORE_BYTES = 10,
    EXP_MORE_LINKED = 0x80,
    /* The MIDI switch of every effect: 4 bits by block id, the even ids in the lower half. Valeton's presets have their on/off flags
     * here; in ours it was zero (= none) before 0.6.2. */
    MIDI_SWITCH_START = 0x260,
    COMMON_FIELDS_START = 0x272,
    CHAIN_MAGIC = 0x308,
    /* Limits in the same units as the charges, measured with full chains, drums on and knobs moving on a real
     * pedal: no late block at these, the first ones at 80 and 76. USB audio takes cycles for its interrupts. */
    CPU_BUDGET_STANDALONE = 76,        /* default and maximum saved limit */
    CPU_BUDGET_USB_AUDIO = 70,
    NO_BLOCK = 0xff,
    CPU_NEVER_FITS = 255,              /* charge of a block that must never fit (a second NAM, an unknown effect) */
};

_Static_assert(CHAIN_END == GP100_PATCH_CHAIN_END, "patch_chain.h tells others where the chain ends");

_Static_assert(CHAIN_ORDER + GP100_PATCH_V1_BLOCKS <= BLOCK_START,
               "Block order must fit in the chain header");
_Static_assert(EXP_MORE_START + (GP100_PATCH_EXPRESSION_LINKS - 1u) * EXP_MORE_BYTES <= MIDI_SWITCH_START,
               "Chain and expression assignment must fit before common preset fields");
_Static_assert(MIDI_SWITCH_START + GP100_PATCH_MAX_BLOCKS / 2u <= COMMON_FIELDS_START && GP100_PATCH_MIDI_SWITCHES <= 15u,
               "MIDI switches must fit before common preset fields");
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

/* Only for the version 1 layout: block `id` has a fixed place. */
static size_t block_offset(size_t id)
{
    return BLOCK_START + id * BLOCK_SIZE;
}

static bool is_packed(const gp100_preset_record_t *preset)
{
    return preset->bytes[CHAIN_HEADER] == CHAIN_VERSION_PACKED;
}

/* A knob word: bits 14-15 = scale (/100, /10, x1, x10), bits 0-13 = signed number. */
static float knob_value(unsigned word)
{
    const int number = (int)(word & 0x3fffu) - ((word & 0x2000u) != 0u ? 0x4000 : 0);
    switch (word >> 14) {
    case 0: return (float)number / 100.0f;
    case 1: return (float)number / 10.0f;
    case 2: return (float)number;
    default: return (float)number * 10.0f;
    }
}

/* The word for a value: the first scale it fits. `exact`: only a word that gives back the very same bits.
 * KNOB_FLOAT when there is none. */
static unsigned knob_word(uint32_t bits, bool exact)
{
    static const float scale[] = {100.0f, 10.0f, 1.0f, 0.1f};
    float value;
    memcpy(&value, &bits, sizeof(value));
    if (!isfinite(value)) {
        return KNOB_FLOAT;
    }
    for (unsigned i = 0u; i < 4u; ++i) {
        const float scaled = value * scale[i];
        if (scaled < -(float)KNOB_STEPS - 0.5f || scaled > (float)KNOB_STEPS + 0.5f) {
            continue;
        }
        int number = (int)(scaled + (scaled < 0.0f ? -0.5f : 0.5f));
        number = number > KNOB_STEPS ? KNOB_STEPS : number < -KNOB_STEPS ? -KNOB_STEPS : number;
        const unsigned word = i << 14 | ((unsigned)number & 0x3fffu);
        const float back = knob_value(word);
        if (!exact || memcmp(&back, &bits, sizeof(bits)) == 0) {
            return word;
        }
    }
    return KNOB_FLOAT;
}

/* One packed block: [family + 1 | knob count << 4] [flags | id << 3] [algorithm u32] [knobs].
 * `knobs` are the raw float bits of all slots; at least `minimum` are stored and every non-zero one. */
static size_t packed_encode(uint8_t out[PACKED_BLOCK_MAX], unsigned family_byte, unsigned flags,
                            unsigned id, uint32_t algorithm,
                            const uint32_t knobs[GP100_PARAMETERS_PER_FAMILY],
                            size_t minimum, bool exact)
{
    size_t count = minimum;
    for (size_t i = count; i < GP100_PARAMETERS_PER_FAMILY; ++i) {
        if (knobs[i] != 0u) {
            count = i + 1u;
        }
    }
    out[0] = (uint8_t)(family_byte | count << 4);
    out[1] = (uint8_t)(flags | id << 3);
    write_word(out + 2, algorithm);
    size_t length = PACKED_HEADER;
    for (size_t i = 0; i < count; ++i) {
        const unsigned word = knob_word(knobs[i], exact);
        out[length++] = (uint8_t)word;
        out[length++] = (uint8_t)(word >> 8);
        if (word == KNOB_FLOAT) {
            write_word(out + length, knobs[i]);
            length += 4u;
        }
    }
    return length;
}

/* Length of the packed block at `offset`, 0 if it is not a whole, sensible block inside the area. */
static size_t packed_length(const gp100_preset_record_t *preset, size_t offset)
{
    if (offset + PACKED_HEADER > CHAIN_END) {
        return 0u;
    }
    const unsigned family = preset->bytes[offset] & 15u;
    const size_t count = preset->bytes[offset] >> 4;
    if (family == 0u || family > GP100_EFFECT_FAMILY_COUNT || count > GP100_PARAMETERS_PER_FAMILY) {
        return 0u;
    }
    size_t at = offset + PACKED_HEADER;
    for (size_t i = 0; i < count; ++i) {
        if (at + 2u > CHAIN_END) {
            return 0u;
        }
        const unsigned word = (unsigned)preset->bytes[at] | (unsigned)preset->bytes[at + 1u] << 8;
        at += word == KNOB_FLOAT ? 6u : 2u;
        if (at > CHAIN_END) {
            return 0u;
        }
    }
    return at - offset;
}

/* Offset of the block at a signal position (`position` == count: where the next one goes), 0 if broken. */
static size_t packed_at_position(const gp100_preset_record_t *preset, size_t position)
{
    size_t offset = PACKED_START;
    for (size_t i = 0; i < position; ++i) {
        const size_t length = packed_length(preset, offset);
        if (length == 0u) {
            return 0u;
        }
        offset += length;
    }
    return offset;
}

static size_t packed_at_id(const gp100_preset_record_t *preset, uint8_t id)
{
    size_t offset = PACKED_START;
    for (size_t i = 0; i < gp100_patch_count(preset); ++i) {
        const size_t length = packed_length(preset, offset);
        if (length == 0u) {
            return 0u;
        }
        if (preset->bytes[offset + 1u] >> 3 == id) {
            return offset;
        }
        offset += length;
    }
    return 0u;
}

/* Replace `old_length` bytes at `offset` by `length` bytes of `data`; the area stays packed. False = no room. */
static bool packed_splice(gp100_preset_record_t *preset, size_t offset, size_t old_length,
                          const uint8_t *data, size_t length)
{
    const size_t used = packed_at_position(preset, gp100_patch_count(preset));
    if (used == 0u || used + length - old_length > CHAIN_END) {
        return false;
    }
    memmove(&preset->bytes[offset + length], &preset->bytes[offset + old_length],
            used - offset - old_length);
    if (length != 0u) {
        memcpy(&preset->bytes[offset], data, length);
    }
    if (length < old_length) {
        memset(&preset->bytes[used - (old_length - length)], 0, old_length - length);
    }
    return true;
}

static unsigned read_midi_switch(const gp100_preset_record_t *preset, unsigned id)
{
    return preset->bytes[MIDI_SWITCH_START + id / 2u] >> (id % 2u * 4u) & 15u;
}

static void write_midi_switch(gp100_preset_record_t *preset, unsigned id, unsigned midi_switch)
{
    uint8_t *byte = &preset->bytes[MIDI_SWITCH_START + id / 2u];
    const unsigned shift = id % 2u * 4u;
    *byte = (uint8_t)((*byte & ~(15u << shift)) | midi_switch << shift);
}

/* The byte with the enabled and footswitch bits (in both layouts bits 0-2), NULL if there is no such block. */
static uint8_t *flags_byte(gp100_preset_record_t *preset, uint8_t id)
{
    if (!is_packed(preset)) {
        return id < GP100_PATCH_V1_BLOCKS ? &preset->bytes[block_offset(id) + 1u] : NULL;
    }
    const size_t offset = packed_at_id(preset, id);
    return offset != 0u ? &preset->bytes[offset + 1u] : NULL;
}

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

/* A stored link as it is, whether or not its block and knob exist. */
static bool read_link(const gp100_preset_record_t *preset, size_t index, gp100_patch_expression_t *link)
{
    const uint8_t *data = &preset->bytes[EXP_START];
    const uint8_t *ends;

    if (index >= GP100_PATCH_EXPRESSION_LINKS || data[0] != EXP_TAG) {
        return false;                   /* without the first one there are none */
    }
    if (index == 0u) {
        *link = (gp100_patch_expression_t){.block_id = data[EXP_BLOCK_ID], .parameter = data[2]};
        ends = data + EXP_HEEL;
    } else {
        data = &preset->bytes[EXP_MORE_START + (index - 1u) * EXP_MORE_BYTES];
        if ((data[0] & EXP_MORE_LINKED) == 0u) {
            return false;
        }
        *link = (gp100_patch_expression_t){.block_id = data[0] & (uint8_t)~EXP_MORE_LINKED, .parameter = data[1]};
        ends = data + 2;
    }
    const uint32_t heel = read_word(ends);
    const uint32_t toe = read_word(ends + 4);
    memcpy(&link->heel, &heel, sizeof(heel));
    memcpy(&link->toe, &toe, sizeof(toe));
    return true;
}

static size_t read_links(const gp100_preset_record_t *preset, gp100_patch_expression_t links[GP100_PATCH_EXPRESSION_LINKS])
{
    size_t count = 0u;
    for (size_t i = 0u; i < GP100_PATCH_EXPRESSION_LINKS; ++i) {
        count += read_link(preset, i, &links[count]);
    }
    return count;
}

/* The block that the toe switch turns on and off: the byte holds its link's number + 1. */
static bool toe_switches(const gp100_preset_record_t *preset, uint8_t id)
{
    gp100_patch_expression_t link;
    const uint8_t number = preset->bytes[EXP_START + EXP_FOOTSWITCH];
    return number != 0u && read_link(preset, number - 1u, &link) && link.block_id == id;
}

static void set_toe_switch(gp100_preset_record_t *preset, uint8_t id)
{
    gp100_patch_expression_t link;
    preset->bytes[EXP_START + EXP_FOOTSWITCH] = 0u;
    for (size_t i = GP100_PATCH_EXPRESSION_LINKS; i-- > 0u;) {
        if (read_link(preset, i, &link) && link.block_id == id) {
            preset->bytes[EXP_START + EXP_FOOTSWITCH] = (uint8_t)(i + 1u);
        }
    }
}

/* Stores the links one after the other, so that the first one is there when any is. The toe switch keeps its block. */
static void write_links(gp100_preset_record_t *preset, const gp100_patch_expression_t *links, size_t count)
{
    gp100_patch_expression_t switched;
    const uint8_t number = preset->bytes[EXP_START + EXP_FOOTSWITCH];
    const bool toe = number != 0u && read_link(preset, number - 1u, &switched);

    memset(&preset->bytes[EXP_START], 0,
           EXP_BYTES + (GP100_PATCH_EXPRESSION_LINKS - 1u) * EXP_MORE_BYTES);
    for (size_t i = 0u; i < count; ++i) {
        uint8_t *data = &preset->bytes[i == 0u ? EXP_START : EXP_MORE_START + (i - 1u) * EXP_MORE_BYTES];
        uint32_t ends[2];

        memcpy(&ends[0], &links[i].heel, sizeof(ends[0]));
        memcpy(&ends[1], &links[i].toe, sizeof(ends[1]));
        if (i == 0u) {
            data[0] = EXP_TAG;
            data[EXP_BLOCK_ID] = links[i].block_id;
            data[2] = links[i].parameter;
            data += EXP_HEEL;
        } else {
            data[0] = links[i].block_id | EXP_MORE_LINKED;
            data[1] = links[i].parameter;
            data += 2;
        }
        write_word(data, ends[0]);
        write_word(data + 4, ends[1]);
    }
    if (toe) {
        set_toe_switch(preset, switched.block_id);
    }
}

static bool expression_targets(const gp100_preset_record_t *preset, uint8_t id)
{
    gp100_patch_expression_t link;
    for (size_t i = 0u; i < GP100_PATCH_EXPRESSION_LINKS; ++i) {
        if (read_link(preset, i, &link) && link.block_id == id) {
            return true;
        }
    }
    return false;
}

/* A cabinet's places behind VOL can hold anything in presets from before it had more knobs (converted Valeton files: 65535
 * and the like), some of it possible by chance. One value that no knob can have gives it away: then none of them counts. */
static void drop_cabinet_leftovers(gp100_patch_block_t *block)
{
    gp100_parameter_rule_t rule;

    for (size_t knob = GP100_CABINET_LOW_CUT; knob < GP100_CABINET_PARAMETER_COUNT; ++knob) {
        if (gp100_effect_parameter_rule(GP100_EFFECT_CABINET, block->algorithm, knob, block->parameters, &rule) &&
            !(block->parameters[rule.storage_slot] >= rule.minimum &&
              block->parameters[rule.storage_slot] <= rule.maximum)) {
            memset(&block->parameters[1u + GP100_CABINET_LOW_CUT], 0,
                   (GP100_CABINET_PARAMETER_COUNT - 1u) * sizeof(block->parameters[0]));
            return;
        }
    }
}

static bool read_block(const gp100_preset_record_t *preset, uint8_t id,
                       gp100_patch_block_t *block)
{
    uint32_t knobs[GP100_PARAMETERS_PER_FAMILY] = {0};
    unsigned family_byte;
    unsigned flags;
    uint32_t algorithm_id;
    if (!is_packed(preset)) {
        if (id >= GP100_PATCH_V1_BLOCKS) {
            return false;
        }
        const uint8_t *record = &preset->bytes[block_offset(id)];
        if (record[0] == 0u || (record[1] & ~7u) != 0u) {
            return false;
        }
        family_byte = record[0];
        flags = record[1];
        algorithm_id = read_word(record + BLOCK_ALGORITHM);
        for (size_t i = 0; i < GP100_PARAMETERS_PER_FAMILY; ++i) {
            knobs[i] = read_word(record + BLOCK_PARAMETERS + 4u * i);
        }
    } else {
        const size_t offset = packed_at_id(preset, id);
        if (offset == 0u) {
            return false;
        }
        const uint8_t *record = &preset->bytes[offset];
        family_byte = record[0] & 15u;
        flags = record[1] & 7u;
        algorithm_id = read_word(record + 2);
        const uint8_t *at = record + PACKED_HEADER;
        for (size_t i = 0; i < (size_t)(record[0] >> 4); ++i) {
            const unsigned word = (unsigned)at[0] | (unsigned)at[1] << 8;
            if (word == KNOB_FLOAT) {
                knobs[i] = read_word(at + 2);
                at += 6;
            } else {
                const float value = knob_value(word);
                memcpy(&knobs[i], &value, sizeof(value));
                at += 2;
            }
        }
    }
    const gp100_effect_family_t family = (gp100_effect_family_t)(family_byte - 1u);
    const int algorithm = gp100_effect_algorithm_index(family, algorithm_id);
    *block = (gp100_patch_block_t){
        .id = id, .family = family,
        .algorithm = algorithm < 0 ? GP100_PATCH_UNKNOWN_ALGORITHM : (uint16_t)algorithm,
        .enabled = (flags & 1u) != 0u,
        .footswitches = (uint8_t)(flags >> 1)
    };
    if (block->footswitches == 0u && toe_switches(preset, id)) {
        block->footswitches = GP100_PATCH_FOOTSWITCH_EXP;
    }
    if (block->algorithm == GP100_PATCH_UNKNOWN_ALGORITHM) {
        return true; /* Leave model ID and parameter words opaque in the record. */
    }
    for (size_t i = 0; i < GP100_PARAMETERS_PER_FAMILY; ++i) {
        memcpy(&block->parameters[i], &knobs[i], sizeof(knobs[i]));
        if (!isfinite(block->parameters[i])) {
            return false;
        }
    }
    if (family == GP100_EFFECT_CABINET) {
        drop_cabinet_leftovers(block);
    }
    return true;
}

bool gp100_patch_block_at(const gp100_preset_record_t *preset, size_t position,
                          gp100_patch_block_t *block)
{
    if (block == NULL || position >= gp100_patch_count(preset) ||
        position >= GP100_PATCH_MAX_BLOCKS) {
        return false;
    }
    if (!is_packed(preset)) {
        return position < GP100_PATCH_V1_BLOCKS &&
               read_block(preset, preset->bytes[CHAIN_ORDER + position], block);
    }
    const size_t offset = packed_at_position(preset, position);
    return offset != 0u && packed_length(preset, offset) != 0u &&
           read_block(preset, preset->bytes[offset + 1u] >> 3, block);
}

bool gp100_patch_expression_at(const gp100_preset_record_t *preset, size_t index,
                                gp100_patch_expression_t *assignment,
                                gp100_patch_block_t *block)
{
    gp100_patch_block_t target;
    gp100_patch_expression_t value;
    if (!gp100_patch_is_native(preset) || !read_link(preset, index, &value) ||
        !read_block(preset, value.block_id, &target)) {
        return false;
    }
    const size_t count = target.algorithm == GP100_PATCH_UNKNOWN_ALGORITHM
        ? GP100_PARAMETERS_PER_FAMILY : gp100_effect_parameter_count(target.family, target.algorithm);
    if (value.parameter >= count || !isfinite(value.heel) || !isfinite(value.toe)) {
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

bool gp100_patch_expression_get(const gp100_preset_record_t *preset,
                                 gp100_patch_expression_t *assignment,
                                 gp100_patch_block_t *block)
{
    for (size_t i = 0u; i < GP100_PATCH_EXPRESSION_LINKS; ++i) {
        if (gp100_patch_expression_at(preset, i, assignment, block)) {
            return true;
        }
    }
    return false;
}

size_t gp100_patch_expression_find(const gp100_preset_record_t *preset, uint8_t block_id, uint8_t parameter)
{
    gp100_patch_expression_t link;
    size_t i = 0u;
    for (; i < GP100_PATCH_EXPRESSION_LINKS; ++i) {
        if (gp100_patch_expression_at(preset, i, &link, NULL) && link.block_id == block_id &&
            (link.parameter == parameter || parameter == GP100_PATCH_ANY_KNOB)) {
            break;
        }
    }
    return i;
}

/* Which kinds of link stay: all but the one at `index` (none = past the end), those of block `id`, and those onto one knob. */
static void drop_links(gp100_preset_record_t *preset, size_t index, uint8_t id, uint8_t parameter)
{
    gp100_patch_expression_t links[GP100_PATCH_EXPRESSION_LINKS];
    const size_t count = read_links(preset, links);
    size_t kept = 0u;
    for (size_t i = 0u; i < count; ++i) {
        const bool matches = links[i].block_id == id &&
            (parameter == GP100_PATCH_ANY_KNOB || links[i].parameter == parameter);
        if (i != index && !matches) {
            links[kept++] = links[i];
        }
    }
    if (kept != count) {
        write_links(preset, links, kept);
        if (kept == 0u) {
            (void)gp100_preset_set_expression_pedal_target(preset, GP100_EXPRESSION_PEDAL_VOLUME);
        }
    }
}

bool gp100_patch_expression_set_at(gp100_preset_record_t *preset, size_t index,
                                   const gp100_patch_expression_t *assignment)
{
    if (!gp100_patch_is_native(preset)) {
        return false;
    }
    const gp100_preset_record_t before = *preset;
    if (assignment == NULL) {
        drop_links(preset, index, NO_BLOCK, GP100_PATCH_ANY_KNOB);
    } else {
        gp100_patch_block_t block;
        gp100_parameter_rule_t rule;
        gp100_patch_expression_t links[GP100_PATCH_EXPRESSION_LINKS];
        if (!read_block(preset, assignment->block_id, &block) ||
            !gp100_effect_parameter_rule(block.family, block.algorithm,
                 assignment->parameter, block.parameters, &rule) ||
            !(assignment->heel >= rule.minimum && assignment->heel <= rule.maximum) ||
            !(assignment->toe >= rule.minimum && assignment->toe <= rule.maximum)) {
            return false;
        }
        if (block.family == GP100_EFFECT_CABINET && assignment->parameter == GP100_CABINET_SECOND) {
            return false;       /* every step loads another cabinet with the sound stopped */
        }
        size_t count = read_links(preset, links);
        if (count == 0u) {
            (void)gp100_preset_set_expression_pedal_target(preset, GP100_EXPRESSION_PEDAL_VOLUME);
        }
        index = index < count ? index : count;
        /* A knob has one link: another one onto the same knob makes room. */
        for (size_t i = 0u; i < count; ++i) {
            if (i != index && links[i].block_id == assignment->block_id && links[i].parameter == assignment->parameter) {
                memmove(&links[i], &links[i + 1u], (count - i - 1u) * sizeof(links[0]));
                --count;
                index -= i < index;
                break;
            }
        }
        if (index >= GP100_PATCH_EXPRESSION_LINKS) {
            return false;
        }
        links[index] = *assignment;
        write_links(preset, links, index == count ? count + 1u : count);
        /* A cabinet's knob that the pedal can move is charged also while it is at 0. */
        const unsigned cpu = gp100_patch_chain_cpu(preset);
        if (cpu > gp100_patch_cpu_budget() && cpu > gp100_patch_chain_cpu(&before)) {
            *preset = before;
            return false;
        }
    }
    gp100_preset_update_crc(preset);
    return true;
}

bool gp100_patch_expression_clear_block(gp100_preset_record_t *preset, uint8_t block_id)
{
    if (!gp100_patch_is_native(preset)) {
        return false;
    }
    drop_links(preset, GP100_PATCH_EXPRESSION_LINKS, block_id, GP100_PATCH_ANY_KNOB);
    gp100_preset_update_crc(preset);
    return true;
}

bool gp100_patch_expression_set(gp100_preset_record_t *preset,
                                const gp100_patch_expression_t *assignment)
{
    if (assignment != NULL) {
        return gp100_patch_expression_set_at(preset, 0u, assignment);
    }
    if (!gp100_patch_is_native(preset)) {
        return false;
    }
    write_links(preset, NULL, 0u);
    (void)gp100_preset_set_expression_pedal_target(preset, GP100_EXPRESSION_PEDAL_VOLUME);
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
    const bool assigned = gp100_patch_expression_get(preset, NULL, NULL);
    bool switched = false;
    for (size_t i = 0u; i < GP100_PATCH_EXPRESSION_LINKS && !switched; ++i) {
        switched = gp100_patch_expression_at(preset, i, NULL, &block) && block.footswitches == GP100_PATCH_FOOTSWITCH_EXP;
    }
    if (!assigned && mode == GP100_EXPRESSION_PEDAL_EFFECT) {
        mode = GP100_EXPRESSION_PEDAL_VOLUME;
    }
    if (!gp100_preset_expression_pedal_target(preset, &previous) ||
        !gp100_preset_set_expression_pedal_target(preset, mode)) {
        return false;
    }
    if (switched && previous != mode) {
        uint8_t *flags = flags_byte(preset, block.id);
        if (flags != NULL) {
            *flags ^= 1u;
        }
    }
    return true;
}

static uint8_t block_flags(const gp100_patch_block_t *block)
{
    return (uint8_t)(((block->footswitches & (GP100_PATCH_FOOTSWITCH_EXP - 1u)) << 1) |
                     block->enabled);
}

/* Knob slots the effect declares: the packed layout always stores at least these, so turning a knob never
 * makes the preset longer. */
static size_t declared_slots(gp100_effect_family_t family, int algorithm)
{
    size_t slots = 0u;
    if (algorithm < 0) {
        return 0u;
    }
    for (size_t i = 0; i < gp100_effect_parameter_count(family, (size_t)algorithm); ++i) {
        uint8_t slot;
        if (gp100_effect_parameter_storage_slot(family, (size_t)algorithm, i, &slot) && slot + 1u > slots) {
            slots = slot + 1u;
        }
    }
    return slots;
}

static void float_bits(const gp100_patch_block_t *block, uint32_t knobs[GP100_PARAMETERS_PER_FAMILY])
{
    memcpy(knobs, block->parameters, sizeof(block->parameters));
}

/* Encodes a block for the packed layout; exact values unless that does not fit into `room` bytes. */
static size_t encode_fitting(uint8_t out[PACKED_BLOCK_MAX], unsigned family_byte, unsigned flags, unsigned id,
                             uint32_t algorithm, const uint32_t knobs[GP100_PARAMETERS_PER_FAMILY], size_t room)
{
    const gp100_effect_family_t family = (gp100_effect_family_t)(family_byte - 1u);
    const size_t minimum = declared_slots(family, gp100_effect_algorithm_index(family, algorithm));
    size_t length = packed_encode(out, family_byte, flags, id, algorithm, knobs, minimum, true);
    if (length > room) {
        length = packed_encode(out, family_byte, flags, id, algorithm, knobs, minimum, false);
    }
    if (length > room) {
        /* A cabinet stored before it had more knobs: those at 0 at its end stay out. */
        length = packed_encode(out, family_byte, flags, id, algorithm, knobs, 0u, true);
    }
    if (length > room) {
        length = packed_encode(out, family_byte, flags, id, algorithm, knobs, 0u, false);
    }
    return length <= room ? length : 0u;
}

/* Writes an existing block. False = the packed layout has no room for it. */
static bool write_block(gp100_preset_record_t *preset,
                         const gp100_patch_block_t *block, uint32_t algorithm)
{
    if (!is_packed(preset)) {
        uint8_t *record = &preset->bytes[block_offset(block->id)];
        record[0] = (uint8_t)block->family + 1u;
        record[1] = block_flags(block);
        write_word(record + BLOCK_ALGORITHM, algorithm);
        for (size_t i = 0; i < GP100_PARAMETERS_PER_FAMILY; ++i) {
            uint32_t bits;
            memcpy(&bits, &block->parameters[i], sizeof(bits));
            write_word(record + BLOCK_PARAMETERS + 4u * i, bits);
        }
        return true;
    }
    const size_t offset = packed_at_id(preset, block->id);
    const size_t used = packed_at_position(preset, gp100_patch_count(preset));
    if (offset == 0u || used == 0u) {
        return false;
    }
    const size_t old_length = packed_length(preset, offset);
    uint8_t data[PACKED_BLOCK_MAX];
    uint32_t knobs[GP100_PARAMETERS_PER_FAMILY];
    float_bits(block, knobs);
    const size_t length = encode_fitting(data, (unsigned)block->family + 1u, block_flags(block), block->id,
                                         algorithm, knobs, CHAIN_END - used + old_length);
    return length != 0u && packed_splice(preset, offset, old_length, data, length);
}

/* Version 1 (8 blocks) -> packed, keeping the block ids. False = it does not fit. */
static bool pack_chain(gp100_preset_record_t *preset)
{
    const gp100_preset_record_t source = *preset;
    size_t offset = PACKED_START;
    memset(&preset->bytes[PACKED_START], 0, PACKED_BYTES);
    preset->bytes[CHAIN_HEADER] = CHAIN_VERSION_PACKED;
    for (size_t i = 0; i < gp100_patch_count(&source); ++i) {
        const uint8_t id = source.bytes[CHAIN_ORDER + i];
        if (id >= GP100_PATCH_V1_BLOCKS) {
            return false;
        }
        const uint8_t *record = &source.bytes[block_offset(id)];
        if (record[0] == 0u || record[0] > GP100_EFFECT_FAMILY_COUNT) {
            return false;
        }
        uint32_t knobs[GP100_PARAMETERS_PER_FAMILY];
        for (size_t k = 0; k < GP100_PARAMETERS_PER_FAMILY; ++k) {
            knobs[k] = read_word(record + BLOCK_PARAMETERS + 4u * k);
        }
        uint8_t data[PACKED_BLOCK_MAX];
        const size_t length = encode_fitting(data, record[0], record[1] & 7u, id,
                                             read_word(record + BLOCK_ALGORITHM), knobs, CHAIN_END - offset);
        if (length == 0u) {
            return false;
        }
        memcpy(&preset->bytes[offset], data, length);
        offset += length;
    }
    return true;
}

/* Packed (8 blocks or fewer) -> version 1. The ids become the signal positions 0..count-1. */
static bool unpack_chain(gp100_preset_record_t *preset)
{
    const gp100_preset_record_t source = *preset;
    const size_t count = gp100_patch_count(&source);
    size_t offset = PACKED_START;
    if (count > GP100_PATCH_V1_BLOCKS) {
        return false;
    }
    memset(&preset->bytes[PACKED_START], 0, PACKED_BYTES);
    memset(&preset->bytes[MIDI_SWITCH_START], 0, GP100_PATCH_MAX_BLOCKS / 2u);
    preset->bytes[CHAIN_HEADER] = CHAIN_VERSION;
    for (size_t i = 0; i < count; ++i) {
        const size_t length = packed_length(&source, offset);
        if (length == 0u) {
            return false;
        }
        const uint8_t *data = &source.bytes[offset];
        uint8_t *record = &preset->bytes[block_offset(i)];
        preset->bytes[CHAIN_ORDER + i] = (uint8_t)i;
        record[0] = data[0] & 15u;
        record[1] = data[1] & 7u;
        write_midi_switch(preset, (unsigned)i, read_midi_switch(&source, data[1] >> 3));
        memcpy(record + BLOCK_ALGORITHM, data + 2, 4u);
        const uint8_t *at = data + PACKED_HEADER;
        for (size_t k = 0; k < (size_t)(data[0] >> 4); ++k) {
            const unsigned word = (unsigned)at[0] | (unsigned)at[1] << 8;
            if (word == KNOB_FLOAT) {
                memcpy(record + BLOCK_PARAMETERS + 4u * k, at + 2, 4u);
                at += 6;
            } else {
                const float value = knob_value(word);
                uint32_t bits;
                memcpy(&bits, &value, sizeof(bits));
                write_word(record + BLOCK_PARAMETERS + 4u * k, bits);
                at += 2;
            }
        }
        /* Every link of the expression pedal follows its effect to the new id. */
        for (size_t k = 0u; k < GP100_PATCH_EXPRESSION_LINKS; ++k) {
            gp100_patch_expression_t link;
            if (read_link(&source, k, &link) && link.block_id == data[1] >> 3) {
                if (k == 0u) {
                    preset->bytes[EXP_START + EXP_BLOCK_ID] = (uint8_t)i;
                } else {
                    preset->bytes[EXP_MORE_START + (k - 1u) * EXP_MORE_BYTES] = (uint8_t)(i | EXP_MORE_LINKED);
                }
            }
        }
        offset += length;
    }
    return true;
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
 * Exceptions: Ping Pong counts the extra filter it runs from FdBk 73 up. Cabinet: an IR that keeps all 16 partitions; the
 * first cabinet of a chain (3.9) has its state in DTCM, the others (13.6) wait for SDRAM when other blocks have used the cache. User amp
 * profiles have a fixed conservative charge. NAM (tone3000 float kernel at 48.1 kHz, nam_rate.h): 30.0 units, 33.5 in its
 * worst block, in a full chain and with moving knobs. With USB audio 34.8 and 36.1, because the longest effect catches most
 * of the interrupts; charged 37 for that (with 35, one of six random chains at the USB limit reached 96.7 % of a block and
 * was late once). For all others the charge is the standalone cost; the USB audio limit is lower because of the USB interrupts. Only one NAM block per chain: its
 * ring buffers (116 KB) fill most of the free cacheable OCRAM (192 KB), and two networks would need 74 units.
 *
 * A cabinet's other knobs, measured 2026-12-27 on the pedal, alone and in chains of 4 and 6 effects: all four filters 0.9 to 1.3 units, the
 * second cabinet 0.7 to 1.2, the room 2.2 to 2.9 (3.1 behind another cabinet), everything at once 4.2 to 5.0 (5.5). */
static const gp100_patch_cabinet_cost_t s_cabinet_costs[] = {
    {1u << (1u + GP100_CABINET_LOW_CUT) | 1u << (1u + GP100_CABINET_HIGH_CUT) | 1u << (1u + GP100_CABINET_MIC) |
         1u << (1u + GP100_CABINET_DISTANCE), 1u},
    {1u << (1u + GP100_CABINET_SECOND), 1u},
    {1u << (1u + GP100_CABINET_ROOM), 3u},
};

const gp100_patch_cabinet_cost_t *gp100_patch_cabinet_costs(size_t *count)
{
    *count = sizeof(s_cabinet_costs) / sizeof(s_cabinet_costs[0]);
    return s_cabinet_costs;
}

static unsigned cabinet_knobs_cost(const float parameters[GP100_PARAMETERS_PER_FAMILY])
{
    unsigned cost = 0u;
    for (size_t i = 0u; i < sizeof(s_cabinet_costs) / sizeof(s_cabinet_costs[0]); ++i) {
        bool used = false;
        for (size_t slot = 0u; slot < GP100_PARAMETERS_PER_FAMILY; ++slot) {
            used |= (s_cabinet_costs[i].slots >> slot & 1u) != 0u && parameters[slot] != 0.0f;
        }
        cost += used ? s_cabinet_costs[i].cost : 0u;
    }
    return cost;
}

unsigned gp100_patch_second_cabinet(const gp100_effect_slot_state_t *slot)
{
    return gp100_cabinet_second_choice(slot->parameters[1u + GP100_CABINET_SECOND]);
}

static unsigned cpu_cost(const gp100_patch_block_t *block)
{
#if defined(GP100_NAM_UNLIMITED)
    if (block->family == GP100_EFFECT_PRE_FX && block->algorithm == GP100_PRE_FX_NAM) {
        return 0u;   /* test build: NAM blocks are never refused for their CPU use */
    }
#endif
    static const uint8_t pre_fx[] = {
        3, 4, 5, 2, 5, 4, 3, 2, 2, 6, 5, 4,
        9, 6, 3, 3, [GP100_PRE_FX_LIMITTER] = 3, [GP100_PRE_FX_OCTB] = 4,
        [GP100_PRE_FX_BALLS] = 6, [GP100_PRE_FX_ENVELOPE] = 3,
        [GP100_PRE_FX_STUDIO_COMP] = 3,
        [GP100_PRE_FX_NAM] = 37, [GP100_PRE_FX_C_WAH2] = 2,
    };
    static const uint8_t distortion[] = {
        14, 9, 7, 8, 9, 8, 9, 8, 9, 9, 10, 7,
        11, 10, 11, 7, 11, 5, 2, [GP100_DISTORTION_MUFF] = 15,
    };
    static const uint8_t amplifier[] = {
        6, 8, 7, 7, 9, 8, 5, 10, 10, 11, 6, 11,
        14, 10, 11, 10, 9, 8, 11, 13, 9, 12, 8, 12,
        9, 9, 10, 9, 8, 10, 8, 7, 12, 10, 10, 9,
        12, 10, 9, 9, 6, 3, 8, 3, 12, 4,
    };
    static const uint8_t noise_reduction[] = {
        2, 2,
    };
    static const uint8_t cabinet[] = {
        4,
    };
    static const uint8_t equalizer[] = {
        3, 3, 3,
    };
    static const uint8_t modulation[] = {
        5, 4, 3, 3, 3, 4, 3, 3, 2, 2, 2, 2, 5,
    };
    static const uint8_t delay[] = {
        8, 3, 5, 4, 4, 4, 4, 6, 5, 4, 6, 3, 14,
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

    unsigned user_slot;

    if (block->family == GP100_EFFECT_CABINET) {
        return cabinet[0] + cabinet_knobs_cost(block->parameters);
    }
    if (block->family == GP100_EFFECT_AMPLIFIER &&
        block->algorithm >= sizeof(amplifier)) {
        return 35u;
    }
    if (block->family == GP100_EFFECT_MODULATION && gp100_fx_slot_for_algorithm(block->algorithm, &user_slot)) {
        /* user effect slot: the cost is computed from the recipe in the slot (empty / refused = 1) */
        const unsigned cost = gp100_fx_slot_info(user_slot)->cost;
        return cost != 0u ? cost : 1u;
    }
    const gp100_extra_effect_t *extra = gp100_extra_effect(block->family, block->algorithm);
    if (extra != NULL) {
        return extra->cost;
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
    const unsigned cost = slot->family == GP100_EFFECT_CABINET && index != gp100_patch_fast_cabinet(slots)
        ? NEXT_CABINET_COST : gp100_patch_effect_cpu_cost(slot->family, slot->algorithm_index);
    return slot->family == GP100_EFFECT_CABINET ? cost + cabinet_knobs_cost(slot->parameters) : cost;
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
    gp100_patch_expression_t link;
    bool nam_seen = false;
    bool cabinet_seen = false;
    if (!gp100_patch_is_native(preset)) {
        return 0u;
    }
    for (size_t i = 0; i < gp100_patch_count(preset); ++i) {
        gp100_patch_block_t block;
        if (gp100_patch_block_at(preset, i, &block) && block.algorithm != GP100_PATCH_UNKNOWN_ALGORITHM) {
            for (size_t k = 0u; block.family == GP100_EFFECT_CABINET && k < GP100_PATCH_EXPRESSION_LINKS; ++k) {
                if (gp100_patch_expression_at(preset, k, &link, NULL) && link.block_id == block.id) {
                    block.parameters[link.parameter + 1u] = 1.0f;       /* the pedal turns it up at any time */
                }
            }
#if defined(GP100_NAM_UNLIMITED)
            cpu += cpu_cost(&block);
#else
            cpu += is_nam(&block) && nam_seen ? (unsigned)CPU_NEVER_FITS :
                block.family == GP100_EFFECT_CABINET && cabinet_seen
                    ? NEXT_CABINET_COST + cabinet_knobs_cost(block.parameters) : cpu_cost(&block);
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

/* The layout itself: every block whole and inside its area, ids unique, nothing left over. */
static bool packed_layout_valid(const gp100_preset_record_t *preset)
{
    const size_t count = gp100_patch_count(preset);
    size_t offset = PACKED_START;
    uint32_t seen = 0u;
    if (count <= GP100_PATCH_V1_BLOCKS || count > GP100_PATCH_MAX_BLOCKS) {
        return false;
    }
    for (size_t i = 0; i < count; ++i) {
        const size_t length = packed_length(preset, offset);
        if (length == 0u) {
            return false;
        }
        const unsigned id = preset->bytes[offset + 1u] >> 3;
        if ((seen & (UINT32_C(1) << id)) != 0u) {
            return false;
        }
        seen |= UINT32_C(1) << id;
        offset += length;
    }
    for (; offset < CHAIN_END; ++offset) {
        if (preset->bytes[offset] != 0u) {
            return false;
        }
    }
    return true;
}

/* A packed chain as OpenGP100 0.11 to 0.17 of DmytroNikitchenko's fork stored it. It has the same version number. A block is
 *   byte 0   id (5 bits), enabled (bit 5), footswitches (bits 6 and 7)
 *   byte 1   family + 1 (4 bits), number of values (4 bits)
 *   byte 2   index in groups[] of the upper 24 bits of the algorithm id
 *   byte 3   the lower 8 bits of the algorithm id
 *   values   u16 le each: 10 x value + 10000 */
static bool all_effects_known(const gp100_preset_record_t *preset)
{
    for (size_t i = 0; i < gp100_patch_count(preset); ++i) {
        gp100_patch_block_t block;
        if (!gp100_patch_block_at(preset, i, &block) || block.algorithm == GP100_PATCH_UNKNOWN_ALGORITHM) {
            return false;
        }
    }
    return true;
}

bool gp100_patch_import(gp100_preset_record_t *preset)
{
    static const uint32_t groups[] = {
        0x00000000u, 0x01000000u, 0x03000000u, 0x04000000u, 0x05000000u, 0x07000000u, 0x08000000u,
        0x0a000000u, 0x0a100000u, 0x0b000000u, 0x0c000000u, 0x0f000000u, 0x4f470000u,
    };
    static gp100_preset_record_t next;           /* off the stack; main loop only */
    const size_t count = gp100_patch_count(preset);
    size_t from = PACKED_START;
    size_t to = PACKED_START;
    uint32_t seen = 0u;

    if (!gp100_patch_is_native(preset) || !is_packed(preset) || count <= GP100_PATCH_V1_BLOCKS ||
        count > GP100_PATCH_MAX_BLOCKS || (packed_layout_valid(preset) && all_effects_known(preset))) {
        return false;
    }
    next = *preset;
    memset(&next.bytes[PACKED_START], 0, PACKED_BYTES);
    for (size_t i = 0; i < count; ++i) {
        const uint8_t *record = &preset->bytes[from];
        if (from + 4u > CHAIN_END || from + 4u + 2u * (size_t)(record[1] >> 4) > CHAIN_END) {
            return false;
        }
        const unsigned id = record[0] & 31u;
        const unsigned family_byte = record[1] & 15u;
        const size_t values = record[1] >> 4;
        const gp100_effect_family_t family = (gp100_effect_family_t)(family_byte - 1u);
        if ((seen & (UINT32_C(1) << id)) != 0u || family_byte == 0u || family_byte > GP100_EFFECT_FAMILY_COUNT ||
            values > GP100_PARAMETERS_PER_FAMILY || record[2] >= sizeof(groups) / sizeof(groups[0]) ||
            gp100_effect_algorithm_index(family, groups[record[2]] | record[3]) < 0) {
            return false;
        }
        seen |= UINT32_C(1) << id;
        uint32_t knobs[GP100_PARAMETERS_PER_FAMILY] = {0};
        for (size_t k = 0; k < values; ++k) {
            const float value = (float)((int32_t)(record[4u + 2u * k] | record[5u + 2u * k] << 8) - 10000) / 10.0f;
            memcpy(&knobs[k], &value, sizeof(value));
        }
        const uint32_t algorithm = groups[record[2]] | record[3];
        const unsigned flags = record[0] >> 6 << 1 | (record[0] >> 5 & 1u);
        uint8_t data[PACKED_BLOCK_MAX];
        const size_t room = CHAIN_END - to - (count - 1u - i) * PACKED_HEADER;
        size_t length = encode_fitting(data, family_byte, flags, id, algorithm, knobs, room);
        if (length == 0u) {
            /* This format takes two bytes more for a block: knobs at 0 at the end of a block are then left out. */
            length = packed_encode(data, family_byte, flags, id, algorithm, knobs, 0u, false);
            if (length > room) {
                return false;
            }
        }
        memcpy(&next.bytes[to], data, length);
        to += length;
        from += 4u + 2u * values;
    }
    for (; from < CHAIN_END; ++from) {
        if (preset->bytes[from] != 0u) {
            return false;
        }
    }
    gp100_preset_update_crc(&next);
    *preset = next;
    return true;
}

static gp100_patch_result_t validate_chain(const gp100_preset_record_t *preset)
{
    if (!gp100_patch_is_native(preset) ||
        (preset->bytes[CHAIN_HEADER] != CHAIN_VERSION && !is_packed(preset)) ||
        (is_packed(preset) ? !packed_layout_valid(preset)
                           : gp100_patch_count(preset) > GP100_PATCH_V1_BLOCKS)) {
        return GP100_PATCH_INVALID;
    }
    size_t memory = 0;
    uint32_t seen = 0u;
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
    for (size_t id = 0; !is_packed(preset) && id < GP100_PATCH_V1_BLOCKS; ++id) {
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
    uint32_t used_ids = 0u;
    for (size_t i = 0; i < count; ++i) {
        gp100_patch_block_t other;
        if (!gp100_patch_block_at(preset, i, &other)) {
            return GP100_PATCH_INVALID;
        }
        used_ids |= UINT32_C(1) << other.id;
    }
    while ((used_ids & (UINT32_C(1) << block.id)) != 0u) {
        ++block.id;
    }
    gp100_preset_record_t candidate = *preset;
    if (!is_packed(&candidate) && count < GP100_PATCH_V1_BLOCKS) {
        uint8_t *order = &candidate.bytes[CHAIN_ORDER + position];
        memmove(order + 1, order, count - position);
        *order = block.id;
        ++candidate.bytes[CHAIN_COUNT];
        (void)write_block(&candidate, &block, algorithm_id);
        return commit_candidate(preset, &candidate);
    }
    if (!is_packed(&candidate) && !pack_chain(&candidate)) {
        return GP100_PATCH_FULL;
    }
    const size_t offset = packed_at_position(&candidate, position);
    const size_t end = packed_at_position(&candidate, count);
    if (offset == 0u || end == 0u) {
        return GP100_PATCH_INVALID;
    }
    uint8_t data[PACKED_BLOCK_MAX];
    uint32_t knobs[GP100_PARAMETERS_PER_FAMILY];
    float_bits(&block, knobs);
    const size_t length = encode_fitting(data, (unsigned)family + 1u, block_flags(&block), block.id,
                                         algorithm_id, knobs, CHAIN_END - end);
    if (length == 0u || !packed_splice(&candidate, offset, 0u, data, length)) {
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
    (void)gp100_patch_expression_clear_block(&candidate, block.id);
    if (!write_block(&candidate, &block, algorithm_id)) {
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
    if (!is_packed(preset)) {
        uint8_t *order = &preset->bytes[CHAIN_ORDER + position];
        memmove(order, order + 1, gp100_patch_count(preset) - position - 1u);
        --preset->bytes[CHAIN_COUNT];
        preset->bytes[CHAIN_ORDER + gp100_patch_count(preset)] = 0u;
        (void)gp100_patch_expression_clear_block(preset, block.id);
        memset(&preset->bytes[block_offset(block.id)], 0, BLOCK_SIZE);
        write_midi_switch(preset, block.id, 0u);
        gp100_preset_update_crc(preset);
        return true;
    }
    gp100_preset_record_t candidate = *preset;
    (void)gp100_patch_expression_clear_block(&candidate, block.id);
    const size_t offset = packed_at_position(&candidate, position);
    if (offset == 0u ||
        !packed_splice(&candidate, offset, packed_length(&candidate, offset), NULL, 0u)) {
        return false;
    }
    --candidate.bytes[CHAIN_COUNT];
    write_midi_switch(&candidate, block.id, 0u);
    if (gp100_patch_count(&candidate) <= GP100_PATCH_V1_BLOCKS && !unpack_chain(&candidate)) {
        return false;
    }
    gp100_preset_update_crc(&candidate);
    *preset = candidate;
    return true;
}

bool gp100_patch_move(gp100_preset_record_t *preset, size_t from, size_t to)
{
    const size_t count = gp100_patch_count(preset);
    if (count > GP100_PATCH_MAX_BLOCKS || from >= count || to >= count) {
        return false;
    }
    if (!is_packed(preset)) {
        if (count > GP100_PATCH_V1_BLOCKS) {
            return false;
        }
        uint8_t *order = &preset->bytes[CHAIN_ORDER];
        const uint8_t id = order[from];
        if (from < to) {
            memmove(order + from, order + from + 1u, to - from);
        } else if (from > to) {
            memmove(order + to + 1u, order + to, from - to);
        }
        order[to] = id;
    } else if (from != to) {
        uint8_t data[PACKED_BLOCK_MAX];
        const size_t offset = packed_at_position(preset, from);
        const size_t length = offset != 0u ? packed_length(preset, offset) : 0u;
        const size_t end = packed_at_position(preset, count);
        if (length == 0u || length > sizeof(data) || end == 0u) {
            return false;
        }
        memcpy(data, &preset->bytes[offset], length);
        /* Close the gap, then open one in front of the block that is now at `to`. */
        memmove(&preset->bytes[offset], &preset->bytes[offset + length], end - offset - length);
        size_t target = PACKED_START;
        for (size_t i = 0; i < to; ++i) {
            target += packed_length(preset, target);
        }
        memmove(&preset->bytes[target + length], &preset->bytes[target], end - length - target);
        memcpy(&preset->bytes[target], data, length);
    }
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
    if (!is_packed(preset) && block->id >= GP100_PATCH_V1_BLOCKS) {
        return false;
    }
    const bool linked = expression_targets(preset, block->id);
    if (block->footswitches == GP100_PATCH_FOOTSWITCH_EXP && !linked) {
        return false;
    }
    const size_t packed = is_packed(preset) ? packed_at_id(preset, block->id) : 0u;
    if (is_packed(preset) && packed == 0u) {
        return false;
    }
    uint8_t *record = &preset->bytes[is_packed(preset) ? packed : block_offset(block->id)];
    const unsigned family_byte = is_packed(preset) ? record[0] & 15u : record[0];
    if (family_byte == 0u || family_byte != (unsigned)block->family + 1u) {
        return false;
    }
    const uint32_t saved_algorithm = read_word(record + (is_packed(preset) ? 2 : BLOCK_ALGORITHM));
    if (block->algorithm == GP100_PATCH_UNKNOWN_ALGORITHM) {
        if (gp100_effect_algorithm_index(block->family, saved_algorithm) >= 0) {
            return false;
        }
        record[1] = (uint8_t)((record[1] & ~7u) | block_flags(block));
    } else {
        uint32_t algorithm;
        if (!gp100_effect_algorithm_id(block->family, block->algorithm, &algorithm) ||
            saved_algorithm != algorithm) {
            return false;
        }
        for (size_t i = 0; i < GP100_PARAMETERS_PER_FAMILY; ++i) {
            if (!isfinite(block->parameters[i])) {
                return false;
            }
        }
        if (!write_block(preset, block, algorithm)) {
            return false;
        }
    }
    if (block->footswitches == GP100_PATCH_FOOTSWITCH_EXP) {
        set_toe_switch(preset, block->id);
    } else if (toe_switches(preset, block->id)) {
        preset->bytes[EXP_START + EXP_FOOTSWITCH] = 0u;
    }
    gp100_preset_update_crc(preset);
    return true;
}

gp100_patch_result_t gp100_patch_turn(gp100_preset_record_t *preset, const gp100_patch_block_t *block)
{
    gp100_preset_record_t candidate = *preset;
    if (!gp100_patch_update(&candidate, block)) {
        return GP100_PATCH_INVALID;
    }
    return commit_candidate(preset, &candidate);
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
            uint8_t *flags = flags_byte(preset, block.id);
            if (flags != NULL) {
                *flags ^= 1u;
                changed = true;
            }
        }
    }
    if (changed) {
        gp100_preset_update_crc(preset);
    }
    return changed;
}

unsigned gp100_patch_midi_switch(const gp100_preset_record_t *preset, uint8_t block_id)
{
    return gp100_patch_is_native(preset) && block_id < GP100_PATCH_MAX_BLOCKS ? read_midi_switch(preset, block_id) : 0u;
}

bool gp100_patch_set_midi_switch(gp100_preset_record_t *preset, uint8_t block_id, unsigned midi_switch)
{
    gp100_patch_block_t block;
    if (!gp100_patch_is_native(preset) || block_id >= GP100_PATCH_MAX_BLOCKS || midi_switch > GP100_PATCH_MIDI_SWITCHES ||
        !read_block(preset, block_id, &block)) {
        return false;
    }
    write_midi_switch(preset, block_id, midi_switch);
    gp100_preset_update_crc(preset);
    return true;
}

bool gp100_patch_apply_midi_switch(gp100_preset_record_t *preset, unsigned midi_switch, bool enabled)
{
    bool changed = false;
    if (!gp100_patch_is_native(preset) || midi_switch == 0u || midi_switch > GP100_PATCH_MIDI_SWITCHES) {
        return false;
    }
    for (size_t i = 0; i < gp100_patch_count(preset); ++i) {
        gp100_patch_block_t block;
        if (gp100_patch_block_at(preset, i, &block) && block.enabled != enabled &&
            read_midi_switch(preset, block.id) == midi_switch) {
            uint8_t *flags = flags_byte(preset, block.id);
            if (flags != NULL) {
                *flags ^= 1u;
                changed = true;
            }
        }
    }
    if (changed) {
        gp100_preset_update_crc(preset);
    }
    return changed;
}

size_t gp100_patch_modulation_usage(bool (*load)(void *context, uint16_t position, gp100_preset_record_t *preset),
                                    uint16_t count, uint16_t algorithm, uint16_t *positions, size_t capacity)
{
    static gp100_preset_record_t preset __attribute__((section(".sdram_bss"), aligned(4)));
    size_t found = 0u;

    for (uint16_t position = 0u; position < count && found < capacity; ++position) {
        if (!load(NULL, position, &preset) || !gp100_patch_is_native(&preset)) {
            continue;
        }
        for (size_t i = 0u; i < gp100_patch_count(&preset); ++i) {
            gp100_patch_block_t block;
            if (gp100_patch_block_at(&preset, i, &block) && block.family == GP100_EFFECT_MODULATION &&
                block.algorithm == algorithm) {
                positions[found++] = position;
                break;
            }
        }
    }
    return found;
}
