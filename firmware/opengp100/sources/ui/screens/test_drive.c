#include "ui/screens/test_drive.h"

#include "assets/ui/test_drive_art.h"
#include "audio/engine/car_engine.h"
#include "ui/ui_geometry.h"

#include <math.h>
#include <string.h>

#define PUFFS 36u
#define PUFF_LIFE 34
#define FINE 128.0f
#define SCENE_Y 16
#define SMOKE_FLOOR 112.0f
#define RGB(r, g, b) ((uint16_t)((((r) >> 3) << 11) | (((g) >> 2) << 5) | ((b) >> 3)))

/* Places and speeds in 1/128 pixel. */
typedef struct puff {
    int16_t x, y, vx, vy;
    uint8_t age, size;                   /* size 0: free */
} puff_t;

typedef enum drive_state {
    DRIVE_PARKED = 0,
    DRIVE_RUNNING,
    DRIVE_LEARNED                        /* started and stopped once */
} drive_state_t;

static struct {
    drive_state_t state;
    unsigned revs;                       /* how often the pedal went from heel to toe */
    bool toe;
    uint32_t frame, random;
    puff_t puffs[PUFFS];
} s __attribute__((section(".sdram_bss"), aligned(4)));     /* the DTCM is nearly full */

static const struct { uint8_t x, y; } s_pipes[4] = {{41u, 85u}, {50u, 86u}, {71u, 89u}, {80u, 89u}};

static float chance(void)
{
    s.random = s.random * 1664525u + 1013904223u;
    return (float)(s.random >> 8) * (1.0f / 16777216.0f);
}

void gp100_test_drive_open(void)
{
    memset(&s, 0, sizeof(s));
    s.random = 7u;
    gp100_car_engine_switch(false);
    gp100_car_engine_mute_guitar(true);
}

void gp100_test_drive_close(void)
{
    gp100_car_engine_switch(false);
    gp100_car_engine_mute_guitar(false);
}

void gp100_test_drive_press(void)
{
    const bool start = s.state != DRIVE_RUNNING;
    s.state = start ? DRIVE_RUNNING : DRIVE_LEARNED;
    s.revs = 0u;
    s.toe = true;                        /* the foot is down now: the first rev counts from the heel */
    gp100_car_engine_switch(start);
}

static void add_puff(size_t pipe, float strength)
{
    for (size_t i = 0u; i < PUFFS; ++i) {
        puff_t *p = &s.puffs[i];
        if (p->size == 0u) {
            p->x = (int16_t)((s_pipes[pipe].x - 1) * 128);
            p->y = (int16_t)((s_pipes[pipe].y + 3) * 128);
            p->vx = (int16_t)(FINE * (-1.4f - chance() * (0.7f + strength) - (pipe > 1u ? 0.5f : 0.0f)));
            p->vy = (int16_t)(FINE * (1.3f + chance() * 0.5f));
            p->age = 0u;
            p->size = (uint8_t)(FINE * (0.6f + chance() * 0.5f));
            return;
        }
    }
}

void gp100_test_drive_tick(uint16_t position)
{
    gp100_car_engine_set_pedal((float)position / 255.0f);
    ++s.frame;
    if (s.state == DRIVE_RUNNING && !gp100_car_engine_cranking()) {
        if (position < 64u) {
            s.toe = false;
        } else if (position > 190u && !s.toe) {
            s.toe = true;
            ++s.revs;
        }
    }
    const float rpm = gp100_car_engine_rpm();
    if (s.state == DRIVE_RUNNING && rpm > 600.0f) {
        const float load = rpm / GP100_CAR_ENGINE_MAX_RPM;
        for (size_t i = 0u; i < 4u; ++i) {
            if (chance() < 0.04f + 0.3f * load) {
                add_puff(i, load);
            }
        }
    }
    for (size_t i = 0u; i < PUFFS; ++i) {
        puff_t *p = &s.puffs[i];
        if (p->size == 0u) {
            continue;
        }
        p->x = (int16_t)(p->x + p->vx);
        p->y = (int16_t)(p->y + p->vy);
        ++p->age;
        p->vx = (int16_t)(p->vx * 0.95f);
        p->vy = (int16_t)(p->vy * 0.88f - FINE * (0.02f + 0.011f * (float)p->age));
        if (p->age >= PUFF_LIFE) {
            p->size = 0u;
        }
    }
}

static void disc(gp100_display_canvas_t *canvas, float x, float y, float r, uint16_t color)
{
    const int top = (int)ceilf(y - r);
    const int bottom = (int)floorf(y + r);
    for (int row = top; row <= bottom; ++row) {
        const float dy = (float)row - y;
        const float inside = r * r - dy * dy;
        if (inside <= 0.0f) {
            continue;
        }
        const float half = sqrtf(inside);
        const int left = (int)ceilf(x - half);
        const int right = (int)floorf(x + half);
        if (right >= left && right >= 0 && row >= SCENE_Y) {
            (void)gp100_display_fill_rect(canvas, left, row, (uint16_t)(right - left + 1), 1u, color);
        }
    }
}

static void draw_picture(gp100_display_canvas_t *canvas, const gp100_test_drive_picture_t *picture, int shift)
{
    const uint8_t *run = picture->runs;
    unsigned x = 0u;
    unsigned y = 0u;

    while (y < picture->height) {
        const uint8_t color = *run & 127u;
        unsigned left = *run++ > 127u ? *run++ : 1u;
        while (left != 0u) {
            const unsigned room = picture->width - x;
            const unsigned part = left < room ? left : room;
            if (color != 0u) {
                (void)gp100_display_fill_rect(canvas, (int32_t)(picture->x + x), (int32_t)(picture->y + y) + shift,
                                              (uint16_t)part, 1u, gp100_test_drive_palette[color]);
            }
            left -= part;
            x += part;
            if (x == picture->width) {
                x = 0u;
                if (++y == picture->height) {
                    break;
                }
            }
        }
    }
}

static void draw_smoke(gp100_display_canvas_t *canvas)
{
    /* Layer by layer, so that the puffs melt into one cloud: outline, shade, and three lights. */
    static const struct { float scale, grow, offset; uint16_t color; } layers[] = {
        {1.00f, 1.0f, 0.00f, RGB(112, 74, 122)},
        {1.00f, 0.0f, 0.00f, RGB(186, 146, 176)},
        {0.84f, 0.0f, 0.16f, RGB(232, 204, 212)},
        {0.62f, 0.0f, 0.30f, RGB(252, 234, 224)},
        {0.34f, 0.0f, 0.46f, RGB(255, 252, 242)},
    };
    for (size_t layer = 0u; layer < sizeof(layers) / sizeof(layers[0]); ++layer) {
        for (size_t i = 0u; i < PUFFS; ++i) {
            const puff_t *p = &s.puffs[i];
            if (p->size == 0u) {
                continue;
            }
            const float age = (float)p->age;
            const float at_y = (float)p->y / FINE;
            float r = (1.3f + 10.0f * (age / (age + 11.0f))) * (float)p->size / FINE;
            if (p->age > 22u) {
                r *= ((float)PUFF_LIFE - age) / (float)(PUFF_LIFE - 22);
            }
            const float lowest = SMOKE_FLOOR - r;
            const float y = at_y < lowest ? at_y : lowest;
            const float drawn = r * layers[layer].scale + layers[layer].grow;
            if (drawn >= 0.8f) {
                disc(canvas, (float)p->x / FINE + r * layers[layer].offset * 0.6f, y - r * layers[layer].offset, drawn,
                     layers[layer].color);
            }
        }
    }
}

static const char *title(void)
{
    if (s.state == DRIVE_PARKED) {
        return "Press hard to start";
    }
    if (s.state == DRIVE_LEARNED) {
        return (s.frame / 50u) % 2u == 0u ? "A wah works the same" : "Press hard: on / off";
    }
    if (gp100_car_engine_cranking()) {
        return "Vrrm... vrrm!";
    }
    return s.revs < 3u ? "Rock it to rev" : "Press hard again: off";
}

bool gp100_test_drive_render(gp100_display_canvas_t *canvas, const gp100_bitmap_font_t *font,
                             const gp100_bitmap_font_t *small_font)
{
    const uint16_t ink = RGB(24, 16, 40);
    const float rpm = gp100_car_engine_rpm();
    const bool running = s.state == DRIVE_RUNNING;
    const bool lit = running && (rpm > 4700.0f || gp100_car_engine_cranking());
    const int shake = running && rpm > 150.0f && (s.frame & 1u) != 0u ? -1 : 0;

    if (canvas == NULL || font == NULL || small_font == NULL || canvas->width < GP100_UI_LOGICAL_WIDTH ||
        canvas->height < GP100_UI_LOGICAL_HEIGHT) {
        return false;
    }
    draw_picture(canvas, &gp100_test_drive_scene, 0);
    draw_picture(canvas, &gp100_test_drive_car, shake);
    if (lit) {
        draw_picture(canvas, &gp100_test_drive_lights, shake);
    }
    draw_smoke(canvas);

    (void)gp100_display_fill_rect(canvas, 0, 0, GP100_UI_LOGICAL_WIDTH, 16u, ink);
    const gp100_text_style_t heading = {RGB(255, 222, 90), ink, GP100_TEXT_ALIGN_CENTER, true};
    const gp100_text_style_t label = {RGB(240, 234, 244), ink, GP100_TEXT_ALIGN_LEFT, true};
    (void)gp100_display_fill_rect(canvas, 3, 114, 154u, 12u, RGB(200, 190, 214));
    (void)gp100_display_fill_rect(canvas, 4, 115, 152u, 10u, ink);
    const int bars = (int)(rpm / GP100_CAR_ENGINE_MAX_RPM * 20.0f + 0.5f);
    for (int i = 0; i < 20; ++i) {
        const uint16_t color = i >= bars ? RGB(56, 46, 76) : i < 13 ? RGB(90, 220, 110)
                             : i < 17 ? RGB(255, 206, 50) : RGB(255, 60, 60);
        (void)gp100_display_fill_rect(canvas, 35 + i * 6, 117, 5u, 6u, color);
    }
    uint16_t width;
    uint16_t height;
    if (!gp100_display_measure_text(font, title(), &width, &height)) {
        return false;
    }
    if (width > GP100_UI_LOGICAL_WIDTH - 4u) {
        font = small_font;
        (void)gp100_display_measure_text(font, title(), &width, &height);
    }
    const int title_y = (16 - (int)height) / 2;
    (void)gp100_display_measure_text(small_font, "RPM", &width, &height);
    return gp100_display_draw_text(canvas, font, 80, title_y, title(), &heading) &&
           gp100_display_draw_text(canvas, small_font, 8, 120 - (int)height / 2, "RPM", &label);
}
