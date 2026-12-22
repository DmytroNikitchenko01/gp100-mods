#include "firmware_renderer.h"
#include "audio/engine/audio_output.h"

#include "ui/render/mode_chip.h"
#include "ui/screens/guide_screen.h"

#include "ui_palette.h"
#include "gp100_version.h"

#include <string.h>

static const char *text_or(const char *text, const char *fallback)
{
    return text != NULL ? text : fallback;
}

bool gp100_firmware_renderer_init(
    gp100_firmware_renderer_t *renderer,
    const gp100_bitmap_font_t *font)
{
    return gp100_firmware_renderer_init_with_fonts(
        renderer, font, font, font);
}

/* GP100_UI_ASSET_REPLACEMENT: bind the heading, text and compact font roles. */
bool gp100_firmware_renderer_init_with_fonts(
    gp100_firmware_renderer_t *renderer,
    const gp100_bitmap_font_t *large_font,
    const gp100_bitmap_font_t *regular_font,
    const gp100_bitmap_font_t *small_font)
{
    if (renderer == NULL || large_font == NULL || regular_font == NULL ||
        small_font == NULL) {
        return false;
    }
    memset(renderer, 0, sizeof(*renderer));
    if (!gp100_play_screen_default_theme(
            &renderer->play, large_font, regular_font, small_font) ||
        !gp100_tuner_screen_default_theme(
            &renderer->tuner, regular_font, large_font) ||
        !gp100_drum_screen_default_theme(
            &renderer->drum, regular_font, small_font) ||
        !gp100_looper_screen_default_theme(
            &renderer->looper, regular_font, small_font) ||
        !gp100_edit_screen_default_theme(
            &renderer->edit, large_font, regular_font, small_font) ||
        !gp100_global_screen_default_theme(
            &renderer->global, large_font, regular_font, small_font) ||
        !gp100_expression_settings_default_theme(
            &renderer->expression, regular_font, small_font) ||
        !gp100_language_screen_default_theme(
            &renderer->language, regular_font, small_font) ||
        !gp100_factory_reset_default_theme(
            &renderer->factory_reset, regular_font, small_font) ||
        !gp100_save_screen_default_theme(
            &renderer->save, large_font, regular_font, small_font)) {
        return false;
    }
    renderer->hardware_test.regular_font = regular_font;
    renderer->hardware_test.small_font = small_font;
    renderer->hardware_test.foreground_rgb565 = GP100_UI_FOREGROUND;
    renderer->hardware_test.background_rgb565 = GP100_UI_BACKGROUND;
    renderer->hardware_test.accent_rgb565 = GP100_UI_SUCCESS;
    return true;
}

/* Prioritize missing guitar, then cabinet bypass, split routing and gain. */
static const char *io_warning(const gp100_settings_record_t *settings)
{
    int16_t left, right, cab_l, cab_r, gain;
    if (!gp100_settings_get_i16(settings, GP100_SETTINGS_OUTPUT_LEFT, &left) ||
        !gp100_settings_get_i16(settings, GP100_SETTINGS_OUTPUT_RIGHT, &right) ||
        !gp100_settings_get_i16(settings, GP100_SETTINGS_NO_CAB_LEFT, &cab_l) ||
        !gp100_settings_get_i16(settings, GP100_SETTINGS_NO_CAB_RIGHT, &cab_r) ||
        !gp100_settings_get_i16(settings, GP100_SETTINGS_INPUT_LEVEL_DB, &gain)) return NULL;
    if (left == GP100_OUTPUT_DRUMS && right == GP100_OUTPUT_DRUMS) return "L+R drums only";
    if (left == GP100_OUTPUT_DRUMS) return "L drums only";
    if (right == GP100_OUTPUT_DRUMS) return "R drums only";
    if (cab_l && cab_r) return "Cab L+R off";
    if (cab_l || cab_r) return cab_l ? "Cab L off" : "Cab R off";
    if (left == GP100_OUTPUT_CHAIN && right == GP100_OUTPUT_CHAIN) return "L+R FX only";
    if (left == GP100_OUTPUT_CHAIN) return "L FX only";
    if (right == GP100_OUTPUT_CHAIN) return "R FX only";
    return gain ? "Input gain changed" : NULL;
}

static bool render_play(
    const gp100_firmware_renderer_t *renderer,
    gp100_display_canvas_t *canvas,
    const gp100_firmware_runtime_t *runtime)
{
    gp100_play_screen_snapshot_t snapshot;

    const bool built = gp100_play_screen_snapshot_from_records(
               &snapshot, runtime->ui.logical_preset,
               &runtime->preset, &runtime->settings,
               runtime->preset_modified, runtime->ui.drum_enabled);
    snapshot.io_warning = io_warning(&runtime->settings);
    snapshot.save_notice = runtime->ui.save.notice;
    snapshot.save_failed = runtime->ui.save.failed;
    snapshot.save_destination = runtime->ui.save.destination;
    snapshot.unsaved_warning = runtime->ui.unsaved_warning && runtime->preset_modified;
    snapshot.usb_shed = runtime->ui.usb_shed;
    snapshot.usb_notice = runtime->ui.usb_notice && runtime->ui.usb_shed != 0u && !runtime->ui.lock_notice;
    snapshot.output_notice = runtime->ui.output_notice;
    snapshot.locked = runtime->ui.locked;
    snapshot.lock_notice = runtime->ui.locked && runtime->ui.lock_notice;
    snapshot.tap_mode = runtime->ui.tap_tempo_enabled;
    snapshot.tap_flash = runtime->ui.tap_tempo_enabled && runtime->ui.tap_flash;
    snapshot.lock_progress = runtime->ui.lock_progress;
    snapshot.lock_progress_percent = (uint8_t)(runtime->ui.lock_progress_ms >= GP100_LOCK_HOLD_MS
                                                   ? 100u
                                                   : runtime->ui.lock_progress_ms * 100u / GP100_LOCK_HOLD_MS);
    if (!built || !gp100_play_screen_render(canvas, &snapshot, &renderer->play)) return false;
    return !snapshot.io_warning || snapshot.lock_progress ||
           gp100_mode_chip_draw(canvas, renderer->global.small_font, "I/O", GP100_UI_ACCENT,
                                GP100_UI_PANEL, 107, 1);
}

static bool render_drum(
    const gp100_firmware_renderer_t *renderer,
    gp100_display_canvas_t *canvas,
    const gp100_firmware_runtime_t *runtime)
{
    gp100_drum_screen_snapshot_t snapshot;

    if (!gp100_drum_screen_snapshot_from_settings(
            &snapshot, &runtime->settings, runtime->ui.drum_enabled)) {
        return false;
    }
    /* What the drums actually do (the audio callback reports it through the looper). */
    snapshot.shown_tempo = runtime->looper.drum_tempo != 0u
                               ? runtime->looper.drum_tempo
                               : gp100_preset_tempo_bpm(&runtime->preset);
    snapshot.tempo_global = runtime->tempo_overlay;
    snapshot.count_in_beat = runtime->looper.count_in_wait ? 0u : runtime->looper.count_in_beat;
    snapshot.waiting = runtime->looper.drum_waiting;
    gp100_loop_drums_menu_view_from_settings(&snapshot.menu, &runtime->ui.loop_drums_menu,
                                             &runtime->settings,
                                             gp100_preset_tempo_bpm(&runtime->preset),
                                             gp100_looper_drums_in(&runtime->settings));
    return gp100_drum_screen_render(canvas, &snapshot, &renderer->drum);
}

static bool render_looper(
    const gp100_firmware_renderer_t *renderer,
    gp100_display_canvas_t *canvas,
    const gp100_firmware_runtime_t *runtime)
{
    char preset_name[GP100_PRESET_NAME_SIZE + 1u];
    gp100_looper_screen_snapshot_t snapshot = {
        .engine = &runtime->looper,
        .preset_name = preset_name,
        .logical_preset_index = runtime->ui.logical_preset,
        .clear_feedback = runtime->ui.looper_clear_feedback,
    };

    int16_t value = 0;
    const uint16_t patch_bpm = gp100_preset_tempo_bpm(&runtime->preset);

    snapshot.drum_bar = gp100_settings_get_i16(&runtime->settings,
                                               GP100_SETTINGS_LOOPER_DRUM_BAR, &value) &&
                                value >= 0 && value <= 2
                            ? (uint8_t)value : 0u;
    snapshot.tempo_global = runtime->tempo_overlay;
    snapshot.drums_on = runtime->ui.drum_enabled;
    snapshot.drums_in = gp100_looper_drums_in(&runtime->settings);
    snapshot.tempo_from_patch = gp100_settings_get_i16(&runtime->settings,
                                                       GP100_SETTINGS_DRUM_BPM_FROM_PATCH, &value) &&
                                (value == 1 || runtime->tempo_overlay);
    /* What the drums play at (the audio callback reports it, also while they are off). */
    snapshot.tempo_bpm = runtime->looper.drum_tempo != 0u ? runtime->looper.drum_tempo
                         : snapshot.tempo_from_patch ? patch_bpm
                         : gp100_settings_get_i16(&runtime->settings, GP100_SETTINGS_DRUM_TEMPO, &value) &&
                                   value > 0 ? (uint16_t)value : 0u;
    gp100_loop_drums_menu_view_from_settings(&snapshot.menu, &runtime->ui.loop_drums_menu,
                                             &runtime->settings, patch_bpm,
                                             gp100_looper_drums_in(&runtime->settings));
    gp100_preset_name(&runtime->preset, preset_name);
    return gp100_looper_screen_render(
        canvas, &snapshot, &renderer->looper);
}

static bool render_edit(
    const gp100_firmware_renderer_t *renderer,
    gp100_display_canvas_t *canvas,
    const gp100_firmware_runtime_t *runtime)
{
    gp100_edit_screen_snapshot_t snapshot;
    int16_t mode;

    return gp100_settings_get_i16(
               &runtime->settings,
               GP100_SETTINGS_FOOTSWITCH_MODE, &mode) &&
           (mode == GP100_FOOTSWITCH_MODE_PATCH ||
            mode == GP100_FOOTSWITCH_MODE_STOMP) &&
           gp100_edit_screen_snapshot_from_preset(
               &snapshot, runtime->ui.logical_preset,
               &runtime->preset, (gp100_footswitch_mode_t)mode,
               runtime->ui.edit.selected_position,
               runtime->ui.edit.page_index,
               runtime->ui.edit.manage_signal_chain,
               runtime->preset_modified) &&
           gp100_edit_screen_render(
               canvas, &snapshot, &renderer->edit);
}

static bool render_global(
    const gp100_firmware_renderer_t *renderer,
    gp100_display_canvas_t *canvas,
    const gp100_firmware_runtime_t *runtime,
    const gp100_firmware_render_context_t *context)
{
    const gp100_global_controller_t *global = &runtime->ui.global;

    switch (global->view) {
    case GP100_GLOBAL_VIEW_MENU: {
        gp100_global_screen_snapshot_t snapshot;
        const char *version = context == NULL ? NULL : context->firmware_version;

        return gp100_global_controller_snapshot(
                   global, &snapshot, &runtime->settings, version) &&
               gp100_global_screen_render(
                   canvas, &snapshot, &renderer->global);
    }
    case GP100_GLOBAL_VIEW_GUIDE:
        return gp100_guide_screen_render(
            canvas, renderer->global.large_font, renderer->global.regular_font,
            renderer->global.small_font, global->guide_page);
    case GP100_GLOBAL_VIEW_EXPRESSION: {
        gp100_expression_settings_snapshot_t snapshot;

        return gp100_expression_settings_snapshot_from_preset(
                   &snapshot, &runtime->preset,
                   global->expression_item) &&
               gp100_expression_settings_render(
                   canvas, &snapshot, &renderer->expression);
    }
    case GP100_GLOBAL_VIEW_LANGUAGE: {
        gp100_language_screen_state_t language = global->language;

        if (language.catalog.count == 0u) {
            gp100_language_catalog_t catalog;
            int16_t current;

            if (!gp100_settings_get_i16(
                    &runtime->settings,
                    GP100_SETTINGS_LANGUAGE_INDEX, &current) ||
                current < 0 || current > UINT8_MAX) {
                current = 0;
            }
            gp100_language_catalog_from_mask(0u, &catalog);
            if (!gp100_language_screen_init(
                    &language, &catalog, (uint8_t)current)) {
                return false;
            }
        }
        return gp100_language_screen_render(
            canvas, &language, &renderer->language);
    }
    case GP100_GLOBAL_VIEW_FACTORY_RESET:
        return gp100_factory_reset_render(
            canvas, &global->factory_reset, &renderer->factory_reset);
    case GP100_GLOBAL_VIEW_EXPRESSION_CALIBRATION:
        return gp100_expression_calibration_render(
            canvas, &global->expression_calibration,
            &renderer->expression);
    case GP100_GLOBAL_VIEW_PRESET_REORDER:
        return gp100_preset_reorder_render(canvas, &global->reorder,
            context == NULL ? NULL : context->load_preset_name,
            renderer->global.regular_font);
    default:
        return false;
    }
}

static bool render_hardware_test(
    const gp100_firmware_renderer_t *renderer,
    gp100_display_canvas_t *canvas,
    const gp100_firmware_runtime_t *runtime,
    const gp100_firmware_render_context_t *context)
{
    gp100_hardware_test_snapshot_t snapshot = {
        context == NULL ? "GP-100" :
            text_or(context->hardware_info, "GP-100"),
        context == NULL ? "development" :
            text_or(context->hardware_variant, "development"),
        context == NULL ? GP100_FIRMWARE_VERSION :
            text_or(context->firmware_version, GP100_FIRMWARE_VERSION),
        context == NULL ? 0 : context->tuner_value,
        context == NULL ? 0 : context->pedal_value,
        context == NULL ? 0u : context->encoder_id,
        &runtime->ui.hardware_test,
    };

    return gp100_hardware_test_render(
        canvas, &snapshot, &renderer->hardware_test);
}

static bool render_screen(
    const gp100_firmware_renderer_t *renderer,
    gp100_display_canvas_t *canvas,
    const gp100_firmware_runtime_t *runtime,
    const gp100_firmware_render_context_t *context)
{
    if (renderer == NULL || canvas == NULL || runtime == NULL) {
        return false;
    }
    switch (runtime->ui.mode) {
    case GP100_UI_MODE_PLAY:
        return render_play(renderer, canvas, runtime);
    case GP100_UI_MODE_TUNER:
        return gp100_tuner_screen_render(
            canvas, &runtime->ui.tuner, &renderer->tuner);
    case GP100_UI_MODE_DRUM:
        return render_drum(renderer, canvas, runtime);
    case GP100_UI_MODE_LOOPER:
        return render_looper(renderer, canvas, runtime);
    case GP100_UI_MODE_CONSTRUCT:
    case GP100_UI_MODE_EDIT:
        return gp100_patch_is_native(&runtime->preset)
            ? gp100_patch_editor_render(&runtime->ui.patch_editor, runtime->ui.mode,
                                        &runtime->preset, runtime->ui.logical_preset,
                                        runtime->preset_modified, canvas, &renderer->edit)
            : render_edit(renderer, canvas, runtime);
    case GP100_UI_MODE_GLOBAL:
        return render_global(renderer, canvas, runtime, context);
    case GP100_UI_MODE_SAVE:
        return gp100_save_screen_render(
            canvas, &runtime->ui.save,
            context == NULL ? "" :
                text_or(context->save_destination_name, ""),
            &renderer->save);
    case GP100_UI_MODE_HARDWARE_TEST:
        return render_hardware_test(renderer, canvas, runtime, context);
    default:
        return false;
    }
}

bool gp100_firmware_renderer_render(
    const gp100_firmware_renderer_t *renderer,
    gp100_display_canvas_t *canvas,
    const gp100_firmware_runtime_t *runtime,
    const gp100_firmware_render_context_t *context)
{
    if (!render_screen(renderer, canvas, runtime, context)) {
        return false;
    }
    /* The editor draws its own chip (it also names the picker and menu states). */
    if (runtime->ui.mode == GP100_UI_MODE_EDIT || runtime->ui.mode == GP100_UI_MODE_CONSTRUCT) {
        if (io_warning(&runtime->settings) != NULL &&
            !gp100_mode_chip_draw(canvas, renderer->global.small_font, "I/O", GP100_UI_ACCENT,
                                  GP100_UI_BACKGROUND, 96, 14)) return false;
        /* Blocks switched off because USB audio streams: the same red tag as on Play, under the chip. */
        if (runtime->ui.usb_shed != 0u) {
            char tag[8] = "USB -";
            tag[5] = (char)('0' + (runtime->ui.usb_shed > 9u ? 9u : runtime->ui.usb_shed));
            tag[6] = '\0';
            const gp100_text_style_t style = {GP100_UI_DANGER, renderer->global.background_rgb565, GP100_TEXT_ALIGN_LEFT, true};
            return gp100_display_draw_text(canvas, renderer->global.small_font, 120, 13, tag, &style);
        }
        return true;
    }
    const bool loop_drums = (runtime->ui.mode == GP100_UI_MODE_DRUM ||
                             runtime->ui.mode == GP100_UI_MODE_LOOPER) &&
                            runtime->ui.loop_drums_menu.open;
    const char *label = loop_drums ? "LOOP + DRUMS"
                        : runtime->ui.mode == GP100_UI_MODE_TUNER && runtime->ui.tuner.menu_open
                            ? "TUNER MENU" : gp100_mode_chip_label(runtime->ui.mode);
    return label == NULL ||
           gp100_mode_chip_draw(canvas, renderer->global.small_font, label,
                                gp100_mode_chip_color(runtime->ui.mode),
                                renderer->global.background_rgb565, 158, 1);
}
