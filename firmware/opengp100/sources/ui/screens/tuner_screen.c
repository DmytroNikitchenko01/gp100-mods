#include "tuner_screen.h"

#include "ui/ui_palette.h"
#include "ui/render/knob_ui.h"

#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

/* The tuner settings word: output mode in the low byte, tuning in the high byte. */
static bool save_tuner_word(const gp100_tuner_model_t *model,
                            gp100_settings_record_t *settings)
{
    if (!gp100_settings_set_i16(
            settings, GP100_SETTINGS_TUNER_MODE,
            (int16_t)((uint16_t)model->output_mode | ((uint16_t)model->tuning << 8)))) {
        return false;
    }
    gp100_settings_update_crc(settings);
    return true;
}

/* Capo, view and the player's own tunings: the extension OGS8 of the settings (storage/settings_record.h). */
static bool save_tuner_extension(const gp100_tuner_model_t *model,
                                 gp100_settings_record_t *settings)
{
    uint8_t *data = settings->bytes + GP100_SETTINGS_TUNER_OFFSET;

    data[0] = model->capo;
    data[1] = model->view;
    if (model->tuning >= GP100_TUNER_OWN_FIRST) {
        const gp100_tuner_tuning_t *tuning = gp100_tuner_tuning(model->tuning);
        data += 2u + (model->tuning - GP100_TUNER_OWN_FIRST) * (1u + GP100_TUNER_MAX_STRINGS);
        data[0] = tuning->string_count;
        memcpy(data + 1, tuning->notes, GP100_TUNER_MAX_STRINGS);
    }
    gp100_settings_update_crc(settings);
    return true;
}

static void load_tuner_extension(gp100_tuner_model_t *model,
                                 const gp100_settings_record_t *settings)
{
    const uint8_t *data = settings->bytes + GP100_SETTINGS_TUNER_OFFSET;

    model->capo = data[0] <= GP100_TUNER_CAPO_MAX ? data[0] : 0u;
    model->view = data[1] < GP100_TUNER_VIEW_COUNT ? data[1] : 0u;
    for (uint8_t own = 0u; own < GP100_TUNER_OWN_COUNT; ++own) {
        const uint8_t *tuning = data + 2u + own * (1u + GP100_TUNER_MAX_STRINGS);
        if (!gp100_tuner_set_own(own, tuning[0], tuning + 1)) {
            (void)gp100_tuner_set_own(own, 0u, NULL);
        }
    }
}

bool gp100_tuner_screen_load_settings(
    gp100_tuner_model_t *model,
    const gp100_settings_record_t *settings)
{
    int16_t word;
    int16_t reference_hz;
    int output_mode;
    int tuning;

    if (model == NULL || settings == NULL ||
        !gp100_settings_get_i16(
            settings, GP100_SETTINGS_TUNER_MODE, &word) ||
        !gp100_settings_get_i16(
            settings, GP100_SETTINGS_TUNER_REFERENCE_HZ,
            &reference_hz)) {
        return false;
    }
    output_mode = (uint16_t)word & 0xffu;
    tuning = (uint16_t)word >> 8;
    if (output_mode > GP100_TUNER_OUTPUT_BYPASS ||
        tuning >= (int)GP100_TUNER_TUNING_COUNT ||
        reference_hz < (int16_t)GP100_TUNER_REFERENCE_MIN_HZ ||
        reference_hz > (int16_t)GP100_TUNER_REFERENCE_MAX_HZ) {
        return false;
    }
    model->menu_open = false;
    model->menu_row = 0u;
    load_tuner_extension(model, settings);
    return gp100_tuner_set_output_mode(
               model, (gp100_tuner_output_mode_t)output_mode) &&
           gp100_tuner_set_reference(model, (uint16_t)reference_hz) &&
           gp100_tuner_set_tuning(model, (uint8_t)tuning);
}

bool gp100_tuner_screen_set(
    gp100_tuner_model_t *model,
    gp100_settings_record_t *settings,
    gp100_tuner_screen_value_t what,
    uint16_t value)
{
    if (model == NULL || settings == NULL || value > INT16_MAX) {
        return false;
    }
    switch (what) {
    case GP100_TUNER_SCREEN_SET_TUNING:
        return value < GP100_TUNER_TUNING_COUNT &&
               gp100_tuner_set_tuning(model, (uint8_t)value) &&
               save_tuner_word(model, settings);
    case GP100_TUNER_SCREEN_SET_OUTPUT_MODE:
        return gp100_tuner_set_output_mode(model, (gp100_tuner_output_mode_t)value) &&
               save_tuner_word(model, settings);
    case GP100_TUNER_SCREEN_SET_REFERENCE_HZ:
        if (!gp100_tuner_set_reference(model, value) ||
            !gp100_settings_set_i16(settings, GP100_SETTINGS_TUNER_REFERENCE_HZ, (int16_t)value)) {
            return false;
        }
        gp100_settings_update_crc(settings);
        return true;
    case GP100_TUNER_SCREEN_SET_CAPO:
        return value <= GP100_TUNER_CAPO_MAX && gp100_tuner_set_capo(model, (uint8_t)value) &&
               save_tuner_extension(model, settings);
    case GP100_TUNER_SCREEN_SET_VIEW:
        return value < GP100_TUNER_VIEW_COUNT && gp100_tuner_set_view(model, (uint8_t)value) &&
               save_tuner_extension(model, settings);
    case GP100_TUNER_SCREEN_SET_OWN_NOTE:
        return gp100_tuner_set_own_note(model, (uint8_t)(value >> 8), (uint8_t)(value & 0xffu)) &&
               save_tuner_extension(model, settings);
    case GP100_TUNER_SCREEN_SET_OWN_STRINGS:
        return value <= GP100_TUNER_MAX_STRINGS && gp100_tuner_set_own_strings(model, (uint8_t)value) &&
               save_tuner_extension(model, settings);
    default:
        return false;
    }
}

bool gp100_tuner_screen_adjust(
    gp100_tuner_model_t *model,
    gp100_settings_record_t *settings,
    gp100_tuner_screen_control_t control,
    bool increase)
{
    int value;

    if (model == NULL || settings == NULL) {
        return false;
    }
    switch (control) {
    case GP100_TUNER_SCREEN_OUTPUT_MODE:
        value = model->output_mode;
        value += increase ? 1 : -1;
        if (value < GP100_TUNER_OUTPUT_MUTE) {
            value = GP100_TUNER_OUTPUT_MUTE;
        } else if (value > GP100_TUNER_OUTPUT_BYPASS) {
            value = GP100_TUNER_OUTPUT_BYPASS;
        }
        return gp100_tuner_screen_set(model, settings, GP100_TUNER_SCREEN_SET_OUTPUT_MODE, (uint16_t)value);
    case GP100_TUNER_SCREEN_REFERENCE_HZ:
        value = model->reference_hz;
        value += increase ? 1 : -1;
        if (value < (int)GP100_TUNER_REFERENCE_MIN_HZ) {
            value = GP100_TUNER_REFERENCE_MIN_HZ;
        } else if (value > (int)GP100_TUNER_REFERENCE_MAX_HZ) {
            value = GP100_TUNER_REFERENCE_MAX_HZ;
        }
        return gp100_tuner_screen_set(model, settings, GP100_TUNER_SCREEN_SET_REFERENCE_HZ, (uint16_t)value);
    default:
        return false;
    }
}

gp100_tuner_screen_mode_result_t
gp100_tuner_screen_handle_mode_event(
    const gp100_event_t *event,
    gp100_ui_mode_t *next_mode)
{
    gp100_ui_control_event_t decoded;

    if (event == NULL || next_mode == NULL ||
        !gp100_decode_ui_control_event(event, &decoded)) {
        return GP100_TUNER_SCREEN_MODE_INVALID;
    }
    if ((decoded.kind == GP100_UI_CONTROL_FOOTSWITCH_PAIR &&
         decoded.action == GP100_BUTTON_RELEASE) ||
        (decoded.kind == GP100_UI_CONTROL_BUTTON &&
         (decoded.action == GP100_BUTTON_RELEASE ||
          (decoded.control == GP100_BUTTON_DRUM &&
           decoded.action == GP100_BUTTON_HOLD)))) {
        *next_mode = GP100_UI_MODE_PLAY;
        return GP100_TUNER_SCREEN_MODE_CHANGED;
    }
    return GP100_TUNER_SCREEN_MODE_UNHANDLED;
}

/* Step a value by one: PARA press wraps round, the knobs stop at the ends. */
static int step_value(int value, int count, int direction, bool wrap)
{
    value += direction;
    if (value < 0) {
        return wrap ? count - 1 : 0;
    }
    if (value >= count) {
        return wrap ? 0 : count - 1;
    }
    return value;
}

/* Change the selected menu row: PARA press = next value (wrapping), a quick knob = up or down. */
static gp100_tuner_screen_event_result_t change_menu_row(
    gp100_tuner_model_t *model,
    gp100_settings_record_t *settings,
    int direction,
    bool wrap)
{
    int value;

    switch (model->menu_row) {
    case 0u:
        value = step_value(model->tuning, (int)GP100_TUNER_TUNING_COUNT, direction, wrap);
        if (value == model->tuning) {
            return GP100_TUNER_SCREEN_EVENT_UNHANDLED;
        }
        return gp100_tuner_screen_set(model, settings, GP100_TUNER_SCREEN_SET_TUNING, (uint16_t)value)
            ? GP100_TUNER_SCREEN_EVENT_SETTINGS_CHANGED
            : GP100_TUNER_SCREEN_EVENT_INVALID;
    case 1u:
        if (model->tuning == GP100_TUNER_TUNING_CHROMATIC) {
            return GP100_TUNER_SCREEN_EVENT_UNHANDLED;
        }
        value = step_value(model->string_manual ? 1 : 0, 2, direction, wrap);
        if ((value == 1) == model->string_manual) {
            return GP100_TUNER_SCREEN_EVENT_UNHANDLED;
        }
        gp100_tuner_set_string_manual(model, value == 1);
        return GP100_TUNER_SCREEN_EVENT_VIEW_CHANGED;
    case 2u:
        if (model->tuning == GP100_TUNER_TUNING_CHROMATIC) {
            return GP100_TUNER_SCREEN_EVENT_UNHANDLED;
        }
        value = step_value(model->capo, (int)GP100_TUNER_CAPO_MAX + 1, direction, wrap);
        if (value == model->capo) {
            return GP100_TUNER_SCREEN_EVENT_UNHANDLED;
        }
        return gp100_tuner_screen_set(model, settings, GP100_TUNER_SCREEN_SET_CAPO, (uint16_t)value)
            ? GP100_TUNER_SCREEN_EVENT_SETTINGS_CHANGED
            : GP100_TUNER_SCREEN_EVENT_INVALID;
    case 3u:
        value = step_value(model->view, (int)GP100_TUNER_VIEW_COUNT, direction, wrap);
        if (value == model->view) {
            return GP100_TUNER_SCREEN_EVENT_UNHANDLED;
        }
        return gp100_tuner_screen_set(model, settings, GP100_TUNER_SCREEN_SET_VIEW, (uint16_t)value)
            ? GP100_TUNER_SCREEN_EVENT_SETTINGS_CHANGED
            : GP100_TUNER_SCREEN_EVENT_INVALID;
    case 4u:
        value = step_value((int)model->output_mode, 3, direction, wrap);
        if (value == (int)model->output_mode) {
            return GP100_TUNER_SCREEN_EVENT_UNHANDLED;
        }
        return gp100_tuner_screen_set(model, settings, GP100_TUNER_SCREEN_SET_OUTPUT_MODE, (uint16_t)value)
            ? GP100_TUNER_SCREEN_EVENT_SETTINGS_CHANGED
            : GP100_TUNER_SCREEN_EVENT_INVALID;
    default:
        value = GP100_TUNER_REFERENCE_MIN_HZ +
                step_value((int)model->reference_hz - (int)GP100_TUNER_REFERENCE_MIN_HZ,
                           (int)(GP100_TUNER_REFERENCE_MAX_HZ - GP100_TUNER_REFERENCE_MIN_HZ + 1u),
                           direction, wrap);
        if (value == (int)model->reference_hz) {
            return GP100_TUNER_SCREEN_EVENT_UNHANDLED;
        }
        return gp100_tuner_screen_set(model, settings, GP100_TUNER_SCREEN_SET_REFERENCE_HZ, (uint16_t)value)
            ? GP100_TUNER_SCREEN_EVENT_SETTINGS_CHANGED
            : GP100_TUNER_SCREEN_EVENT_INVALID;
    }
}

gp100_tuner_screen_event_result_t
gp100_tuner_screen_handle_event(
    gp100_tuner_model_t *model,
    gp100_settings_record_t *settings,
    const gp100_event_t *event,
    gp100_ui_mode_t *next_mode)
{
    gp100_ui_control_event_t decoded;
    gp100_tuner_screen_mode_result_t mode;
    gp100_tuner_screen_control_t control;
    const gp100_tuner_tuning_t *tuning;

    if (model == NULL || settings == NULL || event == NULL ||
        next_mode == NULL ||
        !gp100_decode_ui_control_event(event, &decoded)) {
        return GP100_TUNER_SCREEN_EVENT_INVALID;
    }
    if (decoded.kind == GP100_UI_CONTROL_ENCODER) {
        if (model->menu_open && decoded.control == GP100_ENCODER_PARA) {
            if (decoded.action == GP100_BUTTON_PRESS) {
                if (model->menu_row + 1u < GP100_TUNER_MENU_ROWS) ++model->menu_row;
            } else if (model->menu_row > 0u) {
                --model->menu_row;
            }
            return GP100_TUNER_SCREEN_EVENT_VIEW_CHANGED;
        }
        if (model->menu_open) {
            /* Any quick knob changes the selected row, both ways. */
            return change_menu_row(model, settings,
                                   decoded.action == GP100_BUTTON_PRESS ? 1 : -1, false);
        }
        if (decoded.control == GP100_ENCODER_QUICK_1) {
            control = GP100_TUNER_SCREEN_OUTPUT_MODE;
        } else if (decoded.control == GP100_ENCODER_QUICK_3) {
            control = GP100_TUNER_SCREEN_REFERENCE_HZ;
        } else if (decoded.control == GP100_ENCODER_QUICK_2 && model->tuning >= GP100_TUNER_OWN_FIRST) {
            /* One's own tuning: the note of the string that is chosen, a semitone at a time. */
            const uint8_t string = model->reading.target_string;
            const int note = gp100_tuner_tuning(model->tuning)->notes[string] +
                             (decoded.action == GP100_BUTTON_PRESS ? 1 : -1);
            return gp100_tuner_screen_set(model, settings, GP100_TUNER_SCREEN_SET_OWN_NOTE,
                                          (uint16_t)(string << 8 | note))
                ? GP100_TUNER_SCREEN_EVENT_SETTINGS_CHANGED
                : GP100_TUNER_SCREEN_EVENT_UNHANDLED;
        } else {
            return GP100_TUNER_SCREEN_EVENT_UNHANDLED;
        }
        return gp100_tuner_screen_adjust(
                   model, settings, control,
                   decoded.action == GP100_BUTTON_PRESS)
            ? GP100_TUNER_SCREEN_EVENT_SETTINGS_CHANGED
            : GP100_TUNER_SCREEN_EVENT_INVALID;
    }
    if (decoded.kind == GP100_UI_CONTROL_BUTTON &&
        decoded.action == GP100_BUTTON_RELEASE) {
        if (decoded.control == GP100_BUTTON_EDIT) {
            model->menu_open = !model->menu_open;
            return GP100_TUNER_SCREEN_EVENT_VIEW_CHANGED;
        }
        if (model->menu_open) {
            if (decoded.control == GP100_BUTTON_PARA) {
                return change_menu_row(model, settings, 1, true);
            }
            if (decoded.control == GP100_BUTTON_EXIT) {
                model->menu_open = false;
                return GP100_TUNER_SCREEN_EVENT_VIEW_CHANGED;
            }
            return GP100_TUNER_SCREEN_EVENT_UNHANDLED;
        }
        tuning = gp100_tuner_tuning(model->tuning);
        if ((decoded.control == GP100_BUTTON_FOOTSWITCH_MINUS ||
             decoded.control == GP100_BUTTON_FOOTSWITCH_PLUS) &&
            tuning != NULL && tuning->string_count != 0u) {
            return gp100_tuner_step_string(
                       model, decoded.control == GP100_BUTTON_FOOTSWITCH_MINUS ? -1 : 1)
                ? GP100_TUNER_SCREEN_EVENT_VIEW_CHANGED
                : GP100_TUNER_SCREEN_EVENT_INVALID;
        }
    }
    mode = gp100_tuner_screen_handle_mode_event(event, next_mode);
    if (mode == GP100_TUNER_SCREEN_MODE_CHANGED) {
        return GP100_TUNER_SCREEN_EVENT_MODE_CHANGED;
    }
    if (mode == GP100_TUNER_SCREEN_MODE_UNHANDLED) {
        return GP100_TUNER_SCREEN_EVENT_UNHANDLED;
    }
    return GP100_TUNER_SCREEN_EVENT_INVALID;
}

static const char *output_mode_name(gp100_tuner_output_mode_t mode)
{
    static const char *const names[] = {"Mute", "Thru", "Bypass"};
    uint32_t index = (uint32_t)mode;

    return index <= (uint32_t)GP100_TUNER_OUTPUT_BYPASS
               ? names[index]
               : NULL;
}

bool gp100_tuner_screen_default_theme(
    gp100_tuner_screen_theme_t *theme,
    const gp100_bitmap_font_t *regular_font,
    const gp100_bitmap_font_t *large_font)
{
    if (theme == NULL || regular_font == NULL) {
        return false;
    }
    theme->regular_font = regular_font;
    theme->large_font = large_font != NULL ? large_font : regular_font;
    theme->background_rgb565 = GP100_UI_BACKGROUND;
    theme->foreground_rgb565 = GP100_UI_FOREGROUND;
    theme->status_background_rgb565 = GP100_UI_PANEL;
    theme->control_background_rgb565 = GP100_UI_CONTROL;
    theme->control_foreground_rgb565 = GP100_UI_ACCENT;
    theme->near_marker_rgb565 = GP100_UI_ACCENT;
    theme->far_marker_rgb565 = GP100_UI_DANGER;
    theme->in_tune_rgb565 = GP100_UI_SUCCESS;
    return true;
}

static bool draw_text(gp100_display_canvas_t *canvas,
                      const gp100_bitmap_font_t *font,
                      int32_t x,
                      int32_t y,
                      const char *text,
                      gp100_text_alignment_t alignment,
                      uint16_t foreground,
                      uint16_t background)
{
    gp100_text_style_t style = {
        foreground,
        background,
        alignment,
        true,
    };

    return gp100_display_draw_text(canvas, font, x, y, text, &style);
}

/* GP100_UI_ASSET_REPLACEMENT: tuner geometry and colours. */
#define TUNER_METER_PIXELS_PER_CENT 1.4f
#define TUNER_NOTE_SCALE 3
#define TUNER_STROBE_PERIOD 28      /* a bar and the gap after it, in pixels */

static float magnitude(float value)
{
    return value < 0.0f ? -value : value;
}

static uint16_t cents_colour(const gp100_tuner_screen_theme_t *theme, float cents)
{
    float size = magnitude(cents);

    return size <= GP100_TUNER_IN_TUNE_CENTS ? theme->in_tune_rgb565
         : size <= 15.0f                     ? theme->near_marker_rgb565
                                             : theme->far_marker_rgb565;
}

/* One glyph drawn TUNER_NOTE_SCALE times bigger: a square per glyph pixel (1 bpp, MSB first). */
static int32_t draw_big_glyph(gp100_display_canvas_t *canvas,
                              const gp100_bitmap_font_t *font,
                              int32_t x, int32_t y, char character,
                              int32_t scale, uint16_t colour, bool draw)
{
    const gp100_bitmap_glyph_t *glyph = gp100_bitmap_font_find(font, (uint8_t)character);

    if (glyph == NULL) {
        return (int32_t)font->default_advance * scale;
    }
    if (draw && glyph->bitmap != NULL) {
        for (uint8_t row = 0u; row < glyph->height; ++row) {
            for (uint8_t column = 0u; column < glyph->width; ++column) {
                if ((glyph->bitmap[row * glyph->row_bytes + column / 8u] >>
                     (7u - column % 8u)) & 1u) {
                    (void)gp100_display_fill_rect(
                        canvas, x + (glyph->x_offset + column) * scale,
                        y + (glyph->y_offset + row) * scale,
                        (uint16_t)scale, (uint16_t)scale, colour);
                }
            }
        }
    }
    return (int32_t)glyph->advance * scale;
}

/* Big note letter centred on x, '#' and octave beside it. */
static void draw_note(gp100_display_canvas_t *canvas,
                      const gp100_tuner_screen_theme_t *theme,
                      int32_t center_x, int32_t y, uint8_t note_index,
                      bool show_octave, uint16_t colour)
{
    char name[3];
    int32_t width;
    int32_t left;

    gp100_tuner_note_name(note_index, name);
    width = draw_big_glyph(canvas, theme->large_font, 0, 0, name[0], TUNER_NOTE_SCALE, colour, false);
    left = center_x - width / 2;
    (void)draw_big_glyph(canvas, theme->large_font, left, y, name[0], TUNER_NOTE_SCALE, colour, true);
    if (name[1] == '#') {
        (void)draw_text(canvas, theme->large_font, left + width + 2, y - 1, "#",
                        GP100_TEXT_ALIGN_LEFT, colour, theme->background_rgb565);
    }
    if (show_octave) {
        char octave[2] = {(char)('0' + (note_index + 4u) / 12u), '\0'};
        (void)draw_text(canvas, theme->regular_font, left + width + 3, y + 34, octave,
                        GP100_TEXT_ALIGN_LEFT, GP100_UI_MUTED, theme->background_rgb565);
    }
}

/* Arrows beside the note: the left one lights when flat (tune up), the right one when sharp; both green in tune. */
static void draw_arrows(gp100_display_canvas_t *canvas,
                        const gp100_tuner_screen_theme_t *theme,
                        int32_t center_y, float cents)
{
    const bool in_tune = magnitude(cents) <= GP100_TUNER_IN_TUNE_CENTS;
    const uint16_t lit = cents_colour(theme, cents);
    const uint16_t left = in_tune || cents < 0.0f ? lit : theme->control_background_rgb565;
    const uint16_t right = in_tune || cents > 0.0f ? lit : theme->control_background_rgb565;

    (void)gp100_display_fill_triangle(canvas, 37, center_y - 9, 37, center_y + 9, 46, center_y, left);
    (void)gp100_display_fill_triangle(canvas, 123, center_y - 9, 123, center_y + 9, 114, center_y, right);
}

/* Cents scale -50..+50 over x 10..150 (ticks every 10); past the ends the needle stays at the end. */
static void draw_meter(gp100_display_canvas_t *canvas,
                       const gp100_tuner_screen_theme_t *theme,
                       int32_t y, bool show_needle, float cents)
{
    (void)gp100_display_fill_rect(canvas, 76, y, 9u, 15u, GP100_UI_IN_TUNE_ZONE);
    (void)gp100_display_fill_rect(canvas, 10, y + 14, 141u, 1u, GP100_UI_TRACK);
    for (int32_t mark = -50; mark <= 50; mark += 10) {
        const int32_t x = 80 + (int32_t)((float)mark * TUNER_METER_PIXELS_PER_CENT);
        const int32_t height = mark == 0 ? 15 : (mark == -50 || mark == 50) ? 7 : 4;

        (void)gp100_display_fill_rect(canvas, x, y + 15 - height, 1u, (uint16_t)height,
                                      mark == 0 ? theme->in_tune_rgb565 : GP100_UI_MUTED);
    }
    if (show_needle) {
        const float shown = cents < -52.0f ? -52.0f : cents > 52.0f ? 52.0f : cents;
        const int32_t x = 80 + (int32_t)(shown * TUNER_METER_PIXELS_PER_CENT +
                                         (shown < 0.0f ? -0.5f : 0.5f));
        const uint16_t colour = cents_colour(theme, cents);

        (void)gp100_display_fill_rect(canvas, x - 1, y - 2, 3u, 19u, colour);
        (void)gp100_display_fill_triangle(canvas, x - 4, y - 6, x + 4, y - 6, x, y - 2, colour);
    }
}

/* Two rows of bars that drift to the right when the string is too high, to the left when it is too low, and stand still in tune. The
 * lower row is GP100_TUNER_STROBE_FINE times as fast: a tenth of a cent is one bar in five seconds. Far off it would only flicker. */
static void draw_strobe(gp100_display_canvas_t *canvas,
                        const gp100_tuner_screen_theme_t *theme,
                        int32_t y, bool sounds, float phase, float cents)
{
    for (int32_t row = 0; row < 2; ++row) {
        const int32_t top = y - 3 + row * 13;
        const float speed = row == 0 ? 1.0f : (float)GP100_TUNER_STROBE_FINE;
        const bool moving = sounds && (row == 0 || magnitude(cents) * speed * GP100_TUNER_STROBE_SPEED <=
                                                       GP100_TUNER_STROBE_FASTEST);
        const float turned = phase * speed;
        const int32_t shift = moving ? (int32_t)((turned - (float)(int32_t)turned) * (float)TUNER_STROBE_PERIOD) : 0;

        (void)gp100_display_fill_rect(canvas, 10, top, 141u, 11u, theme->status_background_rgb565);
        for (int32_t x = 10 - TUNER_STROBE_PERIOD + shift; x < 151; x += TUNER_STROBE_PERIOD) {
            const int32_t left = x < 10 ? 10 : x;
            const int32_t right = x + TUNER_STROBE_PERIOD / 2 > 151 ? 151 : x + TUNER_STROBE_PERIOD / 2;
            if (right > left) {
                (void)gp100_display_fill_rect(canvas, left, top, (uint16_t)(right - left), 11u,
                                              moving ? cents_colour(theme, cents) : theme->control_background_rgb565);
            }
        }
    }
}

static int rounded(float value)
{
    return (int)(value < 0.0f ? value - 0.5f : value + 0.5f);
}

/* "-12 cents", "0 cents"; with the strobe "-1.2 cents". */
static void format_cents(char *text, size_t size, float cents, bool tenths)
{
    const int value = rounded(tenths ? cents * 10.0f : cents);

    if (tenths) {
        const int absolute = value < 0 ? -value : value;
        (void)snprintf(text, size, "%s%d.%d cents", value < 0 ? "-" : value > 0 ? "+" : "", absolute / 10, absolute % 10);
    } else if (value == 0) {
        (void)snprintf(text, size, "0 cents");
    } else {
        (void)snprintf(text, size, "%+d cents", value);
    }
}

/* One box per string, lowest first: the target outlined in amber, tuned strings underlined green. */
static void draw_strings(gp100_display_canvas_t *canvas,
                         const gp100_tuner_model_t *model,
                         const gp100_tuner_tuning_t *tuning,
                         const gp100_tuner_screen_theme_t *theme,
                         int32_t y)
{
    const uint8_t count = tuning->string_count;
    const int32_t pitch = 156 / count;
    const int32_t width = pitch - 2;
    const int32_t left = 2 + (156 - pitch * count) / 2;

    for (uint8_t string = 0u; string < count; ++string) {
        const int32_t x = left + string * pitch;
        const bool target = !gp100_tuner_wants_strum(model) &&
                            string == model->reading.target_string;
        const bool tuned = (model->tuned_mask >> string) & 1u;
        char name[3];

        gp100_tuner_note_name(gp100_tuner_string_note(model, string), name);
        (void)gp100_display_fill_rect(canvas, x, y, (uint16_t)width, 15u,
                                      target ? theme->control_background_rgb565
                                             : theme->status_background_rgb565);
        if (target) {
            (void)gp100_display_fill_rect(canvas, x, y, (uint16_t)width, 1u, theme->control_foreground_rgb565);
            (void)gp100_display_fill_rect(canvas, x, y + 14, (uint16_t)width, 1u,
                                          theme->control_foreground_rgb565);
        }
        if (tuned) {
            (void)gp100_display_fill_rect(canvas, x + 2, y + 11, (uint16_t)(width - 4), 2u,
                                          theme->in_tune_rgb565);
        }
        (void)draw_text(canvas, theme->regular_font, x + width / 2, y + 3, name,
                        GP100_TEXT_ALIGN_CENTER,
                        target ? theme->control_foreground_rgb565
                               : tuned ? theme->in_tune_rgb565 : theme->foreground_rgb565,
                        theme->background_rgb565);
    }
}

/* A strum: over each string's box how far it is off, up = too high, with the cents above; a string that was not heard is a dash. */
static void draw_strum(gp100_display_canvas_t *canvas,
                       const gp100_tuner_model_t *model,
                       const gp100_tuner_screen_theme_t *theme)
{
    const uint8_t count = gp100_tuner_tuning(model->tuning)->string_count;
    const uint8_t sounding = model->strum_shown && model->strum.string_count == count ? model->strum.sounding : 0u;
    const int32_t pitch = 156 / count;
    const int32_t left = 2 + (156 - pitch * count) / 2;
    const int32_t middle = 66;

    if (sounding == 0u) {
        (void)draw_text(canvas, theme->regular_font, 80, middle - 6, "Strum all strings", GP100_TEXT_ALIGN_CENTER, GP100_UI_MUTED,
                        theme->background_rgb565);
        return;
    }
    (void)gp100_display_fill_rect(canvas, 2, middle - 2, 156u, 5u, GP100_UI_IN_TUNE_ZONE);
    for (uint8_t string = 0u; string < count; ++string) {
        const int32_t x = left + string * pitch + (pitch - 2) / 2;
        const float cents = model->strum.cents[string];
        const float shown = cents < -50.0f ? -50.0f : cents > 50.0f ? 50.0f : cents;
        const uint16_t colour = cents_colour(theme, cents);
        const int32_t y = middle - rounded(shown * 0.5f);
        char number[8];

        (void)gp100_display_fill_rect(canvas, x, middle - 27, 1u, 55u, GP100_UI_TRACK);
        if (((sounding >> string) & 1u) == 0u) {
            (void)draw_text(canvas, theme->regular_font, x + 1, 26, "-", GP100_TEXT_ALIGN_CENTER, GP100_UI_MUTED,
                            theme->background_rgb565);
            continue;
        }
        if (y < middle) {
            (void)gp100_display_fill_rect(canvas, x - 2, y, 5u, (uint16_t)(middle - y), colour);
        } else if (y > middle) {
            (void)gp100_display_fill_rect(canvas, x - 2, middle + 1, 5u, (uint16_t)(y - middle), colour);
        }
        (void)gp100_display_fill_rect(canvas, x - 7, y - 1, 15u, 3u, colour);
        (void)snprintf(number, sizeof(number), rounded(cents) == 0 ? "0" : "%+d", rounded(cents));
        (void)draw_text(canvas, theme->regular_font, x + 1, 26, number, GP100_TEXT_ALIGN_CENTER, colour,
                        theme->background_rgb565);
    }
}

/* The EDIT menu: a card over the screen like the drum menu. */
static bool draw_menu(gp100_display_canvas_t *canvas,
                      const gp100_tuner_model_t *model,
                      const gp100_tuner_screen_theme_t *theme)
{
    static const char *const names[GP100_TUNER_MENU_ROWS] = {"Tuning", "String", "Capo", "View", "Output", "Reference"};
    static const char *const output_help[3] = {
        "No sound while tuning", "Effects stay on", "Dry guitar passes"};
    const gp100_tuner_tuning_t *tuning = gp100_tuner_tuning(model->tuning);
    const bool chromatic = tuning == NULL || tuning->string_count == 0u;
    const uint8_t selected = model->menu_row < GP100_TUNER_MENU_ROWS ? model->menu_row : 0u;
    char reference[16];
    char capo[16];
    char strings[3u * GP100_TUNER_MAX_STRINGS + 1u];
    const char *values[GP100_TUNER_MENU_ROWS];
    const char *help;

    (void)snprintf(reference, sizeof(reference), "%u Hz", (unsigned)model->reference_hz);
    (void)snprintf(capo, sizeof(capo), "Fret %u", (unsigned)model->capo);
    values[0] = tuning != NULL ? tuning->name : "?";
    values[1] = chromatic ? "-" : model->string_manual ? "Manual" : "Auto";
    values[2] = chromatic ? "-" : model->capo == 0u ? "Off" : capo;
    values[3] = model->view == GP100_TUNER_VIEW_STROBE ? "Peterson Strobe"
                : model->view == GP100_TUNER_VIEW_STRUM ? "All strings" : "Needle";
    values[4] = output_mode_name(model->output_mode);
    values[5] = reference;
    strings[0] = '\0';
    if (!chromatic) {
        size_t length = 0u;
        for (uint8_t string = 0u; string < tuning->string_count; ++string) {
            char name[3];
            gp100_tuner_note_name(gp100_tuner_string_note(model, string), name);
            length += (size_t)snprintf(strings + length, sizeof(strings) - length, "%s%s",
                                       string == 0u ? "" : " ", name);
        }
    }
    switch (selected) {
    case 0u: help = chromatic ? "Any note" : strings; break;
    case 1u: help = chromatic ? "Pick a tuning first"
                  : model->string_manual ? "FS - and + pick it" : "Nearest string";
        break;
    case 2u: help = chromatic ? "Pick a tuning first" : "Strings sound higher"; break;
    case 3u: help = model->view == GP100_TUNER_VIEW_STROBE ? "Bars stand still in tune"
                  : model->view != GP100_TUNER_VIEW_STRUM ? "50 cents either way"
                  : chromatic ? "Pick a tuning first" : "Strum them all"; break;
    case 4u: help = output_help[model->output_mode <= GP100_TUNER_OUTPUT_BYPASS ? model->output_mode : 0]; break;
    default: help = "Pitch of A"; break;
    }

    (void)gp100_display_fill_rect(canvas, 0, 14, 160u, 114u, theme->background_rgb565);
    (void)gp100_display_fill_rect(canvas, 2, 17, 156u, 99u, theme->status_background_rgb565);
    (void)gp100_display_fill_rect(canvas, 2, 17, 156u, 2u, GP100_UI_MODE_TUNER_COLOR);
    for (uint8_t row = 0u; row < GP100_TUNER_MENU_ROWS; ++row) {
        const int32_t y = 24 + (int32_t)row * 12;
        const bool current = row == selected;
        const uint16_t background = current ? theme->control_background_rgb565
                                             : theme->status_background_rgb565;

        if (current) {
            (void)gp100_display_fill_rect(canvas, 5, y - 2, 150u, 12u, theme->control_background_rgb565);
        }
        if (values[row] == NULL ||
            !draw_text(canvas, theme->regular_font, 9, y, names[row], GP100_TEXT_ALIGN_LEFT,
                       current ? theme->control_foreground_rgb565 : theme->foreground_rgb565,
                       background) ||
            !draw_text(canvas, theme->regular_font, 151, y, values[row], GP100_TEXT_ALIGN_RIGHT,
                       current ? theme->control_foreground_rgb565 : GP100_UI_MUTED, background)) {
            return false;
        }
    }
    return draw_text(canvas, theme->regular_font, 80, 102, help, GP100_TEXT_ALIGN_CENTER,
                     GP100_UI_MUTED, theme->status_background_rgb565) &&
           gp100_hint_draw(canvas, theme->regular_font, 3, 120, 154u, "Knobs +/-  [EXIT] back",
                           theme->foreground_rgb565, theme->background_rgb565, GP100_UI_MUTED,
                           theme->background_rgb565);
}

/* GP100_UI_ASSET_REPLACEMENT: screen composition and widget geometry. */
bool gp100_tuner_screen_render(
    gp100_display_canvas_t *canvas,
    const gp100_tuner_model_t *model,
    const gp100_tuner_screen_theme_t *theme)
{
    const gp100_tuner_reading_t *reading;
    const gp100_tuner_tuning_t *tuning;
    bool strings;
    int32_t note_y;
    int32_t meter_y;
    char line[40];

    if (canvas == NULL || model == NULL || theme == NULL ||
        theme->regular_font == NULL || theme->large_font == NULL ||
        canvas->width < GP100_UI_LOGICAL_WIDTH ||
        canvas->height < GP100_UI_LOGICAL_HEIGHT ||
        model->reference_hz < GP100_TUNER_REFERENCE_MIN_HZ ||
        model->reference_hz > GP100_TUNER_REFERENCE_MAX_HZ ||
        output_mode_name(model->output_mode) == NULL ||
        (tuning = gp100_tuner_tuning(model->tuning)) == NULL) {
        return false;
    }
    reading = &model->reading;
    strings = tuning->string_count != 0u;
    note_y = strings ? 14 : 16;
    meter_y = strings ? 72 : 86;
    const bool strobe = model->view == GP100_TUNER_VIEW_STROBE;

    (void)gp100_display_fill_rect(canvas, 0, 0, GP100_UI_LOGICAL_WIDTH,
                                  GP100_UI_LOGICAL_HEIGHT, theme->background_rgb565);
    if (model->menu_open) {
        return draw_text(canvas, theme->regular_font, 4, 4, "TUNER", GP100_TEXT_ALIGN_LEFT,
                         theme->foreground_rgb565, theme->background_rgb565) &&
               draw_menu(canvas, model, theme);
    }
    if (strings) {
        (void)draw_text(canvas, theme->regular_font, 4, 4, tuning->name, GP100_TEXT_ALIGN_LEFT,
                        GP100_UI_MODE_TUNER_COLOR, theme->background_rgb565);
        if (model->string_manual) {
            (void)draw_text(canvas, theme->regular_font, 4 + 6 * (int32_t)strlen(tuning->name) + 6, 4,
                            "manual", GP100_TEXT_ALIGN_LEFT, GP100_UI_MUTED, theme->background_rgb565);
        }
        if (model->capo != 0u) {
            (void)snprintf(line, sizeof(line), "Capo %u", (unsigned)model->capo);
            (void)draw_text(canvas, theme->regular_font, 4, 16, line, GP100_TEXT_ALIGN_LEFT,
                            GP100_UI_MODE_TUNER_COLOR, theme->background_rgb565);
        }
    } else {
        (void)draw_text(canvas, theme->regular_font, 4, 4, "TUNER", GP100_TEXT_ALIGN_LEFT,
                        theme->foreground_rgb565, theme->background_rgb565);
    }

    if (gp100_tuner_wants_strum(model)) {
        draw_strum(canvas, model, theme);
    } else if (!reading->valid) {
        if (strings) {
            draw_note(canvas, theme, 80, note_y, reading->target_note_index, false,
                      theme->control_background_rgb565);
        } else {
            (void)gp100_display_fill_rect(canvas, 65, note_y + 18, 30u, 6u,
                                          theme->control_background_rgb565);
        }
        (void)draw_text(canvas, theme->regular_font, 80, meter_y - 13,
                        "Play a string",
                        GP100_TEXT_ALIGN_CENTER, GP100_UI_MUTED, theme->background_rgb565);
        if (strobe) {
            draw_strobe(canvas, theme, meter_y, false, 0.0f, 0.0f);
        } else {
            draw_meter(canvas, theme, meter_y, false, 0.0f);
        }
    } else {
        const float cents = reading->target_cents;
        const bool far = magnitude(cents) > 50.0f;

        draw_note(canvas, theme, 80, note_y, reading->target_note_index, !strings,
                  magnitude(cents) <= GP100_TUNER_IN_TUNE_CENTS ? theme->in_tune_rgb565
                                                                : theme->foreground_rgb565);
        draw_arrows(canvas, theme, note_y + 20, cents);
        if (far) {
            char playing[3];
            gp100_tuner_note_name(reading->stable_note_index, playing);
            (void)snprintf(line, sizeof(line), "Playing %s - tune %s", playing,
                           cents > 0.0f ? "down" : "up");
        } else {
            format_cents(line, sizeof(line), cents, strobe);
        }
        (void)draw_text(canvas, theme->regular_font, 80, strings ? 57 : 62, line, GP100_TEXT_ALIGN_CENTER,
                        far ? theme->far_marker_rgb565 : cents_colour(theme, cents),
                        theme->background_rgb565);
        if (strobe) {
            draw_strobe(canvas, theme, meter_y, true, model->strobe, cents);
        } else {
            draw_meter(canvas, theme, meter_y, true, cents);
        }
    }

    if (strings) {
        draw_strings(canvas, model, tuning, theme, 100);
        return gp100_hint_draw(canvas, theme->regular_font, 3, 119, 154u, 
                               model->tuning >= GP100_TUNER_OWN_FIRST ? "[FS] string  Q2 note" : "[FS] string  [EDIT] menu",
                               theme->foreground_rgb565, theme->background_rgb565, GP100_UI_MUTED,
                               theme->background_rgb565);
    }
    (void)snprintf(line, sizeof(line), "%s  %u Hz", output_mode_name(model->output_mode),
                   (unsigned)model->reference_hz);
    return draw_text(canvas, theme->regular_font, 156, 120, line, GP100_TEXT_ALIGN_RIGHT,
                     GP100_UI_MUTED, theme->background_rgb565) &&
           gp100_hint_draw(canvas, theme->regular_font, 3, 119, 80u, "[EDIT] menu",
                           theme->foreground_rgb565, theme->background_rgb565, GP100_UI_MUTED,
                           theme->background_rgb565);
}
