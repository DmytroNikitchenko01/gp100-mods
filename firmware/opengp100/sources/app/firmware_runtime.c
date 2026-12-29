#include "firmware_runtime.h"
#include "storage/patch_chain.h"

#include <string.h>

#define GP100_UNSAVED_WARNING_GUARD_MS 400u
/* A PARA "hold" reported within this time of a PARA turn comes from turning the push-encoder, not from a person
 * holding it down. */
#define GP100_LOCK_TURN_GUARD_MS 600u
#define GP100_LOCK_REDRAW_MS 50u   /* how often the progress bar moves */

typedef struct setting_default {
    gp100_settings_field_t field;
    int16_t value;
} setting_default_t;

static const setting_default_t common_setting_defaults[] = {
    {GP100_SETTINGS_FOOTSWITCH_MODE,
     GP100_FOOTSWITCH_MODE_PATCH},
    {GP100_SETTINGS_DRUM_GENRE, 0},
    {GP100_SETTINGS_DRUM_STYLE, 0},
    {GP100_SETTINGS_DRUM_STYLE_IN_GENRE, 0},
    {GP100_SETTINGS_DRUM_TEMPO, 120},
    {GP100_SETTINGS_TUNER_REFERENCE_HZ, 440},
    {GP100_SETTINGS_TUNER_MODE, GP100_TUNER_OUTPUT_MUTE},
    {GP100_SETTINGS_LANGUAGE_INDEX, 0},
    {GP100_SETTINGS_LOOPER_POSITION, GP100_LOOPER_POST_EFFECTS},
    {GP100_SETTINGS_MASTER_VOLUME, 50},
    {GP100_SETTINGS_INPUT_LEVEL_DB, 0},
    {GP100_SETTINGS_USB_MONITOR_LEVEL_DB, 0},
    {GP100_SETTINGS_USB_RECORD_LEVEL_DB, 0},
    {GP100_SETTINGS_DATA_REVISION,
     (int16_t)GP100_SETTINGS_V210_DATA_REVISION},
    {GP100_SETTINGS_TAP_SYNC_PRE, 0},
    /* LOOP + DRUMS menu defaults for a new install (the tap-sync words hold them). */
    {GP100_SETTINGS_DRUM_BPM_FROM_PATCH, 1},     /* Tempo: the patch BPM */
    {GP100_SETTINGS_LOOPER_DRUMS_OUT, 0},        /* DRUM: drums play with the loop */
    {GP100_SETTINGS_DRUM_COUNT_IN, 1},           /* Count-in: 1 bar */
    {GP100_SETTINGS_LOOPER_DUB_AFTER_REC, 0},    /* After rec: Play */
    {GP100_SETTINGS_LOOPER_SYNC, 1},             /* Sync: 1/4 */
    {GP100_SETTINGS_TAP_SYNC_MODULATION, 0},
    {GP100_SETTINGS_TAP_SYNC_DELAY, 0},
    {GP100_SETTINGS_LOOPER_DRUM_BAR, 0},         /* Drum bar: Show */
    {GP100_SETTINGS_NO_CAB_LEFT, 0},
    {GP100_SETTINGS_NO_CAB_RIGHT, 0}
};

static const setting_default_t development_setting_defaults[] = {
    {GP100_SETTINGS_DRUM_VOLUME, 80},
    {GP100_SETTINGS_LOOP_RECORD_VOLUME, 80},
    {GP100_SETTINGS_LOOP_PLAYBACK_VOLUME, 80},
    {GP100_SETTINGS_USB_RECORD_SOURCE_LEFT, 0},
    {GP100_SETTINGS_USB_RECORD_SOURCE_RIGHT, 0}
};

static const setting_default_t factory_setting_defaults[] = {
    {GP100_SETTINGS_DRUM_VOLUME, 50},
    {GP100_SETTINGS_LOOP_RECORD_VOLUME, 99},
    {GP100_SETTINGS_LOOP_PLAYBACK_VOLUME, 99},
    {GP100_SETTINGS_USB_RECORD_SOURCE_LEFT, 1},
    {GP100_SETTINGS_USB_RECORD_SOURCE_RIGHT, 1},
    {GP100_SETTINGS_TEMPO_SOURCE, 1}   /* new installs play one global BPM; upgrades keep their record */
};

bool gp100_make_development_preset(
    gp100_preset_record_t *preset,
    const char *name)
{
    gp100_preset_record_t next;
    gp100_control_target_t target;
    gp100_effect_catalog_t catalog;
    uint16_t positions[GP100_EFFECT_FAMILY_COUNT];
    size_t assignment;
    size_t family;
    size_t target_index;
    size_t range;

    if (preset == NULL || name == NULL) {
        return false;
    }
    memset(&next, 0, sizeof(next));
    for (family = 0u; family < GP100_EFFECT_FAMILY_COUNT; ++family) {
        const gp100_effect_family_t kind = (gp100_effect_family_t)family;
        const int algorithm = gp100_effect_algorithm_index(kind, gp100_effect_default_algorithm_id(kind));
        positions[family] = (uint16_t)family;
        if ((algorithm >= 0 && !gp100_preset_select_algorithm(&next, kind, (size_t)algorithm)) ||
            !gp100_preset_set_effect_enabled(
                &next, kind,
                algorithm >= 0 && (kind == GP100_EFFECT_AMPLIFIER || kind == GP100_EFFECT_CABINET))) {
            return false;
        }
    }
    if (!gp100_preset_set_effect_positions(&next, positions) ||
        !gp100_preset_set_name(&next, name) ||
        !gp100_preset_set_tempo_bpm(&next, 120u) ||
        !gp100_preset_set_level(&next, 50u) ||
        !gp100_preset_set_expression_pedal_target(
            &next, GP100_EXPRESSION_PEDAL_VOLUME) ||
        !gp100_preset_set_volume_pedal_position(
            &next, GP100_VOLUME_PEDAL_POST) ||
        !gp100_preset_set_genre_index(&next, 0u)) {
        return false;
    }
    for (assignment = 0u;
         assignment < GP100_STOMP_FOOTSWITCH_COUNT *
                          GP100_STOMP_ASSIGNMENTS_PER_FOOTSWITCH;
         ++assignment) {
        static const uint16_t assignments[] = {
            GP100_EFFECT_PRE_FX,
            GP100_EFFECT_DISTORTION,
            GP100_EFFECT_AMPLIFIER,
            GP100_EFFECT_MODULATION,
            GP100_EFFECT_DELAY,
            GP100_EFFECT_REVERB
        };

        if (!gp100_preset_set_control_assignment(
                &next,
                assignment / GP100_STOMP_ASSIGNMENTS_PER_FOOTSWITCH,
                assignment % GP100_STOMP_ASSIGNMENTS_PER_FOOTSWITCH,
                assignments[assignment])) {
            return false;
        }
    }
    memset(&target, 0, sizeof(target));
    for (target_index = 0u;
         target_index < GP100_CONTROL_TARGET_COUNT;
         ++target_index) {
        if (!gp100_preset_set_control_target(
                &next, target_index, &target)) {
            return false;
        }
    }
    for (range = 0u; range < GP100_CONTROL_RANGE_COUNT; ++range) {
        if (!gp100_preset_set_control_range(
                &next, (gp100_control_range_t)range,
                0.0f, 99.0f)) {
            return false;
        }
    }
    /* Install schema/cache/tail fields through the same repair path used by
     * recall, then checksum the final semantic record. */
    catalog = gp100_effect_catalog_core();
    (void)gp100_preset_normalize(&next, &catalog);
    gp100_preset_update_crc(&next);
    *preset = next;
    return true;
}

static bool make_settings(
    gp100_settings_record_t *settings,
    const setting_default_t *specific_defaults,
    size_t specific_default_count)
{
    gp100_settings_record_t next;
    size_t index;

    if (settings == NULL) {
        return false;
    }
    memset(&next, 0, sizeof(next));
    for (index = 0u;
         index < sizeof(common_setting_defaults) /
                     sizeof(common_setting_defaults[0]);
         ++index) {
        if (!gp100_settings_set_i16(
                &next, common_setting_defaults[index].field,
                common_setting_defaults[index].value)) {
            return false;
        }
    }
    for (index = 0u; index < specific_default_count; ++index) {
        if (!gp100_settings_set_i16(
                &next, specific_defaults[index].field,
                specific_defaults[index].value)) {
            return false;
        }
    }
    if (!gp100_settings_set_factory_global_eq(&next)) {
        return false;
    }
    gp100_settings_update_crc(&next);
    *settings = next;
    return true;
}

bool gp100_make_factory_settings(
    gp100_settings_record_t *settings)
{
    return make_settings(
        settings, factory_setting_defaults,
        sizeof(factory_setting_defaults) / sizeof(factory_setting_defaults[0]));
}

bool gp100_make_development_settings(
    gp100_settings_record_t *settings)
{
    return make_settings(
        settings, development_setting_defaults,
        sizeof(development_setting_defaults) /
            sizeof(development_setting_defaults[0]));
}

static bool read_looper_settings(
    const gp100_settings_record_t *settings,
    gp100_looper_position_t *position,
    uint8_t *record_level,
    uint8_t *playback_level)
{
    int16_t position_value;
    int16_t record_value;
    int16_t playback_value;

    if (!gp100_settings_get_i16(
            settings, GP100_SETTINGS_LOOPER_POSITION,
            &position_value) ||
        !gp100_settings_get_i16(
            settings, GP100_SETTINGS_LOOP_RECORD_VOLUME,
            &record_value) ||
        !gp100_settings_get_i16(
            settings, GP100_SETTINGS_LOOP_PLAYBACK_VOLUME,
            &playback_value) ||
        (position_value != GP100_LOOPER_POST_EFFECTS &&
         position_value != GP100_LOOPER_PRE_EFFECTS) ||
        record_value < 0 ||
        record_value > (int16_t)GP100_LOOPER_MAX_LEVEL ||
        playback_value < 0 ||
        playback_value > (int16_t)GP100_LOOPER_MAX_LEVEL) {
        return false;
    }
    *position = (gp100_looper_position_t)position_value;
    *record_level = (uint8_t)record_value;
    *playback_level = (uint8_t)playback_value;
    return true;
}

bool gp100_firmware_runtime_init(
    gp100_firmware_runtime_t *runtime,
    uint16_t logical_preset,
    const gp100_preset_record_t *preset,
    const gp100_settings_record_t *settings,
    int32_t *looper_storage,
    size_t looper_storage_samples,
    uint16_t calibration_heel,
    uint16_t calibration_toe)
{
    gp100_firmware_runtime_t next;
    gp100_preset_recall_result_t recall;
    gp100_looper_position_t looper_position;
    uint8_t record_level;
    uint8_t playback_level;
    gp100_volume_pedal_position_t volume_position;

    if (runtime == NULL || preset == NULL || settings == NULL ||
        looper_storage == NULL || looper_storage_samples == 0u ||
        logical_preset >= GP100_TOTAL_LOGICAL_PRESETS ||
        calibration_heel >= calibration_toe ||
        gp100_preset_validate(preset) != GP100_PRESET_VALID ||
        !gp100_settings_validate(settings) ||
        !read_looper_settings(
            settings, &looper_position, &record_level, &playback_level) ||
        !gp100_preset_volume_pedal_position(
            preset, &volume_position)) {
        return false;
    }
    memset(&next, 0, sizeof(next));
    next.preset = *preset;
    next.settings = *settings;
    next.catalog = gp100_effect_catalog_core();
    next.calibration_heel = calibration_heel;
    next.calibration_toe = calibration_toe;
    next.volume_pedal_percent = 100u;
    next.volume_pedal_position = volume_position;
    gp100_effect_runtime_reset(&next.effects);
    gp100_audio_output_level_reset(&next.output);
    if (!gp100_looper_init(
            &next.looper, looper_storage, looper_storage_samples,
            looper_position, record_level, playback_level) ||
        !gp100_rhythm_settings_from_record(
            &next.settings, false, &next.rhythm) ||
        !gp100_ui_runtime_init(
            &next.ui, GP100_UI_MODE_PLAY, logical_preset,
            false, true, &next.preset, &next.settings) ||
        !gp100_preset_runtime_recall(
            logical_preset, &next.catalog, &next.settings, &next.preset, &next.ui,
            &next.chain, &next.effects, &next.output, &recall)) {
        return false;
    }
    gp100_looper_screen_apply_settings(&next.looper, &next.settings);
    *runtime = next;
    (void)gp100_firmware_runtime_sync_tempo(runtime, true, false);   /* Global tempo: the global BPM plays from boot */
    return true;
}

/* Stomping effects on and off, tapping the tempo and the expression pedal's toe switch are playing, not editing:
 * what they change stays in the working copy (SAVE stores it) but is not an "unsaved change". */
static bool is_performance_control(const gp100_event_t *event)
{
    gp100_ui_control_event_t decoded;

    return gp100_decode_ui_control_event(event, &decoded) &&
           (decoded.kind == GP100_UI_CONTROL_EXPRESSION_ACTIVATE ||
            decoded.kind == GP100_UI_CONTROL_FOOTSWITCH_PAIR ||
            (decoded.kind == GP100_UI_CONTROL_BUTTON &&
             decoded.control <= GP100_BUTTON_FOOTSWITCH_PLUS));
}

/* Knob lock. Returns true when the event was used up here (locked, locked/unlocked, or ignored while locked). */
static bool lock_consumes_event(gp100_firmware_runtime_t *runtime, const gp100_event_t *event,
                                gp100_firmware_runtime_result_t *result)
{
    gp100_ui_control_event_t decoded;
    if (runtime->ui.mode != GP100_UI_MODE_PLAY || !gp100_decode_ui_control_event(event, &decoded)) {
        return false;
    }
    const bool encoder = decoded.kind == GP100_UI_CONTROL_ENCODER;
    const bool button = decoded.kind == GP100_UI_CONTROL_BUTTON;
    const bool footswitch = button && decoded.control <= GP100_BUTTON_FOOTSWITCH_PLUS;
    const bool para_button = button && decoded.control == GP100_BUTTON_PARA;
    if (encoder && decoded.control == GP100_ENCODER_PARA) {
        runtime->ui.lock_para_turn_ms = runtime->clock_ms;
    }
    if (para_button && decoded.action == GP100_BUTTON_HOLD &&
        (uint32_t)(runtime->clock_ms - runtime->ui.lock_para_turn_ms) >= GP100_LOCK_TURN_GUARD_MS) {
        /* Start of the lock (or unlock): show the progress screen; the tick completes it. */
        runtime->ui.lock_progress = true;
        runtime->ui.lock_progress_start_ms = runtime->clock_ms;
        runtime->ui.lock_progress_ms = 0u;
        runtime->ui.lock_notice = false;
        runtime->ui.lock_release_pending = true;
        result->live.ui_updates = GP100_UI_UPDATE_REDRAW;
        return true;
    }
    if (para_button && decoded.action == GP100_BUTTON_RELEASE && runtime->ui.lock_release_pending) {
        runtime->ui.lock_release_pending = false;
        if (runtime->ui.lock_progress) {   /* let go too early: nothing changes */
            runtime->ui.lock_progress = false;
            result->live.ui_updates = GP100_UI_UPDATE_REDRAW;
        }
        return true;
    }
    if (para_button && runtime->ui.lock_progress) {
        return true;   /* the held button's auto-repeat */
    }
    if (!runtime->ui.locked || footswitch || !(encoder || button)) {
        return false;
    }
    /* Locked: a knob or button was touched. Tell the player how to unlock. */
    if (!runtime->ui.lock_notice) {
        result->live.ui_updates = GP100_UI_UPDATE_REDRAW;
    }
    runtime->ui.lock_notice = true;
    runtime->ui.lock_notice_ms = runtime->clock_ms;
    return true;
}

bool gp100_firmware_runtime_lock_tick(gp100_firmware_runtime_t *runtime, uint32_t now_ms)
{
    if (runtime == NULL || !runtime->ui.lock_progress) {
        return false;
    }
    const uint32_t elapsed = (uint32_t)(now_ms - runtime->ui.lock_progress_start_ms);
    if (elapsed >= GP100_LOCK_HOLD_MS) {
        runtime->ui.locked = !runtime->ui.locked;
        runtime->ui.lock_notice = false;
        runtime->ui.lock_progress = false;
        return true;
    }
    if (elapsed - runtime->ui.lock_progress_ms >= GP100_LOCK_REDRAW_MS) {
        runtime->ui.lock_progress_ms = elapsed;
        return true;
    }
    return false;
}

static uint16_t global_bpm_setting(const gp100_settings_record_t *settings)
{
    int16_t value = 0;
    if (!gp100_settings_get_i16(settings, GP100_SETTINGS_GLOBAL_BPM, &value) || value < 40 || value > 250) {
        return 0u;
    }
    return (uint16_t)value;
}

static bool set_working_tempo(gp100_firmware_runtime_t *runtime, uint16_t bpm)
{
    if (!gp100_preset_set_tempo_bpm(&runtime->preset, bpm)) {
        return false;
    }
    gp100_preset_update_crc(&runtime->preset);
    (void)gp100_looper_set_tempo(&runtime->looper, runtime->looper.sample_rate_hz, bpm);
    return true;
}

bool gp100_firmware_runtime_sync_tempo(gp100_firmware_runtime_t *runtime, bool preset_loaded,
                                       bool was_modified)
{
    int16_t source = 0;
    bool settings_changed = false;

    if (runtime == NULL) {
        return false;
    }
    (void)gp100_settings_get_i16(&runtime->settings, GP100_SETTINGS_TEMPO_SOURCE, &source);
    const uint16_t current = gp100_preset_tempo_bpm(&runtime->preset);
    if (source != 1) {
        if (runtime->tempo_overlay) {              /* back to Patch: the patch's own tempo returns */
            runtime->tempo_overlay = false;
            if (runtime->patch_tempo >= 40u && runtime->patch_tempo != current) {
                (void)set_working_tempo(runtime, runtime->patch_tempo);
            }
        }
        return false;
    }
    uint16_t global = global_bpm_setting(&runtime->settings);
    if (!runtime->tempo_overlay || preset_loaded) {
        /* Just switched to Global, or a new patch arrived: its own tempo is remembered, the global BPM plays. */
        runtime->patch_tempo = current;
        runtime->tempo_overlay = true;
        if (global == 0u) {                        /* first time ever: start from this patch's tempo */
            global = current;
            settings_changed = true;
        }
        if (current != global) {
            (void)set_working_tempo(runtime, global);
        }
        runtime->tempo_synced = global;
    } else if (global != runtime->tempo_synced && global != 0u) {
        /* The global BPM was edited in the Global menu: the working preset follows. */
        runtime->tempo_synced = global;
        if (current != global) {
            (void)set_working_tempo(runtime, global);
        }
    } else if (current != global) {
        /* The player (or the Editor, or MIDI) changed the tempo: that is the new global BPM, not an edit of the patch. */
        global = current;
        runtime->tempo_synced = global;
        settings_changed = true;
        runtime->preset_modified = was_modified;
    }
    if (settings_changed) {
        (void)gp100_settings_set_i16(&runtime->settings, GP100_SETTINGS_GLOBAL_BPM, (int16_t)global);
        gp100_settings_update_crc(&runtime->settings);
        runtime->settings_dirty = true;
    }
    return settings_changed;
}

void gp100_firmware_runtime_restore_patch_tempo(const gp100_firmware_runtime_t *runtime,
                                                gp100_preset_record_t *record)
{
    if (runtime->tempo_overlay && runtime->patch_tempo >= 40u &&
        gp100_preset_set_tempo_bpm(record, runtime->patch_tempo)) {
        gp100_preset_update_crc(record);
    }
}

bool gp100_firmware_runtime_handle_event(
    gp100_firmware_runtime_t *runtime,
    const gp100_event_t *event,
    gp100_preset_loader_t loader,
    void *loader_context,
    gp100_firmware_runtime_result_t *result)
{
    gp100_firmware_runtime_result_t next_result;
    bool was_preset_modified;
    bool was_settings_dirty;

    if (runtime == NULL || event == NULL || loader == NULL ||
        result == NULL) {
        return false;
    }
    memset(&next_result, 0, sizeof(next_result));
    if (lock_consumes_event(runtime, event, &next_result)) {
        *result = next_result;
        return true;
    }
    /* Unsaved-changes warning (Play and Looper, PARA only; the footswitches never warn so a
     * preset change on stage is always instant). First PARA turn with unsaved edits shows the
     * warning, the next one goes on and discards them. Turns within the guard time of the warning
     * are part of the same spin and are swallowed. Any other input dismisses the warning. */
    const bool warning_was_shown = runtime->ui.unsaved_warning;
    {
        gp100_ui_control_event_t decoded;
        if (gp100_decode_ui_control_event(event, &decoded) &&
            gp100_ui_control_dismisses_warning(&decoded)) {
            const bool para_turn = decoded.kind == GP100_UI_CONTROL_ENCODER &&
                                   decoded.control == GP100_ENCODER_PARA;
            int16_t warning_off = 0;
            (void)gp100_settings_get_i16(&runtime->settings, GP100_SETTINGS_UNSAVED_WARNING_OFF,
                                         &warning_off);
            /* In the Looper's menu PARA moves the row, not the preset. */
            const bool para_changes_preset = runtime->ui.mode == GP100_UI_MODE_PLAY ||
                (runtime->ui.mode == GP100_UI_MODE_LOOPER && !runtime->ui.loop_drums_menu.open);
            if (para_changes_preset && runtime->preset_modified && para_turn &&
                warning_off != 1) {
                if (!warning_was_shown) {
                    runtime->ui.unsaved_warning = true;
                    runtime->ui.unsaved_warning_ms = runtime->clock_ms;
                    next_result.live.ui_updates = GP100_UI_UPDATE_REDRAW;
                    *result = next_result;
                    return true;
                }
                if ((uint32_t)(runtime->clock_ms - runtime->ui.unsaved_warning_ms) <
                    GP100_UNSAVED_WARNING_GUARD_MS) {
                    *result = next_result;
                    return true;
                }
            }
            runtime->ui.unsaved_warning = false;
        }
    }
    was_preset_modified = runtime->preset_modified;
    was_settings_dirty = runtime->settings_dirty;
    const bool was_phones = gp100_settings_phones_active(&runtime->settings);
    /* Remember whether the preset was modified before a picker/removal starts, so that cancelling
     * or undoing it can bring the "modified" marker back to that state. */
    if (runtime->ui.patch_editor.picker == GP100_PATCH_PICK_NONE &&
        !runtime->ui.patch_editor.undo_available) {
        runtime->ui.patch_editor.modified_snapshot = runtime->preset_modified;
    }
    if (!gp100_ui_live_handle_event_and_recall(
            &runtime->ui, &runtime->preset, &runtime->settings,
            &runtime->looper, &runtime->chain, &runtime->effects,
            &runtime->output, &runtime->rhythm,
            runtime->calibration_heel, runtime->calibration_toe,
            event, loader, loader_context, &runtime->catalog,
            &next_result.live)) {
        return false;
    }
    if (next_result.live.expression.apply.volume_changed &&
        !gp100_firmware_runtime_set_volume_pedal(
            runtime, next_result.live.expression.apply.volume_percent,
            next_result.live.expression.apply.volume_position)) {
        return false;
    }
    if ((next_result.live.ui_updates & GP100_UI_UPDATE_PRESET) != 0u &&
        !is_performance_control(event)) {
        runtime->preset_modified = !next_result.live.preset_loaded;
    }
    if (gp100_settings_phones_active(&runtime->settings) != was_phones) {
        runtime->ui.output_notice = runtime->ui.mode == GP100_UI_MODE_PLAY;   /* Global > I/O shows the change itself */
        runtime->ui.output_notice_ms = runtime->clock_ms;
    }
    if (runtime->ui.patch_editor.restore_clean) {
        runtime->ui.patch_editor.restore_clean = false;
        runtime->preset_modified = runtime->ui.patch_editor.modified_snapshot;
    }
    if (next_result.live.preset_loaded) {
        runtime->preset_modified = false;
        if (!gp100_settings_set_i16(
                &runtime->settings, GP100_SETTINGS_CURRENT_PRESET,
                (int16_t)runtime->ui.logical_preset)) {
            return false;
        }
        runtime->settings_dirty = true;
    }
    if ((next_result.live.ui_updates & GP100_UI_UPDATE_PRESET) != 0u &&
        !gp100_preset_volume_pedal_position(
            &runtime->preset, &runtime->volume_pedal_position)) {
        return false;
    }
    if ((next_result.live.ui_updates & GP100_UI_UPDATE_SETTINGS) != 0u) {
        runtime->settings_dirty = true;
    }
    if (gp100_firmware_runtime_sync_tempo(runtime, next_result.live.preset_loaded, was_preset_modified)) {
        next_result.live.ui_updates |= GP100_UI_UPDATE_SETTINGS | GP100_UI_UPDATE_REDRAW;
    }
    if (warning_was_shown && !runtime->ui.unsaved_warning) {
        next_result.live.ui_updates |= GP100_UI_UPDATE_REDRAW;   /* take the warning off the screen */
    }
    next_result.settings_changed =
        next_result.live.preset_loaded ||
        (next_result.live.ui_updates & GP100_UI_UPDATE_SETTINGS) != 0u;
    next_result.preset_became_modified =
        !was_preset_modified && runtime->preset_modified;
    next_result.settings_became_dirty =
        !was_settings_dirty && runtime->settings_dirty;
    *result = next_result;
    return true;
}

bool gp100_firmware_runtime_set_volume_pedal(
    gp100_firmware_runtime_t *runtime,
    float percent,
    gp100_volume_pedal_position_t position)
{
    if (runtime == NULL || percent < 0.0f || percent > 100.0f ||
        percent != percent ||
        (position != GP100_VOLUME_PEDAL_PRE &&
         position != GP100_VOLUME_PEDAL_POST)) {
        return false;
    }
    runtime->volume_pedal_percent = (uint8_t)percent;
    runtime->volume_pedal_position = position;
    return true;
}

void gp100_firmware_runtime_mark_preset_saved(
    gp100_firmware_runtime_t *runtime,
    uint32_t flash_address,
    const gp100_preset_record_t *saved_preset)
{
    uint32_t active_address;

    if (runtime != NULL && saved_preset != NULL &&
        gp100_preset_flash_address(runtime->ui.logical_preset, &active_address) &&
        active_address == flash_address) {
        runtime->preset = *saved_preset;
        runtime->preset_modified = false;
        if (runtime->tempo_overlay) {              /* the saved record has the patch's own tempo: global BPM stays on top */
            runtime->patch_tempo = gp100_preset_tempo_bpm(saved_preset);
            const uint16_t global = global_bpm_setting(&runtime->settings);
            if (global >= 40u && global != runtime->patch_tempo) {
                (void)gp100_preset_set_tempo_bpm(&runtime->preset, global);
                gp100_preset_update_crc(&runtime->preset);
            }
        }
    }
}

/* The same effects with the same knobs, whatever is left over in the record's unused places. A knob that counts in tenths comes
 * back as 0.6000001: that is the same. */
static bool same_chain(const gp100_preset_record_t *a, const gp100_preset_record_t *b)
{
    const size_t count = gp100_patch_count(a);

    if (count != gp100_patch_count(b)) {
        return false;
    }
    for (size_t i = 0u; i < count; ++i) {
        gp100_patch_block_t x, y;
        if (!gp100_patch_block_at(a, i, &x) || !gp100_patch_block_at(b, i, &y) || x.id != y.id ||
            x.family != y.family || x.algorithm != y.algorithm || x.enabled != y.enabled ||
            x.footswitches != y.footswitches) {
            return false;
        }
        for (size_t k = 0u; k < GP100_PARAMETERS_PER_FAMILY; ++k) {
            const float difference = x.parameters[k] - y.parameters[k];
            if (!(difference > -0.001f && difference < 0.001f)) {
                return false;
            }
        }
    }
    return true;
}

static bool same_bytes(const gp100_preset_record_t *a, const gp100_preset_record_t *b, size_t from, size_t to)
{
    return memcmp(&a->bytes[from], &b->bytes[from], to - from) == 0;
}

bool gp100_firmware_runtime_settle(gp100_firmware_runtime_t *runtime, gp100_clean_preset_t *clean)
{
    if (runtime == NULL || clean == NULL) {
        return false;
    }
    const gp100_preset_record_t *now = &runtime->preset;
    const uint16_t tempo = runtime->tempo_overlay ? runtime->patch_tempo : gp100_preset_tempo_bpm(now);
    if (!runtime->preset_modified) {
        clean->record = *now;
        clean->logical_preset = runtime->ui.logical_preset;
        clean->tempo = tempo;
        clean->known = true;
        return false;
    }
    if (!clean->known || clean->logical_preset != runtime->ui.logical_preset || clean->tempo != tempo ||
        !gp100_patch_is_native(now) || !gp100_patch_is_native(&clean->record) ||
        !same_bytes(now, &clean->record, 0u, GP100_PATCH_CHAIN_BEGIN) ||
        !same_bytes(now, &clean->record, GP100_PATCH_CHAIN_END, GP100_PRESET_TEMPO_OFFSET) ||
        !same_bytes(now, &clean->record, GP100_PRESET_TEMPO_OFFSET + 2u, GP100_PRESET_CRC_OFFSET) ||
        !same_chain(now, &clean->record)) {
        return false;
    }
    runtime->preset_modified = false;
    return true;
}

void gp100_firmware_runtime_mark_settings_saved(
    gp100_firmware_runtime_t *runtime)
{
    if (runtime != NULL) {
        runtime->settings_dirty = false;
    }
}
