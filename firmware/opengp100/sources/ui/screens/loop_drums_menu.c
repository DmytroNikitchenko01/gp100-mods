#include "loop_drums_menu.h"
#include "ui/ui_palette.h"
#include "ui/render/knob_ui.h"
#include "input/control_input.h"

#include <stddef.h>

static const gp100_settings_field_t row_field[GP100_LOOP_DRUMS_ROW_EDIT_TONE] = {
    GP100_SETTINGS_DRUM_BPM_FROM_PATCH,
    GP100_SETTINGS_DRUM_COUNT_IN,
    GP100_SETTINGS_LOOPER_DUB_AFTER_REC,
    GP100_SETTINGS_LOOPER_SYNC,
    GP100_SETTINGS_LOOPER_DRUM_BAR,
};
static const uint8_t row_count[GP100_LOOP_DRUMS_ROW_EDIT_TONE] = {2u, 2u, 2u, 4u, 2u};

/* Drum bar is stored as 2 = hide (0 and 1 were Auto and Show, both "show" now). */
static int16_t stored_value(uint8_t row, int value)
{
    return row == GP100_LOOP_DRUMS_ROW_DRUM_BAR && value == 1 ? 2 : (int16_t)value;
}

uint8_t gp100_loop_drums_menu_value(const gp100_settings_record_t *settings, uint8_t row)
{
    int16_t value = 0;

    if (settings == NULL || row >= GP100_LOOP_DRUMS_ROW_EDIT_TONE ||
        !gp100_settings_get_i16(settings, row_field[row], &value)) {
        return 0u;
    }
    if (row == GP100_LOOP_DRUMS_ROW_DRUM_BAR) {
        return value == 2 ? 1u : 0u;
    }
    return value >= 0 && value < (int16_t)row_count[row] ? (uint8_t)value : 0u;
}

bool gp100_loop_drums_menu_step(gp100_settings_record_t *settings, uint8_t row,
                                int direction, bool wrap)
{
    if (settings == NULL || row >= GP100_LOOP_DRUMS_ROW_EDIT_TONE) {
        return false;
    }
    const int count = row_count[row];
    int value = (int)gp100_loop_drums_menu_value(settings, row) + (direction < 0 ? -1 : 1);

    if (value < 0) {
        value = wrap ? count - 1 : 0;
    } else if (value >= count) {
        value = wrap ? 0 : count - 1;
    }
    if (!gp100_settings_set_i16(settings, row_field[row], stored_value(row, value))) {
        return false;
    }
    gp100_settings_update_crc(settings);
    return true;
}

gp100_loop_drums_menu_result_t gp100_loop_drums_menu_handle(
    gp100_loop_drums_menu_t *menu,
    gp100_settings_record_t *settings,
    const gp100_ui_control_event_t *decoded)
{
    if (menu == NULL || settings == NULL || decoded == NULL) {
        return GP100_LOOP_DRUMS_MENU_INVALID;
    }
    if (!menu->open) {
        return GP100_LOOP_DRUMS_MENU_UNHANDLED;
    }
    if (menu->selected >= GP100_LOOP_DRUMS_ROWS) {
        menu->selected = 0u;
    }
    if (decoded->kind == GP100_UI_CONTROL_ENCODER) {
        const bool up = decoded->action == GP100_BUTTON_PRESS;

        if (decoded->control == GP100_ENCODER_PARA) {
            if (up && menu->selected + 1u < GP100_LOOP_DRUMS_ROWS) {
                ++menu->selected;
            } else if (!up && menu->selected > 0u) {
                --menu->selected;
            }
            return GP100_LOOP_DRUMS_MENU_VIEW;
        }
        /* Any quick knob changes the selected row, both ways (like the Tuner menu). */
        if (menu->selected == GP100_LOOP_DRUMS_ROW_EDIT_TONE) {
            return GP100_LOOP_DRUMS_MENU_SWALLOWED;
        }
        return gp100_loop_drums_menu_step(settings, menu->selected, up ? 1 : -1, false)
            ? GP100_LOOP_DRUMS_MENU_SETTINGS : GP100_LOOP_DRUMS_MENU_INVALID;
    }
    if (decoded->kind == GP100_UI_CONTROL_BUTTON &&
        (decoded->control == GP100_BUTTON_PARA || decoded->control == GP100_BUTTON_EXIT ||
         decoded->control == GP100_BUTTON_EDIT)) {
        if (decoded->action != GP100_BUTTON_RELEASE) {
            return GP100_LOOP_DRUMS_MENU_SWALLOWED;
        }
        if (decoded->control != GP100_BUTTON_PARA) {
            menu->open = false;
            return GP100_LOOP_DRUMS_MENU_VIEW;
        }
        if (menu->selected == GP100_LOOP_DRUMS_ROW_EDIT_TONE) {
            menu->open = false;
            return GP100_LOOP_DRUMS_MENU_EDIT_TONE;
        }
        return gp100_loop_drums_menu_step(settings, menu->selected, 1, true)
            ? GP100_LOOP_DRUMS_MENU_SETTINGS : GP100_LOOP_DRUMS_MENU_INVALID;
    }
    return GP100_LOOP_DRUMS_MENU_UNHANDLED;
}

void gp100_loop_drums_menu_view_from_settings(
    gp100_loop_drums_menu_view_t *view,
    const gp100_loop_drums_menu_t *menu,
    const gp100_settings_record_t *settings,
    uint16_t patch_bpm,
    bool drums_on)
{
    int16_t drum_bpm = 0;

    if (view == NULL || menu == NULL || settings == NULL) {
        return;
    }
    view->open = menu->open;
    view->selected = menu->selected < GP100_LOOP_DRUMS_ROWS ? menu->selected : 0u;
    for (uint8_t row = 0u; row < GP100_LOOP_DRUMS_ROW_EDIT_TONE; ++row) {
        view->value[row] = gp100_loop_drums_menu_value(settings, row);
    }
    view->patch_bpm = patch_bpm;
    view->drum_bpm = gp100_settings_get_i16(settings, GP100_SETTINGS_DRUM_TEMPO, &drum_bpm) &&
                             drum_bpm > 0 ? (uint16_t)drum_bpm : 0u;
    view->drums_on = drums_on;
    int16_t source = 0;
    view->tempo_global = gp100_settings_get_i16(settings, GP100_SETTINGS_TEMPO_SOURCE, &source) &&
                         source == 1;
}

static bool draw_text(gp100_display_canvas_t *canvas, const gp100_bitmap_font_t *font,
                      int32_t x, int32_t y, const char *text,
                      gp100_text_alignment_t alignment, uint16_t foreground, uint16_t background)
{
    gp100_text_style_t style = {foreground, background, alignment, true};

    return gp100_display_draw_text(canvas, font, x, y, text, &style);
}

/* "Patch 120" / "Drums 100" */
static void tempo_text(char out[12], bool patch, bool global, uint16_t bpm)
{
    const char *word = global ? "Global " : patch ? "Patch " : "Drums ";
    size_t length = 0u;

    while (word[length] != '\0') {
        out[length] = word[length];
        ++length;
    }
    if (bpm >= 100u) out[length++] = (char)('0' + bpm / 100u % 10u);
    if (bpm >= 10u) out[length++] = (char)('0' + bpm / 10u % 10u);
    out[length++] = (char)('0' + bpm % 10u);
    out[length] = '\0';
}

bool gp100_loop_drums_menu_draw(gp100_display_canvas_t *canvas,
                                const gp100_loop_drums_menu_view_t *view,
                                const gp100_loop_drums_menu_theme_t *theme)
{
    static const char *const names[GP100_LOOP_DRUMS_ROWS] = {
        "Tempo", "Count-in", "After rec", "Sync", "Drum bar", "Edit tone"};
    static const char *const count[2] = {"Off", "1 bar"};
    static const char *const after[2] = {"Play", "Overdub"};
    static const char *const sync[4] = {"Off", "1/4", "1/8", "1/16"};
    static const char *const bar[2] = {"Show", "Hide"};
    char tempo[12];

    if (canvas == NULL || view == NULL || theme == NULL ||
        theme->regular_font == NULL || theme->small_font == NULL) {
        return false;
    }
    const uint8_t *v = view->value;
    const bool from_patch = v[GP100_LOOP_DRUMS_ROW_TEMPO] == 1u || view->tempo_global;
    const bool count_in = v[GP100_LOOP_DRUMS_ROW_COUNT_IN] == 1u;
    const uint8_t grid = v[GP100_LOOP_DRUMS_ROW_SYNC];
    /* Sync needs the drums' beat. */
    const bool sync_idle = grid != 0u && !view->drums_on;
    const uint8_t selected = view->selected < GP100_LOOP_DRUMS_ROWS ? view->selected : 0u;
    const char *help;

    tempo_text(tempo, from_patch, view->tempo_global, from_patch ? view->patch_bpm : view->drum_bpm);
    const char *values[GP100_LOOP_DRUMS_ROWS] = {
        tempo, count[count_in ? 1 : 0], after[v[GP100_LOOP_DRUMS_ROW_AFTER_REC] & 1u],
        sync[grid & 3u], bar[v[GP100_LOOP_DRUMS_ROW_DRUM_BAR] & 1u], ">"};

    switch (selected) {
    case GP100_LOOP_DRUMS_ROW_TEMPO:
        help = view->tempo_global ? "Global BPM (Global menu)" : from_patch ? "Drums + FX share BPM" : "Drums ignore patch BPM"; break;
    case GP100_LOOP_DRUMS_ROW_COUNT_IN:
        help = count_in ? "One bar of clicks first" : "Rec starts at once"; break;
    case GP100_LOOP_DRUMS_ROW_AFTER_REC:
        help = v[GP100_LOOP_DRUMS_ROW_AFTER_REC] ? "Ends rec, starts overdub" : "Ends rec, loop plays";
        break;
    case GP100_LOOP_DRUMS_ROW_SYNC:
        help = sync_idle ? "Needs the drums (DRUM)"
               : grid != 0u ? "First loop snaps to beat" : "Loop length is free";
        break;
    case GP100_LOOP_DRUMS_ROW_DRUM_BAR:
        help = v[GP100_LOOP_DRUMS_ROW_DRUM_BAR] ? "DRUM row hidden" : "DRUM row on the screen"; break;
    default:
        help = "Open the signal chain"; break;
    }
    /* The whole screen: the screen's own top label would run into the wide chip. */
    (void)gp100_display_fill_rect(canvas, 0, 0, 160u, 128u, theme->background_rgb565);
    (void)gp100_display_fill_rect(canvas, 2, 17, 156u, 99u, theme->panel_rgb565);
    (void)gp100_display_fill_rect(canvas, 2, 17, 156u, 2u, theme->top_rgb565);
    for (uint8_t row = 0u; row < GP100_LOOP_DRUMS_ROWS; ++row) {
        const int32_t y = 23 + (int32_t)row * 13;
        const bool current = row == selected;
        const uint16_t background = current ? theme->control_rgb565 : theme->panel_rgb565;
        const uint16_t value_color = row == GP100_LOOP_DRUMS_ROW_SYNC && sync_idle ? GP100_UI_MUTED
                                     : current ? theme->accent_rgb565 : GP100_UI_MUTED;

        if (current) {
            (void)gp100_display_fill_rect(canvas, 5, y - 2, 150u, 13u, theme->control_rgb565);
        }
        if (row == GP100_LOOP_DRUMS_ROW_EDIT_TONE) {
            (void)gp100_display_draw_line(canvas, 6, y - 3, 153, y - 3, theme->control_rgb565);
        }
        if (!draw_text(canvas, theme->regular_font, 9, y, names[row], GP100_TEXT_ALIGN_LEFT,
                       current ? theme->accent_rgb565 : theme->foreground_rgb565, background) ||
            !draw_text(canvas, theme->regular_font, 151, y, values[row], GP100_TEXT_ALIGN_RIGHT,
                       value_color, background)) {
            return false;
        }
    }
    return draw_text(canvas, theme->small_font, 80, 102, help, GP100_TEXT_ALIGN_CENTER,
                     GP100_UI_MUTED, theme->panel_rgb565) &&
           gp100_hint_draw(canvas, theme->small_font, 3, 120, 154u,
                           selected == GP100_LOOP_DRUMS_ROW_EDIT_TONE
                               ? "[PARA] open  [EXIT] back" : "[PARA] change  [EXIT] back",
                           theme->foreground_rgb565, theme->background_rgb565, GP100_UI_MUTED,
                           theme->background_rgb565);
}
