#include "audio/effects/builder/fx_recipes.h"
#include "audio/effects/builder/fx_slots.h"
#include "audio/effects/effect_catalog.h"
#include "audio/effects/effect_processor.h"
#include "fx_switch_blob.h"
#include "storage/factory_reset_plan.h"
#include "storage/fx_slot_store.h"
#include "storage/patch_chain.h"
#include "storage/preset_record.h"
#include "ui/screens/edit_screen.h"
#include "ui/screens/effect_picker.h"

#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <string.h>

/* tests/data/chorus.ogfx compiled (tests/test_fxbuilder.py checks this copy): LFO -> DELAY (with its own 128 KB ring) -> MIX */
static const uint8_t CHORUS[] = {
    0x4f, 0x47, 0x46, 0x58, 0x01, 0x00, 0x01, 0x00, 0xc4, 0x00, 0x00, 0x00, 0x9b, 0x63, 0xfc, 0x5b, 0x01, 0x01, 0x0f, 0x00, 0x06, 0x06, 0x43, 0x68, 0x6f, 0x72, 0x75, 0x73, 0x06, 0x43, 0x68, 0x6f, 0x72, 0x75, 0x73, 0x02, 0x01, 0x37, 0x00, 0x03, 0x04, 0x52, 0x61, 0x74, 0x65, 0x01, 0xcd, 0xcc, 0xcc, 0x3d, 0x00, 0x00, 0xa0, 0x40, 0xcd, 0xcc, 0x4c, 0x3f, 0x05, 0x44, 0x65, 0x70, 0x74, 0x68, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0xc6, 0x42, 0x00, 0x00, 0x48, 0x42, 0x03, 0x4d, 0x69, 0x78, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0xc6, 0x42, 0x00, 0x00, 0x48, 0x42, 0x03, 0x01, 0x39, 0x00, 0x03, 0x02, 0x01, 0xff, 0xff, 0x01, 0x02, 0x01, 0x01, 0x00, 0x00, 0x80, 0x3f, 0x07, 0x01, 0x00, 0x01, 0x03, 0xff, 0x04, 0x00, 0x00, 0x00, 0x40, 0x41, 0x01, 0x00, 0x00, 0x00, 0x00, 0x02, 0x00, 0x00, 0xc0, 0x40, 0x03, 0x00, 0x00, 0x80, 0x3f, 0x04, 0x01, 0x00, 0x03, 0x00, 0xff, 0x02, 0x00, 0x00, 0x00, 0x80, 0x3f, 0x01, 0x00, 0x00, 0x00, 0x3f, 0x04, 0x01, 0x25, 0x00, 0x03, 0x00, 0x00, 0x00, 0x02, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x01, 0x01, 0x02, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x40, 0x41, 0x02, 0x02, 0x01, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x80, 0x3f
};

static uint8_t flash[GP100_FX_SLOT_COUNT][GP100_FX_SLOT_BYTES];

static const uint8_t *reader(uint8_t slot, size_t *size)
{
    if (slot >= GP100_FX_SLOT_COUNT) return NULL;
    *size = GP100_FX_SLOT_BYTES;
    return flash[slot];
}

static void reseal(uint8_t *blob, size_t n)
{
    uint32_t crc;
    memset(blob + 12, 0, 4u);
    crc = gp100_crc32(blob, n);
    memcpy(blob + 12, &crc, 4u);
}

static void put(unsigned slot, const uint8_t *blob, size_t n)
{
    memset(flash[slot], 0xff, GP100_FX_SLOT_BYTES);
    memcpy(flash[slot], blob, n);
    gp100_fx_slots_changed();
}

static size_t picker_user_count(const char *name)
{
    size_t n = 0u;
    for (size_t i = 0u; i < gp100_effect_picker_count(GP100_EFFECT_GROUP_USER); ++i) {
        gp100_picker_effect_t e;
        assert(gp100_effect_picker_at(GP100_EFFECT_GROUP_USER, i, &e));
        if (e.family == GP100_EFFECT_MODULATION && e.algorithm >= GP100_MODULATION_USER_FX &&
            (name == NULL || strcmp(gp100_effect_algorithm_name(e.family, e.algorithm), name) == 0)) ++n;
    }
    return n;
}

static float energy_diff(const float *a, const float *b, size_t n)
{
    float d = 0.0f;
    for (size_t i = 0u; i < n; ++i) d += fabsf(a[i] - b[i]);
    return d;
}

static void test_reset_plans_keep_slots(void)
{
    uint32_t address;
    for (size_t step = 0u; gp100_factory_reset_sector_address(step, &address); ++step) {
        assert(address < GP100_FX_SLOT_BASE || address >= GP100_FX_SLOT_END);
    }
    for (size_t step = 0u; gp100_full_user_reset_sector_address(step, &address); ++step) {
        assert(address < GP100_FX_SLOT_BASE || address >= GP100_FX_SLOT_END);
    }
}

/* A knob with a range of 0..0.9 was only on or off: its click was a whole 1. */
static void test_small_range_knob(void)
{
    static uint8_t blob[GP100_FXB_MAX_BLOB];
    const size_t n = GP100_FXB_BLOB_HARM_TREM_SIZE;
    const float range[3] = {0.0f, 0.9f, 0.45f};
    gp100_parameter_rule_t rule;
    float stored[GP100_PARAMETERS_PER_FAMILY] = {0};
    char text[24];
    size_t at = 0u;

    memcpy(blob, GP100_FXB_BLOB_HARM_TREM, n);
    while (at + 5u < n && memcmp(blob + at, "Depth", 5u) != 0) ++at;
    assert(at + 18u < n);
    memcpy(blob + at + 6u, range, sizeof(range));    /* after the name and the unit byte: min, max, default */
    reseal(blob, n);
    put(0u, blob, n);
    assert(gp100_fx_slot_info(0u)->state == GP100_FX_SLOT_OK);
    assert(gp100_effect_parameter_rule(GP100_EFFECT_MODULATION, GP100_MODULATION_USER_FX, 1u, stored, &rule));
    assert(rule.maximum == 0.9f && rule.step == 0.01f);
    assert(fabsf(gp100_edit_turn_parameter(&rule, 0.45f, true) - 0.46f) < 1e-6f);
    assert(fabsf(gp100_edit_turn_parameter(&rule, 0.45f, false) - 0.44f) < 1e-6f);
    assert(gp100_fx_slot_format_value(0u, 1u, 0.45f, text, sizeof(text)) > 0 && strncmp(text, "0.45", 4u) == 0);
}

/* A switch: one option per click, its name as the value (read from the slot's flash). */
static void test_switch_slot(void)
{
    static uint8_t blob[GP100_FXB_MAX_BLOB];
    const unsigned algorithm = GP100_MODULATION_USER_FX + 2u;
    const char *const voice[] = {"Clean", "Crunch", "Lead"};
    float stored[GP100_PARAMETERS_PER_FAMILY] = {0};
    gp100_parameter_rule_t rule;
    char text[24];

    put(2u, SWITCHES, sizeof(SWITCHES));
    assert(gp100_fx_slot_info(2u)->state == GP100_FX_SLOT_OK && gp100_fx_slot_info(2u)->control_count == 3u);
    assert(gp100_fx_slot_info(2u)->memory == 524288u);
    assert(strcmp(gp100_effect_parameter_name(GP100_EFFECT_MODULATION, algorithm, 0u), "Voice") == 0);
    for (unsigned option = 0u; option < 3u; ++option) {
        assert(gp100_effect_format_parameter_value(GP100_EFFECT_MODULATION, algorithm, 0u, (float)option, NULL, text, sizeof(text)) ==
               (int)strlen(voice[option]) && strcmp(text, voice[option]) == 0);
    }
    assert(gp100_fx_slot_format_value(2u, 1u, 1.0f, text, sizeof(text)) > 0 && strcmp(text, "1/8.") == 0);
    assert(gp100_fx_slot_format_value(2u, 2u, 40.0f, text, sizeof(text)) > 0 && strcmp(text, "40") == 0);   /* the knob as ever */
    /* what another effect of the slot may have left in a preset: always one of the names */
    assert(gp100_fx_slot_format_value(2u, 0u, 0.6f, text, sizeof(text)) > 0 && strcmp(text, "Crunch") == 0);
    assert(gp100_fx_slot_format_value(2u, 0u, -3.0f, text, sizeof(text)) > 0 && strcmp(text, "Clean") == 0);
    assert(gp100_fx_slot_format_value(2u, 0u, 50.0f, text, sizeof(text)) > 0 && strcmp(text, "Lead") == 0);
    assert(gp100_fx_slot_format_value(2u, 0u, NAN, text, sizeof(text)) > 0 && strcmp(text, "Crunch") == 0);
    {   /* a short buffer cuts the name and says how long it is */
        char small[4];
        assert(gp100_fx_slot_format_value(2u, 0u, 1.0f, small, sizeof(small)) == 6 && strcmp(small, "Cru") == 0);
    }
    assert(gp100_effect_parameter_rule(GP100_EFFECT_MODULATION, algorithm, 0u, stored, &rule));
    assert(rule.minimum == 0.0f && rule.maximum == 2.0f && rule.default_value == 1.0f && rule.step == 1.0f);
    assert(gp100_edit_turn_parameter(&rule, 1.0f, true) == 2.0f && gp100_edit_turn_parameter(&rule, 2.0f, true) == 2.0f);
    assert(gp100_edit_turn_parameter(&rule, 1.0f, false) == 0.0f && gp100_edit_turn_parameter(&rule, 0.0f, false) == 0.0f);
    assert(gp100_effect_parameter_rule(GP100_EFFECT_MODULATION, algorithm, 1u, stored, &rule) && rule.step == 1.0f && rule.maximum == 1.0f);
    assert(gp100_effect_apply_parameter_change(GP100_EFFECT_MODULATION, algorithm, 0u, 2.0f, stored, NULL) && stored[0] == 2.0f);
    assert(!gp100_effect_apply_parameter_change(GP100_EFFECT_MODULATION, algorithm, 0u, 3.0f, stored, NULL));

    /* the slot gets a knob effect: numbers again, no name left over */
    put(2u, GP100_FXB_BLOB_HARM_TREM, GP100_FXB_BLOB_HARM_TREM_SIZE);
    assert(gp100_fx_slot_format_value(2u, 0u, 1.0f, text, sizeof(text)) > 0 && strcmp(text, "1.0Hz") == 0);
    /* a damaged switch effect is a damaged effect */
    memcpy(blob, SWITCHES, sizeof(SWITCHES));
    blob[sizeof(SWITCHES) - 1u] ^= 1u;
    put(2u, blob, sizeof(SWITCHES));
    assert(gp100_fx_slot_info(2u)->state == GP100_FX_SLOT_BAD);
    assert(gp100_fx_slot_format_value(2u, 0u, 1.0f, text, sizeof(text)) > 0 && strcmp(text, "-") == 0);
    /* the flash changes before the slots are read again: the number, never garbage */
    put(2u, SWITCHES, sizeof(SWITCHES));
    memset(flash[2], 0xff, GP100_FX_SLOT_BYTES);
    assert(gp100_fx_slot_format_value(2u, 0u, 1.0f, text, sizeof(text)) > 0 && strcmp(text, "2") == 0);
    gp100_fx_slots_changed();
}

int main(void)
{
    test_reset_plans_keep_slots();
    static uint8_t pool[512u * 1024u] __attribute__((aligned(32)));
    gp100_effect_processor_t processor;
    gp100_effect_slot_state_t slot;
    uint8_t blob[GP100_FXB_MAX_BLOB];
    float in[256 * 2], out[256 * 2];
    gp100_parameter_rule_t rule;
    char text[24];
    const size_t n = GP100_FXB_BLOB_HARM_TREM_SIZE;

    /* before a reader exists: every slot is empty, nothing crashes */
    assert(gp100_fx_slot_info(0u)->state == GP100_FX_SLOT_EMPTY);
    assert(gp100_fx_slot_info(99u)->state == GP100_FX_SLOT_EMPTY);
    memset(flash, 0xff, sizeof(flash));
    gp100_fx_slots_set_reader(reader);
    test_small_range_knob();
    test_switch_slot();
    memset(flash, 0xff, sizeof(flash));
    gp100_fx_slots_changed();
    assert(picker_user_count(NULL) == 0u);
    assert(strcmp(gp100_effect_algorithm_name(GP100_EFFECT_MODULATION, GP100_MODULATION_USER_FX), "(empty)") == 0);
    assert(gp100_effect_parameter_count(GP100_EFFECT_MODULATION, GP100_MODULATION_USER_FX) == 1u);
    assert(strcmp(gp100_effect_parameter_name(GP100_EFFECT_MODULATION, GP100_MODULATION_USER_FX, 0u), "-") == 0);

    /* slot 3 = Harm Trem, slot 4 = damaged, slot 5 = from a newer engine */
    memcpy(blob, GP100_FXB_BLOB_HARM_TREM, n);
    put(3u, blob, n);
    blob[n - 1u] ^= 1u;
    put(4u, blob, n);
    memcpy(blob, GP100_FXB_BLOB_HARM_TREM, n);
    blob[6] = 3u;   /* min engine version 3: newer than this firmware's 2 */
    reseal(blob, n);
    put(5u, blob, n);
    assert(gp100_fx_slot_info(3u)->state == GP100_FX_SLOT_OK);
    assert(gp100_fx_slot_info(4u)->state == GP100_FX_SLOT_BAD);
    assert(gp100_fx_slot_info(5u)->state == GP100_FX_SLOT_NEEDS_NEWER);
    assert(strcmp(gp100_fx_slot_display_name(4u), "Bad FX") == 0 && strcmp(gp100_fx_slot_display_name(5u), "Newer FW") == 0);

    /* the catalog shows the recipe */
    assert(strcmp(gp100_effect_algorithm_name(GP100_EFFECT_MODULATION, (GP100_MODULATION_USER_FX + 3u)), "Harm Trem") == 0);
    assert(gp100_effect_parameter_count(GP100_EFFECT_MODULATION, (GP100_MODULATION_USER_FX + 3u)) == 4u);
    assert(strcmp(gp100_effect_parameter_name(GP100_EFFECT_MODULATION, (GP100_MODULATION_USER_FX + 3u), 0u), "Rate") == 0);
    assert(strcmp(gp100_effect_parameter_name(GP100_EFFECT_MODULATION, (GP100_MODULATION_USER_FX + 3u), 3u), "VOL") == 0);
    assert(gp100_effect_parameter_name(GP100_EFFECT_MODULATION, (GP100_MODULATION_USER_FX + 3u), 4u) == NULL);
    assert(gp100_effect_parameter_rule(GP100_EFFECT_MODULATION, (GP100_MODULATION_USER_FX + 3u), 0u, NULL, &rule));
    assert(rule.minimum == 0.5f && rule.maximum == 12.0f && rule.default_value == 4.0f && rule.storage_slot == 0u);
    assert(gp100_effect_parameter_rule(GP100_EFFECT_MODULATION, (GP100_MODULATION_USER_FX + 3u), 1u, NULL, &rule) && rule.maximum == 99.0f && rule.default_value == 60.0f);
    assert(gp100_effect_format_parameter_value(GP100_EFFECT_MODULATION, (GP100_MODULATION_USER_FX + 3u), 0u, 4.0f, NULL, text, sizeof(text)) > 0 &&
           strcmp(text, "4.0Hz") == 0);
    assert(gp100_effect_format_parameter_value(GP100_EFFECT_MODULATION, (GP100_MODULATION_USER_FX + 3u), 1u, 60.0f, NULL, text, sizeof(text)) > 0 &&
           strcmp(text, "60") == 0);
    {   /* values are validated against the recipe's range */
        float stored[GP100_PARAMETERS_PER_FAMILY] = {0};
        assert(gp100_effect_apply_parameter_change(GP100_EFFECT_MODULATION, (GP100_MODULATION_USER_FX + 3u), 0u, 7.5f, stored, NULL) && stored[0] == 7.5f);
        assert(!gp100_effect_apply_parameter_change(GP100_EFFECT_MODULATION, (GP100_MODULATION_USER_FX + 3u), 0u, 50.0f, stored, NULL));
    }

    /* cost, memory, picker */
    {
        gp100_patch_block_t b = {.family = GP100_EFFECT_MODULATION, .algorithm = (GP100_MODULATION_USER_FX + 3u)};
        (void)b;
        assert(gp100_fx_slot_info(3u)->cost == 6u && gp100_fx_slot_info(4u)->cost == 1u);
        assert(gp100_patch_state_bytes(GP100_EFFECT_MODULATION, (GP100_MODULATION_USER_FX + 3u)) >= sizeof(gp100_fx_builder_t));
    }
    assert(picker_user_count(NULL) == 1u && picker_user_count("Harm Trem") == 1u);

    /* the processor runs it; empty and refused slots pass the audio */
    gp100_effect_processor_reset(&processor);
    assert(gp100_effect_processor_bind(&processor, GP100_EFFECT_MODULATION, pool));
    memset(&slot, 0, sizeof(slot));
    slot.family = GP100_EFFECT_MODULATION; slot.enabled = true; slot.algorithm_loaded = true;
    for (size_t f = 0u; f < 256u; ++f) in[2u * f] = in[2u * f + 1u] = 0.3f * sinf(0.2f * (float)f);
    for (unsigned algo = 14u; algo < 20u; ++algo) {
        const bool filled = algo == (GP100_MODULATION_USER_FX + 3u);
        float *p = slot.parameters;
        slot.algorithm_index = (uint16_t)algo;
        memset(slot.parameters, 0, sizeof(slot.parameters));
        p[0] = 8.0f; p[1] = 99.0f; p[2] = 50.0f; p[3] = 50.0f;
        memcpy(out, in, sizeof(in));
        assert(gp100_effect_processor_process(&processor, GP100_EFFECT_MODULATION, &slot, out, 256u) == GP100_EFFECT_PROCESSOR_PROCESSED);
        if (filled) assert(energy_diff(in, out, 512u) > 1.0f);
        else assert(memcmp(in, out, sizeof(in)) == 0);
    }

    /* the recipe in the slot is replaced while the effect runs: it reloads (here: slot 3 becomes empty -> passes audio) */
    slot.algorithm_index = (GP100_MODULATION_USER_FX + 3u);
    memset(flash[3], 0xff, GP100_FX_SLOT_BYTES);
    gp100_fx_slots_changed();
    assert(gp100_effect_processor_prepare_slot(&processor, GP100_EFFECT_MODULATION, &slot));   /* the main loop does this */
    memcpy(out, in, sizeof(in));
    assert(gp100_effect_processor_process(&processor, GP100_EFFECT_MODULATION, &slot, out, 256u) == GP100_EFFECT_PROCESSOR_PROCESSED);
    assert(memcmp(in, out, sizeof(in)) == 0);
    assert(picker_user_count(NULL) == 0u);
    assert(gp100_effect_parameter_count(GP100_EFFECT_MODULATION, (GP100_MODULATION_USER_FX + 3u)) == 1u);

    /* a recipe with a delay needs delay memory in its pool state, and uses it */
    put(6u, CHORUS, sizeof(CHORUS));
    assert(gp100_fx_slot_info(6u)->state == GP100_FX_SLOT_OK && gp100_fx_slot_info(6u)->memory == 16384u);   /* the chorus' delay: 30 ms at most -> 2048 frames */
    assert(gp100_patch_state_bytes(GP100_EFFECT_MODULATION, (GP100_MODULATION_USER_FX + 6u)) >= sizeof(gp100_fx_builder_t) + 16384u);
    assert(gp100_fx_slot_info(6u)->cost == 4u);
    {
        float p2[4] = {2.0f, 99.0f, 99.0f};
        static float big[4800 * 2], big_in[4800 * 2];
        memset(pool, 0xff, sizeof(pool));   /* garbage that is NaN: the delay must not play it, nor let it into the feedback */
        gp100_effect_processor_reset(&processor);
        assert(gp100_effect_processor_bind(&processor, GP100_EFFECT_MODULATION, pool));
        slot.algorithm_index = GP100_MODULATION_USER_FX + 6u;
        memcpy(slot.parameters, p2, sizeof(p2));
        for (size_t f = 0u; f < 4800u; ++f) big_in[2u * f] = big_in[2u * f + 1u] = 0.3f * sinf(0.05f * (float)f);
        memcpy(big, big_in, sizeof(big));
        assert(gp100_effect_processor_process(&processor, GP100_EFFECT_MODULATION, &slot, big, 4800u) == GP100_EFFECT_PROCESSOR_PROCESSED);
        for (size_t i = 0u; i < 9600u; ++i) assert(isfinite(big[i]));
        assert(energy_diff(big, big_in, 9600u) > 10.0f);
        for (size_t i = 0u; i < 9600u; ++i) assert(isfinite(big[i]) && fabsf(big[i]) < 1.0f);
    }

    puts("fx_slots: ok");
    return 0;
}
