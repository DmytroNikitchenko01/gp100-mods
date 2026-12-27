#include "ui/screens/tuner_screen.h"
#include "ui/ui_palette.h"

#include <string.h>

static const gp100_bitmap_font_t empty_font = {
    NULL,
    0u,
    8u,
    5u,
};

#define PIXEL(x, y) pixels[(y) * GP100_UI_LOGICAL_WIDTH + (x)]

static gp100_tuner_screen_event_result_t send(gp100_tuner_model_t *model,
                                              gp100_settings_record_t *settings,
                                              uint32_t code,
                                              gp100_ui_mode_t *next_mode)
{
    gp100_event_t event = {0u, code};

    *next_mode = GP100_UI_MODE_TUNER;
    return gp100_tuner_screen_handle_event(model, settings, &event, next_mode);
}

static uint32_t release(gp100_button_id_t button)
{
    return gp100_button_event_code(button, GP100_BUTTON_RELEASE);
}

int main(void)
{
    uint16_t pixels[GP100_UI_LOGICAL_WIDTH *
                    GP100_UI_LOGICAL_HEIGHT];
    gp100_display_canvas_t canvas;
    gp100_tuner_model_t model;
    gp100_tuner_screen_theme_t theme;
    gp100_settings_record_t settings;
    gp100_ui_mode_t next_mode = GP100_UI_MODE_TUNER;
    gp100_event_t event = {0u, 0u};
    int16_t word;

    memset(pixels, 0xa5, sizeof(pixels));
    memset(&settings, 0, sizeof(settings));
    gp100_tuner_reset(&model);
    if (!gp100_display_canvas_init(
            &canvas, pixels, GP100_UI_LOGICAL_WIDTH,
            GP100_UI_LOGICAL_HEIGHT, GP100_UI_LOGICAL_WIDTH) ||
        !gp100_tuner_screen_default_theme(
            &theme, &empty_font, NULL)) {
        return 1;
    }

    /* Chromatic, no signal: no needle, green zone drawn. */
    if (!gp100_tuner_screen_render(&canvas, &model, &theme) ||
        PIXEL(0, 0) != theme.background_rgb565 ||
        PIXEL(77, 88) != GP100_UI_RGB565(34, 70, 48) ||
        PIXEL(80, 88) != theme.in_tune_rgb565 ||
        PIXEL(2, 110) != theme.background_rgb565) {
        return 2;
    }

    /* -20 cents: red needle left of centre (x = 80 - 28), right arrow dark. */
    model.reading.valid = true;
    model.reading.stable_note_index = 53u;
    model.reading.target_note_index = 53u;
    model.reading.target_cents = -20.0f;
    if (!gp100_tuner_screen_render(&canvas, &model, &theme) ||
        PIXEL(52, 91) != theme.far_marker_rgb565 ||
        PIXEL(42, 36) != theme.far_marker_rgb565 ||
        PIXEL(118, 36) != theme.control_background_rgb565) {
        return 3;
    }
    /* +2 cents: in tune, green needle near the centre and both arrows green. */
    model.reading.target_cents = 2.0f;
    if (!gp100_tuner_screen_render(&canvas, &model, &theme) ||
        PIXEL(83, 91) != theme.in_tune_rgb565 ||
        PIXEL(42, 36) != theme.in_tune_rgb565 ||
        PIXEL(118, 36) != theme.in_tune_rgb565) {
        return 4;
    }
    /* Far past +50: needle pinned at the right end. */
    model.reading.target_cents = 200.0f;
    if (!gp100_tuner_screen_render(&canvas, &model, &theme) ||
        PIXEL(153, 91) != theme.far_marker_rgb565) {
        return 5;
    }

    model.reference_hz = 434u;
    if (gp100_tuner_screen_render(&canvas, &model, &theme) ||
        gp100_tuner_screen_default_theme(NULL, &empty_font, NULL)) {
        return 6;
    }
    model.reference_hz = 440u;
    if (gp100_display_bgr888_to_rgb565(0xffffffu) != 0xffffu ||
        gp100_display_bgr888_to_rgb565(0x00ff00u) != 0x07e0u ||
        gp100_display_bgr888_to_rgb565(0x0000ffu) != 0xf800u ||
        gp100_display_bgr888_to_rgb565(0xff0000u) != 0x001fu) {
        return 7;
    }

    /* Settings word: output mode low byte, tuning high byte. */
    if (!gp100_settings_set_i16(
            &settings, GP100_SETTINGS_TUNER_MODE,
            (int16_t)(GP100_TUNER_OUTPUT_THRU | (3 << 8))) ||
        !gp100_settings_set_i16(
            &settings, GP100_SETTINGS_TUNER_REFERENCE_HZ, 442) ||
        !gp100_tuner_screen_load_settings(&model, &settings) ||
        model.output_mode != GP100_TUNER_OUTPUT_THRU ||
        model.reference_hz != 442u || model.tuning != 3u ||
        !gp100_tuner_screen_adjust(
            &model, &settings, GP100_TUNER_SCREEN_OUTPUT_MODE, true) ||
        model.output_mode != GP100_TUNER_OUTPUT_BYPASS ||
        !gp100_settings_get_i16(&settings, GP100_SETTINGS_TUNER_MODE, &word) ||
        word != (int16_t)(GP100_TUNER_OUTPUT_BYPASS | (3 << 8)) ||
        !gp100_tuner_screen_adjust(
            &model, &settings, GP100_TUNER_SCREEN_REFERENCE_HZ,
            false) ||
        model.reference_hz != 441u ||
        !gp100_settings_validate(&settings)) {
        return 8;
    }
    if (!gp100_settings_set_i16(&settings, GP100_SETTINGS_TUNER_MODE, (int16_t)(40 << 8)) ||
        gp100_tuner_screen_load_settings(&model, &settings) ||
        gp100_tuner_screen_load_settings(NULL, &settings) ||
        gp100_tuner_screen_adjust(
            NULL, &settings, GP100_TUNER_SCREEN_OUTPUT_MODE, true) ||
        gp100_tuner_screen_adjust(
            &model, &settings, (gp100_tuner_screen_control_t)2,
            true)) {
        return 9;
    }

    /* Drop D (tuning 3) with a string row: renders, FS + / FS - pick strings and wrap. */
    if (!gp100_settings_set_i16(&settings, GP100_SETTINGS_TUNER_MODE, (int16_t)(3 << 8)) ||
        !gp100_tuner_screen_load_settings(&model, &settings) ||
        !gp100_tuner_screen_render(&canvas, &model, &theme) ||
        send(&model, &settings, release(GP100_BUTTON_FOOTSWITCH_PLUS), &next_mode) !=
            GP100_TUNER_SCREEN_EVENT_VIEW_CHANGED ||
        !model.string_manual || model.manual_string != 1u ||
        send(&model, &settings, release(GP100_BUTTON_FOOTSWITCH_MINUS), &next_mode) !=
            GP100_TUNER_SCREEN_EVENT_VIEW_CHANGED ||
        send(&model, &settings, release(GP100_BUTTON_FOOTSWITCH_MINUS), &next_mode) !=
            GP100_TUNER_SCREEN_EVENT_VIEW_CHANGED ||
        model.manual_string != 5u || next_mode != GP100_UI_MODE_TUNER ||
        !gp100_tuner_screen_render(&canvas, &model, &theme)) {
        return 10;
    }

    /* EDIT opens the menu; PARA turns to a row, PARA press changes it, EXIT closes. */
    if (send(&model, &settings, release(GP100_BUTTON_EDIT), &next_mode) !=
            GP100_TUNER_SCREEN_EVENT_VIEW_CHANGED ||
        !model.menu_open || !gp100_tuner_screen_render(&canvas, &model, &theme) ||
        PIXEL(4, 17) != GP100_UI_MODE_TUNER_COLOR ||
        send(&model, &settings, release(GP100_BUTTON_PARA), &next_mode) !=
            GP100_TUNER_SCREEN_EVENT_SETTINGS_CHANGED ||
        model.tuning != 4u || model.string_manual ||
        !gp100_settings_get_i16(&settings, GP100_SETTINGS_TUNER_MODE, &word) ||
        word != (int16_t)(4 << 8) ||
        send(&model, &settings, gp100_encoder_event_code(GP100_ENCODER_PARA, true, 1u),
             &next_mode) != GP100_TUNER_SCREEN_EVENT_VIEW_CHANGED ||
        model.menu_row != 1u ||
        send(&model, &settings, release(GP100_BUTTON_PARA), &next_mode) !=
            GP100_TUNER_SCREEN_EVENT_VIEW_CHANGED ||
        !model.string_manual ||
        send(&model, &settings, release(GP100_BUTTON_SAVE), &next_mode) !=
            GP100_TUNER_SCREEN_EVENT_UNHANDLED ||
        next_mode != GP100_UI_MODE_TUNER ||
        send(&model, &settings, release(GP100_BUTTON_EXIT), &next_mode) !=
            GP100_TUNER_SCREEN_EVENT_VIEW_CHANGED ||
        model.menu_open) {
        return 11;
    }
    /* Reference row wraps 445 -> 435. */
    model.menu_open = true;
    model.menu_row = 5u;
    model.reference_hz = 445u;
    if (send(&model, &settings, release(GP100_BUTTON_PARA), &next_mode) !=
            GP100_TUNER_SCREEN_EVENT_SETTINGS_CHANGED ||
        model.reference_hz != 435u) {
        return 12;
    }
    /* Quick knobs in the menu change the selected row both ways and stop at the ends. */
    if (send(&model, &settings, gp100_encoder_event_code(GP100_ENCODER_QUICK_2, true, 1u),
             &next_mode) != GP100_TUNER_SCREEN_EVENT_SETTINGS_CHANGED ||
        model.reference_hz != 436u ||
        send(&model, &settings, gp100_encoder_event_code(GP100_ENCODER_QUICK_1, false, 1u),
             &next_mode) != GP100_TUNER_SCREEN_EVENT_SETTINGS_CHANGED ||
        model.reference_hz != 435u ||
        send(&model, &settings, gp100_encoder_event_code(GP100_ENCODER_QUICK_3, false, 1u),
             &next_mode) != GP100_TUNER_SCREEN_EVENT_UNHANDLED ||
        model.reference_hz != 435u) {
        return 19;
    }
    model.menu_row = 0u;
    if (send(&model, &settings, gp100_encoder_event_code(GP100_ENCODER_QUICK_1, false, 1u),
             &next_mode) != GP100_TUNER_SCREEN_EVENT_SETTINGS_CHANGED ||
        model.tuning != 3u ||
        send(&model, &settings, gp100_encoder_event_code(GP100_ENCODER_QUICK_3, true, 1u),
             &next_mode) != GP100_TUNER_SCREEN_EVENT_SETTINGS_CHANGED ||
        model.tuning != 4u ||
        !gp100_settings_get_i16(&settings, GP100_SETTINGS_TUNER_MODE, &word) ||
        word != (int16_t)(4 << 8)) {
        return 20;
    }
    model.tuning = 0u;
    if (send(&model, &settings, gp100_encoder_event_code(GP100_ENCODER_QUICK_1, false, 1u),
             &next_mode) != GP100_TUNER_SCREEN_EVENT_UNHANDLED ||
        model.tuning != 0u) {
        return 21;
    }
    model.menu_open = false;

    /* Chromatic: a footswitch release goes back to Play as before. */
    if (!gp100_tuner_set_tuning(&model, GP100_TUNER_TUNING_CHROMATIC) ||
        send(&model, &settings, release(GP100_BUTTON_FOOTSWITCH_PLUS), &next_mode) !=
            GP100_TUNER_SCREEN_EVENT_MODE_CHANGED ||
        next_mode != GP100_UI_MODE_PLAY) {
        return 13;
    }

    event.code = gp100_button_event_code(
        GP100_BUTTON_SAVE, GP100_BUTTON_RELEASE);
    if (gp100_tuner_screen_handle_mode_event(&event, &next_mode) !=
            GP100_TUNER_SCREEN_MODE_CHANGED ||
        next_mode != GP100_UI_MODE_PLAY) {
        return 14;
    }
    next_mode = GP100_UI_MODE_TUNER;
    event.code = gp100_button_event_code(
        GP100_BUTTON_DRUM, GP100_BUTTON_HOLD);
    if (gp100_tuner_screen_handle_mode_event(&event, &next_mode) !=
            GP100_TUNER_SCREEN_MODE_CHANGED ||
        next_mode != GP100_UI_MODE_PLAY) {
        return 15;
    }
    next_mode = GP100_UI_MODE_TUNER;
    event.code = UINT32_C(0x40000000);
    if (gp100_tuner_screen_handle_mode_event(&event, &next_mode) !=
            GP100_TUNER_SCREEN_MODE_CHANGED ||
        next_mode != GP100_UI_MODE_PLAY) {
        return 16;
    }
    event.code = gp100_encoder_event_code(
        GP100_ENCODER_QUICK_2, true, 1u);
    if (gp100_tuner_screen_handle_mode_event(&event, &next_mode) !=
            GP100_TUNER_SCREEN_MODE_UNHANDLED ||
        gp100_tuner_screen_handle_mode_event(NULL, &next_mode) !=
            GP100_TUNER_SCREEN_MODE_INVALID) {
        return 17;
    }
    /* Capo: every string is tuned that much higher; the row stops at 12, and PARA wraps. */
    if (!gp100_tuner_set_tuning(&model, 1u)) {
        return 22;
    }
    model.menu_open = true;
    model.menu_row = 2u;
    for (unsigned fret = 1u; fret <= GP100_TUNER_CAPO_MAX; ++fret) {
        if (send(&model, &settings, gp100_encoder_event_code(GP100_ENCODER_QUICK_1, true, 1u), &next_mode) !=
                GP100_TUNER_SCREEN_EVENT_SETTINGS_CHANGED ||
            model.capo != fret || gp100_tuner_string_note(&model, 5u) != 48u + fret ||
            settings.bytes[GP100_SETTINGS_TUNER_OFFSET] != fret || !gp100_settings_validate(&settings)) {
            return 22;
        }
    }
    if (send(&model, &settings, gp100_encoder_event_code(GP100_ENCODER_QUICK_1, true, 1u), &next_mode) !=
            GP100_TUNER_SCREEN_EVENT_UNHANDLED ||
        send(&model, &settings, release(GP100_BUTTON_PARA), &next_mode) !=
            GP100_TUNER_SCREEN_EVENT_SETTINGS_CHANGED ||
        model.capo != 0u) {
        return 23;
    }
    /* The strobe: drawn moving and at rest, kept over closing the tuner. */
    model.menu_row = 3u;
    if (send(&model, &settings, release(GP100_BUTTON_PARA), &next_mode) !=
            GP100_TUNER_SCREEN_EVENT_SETTINGS_CHANGED ||
        model.view != GP100_TUNER_VIEW_STROBE) {
        return 24;
    }
    model.menu_open = false;
    static uint16_t before[sizeof(pixels) / sizeof(pixels[0])];
    if (!gp100_tuner_screen_render(&canvas, &model, &theme)) {
        return 25;
    }
    model.reading = (gp100_tuner_reading_t){.valid = true, .stable_note_index = 24u, .target_note_index = 24u,
                                            .target_cents = 1.0f};
    model.strobe = 0.0f;
    if (!gp100_tuner_screen_render(&canvas, &model, &theme)) {
        return 25;
    }
    memcpy(before, pixels, sizeof(before));
    for (float phase = 0.0f; phase < 1.0f; phase += 0.03f) {
        model.strobe = phase;
        if (!gp100_tuner_screen_render(&canvas, &model, &theme)) {
            return 25;
        }
    }
    if (memcmp(before, pixels, sizeof(before)) == 0) {
        return 26;
    }
    /* One's own tuning: Quick 2 changes the note of the chosen string, which is saved and comes back. */
    if (!gp100_tuner_screen_set(&model, &settings, GP100_TUNER_SCREEN_SET_TUNING, GP100_TUNER_OWN_FIRST + 1u) ||
        send(&model, &settings, release(GP100_BUTTON_FOOTSWITCH_PLUS), &next_mode) !=
            GP100_TUNER_SCREEN_EVENT_VIEW_CHANGED ||
        send(&model, &settings, gp100_encoder_event_code(GP100_ENCODER_QUICK_2, false, 1u), &next_mode) !=
            GP100_TUNER_SCREEN_EVENT_SETTINGS_CHANGED ||
        gp100_tuner_string_note(&model, 1u) != 28u ||
        !gp100_tuner_screen_set(&model, &settings, GP100_TUNER_SCREEN_SET_OWN_STRINGS, 7u) ||
        !gp100_tuner_screen_set(&model, &settings, GP100_TUNER_SCREEN_SET_OWN_NOTE, 6u << 8 | 50u) ||
        gp100_tuner_screen_set(&model, &settings, GP100_TUNER_SCREEN_SET_OWN_NOTE, 7u << 8 | 50u) ||
        gp100_tuner_screen_set(&model, &settings, GP100_TUNER_SCREEN_SET_OWN_NOTE, 6u << 8 | 61u) ||
        gp100_tuner_screen_set(&model, &settings, GP100_TUNER_SCREEN_SET_OWN_STRINGS, 3u) ||
        gp100_tuner_screen_set(&model, &settings, GP100_TUNER_SCREEN_SET_CAPO, 13u) ||
        gp100_tuner_screen_set(&model, &settings, GP100_TUNER_SCREEN_SET_VIEW, GP100_TUNER_VIEW_COUNT) ||
        !gp100_settings_validate(&settings) || !gp100_tuner_screen_render(&canvas, &model, &theme)) {
        return 27;
    }
    gp100_tuner_reset(&model);
    if (!gp100_tuner_set_own(1u, 0u, NULL) || !gp100_tuner_screen_load_settings(&model, &settings) ||
        model.view != GP100_TUNER_VIEW_STROBE || gp100_tuner_tuning(13u)->string_count != 7u ||
        gp100_tuner_tuning(13u)->notes[1] != 28u || gp100_tuner_tuning(13u)->notes[6] != 50u ||
        gp100_tuner_tuning(12u)->notes[1] != 29u) {
        return 28;
    }
    /* Damaged values are repaired one by one; a built-in tuning cannot be changed. */
    settings.bytes[GP100_SETTINGS_TUNER_OFFSET] = 40u;
    settings.bytes[GP100_SETTINGS_TUNER_OFFSET + 2u] = 6u;      /* six strings on note 0 */
    if ((gp100_settings_normalize(&settings, 1u) & GP100_SETTINGS_REPAIR_TUNER) == 0u ||
        settings.bytes[GP100_SETTINGS_TUNER_OFFSET] != 0u || settings.bytes[GP100_SETTINGS_TUNER_OFFSET + 2u] != 0u ||
        settings.bytes[GP100_SETTINGS_TUNER_OFFSET + 1u] != GP100_TUNER_VIEW_STROBE ||
        settings.bytes[GP100_SETTINGS_TUNER_OFFSET + 10u] != 7u ||
        gp100_settings_normalize(&settings, 1u) != GP100_SETTINGS_REPAIR_NONE ||
        !gp100_tuner_set_tuning(&model, 1u) ||
        gp100_tuner_screen_set(&model, &settings, GP100_TUNER_SCREEN_SET_OWN_NOTE, 30u)) {
        return 29;
    }
    model.menu_open = false;
    model.reference_hz = 441u;
    if (send(&model, &settings, gp100_encoder_event_code(GP100_ENCODER_QUICK_3, true, 1u),
             &next_mode) != GP100_TUNER_SCREEN_EVENT_SETTINGS_CHANGED ||
        model.reference_hz != 442u ||
        send(&model, &settings, gp100_encoder_event_code(GP100_ENCODER_QUICK_2, true, 1u),
             &next_mode) != GP100_TUNER_SCREEN_EVENT_UNHANDLED ||
        gp100_tuner_screen_handle_event(
            NULL, &settings, &event, &next_mode) !=
            GP100_TUNER_SCREEN_EVENT_INVALID) {
        return 18;
    }
    return 0;
}
