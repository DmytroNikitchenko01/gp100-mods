#ifndef GP100_FIRMWARE_RUNTIME_H
#define GP100_FIRMWARE_RUNTIME_H

#include "ui/ui_live_runtime.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/*
 * Complete portable live state for one firmware instance.  Hardware drivers,
 * flash programming, display transport, and the audio interrupt remain board
 * responsibilities; this object owns the state they consume.
 */
typedef struct gp100_firmware_runtime {
    gp100_preset_record_t preset;
    gp100_settings_record_t settings;
    gp100_ui_runtime_t ui;
    gp100_looper_engine_t looper;
    gp100_effect_chain_t chain;
    gp100_effect_runtime_t effects;
    gp100_audio_output_level_t output;
    uint8_t volume_pedal_percent;
    gp100_volume_pedal_position_t volume_pedal_position;
    gp100_rhythm_settings_t rhythm;
    gp100_effect_catalog_t catalog;
    uint16_t calibration_heel;
    uint16_t calibration_toe;
    bool preset_modified;
    bool settings_dirty;
    /* Global tempo (settings TEMPO_SOURCE = 1): while active the working preset carries the global BPM, and the
     * patch's own stored tempo waits in patch_tempo so a save never writes the global BPM into the patch. */
    bool tempo_overlay;
    uint16_t patch_tempo;
    uint16_t tempo_synced;   /* the global BPM the working preset and the setting last agreed on */
    uint32_t clock_ms;      /* millisecond clock, kept current by the application before each event */
} gp100_firmware_runtime_t;

/* How long the "hold PARA to unlock" notice stays on screen after the last touch. */
#define GP100_LOCK_NOTICE_MS 2500u
/* Locking and unlocking: the button's hold is recognised after 0.5 s, then the progress screen runs for this long
 * before the lock changes (so 1.5 s of holding PARA in all). Letting go earlier cancels. */
#define GP100_LOCK_HOLD_MS 1000u

typedef struct gp100_firmware_runtime_result {
    gp100_ui_live_result_t live;
    bool preset_became_modified;
    bool settings_changed;
    bool settings_became_dirty;
} gp100_firmware_runtime_result_t;

/*
 * Deterministic, semantically valid records for development after an erased
 * flash.  They are an integration policy, not a claim about factory-reset
 * bytes.  Both returned records carry a valid CRC.
 */
bool gp100_make_development_preset(
    gp100_preset_record_t *preset,
    const char *name);
bool gp100_make_development_settings(
    gp100_settings_record_t *settings);

/* Reconstruct the complete settings payload emitted by factory initializer
 * 0x6584, including its data-revision word at offset 0x2c. */
bool gp100_make_factory_settings(
    gp100_settings_record_t *settings);

/*
 * Initialize every live consumer transactionally from caller-loaded records.
 * The records must have valid CRCs and semantically valid screen settings.
 */
bool gp100_firmware_runtime_init(
    gp100_firmware_runtime_t *runtime,
    uint16_t logical_preset,
    const gp100_preset_record_t *preset,
    const gp100_settings_record_t *settings,
    int32_t *looper_storage,
    size_t looper_storage_samples,
    uint16_t calibration_heel,
    uint16_t calibration_toe);

/* Apply one event, including transactional preset recall when requested.
 * Successful recall also records the current logical preset in settings. */
bool gp100_firmware_runtime_handle_event(
    gp100_firmware_runtime_t *runtime,
    const gp100_event_t *event,
    gp100_preset_loader_t loader,
    void *loader_context,
    gp100_firmware_runtime_result_t *result);

/* Call often with the millisecond clock: moves the lock progress bar and completes the lock or unlock when the hold
 * has lasted long enough. Returns true when the screen must be redrawn. */
bool gp100_firmware_runtime_lock_tick(gp100_firmware_runtime_t *runtime, uint32_t now_ms);

/* Publish the mapped 0..100 volume-pedal result and PRE/POST placement. */
bool gp100_firmware_runtime_set_volume_pedal(
    gp100_firmware_runtime_t *runtime,
    float percent,
    gp100_volume_pedal_position_t position);

/* Keep the tempo in step with the Tempo source setting. Call after anything that can change the working preset's
 * tempo or the setting: events, MIDI, SysEx. preset_loaded says a new patch was just put in the working copy.
 * Global: a patch load keeps the global BPM (the patch's own tempo is remembered for saving); a tempo change
 * (knob, tap, MIDI, Editor) becomes the new global BPM and does not make the patch "unsaved".
 * Patch: the patch's own tempo comes back. Returns true when settings changed (the caller marks them dirty). */
bool gp100_firmware_runtime_sync_tempo(gp100_firmware_runtime_t *runtime, bool preset_loaded,
                                       bool was_modified);

/* Before a preset record is written to flash: put the patch's own tempo back while Global is active, so the
 * global BPM is never stored in a patch. */
void gp100_firmware_runtime_restore_patch_tempo(const gp100_firmware_runtime_t *runtime,
                                                gp100_preset_record_t *record);

/* Publish a durably saved record when it belongs to the active slot. */
void gp100_firmware_runtime_mark_preset_saved(
    gp100_firmware_runtime_t *runtime,
    uint32_t flash_address,
    const gp100_preset_record_t *saved_preset);

/* The preset as it was when nothing in it was unsaved, to see an edit that was turned back. */
typedef struct gp100_clean_preset {
    gp100_preset_record_t record;
    uint16_t logical_preset;
    uint16_t tempo;          /* the patch's own, also while the global BPM plays */
    bool known;
} gp100_clean_preset_t;

/* Call before and after each event, MIDI message and save. While nothing is unsaved it remembers the preset (with what the feet
 * switched); while something is, and the preset is again as remembered, the "unsaved" mark goes. True = it went. */
bool gp100_firmware_runtime_settle(gp100_firmware_runtime_t *runtime, gp100_clean_preset_t *clean);

/* Clear dirty state after the board layer has durably persisted settings. */
void gp100_firmware_runtime_mark_settings_saved(
    gp100_firmware_runtime_t *runtime);

#ifdef __cplusplus
}
#endif

#endif
