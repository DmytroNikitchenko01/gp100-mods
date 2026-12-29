/* Knob boxes grow for long text, over empty columns only (fit_box in ui/render/knob_ui.c). */
#include "assets/ui/development_font.h"
#include "ui/render/knob_ui.h"
#include "ui/ui_geometry.h"

#include <stdio.h>
#include <string.h>

#define CHECK(condition) do { if (!(condition)) { fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #condition); return 1; } } while (0)

enum { kBox = 0x1111, kLabel = 0x2222, kValue = 0x3333, kAccent = 0x4444, kTrack = 0x5555 };

static uint16_t pixels[GP100_UI_LOGICAL_WIDTH * GP100_UI_LOGICAL_HEIGHT];
static const char *const kShort = "Gain";
static const char *const kLong = "WWWWWWWWWWWWWWWWWWWWWW";      /* wider than the screen */

/* The first and one past the last pixel of the box that was drawn (its top row has no text). */
static int draw(size_t column, unsigned columns, const char *value, float ratio, int *left, int *right)
{
    const gp100_knob_style_t style = {gp100_development_font_5x7(), kBox, kLabel, kValue, kAccent, kTrack};
    gp100_display_canvas_t canvas;

    memset(pixels, 0, sizeof(pixels));
    CHECK(gp100_display_canvas_init(&canvas, pixels, GP100_UI_LOGICAL_WIDTH, GP100_UI_LOGICAL_HEIGHT,
                                    GP100_UI_LOGICAL_WIDTH));
    CHECK(gp100_knob_box_draw(&canvas, &style, column, columns, kShort, value, ratio));
    *left = -1;
    *right = -1;
    for (int x = 0; x < (int)GP100_UI_LOGICAL_WIDTH; ++x) {
        if (pixels[GP100_KNOB_BOX_Y * GP100_UI_LOGICAL_WIDTH + x] != 0u) {
            *left = *left < 0 ? x : *left;
            *right = x + 1;
        }
    }
    return 0;
}

int main(void)
{
    int left, right;

    for (size_t column = 0u; column < GP100_KNOB_COLUMNS; ++column) {
        const int own = gp100_knob_box_left(column);
        for (unsigned others = 0u; others < 8u; ++others) {
            const unsigned columns = others | (1u << column);
            const bool free_before = column > 0u && (columns & (1u << (column - 1u))) == 0u;
            const bool free_after = column < 2u && (columns & (1u << (column + 1u))) == 0u;

            CHECK(draw(column, columns, "50", -1.0f, &left, &right) == 0);
            CHECK(left == own && right == own + 50);                        /* short text: as before */
            CHECK(draw(column, columns, kLong, -1.0f, &left, &right) == 0);
            CHECK(left >= 0 && right <= (int)GP100_UI_LOGICAL_WIDTH);
            CHECK(left <= own && right >= own + 50);
            CHECK((left < own) == free_before && (right > own + 50) == free_after);
        }
    }
    /* A column with a box is never covered. */
    CHECK(draw(1u, 2u, kLong, -1.0f, &left, &right) == 0 && right - left > 130 && left + right == 160);
    CHECK(draw(0u, 5u, kLong, -1.0f, &left, &right) == 0);
    const int first_right = right;
    CHECK(draw(2u, 5u, kLong, -1.0f, &left, &right) == 0 && first_right < left);

    /* The bar is as wide as the box. */
    for (size_t i = 0u; i < 2u; ++i) {
        unsigned filled = 0u;
        CHECK(draw(1u, 2u, i == 0u ? "50" : kLong, 1.0f, &left, &right) == 0);
        for (int x = 0; x < (int)GP100_UI_LOGICAL_WIDTH; ++x) {
            filled += pixels[(GP100_KNOB_BOX_Y + 18) * GP100_UI_LOGICAL_WIDTH + x] == kAccent;
        }
        CHECK(filled == (unsigned)(right - left - 6));
    }
    return 0;
}
