#include "app/firmware_runtime.h"
#include "assets/ui/development_font.h"
#include "audio/dsp/audio_pcm.h"
#include "audio/effects/cab/cabinet.h"
#include "audio/effects/effect_processor.h"
#include "audio/effects/extra/extra_effects.h"
#include "storage/patch_chain.h"
#include "ui/firmware_renderer.h"
#include "ui/render/knob_ui.h"
#include "ui/screens/global_screen.h"
#include "ui/screens/guide_screen.h"
#include "ui/ui_palette.h"

#include <assert.h>
#include <math.h>
#include <string.h>

typedef struct patch_fixture {
    gp100_preset_record_t slots[2];
    gp100_firmware_runtime_t runtime;
    gp100_firmware_runtime_result_t event;
} patch_fixture_t;

static bool load_patch(void *context, uint16_t index, gp100_preset_record_t *preset)
{
    const patch_fixture_t *fixture = context;
    if (index >= 2u) {
        return false;
    }
    *preset = fixture->slots[index];
    return true;
}

static void dispatch(patch_fixture_t *fixture, uint32_t code)
{
    const gp100_event_t event = {.code = code};
    assert(gp100_firmware_runtime_handle_event(
        &fixture->runtime, &event, load_patch, fixture, &fixture->event));
}

static void button(patch_fixture_t *fixture, uint8_t control, gp100_button_action_t action)
{
    dispatch(fixture, gp100_button_event_code(control, action));
}

static void knob(patch_fixture_t *fixture, uint8_t control, bool forward)
{
    dispatch(fixture, gp100_encoder_event_code(control, forward, 1u));
}

static void empty_patch(gp100_preset_record_t *preset)
{
    assert(gp100_make_development_preset(preset, "Empty"));
    gp100_patch_init(preset);
    assert(gp100_patch_validate(preset));
    assert(gp100_patch_count(preset) == 0u);
}

static void test_front_panel(void)
{
    static int32_t looper_storage[128];
    patch_fixture_t fixture = {0};
    gp100_firmware_runtime_t *runtime = &fixture.runtime;
    gp100_settings_record_t settings;
    gp100_patch_block_t first, second;
    empty_patch(&fixture.slots[0]);
    empty_patch(&fixture.slots[1]);
    assert(gp100_make_development_settings(&settings));
    assert(gp100_firmware_runtime_init(
        runtime, 0u, &fixture.slots[0], &settings, looper_storage, 128u, 0u, 239u));
    assert(runtime->chain.native && runtime->chain.count == 0u);

    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    assert(runtime->ui.mode == GP100_UI_MODE_EDIT);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    assert(runtime->ui.patch_editor.picker == GP100_PATCH_PICK_NONE);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_HOLD);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    assert(runtime->ui.mode == GP100_UI_MODE_CONSTRUCT);
    /* PARA on the empty "+" slot opens the picker; PARA again adds the highlighted effect. */
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    assert(runtime->ui.patch_editor.picker == GP100_PATCH_PICK_EFFECT);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    assert(runtime->chain.count == 1u);
    knob(&fixture, GP100_ENCODER_QUICK_1, true);
    knob(&fixture, GP100_ENCODER_PARA, true);
    assert(runtime->ui.patch_editor.position == 1u);
    /* PARA on "+" opens the picker, two EXIT presses cancel, then EXIT goes back to Edit. */
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    assert(runtime->ui.patch_editor.picker == GP100_PATCH_PICK_EFFECT);
    button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
    assert(runtime->ui.patch_editor.confirm_discard);
    button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
    assert(runtime->ui.mode == GP100_UI_MODE_CONSTRUCT && runtime->chain.count == 1u);
    button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
    assert(runtime->ui.mode == GP100_UI_MODE_EDIT);
    assert(runtime->ui.patch_editor.position == 0u);
    assert(runtime->ui.patch_editor.picker == GP100_PATCH_PICK_NONE);
    knob(&fixture, GP100_ENCODER_PARA, true);
    assert(runtime->ui.patch_editor.position == 0u);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_HOLD);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    knob(&fixture, GP100_ENCODER_PARA, true);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    knob(&fixture, GP100_ENCODER_PARA, true);
    knob(&fixture, GP100_ENCODER_PARA, true);      /* to one with two knobs or more: two are turned below */
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    assert(runtime->chain.count == 2u);
    assert(gp100_patch_block_at(&runtime->preset, 0u, &first));
    assert(gp100_patch_block_at(&runtime->preset, 1u, &second));
    gp100_picker_effect_t listed;
    assert(first.id != second.id);
    assert(gp100_effect_picker_at(GP100_EFFECT_GROUP_DYNAMICS, 0u, &listed));
    assert(first.family == listed.family && first.algorithm == listed.algorithm && first.footswitches == 1u);
    assert(gp100_effect_picker_at(GP100_EFFECT_GROUP_DYNAMICS, 2u, &listed));
    assert(second.family == listed.family && second.algorithm == listed.algorithm && second.footswitches == 0u);
    assert(runtime->ui.mode == GP100_UI_MODE_CONSTRUCT);
    knob(&fixture, GP100_ENCODER_QUICK_3, false);
    assert(runtime->chain.slot_at_position[0] == second.id);
    assert(runtime->chain.slot_at_position[1] == first.id);

    button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
    assert(runtime->ui.mode == GP100_UI_MODE_EDIT);
    assert(runtime->ui.patch_editor.position == 0u);
    assert(runtime->ui.patch_editor.picker == GP100_PATCH_PICK_NONE);
    assert(runtime->ui.patch_editor.page == 0u);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_HOLD);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    assert(runtime->ui.mode == GP100_UI_MODE_CONSTRUCT);
    button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
    assert(runtime->ui.mode == GP100_UI_MODE_EDIT);
    assert(runtime->ui.patch_editor.position == 0u);
    button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
    assert(runtime->ui.mode == GP100_UI_MODE_PLAY);
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    assert(runtime->ui.mode == GP100_UI_MODE_EDIT);
    const gp100_preset_record_t before = runtime->preset;
    /* EDIT in Edit mode opens the effect picker on the current effect; EXIT leaves it untouched. */
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    assert(runtime->ui.mode == GP100_UI_MODE_EDIT);
    assert(runtime->ui.patch_editor.picker == GP100_PATCH_PICK_EFFECT);
    assert(runtime->ui.patch_editor.replacing);
    button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
    assert(runtime->ui.mode == GP100_UI_MODE_EDIT);
    assert(runtime->ui.patch_editor.picker == GP100_PATCH_PICK_NONE);
    assert(memcmp(&before, &runtime->preset, sizeof(before)) == 0);
    const float prior_first = second.parameters[0];
    const float prior_second = second.parameters[1];
    knob(&fixture, GP100_ENCODER_QUICK_2, true);
    knob(&fixture, GP100_ENCODER_QUICK_3, false);
    assert(gp100_patch_block_at(&runtime->preset, 0u, &second));
    assert(second.algorithm == 1u && second.parameters[0] == prior_first + 1.0f &&
           second.parameters[1] == prior_second - 1.0f);
    assert(runtime->chain.count == 2u && runtime->chain.slot_at_position[0] == second.id &&
           runtime->chain.slot_at_position[1] == first.id);
    knob(&fixture, GP100_ENCODER_QUICK_1, false);
    assert(!runtime->effects.slots[second.id].enabled);
    assert(runtime->effects.slots[first.id].enabled);

    button(&fixture, GP100_BUTTON_SAVE, GP100_BUTTON_RELEASE);
    memcpy(runtime->ui.save.name, "Two FX", sizeof("Two FX"));
    button(&fixture, GP100_BUTTON_SAVE, GP100_BUTTON_RELEASE);
    assert(fixture.event.live.save_record_ready);
    fixture.slots[0] = fixture.event.live.save_record;
    assert(gp100_patch_validate(&fixture.slots[0]));
    gp100_firmware_runtime_mark_preset_saved(
        runtime, fixture.event.live.save_flash_address, &fixture.slots[0]);
    assert(!runtime->preset_modified);

    knob(&fixture, GP100_ENCODER_PARA, true);
    assert(runtime->ui.logical_preset == 1u && runtime->chain.count == 0u);
    knob(&fixture, GP100_ENCODER_PARA, false);
    assert(runtime->ui.logical_preset == 0u && runtime->chain.count == 2u);
    assert(gp100_settings_set_i16(&runtime->settings, GP100_SETTINGS_FOOTSWITCH_MODE,
                                  GP100_FOOTSWITCH_MODE_STOMP));
    button(&fixture, GP100_BUTTON_FOOTSWITCH_MINUS, GP100_BUTTON_RELEASE);
    assert(!runtime->effects.slots[first.id].enabled);
    assert(!runtime->effects.slots[second.id].enabled);
    char name[GP100_PRESET_NAME_SIZE + 1u];
    gp100_preset_name(&runtime->preset, name);
    assert(strcmp(name, "Two FX") == 0);

    /* Opening, browsing and cancelling actions leaves the patch alone. */
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_HOLD);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    assert(runtime->ui.mode == GP100_UI_MODE_CONSTRUCT);
    assert(runtime->chain.count == 2u);
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    assert(runtime->ui.patch_editor.picker == GP100_PATCH_PICK_ACTION);
    knob(&fixture, GP100_ENCODER_PARA, true);
    assert(runtime->ui.patch_editor.action == GP100_PATCH_ACTION_REMOVE);
    button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
    assert(runtime->ui.patch_editor.picker == GP100_PATCH_PICK_NONE);
    assert(runtime->chain.count == 2u);

    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    assert(runtime->ui.patch_editor.picker == GP100_PATCH_PICK_EFFECT && !runtime->ui.patch_editor.replacing);
    button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
    assert(runtime->ui.patch_editor.confirm_discard);
    button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
    assert(runtime->ui.patch_editor.picker == GP100_PATCH_PICK_NONE);
    assert(runtime->chain.count == 2u);
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    for (size_t i = 0u; i < 2u; ++i) {
        button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    }
    assert(runtime->chain.count == 3u);
    assert(runtime->chain.slot_at_position[1] == second.id);
    const uint8_t inserted = runtime->chain.slot_at_position[0];

    /* In Signal Chain edit PARA on an effect and Quick 2 do nothing: changing an effect is Edit mode's job. */
    const gp100_preset_record_t untouched = runtime->preset;
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    assert(runtime->ui.patch_editor.picker == GP100_PATCH_PICK_NONE);
    knob(&fixture, GP100_ENCODER_QUICK_2, true);
    assert(runtime->ui.patch_editor.picker == GP100_PATCH_PICK_NONE);
    assert(memcmp(&untouched, &runtime->preset, sizeof(untouched)) == 0);
    button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
    assert(runtime->ui.mode == GP100_UI_MODE_EDIT);
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    assert(runtime->ui.patch_editor.picker == GP100_PATCH_PICK_EFFECT && runtime->ui.patch_editor.replacing);
    knob(&fixture, GP100_ENCODER_PARA, true);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    assert(runtime->chain.count == 3u);
    assert(runtime->chain.slot_at_position[0] == inserted);
    assert(gp100_effect_picker_at(GP100_EFFECT_GROUP_DYNAMICS, 1u, &listed));
    assert(runtime->effects.slots[inserted].algorithm_index == listed.algorithm);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_HOLD);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    assert(runtime->ui.mode == GP100_UI_MODE_CONSTRUCT);

    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    knob(&fixture, GP100_ENCODER_PARA, true);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    assert(runtime->chain.count == 2u);
    assert(runtime->chain.slot_at_position[0] == second.id);
    assert(runtime->chain.slot_at_position[1] == first.id);
}

static void test_native_render(void)
{
    static uint16_t pixels[160u * 128u];
    gp100_display_canvas_t canvas;
    gp100_edit_screen_theme_t theme;
    gp100_preset_record_t preset;
    gp100_patch_editor_t editor = {0};
    const gp100_bitmap_font_t *small = gp100_development_font_5x7();

    assert(gp100_display_canvas_init(&canvas, pixels, 160u, 128u, 160u));
    assert(gp100_edit_screen_default_theme(&theme, gp100_development_font_10x14(),
                                          small, small));
    empty_patch(&preset);
    assert(gp100_patch_editor_render(&editor, GP100_UI_MODE_EDIT, &preset, 0u,
                                     false, &canvas, &theme));
    assert(pixels[36u * 160u + 1u] == theme.track_rgb565);
    assert(pixels[52u * 160u + 19u] == theme.background_rgb565);
    assert(gp100_patch_editor_render(&editor, GP100_UI_MODE_CONSTRUCT, &preset, 0u,
                                     false, &canvas, &theme));
    assert(pixels[36u * 160u + 1u] == theme.chain_selection_rgb565);
    assert(pixels[52u * 160u + 19u] == theme.selected_rgb565);
    assert(pixels[86u * 160u] == gp100_patch_editor_accent(&editor, GP100_UI_MODE_CONSTRUCT));   /* mode accent line */
    assert(pixels[90u * 160u] == theme.panel_rgb565);

    assert(gp100_patch_insert(&preset, 0u, GP100_EFFECT_PRE_FX, 0u) == GP100_PATCH_OK);
    assert(gp100_patch_insert(&preset, 1u, GP100_EFFECT_PRE_FX, 6u) == GP100_PATCH_OK);
    assert(gp100_patch_editor_render(&editor, GP100_UI_MODE_EDIT, &preset, 0u,
                                     true, &canvas, &theme));
    assert(pixels[52u * 160u + 99u] == theme.background_rgb565);
    /* Each card uses its own drawing even when the family color is identical. */
    unsigned changed_pixels = 0u;
    for (size_t y = 40u; y < 65u; ++y) {
        for (size_t x = 6u; x < 33u; ++x) {
            changed_pixels += pixels[y * 160u + x] != pixels[y * 160u + x + 40u];
        }
    }
    assert(changed_pixels > 30u);

    editor.picker = GP100_PATCH_PICK_ACTION;
    editor.action = GP100_PATCH_ACTION_REMOVE;
    assert(gp100_patch_editor_render(&editor, GP100_UI_MODE_CONSTRUCT, &preset, 0u,
                                     true, &canvas, &theme));
    assert(pixels[108u * 160u + 1u] == theme.value_rgb565);    /* selected entry (4 entries: two columns, left one second) */
    assert(pixels[95u * 160u + 1u] == theme.panel_rgb565);
    editor.action = GP100_PATCH_ACTION_CLEAR;                  /* last entry: right column, second row */
    assert(gp100_patch_editor_render(&editor, GP100_UI_MODE_CONSTRUCT, &preset, 0u,
                                     true, &canvas, &theme));
    assert(pixels[108u * 160u + 84u] == theme.value_rgb565);
    assert(pixels[108u * 160u + 1u] == theme.panel_rgb565);

    editor.position = 2u;
    editor.picker = GP100_PATCH_PICK_EFFECT;
    assert(gp100_effect_picker_find((gp100_picker_effect_t){GP100_EFFECT_CABINET, 40u},
                                    &editor.group, &editor.choice));
    assert(gp100_patch_editor_render(&editor, GP100_UI_MODE_CONSTRUCT, &preset, 0u,
                                     true, &canvas, &theme));
    assert(pixels[36u * 160u + 81u] == theme.chain_selection_rgb565);
}

static void test_effect_picker_groups(void)
{
    const char *const names[] = {
        "Dynamics", "Wah", "Pitch", "Drive", "AMP", "Cab", "Tone", "Modulation", "Delay", "Reverb", "OG100", "User"
    };
    size_t choices = 0u;
    for (gp100_effect_group_t group = 0; group < GP100_EFFECT_GROUP_COUNT; ++group) {
        assert(strcmp(gp100_effect_picker_group_name(group), names[group]) == 0);
        const size_t count = gp100_effect_picker_count(group);
        assert(count > 0u || group == GP100_EFFECT_GROUP_USER);   /* the User group is empty while no slot is filled */
        choices += count;
        for (size_t i = 0u; i < count; ++i) {
            gp100_picker_effect_t effect;
            gp100_effect_group_t found_group;
            uint16_t found_index;
            uint32_t model;
            assert(gp100_effect_picker_at(group, i, &effect));
            assert(gp100_effect_algorithm_id(effect.family, effect.algorithm, &model));
            assert(gp100_effect_picker_find(effect, &found_group, &found_index));
            /* The OG100 extras are listed twice; the old group is found first. NAM is only in OG100. */
            assert((found_group == group && found_index == i) || group == GP100_EFFECT_GROUP_OG100);
        }
    }
    assert(choices == GP100_TOTAL_EFFECT_ALGORITHMS - 2u - GP100_USER_FX_COUNT + 9u +
                      GP100_EXTRA_EFFECT_COUNT)  /* our own ones are on their shelf and on OG100 */;   /* two boosts shared, nine of the early ones listed twice */
    for (gp100_effect_family_t family = 0; family < GP100_EFFECT_FAMILY_COUNT; ++family) {
        for (size_t i = 0u; i < gp100_effect_algorithm_count(family); ++i) {
            gp100_effect_group_t group;
            uint16_t index;
            if (family == GP100_EFFECT_MODULATION && i >= GP100_MODULATION_USER_FX) continue;   /* empty user slots */
            assert(gp100_effect_picker_find((gp100_picker_effect_t){family, (uint16_t)i},
                                             &group, &index));
            if (family == GP100_EFFECT_DISTORTION && (i == 17u || i == 18u)) {
                gp100_picker_effect_t effect;
                assert(group == GP100_EFFECT_GROUP_DRIVE);
                assert(gp100_effect_picker_at(group, index, &effect));
                assert(effect.family == GP100_EFFECT_PRE_FX && effect.algorithm == i - 15u);
            }
        }
    }
}

static void test_picker_cross_family_replace(void)
{
    static int32_t looper_storage[128];
    patch_fixture_t fixture = {0};
    gp100_settings_record_t settings;
    gp100_patch_block_t block;
    empty_patch(&fixture.slots[0]);
    assert(gp100_make_development_settings(&settings));
    assert(gp100_firmware_runtime_init(&fixture.runtime, 0u, &fixture.slots[0], &settings,
                                       looper_storage, 128u, 0u, 239u));

    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_HOLD);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    assert(fixture.runtime.ui.patch_editor.group == GP100_EFFECT_GROUP_DYNAMICS);
    for (size_t i = 0u; i < 4u; ++i) {
        knob(&fixture, GP100_ENCODER_PARA, true);
    }
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    assert(gp100_patch_block_at(&fixture.runtime.preset, 0u, &block));
    assert(block.family == GP100_EFFECT_NOISE_REDUCTION && block.algorithm == 1u);
    const uint8_t original_id = block.id;

    /* Changing the effect is Edit mode's job: EXIT back to Edit, then EDIT opens the picker. */
    button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
    assert(fixture.runtime.ui.mode == GP100_UI_MODE_EDIT);
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    assert(fixture.runtime.ui.patch_editor.picker == GP100_PATCH_PICK_EFFECT &&
           fixture.runtime.ui.patch_editor.replacing);
    assert(fixture.runtime.ui.patch_editor.group == GP100_EFFECT_GROUP_DYNAMICS);
    gp100_picker_effect_t selected;
    assert(gp100_effect_picker_at(fixture.runtime.ui.patch_editor.group,
                                  fixture.runtime.ui.patch_editor.choice, &selected));
    assert(selected.family == GP100_EFFECT_NOISE_REDUCTION && selected.algorithm == 1u);
    for (size_t i = 0u; i < 2u; ++i) {
        knob(&fixture, GP100_ENCODER_PARA, false);
    }
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    assert(gp100_patch_block_at(&fixture.runtime.preset, 0u, &block));
    assert(block.id == original_id && block.family == GP100_EFFECT_PRE_FX && block.algorithm == 1u);
}

/* PARA and Quick 2 wrap inside the group; only Quick 1 changes the group. */
static void test_picker_wraps_in_group(void)
{
    static int32_t looper_storage[128];
    patch_fixture_t fixture = {0};
    gp100_settings_record_t settings;
    empty_patch(&fixture.slots[0]);
    assert(gp100_make_development_settings(&settings));
    assert(gp100_firmware_runtime_init(&fixture.runtime, 0u, &fixture.slots[0], &settings,
                                       looper_storage, 128u, 0u, 239u));
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    gp100_patch_editor_t *editor = &fixture.runtime.ui.patch_editor;
    assert(editor->picker == GP100_PATCH_PICK_EFFECT);
    const gp100_effect_group_t group = editor->group;
    const size_t count = gp100_effect_picker_count(group);
    assert(count > 1u && editor->choice == 0u);
    knob(&fixture, GP100_ENCODER_PARA, false);
    assert(editor->group == group && editor->choice == count - 1u);
    knob(&fixture, GP100_ENCODER_PARA, true);
    assert(editor->group == group && editor->choice == 0u);
    knob(&fixture, GP100_ENCODER_QUICK_2, false);
    assert(editor->group == group && editor->choice == count - 1u);
    knob(&fixture, GP100_ENCODER_QUICK_2, true);
    assert(editor->group == group && editor->choice == 0u);
    knob(&fixture, GP100_ENCODER_QUICK_1, true);
    assert(editor->group != group && editor->choice == 0u);
}

/* The Edit / Signal Chain hints take turns; any input shows the first one again. */
static void test_hint_swap(void)
{
    static int32_t looper_storage[128];
    patch_fixture_t fixture = {0};
    gp100_settings_record_t settings;
    empty_patch(&fixture.slots[0]);
    assert(gp100_patch_insert(&fixture.slots[0], 0u, GP100_EFFECT_PRE_FX, 0u) == GP100_PATCH_OK);
    assert(gp100_make_development_settings(&settings));
    assert(gp100_firmware_runtime_init(&fixture.runtime, 0u, &fixture.slots[0], &settings,
                                       looper_storage, 128u, 0u, 239u));
    gp100_firmware_runtime_t *runtime = &fixture.runtime;
    assert(!gp100_patch_editor_hint_swap(&runtime->ui.patch_editor, runtime->ui.mode, &runtime->preset));  /* Play */
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    assert(gp100_patch_editor_hint_swap(&runtime->ui.patch_editor, runtime->ui.mode, &runtime->preset));
    assert(runtime->ui.patch_editor.hint_alt);
    assert(gp100_patch_editor_hint_swap(&runtime->ui.patch_editor, runtime->ui.mode, &runtime->preset));
    assert(!runtime->ui.patch_editor.hint_alt);
    assert(gp100_patch_editor_hint_swap(&runtime->ui.patch_editor, runtime->ui.mode, &runtime->preset));
    /* Expression pedal readings (also sensor noise) are not input: they leave the second hint alone. */
    assert(runtime->ui.patch_editor.hint_alt);
    dispatch(&fixture, GP100_EXPRESSION_POSITION_EVENT_PREFIX | 1200u);
    dispatch(&fixture, GP100_EXPRESSION_POSITION_EVENT_PREFIX | 1300u);
    assert(runtime->ui.patch_editor.hint_alt);
    knob(&fixture, GP100_ENCODER_QUICK_2, true);
    assert(!runtime->ui.patch_editor.hint_alt);
    assert(gp100_patch_editor_hint_swap(&runtime->ui.patch_editor, runtime->ui.mode, &runtime->preset));
    button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
    assert(!runtime->ui.patch_editor.hint_alt);
    /* An open picker keeps its single hint. */
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    assert(!gp100_patch_editor_hint_swap(&runtime->ui.patch_editor, runtime->ui.mode, &runtime->preset));
}

/* Knob lock: hold PARA in Play locks PARA, the Quick knobs and all buttons except the footswitches. */
static void test_knob_lock(void)
{
    static int32_t looper_storage[128];
    patch_fixture_t fixture = {0};
    gp100_settings_record_t settings;
    empty_patch(&fixture.slots[0]);
    empty_patch(&fixture.slots[1]);
    assert(gp100_patch_insert(&fixture.slots[0], 0u, GP100_EFFECT_PRE_FX, 0u) == GP100_PATCH_OK);
    assert(gp100_patch_insert(&fixture.slots[1], 0u, GP100_EFFECT_PRE_FX, 0u) == GP100_PATCH_OK);
    assert(gp100_make_development_settings(&settings));
    assert(gp100_firmware_runtime_init(&fixture.runtime, 0u, &fixture.slots[0], &settings,
                                       looper_storage, 128u, 0u, 239u));
    gp100_firmware_runtime_t *runtime = &fixture.runtime;

    /* Power-up is unlocked: a PARA release opens Edit as before. */
    runtime->clock_ms = 10000u;
    assert(!runtime->ui.locked);

    /* A "hold" right after a PARA turn is the push-encoder being turned, not a hold. */
    knob(&fixture, GP100_ENCODER_PARA, true);
    assert(runtime->ui.logical_preset == 1u);
    runtime->clock_ms = 10100u;
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_HOLD);
    assert(!runtime->ui.locked);
    knob(&fixture, GP100_ENCODER_PARA, false);
    assert(runtime->ui.logical_preset == 0u);

    /* Hold PARA in Play: locked, and the release that follows does not open Edit. */
    runtime->clock_ms = 20000u;
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_HOLD);
    /* the hold only starts the LOCKING screen; letting go early changes nothing */
    assert(!runtime->ui.locked && runtime->ui.lock_progress && runtime->ui.mode == GP100_UI_MODE_PLAY);
    assert((fixture.event.live.ui_updates & GP100_UI_UPDATE_REDRAW) != 0u);
    assert(!gp100_firmware_runtime_lock_tick(runtime, 20010u));
    assert(gp100_firmware_runtime_lock_tick(runtime, 20500u) && runtime->ui.lock_progress_ms == 500u);
    assert(!gp100_firmware_runtime_lock_tick(runtime, 20510u));
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    assert(!runtime->ui.locked && !runtime->ui.lock_progress && runtime->ui.mode == GP100_UI_MODE_PLAY);
    assert(!gp100_firmware_runtime_lock_tick(runtime, 22000u));
    /* held for the whole time: locked, auto-repeat is swallowed, and the release does not open Edit */
    runtime->clock_ms = 25000u;
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_HOLD);
    assert(runtime->ui.lock_progress);
    assert(gp100_firmware_runtime_lock_tick(runtime, 25000u + GP100_LOCK_HOLD_MS - 1u));
    assert(!runtime->ui.locked);
    runtime->clock_ms = 25000u + GP100_LOCK_HOLD_MS - 1u;
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_REPEAT);
    assert(runtime->ui.lock_progress && runtime->ui.mode == GP100_UI_MODE_PLAY);
    assert(gp100_firmware_runtime_lock_tick(runtime, 25000u + GP100_LOCK_HOLD_MS));
    assert(runtime->ui.locked && !runtime->ui.lock_progress && !runtime->ui.lock_notice);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    assert(runtime->ui.locked && runtime->ui.mode == GP100_UI_MODE_PLAY);

    /* Touching PARA shows the notice and changes nothing. */
    runtime->clock_ms = 21000u;
    knob(&fixture, GP100_ENCODER_PARA, true);
    assert(runtime->ui.logical_preset == 0u && runtime->ui.lock_notice && runtime->ui.lock_notice_ms == 21000u);
    assert((fixture.event.live.ui_updates & GP100_UI_UPDATE_REDRAW) != 0u);
    runtime->ui.lock_notice = false;

    /* Quick knobs and every other button are ignored. */
    knob(&fixture, GP100_ENCODER_QUICK_1, true);
    knob(&fixture, GP100_ENCODER_QUICK_2, false);
    knob(&fixture, GP100_ENCODER_QUICK_3, true);
    assert(!runtime->preset_modified && runtime->ui.lock_notice);
    static const uint8_t buttons[] = {GP100_BUTTON_EDIT, GP100_BUTTON_EXIT, GP100_BUTTON_SAVE,
                                      GP100_BUTTON_GLOBAL, GP100_BUTTON_DRUM, GP100_BUTTON_PARA};
    for (size_t i = 0u; i < sizeof(buttons); ++i) {
        button(&fixture, buttons[i], GP100_BUTTON_PRESS);
        button(&fixture, buttons[i], GP100_BUTTON_RELEASE);
        assert(runtime->ui.mode == GP100_UI_MODE_PLAY && runtime->ui.locked);
    }
    assert(!runtime->ui.drum_enabled && runtime->ui.logical_preset == 0u);

    /* Footswitches and the expression pedal keep working. */
    button(&fixture, GP100_BUTTON_FOOTSWITCH_PLUS, GP100_BUTTON_RELEASE);
    assert(runtime->ui.logical_preset == 1u && runtime->ui.locked);
    dispatch(&fixture, GP100_EXPRESSION_POSITION_EVENT_PREFIX | 1500u);
    assert(runtime->ui.locked);

    /* Hold PARA again: unlocked, and again the release does not open Edit. */
    runtime->clock_ms = 30000u;
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_HOLD);
    assert(runtime->ui.locked && runtime->ui.lock_progress);   /* "UNLOCKING" */
    assert(gp100_firmware_runtime_lock_tick(runtime, 30000u + GP100_LOCK_HOLD_MS));
    assert(!runtime->ui.locked && !runtime->ui.lock_notice);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    assert(runtime->ui.mode == GP100_UI_MODE_PLAY);
    knob(&fixture, GP100_ENCODER_PARA, false);
    assert(runtime->ui.logical_preset == 0u);
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    assert(runtime->ui.mode == GP100_UI_MODE_EDIT);
}

/* Turning PARA in Play with unsaved edits warns first; footswitches never do. */
static void test_unsaved_warning(void)
{
    static int32_t looper_storage[128];
    patch_fixture_t fixture = {0};
    gp100_settings_record_t settings;
    empty_patch(&fixture.slots[0]);
    empty_patch(&fixture.slots[1]);
    assert(gp100_patch_insert(&fixture.slots[0], 0u, GP100_EFFECT_PRE_FX, 0u) == GP100_PATCH_OK);
    assert(gp100_patch_insert(&fixture.slots[1], 0u, GP100_EFFECT_PRE_FX, 0u) == GP100_PATCH_OK);
    assert(gp100_make_development_settings(&settings));
    assert(gp100_firmware_runtime_init(&fixture.runtime, 0u, &fixture.slots[0], &settings,
                                       looper_storage, 128u, 0u, 239u));
    gp100_firmware_runtime_t *runtime = &fixture.runtime;

    /* Clean preset: PARA switches at once. */
    runtime->clock_ms = 1000u;
    knob(&fixture, GP100_ENCODER_PARA, true);
    assert(runtime->ui.logical_preset == 1u && !runtime->ui.unsaved_warning);
    knob(&fixture, GP100_ENCODER_PARA, false);
    assert(runtime->ui.logical_preset == 0u);

    /* Edit a parameter, return to Play. */
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    knob(&fixture, GP100_ENCODER_QUICK_2, true);
    assert(runtime->preset_modified);
    button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
    assert(runtime->ui.mode == GP100_UI_MODE_PLAY);

    /* First turn: warning only. A turn right after it is part of the same spin and is swallowed. */
    runtime->clock_ms = 2000u;
    knob(&fixture, GP100_ENCODER_PARA, true);
    assert(runtime->ui.logical_preset == 0u && runtime->ui.unsaved_warning && runtime->preset_modified);
    runtime->clock_ms = 2100u;
    knob(&fixture, GP100_ENCODER_PARA, true);
    assert(runtime->ui.logical_preset == 0u && runtime->ui.unsaved_warning);
    /* Expression pedal readings (also sensor noise) do not dismiss it. */
    dispatch(&fixture, GP100_EXPRESSION_POSITION_EVENT_PREFIX | 1500u);
    dispatch(&fixture, GP100_EXPRESSION_POSITION_EVENT_PREFIX | 1600u);
    assert(runtime->ui.unsaved_warning);
    /* A bare button press (a push-encoder can report one while it is turned) does not dismiss it either. */
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_PRESS);
    assert(runtime->ui.unsaved_warning && runtime->ui.mode == GP100_UI_MODE_PLAY);
    /* Another button dismisses the warning. */
    button(&fixture, GP100_BUTTON_DRUM, GP100_BUTTON_RELEASE);
    assert(!runtime->ui.unsaved_warning && runtime->ui.logical_preset == 0u);
    button(&fixture, GP100_BUTTON_DRUM, GP100_BUTTON_RELEASE);
    /* A later turn goes on, in the direction turned, and the edits are gone. */
    runtime->clock_ms = 3000u;
    knob(&fixture, GP100_ENCODER_PARA, true);
    assert(runtime->ui.unsaved_warning);
    runtime->clock_ms = 4000u;
    knob(&fixture, GP100_ENCODER_PARA, true);
    assert(!runtime->ui.unsaved_warning && runtime->ui.logical_preset == 1u);
    assert(!runtime->preset_modified);

    /* Footswitch preset changes never warn. */
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    knob(&fixture, GP100_ENCODER_QUICK_2, true);
    button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
    assert(runtime->preset_modified);
    const uint16_t before = runtime->ui.logical_preset;
    button(&fixture, GP100_BUTTON_FOOTSWITCH_MINUS, GP100_BUTTON_RELEASE);
    assert(runtime->ui.logical_preset != before && !runtime->ui.unsaved_warning);

    /* Global > Editing, Quick 2: warning off. Default (0) is on; PARA then switches at once. */
    int16_t value = -1;
    assert(gp100_settings_get_i16(&runtime->settings, GP100_SETTINGS_UNSAVED_WARNING_OFF, &value) &&
           value == 0);
    assert(gp100_global_adjust_panel_setting(&runtime->settings, GP100_GLOBAL_EDITING, 0u, 1u, false));
    assert(gp100_settings_get_i16(&runtime->settings, GP100_SETTINGS_UNSAVED_WARNING_OFF, &value) &&
           value == 1);
    {
        gp100_global_screen_snapshot_t snap;
        gp100_global_controller_t global;
        gp100_global_controller_init(&global);
        assert(gp100_global_screen_snapshot_from_settings(&snap, &runtime->settings,
                                                          GP100_GLOBAL_EDITING, 0u, "x"));
        assert(snap.controls[1].present && strcmp(snap.controls[1].value, "NO WARN") == 0);
        assert(!snap.controls[0].present);
    }
    runtime->clock_ms = 9000u;
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    knob(&fixture, GP100_ENCODER_QUICK_2, true);
    button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
    assert(runtime->preset_modified && runtime->ui.mode == GP100_UI_MODE_PLAY);
    knob(&fixture, GP100_ENCODER_PARA, true);
    assert(!runtime->ui.unsaved_warning && !runtime->preset_modified);
    assert(gp100_global_adjust_panel_setting(&runtime->settings, GP100_GLOBAL_EDITING, 0u, 1u, true));
    assert(gp100_settings_get_i16(&runtime->settings, GP100_SETTINGS_UNSAVED_WARNING_OFF, &value) &&
           value == 0);
}

/* Playing (stomps, toe switch, tap tempo) changes the working copy without marking it unsaved; edits still do. */
static void test_performance_is_not_unsaved(void)
{
    static int32_t looper_storage[128];
    patch_fixture_t fixture = {0};
    gp100_settings_record_t settings;
    gp100_patch_block_t stomp, linked;
    empty_patch(&fixture.slots[0]);
    empty_patch(&fixture.slots[1]);
    assert(gp100_patch_insert(&fixture.slots[0], 0u, GP100_EFFECT_PRE_FX, 0u) == GP100_PATCH_OK);
    assert(gp100_patch_insert(&fixture.slots[0], 1u, GP100_EFFECT_PRE_FX, 0u) == GP100_PATCH_OK);
    assert(gp100_patch_insert(&fixture.slots[1], 0u, GP100_EFFECT_PRE_FX, 0u) == GP100_PATCH_OK);
    assert(gp100_patch_block_at(&fixture.slots[0], 0u, &stomp));
    stomp.footswitches = 1u;                                   /* footswitch - */
    assert(gp100_patch_update(&fixture.slots[0], &stomp));
    assert(gp100_patch_block_at(&fixture.slots[0], 1u, &linked));
    assert(gp100_patch_expression_set(&fixture.slots[0], &(gp100_patch_expression_t){
        .block_id = linked.id, .parameter = 0u, .heel = 0.0f, .toe = 99.0f}));
    linked.footswitches = GP100_PATCH_FOOTSWITCH_EXP;          /* the toe switch bypasses it */
    assert(gp100_patch_update(&fixture.slots[0], &linked));
    assert(gp100_make_development_settings(&settings));
    assert(gp100_settings_set_i16(&settings, GP100_SETTINGS_FOOTSWITCH_MODE, GP100_FOOTSWITCH_MODE_STOMP));
    gp100_settings_update_crc(&settings);
    assert(gp100_firmware_runtime_init(&fixture.runtime, 0u, &fixture.slots[0], &settings,
                                       looper_storage, 128u, 0u, 239u));
    gp100_firmware_runtime_t *runtime = &fixture.runtime;

    /* Footswitch in Play: the block changes, nothing is "unsaved", PARA switches at once. */
    button(&fixture, GP100_BUTTON_FOOTSWITCH_MINUS, GP100_BUTTON_RELEASE);
    assert(gp100_patch_block_at(&runtime->preset, 0u, &stomp) && !stomp.enabled);
    assert(!runtime->preset_modified && !fixture.event.preset_became_modified);
    assert(!runtime->effects.slots[stomp.id].enabled);

    /* Footswitch in Edit and Drum mode too. */
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    button(&fixture, GP100_BUTTON_FOOTSWITCH_MINUS, GP100_BUTTON_RELEASE);
    assert(gp100_patch_block_at(&runtime->preset, 0u, &stomp) && stomp.enabled);
    assert(!runtime->preset_modified);
    button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
    assert(gp100_ui_runtime_set_mode(&runtime->ui, GP100_UI_MODE_DRUM, &runtime->preset, &runtime->settings));
    button(&fixture, GP100_BUTTON_FOOTSWITCH_MINUS, GP100_BUTTON_RELEASE);
    assert(gp100_patch_block_at(&runtime->preset, 0u, &stomp) && !stomp.enabled);
    assert(!runtime->preset_modified);
    assert(gp100_ui_runtime_set_mode(&runtime->ui, GP100_UI_MODE_PLAY, &runtime->preset, &runtime->settings));

    /* Expression toe switch: flips the pedal's mode and the linked block. */
    gp100_expression_pedal_target_t before_target, after_target;
    assert(gp100_preset_expression_pedal_target(&runtime->preset, &before_target));
    assert(gp100_patch_block_at(&runtime->preset, 1u, &linked));
    const bool linked_before = linked.enabled;
    dispatch(&fixture, GP100_EXPRESSION_ACTIVATE_EVENT_PREFIX | 250u);
    assert(gp100_preset_expression_pedal_target(&runtime->preset, &after_target) && after_target != before_target);
    assert(gp100_patch_block_at(&runtime->preset, 1u, &linked) && linked.enabled != linked_before);
    assert(!runtime->preset_modified);
    dispatch(&fixture, GP100_EXPRESSION_POSITION_EVENT_PREFIX | 100u);
    assert(!runtime->preset_modified);

    /* Tap tempo (no footswitch gesture starts it any more; a hold only leaves it): tap. */
    runtime->ui.tap_tempo_enabled = true;
    button(&fixture, GP100_BUTTON_FOOTSWITCH_MINUS, GP100_BUTTON_RELEASE);
    button(&fixture, GP100_BUTTON_FOOTSWITCH_MINUS, GP100_BUTTON_RELEASE);
    assert(gp100_preset_tempo_bpm(&runtime->preset) == 250u && !runtime->preset_modified);
    button(&fixture, GP100_BUTTON_FOOTSWITCH_MINUS, GP100_BUTTON_HOLD);
    button(&fixture, GP100_BUTTON_FOOTSWITCH_MINUS, GP100_BUTTON_RELEASE);
    assert(!runtime->ui.tap_tempo_enabled);

    runtime->clock_ms = 2000u;
    knob(&fixture, GP100_ENCODER_PARA, true);
    assert(!runtime->ui.unsaved_warning && runtime->ui.logical_preset == 1u);
    knob(&fixture, GP100_ENCODER_PARA, false);
    assert(runtime->ui.logical_preset == 0u);
    /* The stored preset is back: playing changes were never saved. */
    assert(gp100_patch_block_at(&runtime->preset, 0u, &stomp) && stomp.enabled);

    /* A real edit still warns, and playing afterwards does not clear the mark. */
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    knob(&fixture, GP100_ENCODER_QUICK_2, true);
    assert(runtime->preset_modified);
    button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
    button(&fixture, GP100_BUTTON_FOOTSWITCH_MINUS, GP100_BUTTON_RELEASE);
    dispatch(&fixture, GP100_EXPRESSION_ACTIVATE_EVENT_PREFIX | 250u);
    assert(runtime->preset_modified);
    runtime->clock_ms = 4000u;
    knob(&fixture, GP100_ENCODER_PARA, true);
    assert(runtime->ui.unsaved_warning && runtime->ui.logical_preset == 0u);
}

/* A knob, an effect or the tempo put back to where it was is no unsaved edit; anything else stays one. */
static void test_turned_back_is_not_unsaved(void)
{
    static int32_t looper_storage[128];
    patch_fixture_t fixture = {0};
    gp100_settings_record_t settings;
    gp100_clean_preset_t clean = {0};
    gp100_patch_block_t block;
    empty_patch(&fixture.slots[0]);
    for (size_t i = 0u; i < 10u; ++i) {                        /* packed, like every chain of more than 8 */
        assert(gp100_patch_insert(&fixture.slots[0], i, i % 2u == 0u ? GP100_EFFECT_PRE_FX : GP100_EFFECT_EQUALIZER, 0u) == GP100_PATCH_OK);
    }
    empty_patch(&fixture.slots[1]);
    assert(gp100_patch_insert(&fixture.slots[1], 0u, GP100_EFFECT_PRE_FX, 0u) == GP100_PATCH_OK);
    assert(gp100_make_development_settings(&settings));
    for (uint16_t slot = 0u; slot < 2u; ++slot) {
        assert(gp100_firmware_runtime_init(&fixture.runtime, slot, &fixture.slots[slot], &settings,
                                           looper_storage, 128u, 0u, 239u));
        gp100_firmware_runtime_t *runtime = &fixture.runtime;
        memset(&clean, 0, sizeof(clean));
        runtime->preset_modified = true;                       /* never seen clean: stays */
        assert(!gp100_firmware_runtime_settle(runtime, &clean) && runtime->preset_modified);
        runtime->preset_modified = false;
        assert(!gp100_firmware_runtime_settle(runtime, &clean) && clean.known);

        button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
        knob(&fixture, GP100_ENCODER_QUICK_2, false);
        assert(runtime->preset_modified && !gp100_firmware_runtime_settle(runtime, &clean) && runtime->preset_modified);
        knob(&fixture, GP100_ENCODER_QUICK_2, true);
        assert(gp100_firmware_runtime_settle(runtime, &clean) && !runtime->preset_modified);

        /* a tenth there and back is not the same float */
        assert(gp100_patch_block_at(&runtime->preset, 0u, &block));
        const float was = block.parameters[0];
        block.parameters[0] = was + 0.00001f;
        assert(gp100_patch_update(&runtime->preset, &block));
        runtime->preset_modified = true;
        assert(gp100_firmware_runtime_settle(runtime, &clean));
        block.parameters[0] = was - 0.1f;
        assert(gp100_patch_update(&runtime->preset, &block));
        runtime->preset_modified = true;
        assert(!gp100_firmware_runtime_settle(runtime, &clean));
        block.parameters[0] = was;
        block.enabled = !block.enabled;
        assert(gp100_patch_update(&runtime->preset, &block));
        assert(!gp100_firmware_runtime_settle(runtime, &clean));
        block.enabled = !block.enabled;
        assert(gp100_patch_update(&runtime->preset, &block));
        assert(gp100_firmware_runtime_settle(runtime, &clean));

        /* name, level and an expression link are looked at too */
        gp100_preset_record_t before = runtime->preset;
        runtime->preset_modified = true;
        assert(gp100_preset_set_name(&runtime->preset, "Other") && !gp100_firmware_runtime_settle(runtime, &clean));
        runtime->preset = before;
        runtime->preset.bytes[0x274] ^= 1u;
        assert(!gp100_firmware_runtime_settle(runtime, &clean));
        runtime->preset = before;
        assert(gp100_patch_expression_set(&runtime->preset, &(gp100_patch_expression_t){
            .block_id = block.id, .parameter = 0u, .heel = 0.0f, .toe = 50.0f}));
        assert(!gp100_firmware_runtime_settle(runtime, &clean));
        runtime->preset = before;

        /* the tempo: the patch's own counts, the global one does not */
        const uint16_t bpm = gp100_preset_tempo_bpm(&before);
        assert(gp100_preset_set_tempo_bpm(&runtime->preset, (uint16_t)(bpm + 1u)));
        assert(!gp100_firmware_runtime_settle(runtime, &clean));
        runtime->tempo_overlay = true;
        runtime->patch_tempo = bpm;
        assert(gp100_firmware_runtime_settle(runtime, &clean));
        runtime->patch_tempo = (uint16_t)(bpm + 1u);
        runtime->preset_modified = true;
        assert(!gp100_firmware_runtime_settle(runtime, &clean));
        runtime->tempo_overlay = false;
        runtime->preset = before;

        /* what a foot switched while nothing was unsaved belongs to it; another preset's memory is not used */
        block.enabled = !block.enabled;
        assert(gp100_patch_update(&runtime->preset, &block));
        runtime->preset_modified = false;
        assert(!gp100_firmware_runtime_settle(runtime, &clean));
        runtime->preset_modified = true;
        assert(gp100_firmware_runtime_settle(runtime, &clean));
        runtime->preset_modified = true;
        ++runtime->ui.logical_preset;
        assert(!gp100_firmware_runtime_settle(runtime, &clean) && runtime->preset_modified);
    }
}

static bool load_any(void *context, uint16_t index, gp100_preset_record_t *preset)
{
    const patch_fixture_t *fixture = context;
    if (index >= GP100_USER_PRESETS) {
        return false;
    }
    *preset = fixture->slots[index % 2u];
    return true;
}

static void press_any(patch_fixture_t *fixture, uint32_t code)
{
    const gp100_event_t event = {.code = code};
    assert(gp100_firmware_runtime_handle_event(
        &fixture->runtime, &event, load_any, fixture, &fixture->event));
}

static void tap(patch_fixture_t *fixture, uint8_t control)
{
    press_any(fixture, gp100_button_event_code(control, GP100_BUTTON_PRESS));
    press_any(fixture, gp100_button_event_code(control, GP100_BUTTON_RELEASE));
}

static void turn(patch_fixture_t *fixture, uint8_t control, bool forward, uint8_t amount)
{
    press_any(fixture, gp100_encoder_event_code(control, forward, amount));
}

/* Looper PARA wrap and warning, Save's short EDIT, the Global menu, help over an open picker, "Edit tone". */
static void test_menu_navigation(void)
{
    static int32_t looper_storage[128];
    patch_fixture_t fixture = {0};
    gp100_settings_record_t settings;
    empty_patch(&fixture.slots[0]);
    empty_patch(&fixture.slots[1]);
    assert(gp100_patch_insert(&fixture.slots[0], 0u, GP100_EFFECT_PRE_FX, 0u) == GP100_PATCH_OK);
    assert(gp100_make_development_settings(&settings));
    assert(gp100_firmware_runtime_init(&fixture.runtime, 0u, &fixture.slots[0], &settings,
                                       looper_storage, 128u, 0u, 239u));
    gp100_firmware_runtime_t *runtime = &fixture.runtime;
    runtime->clock_ms = 1000u;

    /* Save: a short EDIT press keeps the screen and the typed name. */
    tap(&fixture, GP100_BUTTON_SAVE);
    assert(runtime->ui.mode == GP100_UI_MODE_SAVE);
    turn(&fixture, GP100_ENCODER_QUICK_1, true, 1u);
    char typed[sizeof(runtime->ui.save.name)];
    memcpy(typed, runtime->ui.save.name, sizeof(typed));
    tap(&fixture, GP100_BUTTON_EDIT);
    assert(runtime->ui.mode == GP100_UI_MODE_SAVE && memcmp(typed, runtime->ui.save.name, sizeof(typed)) == 0);
    tap(&fixture, GP100_BUTTON_EXIT);

    /* Global menu: wraps, GLOBAL closes it, it opens where it was left. */
    press_any(&fixture, gp100_button_event_code(GP100_BUTTON_GLOBAL, GP100_BUTTON_RELEASE));
    assert(runtime->ui.mode == GP100_UI_MODE_GLOBAL && runtime->ui.global.menu_item == GP100_GLOBAL_IO);
    turn(&fixture, GP100_ENCODER_PARA, false, 1u);
    assert(runtime->ui.global.menu_item == GP100_GLOBAL_ABOUT);
    tap(&fixture, GP100_BUTTON_GLOBAL);
    assert(runtime->ui.mode == GP100_UI_MODE_PLAY);
    tap(&fixture, GP100_BUTTON_GLOBAL);
    assert(runtime->ui.mode == GP100_UI_MODE_GLOBAL && runtime->ui.global.menu_item == GP100_GLOBAL_ABOUT);

    /* A fast turn of the global BPM knob takes bigger steps. */
    runtime->ui.global.menu_item = GP100_GLOBAL_TEMPO_SOURCE;
    turn(&fixture, GP100_ENCODER_QUICK_1, true, 1u);
    int16_t bpm = 0, faster = 0;
    assert(gp100_settings_get_i16(&runtime->settings, GP100_SETTINGS_GLOBAL_BPM, &bpm));
    turn(&fixture, GP100_ENCODER_QUICK_2, true, 8u);
    assert(gp100_settings_get_i16(&runtime->settings, GP100_SETTINGS_GLOBAL_BPM, &faster) && faster == bpm + 8);
    turn(&fixture, GP100_ENCODER_QUICK_1, false, 1u);
    tap(&fixture, GP100_BUTTON_EXIT);

    /* The Drum screen's BPM knob too, with the patch's tempo and with the drums' own. */
    for (int16_t from_patch = 0; from_patch < 2; ++from_patch) {
        assert(gp100_settings_set_i16(&runtime->settings, GP100_SETTINGS_DRUM_BPM_FROM_PATCH, from_patch));
        gp100_settings_update_crc(&runtime->settings);
        assert(gp100_ui_runtime_set_mode(&runtime->ui, GP100_UI_MODE_DRUM, &runtime->preset, &runtime->settings));
        int16_t own = 0;
        assert(gp100_settings_get_i16(&runtime->settings, GP100_SETTINGS_DRUM_TEMPO, &own));
        const int before = from_patch ? (int)gp100_preset_tempo_bpm(&runtime->preset) : own;
        turn(&fixture, GP100_DRUM_CONTROL_TEMPO, true, 8u);
        assert(gp100_settings_get_i16(&runtime->settings, GP100_SETTINGS_DRUM_TEMPO, &own));
        assert((from_patch ? (int)gp100_preset_tempo_bpm(&runtime->preset) : own) == before + 8);
        tap(&fixture, GP100_BUTTON_EXIT);
    }
    runtime->preset_modified = false;

    /* Help over the effect list: GLOBAL hold opens it, EXIT or GLOBAL returns to the same list. */
    tap(&fixture, GP100_BUTTON_EDIT);
    tap(&fixture, GP100_BUTTON_EDIT);
    assert(runtime->ui.patch_editor.picker == GP100_PATCH_PICK_EFFECT);
    turn(&fixture, GP100_ENCODER_PARA, true, 1u);
    press_any(&fixture, GP100_UI_TICK_EVENT_CODE);
    const uint8_t choice = runtime->ui.patch_editor.choice;
    const gp100_preset_record_t edited = runtime->preset;
    for (int by_global = 0; by_global < 2; ++by_global) {
        press_any(&fixture, gp100_button_event_code(GP100_BUTTON_GLOBAL, GP100_BUTTON_PRESS));
        press_any(&fixture, gp100_button_event_code(GP100_BUTTON_GLOBAL, GP100_BUTTON_HOLD));
        press_any(&fixture, gp100_button_event_code(GP100_BUTTON_GLOBAL, GP100_BUTTON_RELEASE));
        assert(runtime->ui.mode == GP100_UI_MODE_GLOBAL && runtime->ui.global.view == GP100_GLOBAL_VIEW_GUIDE);
        tap(&fixture, by_global ? GP100_BUTTON_GLOBAL : GP100_BUTTON_EXIT);
        assert(runtime->ui.mode == GP100_UI_MODE_EDIT);
        assert(runtime->ui.patch_editor.picker == GP100_PATCH_PICK_EFFECT && runtime->ui.patch_editor.choice == choice);
        assert(memcmp(&edited, &runtime->preset, sizeof(edited)) == 0);
    }
    assert(runtime->ui.global.menu_item == GP100_GLOBAL_TEMPO_SOURCE);   /* help did not move the menu */
    tap(&fixture, GP100_BUTTON_PARA);
    assert(runtime->preset_modified);
    tap(&fixture, GP100_BUTTON_EXIT);
    assert(runtime->ui.mode == GP100_UI_MODE_PLAY);

    /* Looper: PARA with unsaved edits warns first, and wraps at both ends. */
    assert(gp100_ui_runtime_set_mode(&runtime->ui, GP100_UI_MODE_LOOPER, &runtime->preset, &runtime->settings));
    runtime->clock_ms = 2000u;
    turn(&fixture, GP100_ENCODER_PARA, false, 1u);
    assert(runtime->ui.unsaved_warning && runtime->ui.logical_preset == 0u);
    runtime->clock_ms = 3000u;
    turn(&fixture, GP100_ENCODER_PARA, false, 1u);
    assert(!runtime->ui.unsaved_warning && runtime->ui.logical_preset == GP100_USER_PRESETS - 1u);
    turn(&fixture, GP100_ENCODER_PARA, true, 1u);
    assert(runtime->ui.logical_preset == 0u);

    /* Looper: holding GLOBAL opens the guide and comes back; a short press opens the Global menu. */
    press_any(&fixture, gp100_button_event_code(GP100_BUTTON_GLOBAL, GP100_BUTTON_PRESS));
    assert(runtime->ui.mode == GP100_UI_MODE_LOOPER);
    press_any(&fixture, gp100_button_event_code(GP100_BUTTON_GLOBAL, GP100_BUTTON_HOLD));
    press_any(&fixture, gp100_button_event_code(GP100_BUTTON_GLOBAL, GP100_BUTTON_RELEASE));
    assert(runtime->ui.mode == GP100_UI_MODE_GLOBAL && runtime->ui.global.view == GP100_GLOBAL_VIEW_GUIDE);
    assert(runtime->ui.global.guide_page == gp100_guide_page_for_mode(GP100_UI_MODE_LOOPER, false));
    tap(&fixture, GP100_BUTTON_EXIT);
    assert(runtime->ui.mode == GP100_UI_MODE_LOOPER);
    tap(&fixture, GP100_BUTTON_GLOBAL);
    assert(runtime->ui.mode == GP100_UI_MODE_GLOBAL && runtime->ui.global.view == GP100_GLOBAL_VIEW_MENU);
    tap(&fixture, GP100_BUTTON_GLOBAL);
    assert(gp100_ui_runtime_set_mode(&runtime->ui, GP100_UI_MODE_LOOPER, &runtime->preset, &runtime->settings));

    /* Looper > EDIT menu > Edit tone: EXIT goes back, also after a footswitch preset change. */
    tap(&fixture, GP100_BUTTON_EDIT);
    assert(runtime->ui.loop_drums_menu.open);
    turn(&fixture, GP100_ENCODER_PARA, true, 1u);
    runtime->ui.loop_drums_menu.selected = GP100_LOOP_DRUMS_ROW_EDIT_TONE;
    tap(&fixture, GP100_BUTTON_PARA);
    assert(runtime->ui.mode == GP100_UI_MODE_EDIT);
    tap(&fixture, GP100_BUTTON_FOOTSWITCH_PLUS);
    tap(&fixture, GP100_BUTTON_EXIT);
    assert(runtime->ui.mode == GP100_UI_MODE_LOOPER && !runtime->ui.looper_pair_release_guard);
    press_any(&fixture, gp100_button_event_code(GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE));
    assert(runtime->ui.mode == GP100_UI_MODE_PLAY);
    tap(&fixture, GP100_BUTTON_EDIT);
    tap(&fixture, GP100_BUTTON_EXIT);
    assert(runtime->ui.mode == GP100_UI_MODE_PLAY);   /* a normal visit to Edit still leaves to Play */
}

static void test_stomp_thumbnails(void)
{
    static uint16_t pixels[160u * 128u];
    gp100_display_canvas_t canvas;
    gp100_play_screen_theme_t theme;
    gp100_play_screen_snapshot_t screen;
    gp100_preset_record_t preset;
    gp100_settings_record_t settings;
    uint16_t logical_preset = 0u;
    const gp100_bitmap_font_t *font = gp100_development_font_5x7();

    assert(gp100_display_canvas_init(&canvas, pixels, 160u, 128u, 160u));
    assert(gp100_play_screen_default_theme(&theme, font, font, font));
    empty_patch(&preset);
    assert(gp100_make_development_settings(&settings));
    assert(gp100_settings_set_i16(&settings, GP100_SETTINGS_FOOTSWITCH_MODE,
                                  GP100_FOOTSWITCH_MODE_STOMP));
    assert(gp100_patch_insert(&preset, 0u, GP100_EFFECT_PRE_FX, 0u) == GP100_PATCH_OK);
    assert(gp100_patch_insert(&preset, 1u, GP100_EFFECT_PRE_FX, 5u) == GP100_PATCH_OK);
    assert(gp100_patch_insert(&preset, 2u, GP100_EFFECT_AMPLIFIER, 0u) == GP100_PATCH_OK);
    for (size_t i = 0u; i < 3u; ++i) {
        gp100_patch_block_t block;
        assert(gp100_patch_block_at(&preset, i, &block));
        block.footswitches = i < 2u ? 1u : 2u;
        block.enabled = i != 1u;
        assert(gp100_patch_update(&preset, &block));
    }

    assert(gp100_play_screen_snapshot_from_records(
        &screen, logical_preset, &preset, &settings, false, false));
    assert(screen.stomp_count[0] == 2u && screen.stomp_count[1] == 1u);
    assert(screen.stomp_effects[0][0].algorithm == 0u &&
           screen.stomp_effects[0][1].algorithm == 5u);
    assert(gp100_play_screen_render(&canvas, &screen, &theme));
    assert(pixels[61u * 160u + 21u] == theme.accent_rgb565);
    assert(pixels[61u * 160u + 99u] == theme.accent_rgb565);
    assert(pixels[86u * 160u + 43u] == theme.accent_rgb565);
    assert(pixels[86u * 160u + 71u] != theme.accent_rgb565);
    assert(pixels[86u * 160u + 135u] == theme.accent_rgb565);

    assert(gp100_play_footswitch(&settings, &preset, &logical_preset, 0u) ==
           GP100_PLAY_ACTION_PRESET_CHANGED);
    assert(gp100_play_screen_snapshot_from_records(
        &screen, logical_preset, &preset, &settings, false, false));
    assert(gp100_play_screen_render(&canvas, &screen, &theme));
    assert(pixels[59u * 160u + 21u] == theme.track_rgb565);
    assert(pixels[61u * 160u + 21u] == theme.middle_rgb565);
    assert(pixels[61u * 160u + 99u] == theme.accent_rgb565);
    assert(pixels[86u * 160u + 43u] != theme.accent_rgb565);
    assert(pixels[86u * 160u + 71u] == theme.accent_rgb565);
    assert(pixels[86u * 160u + 135u] == theme.accent_rgb565);

    empty_patch(&preset);
    for (size_t i = 0u; i < GP100_PATCH_V1_BLOCKS; ++i) {
        gp100_patch_block_t block;
        assert(gp100_patch_insert(&preset, i, GP100_EFFECT_PRE_FX, 3u) == GP100_PATCH_OK);
        assert(gp100_patch_block_at(&preset, i, &block));
        block.footswitches = 3u;
        assert(gp100_patch_update(&preset, &block));
    }
    assert(gp100_play_screen_snapshot_from_records(
        &screen, logical_preset, &preset, &settings, false, false));
    assert(screen.stomp_count[0] == 8u && screen.stomp_count[1] == 8u);
    assert(gp100_play_screen_render(&canvas, &screen, &theme));
    assert(pixels[89u * 160u + 73u] == theme.accent_rgb565);
    assert(pixels[89u * 160u + 151u] == theme.accent_rgb565);
    assert(pixels[90u * 160u + 77u] == theme.accent_rgb565);
    assert(pixels[90u * 160u + 79u] == theme.track_rgb565);
    assert(pixels[90u * 160u + 155u] == theme.accent_rgb565);

    /* More than two rows: seven pedals and "+N" in the eighth place, nothing below the frame. */
    for (size_t i = GP100_PATCH_V1_BLOCKS; i < GP100_PATCH_MAX_BLOCKS; ++i) {
        gp100_patch_block_t block;
        assert(gp100_patch_insert(&preset, i, GP100_EFFECT_PRE_FX, 3u) == GP100_PATCH_OK);
        assert(gp100_patch_block_at(&preset, i, &block));
        block.footswitches = 3u;
        assert(gp100_patch_update(&preset, &block));
    }
    assert(gp100_play_screen_snapshot_from_records(
        &screen, logical_preset, &preset, &settings, false, false));
    assert(screen.stomp_count[0] == GP100_PATCH_MAX_BLOCKS);
    assert(gp100_play_screen_render(&canvas, &screen, &theme));
    assert(pixels[89u * 160u + 73u] != theme.accent_rgb565);   /* the eighth pedal is gone */
}

static void test_limits(void)
{
    gp100_preset_record_t preset;
    empty_patch(&preset);
    for (size_t i = 0; i < GP100_PATCH_MAX_BLOCKS; ++i) {
        assert(gp100_patch_insert(&preset, i, GP100_EFFECT_DISTORTION, 18u) ==
               GP100_PATCH_OK);
    }
    const gp100_preset_record_t full = preset;
    assert(gp100_patch_insert(&preset, 0u, GP100_EFFECT_MODULATION, 0u) ==
           GP100_PATCH_FULL);
    assert(memcmp(&preset, &full, sizeof(preset)) == 0);
    assert(gp100_patch_remove(&preset, 3u));
    assert(gp100_patch_insert(&preset, 3u, GP100_EFFECT_MODULATION, 0u) ==
           GP100_PATCH_OK);

    empty_patch(&preset);
    const size_t delays = GP100_PATCH_DSP_BYTES / gp100_patch_state_bytes(GP100_EFFECT_DELAY, 11u);
    assert(delays >= 9u);
    for (size_t i = 0; i < delays; ++i) {
        assert(gp100_patch_insert(&preset, i, GP100_EFFECT_DELAY, 11u) == GP100_PATCH_OK);
    }
    assert(gp100_patch_insert(&preset, 2u, GP100_EFFECT_DELAY, 11u) ==
           GP100_PATCH_MEMORY_LIMIT);
    /* A short one still fits beside them, and may not become a long one. */
    assert(gp100_patch_state_bytes(GP100_EFFECT_DELAY, 6u) * 10u < gp100_patch_state_bytes(GP100_EFFECT_DELAY, 11u));
    assert(gp100_patch_state_bytes(GP100_EFFECT_DELAY, 0u) * 9u < gp100_patch_state_bytes(GP100_EFFECT_DELAY, 11u) * 5u);
    assert(gp100_patch_insert(&preset, 2u, GP100_EFFECT_DELAY, 6u) == GP100_PATCH_OK);

    empty_patch(&preset);
    /* Any amplifier that fills the limit so that the octaver and the wah still fit and the distortion does not: the charges are
     * measured anew with every release, so none is named here. */
    const unsigned octave = gp100_patch_effect_cpu_cost(GP100_EFFECT_PRE_FX, 9u);
    const unsigned touch = gp100_patch_effect_cpu_cost(GP100_EFFECT_PRE_FX, 5u);
    const unsigned drive = gp100_patch_effect_cpu_cost(GP100_EFFECT_DISTORTION, 0u);
    size_t filler = 0u;
    size_t amps = 0u;
    for (; filler < 46u; ++filler) {
        const unsigned amp = gp100_patch_effect_cpu_cost(GP100_EFFECT_AMPLIFIER, filler);
        const unsigned left = gp100_patch_cpu_budget() % amp;
        amps = gp100_patch_cpu_budget() / amp;
        if (amps + 1u < GP100_PATCH_MAX_BLOCKS && octave <= left && touch <= left && drive > left) {
            break;
        }
    }
    assert(filler < 46u);
    for (size_t i = 0; i < amps; ++i) {
        assert(gp100_patch_insert(&preset, i, GP100_EFFECT_AMPLIFIER, filler) ==
               GP100_PATCH_OK);
    }
    assert(gp100_patch_insert(&preset, 0u, GP100_EFFECT_AMPLIFIER, filler) ==
           GP100_PATCH_CPU_LIMIT);
    assert(gp100_patch_insert(&preset, amps, GP100_EFFECT_PRE_FX, 9u) ==
           GP100_PATCH_OK);
    gp100_patch_block_t octaver;
    assert(gp100_patch_block_at(&preset, amps, &octaver));
    octaver.footswitches = 2u;
    assert(gp100_patch_update(&preset, &octaver));
    const gp100_preset_record_t before = preset;
    assert(gp100_patch_replace(&preset, amps, GP100_EFFECT_DISTORTION, 0u) ==
           GP100_PATCH_CPU_LIMIT);
    assert(memcmp(&preset, &before, sizeof(preset)) == 0);
    assert(gp100_patch_replace(&preset, amps, GP100_EFFECT_PRE_FX, 5u) ==
           GP100_PATCH_OK);
    gp100_patch_block_t wah;
    assert(gp100_patch_block_at(&preset, amps, &wah));
    assert(wah.id == octaver.id && wah.footswitches == 2u && wah.algorithm == 5u);

    empty_patch(&preset);
    assert(gp100_patch_insert(&preset, 0u, GP100_EFFECT_PRE_FX, 9u) == GP100_PATCH_OK);
    assert(gp100_patch_insert(&preset, 1u, GP100_EFFECT_PRE_FX, 5u) == GP100_PATCH_OK);
    assert(gp100_patch_insert(&preset, 2u, GP100_EFFECT_PRE_FX, 0u) == GP100_PATCH_OK);
    assert(gp100_patch_insert(&preset, 3u, GP100_EFFECT_DISTORTION, 1u) == GP100_PATCH_OK);
    assert(gp100_patch_insert(&preset, 4u, GP100_EFFECT_DISTORTION, 12u) == GP100_PATCH_OK);
    assert(gp100_patch_insert(&preset, 5u, GP100_EFFECT_AMPLIFIER, 0u) == GP100_PATCH_OK);
    assert(gp100_patch_insert(&preset, 6u, GP100_EFFECT_CABINET, 0u) == GP100_PATCH_OK);
}


/* ---- more than 8 blocks (chain version 2) ---------------------------------------------------------- */

static uint32_t next_random(uint32_t *state)
{
    *state ^= *state << 13;
    *state ^= *state >> 17;
    *state ^= *state << 5;
    return *state;
}

static void expect_chain(const gp100_preset_record_t *preset, const gp100_patch_block_t *model, size_t count)
{
    assert(gp100_patch_validate_stored(preset));
    assert(gp100_patch_count(preset) == count);
    assert(preset->bytes[0x0e] == (count > GP100_PATCH_V1_BLOCKS ? 2u : preset->bytes[0x0e]));
    if (count <= GP100_PATCH_V1_BLOCKS) {
        assert(preset->bytes[0x0e] == 1u);
    }
    uint32_t seen = 0u;
    for (size_t i = 0; i < count; ++i) {
        gp100_patch_block_t block;
        assert(gp100_patch_block_at(preset, i, &block));
        assert(block.family == model[i].family && block.algorithm == model[i].algorithm);
        assert(block.enabled == model[i].enabled && block.footswitches == model[i].footswitches);
        assert(memcmp(block.parameters, model[i].parameters, sizeof(block.parameters)) == 0);
        assert(block.id < GP100_PATCH_MAX_BLOCKS && (seen & (UINT32_C(1) << block.id)) == 0u);
        seen |= UINT32_C(1) << block.id;
    }
}

/* Small effects (2 DSP units), so that 32 of them fit the budget. */
static const struct { gp100_effect_family_t family; size_t algorithm; } small_effects[] = {
    {GP100_EFFECT_DISTORTION, 18u}, {GP100_EFFECT_NOISE_REDUCTION, 0u}, {GP100_EFFECT_NOISE_REDUCTION, 1u},
    {GP100_EFFECT_DELAY, 1u}, {GP100_EFFECT_PRE_FX, 3u},
};

static void test_long_chain_random_edits(void)
{
    static gp100_patch_block_t model[GP100_PATCH_MAX_BLOCKS];
    gp100_preset_record_t preset;
    uint32_t state = 12345u;
    size_t count = 0u;
    size_t longest = 0u;
    unsigned full = 0u;

    empty_patch(&preset);
    for (unsigned step = 0; step < 20000u; ++step) {
        const uint32_t what = next_random(&state) % 100u;
        const size_t position = count != 0u ? next_random(&state) % count : 0u;
        const size_t pick = next_random(&state) % (sizeof(small_effects) / sizeof(small_effects[0]));
        const gp100_preset_record_t before = preset;
        /* grow and shrink in long phases, so that the chain crosses 8 and reaches 32 many times */
        const bool growing = (step / 500u) % 2u == 0u;
        if (what < (growing ? 45u : 10u)) {
            const size_t at = next_random(&state) % (count + 1u);
            const gp100_patch_result_t result =
                gp100_patch_insert(&preset, at, small_effects[pick].family, small_effects[pick].algorithm);
            if (result == GP100_PATCH_OK) {
                memmove(&model[at + 1u], &model[at], (count - at) * sizeof(model[0]));
                assert(gp100_patch_block_at(&preset, at, &model[at]));
                assert(model[at].enabled && model[at].family == small_effects[pick].family);
                ++count;
            } else {
                assert(result == GP100_PATCH_FULL || result == GP100_PATCH_CPU_LIMIT || result == GP100_PATCH_MEMORY_LIMIT);
                assert(memcmp(&before, &preset, sizeof(preset)) == 0);
                ++full;
            }
        } else if (what < 55u) {
            if (count != 0u && !growing) {
                assert(gp100_patch_remove(&preset, position));
                memmove(&model[position], &model[position + 1u], (count - position - 1u) * sizeof(model[0]));
                --count;
            }
        } else if (what < 70u && count != 0u) {
            const size_t to = next_random(&state) % count;
            const gp100_patch_block_t moved = model[position];
            assert(gp100_patch_move(&preset, position, to));
            if (position < to) {
                memmove(&model[position], &model[position + 1u], (to - position) * sizeof(model[0]));
            } else {
                memmove(&model[to + 1u], &model[to], (position - to) * sizeof(model[0]));
            }
            model[to] = moved;
        } else if (count != 0u) {
            /* a knob: whole numbers, tenths, and values that need the exact float */
            gp100_patch_block_t block;
            assert(gp100_patch_block_at(&preset, position, &block));
            const uint32_t value = next_random(&state);
            const size_t knob = value % 3u;
            const float choices[] = {(float)(value % 100u), (float)(value % 1000u) / 10.0f, -(float)(value % 50u),
                                     (float)(value % 100000u) / 977.0f};
            block.parameters[knob] = choices[(value >> 8) % 4u];
            block.enabled = (value & 0x10000u) != 0u;
            block.footswitches = (uint8_t)((value >> 17) & 3u);
            if (gp100_patch_update(&preset, &block)) {
                gp100_patch_block_t back;
                assert(gp100_patch_block_at(&preset, position, &back));
                /* only a chain with no room at all may round a value */
                if (memcmp(back.parameters, block.parameters, sizeof(back.parameters)) != 0) {
                    assert(fabsf(back.parameters[knob] - block.parameters[knob]) < 0.06f);
                }
                model[position] = back;
            }
        }
        if (count > longest) {
            longest = count;
        }
        expect_chain(&preset, model, count);
    }
    assert(longest == GP100_PATCH_MAX_BLOCKS && full != 0u);
}

/* 8 -> 9 -> 8: same effects, order, switches, knobs and expression link; stored as version 1 again. */
static void test_long_chain_and_back(void)
{
    gp100_preset_record_t preset;
    gp100_patch_block_t before[GP100_PATCH_V1_BLOCKS];
    empty_patch(&preset);
    for (size_t i = 0; i < GP100_PATCH_V1_BLOCKS; ++i) {
        assert(gp100_patch_insert(&preset, 0u, GP100_EFFECT_PRE_FX, 3u) == GP100_PATCH_OK);
    }
    assert(gp100_patch_insert(&preset, 2u, GP100_EFFECT_AMPLIFIER, 0u) == GP100_PATCH_FULL ||
           gp100_patch_count(&preset) == 9u);
    assert(gp100_patch_remove(&preset, 2u));
    assert(gp100_patch_remove(&preset, 0u));
    assert(gp100_patch_insert(&preset, 3u, GP100_EFFECT_MODULATION, 0u) == GP100_PATCH_OK);
    gp100_patch_block_t block;
    assert(gp100_patch_block_at(&preset, 3u, &block));
    block.footswitches = 2u;
    block.parameters[1] = 43.7283f;
    assert(gp100_patch_update(&preset, &block));
    const gp100_patch_expression_t link = {.block_id = block.id, .parameter = 0u, .heel = 1.0f, .toe = 55.0f};
    assert(gp100_patch_expression_set(&preset, &link));
    assert(gp100_patch_block_at(&preset, 3u, &block));
    block.footswitches = GP100_PATCH_FOOTSWITCH_EXP;
    assert(gp100_patch_update(&preset, &block));
    for (size_t i = 0; i < GP100_PATCH_V1_BLOCKS; ++i) {
        if (i >= gp100_patch_count(&preset)) {
            assert(gp100_patch_insert(&preset, i, GP100_EFFECT_DISTORTION, 18u) == GP100_PATCH_OK);
        }
        assert(gp100_patch_block_at(&preset, i, &before[i]));
    }
    assert(preset.bytes[0x0e] == 1u);
    assert(gp100_patch_insert(&preset, 5u, GP100_EFFECT_DELAY, 1u) == GP100_PATCH_OK);
    assert(preset.bytes[0x0e] == 2u && gp100_patch_count(&preset) == 9u);
    gp100_patch_expression_t got;
    assert(gp100_patch_expression_get(&preset, &got, &block) && got.block_id == block.id);
    assert(block.footswitches == GP100_PATCH_FOOTSWITCH_EXP && block.parameters[1] == 43.7283f);
    assert(gp100_patch_remove(&preset, 5u));
    assert(preset.bytes[0x0e] == 1u && gp100_patch_count(&preset) == 8u);
    for (size_t i = 0; i < 8u; ++i) {
        assert(gp100_patch_block_at(&preset, i, &block));
        assert(block.id == i && block.family == before[i].family && block.algorithm == before[i].algorithm);
        assert(block.enabled == before[i].enabled && block.footswitches == before[i].footswitches);
        assert(memcmp(block.parameters, before[i].parameters, sizeof(block.parameters)) == 0);
    }
    assert(gp100_patch_expression_get(&preset, &got, NULL) && got.block_id == 3u && got.toe == 55.0f);
}

/* Damaged version 2 records with a valid CRC must be refused or read without leaving the record. */
static void test_long_chain_damaged(void)
{
    gp100_preset_record_t good;
    empty_patch(&good);
    for (size_t i = 0; i < 12u; ++i) {
        assert(gp100_patch_insert(&good, i, GP100_EFFECT_PRE_FX, 3u) == GP100_PATCH_OK);
    }
    assert(gp100_patch_validate(&good));
    gp100_preset_record_t bad = good;
    bad.bytes[0x0f] = 33u;                          /* too many */
    gp100_preset_update_crc(&bad);
    assert(!gp100_patch_validate_stored(&bad));
    bad = good;
    bad.bytes[0x0f] = 8u;                           /* a short chain is never packed */
    gp100_preset_update_crc(&bad);
    assert(!gp100_patch_validate_stored(&bad));
    bad = good;
    bad.bytes[0x23f] = 1u;                          /* something after the last block */
    gp100_preset_update_crc(&bad);
    assert(!gp100_patch_validate_stored(&bad));
    uint32_t state = 99u;
    for (unsigned i = 0; i < 20000u; ++i) {
        bad = good;
        const unsigned changes = 1u + next_random(&state) % 8u;
        for (unsigned c = 0; c < changes; ++c) {
            const size_t at = 0x0eu + next_random(&state) % (0x24cu - 0x0eu);
            bad.bytes[at] = (uint8_t)next_random(&state);
        }
        if (i % 3u == 0u) {
            bad.bytes[0x0e] = 2u;
        }
        gp100_preset_update_crc(&bad);
        const bool ok = gp100_patch_validate_stored(&bad);
        gp100_patch_block_t block;
        for (size_t p = 0; p < 34u; ++p) {
            (void)gp100_patch_block_at(&bad, p, &block);
        }
        if (ok) {   /* edits on anything accepted stay inside the record too */
            (void)gp100_patch_insert(&bad, 0u, GP100_EFFECT_PRE_FX, 3u);
            (void)gp100_patch_move(&bad, 0u, gp100_patch_count(&bad) - 1u);
            (void)gp100_patch_remove(&bad, 0u);
        }
    }
}

/* A preset with 11 effects as 0.11 to 0.17 of DmytroNikitchenko's fork stored it (another packed form, the same version number). */
static void test_import_from_the_fork(void)
{
    static const uint8_t record[] = {
        0x00, 0x00, 0x4c, 0x6f, 0x6e, 0x67, 0x20, 0x63, 0x68, 0x61, 0x69, 0x6e, 0x00, 0x00, 0x02, 0x0b,
        0x20, 0x14, 0x00, 0x1b, 0x10, 0x27, 0x21, 0x21, 0x00, 0x00, 0x1a, 0x27, 0x04, 0x29, 0x29, 0x37,
        0x03, 0x21, 0x6a, 0x27, 0x15, 0x27, 0x10, 0x27, 0x62, 0x31, 0x01, 0x21, 0x24, 0x27, 0x04, 0x29,
        0x04, 0x29, 0xc3, 0x12, 0x00, 0x0e, 0x2e, 0x27, 0x24, 0x56, 0x01, 0x3c, 0x44, 0x25, 0x10, 0x27,
        0x10, 0x27, 0x10, 0x27, 0x10, 0x27, 0x25, 0x25, 0x07, 0x2b, 0x10, 0x27, 0x42, 0x27, 0xa6, 0x47,
        0x03, 0x08, 0x4c, 0x27, 0x15, 0x27, 0x04, 0x29, 0x10, 0x27, 0x07, 0x98, 0x09, 0x03, 0x56, 0x27,
        0x04, 0x29, 0x98, 0x3a, 0xd8, 0x27, 0x04, 0x29, 0xb0, 0x36, 0x10, 0x27, 0x10, 0x27, 0x10, 0x27,
        0x28, 0x69, 0x0a, 0x09, 0x60, 0x27, 0x04, 0x29, 0x04, 0x29, 0x10, 0x27, 0x10, 0x27, 0x10, 0x27,
        0x2a, 0x51, 0x0c, 0x05, 0x74, 0x27, 0x04, 0x29, 0x04, 0x29, 0x04, 0x29, 0x04, 0x29,
    };
    gp100_preset_record_t preset;
    gp100_patch_block_t block;
    empty_patch(&preset);
    assert(!gp100_patch_import(&preset));
    memcpy(preset.bytes, record, sizeof(record));
    gp100_preset_update_crc(&preset);
    assert(!gp100_patch_validate_stored(&preset));
    assert(gp100_patch_import(&preset) && gp100_patch_validate_stored(&preset));
    assert(gp100_patch_count(&preset) == 11u);
    assert(gp100_patch_block_at(&preset, 1u, &block) && block.id == 1u && block.family == GP100_EFFECT_PRE_FX &&
           block.algorithm == 0u && block.enabled && block.parameters[0] == 1.0f && block.parameters[1] == 50.0f);
    assert(gp100_patch_block_at(&preset, 5u, &block) && block.family == GP100_EFFECT_EQUALIZER &&
           block.parameters[0] == -46.0f);
    assert(gp100_patch_block_at(&preset, 8u, &block) && block.family == GP100_EFFECT_DELAY && !block.enabled &&
           block.parameters[2] == 500.0f);
    const gp100_preset_record_t imported = preset;
    assert(!gp100_patch_import(&preset) && memcmp(&preset, &imported, sizeof(preset)) == 0);
    /* a chain of this firmware is never mistaken for one of the fork */
    uint32_t state = 7u;
    for (unsigned round = 0u; round < 400u; ++round) {
        empty_patch(&preset);
        while (gp100_patch_count(&preset) < 9u + round % 8u) {
            const gp100_effect_family_t family = (gp100_effect_family_t)(next_random(&state) % GP100_EFFECT_FAMILY_COUNT);
            const size_t algorithm = next_random(&state) % gp100_effect_algorithm_count(family);
            if (gp100_patch_insert(&preset, 0u, family, algorithm) != GP100_PATCH_OK &&
                gp100_patch_insert(&preset, 0u, GP100_EFFECT_PRE_FX, 3u) != GP100_PATCH_OK) {
                break;
            }
        }
        if (gp100_patch_count(&preset) > 8u) {
            assert(!gp100_patch_import(&preset));
        }
    }
}

static void start_with(patch_fixture_t *fixture, gp100_picker_effect_t effect, size_t effects, bool live_preview)
{
    static int32_t looper_storage[128];
    gp100_settings_record_t settings;

    empty_patch(&fixture->slots[0]);
    empty_patch(&fixture->slots[1]);
    for (size_t i = 0u; i < effects; ++i) {
        assert(gp100_patch_insert(&fixture->slots[0], i, effect.family, effect.algorithm) == GP100_PATCH_OK);
    }
    assert(gp100_make_development_settings(&settings));
    assert(gp100_firmware_runtime_init(&fixture->runtime, 0u, &fixture->slots[0], &settings,
                                       looper_storage, 128u, 0u, 239u));
    fixture->runtime.ui.patch_editor.live_preview = live_preview;
}

/* A preset of the first effect in the picker's list. */
static void start_runtime(patch_fixture_t *fixture, size_t effects, bool live_preview)
{
    gp100_picker_effect_t first;
    assert(gp100_effect_picker_at(GP100_EFFECT_GROUP_DYNAMICS, 0u, &first));
    start_with(fixture, first, effects, live_preview);
}

static void tick(patch_fixture_t *fixture)
{
    dispatch(fixture, GP100_UI_TICK_EVENT_CODE);
}

static void hold_para_for_chain(patch_fixture_t *fixture)
{
    button(fixture, GP100_BUTTON_PARA, GP100_BUTTON_HOLD);
    button(fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
}

static void test_live_preview(void)
{
    patch_fixture_t fixture = {0};
    gp100_firmware_runtime_t *runtime = &fixture.runtime;
    gp100_patch_block_t block;
    start_runtime(&fixture, 1u, true);
    const gp100_preset_record_t original = runtime->preset;
    assert(gp100_patch_block_at(&runtime->preset, 0u, &block));
    const uint8_t id = block.id;
    const unsigned started_with = block.algorithm;
    gp100_picker_effect_t next;
    assert(gp100_effect_picker_at(GP100_EFFECT_GROUP_DYNAMICS, 1u, &next));

    /* Changing: turning only moves the highlight; the effect loads when the debounce tick arrives. */
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    assert(runtime->ui.patch_editor.picker == GP100_PATCH_PICK_EFFECT);
    assert(!runtime->ui.patch_editor.preview_pending);
    knob(&fixture, GP100_ENCODER_PARA, true);
    assert(runtime->ui.patch_editor.preview_pending);
    assert(memcmp(&runtime->preset, &original, sizeof(original)) == 0);
    tick(&fixture);
    assert(!runtime->ui.patch_editor.preview_pending && runtime->ui.patch_editor.preview_applied);
    assert(runtime->effects.slots[id].algorithm_index == next.algorithm && runtime->preset_modified);
    knob(&fixture, GP100_ENCODER_PARA, true);
    tick(&fixture);
    gp100_picker_effect_t third;
    assert(gp100_effect_picker_at(GP100_EFFECT_GROUP_DYNAMICS, 2u, &third));
    assert(gp100_patch_block_at(&runtime->preset, 0u, &block));
    assert(block.id == id && block.family == third.family && block.algorithm == third.algorithm);
    assert(runtime->effects.slots[id].algorithm_index == third.algorithm);
    /* EXIT restores the effect, its parameters and the "unmodified" marker. */
    button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
    assert(runtime->ui.patch_editor.picker == GP100_PATCH_PICK_NONE);
    assert(memcmp(&runtime->preset, &original, sizeof(original)) == 0);
    assert(runtime->effects.slots[id].algorithm_index == started_with && !runtime->preset_modified);

    /* PARA right after turning (no tick yet) still keeps exactly the highlighted effect. */
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    knob(&fixture, GP100_ENCODER_PARA, true);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    assert(runtime->ui.patch_editor.picker == GP100_PATCH_PICK_NONE);
    assert(gp100_patch_block_at(&runtime->preset, 0u, &block));
    assert(block.id == id && block.algorithm == next.algorithm && runtime->preset_modified);
    tick(&fixture);   /* a late tick is harmless */
    assert(gp100_patch_block_at(&runtime->preset, 0u, &block) && block.algorithm == next.algorithm);

    /* Adding previews an inserted effect and removes it again on EXIT. */
    const gp100_preset_record_t before_add = runtime->preset;
    const bool modified_before_add = runtime->preset_modified;
    hold_para_for_chain(&fixture);
    knob(&fixture, GP100_ENCODER_PARA, true);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    assert(runtime->ui.patch_editor.picker == GP100_PATCH_PICK_EFFECT && !runtime->ui.patch_editor.replacing);
    assert(runtime->ui.patch_editor.preview_pending);
    tick(&fixture);
    assert(runtime->chain.count == 2u);
    button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
    assert(runtime->ui.patch_editor.confirm_discard);
    button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
    assert(runtime->chain.count == 1u && memcmp(&runtime->preset, &before_add, sizeof(before_add)) == 0);
    assert(runtime->preset_modified == modified_before_add);
    assert(runtime->ui.mode == GP100_UI_MODE_CONSTRUCT);

    /* The other branch keeps a pending add. Turning while asked cannot change it. */
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
    const uint16_t choice = runtime->ui.patch_editor.choice;
    knob(&fixture, GP100_ENCODER_PARA, true);
    assert(runtime->ui.patch_editor.choice == choice);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    assert(runtime->chain.count == 2u && runtime->ui.patch_editor.added);
    button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
    assert(runtime->ui.mode == GP100_UI_MODE_EDIT && runtime->chain.count == 2u);

    /* SAVE accepts the highlighted choice before the preview tick without writing flash. */
    start_runtime(&fixture, 1u, true);
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    knob(&fixture, GP100_ENCODER_PARA, true);
    button(&fixture, GP100_BUTTON_SAVE, GP100_BUTTON_RELEASE);
    assert(runtime->ui.mode == GP100_UI_MODE_SAVE && runtime->preset_modified);
    assert(gp100_patch_block_at(&runtime->preset, 0u, &block) && block.algorithm == next.algorithm);
    button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
    hold_para_for_chain(&fixture);
    knob(&fixture, GP100_ENCODER_PARA, true);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    knob(&fixture, GP100_ENCODER_QUICK_3, false);
    button(&fixture, GP100_BUTTON_SAVE, GP100_BUTTON_RELEASE);
    assert(runtime->ui.mode == GP100_UI_MODE_SAVE && runtime->chain.count == 2u);

    /* Without the feature there is no preview: the preset only changes when PARA confirms. */
    start_runtime(&fixture, 1u, false);
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    knob(&fixture, GP100_ENCODER_PARA, true);
    assert(!runtime->ui.patch_editor.preview_pending);
    tick(&fixture);
    assert(gp100_patch_block_at(&runtime->preset, 0u, &block) && block.algorithm == started_with);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    assert(gp100_patch_block_at(&runtime->preset, 0u, &block) && block.algorithm == next.algorithm);

    /* An expression pedal event does not disturb an open picker. */
    start_runtime(&fixture, 1u, true);
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    knob(&fixture, GP100_ENCODER_PARA, true);
    tick(&fixture);
    dispatch(&fixture, GP100_EXPRESSION_ACTIVATE_EVENT_PREFIX | 250u);
    assert(runtime->ui.patch_editor.picker == GP100_PATCH_PICK_EFFECT);
}

static void test_picker_navigation(void)
{
    patch_fixture_t fixture = {0};
    gp100_firmware_runtime_t *runtime = &fixture.runtime;
    start_runtime(&fixture, 1u, false);
    gp100_patch_editor_t *editor = &runtime->ui.patch_editor;

    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    assert(editor->group == GP100_EFFECT_GROUP_DYNAMICS && editor->choice == 0u);
    /* PARA wraps inside the group: backwards from the first effect lands on the last one of the
     * same group, forwards from the last one lands on the first (Q1 is what changes the group). */
    const size_t dynamics = gp100_effect_picker_count(GP100_EFFECT_GROUP_DYNAMICS);
    knob(&fixture, GP100_ENCODER_PARA, false);
    assert(editor->group == GP100_EFFECT_GROUP_DYNAMICS && editor->choice == dynamics - 1u);
    knob(&fixture, GP100_ENCODER_PARA, true);
    assert(editor->group == GP100_EFFECT_GROUP_DYNAMICS && editor->choice == 0u);
    for (size_t i = 0u; i < dynamics; ++i) {
        knob(&fixture, GP100_ENCODER_PARA, true);
    }
    assert(editor->group == GP100_EFFECT_GROUP_DYNAMICS && editor->choice == 0u);
    /* Q1 jumps whole groups. */
    knob(&fixture, GP100_ENCODER_QUICK_1, true);
    assert(editor->group == GP100_EFFECT_GROUP_WAH && editor->choice == 0u);
    knob(&fixture, GP100_ENCODER_QUICK_1, false);
    knob(&fixture, GP100_ENCODER_QUICK_1, false);
    assert(editor->group == GP100_EFFECT_GROUP_OG100);
    /* Quick knobs other than Q1 do nothing inside the picker. */
    const gp100_preset_record_t before = runtime->preset;
    knob(&fixture, GP100_ENCODER_QUICK_2, true);
    knob(&fixture, GP100_ENCODER_QUICK_3, true);
    assert(memcmp(&before, &runtime->preset, sizeof(before)) == 0);
    button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
    assert(editor->picker == GP100_PATCH_PICK_NONE && runtime->ui.mode == GP100_UI_MODE_EDIT);

    /* Edit mode with an empty chain: EDIT adds. */
    start_runtime(&fixture, 0u, false);
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    assert(runtime->ui.patch_editor.picker == GP100_PATCH_PICK_EFFECT && !runtime->ui.patch_editor.replacing);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    assert(runtime->chain.count == 1u);
}

/* Chain menu > Clear preset: question, then all effects gone (name/volume stay), Quick 2 undoes. */
static void test_clear_preset(void)
{
    patch_fixture_t fixture = {0};
    gp100_firmware_runtime_t *runtime = &fixture.runtime;
    start_runtime(&fixture, 4u, false);
    gp100_patch_editor_t *editor = &runtime->ui.patch_editor;
    char name[GP100_PRESET_NAME_SIZE + 1u];
    gp100_preset_name(&runtime->preset, name);
    const uint16_t level = gp100_preset_level(&runtime->preset);
    const uint16_t tempo = gp100_preset_tempo_bpm(&runtime->preset);
    const gp100_preset_record_t original = runtime->preset;
    assert(runtime->chain.count == 4u);

    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    hold_para_for_chain(&fixture);
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    knob(&fixture, GP100_ENCODER_PARA, false);                       /* wraps from Insert to the 4th entry */
    assert(editor->action == GP100_PATCH_ACTION_CLEAR);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    assert(editor->picker == GP100_PATCH_PICK_CLEAR_CONFIRM);
    assert(runtime->chain.count == 4u);                              /* nothing happens before the answer */
    knob(&fixture, GP100_ENCODER_PARA, true);                        /* turning does not answer */
    assert(editor->picker == GP100_PATCH_PICK_CLEAR_CONFIRM && runtime->chain.count == 4u);
    button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);       /* EXIT = no */
    assert(editor->picker == GP100_PATCH_PICK_NONE && memcmp(&original, &runtime->preset, sizeof(original)) == 0);

    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    knob(&fixture, GP100_ENCODER_PARA, false);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);       /* PARA = yes */
    assert(editor->picker == GP100_PATCH_PICK_NONE && editor->undo_available && editor->undo_cleared);
    assert(runtime->chain.count == 0u && gp100_patch_count(&runtime->preset) == 0u);
    char after[GP100_PRESET_NAME_SIZE + 1u];
    gp100_preset_name(&runtime->preset, after);
    assert(strcmp(name, after) == 0 && gp100_preset_level(&runtime->preset) == level &&
           gp100_preset_tempo_bpm(&runtime->preset) == tempo);
    assert(runtime->preset_modified);
    gp100_patch_expression_t expression;
    assert(!gp100_patch_expression_get(&runtime->preset, &expression, NULL));

    knob(&fixture, GP100_ENCODER_QUICK_2, false);                    /* undo */
    assert(memcmp(&original, &runtime->preset, sizeof(original)) == 0 && runtime->chain.count == 4u);
    assert(runtime->ui.mode == GP100_UI_MODE_CONSTRUCT && !editor->undo_available);
}

static void test_hold_edit_menu_and_undo(void)
{
    patch_fixture_t fixture = {0};
    gp100_firmware_runtime_t *runtime = &fixture.runtime;
    start_runtime(&fixture, 3u, false);
    const gp100_preset_record_t original = runtime->preset;

    /* In Play a held EDIT is not the menu: the release opens Edit as before. */
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_HOLD);
    assert(runtime->ui.mode == GP100_UI_MODE_PLAY);
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    assert(runtime->ui.mode == GP100_UI_MODE_EDIT);
    assert(runtime->ui.patch_editor.picker == GP100_PATCH_PICK_NONE);

    /* From Edit: the menu in Signal Chain, and the hold's release does nothing. It removes nothing,
     * also with the old "hold EDIT removes" setting stored. */
    assert(gp100_settings_set_i16(&runtime->settings, GP100_SETTINGS_QUICK_REMOVE, 1));
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_PRESS);
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_HOLD);
    assert(runtime->ui.mode == GP100_UI_MODE_CONSTRUCT && runtime->chain.count == 3u);
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_REPEAT);
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    assert(runtime->ui.patch_editor.picker == GP100_PATCH_PICK_ACTION);
    assert(runtime->ui.patch_editor.action == GP100_PATCH_ACTION_INSERT);
    button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
    button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
    assert(runtime->ui.mode == GP100_UI_MODE_EDIT);

    /* From the effect list: the browsed effect is dropped and the menu opens. */
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    assert(runtime->ui.patch_editor.picker == GP100_PATCH_PICK_EFFECT);
    knob(&fixture, GP100_ENCODER_PARA, true);
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_HOLD);
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    assert(runtime->ui.mode == GP100_UI_MODE_CONSTRUCT);
    assert(runtime->ui.patch_editor.picker == GP100_PATCH_PICK_ACTION);
    assert(memcmp(&runtime->preset, &original, sizeof(original)) == 0 && !runtime->preset_modified);
    button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);

    /* In Signal Chain itself, on another effect. */
    knob(&fixture, GP100_ENCODER_PARA, true);
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_HOLD);
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    assert(runtime->ui.patch_editor.picker == GP100_PATCH_PICK_ACTION);
    assert(runtime->ui.patch_editor.position == 1u && runtime->chain.count == 3u);
    assert(memcmp(&runtime->preset, &original, sizeof(original)) == 0);
    button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
    button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
    assert(runtime->ui.mode == GP100_UI_MODE_EDIT);

    /* The menu's Remove can be undone too. */
    hold_para_for_chain(&fixture);
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    knob(&fixture, GP100_ENCODER_PARA, true);
    assert(runtime->ui.patch_editor.action == GP100_PATCH_ACTION_REMOVE);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    assert(runtime->chain.count == 2u && runtime->ui.patch_editor.undo_available);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    assert(runtime->ui.patch_editor.undo_available);
    knob(&fixture, GP100_ENCODER_QUICK_2, false);
    assert(runtime->chain.count == 3u && runtime->ui.mode == GP100_UI_MODE_CONSTRUCT);
    assert(memcmp(&runtime->preset, &original, sizeof(original)) == 0 && !runtime->preset_modified);
}

static void test_guide_and_help(void)
{
    patch_fixture_t fixture = {0};
    gp100_firmware_runtime_t *runtime = &fixture.runtime;
    int16_t value;
    start_runtime(&fixture, 2u, true);
    const gp100_preset_record_t original = runtime->preset;

    /* Global > Editing switches the unsaved-changes warning; Guide opens from the menu. */
    button(&fixture, GP100_BUTTON_GLOBAL, GP100_BUTTON_RELEASE);
    assert(runtime->ui.mode == GP100_UI_MODE_GLOBAL);
    for (size_t i = 0u; i < GP100_GLOBAL_EDITING; ++i) {
        knob(&fixture, GP100_ENCODER_PARA, true);
    }
    assert(runtime->ui.global.menu_item == GP100_GLOBAL_EDITING);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    assert(gp100_settings_get_i16(&runtime->settings, GP100_SETTINGS_UNSAVED_WARNING_OFF, &value) && value == 0);
    knob(&fixture, GP100_ENCODER_QUICK_2, false);
    assert(gp100_settings_get_i16(&runtime->settings, GP100_SETTINGS_UNSAVED_WARNING_OFF, &value) && value == 1);
    knob(&fixture, GP100_ENCODER_QUICK_2, true);
    assert(gp100_settings_get_i16(&runtime->settings, GP100_SETTINGS_UNSAVED_WARNING_OFF, &value) && value == 0);
    knob(&fixture, GP100_ENCODER_PARA, true);
    assert(runtime->ui.global.menu_item == GP100_GLOBAL_GUIDE);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    assert(runtime->ui.global.view == GP100_GLOBAL_VIEW_GUIDE && runtime->ui.global.guide_page == 0u);
    knob(&fixture, GP100_ENCODER_PARA, true);
    assert(runtime->ui.global.guide_page == 1u);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    assert(runtime->ui.global.guide_page == 2u);
    button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
    assert(runtime->ui.global.view == GP100_GLOBAL_VIEW_MENU && runtime->ui.mode == GP100_UI_MODE_GLOBAL);
    button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
    assert(runtime->ui.mode == GP100_UI_MODE_PLAY);

    /* Holding GLOBAL opens the page for the current screen; EXIT returns to it. */
    button(&fixture, GP100_BUTTON_GLOBAL, GP100_BUTTON_HOLD);
    assert(runtime->ui.mode == GP100_UI_MODE_GLOBAL && runtime->ui.global.view == GP100_GLOBAL_VIEW_GUIDE);
    assert(runtime->ui.global.guide_page == gp100_guide_page_for_mode(GP100_UI_MODE_PLAY, false));
    button(&fixture, GP100_BUTTON_GLOBAL, GP100_BUTTON_RELEASE);
    assert(runtime->ui.global.view == GP100_GLOBAL_VIEW_GUIDE);
    button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
    assert(runtime->ui.mode == GP100_UI_MODE_PLAY);

    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    hold_para_for_chain(&fixture);
    button(&fixture, GP100_BUTTON_GLOBAL, GP100_BUTTON_HOLD);
    assert(runtime->ui.global.guide_page == gp100_guide_page_for_mode(GP100_UI_MODE_CONSTRUCT, false));
    button(&fixture, GP100_BUTTON_GLOBAL, GP100_BUTTON_RELEASE);
    button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
    assert(runtime->ui.mode == GP100_UI_MODE_CONSTRUCT);

    /* Help from an open picker keeps the preview, and EXIT returns to the list (opened from the EDIT menu: Insert). */
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    assert(runtime->ui.patch_editor.picker == GP100_PATCH_PICK_EFFECT);
    knob(&fixture, GP100_ENCODER_PARA, true);
    tick(&fixture);
    const gp100_preset_record_t previewed = runtime->preset;
    assert(memcmp(&previewed, &original, sizeof(original)) != 0);
    button(&fixture, GP100_BUTTON_GLOBAL, GP100_BUTTON_HOLD);
    assert(runtime->ui.mode == GP100_UI_MODE_GLOBAL &&
           runtime->ui.global.guide_page == gp100_guide_page_for_mode(GP100_UI_MODE_CONSTRUCT, true));
    assert(memcmp(&runtime->preset, &previewed, sizeof(previewed)) == 0);
    button(&fixture, GP100_BUTTON_GLOBAL, GP100_BUTTON_RELEASE);
    button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
    assert(runtime->ui.mode == GP100_UI_MODE_CONSTRUCT &&
           runtime->ui.patch_editor.picker == GP100_PATCH_PICK_EFFECT);
    assert(memcmp(&runtime->preset, &previewed, sizeof(previewed)) == 0);
    for (size_t page = 0u; page < GP100_GUIDE_PAGE_COUNT; ++page) {
        assert(gp100_guide_page_title(page) != NULL && gp100_guide_page_line(page, 0u) != NULL);
    }
}

static void test_mode_chips(void)
{
    static uint16_t pixels[GP100_UI_LOGICAL_WIDTH * GP100_UI_LOGICAL_HEIGHT];
    patch_fixture_t fixture = {0};
    gp100_firmware_renderer_t renderer;
    gp100_display_canvas_t canvas;
    const gp100_bitmap_font_t *font = gp100_development_font_5x7();
    start_runtime(&fixture, 2u, true);
    gp100_firmware_runtime_t *runtime = &fixture.runtime;

    assert(gp100_display_canvas_init(&canvas, pixels, GP100_UI_LOGICAL_WIDTH,
                                     GP100_UI_LOGICAL_HEIGHT, GP100_UI_LOGICAL_WIDTH));
    assert(gp100_firmware_renderer_init_with_fonts(&renderer, gp100_development_font_10x14(), font, font));
    /* One chip color per mode, at the same spot (top right). */
    const struct { gp100_ui_mode_t mode; uint16_t color; } chips[] = {
        {GP100_UI_MODE_PLAY, GP100_UI_MODE_PLAY_COLOR}, {GP100_UI_MODE_EDIT, GP100_UI_MODE_EDIT_COLOR},
        {GP100_UI_MODE_CONSTRUCT, GP100_UI_MODE_CHAIN_COLOR}, {GP100_UI_MODE_SAVE, GP100_UI_MODE_SAVE_COLOR},
        {GP100_UI_MODE_GLOBAL, GP100_UI_MODE_GLOBAL_COLOR}, {GP100_UI_MODE_TUNER, GP100_UI_MODE_TUNER_COLOR},
        {GP100_UI_MODE_DRUM, GP100_UI_MODE_DRUM_COLOR}, {GP100_UI_MODE_LOOPER, GP100_UI_MODE_LOOPER_COLOR}
    };
    for (size_t i = 0u; i < sizeof(chips) / sizeof(chips[0]); ++i) {
        assert(gp100_ui_runtime_set_mode(&runtime->ui, chips[i].mode, &runtime->preset, &runtime->settings));
        assert(gp100_firmware_renderer_render(&renderer, &canvas, runtime, NULL));
        assert(pixels[2u * GP100_UI_LOGICAL_WIDTH + 156u] == chips[i].color);
    }
    /* The picker is purple; the chip names the state. */
    assert(gp100_ui_runtime_set_mode(&runtime->ui, GP100_UI_MODE_EDIT, &runtime->preset, &runtime->settings));
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    assert(runtime->ui.patch_editor.picker == GP100_PATCH_PICK_EFFECT);
    assert(gp100_firmware_renderer_render(&renderer, &canvas, runtime, NULL));
    assert(pixels[2u * GP100_UI_LOGICAL_WIDTH + 156u] == GP100_UI_MODE_PICKER_COLOR);
    assert(strcmp(gp100_patch_editor_mode_label(&runtime->ui.patch_editor, runtime->ui.mode), "CHANGE EFFECT") == 0);
}

static void test_picker_knobs(void)
{
    patch_fixture_t fixture = {0};
    gp100_firmware_runtime_t *runtime = &fixture.runtime;
    gp100_patch_editor_t *editor = &runtime->ui.patch_editor;
    gp100_patch_block_t block;
    start_runtime(&fixture, 1u, true);
    const gp100_preset_record_t original = runtime->preset;

    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    assert(editor->picker == GP100_PATCH_PICK_EFFECT && !editor->preview_muted);
    /* Quick 2 steps the effect like PARA does. */
    knob(&fixture, GP100_ENCODER_QUICK_2, true);
    assert(editor->choice == 1u && editor->preview_pending);
    tick(&fixture);
    gp100_picker_effect_t shown;
    assert(gp100_effect_picker_at(editor->group, 1u, &shown));
    assert(gp100_patch_block_at(&runtime->preset, 0u, &block) && block.family == shown.family && block.algorithm == shown.algorithm);
    /* Quick 3 left: preview off. The sound from before the picker comes back, turning no longer loads anything. */
    knob(&fixture, GP100_ENCODER_QUICK_3, false);
    assert(editor->preview_muted && !editor->preview_applied);
    assert(memcmp(&runtime->preset, &original, sizeof(original)) == 0 && !runtime->preset_modified);
    knob(&fixture, GP100_ENCODER_PARA, true);
    assert(!editor->preview_pending);
    tick(&fixture);
    assert(memcmp(&runtime->preset, &original, sizeof(original)) == 0);
    knob(&fixture, GP100_ENCODER_QUICK_3, false);          /* already off: nothing changes */
    assert(editor->preview_muted);
    /* Quick 3 right: on again, the highlighted effect loads after the tick. */
    knob(&fixture, GP100_ENCODER_QUICK_3, true);
    assert(!editor->preview_muted && editor->preview_pending);
    tick(&fixture);
    assert(gp100_patch_block_at(&runtime->preset, 0u, &block));
    assert(gp100_effect_picker_at(editor->group, editor->choice, &shown));
    assert(block.family == shown.family && block.algorithm == shown.algorithm);
    /* PARA keeps what is highlighted even while the preview is off. */
    knob(&fixture, GP100_ENCODER_QUICK_3, false);
    knob(&fixture, GP100_ENCODER_QUICK_2, true);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    assert(editor->picker == GP100_PATCH_PICK_NONE);
    assert(gp100_effect_picker_at(editor->group, editor->choice, &shown));
    assert(gp100_patch_block_at(&runtime->preset, 0u, &block));
    assert(block.family == shown.family && block.algorithm == shown.algorithm);
    /* A new picker starts with the preview on again. */
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    assert(!editor->preview_muted);
    button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);

    /* Without the build switch Quick 3 does nothing. */
    start_runtime(&fixture, 1u, false);
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    knob(&fixture, GP100_ENCODER_QUICK_3, false);
    assert(!runtime->ui.patch_editor.preview_muted);
}

/* Left box = Quick 1, middle = Quick 2, right = Quick 3: the lit circle of each box says which one. */
static bool lit_circle(const uint16_t *pixels, size_t column, size_t circle, uint16_t color)
{
    const int32_t center = gp100_knob_box_center(column);
    const int32_t x = center - 11 + (int32_t)circle * 8 + 2;
    const int32_t y = GP100_KNOB_BOX_Y + 2 + 2;
    return pixels[(size_t)y * GP100_UI_LOGICAL_WIDTH + (size_t)x] == color;
}

static void test_knob_columns(void)
{
    static uint16_t pixels[GP100_UI_LOGICAL_WIDTH * GP100_UI_LOGICAL_HEIGHT];
    patch_fixture_t fixture = {0};
    gp100_firmware_runtime_t *runtime = &fixture.runtime;
    gp100_display_canvas_t canvas;
    gp100_edit_screen_theme_t theme;
    const gp100_bitmap_font_t *font = gp100_development_font_5x7();
    start_with(&fixture, (gp100_picker_effect_t){GP100_EFFECT_PRE_FX, 0u}, 3u, true);       /* it has three knobs */
    assert(gp100_display_canvas_init(&canvas, pixels, GP100_UI_LOGICAL_WIDTH, GP100_UI_LOGICAL_HEIGHT,
                                     GP100_UI_LOGICAL_WIDTH));
    assert(gp100_edit_screen_default_theme(&theme, NULL, font, font));

    /* Edit page, Signal Chain, effect list and expression assignment all use the same three columns. */
    for (int screen = 0; screen < 4; ++screen) {
        button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);          /* normalise: back to Play */
        button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
        button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
        button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
        assert(runtime->ui.mode == GP100_UI_MODE_PLAY);
        button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
        if (screen >= 1) {
            hold_para_for_chain(&fixture);
        }
        if (screen == 2) {
            button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);      /* menu: Insert opens the list */
            button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
            assert(runtime->ui.patch_editor.picker == GP100_PATCH_PICK_EFFECT);
        } else if (screen == 3) {
            button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
            knob(&fixture, GP100_ENCODER_PARA, false);
            knob(&fixture, GP100_ENCODER_PARA, false);
            button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
            assert(runtime->ui.patch_editor.picker == GP100_PATCH_PICK_EXPRESSION);
        }
        assert(gp100_patch_editor_render(&runtime->ui.patch_editor, runtime->ui.mode, &runtime->preset,
                                         0u, false, &canvas, &theme));
        const uint16_t accent = gp100_patch_editor_accent(&runtime->ui.patch_editor, runtime->ui.mode);
        /* The expression screen shows only Knob (Quick 1) while nothing is assigned. */
        const size_t boxes = screen == 3 ? 1u : GP100_KNOB_COLUMNS;
        for (size_t column = 0u; column < boxes; ++column) {
            const size_t x = (size_t)gp100_knob_box_left(column) + 1u;
            if (screen == 1 && column == 1u) {
                /* Signal Chain: Quick 2 is unused, so no box is drawn there. */
                assert(pixels[(size_t)(GP100_KNOB_BOX_Y + 12) * GP100_UI_LOGICAL_WIDTH + x] == theme.panel_rgb565);
                continue;
            }
            assert(pixels[(size_t)(GP100_KNOB_BOX_Y + 12) * GP100_UI_LOGICAL_WIDTH + x] == theme.value_rgb565 ||
                   pixels[(size_t)(GP100_KNOB_BOX_Y + 12) * GP100_UI_LOGICAL_WIDTH + x] == theme.track_rgb565);
            for (size_t circle = 0u; circle < GP100_KNOB_COLUMNS; ++circle) {
                assert(lit_circle(pixels, column, circle, accent) == (circle == column));
            }
        }
        if (screen == 3) {
            const size_t x = (size_t)gp100_knob_box_left(1) + 1u;
            assert(pixels[(size_t)(GP100_KNOB_BOX_Y + 12) * GP100_UI_LOGICAL_WIDTH + x] == theme.panel_rgb565);
        }
        /* Button hints are chips: white block at the left edge of the bottom line. */
        assert(pixels[121u * GP100_UI_LOGICAL_WIDTH + 4u] == theme.foreground_rgb565);
    }
}

static void test_hint_chips(void)
{
    static uint16_t pixels[GP100_UI_LOGICAL_WIDTH * GP100_UI_LOGICAL_HEIGHT];
    gp100_display_canvas_t canvas;
    const gp100_bitmap_font_t *font = gp100_development_font_5x7();
    assert(gp100_display_canvas_init(&canvas, pixels, GP100_UI_LOGICAL_WIDTH, GP100_UI_LOGICAL_HEIGHT,
                                     GP100_UI_LOGICAL_WIDTH));
    memset(pixels, 0, sizeof(pixels));
    assert(gp100_hint_draw(&canvas, font, 3, 120, 154u, "[PARA] keep  [EXIT] cancel", 0xffffu, 0x0001u, 0x1234u, 0u));
    assert(pixels[121u * GP100_UI_LOGICAL_WIDTH + 4u] == 0xffffu);        /* first chip */
    /* A hint that is too wide loses its tail instead of running off the screen. */
    memset(pixels, 0, sizeof(pixels));
    assert(gp100_hint_draw(&canvas, font, 3, 120, 60u, "[PARA] keep  [EXIT] cancel", 0xffffu, 0x0001u, 0x1234u, 0u));
    for (size_t x = 64u; x < GP100_UI_LOGICAL_WIDTH; ++x) {
        assert(pixels[121u * GP100_UI_LOGICAL_WIDTH + x] == 0u);
    }
}

typedef struct processor_fixture {
    gp100_effect_processor_t effects[2];
    unsigned seen;
} processor_fixture_t;

static void process(void *context, gp100_effect_family_t family,
                    const gp100_effect_slot_state_t *slot, float *samples, size_t frames)
{
    processor_fixture_t *fixture = context;
    assert(slot->instance_id < 2u && family == GP100_EFFECT_PRE_FX);
    fixture->seen |= 1u << slot->instance_id;
    assert(gp100_effect_processor_process(&fixture->effects[slot->instance_id],
                                          family, slot, samples, frames) ==
           GP100_EFFECT_PROCESSOR_PROCESSED);
}

static void test_independent_processors(void)
{
    static gp100_pre_fx_processor_state_t states[2];
    gp100_preset_record_t preset;
    gp100_effect_chain_t chain;
    gp100_effect_runtime_t runtime = {0};
    uint32_t actions[GP100_EFFECT_FAMILY_COUNT];
    processor_fixture_t fixture = {0};
    const gp100_effect_chain_ops_t ops = {.context = &fixture, .process_effect = process};
    float audio[] = {1000000.0f, -1000000.0f};
    empty_patch(&preset);
    assert(gp100_patch_insert(&preset, 0u, GP100_EFFECT_PRE_FX, 0u) == GP100_PATCH_OK);
    assert(gp100_patch_insert(&preset, 1u, GP100_EFFECT_PRE_FX, 2u) == GP100_PATCH_OK);
    assert(gp100_effect_chain_from_preset(&chain, &preset));
    assert(gp100_effect_runtime_apply_preset(&runtime, &preset, actions));
    for (size_t i = 0; i < 2; ++i) {
        gp100_effect_processor_reset(&fixture.effects[i]);
        assert(gp100_effect_processor_bind(&fixture.effects[i], GP100_EFFECT_PRE_FX,
                                           &states[i]));
        assert(gp100_effect_processor_prepare_slot(
            &fixture.effects[i], GP100_EFFECT_PRE_FX, &runtime.slots[i]));
    }
    assert(gp100_effect_chain_process_block(&chain, &runtime,
                                           GP100_EFFECT_CHAIN_ALL_FAMILIES,
                                           audio, 1u, &ops));
    assert(fixture.seen == 3u && fixture.effects[0].pre_fx_algorithm == 0u &&
           fixture.effects[1].pre_fx_algorithm == 2u);
}

static void test_limitter_chain(void)
{
    static gp100_pre_fx_processor_state_t states[2];
    gp100_preset_record_t preset;
    gp100_effect_chain_t chain;
    gp100_effect_runtime_t runtime = {0};
    uint32_t actions[GP100_EFFECT_FAMILY_COUNT];
    processor_fixture_t fixture = {0};
    const gp100_effect_chain_ops_t ops = {.context = &fixture, .process_effect = process};
    float audio[64u * 2u];

    empty_patch(&preset);
    for (size_t i = 0u; i < 2u; ++i) {
        gp100_patch_block_t block;
        assert(gp100_patch_insert(&preset, i, GP100_EFFECT_PRE_FX, GP100_PRE_FX_LIMITTER) ==
               GP100_PATCH_OK);
        assert(gp100_patch_block_at(&preset, i, &block));
        assert(block.enabled && block.parameters[0] == 0.0f &&
               block.parameters[1] == 0.0f && block.parameters[2] == 15.0f);
        block.parameters[0] = i == 0u ? 0.0f : -12.0f;
        block.parameters[1] = i == 0u ? -6.0f : -12.0f;
        block.parameters[2] = i == 0u ? 10.0f : 30.0f;
        assert(gp100_patch_update(&preset, &block));
    }
    assert(gp100_patch_validate(&preset));
    assert(gp100_effect_chain_from_preset(&chain, &preset));
    assert(gp100_effect_runtime_apply_preset(&runtime, &preset, actions));
    for (size_t i = 0u; i < 2u; ++i) {
        gp100_effect_processor_reset(&fixture.effects[i]);
        assert(gp100_effect_processor_bind(&fixture.effects[i], GP100_EFFECT_PRE_FX, &states[i]));
        assert(gp100_effect_processor_prepare_slot(&fixture.effects[i], GP100_EFFECT_PRE_FX,
                                                   &runtime.slots[i]));
    }
    const float ceiling = powf(10.0f, -12.0f / 20.0f) * GP100_EFFECT_DSP_FULL_SCALE;
    for (size_t block = 0u; block < 4u; ++block) {
        for (size_t i = 0u; i < 64u; ++i) {
            audio[2u * i] = 2.0f * GP100_EFFECT_DSP_FULL_SCALE;
            audio[2u * i + 1u] = -0.5f * GP100_EFFECT_DSP_FULL_SCALE;
        }
        assert(gp100_effect_chain_process_block(&chain, &runtime,
                                               GP100_EFFECT_CHAIN_ALL_FAMILIES,
                                               audio, 64u, &ops));
        for (size_t i = 0u; i < 64u; ++i) {
            const float expected = block * 64u + i < 2u * GP100_LIMITER_LOOKAHEAD_FRAMES
                ? 0.0f : ceiling;
            assert(fabsf(audio[2u * i] - expected) < 1e-6f);
            assert(fabsf(audio[2u * i + 1u] + 0.25f * expected) < 1e-6f);
        }
    }
    assert(fixture.seen == 3u && states[0].limitter.config.release_db_per_sec == 10 &&
           states[1].limitter.config.release_db_per_sec == 30);
}

static void open_expression_editor(patch_fixture_t *fixture)
{
    button(fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    knob(fixture, GP100_ENCODER_PARA, false);
    knob(fixture, GP100_ENCODER_PARA, false);       /* Insert > Clear preset > Assign EXP */
    button(fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    assert(fixture->runtime.ui.patch_editor.picker == GP100_PATCH_PICK_EXPRESSION);
}

/* Three knobs on one pedal, two of them of one effect: stored, moved together, restored, taken off one by one. */
static void test_three_expression_links(void)
{
    static int32_t looper_storage[128];
    patch_fixture_t fixture = {0};
    gp100_firmware_runtime_t *runtime = &fixture.runtime;
    gp100_settings_record_t settings;
    gp100_patch_expression_t got;
    gp100_patch_block_t blocks[3];
    gp100_preset_record_t *stored = &fixture.slots[0];

    empty_patch(stored);
    empty_patch(&fixture.slots[1]);
    for (size_t i = 0u; i < 3u; ++i) {
        assert(gp100_patch_insert(stored, i, GP100_EFFECT_PRE_FX, 0u) == GP100_PATCH_OK);
        assert(gp100_patch_block_at(stored, i, &blocks[i]));
    }
    const gp100_patch_expression_t links[] = {
        {.block_id = blocks[2].id, .parameter = 0u, .heel = 0.0f, .toe = 99.0f},
        {.block_id = blocks[0].id, .parameter = 1u, .heel = 80.0f, .toe = 20.0f},
        {.block_id = blocks[0].id, .parameter = 0u, .heel = 10.0f, .toe = 30.0f},
        {.block_id = blocks[1].id, .parameter = 0u, .heel = 10.0f, .toe = 30.0f}
    };
    const gp100_preset_record_t empty = *stored;
    for (size_t i = 0u; i < 3u; ++i) {
        assert(gp100_patch_expression_set_at(stored, 2u, &links[i]));        /* a number too high: behind the others */
        assert(gp100_patch_expression_at(stored, i, &got, NULL) && memcmp(&got, &links[i], sizeof(got)) == 0);
        assert(gp100_patch_validate(stored));
    }
    const gp100_preset_record_t full = *stored;
    assert(!gp100_patch_expression_set_at(stored, 3u, &links[3]) && memcmp(stored, &full, sizeof(full)) == 0);
    assert(gp100_patch_expression_find(stored, blocks[0].id, GP100_PATCH_ANY_KNOB) == 1u);
    assert(gp100_patch_expression_find(stored, blocks[1].id, GP100_PATCH_ANY_KNOB) == GP100_PATCH_EXPRESSION_LINKS);
    assert(memcmp(&full.bytes[0x260], &empty.bytes[0x260], 0x272u - 0x260u) == 0);       /* the fields behind stay */

    /* The toe switch belongs to one linked effect, whichever link it has. */
    blocks[0].footswitches = GP100_PATCH_FOOTSWITCH_EXP;
    blocks[1].footswitches = GP100_PATCH_FOOTSWITCH_EXP;
    assert(!gp100_patch_update(stored, &blocks[1]) && gp100_patch_update(stored, &blocks[0]));
    blocks[2].footswitches = GP100_PATCH_FOOTSWITCH_EXP;
    assert(gp100_patch_update(stored, &blocks[2]) && gp100_patch_block_at(stored, 0u, &blocks[0]));
    assert(blocks[0].footswitches == 0u);
    blocks[0].footswitches = GP100_PATCH_FOOTSWITCH_EXP;
    assert(gp100_patch_update(stored, &blocks[0]) && gp100_patch_block_at(stored, 2u, &blocks[2]));
    assert(blocks[2].footswitches == 0u && gp100_patch_update(stored, &blocks[2]));
    assert(gp100_patch_block_at(stored, 0u, &blocks[0]) && blocks[0].footswitches == GP100_PATCH_FOOTSWITCH_EXP);

    assert(gp100_make_development_settings(&settings));
    assert(gp100_firmware_runtime_init(runtime, 0u, stored, &settings, looper_storage, 128u, 0u, 239u));
    dispatch(&fixture, GP100_EXPRESSION_ACTIVATE_EVENT_PREFIX | 250u);
    assert(!runtime->effects.slots[blocks[0].id].enabled && runtime->effects.slots[blocks[2].id].enabled);
    assert(runtime->effects.slots[blocks[2].id].parameters[0] == 99.0f);
    assert(runtime->effects.slots[blocks[0].id].parameters[1] == 20.0f && runtime->effects.slots[blocks[0].id].parameters[0] == 30.0f);
    assert(runtime->effects.slots[blocks[1].id].parameters[0] == blocks[1].parameters[0]);
    dispatch(&fixture, GP100_EXPRESSION_POSITION_EVENT_PREFIX | 3u);
    assert(runtime->effects.slots[blocks[2].id].parameters[0] == 0.0f);
    assert(runtime->effects.slots[blocks[0].id].parameters[1] == 80.0f && runtime->effects.slots[blocks[0].id].parameters[0] == 10.0f);
    dispatch(&fixture, GP100_EXPRESSION_ACTIVATE_EVENT_PREFIX | 250u);
    for (size_t i = 0u; i < 3u; ++i) {
        assert(memcmp(runtime->effects.slots[blocks[i].id].parameters, blocks[i].parameters, sizeof(blocks[i].parameters)) == 0);
    }
    blocks[2].footswitches = GP100_PATCH_FOOTSWITCH_EXP;                  /* the effect of the first link: not the last one that is looked at */
    assert(gp100_patch_update(stored, &blocks[2]));
    assert(gp100_firmware_runtime_init(runtime, 0u, stored, &settings, looper_storage, 128u, 0u, 239u));
    dispatch(&fixture, GP100_EXPRESSION_ACTIVATE_EVENT_PREFIX | 250u);
    assert(!runtime->effects.slots[blocks[2].id].enabled && runtime->effects.slots[blocks[0].id].enabled);
    dispatch(&fixture, GP100_EXPRESSION_ACTIVATE_EVENT_PREFIX | 250u);
    assert(runtime->effects.slots[blocks[2].id].enabled && runtime->effects.slots[blocks[0].id].enabled);

    /* A second link onto one knob replaces the first; a longer chain (another form in the memory) keeps all. */
    gp100_patch_expression_t again = links[0];
    again.toe = 50.0f;
    assert(gp100_patch_expression_set_at(stored, 1u, &again));
    assert(gp100_patch_expression_at(stored, 0u, &got, NULL) && got.block_id == blocks[2].id && got.toe == 50.0f);
    assert(gp100_patch_expression_at(stored, 1u, &got, NULL) && got.parameter == 0u && got.block_id == blocks[0].id);
    assert(!gp100_patch_expression_at(stored, 2u, NULL, NULL));
    *stored = full;
    for (size_t i = 3u; i < 12u; ++i) {
        assert(gp100_patch_insert(stored, 0u, GP100_EFFECT_PRE_FX, 0u) == GP100_PATCH_OK);
    }
    for (size_t i = 0u; i < 3u; ++i) {
        assert(gp100_patch_expression_at(stored, i, &got, NULL) && memcmp(&got, &links[i], sizeof(got)) == 0);
    }
    /* An effect that goes takes its links along, the others stay; the last one gives the pedal back to the volume. */
    *stored = full;
    assert(gp100_patch_expression_set_mode(stored, GP100_EXPRESSION_PEDAL_EFFECT) && gp100_patch_remove(stored, 0u));
    assert(gp100_patch_expression_at(stored, 0u, &got, NULL) && got.block_id == blocks[2].id);
    assert(!gp100_patch_expression_at(stored, 1u, NULL, NULL));
    gp100_expression_pedal_target_t target;
    assert(gp100_preset_expression_pedal_target(stored, &target) && target == GP100_EXPRESSION_PEDAL_EFFECT);
    assert(gp100_patch_expression_set_at(stored, 0u, NULL) && !gp100_patch_expression_get(stored, NULL, NULL));
    assert(gp100_preset_expression_pedal_target(stored, &target) && target == GP100_EXPRESSION_PEDAL_VOLUME);
    *stored = full;
    assert(gp100_patch_expression_set_at(stored, 0u, NULL) && gp100_patch_expression_at(stored, 1u, &got, NULL));
    assert(memcmp(&got, &links[2], sizeof(got)) == 0 && !gp100_patch_expression_at(stored, 2u, NULL, NULL));
    *stored = full;
    assert(gp100_patch_expression_set(stored, NULL) && memcmp(stored, &empty, sizeof(empty)) == 0);
}

static void test_expression_assignment(void)
{
    static int32_t looper_storage[128];
    static uint16_t pixels[GP100_UI_LOGICAL_WIDTH * GP100_UI_LOGICAL_HEIGHT];
    patch_fixture_t fixture = {0};
    gp100_firmware_runtime_t *runtime = &fixture.runtime;
    gp100_settings_record_t settings;
    gp100_patch_expression_t assignment;
    gp100_patch_block_t first;
    gp100_patch_block_t second;
    gp100_display_canvas_t canvas;
    gp100_edit_screen_theme_t theme;
    const gp100_bitmap_font_t *font = gp100_development_font_5x7();

    empty_patch(&fixture.slots[0]);
    empty_patch(&fixture.slots[1]);
    assert(gp100_patch_insert(&fixture.slots[0], 0u, GP100_EFFECT_PRE_FX, 0u) == GP100_PATCH_OK);
    assert(gp100_patch_insert(&fixture.slots[0], 1u, GP100_EFFECT_PRE_FX, 0u) == GP100_PATCH_OK);
    assert(gp100_make_development_settings(&settings));
    assert(gp100_firmware_runtime_init(runtime, 0u, &fixture.slots[0], &settings,
                                       looper_storage, 128u, 0u, 239u));
    assert(gp100_patch_block_at(&runtime->preset, 0u, &first));
    assert(gp100_patch_block_at(&runtime->preset, 1u, &second));
    gp100_patch_block_t unlinked = second;
    unlinked.footswitches = GP100_PATCH_FOOTSWITCH_EXP;
    assert(!gp100_patch_update(&runtime->preset, &unlinked));
    dispatch(&fixture, GP100_EXPRESSION_POSITION_EVENT_PREFIX | 3u);
    assert(runtime->volume_pedal_percent == 0u);
    dispatch(&fixture, GP100_EXPRESSION_ACTIVATE_EVENT_PREFIX | 250u);
    assert(runtime->volume_pedal_percent == 100u && !runtime->preset_modified);
    button(&fixture, GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_HOLD);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    knob(&fixture, GP100_ENCODER_PARA, true);

    open_expression_editor(&fixture);
    knob(&fixture, GP100_ENCODER_QUICK_1, true);
    button(&fixture, GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
    assert(!gp100_patch_expression_get(&runtime->preset, NULL, NULL));
    assert(!runtime->preset_modified);

    open_expression_editor(&fixture);
    knob(&fixture, GP100_ENCODER_QUICK_1, true);
    knob(&fixture, GP100_ENCODER_QUICK_2, true);
    knob(&fixture, GP100_ENCODER_QUICK_3, false);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    assert(runtime->preset_modified && gp100_patch_validate(&runtime->preset));
    assert(gp100_patch_expression_get(&runtime->preset, &assignment, NULL));
    assert(assignment.block_id == second.id && assignment.parameter == 0u);
    assert(assignment.heel == 1.0f && assignment.toe == 98.0f);

    knob(&fixture, GP100_ENCODER_QUICK_1, false);
    assert(gp100_patch_block_at(&runtime->preset, 1u, &second));
    assert(second.footswitches == GP100_PATCH_FOOTSWITCH_EXP);
    knob(&fixture, GP100_ENCODER_PARA, false);
    knob(&fixture, GP100_ENCODER_QUICK_1, false);
    assert(gp100_patch_block_at(&runtime->preset, 0u, &first));
    assert(first.footswitches == 3u);
    knob(&fixture, GP100_ENCODER_QUICK_1, true);
    knob(&fixture, GP100_ENCODER_PARA, true);

    assert(gp100_display_canvas_init(&canvas, pixels, GP100_UI_LOGICAL_WIDTH,
        GP100_UI_LOGICAL_HEIGHT, GP100_UI_LOGICAL_WIDTH));
    assert(gp100_edit_screen_default_theme(&theme, NULL, font, font));
    assert(gp100_patch_editor_render(&runtime->ui.patch_editor, runtime->ui.mode,
        &runtime->preset, 0u, true, &canvas, &theme));
    assert(pixels[38u * GP100_UI_LOGICAL_WIDTH + 57u] == theme.selected_rgb565);
    assert(pixels[38u * GP100_UI_LOGICAL_WIDTH + 17u] != theme.selected_rgb565);

    knob(&fixture, GP100_ENCODER_QUICK_3, false);
    assert(gp100_patch_block_at(&runtime->preset, 0u, &second));
    assert(second.id == assignment.block_id && second.footswitches == GP100_PATCH_FOOTSWITCH_EXP);
    dispatch(&fixture, GP100_EXPRESSION_ACTIVATE_EVENT_PREFIX | 250u);
    assert(!runtime->effects.slots[second.id].enabled);
    assert(runtime->effects.slots[first.id].enabled);
    assert(runtime->effects.slots[second.id].parameters[0] == assignment.toe);
    assert(runtime->effects.slots[first.id].parameters[0] == first.parameters[0]);
    dispatch(&fixture, GP100_EXPRESSION_POSITION_EVENT_PREFIX | 3u);
    assert(runtime->effects.slots[second.id].parameters[0] == assignment.heel);
    dispatch(&fixture, GP100_EXPRESSION_ACTIVATE_EVENT_PREFIX | 250u);
    assert(runtime->effects.slots[second.id].enabled);
    assert(runtime->effects.slots[second.id].parameters[0] == second.parameters[0]);

    gp100_preset_record_t saved;
    button(&fixture, GP100_BUTTON_SAVE, GP100_BUTTON_RELEASE);
    button(&fixture, GP100_BUTTON_SAVE, GP100_BUTTON_RELEASE);
    assert(fixture.event.live.save_record_ready);
    saved = fixture.event.live.save_record;
    assert(gp100_patch_validate(&saved));
    assert(gp100_patch_expression_get(&saved, &assignment, NULL));
    assert(assignment.block_id == second.id);
    fixture.slots[0] = saved;
    assert(gp100_ui_runtime_set_mode(&runtime->ui, GP100_UI_MODE_PLAY,
                                     &runtime->preset, &runtime->settings));
    button(&fixture, GP100_BUTTON_FOOTSWITCH_PLUS, GP100_BUTTON_RELEASE);
    assert(!gp100_patch_expression_get(&runtime->preset, NULL, NULL));
    button(&fixture, GP100_BUTTON_FOOTSWITCH_MINUS, GP100_BUTTON_RELEASE);
    assert(gp100_patch_expression_get(&runtime->preset, &assignment, NULL));
    assert(assignment.block_id == second.id && assignment.heel == 1.0f && assignment.toe == 98.0f);
    assert(gp100_patch_block_at(&runtime->preset, 0u, &second));
    assert(second.footswitches == GP100_PATCH_FOOTSWITCH_EXP);

    assert(gp100_ui_runtime_set_mode(&runtime->ui, GP100_UI_MODE_CONSTRUCT,
                                     &runtime->preset, &runtime->settings));
    open_expression_editor(&fixture);
    knob(&fixture, GP100_ENCODER_QUICK_1, false);
    button(&fixture, GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    assert(!gp100_patch_expression_get(&runtime->preset, NULL, NULL));
    assert(gp100_patch_block_at(&runtime->preset, 0u, &second));
    assert(second.footswitches == 0u);
    dispatch(&fixture, GP100_EXPRESSION_ACTIVATE_EVENT_PREFIX | 250u);
    gp100_expression_pedal_target_t target;
    assert(gp100_preset_expression_pedal_target(&runtime->preset, &target));
    assert(target == GP100_EXPRESSION_PEDAL_VOLUME && runtime->effects.slots[second.id].enabled);

    gp100_preset_record_t removed = saved;
    assert(gp100_patch_remove(&removed, 0u));
    assert(!gp100_patch_expression_get(&removed, NULL, NULL));
    assert(gp100_patch_replace(&saved, 0u, GP100_EFFECT_PRE_FX, 1u) == GP100_PATCH_OK);
    assert(!gp100_patch_expression_get(&saved, NULL, NULL));
    assert(gp100_patch_block_at(&saved, 0u, &second) && second.footswitches == 0u);
}


/* The DSP limit follows USB audio: much lower while the host streams. */
static void test_usb_audio_budget(void)
{
    gp100_preset_record_t preset;
    const unsigned default_usb = gp100_patch_cpu_budget_usb_audio();
    assert(default_usb < gp100_patch_cpu_budget_standalone());
    /* Amp + cabinet + delay + reverb: fine standalone, one unit over the USB audio limit set here. */
    const unsigned cabinet = gp100_patch_effect_cpu_cost(GP100_EFFECT_CABINET, 0u);
    const unsigned chain = gp100_patch_effect_cpu_cost(GP100_EFFECT_AMPLIFIER, 0u) + cabinet +
                           gp100_patch_effect_cpu_cost(GP100_EFFECT_DELAY, 0u) +
                           gp100_patch_effect_cpu_cost(GP100_EFFECT_REVERB, 0u);
    assert(chain <= gp100_patch_cpu_budget_standalone() && chain > 8u);
    assert(gp100_patch_set_budgets(gp100_patch_cpu_budget_standalone(), chain - 1u));
    gp100_patch_set_usb_audio(false);
    assert(gp100_patch_cpu_budget() == gp100_patch_cpu_budget_standalone());
    empty_patch(&preset);
    assert(gp100_patch_insert(&preset, 0u, GP100_EFFECT_AMPLIFIER, 0u) == GP100_PATCH_OK);
    assert(gp100_patch_insert(&preset, 1u, GP100_EFFECT_CABINET, 0u) == GP100_PATCH_OK);
    assert(gp100_patch_insert(&preset, 2u, GP100_EFFECT_DELAY, 0u) == GP100_PATCH_OK);
    assert(gp100_patch_insert(&preset, 3u, GP100_EFFECT_REVERB, 0u) == GP100_PATCH_OK);
    assert(gp100_patch_chain_cpu(&preset) == chain && gp100_patch_validate(&preset));
    gp100_patch_set_usb_audio(true);
    assert(gp100_patch_cpu_budget() == gp100_patch_cpu_budget_usb_audio());
    /* The preset itself stays loadable and editable (a stored preset is never refused or changed because of USB). */
    assert(!gp100_patch_validate(&preset) && gp100_patch_validate_stored(&preset));
    const gp100_preset_record_t before = preset;
    assert(gp100_patch_insert(&preset, 4u, GP100_EFFECT_EQUALIZER, 0u) == GP100_PATCH_CPU_LIMIT);
    assert(memcmp(&preset, &before, sizeof(preset)) == 0);
    assert(gp100_patch_remove(&preset, 1u));            /* the cabinet */
    assert(gp100_patch_chain_cpu(&preset) == chain - cabinet && gp100_patch_validate(&preset));
    assert(gp100_patch_insert(&preset, 1u, GP100_EFFECT_CABINET, 0u) == GP100_PATCH_CPU_LIMIT);
    gp100_patch_set_usb_audio(false);
    assert(gp100_patch_insert(&preset, 1u, GP100_EFFECT_CABINET, 0u) == GP100_PATCH_OK);
    assert(gp100_patch_set_budgets(gp100_patch_cpu_budget_standalone(), default_usb));
}

/* The limits can be changed for experiments, and always come back to the defaults when the test is done. */
static void test_experimental_limits(void)
{
    gp100_preset_record_t preset;
    const unsigned standalone = gp100_patch_cpu_budget_standalone();
    const unsigned usb = gp100_patch_cpu_budget_usb_audio();
    gp100_patch_set_usb_audio(false);
    assert(!gp100_patch_set_budgets(7u, 7u) && !gp100_patch_set_budgets(201u, 40u) && !gp100_patch_set_budgets(50u, 60u));
    assert(gp100_patch_cpu_budget_standalone() == standalone && gp100_patch_cpu_budget_usb_audio() == usb);
    empty_patch(&preset);
    assert(gp100_patch_insert(&preset, 0u, GP100_EFFECT_AMPLIFIER, 0u) == GP100_PATCH_OK);
    assert(gp100_patch_insert(&preset, 1u, GP100_EFFECT_CABINET, 0u) == GP100_PATCH_OK);
    const unsigned two = gp100_patch_effect_cpu_cost(GP100_EFFECT_AMPLIFIER, 0u) +
                         gp100_patch_effect_cpu_cost(GP100_EFFECT_CABINET, 0u);
    assert(two > 9u);
    assert(gp100_patch_set_budgets(two - 1u, 8u));
    assert(gp100_patch_cpu_budget() == two - 1u && gp100_patch_chain_cpu(&preset) == two);
    assert(!gp100_patch_validate(&preset) && gp100_patch_validate_stored(&preset));                 /* over the new limit */
    assert(gp100_patch_set_budgets(two + 1u, 8u) && gp100_patch_validate(&preset));
    gp100_patch_set_usb_audio(true);
    assert(gp100_patch_cpu_budget() == 8u);
    gp100_patch_set_usb_audio(false);
    assert(gp100_patch_set_budgets(standalone, usb));
}

static void set_slot(gp100_effect_slot_state_t *slot, gp100_effect_family_t family, uint16_t algorithm, bool enabled)
{
    memset(slot, 0, sizeof(*slot));
    slot->family = family;
    slot->algorithm_index = algorithm;
    slot->algorithm_loaded = true;
    slot->enabled = enabled;
}

static unsigned enabled_cost(const gp100_effect_slot_state_t *slots)
{
    unsigned total = 0;
    for (size_t i = 0; i < GP100_PATCH_MAX_BLOCKS; ++i) {
        if (slots[i].enabled && slots[i].algorithm_loaded) {
            total += gp100_patch_slot_cpu_cost(slots, i);
        }
    }
    return total;
}

/* DTCM holds one cabinet: the first loaded one, on or off. The others are charged for SDRAM, in a stored preset too. */
static void test_first_cabinet_is_cheaper(void)
{
    gp100_effect_slot_state_t slots[GP100_PATCH_MAX_BLOCKS];
    gp100_preset_record_t preset;
    const unsigned first = gp100_patch_effect_cpu_cost(GP100_EFFECT_CABINET, 7u);
    const unsigned next = gp100_patch_next_cabinet_cpu_cost();

    assert(first == gp100_patch_effect_cpu_cost(GP100_EFFECT_CABINET, 0u) && first < next);
    memset(slots, 0, sizeof(slots));
    assert(gp100_patch_fast_cabinet(slots) == GP100_PATCH_MAX_BLOCKS);
    set_slot(&slots[1], GP100_EFFECT_AMPLIFIER, 0u, true);
    set_slot(&slots[3], GP100_EFFECT_CABINET, 5u, false);
    set_slot(&slots[6], GP100_EFFECT_CABINET, 5u, true);
    assert(gp100_patch_fast_cabinet(slots) == 3u);         /* off, but its state is there */
    assert(gp100_patch_slot_cpu_cost(slots, 3u) == first && gp100_patch_slot_cpu_cost(slots, 6u) == next);
    assert(gp100_patch_slot_cpu_cost(slots, 1u) == gp100_patch_effect_cpu_cost(GP100_EFFECT_AMPLIFIER, 0u));
    slots[3].algorithm_loaded = false;
    assert(gp100_patch_fast_cabinet(slots) == 6u && gp100_patch_slot_cpu_cost(slots, 6u) == first);

    empty_patch(&preset);
    assert(gp100_patch_insert(&preset, 0u, GP100_EFFECT_CABINET, 0u) == GP100_PATCH_OK);
    assert(gp100_patch_chain_cpu(&preset) == first);
    assert(gp100_patch_insert(&preset, 0u, GP100_EFFECT_CABINET, 3u) == GP100_PATCH_OK);
    assert(gp100_patch_chain_cpu(&preset) == first + next);
    assert(gp100_patch_remove(&preset, 0u) && gp100_patch_chain_cpu(&preset) == first);
}

/* The running chain never exceeds the limit of the moment, whatever was stored or switched on afterwards: this is what
 * keeps a heavy standalone preset from freezing the pedal when USB audio starts. */
/* Presets from before a cabinet had more knobs than VOL can hold anything behind it: Valeton's converted files have numbers
 * like these, a few of them possible ones. None of them is a knob. What the knobs can do is never taken away. */
static void test_cabinet_leftovers(void)
{
    static const float leftovers[10] = {72, 50, 65280, 65535, 65535, 65535, 50, 50, 1535, 12800};
    static const float turned[10] = {0, 40, 30, 20, -50, 99, 15, -20, 70, 40};
    static const float ends[10] = {0, 99, 99, 99, 50, 99, 60, -50, 99, 99};
    gp100_preset_record_t preset;
    gp100_patch_block_t block;

    empty_patch(&preset);
    assert(gp100_patch_insert(&preset, 0u, GP100_EFFECT_CABINET, 0u) == GP100_PATCH_OK);
    assert(gp100_patch_block_at(&preset, 0u, &block));
    memcpy(block.parameters, leftovers, sizeof(leftovers));
    assert(gp100_patch_update(&preset, &block));              /* stored as an older app stored it */
    const unsigned plain = gp100_patch_effect_cpu_cost(GP100_EFFECT_CABINET, 0u);
    assert(gp100_patch_block_at(&preset, 0u, &block));
    assert(block.parameters[0] == 72.0f && block.parameters[1] == 50.0f);     /* VOL stays */
    for (size_t slot = 2u; slot < 10u; ++slot) {
        assert(block.parameters[slot] == 0.0f);
    }
    assert(gp100_patch_chain_cpu(&preset) == plain && gp100_patch_validate(&preset));

    const float *const good[] = {turned, ends};
    for (size_t i = 0u; i < 2u; ++i) {
        memcpy(block.parameters, good[i], 10u * sizeof(float));
        assert(gp100_patch_update(&preset, &block));
        assert(gp100_patch_block_at(&preset, 0u, &block));
        assert(memcmp(block.parameters, good[i], 10u * sizeof(float)) == 0);
    }
}

/* The other knobs of a cabinet cost power only while they are in use, and no knob takes the chain over the limit. */
static void test_cabinet_knobs_cost(void)
{
    gp100_preset_record_t preset;
    gp100_patch_block_t block;
    size_t lines;
    const gp100_patch_cabinet_cost_t *costs = gp100_patch_cabinet_costs(&lines);
    const unsigned plain = gp100_patch_effect_cpu_cost(GP100_EFFECT_CABINET, 0u);
    unsigned all = 0u;

    empty_patch(&preset);
    assert(gp100_patch_insert(&preset, 0u, GP100_EFFECT_CABINET, 3u) == GP100_PATCH_OK);
    assert(gp100_patch_chain_cpu(&preset) == plain);
    for (size_t i = 0u; i < lines; ++i) {
        for (unsigned slot = 0u; slot < GP100_PARAMETERS_PER_FAMILY; ++slot) {
            if ((costs[i].slots >> slot & 1u) == 0u) continue;
            assert(gp100_patch_block_at(&preset, 0u, &block));
            block.parameters[slot] = 1.0f;
            assert(gp100_patch_turn(&preset, &block) == GP100_PATCH_OK);
            assert(gp100_patch_chain_cpu(&preset) == plain + costs[i].cost);
            block.parameters[slot] = 0.0f;
            assert(gp100_patch_turn(&preset, &block) == GP100_PATCH_OK);
        }
        all += costs[i].cost;
    }
    /* Blend and Spread alone do nothing and cost nothing. */
    block.parameters[1u + GP100_CABINET_BLEND] = 9.0f;
    assert(gp100_patch_turn(&preset, &block) == GP100_PATCH_OK && gp100_patch_chain_cpu(&preset) == plain);

    /* No room left: the knob stays where it is, VOL still turns, and so does what costs nothing more. */
    assert(gp100_patch_insert(&preset, 0u, GP100_EFFECT_AMPLIFIER, 0u) == GP100_PATCH_OK);
    const unsigned full = gp100_patch_chain_cpu(&preset) + 1u;
    assert(gp100_patch_set_budgets(full, full));
    block.parameters[1u + GP100_CABINET_LOW_CUT] = 30.0f;
    assert(gp100_patch_turn(&preset, &block) == GP100_PATCH_OK);
    block.parameters[1u + GP100_CABINET_ROOM] = 30.0f;
    assert(gp100_patch_turn(&preset, &block) == GP100_PATCH_CPU_LIMIT);
    assert(gp100_patch_block_at(&preset, 1u, &block) && block.parameters[1u + GP100_CABINET_ROOM] == 0.0f);
    block.parameters[1u + GP100_CABINET_HIGH_CUT] = 40.0f;
    block.parameters[1u + GP100_CABINET_VOL] = 80.0f;
    assert(gp100_patch_turn(&preset, &block) == GP100_PATCH_OK);

    /* The expression pedal turns Room up at any time, so linking it costs as much as using it; Cab 2 cannot be linked. */
    gp100_patch_expression_t link = {.block_id = block.id, .parameter = GP100_CABINET_ROOM, .heel = 0.0f, .toe = 50.0f};
    assert(!gp100_patch_expression_set(&preset, &link) && !gp100_patch_expression_get(&preset, NULL, NULL));
    assert(gp100_patch_set_budgets(full + 20u, full + 20u));
    assert(gp100_patch_expression_set(&preset, &link));
    assert(gp100_patch_chain_cpu(&preset) > full);
    link.parameter = GP100_CABINET_SECOND;
    assert(!gp100_patch_expression_set(&preset, &link));
    assert(gp100_patch_expression_set(&preset, NULL) && gp100_patch_chain_cpu(&preset) == full);

    /* What the running chain is charged is the same number. */
    gp100_effect_slot_state_t slots[GP100_PATCH_MAX_BLOCKS] = {0};
    set_slot(&slots[2], GP100_EFFECT_CABINET, 5u, true);
    for (unsigned slot = 2u; slot < 10u; ++slot) slots[2].parameters[slot] = 5.0f;
    assert(gp100_patch_slot_cpu_cost(slots, 2u) == plain + all);
    assert(gp100_patch_second_cabinet(&slots[2]) == 5u);
    assert(gp100_patch_set_budgets(76u, 65u));
}

/* Long chains are stored packed. A cabinet in one that is full to the last byte was stored with VOL alone: its knob still turns. */
static void test_cabinet_in_a_full_long_chain(void)
{
    gp100_preset_record_t preset;
    gp100_patch_block_t block;
    size_t blocks = 0u;

    empty_patch(&preset);
    assert(gp100_patch_set_budgets(200u, 200u));       /* the room in the record is the limit here, not the power */
    while (gp100_patch_insert(&preset, blocks, GP100_EFFECT_CABINET, 1u) == GP100_PATCH_OK ||
           gp100_patch_insert(&preset, blocks, GP100_EFFECT_EQUALIZER, 0u) == GP100_PATCH_OK) {
        ++blocks;
    }
    assert(blocks > 8u);
    for (size_t i = 0u; i < blocks; ++i) {
        assert(gp100_patch_block_at(&preset, i, &block));
        if (block.family != GP100_EFFECT_CABINET) continue;
        block.parameters[1u + GP100_CABINET_VOL] = 33.3f + (float)i;
        assert(gp100_patch_turn(&preset, &block) == GP100_PATCH_OK);
        gp100_patch_block_t stored;
        assert(gp100_patch_block_at(&preset, i, &stored) && memcmp(stored.parameters, block.parameters, sizeof(block.parameters)) == 0);
    }
    assert(gp100_patch_validate(&preset));
    assert(gp100_patch_set_budgets(76u, 65u));
}

static void test_shed_keeps_the_pedal_alive(void)
{
    gp100_effect_slot_state_t slots[GP100_PATCH_MAX_BLOCKS];
    const unsigned usb = 45u;                           /* a user's own, low limit */
    const unsigned standalone = gp100_patch_cpu_budget_standalone();

    /* NAM + cabinet fits this limit too. A second cabinet does not: it alone is enough, so the others stay. */
    memset(slots, 0, sizeof(slots));
    set_slot(&slots[0], GP100_EFFECT_PRE_FX, GP100_PRE_FX_NAM, true);
    set_slot(&slots[1], GP100_EFFECT_CABINET, 0u, true);
    assert(gp100_patch_shed_slots(slots, usb) == 0u && slots[0].enabled && slots[1].enabled);
    set_slot(&slots[2], GP100_EFFECT_CABINET, 1u, true);
    assert(gp100_patch_shed_slots(slots, standalone) == 0u && slots[2].enabled);
    assert(gp100_patch_shed_slots(slots, usb) == 1u && slots[0].enabled && slots[1].enabled && !slots[2].enabled);

    /* The 7 block chain of the pedal calibration (it froze the UI with USB audio): fits afterwards. */
    memset(slots, 0, sizeof(slots));
    set_slot(&slots[0], GP100_EFFECT_NOISE_REDUCTION, 0u, true);
    set_slot(&slots[1], GP100_EFFECT_PRE_FX, 0u, true);
    set_slot(&slots[2], GP100_EFFECT_DISTORTION, 0u, true);
    set_slot(&slots[3], GP100_EFFECT_AMPLIFIER, 4u, true);
    set_slot(&slots[4], GP100_EFFECT_CABINET, 0u, true);
    set_slot(&slots[5], GP100_EFFECT_EQUALIZER, 0u, true);
    set_slot(&slots[6], GP100_EFFECT_MODULATION, 0u, true);
    const unsigned too_low = enabled_cost(slots) - 1u;
    assert(too_low < standalone);
    assert(gp100_patch_shed_slots(slots, standalone) == 0u);
    assert(gp100_patch_shed_slots(slots, too_low) > 0u && enabled_cost(slots) <= too_low);

    /* Property: for any mix of blocks and on/off states, the result fits, only "enabled" changes, and a block that
     * was off never comes on. */
    uint32_t seed = 12345u;
    for (unsigned round = 0; round < 2000u; ++round) {
        gp100_effect_slot_state_t before[GP100_PATCH_MAX_BLOCKS];
        memset(slots, 0, sizeof(slots));
        for (size_t i = 0; i < GP100_PATCH_MAX_BLOCKS; ++i) {
            seed = seed * 1664525u + 1013904223u;
            const gp100_effect_family_t family = (gp100_effect_family_t)((seed >> 8) % GP100_EFFECT_FAMILY_COUNT);
            seed = seed * 1664525u + 1013904223u;
            uint16_t algorithm = (uint16_t)((seed >> 8) % 12u);
            if (!gp100_effect_available(family, algorithm)) {
                algorithm = 0u;
            }
            set_slot(&slots[i], family, algorithm, ((seed >> 4) & 3u) != 0u);
            slots[i].algorithm_loaded = ((seed >> 6) & 7u) != 0u;
        }
        memcpy(before, slots, sizeof(before));
        const unsigned budget = (round & 1u) ? usb : standalone;
        const size_t shed = gp100_patch_shed_slots(slots, budget);
        assert(enabled_cost(slots) <= budget);
        size_t changed = 0;
        for (size_t i = 0; i < GP100_PATCH_MAX_BLOCKS; ++i) {
            assert(slots[i].family == before[i].family && slots[i].algorithm_index == before[i].algorithm_index &&
                   slots[i].algorithm_loaded == before[i].algorithm_loaded);
            assert(!slots[i].enabled || before[i].enabled);
            changed += slots[i].enabled != before[i].enabled;
        }
        assert(changed == shed);
        if (enabled_cost(before) <= budget) {
            assert(shed == 0u);
        }
    }
}

/* The presets that use a user effect: also those of the upper bank (100 to 198). */
static bool load_user_fx(void *context, uint16_t position, gp100_preset_record_t *preset)
{
    (void)context;
    if (position == 3u) return false;
    empty_patch(preset);
    if (position == 2u || position == 98u || position == 99u || position == 197u) {
        assert(gp100_patch_insert(preset, 0u, GP100_EFFECT_MODULATION, GP100_MODULATION_USER_FX + 4u) == GP100_PATCH_OK);
    } else if (position == 5u) {
        assert(gp100_patch_insert(preset, 0u, GP100_EFFECT_MODULATION, GP100_MODULATION_USER_FX + 5u) == GP100_PATCH_OK);
    }
    return true;
}

static void test_user_fx_usage(void)
{
    static const uint16_t expected[] = {2u, 98u, 99u, 197u};
    uint16_t positions[8];

    assert(gp100_patch_modulation_usage(load_user_fx, GP100_USER_PRESETS, GP100_MODULATION_USER_FX + 4u, positions, 8u) == 4u);
    assert(memcmp(positions, expected, sizeof(expected)) == 0);
    assert(gp100_patch_modulation_usage(load_user_fx, GP100_USER_PRESETS, GP100_MODULATION_USER_FX + 4u, positions, 3u) == 3u);
    assert(gp100_patch_modulation_usage(load_user_fx, GP100_USER_PRESETS, GP100_MODULATION_USER_FX + 6u, positions, 8u) == 0u);
}

int main(void)
{
    test_user_fx_usage();
    test_front_panel();
    test_native_render();
    test_effect_picker_groups();
    test_picker_cross_family_replace();
    test_picker_wraps_in_group();
    test_hint_swap();
    test_clear_preset();
    test_knob_lock();
    test_unsaved_warning();
    test_performance_is_not_unsaved();
    test_turned_back_is_not_unsaved();
    test_live_preview();
    test_picker_navigation();
    test_hold_edit_menu_and_undo();
    test_guide_and_help();
    test_menu_navigation();
    test_mode_chips();
    test_picker_knobs();
    test_knob_columns();
    test_hint_chips();
    test_stomp_thumbnails();
    test_limits();
    test_long_chain_random_edits();
    test_long_chain_and_back();
    test_long_chain_damaged();
    test_import_from_the_fork();
    test_usb_audio_budget();
    test_experimental_limits();
    test_first_cabinet_is_cheaper();
    test_cabinet_knobs_cost();
    test_cabinet_leftovers();
    test_cabinet_in_a_full_long_chain();
    test_shed_keeps_the_pedal_alive();
    test_independent_processors();
    test_limitter_chain();
    test_three_expression_links();
    test_expression_assignment();
    return 0;
}
