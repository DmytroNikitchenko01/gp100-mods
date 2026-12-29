/* Footswitch mode Momentary (#52): tap = stays switched, hold = switches back on release. */
#include "app/firmware_runtime.h"
#include "assets/ui/development_font.h"
#include "ui/firmware_renderer.h"
#include "ui/ui_runtime.h"

#include <stdio.h>
#include <string.h>

#define CHECK(condition) do { if (!(condition)) { fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #condition); return 1; } } while (0)
#define SEND(code) CHECK(send(code))

#define MINUS GP100_BUTTON_FOOTSWITCH_MINUS
#define PLUS GP100_BUTTON_FOOTSWITCH_PLUS
#define PAIR_TUNER UINT32_C(0x40000000)
#define PAIR_LOOPER UINT32_C(0x40030000)

static gp100_ui_runtime_t ui;
static gp100_preset_record_t preset;
static gp100_settings_record_t settings;
static gp100_looper_engine_t looper;
static int32_t looper_storage[1024];
static uint32_t updates;

static bool send(uint32_t code)
{
    const gp100_event_t event = {.code = code};
    return gp100_ui_runtime_handle_event(&ui, &preset, &settings, &looper, &event, &updates);
}

static uint32_t button(gp100_button_id_t index, gp100_button_action_t action)
{
    return gp100_button_event_code(index, action);
}

static bool on(gp100_effect_family_t family)
{
    bool enabled = false;
    return gp100_preset_effect_enabled(&preset, family, &enabled) && enabled;
}

static int16_t mode_setting(void)
{
    int16_t value = -1;
    (void)gp100_settings_get_i16(&settings, GP100_SETTINGS_FOOTSWITCH_MODE, &value);
    return value;
}

/* − has Pre FX, + has Distortion (or nothing); both effects are on. */
static int start(gp100_footswitch_mode_t mode, bool plus_has_effect)
{
    CHECK(gp100_make_development_preset(&preset, "Momentary"));
    CHECK(gp100_make_development_settings(&settings));
    for (size_t footswitch = 0u; footswitch < GP100_STOMP_FOOTSWITCH_COUNT; ++footswitch) {
        for (size_t i = 0u; i < GP100_STOMP_ASSIGNMENTS_PER_FOOTSWITCH; ++i) {
            CHECK(gp100_preset_set_control_assignment(&preset, footswitch, i, UINT16_MAX));
        }
    }
    CHECK(gp100_preset_set_control_assignment(&preset, 0u, 0u, GP100_EFFECT_PRE_FX));
    if (plus_has_effect) {
        CHECK(gp100_preset_set_control_assignment(&preset, 1u, 0u, GP100_EFFECT_DISTORTION));
    }
    CHECK(gp100_preset_set_effect_enabled(&preset, GP100_EFFECT_PRE_FX, true));
    CHECK(gp100_preset_set_effect_enabled(&preset, GP100_EFFECT_DISTORTION, true));
    CHECK(gp100_settings_set_i16(&settings, GP100_SETTINGS_FOOTSWITCH_MODE, (int16_t)mode));
    CHECK(gp100_looper_init(&looper, looper_storage, sizeof(looper_storage) / sizeof(looper_storage[0]),
                            GP100_LOOPER_PRE_EFFECTS, 90u, 80u));
    CHECK(gp100_ui_runtime_init(&ui, GP100_UI_MODE_PLAY, 0u, false, true, &preset, &settings));
    return 0;
}

static int test_tap_stays(void)
{
    CHECK(start(GP100_FOOTSWITCH_MODE_MOMENTARY, true) == 0);
    SEND(button(MINUS, GP100_BUTTON_PRESS));
    CHECK(!on(GP100_EFFECT_PRE_FX) && (updates & GP100_UI_UPDATE_PRESET) != 0u);   /* already on the press */
    SEND(button(MINUS, GP100_BUTTON_RELEASE));
    CHECK(!on(GP100_EFFECT_PRE_FX) && updates == GP100_UI_UPDATE_NONE && ui.logical_preset == 0u);
    SEND(button(MINUS, GP100_BUTTON_DOUBLE_PRESS));                                /* a second tap switches again */
    CHECK(on(GP100_EFFECT_PRE_FX));
    SEND(button(MINUS, GP100_BUTTON_RELEASE));
    CHECK(on(GP100_EFFECT_PRE_FX) && on(GP100_EFFECT_DISTORTION) && ui.mode == GP100_UI_MODE_PLAY);
    return 0;
}

static int test_hold_switches_back(void)
{
    CHECK(start(GP100_FOOTSWITCH_MODE_MOMENTARY, true) == 0);
    SEND(button(PLUS, GP100_BUTTON_PRESS));
    CHECK(!on(GP100_EFFECT_DISTORTION));
    SEND(button(PLUS, GP100_BUTTON_HOLD));
    SEND(button(PLUS, GP100_BUTTON_REPEAT));
    CHECK(!on(GP100_EFFECT_DISTORTION) && mode_setting() == GP100_FOOTSWITCH_MODE_MOMENTARY);
    SEND(button(PLUS, GP100_BUTTON_RELEASE));
    CHECK(on(GP100_EFFECT_DISTORTION) && (updates & GP100_UI_UPDATE_PRESET) != 0u && ui.momentary_state[1] == 0u);
    CHECK(ui.mode == GP100_UI_MODE_PLAY && ui.logical_preset == 0u);
    return 0;
}

static int test_both_footswitches_take_it_back(void)
{
    static const uint32_t pair[] = {PAIR_TUNER, PAIR_LOOPER};
    static const gp100_ui_mode_t screen[] = {GP100_UI_MODE_TUNER, GP100_UI_MODE_LOOPER};

    for (size_t i = 0u; i < 2u; ++i) {
        CHECK(start(GP100_FOOTSWITCH_MODE_MOMENTARY, true) == 0);
        SEND(button(MINUS, GP100_BUTTON_PRESS));
        SEND(button(PLUS, GP100_BUTTON_PRESS));
        CHECK(!on(GP100_EFFECT_PRE_FX) && !on(GP100_EFFECT_DISTORTION));
        SEND(pair[i]);
        CHECK(on(GP100_EFFECT_PRE_FX) && on(GP100_EFFECT_DISTORTION));
        CHECK(ui.mode == screen[i] && ui.momentary_state[0] == 0u && ui.momentary_state[1] == 0u);
        SEND(button(MINUS, GP100_BUTTON_RELEASE));                     /* letting go switches nothing */
        CHECK(on(GP100_EFFECT_PRE_FX) && on(GP100_EFFECT_DISTORTION));
    }
    return 0;
}

static int test_hold_never_leaves_momentary(void)
{
    CHECK(start(GP100_FOOTSWITCH_MODE_MOMENTARY, false) == 0);
    SEND(button(PLUS, GP100_BUTTON_PRESS));
    CHECK((updates & GP100_UI_UPDATE_PRESET) == 0u && ui.momentary_state[1] == 0u);
    SEND(button(PLUS, GP100_BUTTON_HOLD));                     /* a footswitch without effects */
    CHECK(mode_setting() == GP100_FOOTSWITCH_MODE_MOMENTARY && (updates & GP100_UI_UPDATE_SETTINGS) == 0u);
    SEND(button(PLUS, GP100_BUTTON_REPEAT));
    SEND(button(PLUS, GP100_BUTTON_RELEASE));
    CHECK(mode_setting() == GP100_FOOTSWITCH_MODE_MOMENTARY && ui.logical_preset == 0u);
    CHECK(on(GP100_EFFECT_PRE_FX) && on(GP100_EFFECT_DISTORTION) && ui.mode == GP100_UI_MODE_PLAY);

    SEND(button(MINUS, GP100_BUTTON_HOLD));                    /* a hold whose press came before this screen */
    CHECK(mode_setting() == GP100_FOOTSWITCH_MODE_MOMENTARY);

    /* Patch and Stomp still change into each other. */
    CHECK(start(GP100_FOOTSWITCH_MODE_PATCH, false) == 0);
    SEND(button(PLUS, GP100_BUTTON_HOLD));
    CHECK(mode_setting() == GP100_FOOTSWITCH_MODE_STOMP);
    SEND(button(PLUS, GP100_BUTTON_RELEASE));
    SEND(button(PLUS, GP100_BUTTON_HOLD));
    CHECK(mode_setting() == GP100_FOOTSWITCH_MODE_PATCH);
    return 0;
}

static int test_edit_pressed_while_held(void)
{
    CHECK(start(GP100_FOOTSWITCH_MODE_MOMENTARY, true) == 0);
    SEND(button(MINUS, GP100_BUTTON_PRESS));
    SEND(button(MINUS, GP100_BUTTON_HOLD));
    SEND(button(GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE));
    CHECK(ui.mode == GP100_UI_MODE_EDIT && !on(GP100_EFFECT_PRE_FX));
    SEND(button(MINUS, GP100_BUTTON_RELEASE));
    CHECK(on(GP100_EFFECT_PRE_FX) && ui.mode == GP100_UI_MODE_EDIT && ui.logical_preset == 0u);
    return 0;
}

static int test_preset_changed_while_held(void)
{
    CHECK(start(GP100_FOOTSWITCH_MODE_MOMENTARY, true) == 0);
    SEND(button(MINUS, GP100_BUTTON_PRESS));
    SEND(button(MINUS, GP100_BUTTON_HOLD));
    ui.logical_preset = 5u;                       /* from the computer, or MIDI */
    SEND(button(MINUS, GP100_BUTTON_RELEASE));
    CHECK(!on(GP100_EFFECT_PRE_FX) && updates == GP100_UI_UPDATE_NONE && ui.momentary_state[0] == 0u);
    CHECK(ui.logical_preset == 5u);
    return 0;
}

static int test_other_screens_and_tap_tempo(void)
{
    CHECK(start(GP100_FOOTSWITCH_MODE_MOMENTARY, true) == 0);
    ui.tap_tempo_enabled = true;
    SEND(button(MINUS, GP100_BUTTON_PRESS));
    CHECK(on(GP100_EFFECT_PRE_FX) && ui.momentary_state[0] == 0u);

    CHECK(start(GP100_FOOTSWITCH_MODE_MOMENTARY, true) == 0);
    CHECK(gp100_ui_runtime_set_mode(&ui, GP100_UI_MODE_DRUM, &preset, &settings));
    SEND(button(MINUS, GP100_BUTTON_PRESS));
    CHECK(on(GP100_EFFECT_PRE_FX) && ui.momentary_state[0] == 0u);
    return 0;
}

static int test_the_other_two_modes_are_as_before(void)
{
    CHECK(start(GP100_FOOTSWITCH_MODE_STOMP, true) == 0);
    SEND(button(MINUS, GP100_BUTTON_PRESS));
    CHECK(on(GP100_EFFECT_PRE_FX));                              /* Stomp switches on the release */
    SEND(button(MINUS, GP100_BUTTON_RELEASE));
    CHECK(!on(GP100_EFFECT_PRE_FX) && ui.logical_preset == 0u);

    CHECK(start(GP100_FOOTSWITCH_MODE_PATCH, true) == 0);
    SEND(button(PLUS, GP100_BUTTON_PRESS));
    CHECK(on(GP100_EFFECT_DISTORTION) && ui.logical_preset == 0u);
    SEND(button(PLUS, GP100_BUTTON_RELEASE));
    CHECK(on(GP100_EFFECT_DISTORTION) && ui.logical_preset == 1u && (updates & GP100_UI_UPDATE_PRESET_LOAD) != 0u);
    return 0;
}

static int test_global_menu_and_record(void)
{
    static const char *const name[] = {"PATCH", "STOMP", "MOMENTARY"};
    gp100_global_screen_snapshot_t snapshot;

    CHECK(start(GP100_FOOTSWITCH_MODE_PATCH, true) == 0);
    for (int step = 1; step <= 3; ++step) {                      /* stops at Momentary */
        (void)gp100_global_adjust_panel_setting(&settings, GP100_GLOBAL_FOOTSWITCH_MODE, 0u, 1u, true);
        CHECK(mode_setting() == (step < 2 ? step : 2));
        CHECK(gp100_global_screen_snapshot_from_settings(&snapshot, &settings, GP100_GLOBAL_FOOTSWITCH_MODE, 0u, "x"));
        CHECK(strcmp(snapshot.controls[1].value, name[mode_setting()]) == 0);
    }
    (void)gp100_settings_normalize(&settings, 0u);
    CHECK(mode_setting() == GP100_FOOTSWITCH_MODE_MOMENTARY);    /* kept at start-up */
    for (int step = 1; step >= 0; --step) {
        CHECK(gp100_global_adjust_panel_setting(&settings, GP100_GLOBAL_FOOTSWITCH_MODE, 0u, 1u, false));
        CHECK(mode_setting() == step);
    }
    return 0;
}

static int test_every_screen_draws(void)
{
    static uint16_t pixels[GP100_UI_LOGICAL_WIDTH * GP100_UI_LOGICAL_HEIGHT];
    static const gp100_ui_mode_t screens[] = {
        GP100_UI_MODE_PLAY, GP100_UI_MODE_EDIT, GP100_UI_MODE_CONSTRUCT, GP100_UI_MODE_DRUM,
        GP100_UI_MODE_LOOPER, GP100_UI_MODE_GLOBAL, GP100_UI_MODE_SAVE, GP100_UI_MODE_TUNER,
    };
    const gp100_firmware_render_context_t context = {"development", "Destination", "GP-100", "board", 440, 2048, 0u, NULL};
    const gp100_bitmap_font_t *font = gp100_development_font_5x7();
    static gp100_firmware_runtime_t runtime;
    gp100_firmware_renderer_t renderer;
    gp100_display_canvas_t canvas;

    CHECK(gp100_make_development_preset(&preset, "Momentary"));
    CHECK(gp100_make_development_settings(&settings));
    CHECK(gp100_firmware_runtime_init(&runtime, 0u, &preset, &settings, looper_storage,
                                      sizeof(looper_storage) / sizeof(looper_storage[0]), 0u, 4095u));
    CHECK(start(GP100_FOOTSWITCH_MODE_MOMENTARY, true) == 0);
    runtime.preset = preset;
    runtime.settings = settings;
    CHECK(gp100_firmware_renderer_init_with_fonts(&renderer, gp100_development_font_10x14(), font, font));
    CHECK(gp100_display_canvas_init(&canvas, pixels, GP100_UI_LOGICAL_WIDTH, GP100_UI_LOGICAL_HEIGHT,
                                    GP100_UI_LOGICAL_WIDTH));
    for (size_t i = 0u; i < sizeof(screens) / sizeof(screens[0]); ++i) {
        CHECK(gp100_ui_runtime_set_mode(&runtime.ui, screens[i], &runtime.preset, &runtime.settings));
        if (screens[i] == GP100_UI_MODE_GLOBAL) {
            runtime.ui.global.menu_item = GP100_GLOBAL_FOOTSWITCH_MODE;
        }
        CHECK(gp100_firmware_renderer_render(&renderer, &canvas, &runtime, &context));
    }
    return 0;
}

int main(void)
{
    return test_tap_stays() || test_hold_switches_back() || test_both_footswitches_take_it_back() ||
           test_hold_never_leaves_momentary() || test_edit_pressed_while_held() ||
           test_preset_changed_while_held() || test_other_screens_and_tap_tempo() ||
           test_the_other_two_modes_are_as_before() || test_global_menu_and_record() || test_every_screen_draws();
}
