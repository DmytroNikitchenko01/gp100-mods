#include "ui/ui_runtime.h"

#include <string.h>

static bool initialize_settings(gp100_settings_record_t *settings)
{
    memset(settings, 0, sizeof(*settings));
    return gp100_settings_set_i16(
               settings, GP100_SETTINGS_MASTER_VOLUME, 50) &&
           gp100_settings_set_i16(
               settings, GP100_SETTINGS_FOOTSWITCH_MODE,
               GP100_FOOTSWITCH_MODE_PATCH) &&
           gp100_settings_set_i16(
               settings, GP100_SETTINGS_TUNER_MODE,
               GP100_TUNER_OUTPUT_THRU) &&
           gp100_settings_set_i16(
               settings, GP100_SETTINGS_TUNER_REFERENCE_HZ, 440) &&
           gp100_settings_set_i16(
               settings, GP100_SETTINGS_DRUM_GENRE, 0) &&
           gp100_settings_set_i16(
               settings, GP100_SETTINGS_DRUM_STYLE, 0) &&
           gp100_settings_set_i16(
               settings, GP100_SETTINGS_DRUM_STYLE_IN_GENRE, 0) &&
           gp100_settings_set_i16(
               settings, GP100_SETTINGS_DRUM_TEMPO, 120) &&
           gp100_settings_set_i16(
               settings, GP100_SETTINGS_DRUM_VOLUME, 80);
}

/* Without the Looper and the drums neither their screens nor the DRUM button do anything; with them everything is as before. */
static int test_left_out(gp100_preset_record_t *preset, gp100_settings_record_t *settings, gp100_looper_engine_t *looper)
{
    for (int out = 1; out >= 0; --out) {
        gp100_ui_runtime_t runtime;
        gp100_event_t event = {0};
        uint32_t updates = 0u;

        gp100_ui_runtime_leave_out(out != 0, out != 0);
        if (!gp100_ui_runtime_init(&runtime, GP100_UI_MODE_PLAY, 0u, false, true, preset, settings)) return 1;
        event.code = gp100_button_event_code(GP100_BUTTON_DRUM, GP100_BUTTON_RELEASE);
        if (!gp100_ui_runtime_handle_event(&runtime, preset, settings, looper, &event, &updates) || runtime.drum_enabled == (out != 0) ||
            ((updates & GP100_UI_UPDATE_DRUM) == 0u) != (out != 0)) return 2;
        event.code = gp100_button_event_code(GP100_BUTTON_DRUM, GP100_BUTTON_HOLD);
        if (!gp100_ui_runtime_handle_event(&runtime, preset, settings, looper, &event, &updates) ||
            runtime.mode != (out ? GP100_UI_MODE_PLAY : GP100_UI_MODE_DRUM) || ((updates & GP100_UI_UPDATE_MODE) == 0u) != (out != 0)) return 3;
        if (!gp100_ui_runtime_set_mode(&runtime, GP100_UI_MODE_PLAY, preset, settings) ||
            !gp100_ui_runtime_set_mode(&runtime, GP100_UI_MODE_LOOPER, preset, settings) ||
            runtime.mode != (out ? GP100_UI_MODE_PLAY : GP100_UI_MODE_LOOPER)) return 4;
    }
    return 0;
}

static bool test_preset_reorder(gp100_preset_record_t *preset,
                                gp100_settings_record_t *settings,
                                gp100_looper_engine_t *looper)
{
    gp100_ui_runtime_t runtime;
    const gp100_preset_record_t before = *preset;
    const gp100_settings_record_t settings_before = *settings;
    if (!gp100_ui_runtime_init(&runtime, GP100_UI_MODE_GLOBAL, 6u, false, true,
                               preset, settings)) {
        return false;
    }
    runtime.global.menu_item = GP100_GLOBAL_PRESETS;
    const uint32_t para = gp100_button_event_code(GP100_BUTTON_PARA, GP100_BUTTON_RELEASE);
    const uint32_t exit = gp100_button_event_code(GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
    const uint32_t backward = gp100_encoder_event_code(GP100_ENCODER_PARA, false, 5u);
    const struct {
        uint32_t code;
        uint16_t position;
        bool moving;
        bool save;
        gp100_global_view_t view;
    } steps[] = {
        {para, 6u, false, false, GP100_GLOBAL_VIEW_PRESET_REORDER},
        {para, 6u, true, false, GP100_GLOBAL_VIEW_PRESET_REORDER},
        {backward, 1u, true, false, GP100_GLOBAL_VIEW_PRESET_REORDER},
        {exit, 6u, false, false, GP100_GLOBAL_VIEW_PRESET_REORDER},
        {para, 6u, true, false, GP100_GLOBAL_VIEW_PRESET_REORDER},
        {para, 6u, false, false, GP100_GLOBAL_VIEW_PRESET_REORDER},
        {para, 6u, true, false, GP100_GLOBAL_VIEW_PRESET_REORDER},
        {backward, 1u, true, false, GP100_GLOBAL_VIEW_PRESET_REORDER},
        {para, 1u, true, true, GP100_GLOBAL_VIEW_PRESET_REORDER},
        {exit, 6u, false, false, GP100_GLOBAL_VIEW_PRESET_REORDER},
        {exit, 6u, false, false, GP100_GLOBAL_VIEW_MENU},
    };
    for (size_t i = 0u; i < sizeof(steps) / sizeof(steps[0]); ++i) {
        const gp100_event_t event = {.code = steps[i].code};
        uint32_t updates;
        if (!gp100_ui_runtime_handle_event(&runtime, preset, settings, looper,
                                           &event, &updates) ||
            updates != (GP100_UI_UPDATE_REDRAW |
                (steps[i].save ? GP100_UI_UPDATE_PRESET_ORDER_COMMIT : 0u)) ||
            runtime.global.view != steps[i].view ||
            runtime.global.reorder.cursor != steps[i].position ||
            runtime.global.reorder.moving != steps[i].moving ||
            runtime.logical_preset != 6u) {
            return false;
        }
    }
    return memcmp(preset, &before, sizeof(before)) == 0 &&
           memcmp(settings, &settings_before, sizeof(settings_before)) == 0;
}

/* EXIT on the Drum screen goes back to the Looper when it was opened from there
 * (also after a trip to Save), and to Play otherwise. */
static int test_drum_exit_returns(gp100_preset_record_t *preset,
                                  gp100_settings_record_t *settings,
                                  gp100_looper_engine_t *looper)
{
    static const gp100_ui_mode_t from[] = {GP100_UI_MODE_LOOPER, GP100_UI_MODE_PLAY};
    gp100_ui_runtime_t runtime;
    gp100_event_t event = {0u, 0u};
    uint32_t updates;

    for (unsigned i = 0u; i < 2u; ++i) {
        if (!gp100_ui_runtime_init(&runtime, from[i], 0u, false, true, preset, settings)) {
            return 1;
        }
        event.code = gp100_button_event_code(GP100_BUTTON_DRUM, GP100_BUTTON_HOLD);
        if (!gp100_ui_runtime_handle_event(&runtime, preset, settings, looper, &event, &updates) ||
            runtime.mode != GP100_UI_MODE_DRUM) {
            return 2;
        }
        if (i == 0u && (!gp100_ui_runtime_set_mode(&runtime, GP100_UI_MODE_SAVE, preset, settings) ||
                        !gp100_ui_runtime_set_mode(&runtime, GP100_UI_MODE_DRUM, preset, settings))) {
            return 3;
        }
        event.code = gp100_button_event_code(GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
        if (!gp100_ui_runtime_handle_event(&runtime, preset, settings, looper, &event, &updates) ||
            runtime.mode != (i == 0u ? GP100_UI_MODE_LOOPER : GP100_UI_MODE_PLAY)) {
            return 4;
        }
    }
    /* Looper -> Drum -> Play -> Drum: EXIT goes to Play again. */
    if (!gp100_ui_runtime_set_mode(&runtime, GP100_UI_MODE_DRUM, preset, settings) ||
        !gp100_ui_runtime_set_mode(&runtime, GP100_UI_MODE_PLAY, preset, settings) ||
        !gp100_ui_runtime_set_mode(&runtime, GP100_UI_MODE_DRUM, preset, settings) ||
        !gp100_ui_runtime_handle_event(&runtime, preset, settings, looper, &event, &updates) ||
        runtime.mode != GP100_UI_MODE_PLAY) {
        return 5;
    }
    return 0;
}

int main(void)
{
    static int32_t looper_storage[1024];
    gp100_ui_runtime_t runtime;
    gp100_preset_record_t preset;
    gp100_settings_record_t settings;
    gp100_looper_engine_t looper;
    gp100_event_t event = {0u, 0u};
    uint32_t updates;
    int16_t setting;
    bool drum_before;

    memset(&preset, 0, sizeof(preset));
    if (!gp100_preset_set_name(&preset, "Runtime") ||
        !gp100_preset_set_tempo_bpm(&preset, 120u) ||
        !gp100_preset_set_level(&preset, 50u) ||
        !initialize_settings(&settings) ||
        !gp100_looper_init(
            &looper, looper_storage,
            sizeof(looper_storage) / sizeof(looper_storage[0]),
            GP100_LOOPER_PRE_EFFECTS, 90u, 80u) ||
        !gp100_ui_runtime_init(
            &runtime, GP100_UI_MODE_PLAY, 0u, false, true,
            &preset, &settings)) {
        return 1;
    }

    event.code = gp100_encoder_event_code(
        GP100_ENCODER_QUICK_1, true, 2u);
    if (!gp100_ui_runtime_handle_event(
            &runtime, &preset, &settings, &looper, &event, &updates) ||
        updates != (GP100_UI_UPDATE_REDRAW |
                    GP100_UI_UPDATE_SETTINGS) ||
        !gp100_settings_get_i16(
            &settings, GP100_SETTINGS_MASTER_VOLUME, &setting) ||
        setting != 52) {
        return 2;
    }

    /* No footswitch hold starts tap tempo any more; set the state a MIDI/live source would. */
    runtime.tap_tempo_enabled = true;
    runtime.play_footswitch_release_pending = true;
    runtime.tap_count = 0u;
    runtime.last_tap_tick = 500u;
    event.value = 500u;
    event.value = 700u;
    event.code = gp100_button_event_code(
        GP100_BUTTON_FOOTSWITCH_MINUS, GP100_BUTTON_RELEASE);
    if (!gp100_ui_runtime_handle_event(
            &runtime, &preset, &settings, &looper, &event, &updates) ||
        runtime.tap_count != 0u || runtime.last_tap_tick != 500u ||
        updates != GP100_UI_UPDATE_NONE) {
        return 19;
    }
    event.value = 1000u;
    if (!gp100_ui_runtime_handle_event(
            &runtime, &preset, &settings, &looper, &event, &updates) ||
        runtime.tap_count != 1u || runtime.last_tap_tick != 1000u ||
        gp100_preset_tempo_bpm(&preset) != 120u ||
        updates != (GP100_UI_UPDATE_REDRAW |
                    GP100_UI_UPDATE_PRESET)) {
        return 19;
    }
    event.value = 1600u;
    if (!gp100_ui_runtime_handle_event(
            &runtime, &preset, &settings, &looper, &event, &updates) ||
        gp100_preset_tempo_bpm(&preset) != 100u ||
        updates != (GP100_UI_UPDATE_REDRAW |
                    GP100_UI_UPDATE_PRESET)) {
        return 20;
    }
    runtime.tap_tempo_enabled = false;
    event.code = gp100_button_event_code(
        GP100_BUTTON_FOOTSWITCH_PLUS, GP100_BUTTON_HOLD);
    if (!gp100_ui_runtime_handle_event(
            &runtime, &preset, &settings, &looper, &event, &updates) ||
        updates != (GP100_UI_UPDATE_REDRAW |
                    GP100_UI_UPDATE_SETTINGS) ||
        !gp100_settings_get_i16(
            &settings, GP100_SETTINGS_FOOTSWITCH_MODE, &setting) ||
        setting != GP100_FOOTSWITCH_MODE_STOMP) {
        return 18;
    }

    event.code = gp100_button_event_code(
        GP100_BUTTON_DRUM, GP100_BUTTON_HOLD);
    if (!gp100_ui_runtime_handle_event(
            &runtime, &preset, &settings, &looper, &event, &updates) ||
        runtime.mode != GP100_UI_MODE_DRUM ||
        !runtime.drum_release_guard ||
        (updates & GP100_UI_UPDATE_MODE) == 0u) {
        return 3;
    }
    drum_before = runtime.drum_enabled;
    event.code = gp100_button_event_code(
        GP100_BUTTON_DRUM, GP100_BUTTON_RELEASE);
    if (!gp100_ui_runtime_handle_event(
            &runtime, &preset, &settings, &looper, &event, &updates) ||
        runtime.mode != GP100_UI_MODE_DRUM ||
        runtime.drum_release_guard ||
        runtime.drum_enabled != drum_before ||
        updates != GP100_UI_UPDATE_REDRAW) {
        return 3;
    }
    event.code = gp100_encoder_event_code(
        GP100_ENCODER_QUICK_2, true, 1u);
    if (!gp100_ui_runtime_handle_event(
            &runtime, &preset, &settings, &looper, &event, &updates) ||
        (updates & GP100_UI_UPDATE_SETTINGS) == 0u ||
        !gp100_settings_get_i16(
            &settings, GP100_SETTINGS_DRUM_TEMPO, &setting) ||
        setting != 121) {
        return 4;
    }
    if (!gp100_settings_set_i16(
            &settings, GP100_SETTINGS_FOOTSWITCH_MODE,
            GP100_FOOTSWITCH_MODE_PATCH)) {
        return 21;
    }
    event.code = gp100_button_event_code(
        GP100_BUTTON_FOOTSWITCH_PLUS, GP100_BUTTON_RELEASE);
    if (!gp100_ui_runtime_handle_event(
            &runtime, &preset, &settings, &looper, &event, &updates) ||
        runtime.logical_preset != 1u ||
        updates != (GP100_UI_UPDATE_REDRAW |
                    GP100_UI_UPDATE_PRESET_LOAD)) {
        return 22;
    }
    event.code = gp100_button_event_code(
        GP100_BUTTON_FOOTSWITCH_PLUS, GP100_BUTTON_REPEAT);
    if (!gp100_ui_runtime_handle_event(
            &runtime, &preset, &settings, &looper, &event, &updates) ||
        runtime.logical_preset != 2u ||
        updates != (GP100_UI_UPDATE_REDRAW |
                    GP100_UI_UPDATE_PRESET_LOAD)) {
        return 23;
    }
    event.code = gp100_button_event_code(
        GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
    if (!gp100_ui_runtime_handle_event(
            &runtime, &preset, &settings, &looper, &event, &updates) ||
        runtime.mode != GP100_UI_MODE_PLAY) {
        return 5;
    }

    event.code = UINT32_C(0x40000000);
    if (!gp100_ui_runtime_handle_event(
            &runtime, &preset, &settings, &looper, &event, &updates) ||
        runtime.mode != GP100_UI_MODE_TUNER ||
        runtime.tuner.reference_hz != 440u) {
        return 6;
    }
    event.code = gp100_encoder_event_code(
        GP100_ENCODER_QUICK_3, true, 1u);
    if (!gp100_ui_runtime_handle_event(
            &runtime, &preset, &settings, &looper, &event, &updates) ||
        runtime.tuner.reference_hz != 441u ||
        (updates & GP100_UI_UPDATE_SETTINGS) == 0u) {
        return 7;
    }
    event.code = gp100_button_event_code(
        GP100_BUTTON_SAVE, GP100_BUTTON_RELEASE);
    if (!gp100_ui_runtime_handle_event(
            &runtime, &preset, &settings, &looper, &event, &updates) ||
        runtime.mode != GP100_UI_MODE_PLAY) {
        return 8;
    }

    event.code = gp100_button_event_code(
        GP100_BUTTON_SAVE, GP100_BUTTON_RELEASE);
    if (!gp100_ui_runtime_handle_event(
            &runtime, &preset, &settings, &looper, &event, &updates) ||
        runtime.mode != GP100_UI_MODE_SAVE ||
        strcmp(runtime.save.name, "Runtime") != 0) {
        return 9;
    }
    event.code = gp100_encoder_event_code(
        GP100_ENCODER_QUICK_1, true, 1u);
    if (!gp100_ui_runtime_handle_event(
            &runtime, &preset, &settings, &looper, &event, &updates) ||
        updates != GP100_UI_UPDATE_REDRAW) {
        return 10;
    }
    event.code = gp100_button_event_code(
        GP100_BUTTON_SAVE, GP100_BUTTON_RELEASE);
    if (!gp100_ui_runtime_handle_event(
            &runtime, &preset, &settings, &looper, &event, &updates) ||
        runtime.mode != GP100_UI_MODE_PLAY ||
        (updates & GP100_UI_UPDATE_SAVE_COMMIT) == 0u) {
        return 11;
    }

    event.code = gp100_button_event_code(
        GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE);
    if (!gp100_ui_runtime_handle_event(
            &runtime, &preset, &settings, &looper, &event, &updates) ||
        runtime.mode != GP100_UI_MODE_EDIT) {
        return 12;
    }
    event.code = gp100_encoder_event_code(
        GP100_ENCODER_PARA, true, 1u);
    if (!gp100_ui_runtime_handle_event(
            &runtime, &preset, &settings, &looper, &event, &updates) ||
        runtime.edit.selected_position != 1u ||
        updates != GP100_UI_UPDATE_REDRAW) {
        return 13;
    }
    event.code = gp100_button_event_code(
        GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
    if (!gp100_ui_runtime_handle_event(
            &runtime, &preset, &settings, &looper, &event, &updates) ||
        runtime.mode != GP100_UI_MODE_PLAY) {
        return 14;
    }
    if (!gp100_ui_runtime_handle_event(
            &runtime, &preset, &settings, &looper, &event, &updates) ||
        runtime.mode != GP100_UI_MODE_PLAY ||
        updates != GP100_UI_UPDATE_NONE) {
        return 14;
    }
    event.code = gp100_button_event_code(
        GP100_BUTTON_GLOBAL, GP100_BUTTON_RELEASE);
    if (!gp100_ui_runtime_handle_event(
            &runtime, &preset, &settings, &looper, &event, &updates) ||
        runtime.mode != GP100_UI_MODE_GLOBAL) {
        return 24;
    }
    drum_before = runtime.drum_enabled;
    event.code = gp100_button_event_code(
        GP100_BUTTON_DRUM, GP100_BUTTON_RELEASE);
    if (!gp100_ui_runtime_handle_event(
            &runtime, &preset, &settings, &looper, &event, &updates) ||
        runtime.drum_enabled == drum_before ||
        updates != (GP100_UI_UPDATE_REDRAW |
                    GP100_UI_UPDATE_DRUM)) {
        return 25;
    }
    event.code = gp100_button_event_code(
        GP100_BUTTON_FOOTSWITCH_MINUS, GP100_BUTTON_RELEASE);
    if (!gp100_ui_runtime_handle_event(
            &runtime, &preset, &settings, &looper, &event, &updates) ||
        runtime.mode != GP100_UI_MODE_PLAY) {
        return 26;
    }

    event.code = UINT32_C(0x40030000);
    if (!gp100_ui_runtime_handle_event(
            &runtime, &preset, &settings, &looper, &event, &updates) ||
        runtime.mode != GP100_UI_MODE_LOOPER ||
        !runtime.looper_pair_release_guard) {
        return 15;
    }
    event.code = UINT32_C(0x40000000);
    if (!gp100_ui_runtime_handle_event(
            &runtime, &preset, &settings, &looper, &event, &updates) ||
        runtime.mode != GP100_UI_MODE_LOOPER ||
        runtime.looper_pair_release_guard) {
        return 27;
    }
    event.code = gp100_button_event_code(
        GP100_BUTTON_FOOTSWITCH_MINUS, GP100_BUTTON_PRESS);
    if (!gp100_ui_runtime_handle_event(
            &runtime, &preset, &settings, &looper, &event, &updates) ||
        looper.state != GP100_LOOPER_RECORDING ||
        (updates & GP100_UI_UPDATE_LOOPER) == 0u ||
        gp100_ui_runtime_handle_event(
            NULL, &preset, &settings, &looper, &event, &updates)) {
        return 16;
    }
    if (!gp100_ui_runtime_set_mode(
            &runtime, GP100_UI_MODE_GLOBAL,
            &preset, &settings)) {
        return 32;
    }
    runtime.global.view = GP100_GLOBAL_VIEW_EXPRESSION;
    runtime.global.menu_item = GP100_GLOBAL_EXPRESSION_SETTING;
    runtime.global.expression_item = GP100_EXPRESSION_VOLUME_RANGE;
    if (!gp100_ui_runtime_set_mode(
            &runtime, GP100_UI_MODE_GLOBAL,
            &preset, &settings) ||
        runtime.global.view != GP100_GLOBAL_VIEW_EXPRESSION ||
        runtime.global.menu_item != GP100_GLOBAL_EXPRESSION_SETTING ||
        runtime.global.expression_item !=
            GP100_EXPRESSION_VOLUME_RANGE) {
        return 32;
    }
    if (!gp100_ui_runtime_set_mode(
            &runtime, GP100_UI_MODE_HARDWARE_TEST,
            &preset, &settings)) {
        return 17;
    }
    runtime.hardware_test.exit_ready = true;
    event.code = gp100_button_event_code(
        GP100_BUTTON_EXIT, GP100_BUTTON_RELEASE);
    if (!gp100_ui_runtime_handle_event(
            &runtime, &preset, &settings, &looper, &event, &updates) ||
        runtime.mode != GP100_UI_MODE_PLAY ||
        (updates & GP100_UI_UPDATE_MODE) == 0u) {
        return 18;
    }
    if (test_left_out(&preset, &settings, &looper) != 0) {
        return 35;
    }
    if (!test_preset_reorder(&preset, &settings, &looper)) {
        return 33;
    }
    if (test_drum_exit_returns(&preset, &settings, &looper) != 0) {
        return 34;
    }
    return 0;
}
