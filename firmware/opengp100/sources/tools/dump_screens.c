/* Host tool: draws the pedal's screens with the firmware's own renderer and writes them as binary PPM files (160 x 128).
 * Build and run (from sources/, after a host build that made libgp100_core.a):
 *   gcc -I. -I<host-build>/generated tools/dump_screens.c app/starter_preset.c <host-build>/libgp100_core.a -lm -o dump_screens && ./dump_screens <outdir> */
#include "app/firmware_runtime.h"
#include "app/starter_preset.h"
#include "assets/ui/development_font.h"
#include "storage/patch_chain.h"
#include "ui/firmware_renderer.h"
#include "ui/ui_geometry.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static uint16_t pixels[GP100_UI_LOGICAL_WIDTH * GP100_UI_LOGICAL_HEIGHT];
static int32_t looper[4096];
static gp100_firmware_runtime_t runtime;
static gp100_firmware_renderer_t renderer;
static gp100_display_canvas_t canvas;
static gp100_preset_record_t preset;
static const char *directory;

static void die(const char *what)
{
    fprintf(stderr, "%s failed\n", what);
    exit(1);
}

static void shot(const char *name)
{
    static const gp100_firmware_render_context_t context = {"0.0.0", "Clean", "GP-100", "host", 440, 2048, 0u, NULL};
    char path[512];
    if (!gp100_firmware_renderer_render(&renderer, &canvas, &runtime, &context)) {
        die(name);
    }
    snprintf(path, sizeof(path), "%s/%s.ppm", directory, name);
    FILE *file = fopen(path, "wb");
    if (file == NULL) {
        perror(path);
        exit(1);
    }
    fprintf(file, "P6\n%u %u\n255\n", (unsigned)GP100_UI_LOGICAL_WIDTH, (unsigned)GP100_UI_LOGICAL_HEIGHT);
    for (size_t i = 0; i < sizeof(pixels) / sizeof(pixels[0]); ++i) {
        const unsigned v = pixels[i], r = v >> 11, g = (v >> 5) & 63u, b = v & 31u;
        fputc((int)(r << 3 | r >> 2), file);
        fputc((int)(g << 2 | g >> 4), file);
        fputc((int)(b << 3 | b >> 2), file);
    }
    fclose(file);
}

static void mode(gp100_ui_mode_t next)
{
    if (!gp100_ui_runtime_set_mode(&runtime.ui, next, &runtime.preset, &runtime.settings)) {
        die("mode");
    }
}

int main(int argc, char **argv)
{
    gp100_settings_record_t settings;
    const gp100_bitmap_font_t *font = gp100_development_font_5x7();

    if (argc != 2) {
        fprintf(stderr, "usage: %s <outdir>\n", argv[0]);
        return 2;
    }
    directory = argv[1];
    if (!gp100_make_starter_preset(&preset) || !gp100_make_factory_settings(&settings) ||
        !gp100_firmware_runtime_init(&runtime, 0u, &preset, &settings, looper, sizeof(looper) / sizeof(looper[0]), 0u, 4095u) ||
        !gp100_firmware_renderer_init_with_fonts(&renderer, gp100_development_font_10x14(), font, font) ||
        !gp100_display_canvas_init(&canvas, pixels, GP100_UI_LOGICAL_WIDTH, GP100_UI_LOGICAL_HEIGHT, GP100_UI_LOGICAL_WIDTH)) {
        die("setup");
    }
    shot("play");
    gp100_settings_switch_output(&runtime.settings);
    runtime.ui.output_notice = true;
    shot("play-phones-notice");
    runtime.ui.output_notice = false;
    shot("play-phones");
    (void)gp100_settings_set_i16(&runtime.settings, GP100_SETTINGS_FOOTSWITCH_MODE, GP100_FOOTSWITCH_MODE_STOMP);
    shot("play-stomp");
    mode(GP100_UI_MODE_GLOBAL);
    for (unsigned page = 0u; page < 3u; ++page) {
        char name[16] = "global-io1";
        name[9] = (char)('1' + page);
        runtime.ui.global.page_index = page;
        shot(name);
    }
    runtime.ui.global.menu_item = GP100_GLOBAL_EQ;
    runtime.ui.global.page_index = 0u;
    shot("global-eq");
    mode(GP100_UI_MODE_EDIT);
    shot("edit");
    mode(GP100_UI_MODE_CONSTRUCT);
    shot("signal-chain");
    mode(GP100_UI_MODE_TUNER);
    shot("tuner");
    for (uint32_t ms = 0u; ms < 1000u; ms += 20u) {
        gp100_tuner_track(&runtime.ui.tuner, GP100_TUNER_PITCH_FOUND, 110.6f, false, ms);
    }
    shot("tuner-a2");
    runtime.ui.tuner.menu_open = true;
    shot("tuner-menu");
    runtime.ui.tuner.menu_open = false;
    (void)gp100_tuner_set_tuning(&runtime.ui.tuner, GP100_TUNER_OWN_FIRST);
    (void)gp100_tuner_set_capo(&runtime.ui.tuner, 2u);
    (void)gp100_tuner_set_view(&runtime.ui.tuner, GP100_TUNER_VIEW_STROBE);
    shot("tuner-own-strobe-silent");
    for (uint32_t ms = 1000u; ms < 1600u; ms += 20u) {
        gp100_tuner_track(&runtime.ui.tuner, GP100_TUNER_PITCH_FOUND, 123.6f, ms == 1000u, ms);
    }
    shot("tuner-own-strobe");
    (void)gp100_tuner_set_tuning(&runtime.ui.tuner, 1u);
    (void)gp100_tuner_set_capo(&runtime.ui.tuner, 0u);
    (void)gp100_tuner_set_view(&runtime.ui.tuner, GP100_TUNER_VIEW_STRUM);
    shot("tuner-strum-silent");
    {
        const gp100_strum_result_t strum = {false, 6u, 0x3bu, {-1.2f, 4.4f, 0.0f, -23.0f, 48.0f, 2.0f}, {0}};
        gp100_tuner_show_strum(&runtime.ui.tuner, &strum);
    }
    shot("tuner-strum");
    (void)gp100_tuner_set_tuning(&runtime.ui.tuner, GP100_TUNER_OWN_FIRST);
    (void)gp100_tuner_set_view(&runtime.ui.tuner, GP100_TUNER_VIEW_STROBE);
    runtime.ui.tuner.menu_open = true;
    shot("tuner-own-menu");
    runtime.ui.tuner.menu_open = false;
    mode(GP100_UI_MODE_DRUM);
    shot("drum");
    mode(GP100_UI_MODE_LOOPER);
    shot("looper");
    mode(GP100_UI_MODE_SAVE);
    shot("save");
    return 0;
}
