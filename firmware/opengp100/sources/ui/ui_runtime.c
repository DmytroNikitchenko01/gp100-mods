#include "ui_runtime.h"

#include <string.h>

static bool s_no_looper;
static bool s_no_drums;

void gp100_ui_runtime_leave_out(bool looper, bool drums)
{
    s_no_looper = looper;
    s_no_drums = drums;
}

bool gp100_ui_runtime_has_looper(void) { return !s_no_looper; }
bool gp100_ui_runtime_has_drums(void) { return !s_no_drums; }

static bool left_out(gp100_ui_mode_t mode)
{
    return (mode == GP100_UI_MODE_LOOPER && s_no_looper) || (mode == GP100_UI_MODE_DRUM && s_no_drums);
}

static bool valid_mode(gp100_ui_mode_t mode)
{
    return mode >= GP100_UI_MODE_PLAY &&
           mode <= GP100_UI_MODE_CONSTRUCT;
}

/* Leaving a screen drops any open picker, pending preview or undo (the caller reverted a preview). */
static void reset_editor_state(gp100_patch_editor_t *editor)
{
    editor->picker = GP100_PATCH_PICK_NONE;
    editor->confirm_discard = false;
    editor->added = false;
    editor->preview_pending = false;
    editor->preview_applied = false;
    editor->undo_available = false;
    editor->edit_held = false;
}

bool gp100_ui_runtime_set_mode(
    gp100_ui_runtime_t *runtime,
    gp100_ui_mode_t mode,
    const gp100_preset_record_t *preset,
    const gp100_settings_record_t *settings)
{
    if (runtime == NULL || !valid_mode(mode)) {
        return false;
    }
    if (runtime->mode == mode || left_out(mode)) {
        return true;
    }
    runtime->patch_editor.hint_alt = false;
    switch (mode) {
    case GP100_UI_MODE_PLAY:
        runtime->play_footswitch_release_pending = false;
        break;
    case GP100_UI_MODE_DRUM:
        runtime->drum_release_guard = true;
        /* Coming back from Save or the guide keeps where the Drum screen came from. */
        runtime->drum_from_looper = runtime->mode == GP100_UI_MODE_LOOPER ||
            (runtime->drum_from_looper && (runtime->mode == GP100_UI_MODE_SAVE ||
                                           runtime->mode == GP100_UI_MODE_GLOBAL));
        break;
    case GP100_UI_MODE_TUNER:
        if (!gp100_tuner_screen_load_settings(
                &runtime->tuner, settings)) {
            return false;
        }
        break;
    case GP100_UI_MODE_EDIT:
        gp100_edit_controller_init(&runtime->edit);
        reset_editor_state(&runtime->patch_editor);
        runtime->patch_editor.page = 0u;
        runtime->patch_editor.result = GP100_PATCH_OK;
        if (gp100_patch_is_native(preset)) {
            const size_t count = gp100_patch_count(preset);
            if (runtime->patch_editor.position >= count) {
                runtime->patch_editor.position = count == 0u ? 0u : (uint8_t)(count - 1u);
            }
        }
        break;
    case GP100_UI_MODE_CONSTRUCT:
        reset_editor_state(&runtime->patch_editor);
        runtime->patch_editor.result = GP100_PATCH_OK;
        break;
    case GP100_UI_MODE_LOOPER:
        runtime->looper_pair_release_guard = true;
        runtime->looper_clear_feedback = false;
        break;
    case GP100_UI_MODE_GLOBAL: {
        const gp100_global_menu_item_t remembered = runtime->global.menu_item;
        gp100_global_controller_init(&runtime->global);
        runtime->global.menu_item = remembered;   /* open where it was left */
        break;
    }
    case GP100_UI_MODE_SAVE:
        if (!gp100_save_screen_init(
                &runtime->save, runtime->logical_preset, preset)) {
            return false;
        }
        if (runtime->mode == GP100_UI_MODE_DRUM ||
            runtime->mode == GP100_UI_MODE_EDIT ||
            runtime->mode == GP100_UI_MODE_CONSTRUCT ||
            runtime->mode == GP100_UI_MODE_GLOBAL) {
            runtime->save.return_mode = runtime->mode;
        }
        break;
    case GP100_UI_MODE_HARDWARE_TEST:
        gp100_hardware_test_reset(
            &runtime->hardware_test,
            runtime->hardware_test.effect_enabled);
        break;
    default:
        break;
    }
    runtime->mode = mode;
    return true;
}

bool gp100_ui_runtime_init(
    gp100_ui_runtime_t *runtime,
    gp100_ui_mode_t initial_mode,
    uint16_t logical_preset,
    bool drum_enabled,
    bool effect_enabled,
    const gp100_preset_record_t *preset,
    const gp100_settings_record_t *settings)
{
    if (runtime == NULL || logical_preset >= GP100_TOTAL_LOGICAL_PRESETS) {
        return false;
    }
    memset(runtime, 0, sizeof(*runtime));
    runtime->logical_preset = logical_preset;
    runtime->drum_enabled = drum_enabled;
    gp100_tuner_reset(&runtime->tuner);
    /* The player's own tunings can be asked for before the tuner was open. */
    (void)gp100_tuner_screen_load_settings(&runtime->tuner, settings);
    gp100_hardware_test_reset(&runtime->hardware_test, effect_enabled);
    return gp100_ui_runtime_set_mode(
        runtime, initial_mode, preset, settings);
}

static bool enter_mode(
    gp100_ui_runtime_t *runtime,
    gp100_ui_mode_t next_mode,
    const gp100_preset_record_t *preset,
    const gp100_settings_record_t *settings,
    uint32_t *updates)
{
    if (next_mode == runtime->mode || left_out(next_mode)) {
        return true;
    }
    runtime->loop_drums_menu.open = false;   /* shared by two screens: never carry it over */
    if (!gp100_ui_runtime_set_mode(
            runtime, next_mode, preset, settings)) {
        return false;
    }
    *updates |= GP100_UI_UPDATE_MODE | GP100_UI_UPDATE_REDRAW;
    return true;
}

/* Holding GLOBAL on a normal screen opens the guide page for that screen. */
static bool help_requested(const gp100_ui_runtime_t *runtime, const gp100_event_t *event)
{
    gp100_ui_control_event_t decoded;

    if (runtime->mode != GP100_UI_MODE_PLAY && runtime->mode != GP100_UI_MODE_EDIT &&
        runtime->mode != GP100_UI_MODE_CONSTRUCT && runtime->mode != GP100_UI_MODE_DRUM &&
        runtime->mode != GP100_UI_MODE_LOOPER) {
        return false;
    }
    return gp100_decode_ui_control_event(event, &decoded) &&
           decoded.kind == GP100_UI_CONTROL_BUTTON &&
           decoded.control == GP100_BUTTON_GLOBAL && decoded.action == GP100_BUTTON_HOLD;
}

static bool footswitch_mode(
    const gp100_settings_record_t *settings,
    gp100_footswitch_mode_t *mode)
{
    int16_t value;

    if (!gp100_settings_get_i16(
            settings, GP100_SETTINGS_FOOTSWITCH_MODE, &value) ||
        value < GP100_FOOTSWITCH_MODE_PATCH ||
        value > GP100_FOOTSWITCH_MODE_MOMENTARY) {
        return false;
    }
    *mode = (gp100_footswitch_mode_t)value;
    return true;
}

/* Footswitch mode Momentary: on the Play screen a footswitch switches its effects when it is pressed. Let go soon, they stay
 * that way; after a hold they switch back. A footswitch without effects does nothing when held. True: the event is used up. */
static bool momentary_stomp(gp100_ui_runtime_t *runtime, gp100_preset_record_t *preset,
                            const gp100_settings_record_t *settings, const gp100_event_t *event, uint32_t *updates)
{
    gp100_ui_control_event_t control;
    gp100_footswitch_mode_t mode;
    uint16_t logical_preset = runtime->logical_preset;

    if (!gp100_decode_ui_control_event(event, &control)) return false;
    const bool stomp = footswitch_mode(settings, &mode) && mode == GP100_FOOTSWITCH_MODE_MOMENTARY;
    const bool same = stomp && runtime->momentary_preset == logical_preset;
    if (control.kind == GP100_UI_CONTROL_FOOTSWITCH_PAIR) {
        /* Both together (tuner, Looper): take back what the first one switched. */
        for (size_t i = 0u; i < 2u; ++i) {
            if (runtime->momentary_state[i] != 0u && same &&
                gp100_play_footswitch(settings, preset, &logical_preset, i) == GP100_PLAY_ACTION_PRESET_CHANGED)
                *updates |= GP100_UI_UPDATE_PRESET | GP100_UI_UPDATE_REDRAW;
            runtime->momentary_state[i] = 0u;
        }
        return false;
    }
    if (control.kind != GP100_UI_CONTROL_BUTTON || control.control > GP100_BUTTON_FOOTSWITCH_PLUS) return false;
    uint8_t *state = &runtime->momentary_state[control.control];
    if (control.action == GP100_BUTTON_PRESS || control.action == GP100_BUTTON_DOUBLE_PRESS) {
        *state = 0u;
        if (!stomp || runtime->mode != GP100_UI_MODE_PLAY || runtime->tap_tempo_enabled ||
            gp100_play_footswitch(settings, preset, &logical_preset, control.control) != GP100_PLAY_ACTION_PRESET_CHANGED)
            return false;
        *state = 1u;
        runtime->momentary_preset = logical_preset;
        runtime->play_footswitch_release_pending = false;
        *updates |= GP100_UI_UPDATE_PRESET | GP100_UI_UPDATE_REDRAW;
        return true;
    }
    if (*state == 0u) return false;
    if (control.action != GP100_BUTTON_RELEASE) {   /* HOLD, REPEAT */
        *state = 2u;
        return true;
    }
    if (*state == 2u && same &&
        gp100_play_footswitch(settings, preset, &logical_preset, control.control) == GP100_PLAY_ACTION_PRESET_CHANGED)
        *updates |= GP100_UI_UPDATE_PRESET | GP100_UI_UPDATE_REDRAW;
    *state = 0u;
    return true;
}

bool gp100_ui_runtime_handle_event(
    gp100_ui_runtime_t *runtime,
    gp100_preset_record_t *preset,
    gp100_settings_record_t *settings,
    gp100_looper_engine_t *looper,
    const gp100_event_t *event,
    uint32_t *updates)
{
    gp100_ui_mode_t next_mode;
    uint32_t next_updates = GP100_UI_UPDATE_NONE;

    if (runtime == NULL || preset == NULL || settings == NULL ||
        looper == NULL || event == NULL || updates == NULL ||
        !valid_mode(runtime->mode)) {
        return false;
    }
    next_mode = runtime->mode;
    /* Drums follow the loop (also below, after the event): catch a change the audio made. */
    if (gp100_looper_screen_follow_drums(looper, settings, &runtime->looper_drum_follow,
                                         &runtime->drum_enabled)) {
        next_updates |= GP100_UI_UPDATE_DRUM | GP100_UI_UPDATE_REDRAW;
    }
    if (momentary_stomp(runtime, preset, settings, event, &next_updates)) {
        *updates = next_updates;
        return true;
    }
    if (help_requested(runtime, event)) {
        const gp100_ui_mode_t context = runtime->mode;
        const bool editor_mode = context == GP100_UI_MODE_EDIT || context == GP100_UI_MODE_CONSTRUCT;
        const bool picker_open = editor_mode &&
                                 runtime->patch_editor.picker == GP100_PATCH_PICK_EFFECT;

        if (!enter_mode(runtime, GP100_UI_MODE_GLOBAL, preset, settings, &next_updates)) {
            return false;
        }
        gp100_global_controller_open_guide(&runtime->global, context, picker_open);
        *updates = next_updates;
        return true;
    }
    /* Holding EDIT in Edit opens the Signal Chain menu: see below, after the mode change. */
    gp100_ui_control_event_t control;
    const gp100_ui_mode_t from = runtime->mode;
    const bool edit_held = gp100_decode_ui_control_event(event, &control) &&
        control.kind == GP100_UI_CONTROL_BUTTON && control.control == GP100_BUTTON_EDIT &&
        control.action == GP100_BUTTON_HOLD;
    switch (runtime->mode) {
    case GP100_UI_MODE_PLAY: {
        gp100_play_event_result_t result = gp100_play_handle_event(
            settings, preset, &runtime->logical_preset,
            &runtime->drum_enabled, &runtime->tap_tempo_enabled,
            &runtime->play_footswitch_release_pending,
            &runtime->tap_count, &runtime->last_tap_tick,
            event, &next_mode);

        if (result == GP100_PLAY_EVENT_INVALID) return false;
        if (result == GP100_PLAY_EVENT_SETTINGS_CHANGED)
            next_updates |= GP100_UI_UPDATE_SETTINGS;
        if (result == GP100_PLAY_EVENT_PRESET_CHANGED)
            next_updates |= GP100_UI_UPDATE_PRESET;
        if (result == GP100_PLAY_EVENT_PRESET_SELECTED)
            next_updates |= GP100_UI_UPDATE_PRESET_LOAD;
        if (result == GP100_PLAY_EVENT_DRUM_TOGGLED)
            next_updates |= GP100_UI_UPDATE_DRUM;
        if (result == GP100_PLAY_EVENT_TAP_TEMPO_TOGGLED)
            next_updates |= GP100_UI_UPDATE_TAP_TEMPO;
        if (result == GP100_PLAY_EVENT_TAP_TEMPO_APPLIED)
            next_updates |= GP100_UI_UPDATE_PRESET;
        if (result != GP100_PLAY_EVENT_UNHANDLED)
            next_updates |= GP100_UI_UPDATE_REDRAW;
        break;
    }
    case GP100_UI_MODE_TUNER: {
        gp100_tuner_screen_event_result_t result =
            gp100_tuner_screen_handle_event(
                &runtime->tuner, settings, event, &next_mode);

        if (result == GP100_TUNER_SCREEN_EVENT_INVALID) return false;
        if (result == GP100_TUNER_SCREEN_EVENT_SETTINGS_CHANGED)
            next_updates |= GP100_UI_UPDATE_SETTINGS |
                            GP100_UI_UPDATE_REDRAW;
        if (result == GP100_TUNER_SCREEN_EVENT_VIEW_CHANGED)
            next_updates |= GP100_UI_UPDATE_REDRAW;
        break;
    }
    case GP100_UI_MODE_DRUM: {
        gp100_drum_event_result_t result = gp100_drum_handle_event(
            settings, preset, &runtime->logical_preset,
            &runtime->drum_enabled, &runtime->drum_release_guard,
            &runtime->loop_drums_menu, event, &next_mode);

        if (result == GP100_DRUM_EVENT_INVALID) return false;
        if (result == GP100_DRUM_EVENT_MODE_CHANGED && next_mode == GP100_UI_MODE_PLAY &&
            runtime->drum_from_looper)
            next_mode = GP100_UI_MODE_LOOPER;   /* EXIT: back to the Looper it was opened from */
        if (result == GP100_DRUM_EVENT_SETTINGS_CHANGED) {
            gp100_looper_screen_apply_settings(looper, settings);   /* Sync, from the menu */
            next_updates |= GP100_UI_UPDATE_SETTINGS;
        }
        if (result == GP100_DRUM_EVENT_PLAYBACK_TOGGLED)
            next_updates |= GP100_UI_UPDATE_DRUM;
        if (result == GP100_DRUM_EVENT_PRESET_CHANGED)
            next_updates |= GP100_UI_UPDATE_PRESET;
        if (result == GP100_DRUM_EVENT_PRESET_SELECTED)
            next_updates |= GP100_UI_UPDATE_PRESET_LOAD;
        if (result != GP100_DRUM_EVENT_UNHANDLED)
            next_updates |= GP100_UI_UPDATE_REDRAW;
        break;
    }
    case GP100_UI_MODE_LOOPER: {
        gp100_looper_event_result_t result =
            gp100_looper_screen_handle_event(
                looper, settings, &runtime->logical_preset,
                &runtime->drum_enabled, &runtime->loop_drums_menu, event,
                &runtime->looper_pair_release_guard,
                &runtime->looper_clear_feedback, &next_mode);

        if (result == GP100_LOOPER_EVENT_INVALID) return false;
        if (result == GP100_LOOPER_EVENT_SETTINGS_CHANGED)
            next_updates |= GP100_UI_UPDATE_SETTINGS;
        if (result == GP100_LOOPER_EVENT_PRESET_SELECTED)
            next_updates |= GP100_UI_UPDATE_PRESET_LOAD;
        if (result == GP100_LOOPER_EVENT_ENGINE_ACTION)
            next_updates |= GP100_UI_UPDATE_LOOPER;
        if (result == GP100_LOOPER_EVENT_DRUM_TOGGLED)   /* DRUM in/out of the loop is saved */
            next_updates |= GP100_UI_UPDATE_DRUM | GP100_UI_UPDATE_SETTINGS;
        if (result != GP100_LOOPER_EVENT_UNHANDLED)
            next_updates |= GP100_UI_UPDATE_REDRAW;
        break;
    }
    case GP100_UI_MODE_CONSTRUCT:
    case GP100_UI_MODE_EDIT: {
        gp100_edit_event_result_t result;
        if (gp100_patch_is_native(preset)) {
            const bool could_undo = runtime->patch_editor.undo_available;
            result = gp100_patch_editor_handle(
                &runtime->patch_editor, runtime->mode, preset, settings,
                &runtime->logical_preset, &runtime->drum_enabled, event, &next_mode);
            /* A no-op (e.g. moving past the end) must not silently disable the visible Undo knob. */
            if (could_undo && result == GP100_EDIT_EVENT_UNHANDLED) {
                runtime->patch_editor.undo_available = true;
            }
        } else {
            gp100_footswitch_mode_t mode;
            if (!footswitch_mode(settings, &mode)) return false;
            result = gp100_edit_controller_handle_event(
                &runtime->edit, preset, settings, &runtime->logical_preset,
                mode, &runtime->drum_enabled, event, &next_mode);
        }
        if (result == GP100_EDIT_EVENT_INVALID) return false;
        if (result == GP100_EDIT_EVENT_PRESET_CHANGED)
            next_updates |= GP100_UI_UPDATE_PRESET;
        if (result == GP100_EDIT_EVENT_PRESET_SELECTED)
            next_updates |= GP100_UI_UPDATE_PRESET_LOAD;
        if (result == GP100_EDIT_EVENT_DRUM_TOGGLED)
            next_updates |= GP100_UI_UPDATE_DRUM;
        if (result != GP100_EDIT_EVENT_UNHANDLED)
            next_updates |= GP100_UI_UPDATE_REDRAW;
        break;
    }
    case GP100_UI_MODE_GLOBAL: {
        const gp100_global_view_t previous_view = runtime->global.view;
        gp100_global_event_result_t result =
            gp100_global_controller_handle_expression_event(
                &runtime->global, preset, event);

        if (result == GP100_GLOBAL_EVENT_UNHANDLED) {
            result = gp100_global_controller_handle_event(
                &runtime->global, settings, event, &next_mode);
        }

        if (result == GP100_GLOBAL_EVENT_INVALID) return false;
        if (previous_view != GP100_GLOBAL_VIEW_PRESET_REORDER &&
            runtime->global.view == GP100_GLOBAL_VIEW_PRESET_REORDER &&
            runtime->logical_preset < GP100_USER_PRESETS) {
            runtime->global.reorder.cursor = runtime->logical_preset;
        }
        if (result == GP100_GLOBAL_EVENT_SETTINGS_CHANGED)
            next_updates |= GP100_UI_UPDATE_SETTINGS;
        if (result == GP100_GLOBAL_EVENT_PRESET_CHANGED)
            next_updates |= GP100_UI_UPDATE_PRESET;
        if (result == GP100_GLOBAL_EVENT_DRUM_TOGGLE_REQUESTED) {
            runtime->drum_enabled = !runtime->drum_enabled;
            next_updates |= GP100_UI_UPDATE_DRUM;
        }
        if (result == GP100_GLOBAL_EVENT_FACTORY_RESET_REQUESTED)
            next_updates |= GP100_UI_UPDATE_FACTORY_RESET;
        if (result == GP100_GLOBAL_EVENT_CALIBRATION_COMMIT)
            next_updates |= GP100_UI_UPDATE_CALIBRATION_COMMIT;
        if (result == GP100_GLOBAL_EVENT_PRESET_ORDER_COMMIT)
            next_updates |= GP100_UI_UPDATE_PRESET_ORDER_COMMIT;
        if (runtime->global.guide_return_pending) {
            /* The guide was opened by holding GLOBAL: go back to that screen as it was left (no re-init, so an
             * open effect list or menu is still there). */
            next_mode = runtime->global.guide_return;
            runtime->global.guide_return_pending = false;
            runtime->mode = next_mode;
            next_updates |= GP100_UI_UPDATE_MODE;
        }
        if (result != GP100_GLOBAL_EVENT_UNHANDLED)
            next_updates |= GP100_UI_UPDATE_REDRAW;
        break;
    }
    case GP100_UI_MODE_SAVE: {
        gp100_save_event_result_t result =
            gp100_save_screen_handle_event(
                &runtime->save, &runtime->drum_enabled,
                event, &next_mode);

        if (result == GP100_SAVE_EVENT_INVALID) return false;
        if (result == GP100_SAVE_EVENT_COMMIT_REQUEST)
            next_updates |= GP100_UI_UPDATE_SAVE_COMMIT;
        if (result == GP100_SAVE_EVENT_DRUM_TOGGLED)
            next_updates |= GP100_UI_UPDATE_DRUM;
        if (result != GP100_SAVE_EVENT_UNHANDLED)
            next_updates |= GP100_UI_UPDATE_REDRAW;
        break;
    }
    case GP100_UI_MODE_HARDWARE_TEST: {
        gp100_ui_control_event_t decoded;

        if (gp100_hardware_test_handle_event(
                &runtime->hardware_test, event)) {
            next_updates |= GP100_UI_UPDATE_REDRAW;
            if (runtime->hardware_test.exit_ready &&
                gp100_decode_ui_control_event(event, &decoded) &&
                decoded.kind == GP100_UI_CONTROL_BUTTON &&
                decoded.action == GP100_BUTTON_RELEASE) {
                next_mode = GP100_UI_MODE_PLAY;
            }
        }
        break;
    }
    default:
        return false;
    }
    /* "Edit tone" from the Looper's menu (also via its Drum screen): EXIT goes back to the Looper. */
    if (next_mode == GP100_UI_MODE_EDIT && (from == GP100_UI_MODE_LOOPER ||
        (from == GP100_UI_MODE_DRUM && runtime->drum_from_looper))) {
        runtime->patch_editor.from_looper = true;
    }
    if (from == GP100_UI_MODE_EDIT && next_mode == GP100_UI_MODE_PLAY && runtime->patch_editor.from_looper &&
        gp100_decode_ui_control_event(event, &control) && control.kind == GP100_UI_CONTROL_BUTTON &&
        control.control == GP100_BUTTON_EXIT) {
        next_mode = GP100_UI_MODE_LOOPER;
    }
    if (next_mode == GP100_UI_MODE_PLAY || next_mode == GP100_UI_MODE_LOOPER ||
        next_mode == GP100_UI_MODE_DRUM || next_mode == GP100_UI_MODE_TUNER) {
        runtime->patch_editor.from_looper = false;
    }
    if (!enter_mode(
            runtime, next_mode, preset, settings, &next_updates)) {
        return false;
    }
    /* Only the release of the two-footswitch hold that opened the Looper is ignored. */
    if (runtime->mode == GP100_UI_MODE_LOOPER && from != GP100_UI_MODE_LOOPER &&
        gp100_decode_ui_control_event(event, &control) && control.kind != GP100_UI_CONTROL_FOOTSWITCH_PAIR) {
        runtime->looper_pair_release_guard = false;
    }
    if (edit_held && from == GP100_UI_MODE_EDIT && runtime->mode == GP100_UI_MODE_CONSTRUCT) {
        gp100_patch_editor_open_menu(&runtime->patch_editor);
    }
    /* The drums follow the loop's REC / STOP / PLAY / CLEAR, wherever the event came from
     * (the app also sends a tick when the loop changes state on its own). */
    if (gp100_looper_screen_follow_drums(looper, settings, &runtime->looper_drum_follow,
                                         &runtime->drum_enabled)) {
        next_updates |= GP100_UI_UPDATE_DRUM | GP100_UI_UPDATE_REDRAW;
    }
    if (s_no_drums && runtime->drum_enabled) {
        runtime->drum_enabled = false;
        next_updates &= ~(uint32_t)GP100_UI_UPDATE_DRUM;
    }
    *updates = next_updates;
    return true;
}
