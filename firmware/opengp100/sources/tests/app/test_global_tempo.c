/* Global tempo (Global > Global BPM: Off / On): one BPM for every patch, kept in the settings. */
#include "app/firmware_runtime.h"
#include "ui/screens/global_screen.h"

#include <stdio.h>
#include <string.h>

#define CHECK(condition)                                                              \
    do {                                                                              \
        if (!(condition)) {                                                           \
            fprintf(stderr, "global tempo test failed at line %d: %s\n", __LINE__, #condition); \
            return __LINE__;                                                          \
        }                                                                             \
    } while (0)

typedef struct loader_state {
    gp100_preset_record_t preset;
} loader_state_t;

static bool load_preset(void *context, uint16_t logical_preset, gp100_preset_record_t *preset)
{
    (void)logical_preset;
    *preset = ((loader_state_t *)context)->preset;
    return true;
}

static int16_t setting_of(const gp100_settings_record_t *settings, gp100_settings_field_t field)
{
    int16_t value = -1;
    (void)gp100_settings_get_i16(settings, field, &value);
    return value;
}

static int16_t setting(const gp100_firmware_runtime_t *runtime, gp100_settings_field_t field)
{
    return setting_of(&runtime->settings, field);
}

static bool set_setting(gp100_firmware_runtime_t *runtime, gp100_settings_field_t field, int16_t value)
{
    if (!gp100_settings_set_i16(&runtime->settings, field, value)) return false;
    gp100_settings_update_crc(&runtime->settings);
    return true;
}

static uint16_t tempo(const gp100_firmware_runtime_t *runtime)
{
    return gp100_preset_tempo_bpm(&runtime->preset);
}

/* The patch the loader brings in: a copy of the working one with its own tempo. */
static void load_patch(gp100_firmware_runtime_t *runtime, loader_state_t *loader, uint16_t bpm)
{
    loader->preset = runtime->preset;
    (void)gp100_preset_set_tempo_bpm(&loader->preset, bpm);
    gp100_preset_update_crc(&loader->preset);
    runtime->preset = loader->preset;           /* what a recall does to the working copy */
    runtime->preset_modified = false;
}

static bool turn_bpm_knob(gp100_firmware_runtime_t *runtime, loader_state_t *loader, bool up)
{
    gp100_firmware_runtime_result_t result;
    gp100_event_t event;
    event.value = 0u;
    event.code = gp100_encoder_event_code(GP100_ENCODER_QUICK_2, up, 1u);
    return gp100_firmware_runtime_handle_event(runtime, &event, load_preset, loader, &result);
}

int main(void)
{
    static int32_t looper_storage[128];
    gp100_firmware_runtime_t runtime;
    gp100_preset_record_t preset, saved;
    gp100_settings_record_t settings;
    loader_state_t loader;

    memset(&loader, 0, sizeof(loader));
    CHECK(gp100_make_development_preset(&preset, "Tempo") && gp100_preset_set_tempo_bpm(&preset, 100u));
    gp100_preset_update_crc(&preset);
    CHECK(gp100_make_development_settings(&settings));
    CHECK(gp100_firmware_runtime_init(&runtime, 0u, &preset, &settings, looper_storage, 128u, 10u, 4090u));

    /* Patch mode (the default) is what it always was: the knob edits the patch and marks it unsaved. */
    CHECK(setting(&runtime, GP100_SETTINGS_TEMPO_SOURCE) == 0 && !runtime.tempo_overlay);
    CHECK(turn_bpm_knob(&runtime, &loader, true));
    CHECK(tempo(&runtime) > 100u && runtime.preset_modified);
    CHECK(setting(&runtime, GP100_SETTINGS_GLOBAL_BPM) == 0 && !runtime.settings_dirty);
    runtime.preset_modified = false;
    CHECK(gp100_preset_set_tempo_bpm(&runtime.preset, 100u));
    gp100_preset_update_crc(&runtime.preset);

    /* First time Global is switched on: it starts from this patch's tempo, nothing jumps. */
    CHECK(set_setting(&runtime, GP100_SETTINGS_TEMPO_SOURCE, 1));
    CHECK(gp100_firmware_runtime_sync_tempo(&runtime, false, false));
    CHECK(runtime.tempo_overlay && runtime.patch_tempo == 100u);
    CHECK(setting(&runtime, GP100_SETTINGS_GLOBAL_BPM) == 100 && tempo(&runtime) == 100u);
    CHECK(runtime.settings_dirty);
    runtime.settings_dirty = false;

    /* The knob changes the global BPM, is saved in the settings and never makes the patch "unsaved". */
    CHECK(turn_bpm_knob(&runtime, &loader, false));
    const uint16_t knob_bpm = tempo(&runtime);
    CHECK(knob_bpm < 100u && !runtime.preset_modified);
    CHECK(setting(&runtime, GP100_SETTINGS_GLOBAL_BPM) == (int16_t)knob_bpm && runtime.settings_dirty);
    CHECK(runtime.patch_tempo == 100u);

    /* Another patch (own tempo 160): the global BPM stays, the 160 is only remembered. */
    load_patch(&runtime, &loader, 160u);
    CHECK(!gp100_firmware_runtime_sync_tempo(&runtime, true, false));
    CHECK(tempo(&runtime) == knob_bpm && runtime.patch_tempo == 160u && !runtime.preset_modified);

    /* Saving writes the patch's own tempo, never the global BPM; the global BPM keeps playing. */
    saved = runtime.preset;
    gp100_firmware_runtime_restore_patch_tempo(&runtime, &saved);
    CHECK(gp100_preset_tempo_bpm(&saved) == 160u);
    CHECK(gp100_preset_validate(&saved) == GP100_PRESET_VALID);
    {
        uint32_t address;
        CHECK(gp100_preset_flash_address(runtime.ui.logical_preset, &address));
        gp100_firmware_runtime_mark_preset_saved(&runtime, address, &saved);
    }
    CHECK(tempo(&runtime) == knob_bpm && runtime.patch_tempo == 160u && !runtime.preset_modified);

    /* Back to Patch: the patch's own tempo returns at once. */
    CHECK(set_setting(&runtime, GP100_SETTINGS_TEMPO_SOURCE, 0));
    CHECK(!gp100_firmware_runtime_sync_tempo(&runtime, false, false));
    CHECK(!runtime.tempo_overlay && tempo(&runtime) == 160u);
    CHECK(setting(&runtime, GP100_SETTINGS_GLOBAL_BPM) == (int16_t)knob_bpm);   /* the global BPM is kept */

    /* Patch mode edits the patch again (and the global BPM does not move). */
    CHECK(turn_bpm_knob(&runtime, &loader, true));
    CHECK(runtime.preset_modified && setting(&runtime, GP100_SETTINGS_GLOBAL_BPM) == (int16_t)knob_bpm);
    runtime.preset_modified = false;

    /* Global again: it remembers its own BPM (not this patch's 161+). */
    CHECK(set_setting(&runtime, GP100_SETTINGS_TEMPO_SOURCE, 1));
    CHECK(!gp100_firmware_runtime_sync_tempo(&runtime, false, false));
    CHECK(runtime.tempo_overlay && tempo(&runtime) == knob_bpm);
    CHECK(runtime.patch_tempo > 160u);

    /* The Global menu: Source row, BPM only in Global mode, range 40..250. */
    {
        gp100_global_screen_snapshot_t snapshot;
        int16_t before = setting(&runtime, GP100_SETTINGS_GLOBAL_BPM);
        CHECK(gp100_global_screen_snapshot_from_settings(&snapshot, &runtime.settings,
                                                         GP100_GLOBAL_TEMPO_SOURCE, 0u, NULL));
        CHECK(strcmp(snapshot.controls[0].value, "ON") == 0 && strcmp(snapshot.controls[1].label, "BPM") == 0);
        CHECK(gp100_global_adjust_panel_setting(&runtime.settings, GP100_GLOBAL_TEMPO_SOURCE, 0u, 1u, true));
        CHECK(setting(&runtime, GP100_SETTINGS_GLOBAL_BPM) == before + 1);
        /* The menu change reaches the working preset (it is not taken for a knob turn). */
        CHECK(!gp100_firmware_runtime_sync_tempo(&runtime, false, false));
        CHECK(tempo(&runtime) == (uint16_t)(before + 1) && setting(&runtime, GP100_SETTINGS_GLOBAL_BPM) == before + 1);
        CHECK(set_setting(&runtime, GP100_SETTINGS_GLOBAL_BPM, 250));
        (void)gp100_global_adjust_panel_setting(&runtime.settings, GP100_GLOBAL_TEMPO_SOURCE, 1u, 0u, true);   /* clamps at 250 */
        CHECK(setting(&runtime, GP100_SETTINGS_GLOBAL_BPM) == 250);
        CHECK(set_setting(&runtime, GP100_SETTINGS_TEMPO_SOURCE, 0));
        CHECK(gp100_global_screen_snapshot_from_settings(&snapshot, &runtime.settings,
                                                         GP100_GLOBAL_TEMPO_SOURCE, 0u, NULL));
        CHECK(strcmp(snapshot.controls[0].value, "OFF") == 0);
        CHECK(!gp100_global_adjust_panel_setting(&runtime.settings, GP100_GLOBAL_TEMPO_SOURCE, 0u, 1u, true));   /* no BPM knob in Patch mode */
    }

    /* Boot with Global already on: the global BPM plays from the start. */
    CHECK(set_setting(&runtime, GP100_SETTINGS_TEMPO_SOURCE, 1));
    CHECK(set_setting(&runtime, GP100_SETTINGS_GLOBAL_BPM, 73));
    {
        gp100_firmware_runtime_t boot;
        CHECK(gp100_firmware_runtime_init(&boot, 0u, &preset, &runtime.settings, looper_storage, 128u, 10u, 4090u));
        CHECK(boot.tempo_overlay && tempo(&boot) == 73u && boot.patch_tempo == 100u && !boot.preset_modified);
    }

    /* A new install (factory settings) boots with Global on; the global BPM starts from the first patch. */
    {
        gp100_firmware_runtime_t boot;
        gp100_settings_record_t factory;
        CHECK(gp100_make_factory_settings(&factory));
        CHECK(setting_of(&factory, GP100_SETTINGS_TEMPO_SOURCE) == 1 && setting_of(&factory, GP100_SETTINGS_GLOBAL_BPM) == 0);
        CHECK(gp100_firmware_runtime_init(&boot, 0u, &preset, &factory, looper_storage, 128u, 10u, 4090u));
        CHECK(boot.tempo_overlay && tempo(&boot) == 100u && !boot.preset_modified);
        CHECK(setting(&boot, GP100_SETTINGS_GLOBAL_BPM) == 100 && boot.settings_dirty);
    }
    return 0;
}
