#include "application.h"
#include "audio_retry.h"
#include "user_data_transfer.h"
#include "protocol/midi/sysex/change_notice.h"

#include "board/input/analog_acquisition.h"
#include "assets/ui/iq_boot_logo.h"
#include "ui/boot_animation.h"
#include "app/feature_flags.h"
#include "audio/effects/effect_catalog.h"
#include "app/starter_preset.h"
#include "app/factory_presets.h"
#include "audio/engine/audio_binding.h"
#include "audio/transport/audio_transport.h"
#include "protocol/midi/sysex/vendor_sysex_og_edit.h"
#include "board/board.h"
#include "board/input/control_input.h"
#include "display/display_transport.h"
#include "audio/codec/codec_startup.h"
#include "display/gp100_display.h"
#include "protocol/midi/midi_input.h"
#include "board/peripherals.h"
#include "board/stock_recovery.h"

#include "assets/ui/development_font.h"
#include "audio/effects/cab/cabinet.h"
#include "storage/expression_calibration_record.h"
#include "ui/screens/test_drive.h"
#include "input/expression_runtime.h"
#include "storage/capture_store.h"
#include "storage/fx_slot_store.h"
#include "audio/effects/builder/fx_slots.h"
#include "storage/flash_update.h"
#include "protocol/usb/usb_device_adapter.h"
#include "storage/patch_chain.h"
#include "storage/preset_order.h"
#include "storage/preset_store.h"
#include "storage/settings_store.h"
#include "ui/firmware_renderer.h"
#include "ui/ui_palette.h"
#include "storage/genre_record.h"
#include "ui/screens/edit_screen.h"
#include "input/analog_control.h"
#include "protocol/midi/midi_runtime.h"
#include "protocol/midi/midi_stream.h"
#include "protocol/midi/sysex/vendor_sysex_live.h"
#include "protocol/midi/sysex/vendor_sysex_user_amp.h"

#include "fsl_common.h"

#include "audio/effects/nam/nam.h"
#include <stdio.h>
#include <string.h>

#define GP100_FLEXSPI_MAPPED_BASE UINT32_C(0x60000000)

static uint32_t GP100_ApplicationReadCycles(void);
static size_t GP100_ApplicationReadDiagnostics(uint8_t *out, size_t capacity, bool resetPeaks);
static void GP100_ApplicationSetUsbAudioAllowed(bool allowed);
#define GP100_EXPRESSION_FALLBACK_HEEL 0u
#define GP100_EXPRESSION_FALLBACK_TOE 239u
#define GP100_EXPRESSION_FALLBACK_TRIGGER 240u
/* The tuner screen redraws when what it shows changes, at most this often. */
#define GP100_TUNER_REDRAW_MS 30u
#define GP100_DISPLAY_RETRY_DELAY_MS 20u
/* The longest a redraw waits for a preset change to be prepared (see GP100_ApplicationRender). */
#define GP100_RENDER_DEFER_MAX_MS 100u
#define GP100_BOOT_LOGO_FADE_STEPS 32u
#define GP100_BOOT_LOGO_FRAME_MS 40u
#define GP100_BOOT_LOGO_HOLD_MS 2000u
#define GP100_BOOT_LOGO_BLACK_MS 80u
#define GP100_BOOT_LOGO_BACKGROUND_BGR888 UINT32_C(0x00f5f1ec)
#define GP100_IQ_LOGO_INK_BGR888 UINT32_C(0x006e5a3a)
#define GP100_MAINTENANCE_REPLY_TIMEOUT_MS 1000u

_Static_assert(GP100_IQ_LOGO_WIDTH <= GP100_DISPLAY_HEIGHT &&
    GP100_IQ_LOGO_HEIGHT <= GP100_DISPLAY_WIDTH, "IQ logo fits landscape");

/* The factory capacity occupies about 15.3 MiB. It is NOLOAD and need not be
 * cleared at startup because looper state exposes no samples until recorded. */
GP100_SDRAM_NOINIT_SECTION_ALIGN(
    static int32_t s_looperStorage[GP100_LOOPER_FACTORY_STORAGE_SAMPLES],
    32);
GP100_SDRAM_NOINIT_SECTION_ALIGN(
    static int32_t s_monoOverdubBackup[GP100_LOOPER_MONO_BACKUP_SAMPLES],
    32);
GP100_SDRAM_NOINIT_SECTION_ALIGN(static uint32_t s_looperUndo[GP100_LOOPER_UNDO_WORDS], 32);

static gp100_firmware_runtime_t s_runtime;
static gp100_clean_preset_t s_cleanPreset;    /* here and not in the SDRAM: it is touched with every message */
static gp100_preset_order_t s_presetOrder;
static gp100_application_status_t s_status;
static gp100_display_framebuffer_t s_framebuffer;
static gp100_display_hooks_t s_displayHooks;
static gp100_display_canvas_t s_canvas;
static gp100_firmware_renderer_t s_renderer;
static const gp100_bitmap_font_t *s_font;
static bool s_displayRetryPending;
static uint32_t s_displayFailedAtMs;
static bool s_renderDeferred;
static uint32_t s_renderDeferredAtMs;
static bool s_renderHeld;            /* a redraw waits until the queued events are handled or the last picture is out */
static bool s_displayRetried;        /* a picture that failed is sent once more, not for ever */
static bool s_inService;             /* the main loop runs GP100_ApplicationService, so it sends pictures in strips */
typedef enum
{
    kGP100_AudioStepNone,
    kGP100_AudioStepPreset,       /* the effects of the preset */
    kGP100_AudioStepClock,        /* the sound's clock did not lock */
    kGP100_AudioStepConverter,    /* the converter did not take its registers */
    kGP100_AudioStepEngine
} gp100_audio_step_t;
static gp100_audio_step_t s_audioFailedStep;
static gp100_audio_retry_t s_audioRetry;
static uint32_t s_longestPass;       /* of the main loop, in cycles; DIAGNOSTICS restarts it with the peaks */
static uint32_t s_renderHeldAtMs;
static gp100_analog_control_t s_analogControl;
static gp100_event_router_t s_eventRouter;
static volatile uint16_t s_expressionValue;
static volatile uint16_t s_expressionPeak;      /* the highest since the computer asked last */
static volatile uint16_t s_hardwareTestTunerValue;
/* What the main loop has taken from the inputs' own queues, and one message of it: only the main loop reads and writes them, so they
 * do not need the fast memory, the stack does. */
GP100_SDRAM_BSS_SECTION_ALIGN(static gp100_midi_stream_t s_midiStream, 32);
GP100_SDRAM_BSS_SECTION_ALIGN(static uint8_t s_midiMessage[GP100_MIDI_STREAM_CAPACITY], 32);
static gp100_midi_runtime_t s_midiRuntime;
static uint8_t s_midiResponse[GP100_SYSEX_FACTORY_MAX_MESSAGE_BYTES];
static size_t s_midiResponseSize;
static gp100_change_notice_t s_changeNotice;
GP100_SDRAM_BSS_SECTION_ALIGN(
    static gp100_sysex_live_session_t s_sysexSession, 32);
static uint32_t s_sysexUiUpdates;
static bool s_sysexPedalVolumeChanged;
static uint16_t s_sysexSaveUserIndex;
static bool s_sysexSavePending;
static bool s_sysexSaveCopy;                          /* save under another name, leave the edit state alone */
static char s_sysexSaveCopyName[GP100_PRESET_NAME_SIZE + 1u];
static bool s_sysexGenrePending;
static bool s_factoryResetPending;
static bool s_stockRecoveryAvailable;
static gp100_maintenance_request_t s_maintenanceRequest;
static uint32_t s_maintenanceRequestedMs;
static uint8_t s_sysexCabinetUserIndex;
static bool s_sysexCabinetPending;
static bool s_sysexCabinetReloadPending;
static uint8_t s_sysexUserAmpIndex;
static uint8_t s_sysexUserAmpDescriptorIndex;
static bool s_sysexUserAmpPending;
static bool s_sysexUserAmpDescriptorPending;
static bool s_sysexUserAmpReloadPending;
static bool s_sysexUserAmpDescriptorReloadPending;
GP100_SDRAM_NOINIT_SECTION_ALIGN(static gp100_tuner_pitch_t s_tunerPitch, 32);
GP100_SDRAM_NOINIT_SECTION_ALIGN(static gp100_strum_t s_strumPitch, 32);
static bool s_tunerListening;
static bool s_strumListening;
static uint32_t s_tunerRenderMs;
static bool s_tunerRenderPending;
static uint16_t s_hardwareTestPedalValue;
static uint32_t s_hardwareTestTickMs;
/* Effect preview debounce: the picker loads the highlighted effect once the PARA knob has been still. */
static bool s_previewWaiting;
static uint32_t s_previewDeadlineMs;
static gp100_looper_state_t s_renderedLooperState;
static uint32_t s_looperRenderMs;
static uint16_t s_renderedDrumStatus;
#define GP100_LOOPER_REFRESH_MS 100u
static uint32_t s_hintDeadlineMs;     /* next swap of the two hints on the Edit / Signal Chain screens */
#define GP100_PREVIEW_DEBOUNCE_MS 140u
#define GP100_HINT_SWAP_MS 1500u
static gp100_settings_writer_t s_settingsWriter;
static gp100_settings_record_t s_settingsToSave;
static bool s_audioRhythmEnabled;
static gp100_genre_writer_t s_genreWriter;
static gp100_expression_calibration_writer_t s_calibrationWriter;
static gp100_flash_update_hooks_t s_flashHooks;
/* The flash routines never read it: flash_storage.c hands them a page at a time from its own buffer in the DTCM. */
GP100_SDRAM_BSS_SECTION_ALIGN(static uint8_t s_flashWorkspace[GP100_FLASH_SECTOR_SIZE], 32);
static uint32_t s_lastSettingsServiceMs;
static uint32_t s_settingsWaitSinceMs;     /* the oldest change that is not stored yet */
static bool s_settingsSpareUnchecked;      /* written since the next sector was last seen empty */
/* A write silences every output for some milliseconds, an erase for 60. So both wait for a moment when nobody hears it: the
 * outputs silent for this long, or, when the first wait is over, as quiet as the hiss of an amp. */
#define GP100_SETTINGS_SILENT_MS 300u
#define GP100_SETTINGS_QUIET_AFTER_MS 10000u
#define GP100_SETTINGS_LATEST_MS 120000u
#define GP100_SETTINGS_ERASE_SILENT_MS 3000u
static bool s_persistenceConfigured;

static bool GP100_ApplicationUpdateFlash(uint32_t address,
                                        const uint8_t *data, size_t size)
{
    if (!s_persistenceConfigured || !GP100_AudioTransportBeginFlashWrite())
    {
        return false;
    }
    const gp100_flash_update_result_t result = gp100_flash_update(
        &s_flashHooks, s_flashWorkspace, sizeof(s_flashWorkspace),
        address, data, size);
    GP100_AudioTransportEndFlashWrite();
    return result == GP100_FLASH_UPDATE_OK;
}

static const uint8_t *GP100_FlashPointer(uint32_t offset, size_t size)
{
    if (offset > BOARD_FLASH_SIZE || size > BOARD_FLASH_SIZE - offset)
    {
        return NULL;
    }
    return (const uint8_t *)(uintptr_t)(GP100_FLEXSPI_MAPPED_BASE + offset);
}

static gp100_preset_regions_t GP100_PresetRegions(void)
{
    return (gp100_preset_regions_t){
        GP100_FlashPointer(GP100_PRESET_STORE_BASE, GP100_PRESET_STORE_BYTES),
        GP100_FlashPointer(GP100_PRESET_STORE2_BASE, GP100_PRESET_STORE_BYTES),
        GP100_FlashPointer(GP100_USER_PRESET_BASE, GP100_PRESET_LEGACY_BYTES)};
}

static bool GP100_LoadStoredPreset(void *context,
                                   uint16_t logicalPreset,
                                   gp100_preset_record_t *preset)
{
    (void)context;
    const gp100_preset_regions_t regions = GP100_PresetRegions();
    return logicalPreset < GP100_USER_PRESETS && gp100_preset_store_load(
        &regions, s_presetOrder.slots[logicalPreset], preset);
}

static bool GP100_LoadFactoryPreset(void *context, uint16_t position, gp100_preset_record_t *preset)
{
    (void)context;
    if (position >= GP100_USER_PRESETS)
    {
        return false;
    }
    const uint16_t slot = s_presetOrder.slots[position];
    return gp100_factory_preset_load(slot, preset) ||
           (slot == 0u && gp100_feature_enabled(GP100_FEATURE_STARTER_PRESET) &&
            gp100_make_starter_preset(preset));
}

/* The preset a request is about to recall, read while the interrupts are still on: finding it in the flash takes 0.24 ms, and
 * a chain that needs most of a block has no such time to give. */
static struct
{
    bool valid;
    bool only;       /* any other preset is refused, and its position kept in `position`: a press is tried, then done */
    bool refused;
    uint16_t position;
    gp100_application_source_t source;
    gp100_preset_record_t preset;
} s_readAhead;

static bool GP100_LoadPreset(void *context,
                             uint16_t logicalPreset,
                             gp100_preset_record_t *preset)
{
    gp100_application_source_t source = kGP100_ApplicationSourceFlash;
    if (preset != NULL && s_readAhead.valid && s_readAhead.position == logicalPreset)
    {
        *preset = s_readAhead.preset;
        s_status.preset_source = s_readAhead.source;
        return true;
    }
    if (s_readAhead.only)
    {
        s_readAhead.refused = logicalPreset < GP100_USER_PRESETS;
        s_readAhead.position = logicalPreset;
        return false;
    }
    if (preset == NULL || logicalPreset >= GP100_USER_PRESETS)
    {
        return false;
    }
    if (!GP100_LoadStoredPreset(context, logicalPreset, preset))
    {
        /* Nothing saved here: use the factory preset the update file carries for this slot (see factory_presets.h), else for
         * slot P01 the legacy built-in "Starter" (flag in the update file), else an empty preset. */
        if (!GP100_LoadFactoryPreset(context, logicalPreset, preset))
        {
            if (!gp100_make_development_preset(preset, "Empty")) {
                return false;
            }
            gp100_patch_init(preset);
        }
        source = kGP100_ApplicationSourceDevelopmentFallback;
    }
    s_status.preset_source = source;
    return true;
}

static void GP100_ApplicationReadPresetAhead(uint16_t position)
{
    const gp100_application_source_t playing = s_status.preset_source;

    s_readAhead.valid = GP100_LoadPreset(NULL, position, &s_readAhead.preset);
    s_readAhead.position = position;
    s_readAhead.source = s_status.preset_source;
    s_status.preset_source = playing;
}

static void GP100_ApplicationReadAhead(const uint8_t *message, size_t length)
{
    gp100_sysex_view_t request;
    uint8_t raw[1];
    size_t rawLength;

    if (length >= 2u && (message[0] & 0xf0u) == 0xc0u)
    {
        GP100_ApplicationReadPresetAhead(gp100_midi_program_to_preset(s_midiRuntime.message.bank_select, message[1]));
    }
    else if (gp100_sysex_parse(message, length, &request) && request.address == GP100_OG_EDIT_RECALL &&
             gp100_sysex_nibble_decode(request.payload, request.payload_length, raw, sizeof(raw), &rawLength) && rawLength == 1u)
    {
        GP100_ApplicationReadPresetAhead(raw[0]);
    }
}

static bool GP100_ApplicationWritePreset(uint32_t address,
                                         const gp100_preset_record_t *record)
{
    if (!s_persistenceConfigured || address < GP100_USER_PRESET_BASE ||
        address - GP100_USER_PRESET_BASE >= GP100_USER_PRESETS * GP100_PRESET_RECORD_SIZE ||
        (address - GP100_USER_PRESET_BASE) % GP100_PRESET_RECORD_SIZE != 0u ||
        !GP100_AudioTransportBeginFlashWrite())
    {
        return false;
    }
    const size_t position = (address - GP100_USER_PRESET_BASE) / GP100_PRESET_RECORD_SIZE;
    const gp100_preset_regions_t regions = GP100_PresetRegions();
    const bool saved = gp100_preset_store_save(
        &regions, &s_flashHooks, s_flashWorkspace, s_presetOrder.slots[position], record);
    GP100_AudioTransportEndFlashWrite();
    return saved;
}

static bool GP100_ApplicationCommitPresetOrder(const gp100_preset_reorder_t *move)
{
    gp100_preset_order_t next = s_presetOrder;
    if (!s_persistenceConfigured || !gp100_preset_order_move(&next, move->from, move->cursor) ||
        !GP100_AudioTransportBeginFlashWrite())
    {
        return false;
    }
    const bool saved = gp100_preset_order_save(
        GP100_FlashPointer(GP100_PRESET_ORDER_BASE, GP100_PRESET_ORDER_BYTES),
        &s_flashHooks, &next);
    GP100_AudioTransportEndFlashWrite();
    if (!saved)
    {
        return false;
    }

    s_presetOrder = next;
    s_runtime.ui.logical_preset = gp100_preset_order_move_position(
        s_runtime.ui.logical_preset, move->from, move->cursor);
    (void)gp100_settings_set_i16(&s_runtime.settings, GP100_SETTINGS_CURRENT_PRESET,
                                 (int16_t)s_runtime.ui.logical_preset);
    gp100_settings_update_crc(&s_runtime.settings);
    return true;
}

static bool GP100_ApplicationSaveSysExPreset(uint16_t userIndex)
{
    gp100_preset_record_t record;
    uint32_t address;

    if (!s_persistenceConfigured ||
        userIndex >= GP100_USER_PRESETS ||
        !gp100_preset_flash_address(userIndex, &address))
    {
        return false;
    }
    record = s_runtime.preset;
    gp100_firmware_runtime_restore_patch_tempo(&s_runtime, &record);
    if (s_sysexSaveCopy)
    {
        if (!gp100_preset_set_name(&record, s_sysexSaveCopyName))
        {
            return false;
        }
        gp100_preset_update_crc(&record);
    }
    if (!gp100_patch_validate_stored(&record))
    {
        return false;
    }
    if (!GP100_ApplicationWritePreset(address, &record))
    {
        ++s_status.persistence_errors;
        return false;
    }
    gp100_firmware_runtime_mark_preset_saved(&s_runtime, address, &record);
    ++s_status.preset_writes;
    return true;
}

static bool GP100_ApplicationSaveSysExCabinet(uint8_t userIndex,
                                              bool reload)
{
    uint32_t address;

    if (!s_persistenceConfigured ||
        userIndex >= GP100_CABINET_USER_COUNT ||
        !gp100_cabinet_flash_offset(
            GP100_CABINET_FACTORY_COUNT + userIndex, &address))
    {
        return false;
    }
    if (!GP100_ApplicationUpdateFlash(
            address, s_sysexSession.cabinet_completed_record,
            sizeof(s_sysexSession.cabinet_completed_record)))
    {
        ++s_status.persistence_errors;
        return false;
    }
    if (reload && !GP100_AudioBindingInvalidateCabinet(
                      (uint16_t)(GP100_CABINET_FACTORY_COUNT +
                                 userIndex)))
    {
        ++s_status.audio_sync_errors;
    }
    ++s_status.cabinet_writes;
    return true;
}

static bool GP100_ApplicationSaveSysExUserAmp(
    uint8_t userIndex,
    bool reload)
{
    uint8_t descriptor[GP100_USER_AMP_DESCRIPTOR_RECORD_BYTES];
    const uint8_t *blob =
        s_sysexSession.user_amp_completed_package +
        GP100_SYSEX_USER_AMP_METADATA_BYTES;
    gp100_user_amp_model_layout_t model;
    uint32_t descriptorAddress;
    uint32_t blobAddress;

    if (!s_persistenceConfigured ||
        !gp100_user_amp_model_layout(
            blob, GP100_SYSEX_USER_AMP_BLOB_BYTES, &model) ||
        !gp100_user_amp_flash_offsets(
            userIndex, &descriptorAddress, &blobAddress) ||
        !gp100_user_amp_build_descriptor_record(
            userIndex, true, s_sysexSession.user_amp_completed_package,
            descriptor))
    {
        return false;
    }
    /* Publish the presence descriptor only after the validated blob is
     * durable. */
    if (!GP100_ApplicationUpdateFlash(
            blobAddress, blob, GP100_SYSEX_USER_AMP_BLOB_BYTES) ||
        !GP100_ApplicationUpdateFlash(
            descriptorAddress, descriptor, sizeof(descriptor)))
    {
        ++s_status.persistence_errors;
        return false;
    }
    if (reload && !GP100_AudioBindingInvalidateUserAmp(userIndex))
    {
        ++s_status.audio_sync_errors;
    }
    ++s_status.user_amp_writes;
    return true;
}

static bool GP100_ApplicationSaveSysExUserAmpDescriptor(
    uint8_t userIndex,
    bool reload)
{
    uint8_t descriptor[GP100_USER_AMP_DESCRIPTOR_RECORD_BYTES];
    uint32_t descriptorAddress;
    uint32_t blobAddress;
    const gp100_sysex_user_amp_record_t *record =
        &s_sysexSession.user_amp_completed_record;

    if (!s_persistenceConfigured ||
        !gp100_user_amp_flash_offsets(
            userIndex, &descriptorAddress, &blobAddress) ||
        !gp100_user_amp_build_descriptor_record(
            userIndex, record->present, record->metadata, descriptor))
    {
        return false;
    }
    (void)blobAddress;
    if (!GP100_ApplicationUpdateFlash(
            descriptorAddress, descriptor, sizeof(descriptor)))
    {
        ++s_status.persistence_errors;
        return false;
    }
    if (reload && !GP100_AudioBindingInvalidateUserAmp(userIndex))
    {
        ++s_status.audio_sync_errors;
    }
    ++s_status.user_amp_writes;
    return true;
}

static bool GP100_LoadUserAmp(
    void *context,
    uint8_t userIndex,
    gp100_sysex_user_amp_record_t *record)
{
    const uint8_t *stored;
    uint32_t descriptorAddress;
    uint32_t blobAddress;

    (void)context;
    if (record == NULL ||
        !gp100_user_amp_flash_offsets(
            userIndex, &descriptorAddress, &blobAddress))
    {
        return false;
    }
    (void)blobAddress;
    stored = GP100_FlashPointer(
        descriptorAddress, GP100_USER_AMP_DESCRIPTOR_RECORD_BYTES);
    if (stored != NULL && gp100_user_amp_decode_descriptor_record(
                              userIndex, stored, record))
    {
        return true;
    }
    return gp100_sysex_user_amp_make_factory_record(userIndex, record);
}

static bool GP100_LoadUserCabinet(
    void *context,
    uint8_t userIndex,
    uint8_t record[GP100_CABINET_RECORD_SIZE])
{
    const uint8_t *stored;
    uint32_t address;

    (void)context;
    if (record == NULL || userIndex >= GP100_CABINET_USER_COUNT ||
        !gp100_cabinet_flash_offset(
            GP100_CABINET_FACTORY_COUNT + userIndex, &address))
    {
        return false;
    }
    stored = GP100_FlashPointer(address, GP100_CABINET_RECORD_SIZE);
    if (stored == NULL)
    {
        return false;
    }
    memcpy(record, stored, GP100_CABINET_RECORD_SIZE);
    return true;
}

/* The name stored in front of a user cab's taps (see the app's Cab IRs): plain printable text, else the slot has no name. */
static bool GP100_UserCabinetName(unsigned slot, char name[17])
{
    uint32_t address;
    const uint8_t *stored;
    size_t length = 0u;

    if (slot >= GP100_CABINET_USER_COUNT ||
        !gp100_cabinet_flash_offset(GP100_CABINET_FACTORY_COUNT + slot, &address) ||
        (stored = GP100_FlashPointer(address, GP100_CABINET_NAME_SIZE)) == NULL)
    {
        return false;
    }
    while (length < GP100_CABINET_NAME_SIZE && stored[length] != 0u)
    {
        if (stored[length] < 0x20u || stored[length] > 0x7eu)
        {
            return false;                    /* erased flash (0xFF) or junk */
        }
        name[length] = (char)stored[length];
        ++length;
    }
    name[length] = '\0';
    return length != 0u;
}

/* Either jump into a recovery image we recognise, or restart without the device record (see main.c). The second way
 * needs a record in the expected form, so that the updater can save it before it is erased. */
static bool GP100_ApplicationRecoveryPossible(void)
{
    uint8_t record[GP100_DEVICE_RECORD_SIZE];

    return s_stockRecoveryAvailable ||
        (s_status.persistence_configured && GP100_StockRecoveryReadDeviceRecord(record));
}

static bool GP100_ApplicationRequestMaintenance(const gp100_sysex_view_t *request)
{
    enum { kUnavailable, kAccepted, kBusy };
    bool wipe = request->address == GP100_SYSEX_SYSTEM_ERASE_USER_DATA;
    const uint8_t eraseConfirmation[] = {'W', 'I', 'P', 'E'};
    uint8_t reply = kUnavailable;

    if (request->device_id != GP100_SYSEX_FACTORY_DEVICE_ID ||
        request->message_class != GP100_SYSEX_RESPONSE_CLASS ||
        s_midiResponseSize != 0u)
    {
        return false;
    }
    if (wipe ? request->payload_length != sizeof(eraseConfirmation) ||
                   memcmp(request->payload, eraseConfirmation, sizeof(eraseConfirmation)) != 0
             : request->payload_length != 0u)
    {
        return false;
    }
    if (wipe ? s_status.persistence_configured : GP100_ApplicationRecoveryPossible())
    {
        reply = (s_maintenanceRequest != kGP100_MaintenanceNone ||
                 s_factoryResetPending || s_runtime.preset_modified ||
                 s_settingsWriter.dirty_countdown != 0u || s_sysexGenrePending)
            ? kBusy : kAccepted;
    }
    if (!gp100_sysex_build_response(request->address, &reply, sizeof(reply),
            s_midiResponse, sizeof(s_midiResponse), &s_midiResponseSize))
    {
        return false;
    }
    if (reply == kAccepted)
    {
        s_maintenanceRequestedMs = g_gp100_board_state.milliseconds;
        s_maintenanceRequest = wipe ? kGP100_MaintenanceEraseUserData : kGP100_MaintenanceRecovery;
    }
    return true;
}

static bool GP100_ApplicationReadDeviceRecord(const gp100_sysex_view_t *request)
{
    uint8_t record[GP100_DEVICE_RECORD_SIZE];
    uint8_t reply[1u + 2u * GP100_DEVICE_ID_SIZE + GP100_DEVICE_SUBSTITUTION_SIZE] = {0};
    size_t replyLength = 1u;
    size_t encodedLength;

    if (request->device_id != GP100_SYSEX_FACTORY_DEVICE_ID ||
        request->message_class != GP100_SYSEX_REQUEST_CLASS ||
        request->payload_length != 0u || s_midiResponseSize != 0u)
    {
        return false;
    }
    if (GP100_StockRecoveryReadDeviceRecord(record) &&
        gp100_sysex_nibble_encode(record, GP100_DEVICE_ID_SIZE, &reply[1],
            2u * GP100_DEVICE_ID_SIZE, &encodedLength))
    {
        reply[0] = 1u;
        memcpy(&reply[1u + encodedLength], &record[GP100_DEVICE_ID_SIZE],
            GP100_DEVICE_SUBSTITUTION_SIZE);
        replyLength = sizeof(reply);
    }
    return gp100_sysex_build_response(request->address, reply, replyLength,
        s_midiResponse, sizeof(s_midiResponse), &s_midiResponseSize);
}

static bool GP100_ApplicationHandleSysEx(
    void *context,
    bool dataPath,
    const uint8_t *message,
    size_t messageLength)
{
    const gp100_sysex_live_hooks_t hooks = {
        .load_preset = GP100_LoadPreset,
        .load_cabinet = GP100_LoadUserCabinet,
        .load_user_amp = GP100_LoadUserAmp,
        .context = NULL,
        .session = &s_sysexSession,
        .load_stored_preset = GP100_LoadStoredPreset,
        .load_factory_preset = GP100_LoadFactoryPreset
    };
    gp100_sysex_live_result_t result;
    gp100_sysex_live_status_t status;
    gp100_application_source_t activePresetSource = s_status.preset_source;
    size_t responseSize;
    gp100_sysex_view_t request;

    (void)context;
    s_sysexUiUpdates = GP100_UI_UPDATE_NONE;
    s_sysexSavePending = false;
    if (gp100_sysex_parse(message, messageLength, &request))
    {
        if (request.address == GP100_SYSEX_SYSTEM_ENTER_RECOVERY ||
            request.address == GP100_SYSEX_SYSTEM_ERASE_USER_DATA)
        {
            return GP100_ApplicationRequestMaintenance(&request);
        }
        if (request.address == GP100_SYSEX_SYSTEM_READ_DEVICE_RECORD)
        {
            return GP100_ApplicationReadDeviceRecord(&request);
        }
        if (request.address == GP100_OG_EDIT_WATCH && request.message_class == GP100_SYSEX_REQUEST_CLASS &&
            s_midiResponseSize == 0u)
        {
            gp100_change_notice_watch(&s_changeNotice, g_gp100_board_state.milliseconds);
            return gp100_og_edit_build_status(request.address, GP100_OG_EDIT_OK,
                s_midiResponse, sizeof(s_midiResponse), &s_midiResponseSize);
        }
    }
    if (dataPath && s_midiResponseSize != 0u)
    {
        ++s_status.sysex_response_overruns;
        return false;
    }
    status = gp100_sysex_live_handle(
        &s_runtime, &hooks, message, messageLength,
        s_midiResponse, sizeof(s_midiResponse), &responseSize, &result);
    if (status < GP100_SYSEX_LIVE_APPLIED || !result.preset_loaded)
    {
        s_status.preset_source = activePresetSource;
    }
    if ((status == GP100_SYSEX_LIVE_RESPONSE ||
         status == GP100_SYSEX_LIVE_ACTION) &&
        result.cabinet_record_ready)
    {
        s_sysexCabinetUserIndex = result.cabinet_user_index;
        s_sysexCabinetPending = true;
        s_sysexCabinetReloadPending = result.cabinet_reload_requested;
    }
    if (status == GP100_SYSEX_LIVE_RESPONSE &&
        result.user_amp_package_ready)
    {
        s_sysexUserAmpIndex = result.user_amp_index;
        s_sysexUserAmpPending = true;
        s_sysexUserAmpReloadPending = result.user_amp_reload_requested;
    }
    if (status == GP100_SYSEX_LIVE_ACTION &&
        result.user_amp_descriptor_ready)
    {
        s_sysexUserAmpDescriptorIndex = result.user_amp_index;
        s_sysexUserAmpDescriptorPending = true;
        s_sysexUserAmpDescriptorReloadPending =
            result.user_amp_reload_requested;
    }
    if (status == GP100_SYSEX_LIVE_RESPONSE)
    {
        s_midiResponseSize = responseSize;
        ++s_status.sysex_reads;
        s_sysexPedalVolumeChanged |= result.pedal_volume_changed;
        if (result.save_user_preset_requested)
        {
            s_sysexSaveUserIndex = result.save_user_preset_index;
            s_sysexSavePending = true;
            s_sysexSaveCopy = result.save_copy_requested;
            memcpy(s_sysexSaveCopyName, result.save_copy_name, sizeof(s_sysexSaveCopyName));
        }
        if (result.preset_changed)
        {
            s_sysexUiUpdates |= result.preset_loaded
                ? GP100_UI_UPDATE_PRESET_LOAD
                : GP100_UI_UPDATE_PRESET;
            s_sysexUiUpdates |= GP100_UI_UPDATE_REDRAW;
            if (result.preset_loaded)
            {
                ++s_status.preset_loads;
            }
        }
        if (result.settings_changed)
        {
            s_sysexUiUpdates |= GP100_UI_UPDATE_SETTINGS;
        }
        if (result.outputs_changed)
        {
            s_sysexUiUpdates |= GP100_UI_UPDATE_REDRAW;
        }
        if (result.looper_changed)
        {
            s_sysexUiUpdates |= GP100_UI_UPDATE_LOOPER | GP100_UI_UPDATE_REDRAW;
        }
        if (result.tuner_changed)
        {
            s_sysexUiUpdates |= GP100_UI_UPDATE_MODE | GP100_UI_UPDATE_REDRAW;
        }
        return true;
    }
    if (status == GP100_SYSEX_LIVE_APPLIED)
    {
        ++s_status.sysex_writes;
        if (result.preset_changed)
        {
            s_sysexUiUpdates |= result.preset_loaded
                ? GP100_UI_UPDATE_PRESET_LOAD
                : GP100_UI_UPDATE_PRESET;
        }
        if (result.preset_loaded)
        {
            ++s_status.preset_loads;
        }
        if (result.settings_changed)
        {
            s_sysexUiUpdates |= GP100_UI_UPDATE_SETTINGS;
        }
        if (result.genre_changed)
        {
            s_sysexGenrePending = true;
        }
        if (result.looper_changed)
        {
            s_sysexUiUpdates |= GP100_UI_UPDATE_LOOPER;
        }
        if (result.rhythm_changed)
        {
            s_sysexUiUpdates |= GP100_UI_UPDATE_DRUM;
        }
        s_sysexUiUpdates |= GP100_UI_UPDATE_REDRAW;
        return true;
    }
    if (status == GP100_SYSEX_LIVE_ACTION)
    {
        if (result.save_user_preset_requested)
        {
            s_sysexSaveUserIndex = result.save_user_preset_index;
            s_sysexSavePending = true;
            s_sysexSaveCopy = false;
            return true;
        }
        if (result.factory_reset_requested)
        {
            s_factoryResetPending = true;
            ++s_status.factory_reset_requests;
            return true;
        }
        if (result.cabinet_record_ready || result.user_amp_descriptor_ready)
        {
            return true;
        }
    }
    if (status == GP100_SYSEX_LIVE_UNHANDLED)
    {
        ++s_status.sysex_unhandled;
    }
    return false;
}

/* A new install (no OpenGP100 settings stored yet) starts with Global BPM on, as the stored defaults say; the app's
 * build option (GP100_FEATURE_PATCH_BPM_DEFAULT) makes it start off. Upgrades keep their own record. */
static void GP100_ApplyNewInstallDefaults(gp100_settings_record_t *settings, bool newInstall)
{
    if (newInstall && gp100_feature_enabled(GP100_FEATURE_PATCH_BPM_DEFAULT))
    {
        (void)gp100_settings_set_i16(settings, GP100_SETTINGS_TEMPO_SOURCE, 0);
        gp100_settings_update_crc(settings);
    }
}

static bool GP100_LoadSettings(gp100_settings_record_t *settings,
                               uint32_t *repairs)
{
    const uint8_t *store = GP100_FlashPointer(GP100_SETTINGS_STORE_BASE, GP100_SETTINGS_STORE_BYTES);
    const bool newInstall = !gp100_settings_store_has_record(store);

    if (gp100_settings_store_load(
            store,
            GP100_FlashPointer(GP100_SETTINGS_FLASH_BASE, GP100_SETTINGS_FLASH_BYTES),
            settings))
    {
        s_status.settings_source = kGP100_ApplicationSourceFlash;
    }
    else
    {
        s_status.settings_source = kGP100_ApplicationSourceFactoryFallback;
        if (!gp100_make_factory_settings(settings))
        {
            return false;
        }
    }
    GP100_ApplyNewInstallDefaults(settings, newInstall);
    *repairs = gp100_settings_normalize(
        settings, GP100_LANGUAGE_COUNT);
    s_status.settings_repairs = *repairs;
    return true;
}

static uint16_t GP100_CurrentPresetFromSettings(
    const gp100_settings_record_t *settings)
{
    int16_t storedPreset;

    if (!gp100_settings_get_i16(
            settings, GP100_SETTINGS_CURRENT_PRESET, &storedPreset) ||
        storedPreset < 0 ||
        storedPreset >= (int16_t)GP100_USER_PRESETS)
    {
        return 0u;
    }
    const uint16_t position = gp100_preset_order_position(&s_presetOrder, (uint16_t)storedPreset);
    return position < GP100_USER_PRESETS ? position : 0u;
}

static gp100_settings_record_t GP100_SettingsForStorage(void)
{
    gp100_settings_record_t stored = s_runtime.settings;
    int16_t position;

    /* Keeping the stable slot here lets the order change atomically without
     * writing the settings journal or recalling the currently playing patch. */
    if (gp100_settings_get_i16(&stored, GP100_SETTINGS_CURRENT_PRESET, &position) &&
        position >= 0 && position < (int16_t)GP100_USER_PRESETS)
    {
        (void)gp100_settings_set_i16(&stored, GP100_SETTINGS_CURRENT_PRESET,
                                     s_presetOrder.slots[position]);
        gp100_settings_update_crc(&stored);
    }
    return stored;
}

static void GP100_LoadGenreCatalog(gp100_genre_catalog_t *catalog,
                                   size_t *nextSlot)
{
    const uint8_t *region = GP100_FlashPointer(
        GP100_GENRE_FLASH_BASE, GP100_GENRE_FLASH_BYTES);
    if (region != NULL && gp100_genre_record_find_latest(
                              region, GP100_GENRE_FLASH_BYTES,
                              catalog, NULL, nextSlot))
    {
        s_status.genre_source = kGP100_ApplicationSourceFlash;
        return;
    }
    (void)gp100_genre_catalog_make_factory(catalog);
    *nextSlot = 0u;
    s_status.genre_source = kGP100_ApplicationSourceFactoryFallback;
}

static void GP100_LoadExpressionCalibration(
    gp100_expression_calibration_values_t *calibration,
    size_t *nextSlot)
{
    const uint8_t *region = GP100_FlashPointer(
        GP100_EXPRESSION_CALIBRATION_FLASH_BASE,
        GP100_EXPRESSION_CALIBRATION_FLASH_BYTES);

    calibration->heel = GP100_EXPRESSION_FALLBACK_HEEL;
    calibration->toe = GP100_EXPRESSION_FALLBACK_TOE;
    calibration->trigger = GP100_EXPRESSION_FALLBACK_TRIGGER;
    s_status.expression_calibration_source =
        kGP100_ApplicationSourceDevelopmentFallback;
    *nextSlot = 0u;
    if (region != NULL &&
        gp100_expression_calibration_find_latest(
            region, GP100_EXPRESSION_CALIBRATION_FLASH_BYTES,
            calibration, NULL, nextSlot) &&
        gp100_expression_calibration_values_are_usable(calibration))
    {
        s_status.expression_calibration_source =
            kGP100_ApplicationSourceFlash;
    }
    else
    {
        calibration->heel = GP100_EXPRESSION_FALLBACK_HEEL;
        calibration->toe = GP100_EXPRESSION_FALLBACK_TOE;
        calibration->trigger = GP100_EXPRESSION_FALLBACK_TRIGGER;
    }
    s_status.expression_calibration_heel = calibration->heel;
    s_status.expression_calibration_toe = calibration->toe;
    s_status.expression_activation_threshold =
        gp100_expression_calibration_switch_threshold(calibration);
}

/* The user's NAM captures sit in flash and are read in place. */
static const uint8_t *GP100_CaptureSlotReader(uint8_t slot, size_t *size)
{
    if (slot >= GP100_CAPTURE_SLOT_COUNT)
    {
        return NULL;
    }
    if (size != NULL)
    {
        *size = GP100_CAPTURE_SLOT_BYTES;
    }
    return GP100_FlashPointer(GP100_CAPTURE_SLOT_ADDRESS(slot), GP100_CAPTURE_SLOT_BYTES);
}

/* A capture store or delete that the SysEx handler left for us (the flash cannot be written inside the handler). */
static void GP100_ApplicationServiceCaptureJob(void)
{
    gp100_og_edit_capture_job_t job;
    const uint32_t address = GP100_CAPTURE_SLOT_ADDRESS(0u);

    if (!gp100_og_edit_take_capture_job(&job))
    {
        return;
    }
    if (GP100_ApplicationUpdateFlash(address + (uint32_t)job.slot * GP100_CAPTURE_SLOT_BYTES,
                                     job.data, job.size))
    {
        ++s_status.sysex_writes;
    }
    /* A failed write may still have erased or partly written the slot: NAM checks it again either way. */
    gp100_nam_captures_changed();
}

/* A user cabinet slot becomes what it was before the first upload. */
static void GP100_ApplicationServiceCabinetDelete(void)
{
    uint8_t slot;

    /* An upload that waits for its flash write uses the same record: that one first. */
    if (s_sysexCabinetPending || !gp100_og_edit_take_cabinet_delete(&slot))
    {
        return;
    }
    memset(s_sysexSession.cabinet_completed_record, 0xff, sizeof(s_sysexSession.cabinet_completed_record));
    if (GP100_ApplicationSaveSysExCabinet(slot, true))
    {
        ++s_status.sysex_writes;
    }
}

static void GP100_ApplicationReadPedal(uint16_t values[5])
{
    values[0] = s_expressionValue;
    values[1] = s_expressionPeak;
    values[2] = s_runtime.calibration_heel;
    values[3] = s_runtime.calibration_toe;
    values[4] = s_eventRouter.expression_activation_threshold;
    s_expressionPeak = s_expressionValue;
}

static bool GP100_ApplicationSaveCalibration(const gp100_expression_calibration_values_t *values);
static void GP100_ApplicationQueueSettings(void);
static void GP100_ApplicationStoreWaitingSettings(void);

/* A calibration or a new order of the presets from the computer. */
static void GP100_ApplicationServiceCalibrationAndOrder(void)
{
    gp100_expression_calibration_values_t values;
    uint8_t from;
    uint8_t to;

    if (gp100_og_edit_take_calibration(&values) && GP100_ApplicationSaveCalibration(&values))
    {
        ++s_status.sysex_writes;
    }
    if (gp100_og_edit_take_preset_move(&from, &to))
    {
        const gp100_preset_reorder_t move = {.cursor = to, .from = from, .moving = true};
        /* Somebody carries a preset on the pedal right now: the positions there would not be right any more. */
        if (!s_runtime.ui.global.reorder.moving && GP100_ApplicationCommitPresetOrder(&move))
        {
            ++s_status.sysex_writes;
            GP100_ApplicationQueueSettings();
            s_sysexUiUpdates |= GP100_UI_UPDATE_REDRAW;      /* the number of the preset that plays */
        }
        else
        {
            ++s_status.persistence_errors;
        }
    }
}

/* The user effect slots (effect builder recipes) sit in flash and are read in place. */
static const uint8_t *GP100_FxSlotReader(uint8_t slot, size_t *size)
{
    if (slot >= GP100_FX_SLOT_COUNT)
    {
        return NULL;
    }
    if (size != NULL)
    {
        *size = GP100_FX_SLOT_BYTES;
    }
    return GP100_FlashPointer(GP100_FX_SLOT_ADDRESS(slot), GP100_FX_SLOT_BYTES);
}

/* Which stored presets use user effect slot `slot` (for the app's "used by presets" warning). */
static size_t GP100_FxSlotUsage(uint8_t slot, uint16_t *positions, size_t capacity)
{
    return gp100_patch_modulation_usage(GP100_LoadStoredPreset, GP100_USER_PRESETS,
                                        (uint16_t)(GP100_MODULATION_USER_FX + slot), positions, capacity);
}

static bool GP100_ApplicationSyncAudio(bool presetRecalled, bool presetEdited);

/* A user effect slot store or delete that the SysEx handler left for us. */
static void GP100_ApplicationServiceFxSlotJob(void)
{
    gp100_og_edit_capture_job_t job;

    if (!gp100_og_edit_take_fx_slot_job(&job))
    {
        return;
    }
    if (GP100_ApplicationUpdateFlash(GP100_FX_SLOT_ADDRESS(job.slot), job.data, job.size))
    {
        ++s_status.sysex_writes;
    }
    /* A failed write may still have erased or partly written the slot: read it again either way. */
    gp100_fx_slots_changed();
    for (size_t i = 0u; i < GP100_PATCH_MAX_BLOCKS; ++i)
    {
        const gp100_effect_slot_state_t *slot = &s_runtime.effects.slots[i];
        if (slot->algorithm_loaded && slot->family == GP100_EFFECT_MODULATION &&
            slot->algorithm_index == GP100_MODULATION_USER_FX + job.slot)
        {
            /* The effect plays now. Its new recipe may need more memory and cost more: fade out, give the chain its
             * memory anew and check the DSP limit, as for a preset change. */
            (void)GP100_ApplicationSyncAudio(true, false);
            break;
        }
    }
}

bool GP100_ApplicationInitialize(void)
{
    gp100_edit_screen_set_user_cab_names(GP100_UserCabinetName);
    gp100_preset_record_t preset;
    gp100_settings_record_t settings;
    gp100_expression_calibration_values_t calibration;
    uint32_t settingsRepairs;
    uint16_t initialPreset;
    size_t calibrationNextSlot;
    size_t genreNextSlot;

    memset(&s_runtime, 0, sizeof(s_runtime));
    gp100_nam_set_cycle_counter(GP100_ApplicationReadCycles);
    gp100_og_edit_set_diagnostics_reader(GP100_ApplicationReadDiagnostics);
    gp100_og_edit_set_usb_audio_handler(GP100_ApplicationSetUsbAudioAllowed);
    gp100_og_edit_set_input_handler(GP100_AudioBindingSetComputerInput);
    gp100_og_edit_set_pedal_reader(GP100_ApplicationReadPedal);
    gp100_og_edit_set_capture_reader(GP100_CaptureSlotReader);
    gp100_fx_slots_set_reader(GP100_FxSlotReader);
    gp100_og_edit_set_fx_usage_reader(GP100_FxSlotUsage);
    gp100_nam_set_user_capture_reader(GP100_CaptureSlotReader);
    s_settingsWriter = (gp100_settings_writer_t){0};
    s_stockRecoveryAvailable = GP100_StockRecoveryAvailable();
    s_maintenanceRequest = kGP100_MaintenanceNone;
    memset(&s_status, 0, sizeof(s_status));
    s_displayRetryPending = false;
    s_status.persistence_configured = s_persistenceConfigured;
    memset(&s_eventRouter, 0, sizeof(s_eventRouter));
    gp100_analog_control_init(&s_analogControl);
    s_expressionValue = 0u;
    s_hardwareTestTunerValue = 0u;
    gp100_sysex_live_session_reset(&s_sysexSession);
    GP100_LoadGenreCatalog(&s_sysexSession.genre_catalog, &genreNextSlot);
    GP100_LoadExpressionCalibration(&calibration, &calibrationNextSlot);
    gp100_preset_order_load(GP100_FlashPointer(GP100_PRESET_ORDER_BASE, GP100_PRESET_ORDER_BYTES),
                           &s_presetOrder);
    s_eventRouter.expression_toe = calibration.toe;
    s_eventRouter.expression_activation_threshold =
        s_status.expression_activation_threshold;
    if (!GP100_LoadSettings(&settings, &settingsRepairs))
    {
        return false;
    }
    gp100_patch_restore_limits(&settings.bytes[GP100_SETTINGS_DSP_OFFSET]);
    initialPreset = GP100_CurrentPresetFromSettings(&settings);
    (void)gp100_settings_set_i16(&settings, GP100_SETTINGS_CURRENT_PRESET, (int16_t)initialPreset);
    gp100_settings_update_crc(&settings);
    if (!GP100_LoadPreset(NULL, initialPreset, &preset) ||
        !gp100_genre_writer_init(&s_genreWriter, genreNextSlot) ||
        !gp100_expression_calibration_writer_init(
            &s_calibrationWriter, calibrationNextSlot) ||
        !gp100_firmware_runtime_init(
            &s_runtime, initialPreset, &preset, &settings,
            s_looperStorage,
            sizeof(s_looperStorage) / sizeof(s_looperStorage[0]),
            calibration.heel,
            calibration.toe) ||
        !gp100_looper_set_mono_overdub_backup(
            &s_runtime.looper, s_monoOverdubBackup, GP100_LOOPER_MONO_BACKUP_SAMPLES) ||
        !gp100_looper_set_undo_memory(&s_runtime.looper, s_looperUndo, GP100_LOOPER_UNDO_WORDS) ||
        !GP100_AudioBindingInitialize(&s_runtime))
    {
        return false;
    }
    s_runtime.ui.patch_editor.live_preview = !gp100_feature_enabled(GP100_FEATURE_NO_LIVE_PREVIEW);
    gp100_play_set_left_hold_tap_tempo(gp100_feature_enabled(GP100_FEATURE_LEFT_HOLD_TAP_TEMPO));
    gp100_ui_runtime_leave_out(gp100_feature_enabled(GP100_FEATURE_NO_LOOPER), gp100_feature_enabled(GP100_FEATURE_NO_DRUMS));
    s_previewWaiting = false;
    if (settingsRepairs != GP100_SETTINGS_REPAIR_NONE)
    {
        s_runtime.settings_dirty = true;
        gp100_settings_writer_mark_dirty(&s_settingsWriter);
    }
    s_settingsToSave = GP100_SettingsForStorage();
    s_audioRhythmEnabled = s_runtime.rhythm.enabled;
    memset(&s_midiRuntime, 0, sizeof(s_midiRuntime));
    gp100_midi_stream_reset(&s_midiStream);
    s_midiResponseSize = 0u;
    s_sysexUiUpdates = GP100_UI_UPDATE_NONE;
    s_sysexSavePending = false;
    s_sysexGenrePending = false;
    s_factoryResetPending = false;
    s_sysexCabinetPending = false;
    s_sysexCabinetReloadPending = false;
    s_sysexUserAmpPending = false;
    s_sysexUserAmpDescriptorPending = false;
    s_sysexUserAmpReloadPending = false;
    s_sysexUserAmpDescriptorReloadPending = false;
    s_hardwareTestPedalValue = 0u;
    s_hardwareTestTickMs = g_gp100_board_state.milliseconds;
    s_lastSettingsServiceMs = g_gp100_board_state.milliseconds;
    s_midiRuntime.controls.ui = &s_runtime.ui;
    s_midiRuntime.controls.preset = &s_runtime.preset;
    s_midiRuntime.controls.settings = &s_runtime.settings;
    s_midiRuntime.controls.looper = &s_runtime.looper;
    s_midiRuntime.controls.effects = &s_runtime.effects;
    s_midiRuntime.controls.rhythm = &s_runtime.rhythm;
    s_midiRuntime.catalog = &s_runtime.catalog;
    s_midiRuntime.chain = &s_runtime.chain;
    s_midiRuntime.output = &s_runtime.output;
    s_midiRuntime.load_preset = GP100_LoadPreset;
    s_midiRuntime.handle_sysex = GP100_ApplicationHandleSysEx;
    s_midiRuntime.context = NULL;
    gp100_midi_runtime_reset(&s_midiRuntime);
    s_status.initialized = true;
    g_gp100_board_state.initialized |= kGP100_InitApplication;
    return true;
}

bool GP100_ApplicationSelectStartupMode(uint32_t gpio1Snapshot)
{
    if (!s_status.initialized)
    {
        return false;
    }
    return gp100_ui_runtime_set_mode(
        &s_runtime.ui, gp100_ui_startup_mode(gpio1Snapshot),
        &s_runtime.preset, &s_runtime.settings);
}

static void GP100_LoadPresetName(uint16_t position, char name[GP100_PRESET_NAME_SIZE + 1u])
{
    gp100_preset_record_t preset;

    if (name == NULL)
    {
        return;
    }
    memcpy(name, "Empty", sizeof("Empty"));
    if (GP100_LoadStoredPreset(NULL, position, &preset) ||
        GP100_LoadFactoryPreset(NULL, position, &preset))
    {
        gp100_preset_name(&preset, name);
    }
}

static void GP100_ApplicationCountFlush(gp100_display_flush_result_t result)
{
    if (result == GP100_DISPLAY_FLUSHED)
    {
        ++s_status.display_frames;
        s_displayRetried = false;
    }
    else if (result < GP100_DISPLAY_UNCHANGED)
    {
        ++s_status.display_errors;
        if (result == GP100_DISPLAY_FLUSH_TRANSFER_FAILED && !s_displayRetried)
        {
            s_displayFailedAtMs = g_gp100_board_state.milliseconds;
            s_displayRetryPending = true;
        }
    }
}

/* In the main loop the picture goes out in strips, one per pass (GP100_ApplicationContinueDisplay); anywhere else at once. */
static gp100_display_flush_result_t GP100_ApplicationFlushDisplay(void)
{
    const gp100_display_flush_result_t result = s_inService
        ? gp100_display_begin(&s_framebuffer, &s_displayHooks)
        : gp100_display_flush(&s_framebuffer, &s_displayHooks);

    GP100_ApplicationCountFlush(result);
    return result;
}

static bool GP100_ApplicationContinueDisplay(void)
{
    if (!s_status.display_initialized || !gp100_display_is_sending(&s_framebuffer))
    {
        return false;
    }
    GP100_ApplicationCountFlush(gp100_display_continue(&s_framebuffer, &s_displayHooks));
    return true;
}

/* Cycle counter and load numbers for the audio interrupt (the DIAGNOSTICS command below reports them to the PC app). */
static uint32_t GP100_ApplicationReadCycles(void)
{
    return DWT->CYCCNT;
}

static volatile uint32_t s_serviceLoops;

static void GP100_ApplicationPutU32(uint8_t *out, uint32_t value)
{
    out[0] = (uint8_t)value;
    out[1] = (uint8_t)(value >> 8);
    out[2] = (uint8_t)(value >> 16);
    out[3] = (uint8_t)(value >> 24);
}

static void GP100_ApplicationSetUsbAudioAllowed(bool allowed)
{
    GP100_USB_SetAudioRefused(!allowed);
}

/* OG edit DIAGNOSTICS (read-only, for test tools and the PC app). Layout version 1, little-endian:
 *  0 layout (1)    1 audio block budget (cycles)   5 last block   9 peak block   13 NAM peak (cycles)
 * 17 over-budget blocks   21 late TX blocks   25 milliseconds since start   29 main loop passes
 * 33 audio blocks processed   37 audio processing errors
 * 41 NAM guard tripped (0/1)   42 load (percent) when it tripped   43 NAM blocks loaded   44 NAM ran in the last block
 * 45 NAM input peak (f32)   49 NAM output peak (f32; 1.0 = chain full scale); all peaks restart with reset
 * 53 board peripheral_errors   57 board fault   61 board initialized flags   65 application audio running
 * 66 audio binding running   67 MPU regions   68 MPU region 8 RASR (cacheable OCRAM)
 * 72 host streams USB audio (the lower DSP limit is in force)   73 blocks switched off in what runs (over the limit)
 * 74 the USB sound card is switched off (the app asked the pedal to refuse audio streams)
 * 75 bit mask of the block ids 0..7 switched off in what runs (bit n = block id n); all 32 at 78 (u32)
 * 76 DSP limit standalone   77 DSP limit while USB audio streams (charge units; the app can change them)
 * 78 bit mask like 75 for all block ids (u32; a chain can hold more than 8 blocks)
 * 82 longest pass of the main loop (cycles): how long a press can wait. Restarts with the peaks
 * 86 the step at which the last failed start of the sound stopped (gp100_audio_step_t; 0 = it never failed)   87 tries after it
 * 88 the converter: address   89 registers written   90 its two lines (codec_startup.h) */
static size_t GP100_ApplicationReadDiagnostics(uint8_t *out, size_t capacity, bool resetPeaks)
{
    gp100_audio_load_t load;
    gp100_audio_binding_status_t audio;

    if (capacity < 91u)
    {
        return 0u;
    }
    GP100_AudioTransportGetLoad(&load);
    GP100_AudioBindingGetStatus(&audio);
    out[0] = 1u;
    GP100_ApplicationPutU32(&out[1], load.budget_cycles);
    GP100_ApplicationPutU32(&out[5], load.last_cycles);
    GP100_ApplicationPutU32(&out[9], load.peak_cycles);
    GP100_ApplicationPutU32(&out[13], gp100_nam_peak_cycles());
    GP100_ApplicationPutU32(&out[17], load.over_budget_blocks);
    GP100_ApplicationPutU32(&out[21], load.late_tx_blocks);
    GP100_ApplicationPutU32(&out[25], g_gp100_board_state.milliseconds);
    GP100_ApplicationPutU32(&out[29], s_serviceLoops);
    GP100_ApplicationPutU32(&out[33], audio.processed_blocks);
    GP100_ApplicationPutU32(&out[37], audio.processing_errors);
    out[41] = gp100_nam_guard_tripped() ? 1u : 0u;
    out[42] = (uint8_t)(gp100_nam_guard_trip_percent() > 255u ? 255u : gp100_nam_guard_trip_percent());
    out[43] = (uint8_t)(gp100_nam_loaded_count() > 255u ? 255u : gp100_nam_loaded_count());
    out[44] = gp100_nam_running() ? 1u : 0u;
    {
        float levels[2];
        uint32_t bits;
        gp100_nam_peak_levels(&levels[0], &levels[1]);
        memcpy(&bits, &levels[0], sizeof(bits));
        GP100_ApplicationPutU32(&out[45], bits);
        memcpy(&bits, &levels[1], sizeof(bits));
        GP100_ApplicationPutU32(&out[49], bits);
    }
    GP100_ApplicationPutU32(&out[53], g_gp100_board_state.peripheral_errors);
    GP100_ApplicationPutU32(&out[57], g_gp100_board_state.fault);
    GP100_ApplicationPutU32(&out[61], g_gp100_board_state.initialized);
    out[65] = s_status.audio_running ? 1u : 0u;
    out[66] = audio.running ? 1u : 0u;
    out[67] = (uint8_t)((MPU->TYPE & MPU_TYPE_DREGION_Msk) >> MPU_TYPE_DREGION_Pos);
    {
        uint32_t mask = DisableGlobalIRQ();
        MPU->RNR = 8u;
        const uint32_t rasr = MPU->RASR;
        EnableGlobalIRQ(mask);
        GP100_ApplicationPutU32(&out[68], rasr);
    }
    if (resetPeaks)
    {
        GP100_AudioTransportResetPeak();
        gp100_nam_reset_peak();
    }
    out[72] = gp100_patch_usb_audio() ? 1u : 0u;
    out[73] = audio.shed_blocks;
    {
        gp100_usb_device_status_t usb;
        GP100_USB_DeviceGetStatus(&usb);
        out[74] = usb.audio_refused ? 1u : 0u;
    }
    out[75] = (uint8_t)audio.shed_mask;
    out[76] = (uint8_t)gp100_patch_cpu_budget_standalone();
    out[77] = (uint8_t)gp100_patch_cpu_budget_usb_audio();
    GP100_ApplicationPutU32(&out[78], audio.shed_mask);
    GP100_ApplicationPutU32(&out[82], s_longestPass);
    if (resetPeaks)
    {
        s_longestPass = 0u;
    }
    const gp100_codec_report_t codec = GP100_CodecReport();
    out[86] = (uint8_t)s_audioFailedStep;
    out[87] = (uint8_t)(s_audioRetry.tries > 255u ? 255u : s_audioRetry.tries);
    out[88] = codec.address;
    out[89] = codec.written;
    out[90] = codec.lines;
    return 91u;
}

bool GP100_ApplicationRender(void)
{
    gp100_firmware_render_context_t context;
    char destinationName[GP100_PRESET_NAME_SIZE + 1u];

    if (!s_status.initialized || !s_status.display_initialized)
    {
        return false;
    }
    /* One picture at a time: the next one is drawn when the last strip of this one is out. */
    if (s_inService && gp100_display_is_sending(&s_framebuffer))
    {
        s_renderHeld = true;
        return true;
    }
    s_renderHeld = false;
    /* A preset change fades the output out, then GP100_AudioBindingService prepares the new chain while it is
     * silent. Drawing and sending the first strip take some milliseconds: drawn first,
     * they keep the pedal silent that much longer. Draw after the preparation instead; ApplicationService does
     * that right after GP100_AudioBindingService. After 100 ms draw anyway, so the display never freezes. */
    if (GP100_AudioBindingPatchPending())
    {
        const uint32_t now = g_gp100_board_state.milliseconds;

        if (!s_renderDeferred)
        {
            s_renderDeferred = true;
            s_renderDeferredAtMs = now;
        }
        if ((uint32_t)(now - s_renderDeferredAtMs) < GP100_RENDER_DEFER_MAX_MS)
        {
            return true;
        }
    }
    s_renderDeferred = false;
    s_displayRetryPending = false;
    s_displayRetried = false;
    s_renderedLooperState = s_runtime.looper.state;
    memcpy(destinationName, "", sizeof(""));
    if (s_runtime.ui.mode == GP100_UI_MODE_SAVE)
    {
        GP100_LoadPresetName(s_runtime.ui.save.destination, destinationName);
    }
    memset(&context, 0, sizeof(context));
    context.save_destination_name = destinationName;
    context.load_preset_name = GP100_LoadPresetName;
    context.firmware_version = NULL;   /* About shows the version number only */
    context.hardware_info = "GP-100";
    context.hardware_variant = "reference board";
    context.pedal_value = s_expressionValue;
    context.tuner_value = s_hardwareTestTunerValue;
    if (!gp100_firmware_renderer_render(
            &s_renderer, &s_canvas, &s_runtime, &context))
    {
        ++s_status.display_errors;
        return false;
    }
    const gp100_display_flush_result_t result =
        GP100_ApplicationFlushDisplay();
    return result >= GP100_DISPLAY_UNCHANGED;
}

static void GP100_WaitForBootLogoTime(uint32_t startedAt, uint32_t elapsedMs)
{
    while ((uint32_t)(g_gp100_board_state.milliseconds - startedAt) < elapsedMs)
    {
        __WFI();
    }
}

static uint16_t GP100_BootLogoColor(uint32_t inkWeight, uint32_t brightness)
{
    const uint32_t fullWeight = GP100_BOOT_LOGO_FADE_STEPS * 15u;
    uint32_t color = 0u;

    for (uint32_t shift = 0u; shift < 24u; shift += 8u)
    {
        const uint32_t background = (GP100_BOOT_LOGO_BACKGROUND_BGR888 >> shift) & 0xffu;
        const uint32_t ink = (GP100_IQ_LOGO_INK_BGR888 >> shift) & 0xffu;
        const uint32_t component =
            (background * (fullWeight - inkWeight) + ink * inkWeight +
             fullWeight / 2u) / fullWeight;
        const uint32_t scaled =
            (component * brightness + GP100_BOOT_LOGO_FADE_STEPS / 2u) /
            GP100_BOOT_LOGO_FADE_STEPS;
        color |= scaled << shift;
    }
    return gp100_display_bgr888_to_rgb565(color);
}

static bool GP100_ApplicationFadeBootLogo(bool fadeOut)
{
    const int32_t x = (s_canvas.width - GP100_IQ_LOGO_WIDTH) / 2u;
    const int32_t y = (s_canvas.height - GP100_IQ_LOGO_HEIGHT) / 2u;
    uint16_t palette[16];
    gp100_display_flush_result_t result;
    uint32_t step = 0u;

    const uint32_t startedAt = g_gp100_board_state.milliseconds;
    for (;;)
    {
        GP100_WaitForBootLogoTime(startedAt, step * GP100_BOOT_LOGO_FRAME_MS);
        /* Use elapsed time so a slow panel transfer skips stale fade steps. */
        const uint32_t elapsed = g_gp100_board_state.milliseconds - startedAt;
        step = elapsed / GP100_BOOT_LOGO_FRAME_MS;
        if (step > GP100_BOOT_LOGO_FADE_STEPS)
        {
            step = GP100_BOOT_LOGO_FADE_STEPS;
        }
        const uint32_t inkStep = fadeOut ? GP100_BOOT_LOGO_FADE_STEPS : step;
        const uint32_t brightness = fadeOut ? GP100_BOOT_LOGO_FADE_STEPS - step
                                           : GP100_BOOT_LOGO_FADE_STEPS;
        for (uint32_t index = 0u; index < 16u; ++index)
        {
            palette[index] = GP100_BootLogoColor(inkStep * index, brightness);
        }
        if (!gp100_display_fill_rect(
                &s_canvas, 0, 0, s_canvas.width, s_canvas.height, palette[0]) ||
            !gp100_display_blit_indexed(
                &s_canvas, x, y, GP100_IQ_LOGO_WIDTH, GP100_IQ_LOGO_HEIGHT,
                gp100_iq_logo_coverage, GP100_IQ_LOGO_WIDTH / 2u, 0u, 4u, palette, 16u, false))
        {
            return false;
        }
        /* Each newer fade frame can retry an interrupted panel upload. */
        result = gp100_display_flush(&s_framebuffer, &s_displayHooks);
        if (step == GP100_BOOT_LOGO_FADE_STEPS)
        {
            break;
        }
        ++step;
    }
    if (result == GP100_DISPLAY_FLUSH_TRANSFER_FAILED)
    {
        GP100_WaitForBootLogoTime(g_gp100_board_state.milliseconds,
                                 GP100_DISPLAY_RETRY_DELAY_MS);
        result = gp100_display_flush(&s_framebuffer, &s_displayHooks);
    }
    return result >= GP100_DISPLAY_UNCHANGED;
}

/* Boot animation stored by the gp100-mods app in a reserved flash area (see ui/boot_animation.h). Returns false when
 * no valid animation is installed, so the built-in logo is shown instead. */
_Static_assert(GP100_DISPLAY_WIDTH * GP100_DISPLAY_HEIGHT == 128u * 160u, "boot animation scratch size");
static uint8_t s_bootAnimScratch[GP100_DISPLAY_WIDTH * GP100_DISPLAY_HEIGHT]
    __attribute__((section(".sdram_noinit"), aligned(4)));

static bool GP100_ApplicationPlayBootAnimation(void)
{
    const uint8_t *const area =
        (const uint8_t *)(uintptr_t)(0x60000000u + GP100_BOOT_ANIM_FLASH_OFFSET);
    gp100_boot_anim_t anim;
    uint16_t palette[256];
    uint16_t lastFrame = 0xffffu;
    uint32_t startedAt;

    if (!gp100_boot_anim_parse(area, GP100_BOOT_ANIM_AREA_BYTES, (uint16_t)s_canvas.width,
                               (uint16_t)s_canvas.height, &anim))
    {
        return false;
    }
    memset(palette, 0, sizeof(palette));
    memcpy(palette, anim.palette, (size_t)anim.palette_count * sizeof(uint16_t));
    startedAt = g_gp100_board_state.milliseconds;
    for (;;)
    {
        const uint16_t frame = gp100_boot_anim_frame_at(
            &anim, g_gp100_board_state.milliseconds - startedAt);
        const uint8_t *pixels = NULL;

        if (frame >= anim.frame_count)
        {
            break;
        }
        if (frame == lastFrame)
        {
            __WFI();
            continue;
        }
        if (!gp100_boot_anim_frame_pixels(&anim, frame, s_bootAnimScratch, &pixels) ||
            !gp100_display_blit_indexed(&s_canvas, 0, 0, anim.width, anim.height, pixels,
                                        anim.width, 0u, 8u, palette, 256u, false))
        {
            return lastFrame != 0xffffu;
        }
        (void)gp100_display_flush(&s_framebuffer, &s_displayHooks);
        lastFrame = frame;
    }
    return true;
}

static void GP100_ApplicationShowBootLogo(void)
{
    if (GP100_ApplicationPlayBootAnimation())
    {
        return;
    }
    if (!GP100_ApplicationFadeBootLogo(false))
    {
        return;
    }
    GP100_WaitForBootLogoTime(g_gp100_board_state.milliseconds, GP100_BOOT_LOGO_HOLD_MS);
    if (GP100_ApplicationFadeBootLogo(true))
    {
        GP100_WaitForBootLogoTime(g_gp100_board_state.milliseconds, GP100_BOOT_LOGO_BLACK_MS);
    }
}

bool GP100_ApplicationInitializeDisplay(void)
{
    if (!s_status.initialized ||
        (GP100_DisplayInitialize() != kStatus_Success &&
         GP100_DisplayInitialize() != kStatus_Success))
    {
        return false;
    }
    GP100_DisplayTransportGetFramebuffer(&s_framebuffer);
    GP100_DisplayTransportGetHooks(&s_displayHooks);
    gp100_effect_names_set_classic(gp100_feature_enabled(GP100_FEATURE_CLASSIC_NAMES));
    (void)gp100_ui_theme_load(gp100_feature_theme(), GP100_FEATURE_FLAGS_BYTES - GP100_FEATURE_THEME_OFFSET);
    /* GP100_UI_ASSET_REPLACEMENT: default font providers for the panel. */
    s_font = gp100_development_font_5x7();
    if (s_font == NULL ||
        !gp100_display_canvas_init_rotated(
            &s_canvas, s_framebuffer.render_pixels,
            GP100_DISPLAY_WIDTH, GP100_DISPLAY_HEIGHT,
            GP100_DISPLAY_WIDTH,
            GP100_DISPLAY_ROTATION_COUNTER_CLOCKWISE) ||
        !gp100_firmware_renderer_init_with_fonts(
            &s_renderer, gp100_development_font_10x14(), s_font, s_font))
    {
        GP100_DisplaySetEnabled(false);
        return false;
    }
    GP100_ApplicationShowBootLogo();
    s_status.display_initialized = true;
    /* A transfer that failed is repeated by GP100_ApplicationService, here as at any later time. */
    if (!GP100_ApplicationRender() && !s_displayRetryPending)
    {
        s_displayRetryPending = false;
        s_status.display_initialized = false;
        GP100_DisplaySetEnabled(false);
        return false;
    }
    return true;
}

bool GP100_ApplicationStartControls(void)
{
    if (!s_status.initialized || !GP100_ControlInputStart())
    {
        return false;
    }
    s_status.controls_running = true;
    return true;
}

void GP100_ApplicationStopControls(void)
{
    GP100_ControlInputStop();
    s_status.controls_running = false;
}

static void GP100_ApplicationAnalogPair(
    const uint16_t samples[GP100_ADC_CHANNEL_COUNT],
    uint32_t completedPairs,
    void *userData)
{
    (void)userData;
    s_hardwareTestTunerValue =
        samples[GP100_ANALOG_HARDWARE_TEST_TUNER];
    s_expressionValue = gp100_analog_control_process(
        &s_analogControl, samples);
    if (s_expressionValue > s_expressionPeak)
    {
        s_expressionPeak = s_expressionValue;
    }
    s_status.analog_pairs = completedPairs;
}

bool GP100_ApplicationStartAnalog(void)
{
    if (!s_status.initialized)
    {
        return false;
    }
    if (s_status.analog_running)
    {
        return true;
    }
    gp100_analog_control_init(&s_analogControl);
    s_expressionValue = 0u;
    s_hardwareTestTunerValue = 0u;
    s_status.analog_pairs = 0u;
    s_eventRouter.previous_expression_value = 0u;
    s_eventRouter.expression_activation_pending = false;
    /* A pedal already above the toe stop when we boot must release first. */
    s_eventRouter.expression_activation_latched = true;
    GP100_AnalogSetPairCallback(GP100_ApplicationAnalogPair, NULL);
    if (!GP100_AnalogStart())
    {
        GP100_AnalogSetPairCallback(NULL, NULL);
        return false;
    }
    s_status.analog_running = true;
    return true;
}

void GP100_ApplicationStopAnalog(void)
{
    GP100_AnalogStop();
    GP100_AnalogSetPairCallback(NULL, NULL);
    s_status.analog_running = false;
}

bool GP100_ApplicationStartMidi(void)
{
    if (!s_status.initialized)
    {
        return false;
    }
    if (s_status.midi_running)
    {
        return true;
    }
    gp100_midi_stream_reset(&s_midiStream);
    gp100_midi_runtime_reset(&s_midiRuntime);
    if (!GP100_MidiInputStart())
    {
        return false;
    }
    s_status.midi_running = true;
    return true;
}

void GP100_ApplicationStopMidi(void)
{
    GP100_MidiInputStop();
    s_status.midi_running = false;
}

bool GP100_ApplicationTakeMidiResponse(
    uint8_t *destination,
    size_t capacity,
    size_t *responseSize)
{
    uint32_t interruptMask;
    size_t size;

    if (responseSize == NULL)
    {
        return false;
    }
    interruptMask = DisableGlobalIRQ();
    if (s_midiResponseSize == 0u && !GP100_UserDataTransferActive() &&
        gp100_change_notice_take(&s_changeNotice, g_gp100_board_state.milliseconds))
    {
        (void)gp100_og_edit_build_status(GP100_OG_EDIT_CHANGED, GP100_OG_EDIT_OK,
            s_midiResponse, sizeof(s_midiResponse), &s_midiResponseSize);
    }
    size = s_midiResponseSize;
    *responseSize = size;
    if (size == 0u || destination == NULL || capacity < size)
    {
        EnableGlobalIRQ(interruptMask);
        return false;
    }
    memcpy(destination, s_midiResponse, size);
    s_midiResponseSize = 0u;
    EnableGlobalIRQ(interruptMask);
    return true;
}

bool GP100_ApplicationTakeFactoryResetRequest(void)
{
    uint32_t interruptMask = DisableGlobalIRQ();
    bool pending = s_factoryResetPending;

    s_factoryResetPending = false;
    EnableGlobalIRQ(interruptMask);
    return pending;
}

gp100_maintenance_request_t GP100_ApplicationTakeMaintenanceRequest(bool usbResponseDrained)
{
    gp100_maintenance_request_t pending = s_maintenanceRequest;

    if (pending == kGP100_MaintenanceNone)
    {
        return pending;
    }
    if ((uint32_t)(g_gp100_board_state.milliseconds - s_maintenanceRequestedMs) >=
        GP100_MAINTENANCE_REPLY_TIMEOUT_MS)
    {
        s_maintenanceRequest = kGP100_MaintenanceNone;
        return kGP100_MaintenanceNone;
    }
    if (!usbResponseDrained || s_midiResponseSize != 0u)
    {
        return kGP100_MaintenanceNone;
    }
    s_maintenanceRequest = kGP100_MaintenanceNone;
    return pending;
}

bool GP100_ApplicationFactoryResetBegin(size_t totalSteps)
{
    gp100_factory_reset_state_t *reset =
        &s_runtime.ui.global.factory_reset;
    bool resetRequested;
    bool exitRequested;

    if (!s_status.initialized || totalSteps == 0u)
    {
        return false;
    }
    if (reset->phase != GP100_FACTORY_RESET_REQUESTED)
    {
        gp100_factory_reset_init(reset);
        if (!gp100_factory_reset_select(reset, true) ||
            !gp100_factory_reset_activate(
                reset, &resetRequested, &exitRequested) ||
            !resetRequested || exitRequested)
        {
            return false;
        }
    }
    if (!gp100_factory_reset_begin(reset, totalSteps))
    {
        return false;
    }
    s_runtime.ui.mode = GP100_UI_MODE_GLOBAL;
    s_runtime.ui.global.view = GP100_GLOBAL_VIEW_FACTORY_RESET;
    s_runtime.ui.global.menu_item = GP100_GLOBAL_FACTORY_RESET;
    if (s_status.audio_running)
    {
        GP100_ApplicationStopAudio();
    }
    (void)GP100_ApplicationRender();
    return true;
}

bool GP100_ApplicationFactoryResetUpdate(size_t completedSteps)
{
    if (!s_status.initialized ||
        !gp100_factory_reset_update(
            &s_runtime.ui.global.factory_reset, completedSteps))
    {
        return false;
    }
    (void)GP100_ApplicationRender();
    return true;
}

static bool GP100_ApplicationApplyCurrentExpression(void)
{
    gp100_expression_apply_result_t expression;

    if (!s_status.analog_running || s_status.analog_pairs == 0u)
    {
        return true;
    }
    return gp100_expression_runtime_apply_adc(
               &s_runtime.preset, &s_runtime.effects, s_expressionValue,
               s_runtime.calibration_heel, s_runtime.calibration_toe, &expression) &&
           (!expression.volume_changed ||
            gp100_firmware_runtime_set_volume_pedal(
                &s_runtime, expression.volume_percent, expression.volume_position));
}

/* The volume where the expression pedal stands, by the range of the preset. A new preset keeps the volume of the last one until the pedal moves,
 * so one whose pedal leaves the volume alone would be silent after a heel that is down, and the next one too loud. Only then, or when the
 * range itself was `changed`: a volume that came by MIDI stays otherwise. */
static void GP100_ApplicationFollowPedalVolume(bool changed)
{
    static bool wasFixed;
    gp100_volume_pedal_position_t volumePosition;
    uint16_t position;
    float percent;
    bool fixed;

    if (!s_status.analog_running || s_status.analog_pairs == 0u ||
        !gp100_expression_runtime_normalize_adc(
            s_expressionValue, s_runtime.calibration_heel, s_runtime.calibration_toe, &position) ||
        !gp100_preset_volume_pedal_position(&s_runtime.preset, &volumePosition))
    {
        return;
    }
    if (!gp100_expression_runtime_volume(&s_runtime.preset, position, 255u, &percent, &fixed))
    {
        wasFixed = false;
        return;
    }
    if (changed || fixed || wasFixed)
    {
        (void)gp100_firmware_runtime_set_volume_pedal(&s_runtime, percent, volumePosition);
    }
    wasFixed = fixed;
}

static gp100_audio_step_t GP100_ApplicationTryAudio(void)
{
    if (!s_status.initialized)
    {
        return kGP100_AudioStepPreset;
    }
    if (!s_status.audio_running)
    {
        /* A pedal position that cannot be applied leaves the volume as it is: no reason for silence. */
        (void)GP100_ApplicationApplyCurrentExpression();
    }
    if (!GP100_AudioBindingSync(&s_runtime))
    {
        return kGP100_AudioStepPreset;
    }
#if defined(GP100_AUTOSTART_AUDIO)
    if (!s_status.audio_running)
    {
        if ((g_gp100_board_state.peripheral_errors & kGP100_ErrorAudioClock) != 0u)
        {
            return kGP100_AudioStepClock;
        }
        if (!GP100_CodecStartup())
        {
            return kGP100_AudioStepConverter;
        }
    }
#endif
    return GP100_AudioBindingStart() ? kGP100_AudioStepNone : kGP100_AudioStepEngine;
}

bool GP100_ApplicationStartAudio(void)
{
    const gp100_audio_step_t failed = GP100_ApplicationTryAudio();

    if (failed != kGP100_AudioStepNone)
    {
        s_audioFailedStep = failed;
        g_gp100_board_state.peripheral_errors |= kGP100_ErrorAudioStart;
        gp100_audio_retry_failed(&s_audioRetry, g_gp100_board_state.milliseconds);
        return false;
    }
    s_audioRetry.wanted = false;
    g_gp100_board_state.peripheral_errors &= ~(uint32_t)kGP100_ErrorAudioStart;
    s_status.audio_running = true;
    return true;
}

void GP100_ApplicationStopAudio(void)
{
    s_audioRetry.wanted = false;
    GP100_AudioBindingStop();
    s_status.audio_running = false;
}

void GP100_ApplicationSetAudioEffectOps(
    const gp100_effect_chain_ops_t *ops)
{
    GP100_AudioBindingSetEffectOps(ops);
}

static bool GP100_ApplicationEraseSector(void *context, uint32_t address)
{
    (void)context;
    if (!s_persistenceConfigured || !GP100_AudioTransportBeginFlashWrite())
    {
        return false;
    }
    const bool erased = s_flashHooks.erase_sector(s_flashHooks.context, address);
    GP100_AudioTransportEndFlashWrite();
    return erased;
}

static bool GP100_ApplicationAppendCalibration(void *context,
                                              uint32_t address,
                                              const uint8_t *data,
                                              size_t size)
{
    uint8_t readback[GP100_EXPRESSION_CALIBRATION_RECORD_SIZE];
    (void)context;
    return size == sizeof(readback) &&
           GP100_ApplicationUpdateFlash(address, data, size) &&
           s_flashHooks.read(s_flashHooks.context, address, readback, size) &&
           memcmp(readback, data, size) == 0;
}

static bool GP100_ApplicationProgramErased(void *context,
                                           uint32_t address,
                                           const uint8_t *data,
                                           size_t size)
{
    (void)context;
    if (!s_persistenceConfigured || !GP100_AudioTransportBeginFlashWrite())
    {
        return false;
    }
    const gp100_flash_update_result_t result = gp100_flash_program_erased_range(
        &s_flashHooks, s_flashWorkspace, GP100_FLASH_PAGE_SIZE, address, data, size);
    GP100_AudioTransportEndFlashWrite();
    return result == GP100_FLASH_UPDATE_OK;
}

void GP100_ApplicationSetFlashHooks(
    const gp100_flash_update_hooks_t *hooks)
{
    if (hooks == NULL || hooks->read == NULL ||
        hooks->erase_sector == NULL || hooks->program_page == NULL)
    {
        memset(&s_flashHooks, 0, sizeof(s_flashHooks));
        s_persistenceConfigured = false;
        s_status.persistence_configured = false;
        return;
    }
    s_flashHooks = *hooks;
    s_persistenceConfigured = true;
    s_status.persistence_configured = true;
    if (!s_status.audio_running)
    {
        (void)gp100_settings_store_prepare(
            GP100_FlashPointer(GP100_SETTINGS_STORE_BASE, GP100_SETTINGS_STORE_BYTES), &s_flashHooks);
    }
}

static bool GP100_ApplicationSavePreset(
    const gp100_firmware_runtime_result_t *result)
{
    if (!s_persistenceConfigured ||
        !result->live.save_record_ready)
    {
        return false;
    }
    gp100_preset_record_t record = result->live.save_record;
    gp100_firmware_runtime_restore_patch_tempo(&s_runtime, &record);   /* never store the global BPM in a patch */
    if (!GP100_ApplicationWritePreset(result->live.save_flash_address, &record))
    {
        ++s_status.persistence_errors;
        return false;
    }
    gp100_firmware_runtime_mark_preset_saved(&s_runtime, result->live.save_flash_address, &record);
    ++s_status.preset_writes;
    return true;
}

static bool GP100_ApplicationSaveCalibration(const gp100_expression_calibration_values_t *values)
{
    gp100_expression_calibration_writer_hooks_t hooks = {
        NULL, GP100_ApplicationEraseSector, GP100_ApplicationAppendCalibration
    };

    if (!s_persistenceConfigured ||
        !gp100_expression_calibration_values_are_usable(values) ||
        gp100_expression_calibration_writer_append(
            &s_calibrationWriter, values, &hooks) !=
        GP100_EXPRESSION_CALIBRATION_WRITER_WRITTEN)
    {
        ++s_status.persistence_errors;
        return false;
    }
    s_runtime.calibration_heel = values->heel;
    s_runtime.calibration_toe = values->toe;
    s_eventRouter.expression_toe = values->toe;
    s_eventRouter.expression_activation_threshold =
        gp100_expression_calibration_switch_threshold(values);
    s_eventRouter.previous_expression_value = UINT16_MAX;
    s_eventRouter.expression_activation_pending = false;
    s_eventRouter.expression_activation_latched = s_expressionValue > values->toe;
    s_status.expression_calibration_heel = values->heel;
    s_status.expression_calibration_toe = values->toe;
    s_status.expression_activation_threshold =
        s_eventRouter.expression_activation_threshold;
    s_status.expression_calibration_source = kGP100_ApplicationSourceFlash;
    ++s_status.calibration_writes;
    return true;
}

static void GP100_ApplicationQueueSettings(void)
{
    gp100_settings_record_t next = GP100_SettingsForStorage();

    /* The normal journal can save global changes without saving drum edits. */
    (void)gp100_settings_copy_drums(&next, &s_settingsToSave);
    if (!gp100_settings_equal(&next, &s_settingsToSave))
    {
        s_settingsToSave = next;
        gp100_settings_writer_mark_dirty_at_rest(&s_settingsWriter);
    }
}

static gp100_settings_writer_result_t GP100_ApplicationWriteSettings(
    gp100_settings_writer_t *writer, gp100_settings_record_t *settings)
{
    const bool writing = writer->dirty_countdown == 1u;

    if (!s_persistenceConfigured ||
        (writing && !GP100_AudioTransportBeginFlashWrite()))
    {
        return GP100_SETTINGS_WRITER_IDLE;
    }
    const gp100_settings_writer_result_t result = gp100_settings_writer_service(
        writer, settings,
        GP100_FlashPointer(GP100_SETTINGS_STORE_BASE, GP100_SETTINGS_STORE_BYTES),
        &s_flashHooks);
    if (writing)
    {
        GP100_AudioTransportEndFlashWrite();
    }
    if (result == GP100_SETTINGS_WRITER_WRITTEN)
    {
        gp100_settings_update_crc(&s_runtime.settings);
        const gp100_settings_record_t stored = GP100_SettingsForStorage();
        if (gp100_settings_equal(settings, &stored))
        {
            gp100_firmware_runtime_mark_settings_saved(&s_runtime);
        }
        ++s_status.settings_writes;
        s_settingsSpareUnchecked = true;
    }
    else if (result == GP100_SETTINGS_WRITER_IO_ERROR ||
             result == GP100_SETTINGS_WRITER_INVALID)
    {
        ++s_status.persistence_errors;
    }
    return result;
}

static void GP100_ApplicationSaveChangedDrumSettings(void)
{
    gp100_settings_record_t next = s_settingsToSave;
    gp100_settings_writer_t writer = { .dirty_countdown = 1u };

    if (gp100_settings_copy_drums(&next, &s_runtime.settings) &&
        GP100_ApplicationWriteSettings(&writer, &next) == GP100_SETTINGS_WRITER_WRITTEN)
    {
        s_settingsToSave = next;
        s_settingsWriter = (gp100_settings_writer_t){0};
    }
}

/* The number of blocks the DSP safety net has switched off (0 = none). More than before: the Play screen says so for a moment. */
static void GP100_ApplicationSetUsbShed(uint8_t count)
{
    if (count > s_runtime.ui.usb_shed)
    {
        s_runtime.ui.usb_notice = true;
        s_runtime.ui.usb_notice_ms = g_gp100_board_state.milliseconds;
    }
    else if (count == 0u)
    {
        s_runtime.ui.usb_notice = false;
    }
    s_runtime.ui.usb_shed = count;
}

static bool GP100_ApplicationSyncAudio(bool presetRecalled, bool presetEdited)
{
    if ((presetRecalled || (presetEdited && gp100_patch_is_native(&s_runtime.preset))) &&
        !GP100_ApplicationApplyCurrentExpression())
    {
        return false;
    }
    const bool rhythmChanged = s_audioRhythmEnabled != s_runtime.rhythm.enabled;
    if (rhythmChanged && s_runtime.rhythm.enabled)
    {
        GP100_ApplicationSaveChangedDrumSettings();
    }
    const bool synced = presetRecalled ? GP100_AudioBindingRecallPreset(&s_runtime)
                                       : GP100_AudioBindingSync(&s_runtime);
    if (synced)
    {
        gp100_audio_binding_status_t audio;
        GP100_AudioBindingGetStatus(&audio);
        GP100_ApplicationSetUsbShed(gp100_patch_usb_audio() ? audio.shed_blocks : 0u);
        s_audioRhythmEnabled = s_runtime.rhythm.enabled;
        if (rhythmChanged && !s_audioRhythmEnabled)
        {
            GP100_ApplicationSaveChangedDrumSettings();
        }
    }
    return synced;
}

/* The DSP limit depends on whether the host streams USB audio. When that changes, publish the chain again: the audio
 * binding switches off the heaviest blocks of what runs if the chain is over the new limit (and switches them back on
 * when streaming stops). The stored preset is not touched. Called every main loop pass; cheap. */
static bool GP100_ApplicationServiceUsbAudio(void)
{
    static unsigned lastBudget;
    gp100_usb_device_status_t usb;
    gp100_audio_binding_status_t audio;

    GP100_USB_DeviceGetStatus(&usb);
    /* A changed limit needs the same republishing as a change of USB state. */
    const unsigned budget = gp100_patch_cpu_budget();
    if (usb.audio_streaming == gp100_patch_usb_audio() && budget == lastBudget)
    {
        return false;
    }
    lastBudget = budget;
    gp100_patch_set_usb_audio(usb.audio_streaming);
    (void)GP100_ApplicationSyncAudio(false, false);
    GP100_AudioBindingGetStatus(&audio);
    GP100_ApplicationSetUsbShed(gp100_patch_usb_audio() ? audio.shed_blocks : 0u);
    (void)GP100_ApplicationRender();
    return true;
}

static bool GP100_ApplicationPreviewPending(void)
{
    return (s_runtime.ui.mode == GP100_UI_MODE_EDIT || s_runtime.ui.mode == GP100_UI_MODE_CONSTRUCT) &&
           s_runtime.ui.patch_editor.picker == GP100_PATCH_PICK_EFFECT &&
           s_runtime.ui.patch_editor.preview_pending;
}

/* A picture takes up to 22 ms on the panel bus. A knob turned fast makes events faster than that: drawn one by one,
 * each new value was heard only after the pictures of all the values before it. So while more events wait, handle them
 * first (their sound included) and draw the last state once; at the latest after 100 ms, so the screen keeps moving. */
static void GP100_ApplicationRenderAfterEvents(void)
{
    if (GP100_ControlInputPending())
    {
        const uint32_t now = g_gp100_board_state.milliseconds;

        if (!s_renderHeld)
        {
            s_renderHeld = true;
            s_renderHeldAtMs = now;
        }
        if ((uint32_t)(now - s_renderHeldAtMs) < GP100_RENDER_DEFER_MAX_MS)
        {
            return;
        }
    }
    (void)GP100_ApplicationRender();
}

static bool GP100_ApplicationHandleEvent(const gp100_event_t *event)
{
    gp100_firmware_runtime_result_t result;
    uint32_t interruptMask;
    bool handled;
    const bool wasCalibrating = s_runtime.ui.mode == GP100_UI_MODE_GLOBAL &&
        s_runtime.ui.global.view == GP100_GLOBAL_VIEW_EXPRESSION_CALIBRATION;

    /* Check actual occupancy before committing, including factory slots and presets named "Empty". */
    gp100_ui_control_event_t key;
    if (s_runtime.ui.mode == GP100_UI_MODE_SAVE &&
        s_runtime.ui.save.destination != s_runtime.ui.save.source &&
        gp100_decode_ui_control_event(event, &key) && key.kind == GP100_UI_CONTROL_BUTTON &&
        key.action == GP100_BUTTON_RELEASE &&
        (key.control == GP100_BUTTON_SAVE || key.control == GP100_BUTTON_PARA))
    {
        gp100_preset_record_t existing;
        const uint16_t slot = s_runtime.ui.save.destination;
        s_runtime.ui.save.destination_empty = !GP100_LoadStoredPreset(NULL, slot, &existing) &&
                                              !GP100_LoadFactoryPreset(NULL, slot, &existing);
    }
    /* The audio ISR advances the same Looper object. Keep its control-state
     * transitions atomic with respect to one 64-frame processing block. */
    s_runtime.clock_ms = g_gp100_board_state.milliseconds;
    (void)gp100_firmware_runtime_settle(&s_runtime, &s_cleanPreset);
    const bool wasModified = s_runtime.preset_modified;
    /* Which preset a press goes to is known only when it is handled. The first try is refused there and changes nothing but
     * the screen's state, which is put back; then the preset is read, and the press is handled again with it at hand. */
    static gp100_ui_runtime_t before;
    before = s_runtime.ui;
    s_readAhead.refused = false;
    s_readAhead.only = true;
    interruptMask = DisableGlobalIRQ();
    handled = gp100_firmware_runtime_handle_event(
        &s_runtime, event, GP100_LoadPreset, NULL, &result);
    if (s_readAhead.refused)
    {
        s_runtime.ui = before;
    }
    EnableGlobalIRQ(interruptMask);
    s_readAhead.only = false;
    if (s_readAhead.refused)
    {
        GP100_ApplicationReadPresetAhead(s_readAhead.position);
        GP100_AudioTransportWaitForSlack();
        interruptMask = DisableGlobalIRQ();
        handled = gp100_firmware_runtime_handle_event(
            &s_runtime, event, GP100_LoadPreset, NULL, &result);
        EnableGlobalIRQ(interruptMask);
        s_readAhead.valid = false;
    }
    if (!handled)
    {
        ++s_status.event_errors;
        return false;
    }
    if (s_runtime.ui.save.notice && (result.live.ui_updates & GP100_UI_UPDATE_REDRAW) != 0u &&
        gp100_decode_ui_control_event(event, &key) && gp100_ui_control_is_user_input(&key))
    {
        s_runtime.ui.save.notice = false;
    }
    ++s_status.events_handled;
    s_status.last_ui_updates = result.live.ui_updates;
    if (!wasCalibrating && s_runtime.ui.mode == GP100_UI_MODE_GLOBAL &&
        s_runtime.ui.global.view == GP100_GLOBAL_VIEW_EXPRESSION_CALIBRATION)
    {
        const uint16_t current = s_expressionValue;
        s_runtime.ui.global.calibration_raw = current;
        s_runtime.ui.global.calibration_peak = current;
    }
    if (result.live.preset_loaded)
    {
        ++s_status.preset_loads;
        GP100_ApplicationFollowPedalVolume(false);
    }
    if (result.settings_changed)
    {
        GP100_ApplicationQueueSettings();
    }
    if (!GP100_ApplicationSyncAudio(result.live.preset_loaded,
            (result.live.ui_updates & GP100_UI_UPDATE_PRESET) != 0u &&
            result.live.expression_status != GP100_EXPRESSION_EVENT_TARGET_TOGGLED))
    {
        ++s_status.audio_sync_errors;
    }
    if ((result.live.ui_updates & GP100_UI_UPDATE_FACTORY_RESET) != 0u)
    {
        s_factoryResetPending = true;
        ++s_status.factory_reset_requests;
    }
    if ((result.live.ui_updates & GP100_UI_UPDATE_SAVE_COMMIT) != 0u)
    {
        s_runtime.ui.save.failed = !GP100_ApplicationSavePreset(&result);
        s_runtime.ui.save.notice = true;
        s_runtime.ui.save.notice_ms = g_gp100_board_state.milliseconds;
    }
    if ((result.live.ui_updates & GP100_UI_UPDATE_PRESET_ORDER_COMMIT) != 0u)
    {
        gp100_preset_reorder_t *move = &s_runtime.ui.global.reorder;
        move->save_failed = !GP100_ApplicationCommitPresetOrder(move);
        move->moving = move->save_failed;
        if (move->save_failed)
        {
            ++s_status.persistence_errors;
        }
    }
    if ((result.live.ui_updates &
         GP100_UI_UPDATE_CALIBRATION_COMMIT) != 0u)
    {
        const gp100_expression_calibration_t *taken = &s_runtime.ui.global.expression_calibration;
        const gp100_expression_calibration_values_t values = {taken->heel, taken->toe, taken->trigger};
        s_runtime.ui.global.expression_calibration.step =
            GP100_ApplicationSaveCalibration(&values)
                ? GP100_EXPRESSION_CALIBRATE_COMPLETE
                : GP100_EXPRESSION_CALIBRATE_SAVE_FAILED;
    }
    if (gp100_firmware_runtime_settle(&s_runtime, &s_cleanPreset))
    {
        result.live.ui_updates |= GP100_UI_UPDATE_REDRAW;
    }
    if (result.live.preset_loaded || result.settings_changed || s_runtime.preset_modified != wasModified ||
        (result.live.ui_updates & (GP100_UI_UPDATE_PRESET | GP100_UI_UPDATE_PRESET_LOAD | GP100_UI_UPDATE_SETTINGS |
                                   GP100_UI_UPDATE_SAVE_COMMIT | GP100_UI_UPDATE_DRUM)) != 0u)
    {
        gp100_change_notice_changed(&s_changeNotice);
    }
    if ((result.live.ui_updates & GP100_UI_UPDATE_REDRAW) != 0u &&
        s_status.display_initialized)
    {
        GP100_ApplicationRenderAfterEvents();
    }
    {
        gp100_ui_control_event_t touched;

        if (gp100_decode_ui_control_event(event, &touched) &&
            gp100_ui_control_is_user_input(&touched))
        {
            s_hintDeadlineMs = g_gp100_board_state.milliseconds + GP100_HINT_SWAP_MS;
        }
    }
    s_previewWaiting = GP100_ApplicationPreviewPending();
    if (s_previewWaiting)
    {
        s_previewDeadlineMs = g_gp100_board_state.milliseconds + GP100_PREVIEW_DEBOUNCE_MS;
    }
    return true;
}

static void GP100_ApplicationApplyMidiResult(
    const gp100_midi_runtime_result_t *result)
{
    gp100_volume_pedal_position_t volumePosition;
    uint32_t updates = GP100_UI_UPDATE_NONE;

    if (result->action == GP100_MIDI_ACTION_CONTROL_CHANGE || result->action == GP100_MIDI_ACTION_PRESET_RECALL)
    {
        gp100_change_notice_changed(&s_changeNotice);
    }
    if (result->action == GP100_MIDI_ACTION_CONTROL_CHANGE)
    {
        updates = result->control_change.ui_updates;
        if (result->control_change.volume_pedal_changed &&
            !gp100_firmware_runtime_set_volume_pedal(
                &s_runtime,
                result->control_change.volume_pedal_percent,
                result->control_change.volume_pedal_position))
        {
            ++s_status.audio_sync_errors;
        }
        if ((updates & GP100_UI_UPDATE_SETTINGS) != 0u)
        {
            s_runtime.settings_dirty = true;
        }
        if ((updates & GP100_UI_UPDATE_PRESET) != 0u &&
            !result->control_change.performance)
        {
            s_runtime.preset_modified = true;
        }
        if ((updates & GP100_UI_UPDATE_PRESET_LOAD) != 0u)
        {
            s_runtime.preset_modified = false;
            ++s_status.preset_loads;
        }
    }
    else if (result->action == GP100_MIDI_ACTION_PRESET_RECALL)
    {
        updates = GP100_UI_UPDATE_PRESET_LOAD |
                  GP100_UI_UPDATE_REDRAW;
        s_runtime.preset_modified = false;
        ++s_status.preset_loads;
    }
    else if (result->action == GP100_MIDI_ACTION_SYSEX_DATA ||
             result->action == GP100_MIDI_ACTION_SYSEX_COMMAND)
    {
        updates = s_sysexUiUpdates;
    }
    if (result->settings_changed)
    {
        s_runtime.settings_dirty = true;
    }
    /* Tempo source: a MIDI tempo, an Editor edit or a loaded patch is mapped onto Patch/Global tempo. */
    if (gp100_firmware_runtime_sync_tempo(&s_runtime,
            (updates & GP100_UI_UPDATE_PRESET_LOAD) != 0u, s_runtime.preset_modified))
    {
        updates |= GP100_UI_UPDATE_SETTINGS;
    }
    if ((updates & (GP100_UI_UPDATE_PRESET |
                    GP100_UI_UPDATE_PRESET_LOAD)) != 0u &&
        (!gp100_preset_volume_pedal_position(
             &s_runtime.preset, &volumePosition) ||
         !gp100_firmware_runtime_set_volume_pedal(
             &s_runtime, (float)s_runtime.volume_pedal_percent,
             volumePosition)))
    {
        ++s_status.audio_sync_errors;
    }
    if ((updates & GP100_UI_UPDATE_PRESET_LOAD) != 0u || s_sysexPedalVolumeChanged)
    {
        GP100_ApplicationFollowPedalVolume(s_sysexPedalVolumeChanged);
        s_sysexPedalVolumeChanged = false;
    }
    s_status.last_ui_updates = updates;
    if ((updates & GP100_UI_UPDATE_SETTINGS) != 0u ||
        result->settings_changed)
    {
        GP100_ApplicationQueueSettings();
    }
    if (!GP100_ApplicationSyncAudio((updates & GP100_UI_UPDATE_PRESET_LOAD) != 0u,
                                    (updates & GP100_UI_UPDATE_PRESET) != 0u))
    {
        ++s_status.audio_sync_errors;
    }
    if (gp100_firmware_runtime_settle(&s_runtime, &s_cleanPreset))
    {
        updates |= GP100_UI_UPDATE_REDRAW;
    }
    if ((updates & GP100_UI_UPDATE_REDRAW) != 0u &&
        s_status.display_initialized)
    {
        (void)GP100_ApplicationRender();
    }
}

static bool GP100_ApplicationServiceMidi(void)
{
    gp100_midi_runtime_result_t result;
    gp100_midi_poll_result_t pollResult;
    size_t messageLength;
    uint8_t byte;
    bool sawInput = false;

    while (GP100_MidiInputPop(&byte))
    {
        sawInput = true;
        ++s_status.midi_bytes;
        if (!gp100_midi_stream_push(&s_midiStream, &byte, 1u))
        {
            ++s_status.midi_errors;
            gp100_midi_stream_reset(&s_midiStream);
        }
    }
    do
    {
        pollResult = gp100_midi_stream_poll(
            &s_midiStream, s_midiMessage, sizeof(s_midiMessage),
            &messageLength);
        if (pollResult == GP100_MIDI_POLL_MESSAGE)
        {
            uint32_t interruptMask;
            bool handled;
            gp100_sysex_view_t request;

            ++s_status.midi_messages;
            if (gp100_sysex_parse(s_midiMessage, messageLength, &request) &&
                GP100_UserDataTransferAddress(request.address))
            {
                if (!GP100_UserDataTransferActive())
                {
                    GP100_ApplicationStoreWaitingSettings();
                }
                bool ready = s_persistenceConfigured && !s_runtime.preset_modified &&
                    s_settingsWriter.dirty_countdown == 0u && !s_sysexGenrePending &&
                    !s_factoryResetPending && s_maintenanceRequest == kGP100_MaintenanceNone;
                (void)GP100_UserDataTransferHandle(
                    &request, ready, s_midiResponse, &s_midiResponseSize);
                continue;
            }
            if (GP100_UserDataTransferActive())
            {
                continue;
            }
            if (gp100_sysex_parse(s_midiMessage, messageLength, &request) &&
                request.address == GP100_OG_EDIT_FXSLOT_USAGE)
            {
                /* It reads and checks all stored presets, far longer than a block, and changes nothing: the audio goes on. */
                (void)gp100_midi_runtime_handle_message(
                    &s_midiRuntime, s_midiMessage, messageLength, &result);
                continue;
            }
            if (gp100_sysex_parse(s_midiMessage, messageLength, &request) &&
                (request.address == GP100_SYSEX_SYSTEM_ERASE_USER_DATA ||
                 request.address == GP100_SYSEX_SYSTEM_ENTER_RECOVERY))
            {
                GP100_ApplicationStoreWaitingSettings();
            }
            GP100_ApplicationReadAhead(s_midiMessage, messageLength);
            (void)gp100_firmware_runtime_settle(&s_runtime, &s_cleanPreset);
            if (gp100_sysex_parse(s_midiMessage, messageLength, &request) && GP100_OG_EDIT_IS_KNOB(request.address))
            {
                /* Changes only what the main loop owns; the audio takes it in GP100_AudioBindingSync. */
                handled = gp100_midi_runtime_handle_message(
                    &s_midiRuntime, s_midiMessage, messageLength, &result);
            }
            else
            {
                GP100_AudioTransportWaitForSlack();
                interruptMask = DisableGlobalIRQ();
                handled = gp100_midi_runtime_handle_message(
                    &s_midiRuntime, s_midiMessage, messageLength, &result);
                EnableGlobalIRQ(interruptMask);
            }
            s_readAhead.valid = false;
            GP100_ApplicationServiceCaptureJob();
            GP100_ApplicationServiceCabinetDelete();
            GP100_ApplicationServiceCalibrationAndOrder();
            GP100_ApplicationServiceFxSlotJob();
            if (handled && s_sysexSavePending)
            {
                handled = GP100_ApplicationSaveSysExPreset(
                    s_sysexSaveUserIndex);
                s_sysexSavePending = false;
                if (handled)
                {
                    ++s_status.sysex_writes;
                }
            }
            if (handled && s_sysexCabinetPending)
            {
                handled = GP100_ApplicationSaveSysExCabinet(
                    s_sysexCabinetUserIndex,
                    s_sysexCabinetReloadPending);
                s_sysexCabinetPending = false;
                s_sysexCabinetReloadPending = false;
                if (handled)
                {
                    ++s_status.sysex_writes;
                }
            }
            if (handled && s_sysexUserAmpPending)
            {
                handled = GP100_ApplicationSaveSysExUserAmp(
                    s_sysexUserAmpIndex,
                    s_sysexUserAmpReloadPending);
                s_sysexUserAmpPending = false;
                s_sysexUserAmpReloadPending = false;
                if (handled)
                {
                    ++s_status.sysex_writes;
                }
            }
            if (handled && s_sysexUserAmpDescriptorPending)
            {
                handled = GP100_ApplicationSaveSysExUserAmpDescriptor(
                    s_sysexUserAmpDescriptorIndex,
                    s_sysexUserAmpDescriptorReloadPending);
                s_sysexUserAmpDescriptorPending = false;
                s_sysexUserAmpDescriptorReloadPending = false;
                if (handled)
                {
                    ++s_status.sysex_writes;
                }
            }
            if (!handled)
            {
                ++s_status.midi_errors;
            }
            else
            {
                GP100_ApplicationApplyMidiResult(&result);
            }
        }
        else if (pollResult == GP100_MIDI_POLL_DISCARDED ||
                 pollResult == GP100_MIDI_POLL_OUTPUT_TOO_SMALL)
        {
            ++s_status.midi_errors;
        }
    } while (pollResult == GP100_MIDI_POLL_MESSAGE ||
             pollResult == GP100_MIDI_POLL_DISCARDED);
    s_status.midi_dropped = GP100_MidiInputDropped();
    s_status.midi_uart_errors = GP100_MidiInputErrors();
    return sawInput;
}

static int GP100_TunerRoundedCents(float cents)
{
    return (int)(cents < 0.0f ? cents - 0.5f : cents + 0.5f);
}

static bool GP100_ApplicationServiceTuner(void)
{
    gp100_tuner_model_t *model = &s_runtime.ui.tuner;
    const bool listen = s_runtime.ui.mode == GP100_UI_MODE_TUNER;
    const uint32_t now = g_gp100_board_state.milliseconds;
    gp100_tuner_reading_t previous;
    gp100_tuner_pitch_result_t result;
    uint8_t previousTuned;
    float previousStrobe;
    float hz = 0.0f;
    bool attack;

    if (listen != s_tunerListening)
    {
        /* The audio callback fills s_tunerPitch only while the tuner is open. */
        if (listen)
        {
            gp100_tuner_pitch_reset(&s_tunerPitch);
            gp100_tuner_clear_history(model);
        }
        GP100_AudioBindingSetTuner(listen ? &s_tunerPitch : NULL);
        s_tunerListening = listen;
    }
    if (!listen)
    {
        s_strumListening = false;
        return false;
    }
    previous = model->reading;
    previousTuned = model->tuned_mask;
    previousStrobe = model->strobe;
    result = gp100_tuner_pitch_read(&s_tunerPitch, &hz, &attack);
    (void)gp100_tuner_track(model, result, hz, attack, now);
    if (gp100_tuner_wants_strum(model) != s_strumListening)
    {
        s_strumListening = !s_strumListening;
        gp100_strum_reset(&s_strumPitch);
        model->strum_shown = false;
    }
    if (s_strumListening)
    {
        float strings[GP100_TUNER_MAX_STRINGS];
        gp100_strum_result_t strum;
        const uint8_t count = gp100_tuner_string_hz(model, strings);

        gp100_strum_take(&s_strumPitch, &s_tunerPitch, attack);
        if (gp100_strum_step(&s_strumPitch, strings, count, &strum))
        {
            gp100_tuner_show_strum(model, &strum);
            s_tunerRenderPending = true;
        }
    }
    if (previous.valid != model->reading.valid ||
        previous.stable_note_index != model->reading.stable_note_index ||
        previous.target_note_index != model->reading.target_note_index ||
        previous.target_string != model->reading.target_string ||
        GP100_TunerRoundedCents(previous.target_cents) !=
            GP100_TunerRoundedCents(model->reading.target_cents) ||
        previousTuned != model->tuned_mask ||
        (model->view == GP100_TUNER_VIEW_STROBE && previousStrobe != model->strobe))
    {
        s_tunerRenderPending = true;
    }
    if (s_status.display_initialized && s_tunerRenderPending && now - s_tunerRenderMs >= GP100_TUNER_REDRAW_MS)
    {
        s_tunerRenderPending = false;
        s_tunerRenderMs = now;
        (void)GP100_ApplicationRender();
    }
    return result != GP100_TUNER_PITCH_WAIT;
}

/* Something plays or listens without a sound of the guitar at the outputs: a write would make a hole in it. */
static bool GP100_ApplicationPlaysAlone(void)
{
    return s_runtime.rhythm.enabled || s_runtime.looper.count_in_wait ||
           s_runtime.ui.mode == GP100_UI_MODE_TUNER ||    /* it is silent, and must not miss a string */
           (s_runtime.looper.state != GP100_LOOPER_IDLE && s_runtime.looper.state != GP100_LOOPER_STOPPED);
}

static bool GP100_ApplicationSettingsMayBeWritten(uint32_t waitedMs)
{
    uint32_t silentMs;
    uint32_t quietMs;

    if (GP100_ApplicationPlaysAlone() || GP100_AudioBindingPatchPending())
    {
        return false;
    }
    GP100_AudioBindingSilence(&silentMs, &quietMs);
    return silentMs >= GP100_SETTINGS_SILENT_MS ||
           (waitedMs >= GP100_SETTINGS_QUIET_AFTER_MS && quietMs >= GP100_SETTINGS_SILENT_MS) ||
           waitedMs >= GP100_SETTINGS_LATEST_MS;
}

/* For what needs them in the flash: a backup, an update, an erase of everything. */
static void GP100_ApplicationStoreWaitingSettings(void)
{
    if (s_settingsWriter.dirty_countdown != 0u)
    {
        gp100_settings_writer_mark_dirty_now(&s_settingsWriter);
        (void)GP100_ApplicationWriteSettings(&s_settingsWriter, &s_settingsToSave);
    }
}

/* Erases the sector the journal comes to next, in a long silence, so that no write has to. */
static void GP100_ApplicationPrepareSettingsSector(void)
{
    const uint8_t *const region = GP100_FlashPointer(GP100_SETTINGS_STORE_BASE, GP100_SETTINGS_STORE_BYTES);
    uint32_t silentMs;
    uint32_t quietMs;

    GP100_AudioBindingSilence(&silentMs, &quietMs);
    if (silentMs < GP100_SETTINGS_ERASE_SILENT_MS || GP100_ApplicationPlaysAlone() ||
        GP100_AudioBindingPatchPending())
    {
        return;
    }
    if (gp100_settings_store_next_sector_ready(region))
    {
        s_settingsSpareUnchecked = false;
    }
    else if (GP100_AudioTransportBeginFlashWrite())
    {
        s_settingsSpareUnchecked = false;
        if (!gp100_settings_store_erase_next_sector(region, &s_flashHooks))
        {
            ++s_status.persistence_errors;
        }
        GP100_AudioTransportEndFlashWrite();
    }
}

static bool GP100_ApplicationServiceSettingsWriter(void)
{
    const uint32_t milliseconds = g_gp100_board_state.milliseconds;

    if (!s_persistenceConfigured ||
        milliseconds == s_lastSettingsServiceMs)
    {
        return false;
    }
    s_lastSettingsServiceMs = milliseconds;
    if (s_settingsWriter.dirty_countdown == 0u)
    {
        s_settingsWaitSinceMs = milliseconds;
        if (s_settingsSpareUnchecked)
        {
            GP100_ApplicationPrepareSettingsSector();
        }
    }
    else if (s_settingsWriter.dirty_countdown == 1u &&
             !GP100_ApplicationSettingsMayBeWritten(milliseconds - s_settingsWaitSinceMs))
    {
        return false;
    }
    return GP100_ApplicationWriteSettings(&s_settingsWriter, &s_settingsToSave) !=
           GP100_SETTINGS_WRITER_IDLE;
}

static bool GP100_ApplicationServiceGenreWriter(void)
{
    const gp100_genre_writer_hooks_t hooks = {
        NULL, GP100_ApplicationEraseSector, GP100_ApplicationProgramErased
    };
    gp100_genre_writer_result_t result;

    if (!s_sysexGenrePending || !s_persistenceConfigured)
    {
        return false;
    }
    result = gp100_genre_writer_append(
        &s_genreWriter, &s_sysexSession.genre_catalog, &hooks);
    if (result == GP100_GENRE_WRITER_WRITTEN)
    {
        s_sysexGenrePending = false;
        ++s_status.genre_writes;
        return true;
    }
    ++s_status.persistence_errors;
    return true;
}

/* The Test drive screen moves on its own. The other ways out of it than EXIT (a footswitch, GLOBAL, EDIT) stop the car here. */
static void GP100_ApplicationServiceTestDrive(void)
{
    static bool wasOpen;
    static uint32_t frameAtMs;
    const uint32_t now = g_gp100_board_state.milliseconds;
    const bool open = s_runtime.ui.mode == GP100_UI_MODE_GLOBAL &&
        s_runtime.ui.global.view == GP100_GLOBAL_VIEW_TEST_DRIVE;
    uint16_t position = 0u;

    if (!open)
    {
        if (wasOpen)
        {
            gp100_test_drive_close();
            /* The pedal moved the car, not the volume: that catches up now. */
            GP100_ApplicationFollowPedalVolume(true);
        }
        wasOpen = false;
        return;
    }
    if (wasOpen && (uint32_t)(now - frameAtMs) < GP100_TEST_DRIVE_FRAME_MS)
    {
        return;
    }
    wasOpen = true;
    frameAtMs = now;
    (void)gp100_expression_runtime_normalize_adc(
        s_expressionValue, s_runtime.calibration_heel, s_runtime.calibration_toe, &position);
    gp100_test_drive_tick(position);
    (void)GP100_ApplicationRender();
}

static bool GP100_ApplicationServicePass(void)
{
    gp100_event_t event;
    gp100_expression_route_result_t routeResult;
    bool sawEvent = false;

    ++s_serviceLoops;
    if (!s_status.initialized)
    {
        return false;
    }
    if (GP100_UserDataTransferActive())
    {
        while (GP100_ControlInputPop(&event))
        {
            sawEvent = true;
        }
        sawEvent = (s_status.midi_running && GP100_ApplicationServiceMidi()) || sawEvent;
        if (GP100_UserDataTransferApplying())
        {
            GP100_ApplicationStopAudio();
            GP100_UserDataTransferApply(s_midiResponse, &s_midiResponseSize);
            sawEvent = true;
        }
        return sawEvent;
    }
    while (GP100_ControlInputPop(&event))
    {
        sawEvent = true;
        (void)GP100_ApplicationHandleEvent(&event);
    }
    sawEvent = GP100_ApplicationContinueDisplay() || sawEvent;
    if (s_renderHeld)
    {
        (void)GP100_ApplicationRender();
        sawEvent = true;
    }
    if (s_status.analog_running &&
        s_runtime.ui.mode == GP100_UI_MODE_HARDWARE_TEST)
    {
        bool changed = s_expressionValue != s_hardwareTestPedalValue;

        (void)gp100_hardware_test_observe_pedal(
            &s_runtime.ui.hardware_test, s_expressionValue);
        if (changed)
        {
            s_hardwareTestPedalValue = s_expressionValue;
            sawEvent = true;
            if (s_status.display_initialized)
            {
                (void)GP100_ApplicationRender();
            }
        }
    }
    else if (s_status.analog_running)
    {
        routeResult = gp100_event_router_sample_expression(
            &s_eventRouter, s_expressionValue,
            g_gp100_board_state.milliseconds, &event);
        if (routeResult > GP100_EXPRESSION_ROUTE_UNCHANGED)
        {
            sawEvent = true;
            ++s_status.expression_events;
            (void)GP100_ApplicationHandleEvent(&event);
        }
    }
    if (s_previewWaiting &&
        (uint32_t)(g_gp100_board_state.milliseconds - s_previewDeadlineMs) < UINT32_C(0x80000000))
    {
        const gp100_event_t tick = {.code = GP100_UI_TICK_EVENT_CODE};

        s_previewWaiting = false;
        if (GP100_ApplicationPreviewPending())
        {
            sawEvent = true;
            (void)GP100_ApplicationHandleEvent(&tick);
        }
    }
    GP100_ApplicationServiceTestDrive();
    if ((uint32_t)(g_gp100_board_state.milliseconds - s_hintDeadlineMs) < UINT32_C(0x80000000))
    {
        s_hintDeadlineMs = g_gp100_board_state.milliseconds + GP100_HINT_SWAP_MS;
        if (s_status.display_initialized &&
            gp100_patch_editor_hint_swap(&s_runtime.ui.patch_editor, s_runtime.ui.mode,
                                         &s_runtime.preset))
        {
            (void)GP100_ApplicationRender();
        }
    }
    /* A quantized close can complete in the audio ISR after the button event;
     * the time, the bars and the count-in move on their own: redraw every 100 ms
     * while something on the Looper screen is moving. The Drum screen shows the
     * count-in beat and the wait for the loop. */
    if (s_status.display_initialized)
    {
        const gp100_looper_engine_t *looper = &s_runtime.looper;
        const uint32_t now = g_gp100_board_state.milliseconds;
        const uint16_t drumStatus = (uint16_t)(looper->count_in_beat | (looper->drum_waiting ? 0x100u : 0u) |
                                               (looper->count_in_wait ? 0x200u : 0u) |
                                               (looper->drum_pattern_ticks != 0u ? 0x400u : 0u));
        const bool moving = looper->state == GP100_LOOPER_RECORDING ||
                            looper->state == GP100_LOOPER_PLAYING ||
                            looper->state == GP100_LOOPER_OVERDUBBING ||
                            looper->drum_pattern_ticks != 0u || drumStatus != 0u;

        /* A loop that stops on its own (end of a synced take): let the drums follow it,
         * with one tick per state change. */
        static uint8_t s_followTickState;
        if ((uint8_t)(looper->state + 1) != s_runtime.ui.looper_drum_follow &&
            (uint8_t)(looper->state + 1) != s_followTickState)
        {
            const gp100_event_t tick = {.code = GP100_UI_TICK_EVENT_CODE};
            s_followTickState = (uint8_t)(looper->state + 1);
            (void)GP100_ApplicationHandleEvent(&tick);
        }
        /* Also once when the drums stop or a count-in ends, so no stale beats stay on screen. */
        if ((s_runtime.ui.mode == GP100_UI_MODE_LOOPER &&
             (s_renderedLooperState != looper->state || drumStatus != s_renderedDrumStatus ||
              (moving && now - s_looperRenderMs >= GP100_LOOPER_REFRESH_MS))) ||
            (s_runtime.ui.mode == GP100_UI_MODE_DRUM && drumStatus != s_renderedDrumStatus))
        {
            s_looperRenderMs = now;
            s_renderedDrumStatus = drumStatus;
            (void)GP100_ApplicationRender();
        }
    }
    if (gp100_firmware_runtime_lock_tick(&s_runtime, g_gp100_board_state.milliseconds))
    {
        sawEvent = true;
        if (s_status.display_initialized)
        {
            (void)GP100_ApplicationRender();
        }
    }
    if (s_runtime.ui.save.notice &&
        (uint32_t)(g_gp100_board_state.milliseconds - s_runtime.ui.save.notice_ms) >= GP100_LOCK_NOTICE_MS)
    {
        s_runtime.ui.save.notice = false;
        sawEvent = true;
        if (s_status.display_initialized) (void)GP100_ApplicationRender();
    }
    if (s_runtime.ui.usb_notice &&
        (uint32_t)(g_gp100_board_state.milliseconds - s_runtime.ui.usb_notice_ms) >= GP100_LOCK_NOTICE_MS)
    {
        s_runtime.ui.usb_notice = false;
        sawEvent = true;
        if (s_status.display_initialized)
        {
            (void)GP100_ApplicationRender();
        }
    }
    if (s_runtime.ui.output_notice &&
        (uint32_t)(g_gp100_board_state.milliseconds - s_runtime.ui.output_notice_ms) >= GP100_LOCK_NOTICE_MS)
    {
        s_runtime.ui.output_notice = false;
        sawEvent = true;
        if (s_status.display_initialized)
        {
            (void)GP100_ApplicationRender();
        }
    }
    if (s_runtime.ui.lock_notice &&
        (uint32_t)(g_gp100_board_state.milliseconds - s_runtime.ui.lock_notice_ms) >= GP100_LOCK_NOTICE_MS)
    {
        s_runtime.ui.lock_notice = false;
        sawEvent = true;
        if (s_status.display_initialized)
        {
            (void)GP100_ApplicationRender();
        }
    }
    if (s_runtime.ui.tap_tempo_enabled || s_runtime.ui.tap_flash)
    {
        /* Flash the BPM block at the tempo: lit for the first half of every beat. */
        const uint32_t bpm = gp100_preset_tempo_bpm(&s_runtime.preset);
        const uint32_t beat_ms = bpm >= 40u ? 60000u / bpm : 500u;
        const bool lit = s_runtime.ui.tap_tempo_enabled &&
                         (g_gp100_board_state.milliseconds % beat_ms) < beat_ms / 2u;
        if (lit != s_runtime.ui.tap_flash)
        {
            s_runtime.ui.tap_flash = lit;
            sawEvent = true;
            if (s_status.display_initialized && s_runtime.ui.mode == GP100_UI_MODE_PLAY)
            {
                (void)GP100_ApplicationRender();
            }
        }
    }
    if (s_runtime.ui.mode == GP100_UI_MODE_HARDWARE_TEST &&
        s_hardwareTestTickMs != g_gp100_board_state.milliseconds)
    {
        s_hardwareTestTickMs = g_gp100_board_state.milliseconds;
        if (gp100_hardware_test_tick(&s_runtime.ui.hardware_test))
        {
            sawEvent = true;
            if (s_status.display_initialized)
            {
                (void)GP100_ApplicationRender();
            }
        }
    }
    if (s_status.midi_running && GP100_ApplicationServiceMidi())
    {
        sawEvent = true;
    }
    if (GP100_UserDataTransferActive())
    {
        return sawEvent;
    }
    if (GP100_ApplicationServiceUsbAudio())
    {
        sawEvent = true;
    }
    if (GP100_AudioBindingService())
    {
        sawEvent = true;
    }
    if (s_renderDeferred &&
        (!GP100_AudioBindingPatchPending() ||
         (uint32_t)(g_gp100_board_state.milliseconds - s_renderDeferredAtMs) >= GP100_RENDER_DEFER_MAX_MS))
    {
        /* The redraw a preset change held back (GP100_ApplicationRender). */
        (void)GP100_ApplicationRender();
        sawEvent = true;
    }
    if (GP100_ApplicationServiceTuner())
    {
        sawEvent = true;
    }
    if (GP100_ApplicationServiceSettingsWriter())
    {
        sawEvent = true;
    }
    if (GP100_ApplicationServiceGenreWriter())
    {
        sawEvent = true;
    }
    if (s_displayRetryPending &&
        (uint32_t)(g_gp100_board_state.milliseconds - s_displayFailedAtMs) >=
            GP100_DISPLAY_RETRY_DELAY_MS)
    {
        /* Retry a transport failure once. A newer render takes precedence. */
        s_displayRetryPending = false;
        s_displayRetried = true;
        (void)GP100_ApplicationFlushDisplay();
        sawEvent = true;
    }
    return sawEvent;
}

bool GP100_ApplicationService(void)
{
    const uint32_t startedAt = DWT->CYCCNT;
    bool serviced;

    if (gp100_audio_retry_due(&s_audioRetry, g_gp100_board_state.milliseconds))
    {
        /* Once in a while the converter does not answer after a restart that kept its power. Without this the pedal was silent
         * until it was switched off. */
        (void)GP100_ApplicationStartAudio();
    }
    s_inService = true;
    serviced = GP100_ApplicationServicePass();
    s_inService = false;
    const uint32_t cycles = DWT->CYCCNT - startedAt;
    s_longestPass = cycles > s_longestPass ? cycles : s_longestPass;
    return serviced;
}

gp100_firmware_runtime_t *GP100_ApplicationRuntime(void)
{
    return s_status.initialized ? &s_runtime : NULL;
}

const gp100_application_status_t *GP100_ApplicationStatus(void)
{
    gp100_audio_binding_status_t audioStatus;

    GP100_AudioBindingGetStatus(&audioStatus);
    s_status.audio_running = audioStatus.running;
    s_status.audio_blocks = audioStatus.processed_blocks;
    s_status.audio_errors = audioStatus.processing_errors;
    s_status.audio_clipped_samples = audioStatus.clipped_samples;
    s_status.rhythm_audio_blocks = audioStatus.rhythm_blocks;
    s_status.rhythm_audio_errors = audioStatus.rhythm_errors;
    s_status.rhythm_dropped_triggers =
        audioStatus.rhythm_dropped_triggers;
    s_status.looper_audio_blocks = audioStatus.looper_blocks;
    s_status.looper_audio_errors = audioStatus.looper_errors;
    s_status.looper_wraps = audioStatus.looper_wraps;
    s_status.looper_capacity_stops = audioStatus.looper_capacity_stops;
    return &s_status;
}
