#include "preset_reorder_screen.h"

#include "play_screen.h"
#include "storage/preset_order.h"
#include "ui/ui_palette.h"

bool gp100_preset_reorder_render(gp100_display_canvas_t *canvas,
                                  const gp100_preset_reorder_t *state,
                                  gp100_preset_name_loader_t load_name,
                                  const gp100_bitmap_font_t *font)
{
    enum { visible_rows = 5, row_height = 15, list_top = 22 };
    if (canvas == NULL || state == NULL || font == NULL ||
        canvas->width < GP100_UI_LOGICAL_WIDTH ||
        canvas->height < GP100_UI_LOGICAL_HEIGHT ||
        state->cursor >= GP100_USER_PRESETS || state->from >= GP100_USER_PRESETS) {
        return false;
    }

    const gp100_text_style_t heading = {
        GP100_UI_FOREGROUND, GP100_UI_BACKGROUND, GP100_TEXT_ALIGN_CENTER, true
    };
    (void)gp100_display_fill_rect(canvas, 0, 0, GP100_UI_LOGICAL_WIDTH,
                                  GP100_UI_LOGICAL_HEIGHT, GP100_UI_BACKGROUND);
    if (!gp100_display_draw_text(canvas, font, 80, 7, "REORDER PRESETS", &heading)) {
        return false;
    }

    uint16_t first = state->cursor > visible_rows / 2
        ? (uint16_t)(state->cursor - visible_rows / 2) : 0u;
    if (first > GP100_USER_PRESETS - visible_rows) {
        first = GP100_USER_PRESETS - visible_rows;
    }
    for (uint16_t row = 0u; row < visible_rows; ++row) {
        const uint16_t position = first + row;
        const uint16_t source = state->moving
            ? gp100_preset_order_move_position(position, state->cursor, state->from)
            : position;
        const bool selected = state->cursor == position;
        const bool picked = selected && state->moving;
        const int32_t y = list_top + row * row_height;
        const gp100_text_style_t style = {
            picked ? GP100_UI_BACKGROUND : selected ? GP100_UI_ACCENT : GP100_UI_FOREGROUND,
            picked ? GP100_UI_ACCENT : selected ? GP100_UI_PANEL : GP100_UI_BACKGROUND,
            GP100_TEXT_ALIGN_LEFT, true
        };
        char code[GP100_PRESET_CODE_SIZE];
        char name[GP100_PRESET_NAME_SIZE + 1u] = "Empty";

        if (load_name != NULL) {
            load_name(source, name);
        }
        (void)gp100_display_fill_rect(canvas, 5, y, 150u, row_height - 1u,
                                      style.background_rgb565);
        if (!gp100_play_screen_patch_code(position, code) ||
            !gp100_display_draw_text(canvas, font, 11, y + 3, code, &style) ||
            !gp100_display_draw_text(canvas, font, 42, y + 3, name, &style)) {
            return false;
        }
    }

    if (state->save_failed &&
        !gp100_display_draw_text(canvas, font, 80, 100, "Save failed", &heading)) {
        return false;
    }
    return gp100_display_draw_text(canvas, font, 80, 114,
        state->moving ? "PARA Drop   EXIT Cancel" : "PARA Pick   EXIT Back", &heading);
}
