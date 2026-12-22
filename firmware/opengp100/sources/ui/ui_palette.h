#ifndef GP100_UI_PALETTE_H
#define GP100_UI_PALETTE_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* GP100_UI_ASSET_REPLACEMENT: shared colors and effect-family accents. */
#define GP100_UI_RGB565(r, g, b) \
    ((((r) & 0xf8u) << 8) | (((g) & 0xfcu) << 3) | ((b) >> 3))

/* The colors of a theme. The app writes them in this order (themes.py): only ever append. */
typedef enum gp100_ui_color {
    GP100_UI_COLOR_BACKGROUND = 0,
    GP100_UI_COLOR_FOREGROUND,
    GP100_UI_COLOR_PANEL,
    GP100_UI_COLOR_CONTROL,
    GP100_UI_COLOR_TRACK,
    GP100_UI_COLOR_MUTED,
    GP100_UI_COLOR_ACCENT,
    GP100_UI_COLOR_SUCCESS,
    GP100_UI_COLOR_DANGER,
    GP100_UI_COLOR_PLAYBACK,
    /* One accent per mode, shown as a chip with the mode name in the top right corner of every screen. */
    GP100_UI_COLOR_MODE_PLAY,
    GP100_UI_COLOR_MODE_EDIT,
    GP100_UI_COLOR_MODE_CHAIN,
    GP100_UI_COLOR_MODE_PICKER,
    GP100_UI_COLOR_MODE_SAVE,
    GP100_UI_COLOR_MODE_GLOBAL,
    GP100_UI_COLOR_MODE_TUNER,
    GP100_UI_COLOR_MODE_DRUM,
    GP100_UI_COLOR_MODE_LOOPER,
    GP100_UI_COLOR_IN_TUNE_ZONE,        /* the band around the middle of the tuner's scale */
    GP100_UI_COLOR_SELECTION,           /* the frame of the selected effect */
    GP100_UI_COLOR_COUNT
} gp100_ui_color_t;

extern uint16_t gp100_ui_colors[GP100_UI_COLOR_COUNT];

#define GP100_UI_BACKGROUND gp100_ui_colors[GP100_UI_COLOR_BACKGROUND]
#define GP100_UI_FOREGROUND gp100_ui_colors[GP100_UI_COLOR_FOREGROUND]
#define GP100_UI_PANEL      gp100_ui_colors[GP100_UI_COLOR_PANEL]
#define GP100_UI_CONTROL    gp100_ui_colors[GP100_UI_COLOR_CONTROL]
#define GP100_UI_TRACK      gp100_ui_colors[GP100_UI_COLOR_TRACK]
#define GP100_UI_MUTED      gp100_ui_colors[GP100_UI_COLOR_MUTED]
#define GP100_UI_ACCENT     gp100_ui_colors[GP100_UI_COLOR_ACCENT]
#define GP100_UI_SUCCESS    gp100_ui_colors[GP100_UI_COLOR_SUCCESS]
#define GP100_UI_DANGER     gp100_ui_colors[GP100_UI_COLOR_DANGER]
#define GP100_UI_PLAYBACK   gp100_ui_colors[GP100_UI_COLOR_PLAYBACK]

#define GP100_UI_MODE_PLAY_COLOR    gp100_ui_colors[GP100_UI_COLOR_MODE_PLAY]
#define GP100_UI_MODE_EDIT_COLOR    gp100_ui_colors[GP100_UI_COLOR_MODE_EDIT]
#define GP100_UI_MODE_CHAIN_COLOR   gp100_ui_colors[GP100_UI_COLOR_MODE_CHAIN]
#define GP100_UI_MODE_PICKER_COLOR  gp100_ui_colors[GP100_UI_COLOR_MODE_PICKER]
#define GP100_UI_MODE_SAVE_COLOR    gp100_ui_colors[GP100_UI_COLOR_MODE_SAVE]
#define GP100_UI_MODE_GLOBAL_COLOR  gp100_ui_colors[GP100_UI_COLOR_MODE_GLOBAL]
#define GP100_UI_MODE_TUNER_COLOR   gp100_ui_colors[GP100_UI_COLOR_MODE_TUNER]
#define GP100_UI_MODE_DRUM_COLOR    gp100_ui_colors[GP100_UI_COLOR_MODE_DRUM]
#define GP100_UI_MODE_LOOPER_COLOR  gp100_ui_colors[GP100_UI_COLOR_MODE_LOOPER]
#define GP100_UI_IN_TUNE_ZONE       gp100_ui_colors[GP100_UI_COLOR_IN_TUNE_ZONE]
#define GP100_UI_SELECTION          gp100_ui_colors[GP100_UI_COLOR_SELECTION]

/* The effects keep their own colors in every theme. */
#define GP100_UI_EFFECT_COLORS { \
    GP100_UI_RGB565(137, 190, 245), GP100_UI_RGB565(243, 141, 122), \
    GP100_UI_RGB565(244, 199, 112), GP100_UI_RGB565(170, 191, 200), \
    GP100_UI_RGB565(231, 164, 118), GP100_UI_RGB565(153, 212, 149), \
    GP100_UI_RGB565(115, 213, 194), GP100_UI_RGB565(198, 167, 237), \
    GP100_UI_RGB565(235, 163, 199) \
}

/* A stored theme: "T1", the colors (RGB565, little-endian), and the CRC-32 of all that. It fills the unused part of the
 * feature flags block (app/feature_flags.h). */
#define GP100_UI_THEME_BYTES (2u + GP100_UI_COLOR_COUNT * 2u + 4u)

/* Take the colors of a stored theme. Without a valid one the built-in colors stay and it returns false. Call it before
 * the renderer is set up: the screens copy the colors. */
bool gp100_ui_theme_load(const uint8_t *stored, size_t bytes);

#ifdef __cplusplus
}
#endif

#endif
