#ifndef GP100_LOOP_DRUMS_MENU_H
#define GP100_LOOP_DRUMS_MENU_H

/* The LOOP + DRUMS menu: one EDIT menu for the Looper and the Drum screen, so the
 * settings that link the two live in one place. Every change is stored in the settings
 * record right away (saved like the other global settings, no SAVE press). */

#include "ui/render/display_text.h"
#include "storage/settings_record.h"
#include "ui/ui_model.h"

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef enum gp100_loop_drums_row {
    GP100_LOOP_DRUMS_ROW_TEMPO = 0,   /* 0 = the drums' own BPM, 1 = the patch BPM */
    GP100_LOOP_DRUMS_ROW_COUNT_IN,    /* 0 off, 1 one bar before recording */
    GP100_LOOP_DRUMS_ROW_AFTER_REC,   /* 0 play, 1 overdub */
    GP100_LOOP_DRUMS_ROW_SYNC,        /* 0 off, 1 1/4, 2 1/8, 3 1/16 */
    GP100_LOOP_DRUMS_ROW_DRUM_BAR,    /* 0 show, 1 hide (stored as 2) */
    GP100_LOOP_DRUMS_ROW_EDIT_TONE,   /* opens the signal chain */
    GP100_LOOP_DRUMS_ROWS
} gp100_loop_drums_row_t;

typedef struct gp100_loop_drums_menu {
    bool open;
    uint8_t selected;
} gp100_loop_drums_menu_t;

typedef enum gp100_loop_drums_menu_result {
    GP100_LOOP_DRUMS_MENU_INVALID = -1,
    GP100_LOOP_DRUMS_MENU_UNHANDLED = 0,  /* not for the menu: the screen handles it */
    GP100_LOOP_DRUMS_MENU_SWALLOWED,      /* taken by the menu, nothing changed */
    GP100_LOOP_DRUMS_MENU_VIEW,           /* moved, opened or closed: redraw */
    GP100_LOOP_DRUMS_MENU_SETTINGS,       /* a stored value changed */
    GP100_LOOP_DRUMS_MENU_EDIT_TONE       /* closed; go to the signal chain */
} gp100_loop_drums_menu_result_t;

/* What the menu shows. */
typedef struct gp100_loop_drums_menu_view {
    bool open;
    uint8_t selected;
    uint8_t value[GP100_LOOP_DRUMS_ROW_EDIT_TONE];   /* per row, from the settings */
    uint16_t patch_bpm;
    uint16_t drum_bpm;      /* the drums' own BPM setting */
    bool drums_on;
    bool tempo_global;      /* Global tempo is on: the drums always follow it */
} gp100_loop_drums_menu_view_t;

typedef struct gp100_loop_drums_menu_theme {
    const gp100_bitmap_font_t *regular_font;
    const gp100_bitmap_font_t *small_font;
    uint16_t background_rgb565;
    uint16_t foreground_rgb565;
    uint16_t panel_rgb565;
    uint16_t control_rgb565;
    uint16_t accent_rgb565;
    uint16_t top_rgb565;    /* the colour of the screen the menu was opened from */
} gp100_loop_drums_menu_theme_t;

/* Stored value of one row (0 if unset or out of range). */
uint8_t gp100_loop_drums_menu_value(const gp100_settings_record_t *settings, uint8_t row);

/* Step one row: by +1/-1, wrapping (PARA press) or stopping at the ends (knobs).
 * Stores the value and refreshes the CRC. Returns false for Edit tone or a bad row. */
bool gp100_loop_drums_menu_step(gp100_settings_record_t *settings, uint8_t row,
                                int direction, bool wrap);

/* An event while the menu is open (EDIT release on the screen opens it). PARA turns pick
 * the row, PARA press steps the value, a quick knob steps it either way, EXIT/EDIT close.
 * Footswitches and other buttons are UNHANDLED. */
gp100_loop_drums_menu_result_t gp100_loop_drums_menu_handle(
    gp100_loop_drums_menu_t *menu,
    gp100_settings_record_t *settings,
    const gp100_ui_control_event_t *decoded);

void gp100_loop_drums_menu_view_from_settings(
    gp100_loop_drums_menu_view_t *view,
    const gp100_loop_drums_menu_t *menu,
    const gp100_settings_record_t *settings,
    uint16_t patch_bpm,
    bool drums_on);

/* Draws the whole screen below the mode chip. */
bool gp100_loop_drums_menu_draw(gp100_display_canvas_t *canvas,
                                const gp100_loop_drums_menu_view_t *view,
                                const gp100_loop_drums_menu_theme_t *theme);

#ifdef __cplusplus
}
#endif

#endif
