/* EXP Setting > Test Drive: the ways in and out, the toe switch, the titles. The engine itself: test_car_engine.c. */
#include "app/firmware_runtime.h"
#include "assets/ui/development_font.h"
#include "audio/engine/car_engine.h"
#include "ui/firmware_renderer.h"
#include "ui/screens/test_drive.h"
#include "ui/ui_runtime.h"

#include <stdio.h>
#include <string.h>

#define CHECK(condition) do { if (!(condition)) { fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #condition); return 1; } } while (0)
#define SEND(code) CHECK(send(code))

#define PIXELS (GP100_UI_LOGICAL_WIDTH * GP100_UI_LOGICAL_HEIGHT)
#define TITLE_ROWS 16u

static gp100_ui_runtime_t ui;
static gp100_preset_record_t preset;
static gp100_settings_record_t settings;
static gp100_looper_engine_t looper;
static int32_t looper_storage[1024];
static uint32_t updates;
static uint16_t pixels[PIXELS], expected[PIXELS];

static bool send(uint32_t code)
{
    const gp100_event_t event = {.code = code};
    return gp100_ui_runtime_handle_event(&ui, &preset, &settings, &looper, &event, &updates);
}

static uint32_t release(gp100_button_id_t index)
{
    return gp100_button_event_code(index, GP100_BUTTON_RELEASE);
}

static int start(void)
{
    CHECK(gp100_make_development_preset(&preset, "Drive"));
    CHECK(gp100_make_development_settings(&settings));
    CHECK(gp100_looper_init(&looper, looper_storage, sizeof(looper_storage) / sizeof(looper_storage[0]),
                            GP100_LOOPER_PRE_EFFECTS, 90u, 80u));
    CHECK(gp100_ui_runtime_init(&ui, GP100_UI_MODE_GLOBAL, 0u, false, true, &preset, &settings));
    ui.global.menu_item = GP100_GLOBAL_EXPRESSION_SETTING;
    SEND(release(GP100_BUTTON_PARA));
    CHECK(ui.global.view == GP100_GLOBAL_VIEW_EXPRESSION);
    return 0;
}

static bool driving(void)
{
    return ui.mode == GP100_UI_MODE_GLOBAL && ui.global.view == GP100_GLOBAL_VIEW_TEST_DRIVE;
}

static int open_it(void)
{
    CHECK(start() == 0);
    ui.global.expression_item = GP100_EXPRESSION_TEST_DRIVE;
    SEND(release(GP100_BUTTON_PARA));
    CHECK(driving() && gp100_car_engine_active());
    return 0;
}

static void press_toe(void)
{
    gp100_test_drive_press();
}

/* The screen's heading is `title`, in one of the two fonts. */
static bool shows(const char *title)
{
    const gp100_bitmap_font_t *font = gp100_development_font_5x7();
    const uint16_t ink = (uint16_t)(((24 >> 3) << 11) | ((16 >> 2) << 5) | (40 >> 3));
    const gp100_text_style_t heading = {(uint16_t)(((255 >> 3) << 11) | ((222 >> 2) << 5) | (90 >> 3)), ink,
                                        GP100_TEXT_ALIGN_CENTER, true};
    gp100_display_canvas_t canvas, want;
    uint16_t width, height;

    if (!gp100_display_canvas_init(&canvas, pixels, GP100_UI_LOGICAL_WIDTH, GP100_UI_LOGICAL_HEIGHT, GP100_UI_LOGICAL_WIDTH) ||
        !gp100_display_canvas_init(&want, expected, GP100_UI_LOGICAL_WIDTH, GP100_UI_LOGICAL_HEIGHT, GP100_UI_LOGICAL_WIDTH) ||
        !gp100_test_drive_render(&canvas, font, font) ||
        !gp100_display_measure_text(font, title, &width, &height) || width > GP100_UI_LOGICAL_WIDTH) {
        return false;
    }
    (void)gp100_display_fill_rect(&want, 0, 0, GP100_UI_LOGICAL_WIDTH, TITLE_ROWS, ink);
    (void)gp100_display_draw_text(&want, font, 80, (int)(TITLE_ROWS - height) / 2, title, &heading);
    return memcmp(pixels, expected, TITLE_ROWS * GP100_UI_LOGICAL_WIDTH * sizeof(uint16_t)) == 0;
}

static void engine_runs(float seconds)
{
    float audio[2u * 64u];
    for (size_t n = (size_t)(seconds * 44100.0f) / 64u; n != 0u; --n) {
        memset(audio, 0, sizeof(audio));
        gp100_car_engine_add(audio, 64u);
    }
}

static void rock(void)
{
    gp100_test_drive_tick(0u);
    gp100_test_drive_tick(255u);
}

static int test_the_third_row(void)
{
    CHECK(start() == 0);
    for (int i = 0; i < 4; ++i) {
        SEND(gp100_encoder_event_code(GP100_ENCODER_PARA, true, 1u));
    }
    CHECK(ui.global.expression_item == GP100_EXPRESSION_TEST_DRIVE);
    SEND(release(GP100_BUTTON_PARA));
    CHECK(driving());
    SEND(release(GP100_BUTTON_EXIT));
    CHECK(ui.global.view == GP100_GLOBAL_VIEW_EXPRESSION && ui.global.expression_item == GP100_EXPRESSION_TEST_DRIVE);
    engine_runs(0.1f);
    CHECK(!gp100_car_engine_active());                       /* the guitar is back */
    return 0;
}

static int test_offered_after_calibrating(void)
{
    for (int yes = 0; yes < 2; ++yes) {
        CHECK(start() == 0);
        ui.global.expression_item = GP100_EXPRESSION_CALIBRATE;
        SEND(release(GP100_BUTTON_PARA));
        ui.global.expression_calibration.step = GP100_EXPRESSION_CALIBRATE_COMPLETE;
        SEND(release(yes ? GP100_BUTTON_PARA : GP100_BUTTON_EXIT));
        CHECK(driving() == (yes != 0));
        CHECK(yes || (ui.global.view == GP100_GLOBAL_VIEW_EXPRESSION &&
                      ui.global.expression_item == GP100_EXPRESSION_CALIBRATE && !gp100_car_engine_active()));
        if (yes) {
            SEND(release(GP100_BUTTON_EXIT));
            engine_runs(0.1f);
        }
    }
    return 0;
}

static int test_the_toe_switch_and_the_titles(void)
{
    const gp100_preset_record_t *before;
    gp100_preset_record_t copy;

    CHECK(open_it() == 0);
    CHECK(shows("Press hard to start"));
    copy = preset;
    before = &copy;
    SEND(GP100_EXPRESSION_ACTIVATE_EVENT_PREFIX | 240u);
    CHECK(memcmp(before, &preset, sizeof(preset)) == 0 && (updates & GP100_UI_UPDATE_PRESET) == 0u);
    CHECK(shows("Vrrm... vrrm!"));
    rock();                                                  /* while cranking it does not count */
    engine_runs(1.0f);
    CHECK(shows("Rock it to rev"));
    rock();
    rock();
    CHECK(shows("Rock it to rev"));
    rock();
    CHECK(shows("Press hard again: off"));
    SEND(GP100_EXPRESSION_ACTIVATE_EVENT_PREFIX | 240u);     /* off */
    gp100_test_drive_tick(0u);
    CHECK(shows("A wah works the same") || shows("Press hard: on / off"));
    engine_runs(4.0f);
    CHECK(gp100_car_engine_rpm() == 0.0f && gp100_car_engine_active());   /* stopped, the guitar still out */
    press_toe();                                             /* on again: it counts from the start */
    engine_runs(1.0f);
    CHECK(shows("Rock it to rev"));
    SEND(release(GP100_BUTTON_EXIT));
    engine_runs(4.0f);
    CHECK(!gp100_car_engine_active());
    return 0;
}

/* The application stops the car when this screen is no longer on; here: every button leads away from it, and coming
 * back to GLOBAL never returns to a half-closed Test Drive. */
static int test_every_way_out(void)
{
    static const struct { gp100_button_id_t button; gp100_button_action_t action; gp100_ui_mode_t to; } ways[] = {
        {GP100_BUTTON_FOOTSWITCH_MINUS, GP100_BUTTON_RELEASE, GP100_UI_MODE_PLAY},
        {GP100_BUTTON_FOOTSWITCH_PLUS, GP100_BUTTON_RELEASE, GP100_UI_MODE_PLAY},
        {GP100_BUTTON_EDIT, GP100_BUTTON_RELEASE, GP100_UI_MODE_EDIT},
        {GP100_BUTTON_SAVE, GP100_BUTTON_RELEASE, GP100_UI_MODE_SAVE},
        {GP100_BUTTON_DRUM, GP100_BUTTON_HOLD, GP100_UI_MODE_DRUM},
    };
    for (size_t i = 0u; i < sizeof(ways) / sizeof(ways[0]) + 1u; ++i) {
        CHECK(open_it() == 0);
        press_toe();
        if (i < sizeof(ways) / sizeof(ways[0])) {
            SEND(gp100_button_event_code(ways[i].button, ways[i].action));
            CHECK(ui.mode == ways[i].to);
        } else {                                             /* GLOBAL: down and up */
            SEND(gp100_button_event_code(GP100_BUTTON_GLOBAL, GP100_BUTTON_PRESS));
            SEND(release(GP100_BUTTON_GLOBAL));
            CHECK(ui.mode == GP100_UI_MODE_PLAY);
        }
        CHECK(gp100_ui_runtime_set_mode(&ui, GP100_UI_MODE_GLOBAL, &preset, &settings));
        CHECK(ui.global.view == GP100_GLOBAL_VIEW_MENU);
        gp100_test_drive_close();                            /* what the application does */
        engine_runs(4.0f);
        CHECK(!gp100_car_engine_active());
    }
    return 0;
}

/* No mode chip over its title. */
static int test_the_whole_screen_is_its_own(void)
{
    const gp100_firmware_render_context_t context = {"development", "Destination", "GP-100", "board", 440, 2048, 0u, NULL};
    const gp100_bitmap_font_t *font = gp100_development_font_5x7();
    static gp100_firmware_runtime_t runtime;
    gp100_firmware_renderer_t renderer;
    gp100_display_canvas_t canvas, want;

    CHECK(open_it() == 0);
    CHECK(gp100_firmware_runtime_init(&runtime, 0u, &preset, &settings, looper_storage,
                                      sizeof(looper_storage) / sizeof(looper_storage[0]), 0u, 4095u));
    CHECK(gp100_ui_runtime_set_mode(&runtime.ui, GP100_UI_MODE_GLOBAL, &runtime.preset, &runtime.settings));
    runtime.ui.global = ui.global;
    CHECK(gp100_firmware_renderer_init_with_fonts(&renderer, gp100_development_font_10x14(), font, font));
    CHECK(gp100_display_canvas_init(&canvas, pixels, GP100_UI_LOGICAL_WIDTH, GP100_UI_LOGICAL_HEIGHT, GP100_UI_LOGICAL_WIDTH));
    CHECK(gp100_display_canvas_init(&want, expected, GP100_UI_LOGICAL_WIDTH, GP100_UI_LOGICAL_HEIGHT, GP100_UI_LOGICAL_WIDTH));
    CHECK(gp100_firmware_renderer_render(&renderer, &canvas, &runtime, &context));
    CHECK(gp100_test_drive_render(&want, font, font));
    CHECK(memcmp(pixels, expected, sizeof(pixels)) == 0);
    gp100_test_drive_close();
    return 0;
}

int main(void)
{
    return test_the_third_row() || test_offered_after_calibrating() || test_the_toe_switch_and_the_titles() ||
           test_every_way_out() || test_the_whole_screen_is_its_own();
}
