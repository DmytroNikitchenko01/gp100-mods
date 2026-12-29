#ifndef GP100_LOOPER_SCREEN_H
#define GP100_LOOPER_SCREEN_H

#include "ui/render/display_text.h"
#include "looper/looper_engine.h"
#include "ui/screens/loop_drums_menu.h"
#include "storage/settings_record.h"
#include "ui/ui_geometry.h"
#include "ui/ui_model.h"

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef enum gp100_looper_drum_bar {
    GP100_LOOPER_DRUM_BAR_AUTO = 0,   /* old value, shown like Show */
    GP100_LOOPER_DRUM_BAR_SHOW,
    GP100_LOOPER_DRUM_BAR_HIDE
} gp100_looper_drum_bar_t;

typedef struct gp100_looper_screen_snapshot {
    const gp100_looper_engine_t *engine;
    const char *preset_name;
    uint16_t logical_preset_index;
    bool clear_feedback;
    /* From the settings and the UI (zero = bar Auto, no tempo shown, menu closed). */
    uint8_t drum_bar;           /* gp100_looper_drum_bar_t */
    bool drums_on;
    bool drums_in;              /* DRUM: the drums are part of the loop */
    uint16_t tempo_bpm;         /* the drums' tempo, shown on the preset line (0 = none) */
    bool tempo_from_patch;      /* orange = the patch BPM, pink = the drums' own */
    bool tempo_global;          /* the patch BPM is the global tempo: teal, with a G */
    gp100_loop_drums_menu_view_t menu;   /* the LOOP + DRUMS menu */
} gp100_looper_screen_snapshot_t;

/* Factory encoder order: Quick 1..3 followed by PARA. */
typedef enum gp100_looper_screen_control {
    GP100_LOOPER_SCREEN_RECORD_LEVEL = 0,
    GP100_LOOPER_SCREEN_POSITION,
    GP100_LOOPER_SCREEN_PLAYBACK_LEVEL,
    GP100_LOOPER_SCREEN_PRESET
} gp100_looper_screen_control_t;

typedef enum gp100_looper_footswitch {
    GP100_LOOPER_FOOTSWITCH_RECORD_PLAY = 0,
    GP100_LOOPER_FOOTSWITCH_STOP_CLEAR
} gp100_looper_footswitch_t;

typedef enum gp100_looper_event_result {
    GP100_LOOPER_EVENT_INVALID = -1,
    GP100_LOOPER_EVENT_UNHANDLED = 0,
    GP100_LOOPER_EVENT_SETTINGS_CHANGED,
    GP100_LOOPER_EVENT_PRESET_SELECTED,
    GP100_LOOPER_EVENT_ENGINE_ACTION,
    GP100_LOOPER_EVENT_PAIR_RELEASE_GUARDED,
    GP100_LOOPER_EVENT_DRUM_TOGGLED,
    GP100_LOOPER_EVENT_MODE_CHANGED,
    GP100_LOOPER_EVENT_MENU_CHANGED   /* the EDIT menu opened, closed or moved: redraw only */
} gp100_looper_event_result_t;

typedef struct gp100_looper_screen_theme {
    const gp100_bitmap_font_t *regular_font;
    const gp100_bitmap_font_t *small_font;
    uint16_t background_rgb565;
    uint16_t foreground_rgb565;
    uint16_t panel_rgb565;
    uint16_t control_rgb565;
    uint16_t accent_rgb565;
    uint16_t record_rgb565;
    uint16_t play_rgb565;
    uint16_t track_rgb565;
} gp100_looper_screen_theme_t;

bool gp100_looper_screen_default_theme(
    gp100_looper_screen_theme_t *theme,
    const gp100_bitmap_font_t *regular_font,
    const gp100_bitmap_font_t *small_font);

/* The factory screen uses these exact user-facing state words. */
const char *gp100_looper_screen_status(
    const gp100_looper_screen_snapshot_t *snapshot);

/*
 * Apply one Looper encoder event. Level controls use detent_count for the
 * factory acceleration behavior; PARA always browses one preset per event.
 */
bool gp100_looper_screen_adjust(
    gp100_looper_engine_t *engine,
    gp100_settings_record_t *settings,
    uint16_t *logical_preset_index,
    gp100_looper_screen_control_t control,
    bool increase,
    uint16_t detent_count);

/* Handle the two Looper footswitches; long press is meaningful for clear. */
bool gp100_looper_screen_handle_footswitch(
    gp100_looper_engine_t *engine,
    gp100_looper_footswitch_t footswitch,
    bool long_press,
    bool *changed,
    bool *clear_feedback);

/* The footswitches with all that the LOOP + DRUMS menu adds to them (count-in, After rec), also for the computer. */
typedef enum gp100_looper_button {
    GP100_LOOPER_BUTTON_RECORD_PLAY = 0,
    GP100_LOOPER_BUTTON_STOP,
    GP100_LOOPER_BUTTON_CLEAR,
    GP100_LOOPER_BUTTON_UNDO        /* from the computer only: takes the last overdub back, or brings it back */
} gp100_looper_button_t;
bool gp100_looper_screen_press(gp100_looper_engine_t *engine, const gp100_settings_record_t *settings,
                               gp100_looper_button_t button, bool *clear_feedback);

/* The computer changed the settings: the engine and the drums do what they would do after a change on the screen. */
bool gp100_looper_screen_take_settings(gp100_looper_engine_t *engine, const gp100_settings_record_t *before,
                                       const gp100_settings_record_t *settings, bool *drum_enabled);

/* Apply one raw Looper-mode panel event to caller-owned runtime state. */
gp100_looper_event_result_t gp100_looper_screen_handle_event(
    gp100_looper_engine_t *engine,
    gp100_settings_record_t *settings,
    uint16_t *logical_preset_index,
    bool *drum_enabled,
    gp100_loop_drums_menu_t *menu,
    const gp100_event_t *event,
    bool *pair_release_guard,
    bool *clear_feedback,
    gp100_ui_mode_t *next_mode);

/* Copy the stored LOOP + DRUMS options the engine needs (Sync). Call after loading or changing the settings. */
void gp100_looper_screen_apply_settings(
    gp100_looper_engine_t *engine,
    const gp100_settings_record_t *settings);

/* DRUM in the Looper: true while the drums are part of the loop (saved setting). */
bool gp100_looper_drums_in(const gp100_settings_record_t *settings);

/* Drums follow the loop (like a Boss looper): a new take switches them on (if they are in the
 * loop), STOP / CLEAR / a cancelled count-in off, PLAY from stopped back on. Call after every
 * event and when the looper state may have changed on its own. *last_state is the caller's
 * memory (0 = nothing seen yet). Returns true when *drum_enabled changed. */
bool gp100_looper_screen_follow_drums(const gp100_looper_engine_t *engine,
                                      const gp100_settings_record_t *settings,
                                      uint8_t *last_state,
                                      bool *drum_enabled);

bool gp100_looper_screen_render(
    gp100_display_canvas_t *canvas,
    const gp100_looper_screen_snapshot_t *snapshot,
    const gp100_looper_screen_theme_t *theme);

#ifdef __cplusplus
}
#endif

#endif
