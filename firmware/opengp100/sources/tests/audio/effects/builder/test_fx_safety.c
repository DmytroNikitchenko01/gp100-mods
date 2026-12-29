/* What a user effect must never do: hold a NaN for ever, play its old echoes when it is switched on again, or write past the memory
 * it was given when the recipe in its slot is replaced while it plays. */
#include "audio/effects/builder/fx_recipes.h"
#include "audio/effects/builder/fx_slots.h"
#include "audio/effects/effect_catalog.h"
#include "audio/effects/effect_processor.h"
#include "fx_switch_blob.h"
#include "storage/patch_chain.h"

#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* DELAY 500 ms, feedback 0.5 -> MIX with the dry signal: a ring of 256 KB */
static const uint8_t ECHO[] = {
    0x4f, 0x47, 0x46, 0x58, 0x01, 0x00, 0x01, 0x00, 0x46, 0x00, 0x00, 0x00, 0x2f, 0xf5, 0x20, 0x24,
    0x01, 0x01, 0x0b, 0x00, 0x06, 0x04, 0x45, 0x63, 0x68, 0x6f, 0x04, 0x45, 0x63, 0x68, 0x6f, 0x02,
    0x01, 0x01, 0x00, 0x00, 0x03, 0x01, 0x19, 0x00, 0x02, 0x07, 0x01, 0x00, 0xff, 0x01, 0xff, 0x02,
    0x00, 0x00, 0x00, 0xfa, 0x43, 0x01, 0x00, 0x00, 0x00, 0x3f, 0x04, 0x01, 0x00, 0x01, 0x00, 0xff,
    0x00, 0x04, 0x01, 0x01, 0x00, 0x00
};

static uint8_t flash[GP100_FX_SLOT_COUNT][GP100_FX_SLOT_BYTES];
static uint8_t pool[600u * 1024u] __attribute__((aligned(32)));
static gp100_fx_builder_t builder;
static gp100_effect_processor_t processor;
static gp100_effect_slot_state_t slot;
static float audio[64u * 2u];
static int watched_slot = -1;

static const uint8_t *reader(uint8_t index, size_t *size)
{
    /* The audio interrupt may come at any moment of a re-read: a slot that did not change must stay readable. */
    if (watched_slot >= 0) assert(gp100_fx_slot_info((unsigned)watched_slot)->state == GP100_FX_SLOT_OK);
    *size = GP100_FX_SLOT_BYTES;
    return flash[index];
}

static void put(unsigned index, const uint8_t *blob, size_t n)
{
    memset(flash[index], 0xff, GP100_FX_SLOT_BYTES);
    memcpy(flash[index], blob, n);
    gp100_fx_slots_changed();
}

static void fill(float level, unsigned block)
{
    for (unsigned f = 0u; f < 64u; ++f) {
        audio[2u * f] = audio[2u * f + 1u] = level * sinf(6.2831853f * 220.0f * (float)(block * 64u + f) / 44100.0f);
    }
}

static float peak(void)
{
    float most = 0.0f;
    for (unsigned i = 0u; i < 128u; ++i) {
        assert(isfinite(audio[i]));
        most = fmaxf(most, fabsf(audio[i]));
    }
    return most;
}

static void test_no_nan_stays(void)
{
    static gp100_fxb_recipe_t recipe;

    /* a full-scale signal squared eight times leaves the range of a float; the filter behind it would keep the NaN */
    recipe.block_count = 10u;
    for (unsigned b = 0u; b < 10u; ++b) {
        gp100_fxb_block_t *block = &recipe.block[b];
        block->type = b == 0u ? GP100_FXB_VCA : b == 9u ? GP100_FXB_FILTER : GP100_FXB_RING;
        block->in[0] = block->out[0] = 0u;
        block->in[1] = block->type == GP100_FXB_RING ? 0u : GP100_FXB_NO_BUFFER;
        block->out[1] = GP100_FXB_NO_BUFFER;
        for (unsigned p = 0u; p < GP100_FXB_BLOCK_PARAMS; ++p) block->param[p] = GP100_FXB_BLOCK_INFO[block->type].param[p].def;
        if (b < 9u) block->param[0] = 4.0f;
    }
    assert(gp100_fx_builder_reset(&builder, &recipe, NULL, NULL, 0u));
    for (unsigned b = 0u; b < 100u; ++b) {
        fill(1.0f, b);
        assert(gp100_fx_builder_process(&builder, NULL, audio, 64u, true));
        assert(peak() < 1e7f);
    }
    for (unsigned b = 0u; b < 700u; ++b) {     /* quiet enough for the recipe: it plays again */
        fill(0.05f, b);
        assert(gp100_fx_builder_process(&builder, NULL, audio, 64u, true));
        (void)peak();
    }
    recipe.block_count = 1u;                   /* the same after a NaN that came in */
    recipe.block[0] = recipe.block[9];
    assert(gp100_fx_builder_reset(&builder, &recipe, NULL, NULL, 0u));
    fill(0.5f, 0u);
    audio[7] = NAN;
    assert(gp100_fx_builder_process(&builder, NULL, audio, 64u, true));
    for (unsigned b = 0u; b < 700u; ++b) {
        fill(0.5f, b);
        assert(gp100_fx_builder_process(&builder, NULL, audio, 64u, true));
        (void)peak();
    }
    assert(peak() > 0.3f);
}

/* min and max are numbers, but not the way from one to the other: the knob would give NaN. */
static void test_endless_ranges_are_refused(void)
{
    static gp100_fxb_recipe_t recipe;

    assert(gp100_fxb_parse(GP100_FXB_BLOB_HARM_TREM, GP100_FXB_BLOB_HARM_TREM_SIZE, &recipe) == GP100_FXB_OK);
    recipe.map[0].curve = GP100_FXB_LINEAR;
    recipe.map[0].min = -3e38f;
    recipe.map[0].max = 3e38f;
    assert(!gp100_fxb_recipe_valid(&recipe));
    assert(gp100_fxb_parse(GP100_FXB_BLOB_HARM_TREM, GP100_FXB_BLOB_HARM_TREM_SIZE, &recipe) == GP100_FXB_OK);
    recipe.control[0].min = -3e38f;
    recipe.control[0].max = 3e38f;
    assert(!gp100_fxb_recipe_valid(&recipe));
}

static void play(void)
{
    assert(gp100_effect_processor_process(&processor, GP100_EFFECT_MODULATION, &slot, audio, 64u) != GP100_EFFECT_PROCESSOR_ERROR);
}

static void load(unsigned index)
{
    memset(pool, 0, sizeof(pool));
    gp100_effect_processor_reset(&processor);
    assert(gp100_effect_processor_bind(&processor, GP100_EFFECT_MODULATION, pool));
    memset(&slot, 0, sizeof(slot));
    slot.family = GP100_EFFECT_MODULATION;
    slot.enabled = slot.algorithm_loaded = true;
    slot.algorithm_index = (uint16_t)(GP100_MODULATION_USER_FX + index);
    assert(gp100_effect_processor_prepare_slot(&processor, GP100_EFFECT_MODULATION, &slot));
}

static void test_no_old_echo(void)
{
    float most = 0.0f;

    put(1u, ECHO, sizeof(ECHO));
    load(1u);
    for (unsigned b = 0u; b < 700u; ++b) { fill(0.5f, b); play(); }
    slot.enabled = false;
    for (unsigned b = 0u; b < 700u; ++b) { fill(0.0f, b); play(); }
    slot.enabled = true;
    for (unsigned b = 0u; b < 700u; ++b) { fill(0.0f, b); play(); most = fmaxf(most, peak()); }
    assert(most == 0.0f);
    for (unsigned b = 0u; b < 400u; ++b) { fill(b < 10u ? 0.5f : 0.0f, b); play(); if (b > 20u) most = fmaxf(most, peak()); }
    assert(most > 0.3f);                       /* and it echoes again */
}

static void test_replaced_while_it_plays(void)
{
    size_t had;

    memset(flash, 0xff, sizeof(flash));
    put(2u, GP100_FXB_BLOB_HARM_TREM, GP100_FXB_BLOB_HARM_TREM_SIZE);
    load(2u);
    had = gp100_patch_state_bytes(GP100_EFFECT_MODULATION, GP100_MODULATION_USER_FX + 2u);
    memset(pool + had, 0xa5, sizeof(pool) - had);      /* the next effect of the chain */
    fill(0.5f, 0u);
    play();
    put(2u, ECHO, sizeof(ECHO));
    assert(gp100_patch_state_bytes(GP100_EFFECT_MODULATION, GP100_MODULATION_USER_FX + 2u) > had);
    for (unsigned b = 0u; b < 100u; ++b) {             /* until the main loop prepares the chain */
        if (b == 40u || b == 60u) slot.enabled = !slot.enabled;
        fill(0.5f, b);
        play();
        (void)peak();
    }
    for (size_t i = had; i < sizeof(pool); ++i) assert(pool[i] == 0xa5u);
    load(2u);
    for (unsigned b = 0u; b < 400u; ++b) { fill(b < 10u ? 0.5f : 0.0f, b); play(); }
    assert(peak() < 1.0f);
}

static void test_other_slots_stay_readable(void)
{
    memset(flash, 0xff, sizeof(flash));
    put(9u, GP100_FXB_BLOB_HARM_TREM, GP100_FXB_BLOB_HARM_TREM_SIZE);
    watched_slot = 9;
    put(3u, ECHO, sizeof(ECHO));
    watched_slot = -1;
    assert(gp100_fx_slot_info(3u)->state == GP100_FX_SLOT_OK);
}

static uint32_t fuzz_random(void)
{
    static uint32_t state = UINT32_C(2463534242);
    state ^= state << 13; state ^= state >> 17; state ^= state << 5;
    return state;
}

/* Damaged and hostile recipes with switches, straight from "flash": whatever the parser accepts must play in exactly the memory it
 * asked for, whatever the knobs hold. Buffers have their exact size, so AddressSanitizer sees a step outside. */
static void test_switch_fuzz(void)
{
    static const float odd[] = {0.0f, 1.0f, 2.0f, 0.5f, -1.0f, 7.0f, 99.0f, 1e30f, -1e30f, NAN, INFINITY, -INFINITY};
    static gp100_fxb_recipe_t recipe;
    size_t section = 0u, accepted = 0u;

    for (size_t at = 16u; at + 4u <= sizeof(SWITCHES);) {      /* where section 6 starts */
        if (SWITCHES[at] == 6u) section = at;
        at += 4u + (size_t)(SWITCHES[at + 2u] | SWITCHES[at + 3u] << 8);
    }
    assert(section != 0u);
    for (unsigned run = 0u; run < 200000u; ++run) {
        size_t n = sizeof(SWITCHES);
        if (run % 8u == 7u) n = 16u + fuzz_random() % (sizeof(SWITCHES) - 16u);
        uint8_t *blob = malloc(n);
        memcpy(blob, SWITCHES, n);
        for (unsigned change = 1u + fuzz_random() % 3u; change != 0u && n > 16u; --change) {
            const bool in_switches = (fuzz_random() & 1u) != 0u && n > section;
            const size_t at = in_switches ? section + fuzz_random() % (n - section) : 16u + fuzz_random() % (n - 16u);
            blob[at] = (fuzz_random() & 1u) != 0u ? (uint8_t)fuzz_random() : (uint8_t)(fuzz_random() % 10u);
        }
        const uint32_t total = (uint32_t)n;
        uint32_t crc;
        memcpy(blob + 8, &total, 4u);
        memset(blob + 12, 0, 4u);
        crc = gp100_crc32(blob, n);
        memcpy(blob + 12, &crc, 4u);
        char name[GP100_FXB_OPTION_NAME_MAX + 1u];
        for (unsigned c = 0u; c < 4u; ++c) {
            for (unsigned o = 0u; o < 4u; ++o) (void)gp100_fxb_option_name(blob, n, c, o, name);
        }
        if (gp100_fxb_parse(blob, n, &recipe) == GP100_FXB_OK) {
            const size_t bytes = gp100_fxb_recipe_memory(&recipe);
            uint8_t *memory = malloc(bytes ? bytes : 1u);
            assert(bytes <= GP100_FXB_MEMORY_BUDGET && gp100_fx_builder_reset(&builder, &recipe, NULL, memory, bytes));
            ++accepted;
            for (unsigned block = 0u; block < 6u; ++block) {
                float controls[GP100_FXB_MAX_CONTROLS];
                for (unsigned c = 0u; c < GP100_FXB_MAX_CONTROLS; ++c) controls[c] = odd[fuzz_random() % (sizeof(odd) / sizeof(odd[0]))];
                if ((fuzz_random() & 7u) == 0u) gp100_fx_builder_set_tempo(&builder, 20.0f + (float)(fuzz_random() % 380u));
                fill(0.5f, block);
                assert(gp100_fx_builder_process(&builder, controls, audio, 64u, true));
                (void)peak();
            }
            free(memory);
        }
        free(blob);
    }
    assert(accepted > 1000u);
}

int main(int argc, char **argv)
{
    memset(flash, 0xff, sizeof(flash));
    gp100_fx_slots_set_reader(reader);
    const int only = argc > 1 ? argv[1][0] - '0' : -1;
    if (only < 0 || only == 0) test_endless_ranges_are_refused();
    if (only < 0 || only == 1) test_no_nan_stays();
    if (only < 0 || only == 2) test_no_old_echo();
    if (only < 0 || only == 3) test_replaced_while_it_plays();
    if (only < 0 || only == 4) test_other_slots_stay_readable();
    if (only < 0 || only == 5) test_switch_fuzz();
    puts("fx_safety: ok");
    return 0;
}
