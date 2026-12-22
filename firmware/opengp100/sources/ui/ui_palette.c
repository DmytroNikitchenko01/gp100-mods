#include "ui_palette.h"

#include "storage/preset_record.h"

#include <string.h>

/* The app looks for this string to know the build takes a theme from the update file. */
__attribute__((used)) const char gp100_screen_theme_marker[] = "GP100-SCREEN-THEME-1";

uint16_t gp100_ui_colors[GP100_UI_COLOR_COUNT] = {
    [GP100_UI_COLOR_BACKGROUND]   = GP100_UI_RGB565(20, 23, 27),
    [GP100_UI_COLOR_FOREGROUND]   = GP100_UI_RGB565(246, 244, 235),
    [GP100_UI_COLOR_PANEL]        = GP100_UI_RGB565(37, 43, 49),
    [GP100_UI_COLOR_CONTROL]      = GP100_UI_RGB565(48, 56, 64),
    [GP100_UI_COLOR_TRACK]        = GP100_UI_RGB565(68, 77, 85),
    [GP100_UI_COLOR_MUTED]        = GP100_UI_RGB565(151, 161, 169),
    [GP100_UI_COLOR_ACCENT]       = GP100_UI_RGB565(252, 192, 94),
    [GP100_UI_COLOR_SUCCESS]      = GP100_UI_RGB565(147, 222, 168),
    [GP100_UI_COLOR_DANGER]       = GP100_UI_RGB565(255, 128, 115),
    [GP100_UI_COLOR_PLAYBACK]     = GP100_UI_RGB565(136, 197, 243),
    [GP100_UI_COLOR_MODE_PLAY]    = GP100_UI_RGB565(147, 222, 168),
    [GP100_UI_COLOR_MODE_EDIT]    = GP100_UI_RGB565(110, 175, 240),
    [GP100_UI_COLOR_MODE_CHAIN]   = GP100_UI_RGB565(250, 155, 60),
    [GP100_UI_COLOR_MODE_PICKER]  = GP100_UI_RGB565(190, 150, 235),
    [GP100_UI_COLOR_MODE_SAVE]    = GP100_UI_RGB565(255, 110, 100),
    [GP100_UI_COLOR_MODE_GLOBAL]  = GP100_UI_RGB565(170, 180, 190),
    [GP100_UI_COLOR_MODE_TUNER]   = GP100_UI_RGB565(245, 225, 100),
    [GP100_UI_COLOR_MODE_DRUM]    = GP100_UI_RGB565(235, 163, 199),
    [GP100_UI_COLOR_MODE_LOOPER]  = GP100_UI_RGB565(115, 213, 194),
    [GP100_UI_COLOR_IN_TUNE_ZONE] = GP100_UI_RGB565(34, 70, 48),
    [GP100_UI_COLOR_SELECTION]    = GP100_UI_RGB565(255, 76, 76)
};

bool gp100_ui_theme_load(const uint8_t *stored, size_t bytes)
{
    if (*(const volatile char *)gp100_screen_theme_marker != 'G' ||      /* a real read keeps the marker in the image */
        stored == NULL || bytes < GP100_UI_THEME_BYTES || memcmp(stored, "T1", 2u) != 0) {
        return false;
    }
    const uint8_t *check = stored + GP100_UI_THEME_BYTES - 4u;
    const uint32_t crc = (uint32_t)check[0] | ((uint32_t)check[1] << 8) |
                         ((uint32_t)check[2] << 16) | ((uint32_t)check[3] << 24);
    if (gp100_crc32(stored, GP100_UI_THEME_BYTES - 4u) != crc) {
        return false;
    }
    for (size_t i = 0u; i < GP100_UI_COLOR_COUNT; ++i) {
        gp100_ui_colors[i] = (uint16_t)(stored[2u + i * 2u] | ((uint16_t)stored[3u + i * 2u] << 8));
    }
    return true;
}
