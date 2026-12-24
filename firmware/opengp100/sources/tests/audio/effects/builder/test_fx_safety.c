/* What a user effect must never do: hold a NaN for ever, play its old echoes when it is switched on again, or write past the memory
 * it was given when the recipe in its slot is replaced while it plays. */
#include "audio/effects/builder/fx_recipes.h"
#include "audio/effects/builder/fx_slots.h"
#include "audio/effects/effect_catalog.h"
#include "audio/effects/effect_processor.h"
#include "storage/patch_chain.h"

#include <assert.h>
#include <math.h>
#include <stdio.h>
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
    puts("fx_safety: ok");
    return 0;
}
