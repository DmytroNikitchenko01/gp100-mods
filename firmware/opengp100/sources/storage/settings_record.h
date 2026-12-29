#ifndef GP100_SETTINGS_RECORD_H
#define GP100_SETTINGS_RECORD_H

#include "protocol/midi/sysex/vendor_sysex_global.h"

#include "tuner/tuner_model.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Language identifiers the stored setting and the SysEx message accept (there is no language menu). */
#define GP100_LANGUAGE_COUNT 9u

#define GP100_SETTINGS_FLASH_BASE UINT32_C(0x007f0000)
#define GP100_SETTINGS_FLASH_BYTES 0x9000u
#define GP100_SETTINGS_SECTOR_COUNT 9u
#define GP100_SETTINGS_RECORD_SIZE 0x84u
#define GP100_SETTINGS_LIMITER_RECORD_SIZE 0x8cu
#define GP100_SETTINGS_OUTPUT_RECORD_SIZE 0x90u
/* OGS4 appends standalone units, Auto USB units and Full power (0/1).
 * All zero means no editor configuration yet. */
#define GP100_SETTINGS_DSP_OFFSET GP100_SETTINGS_OUTPUT_RECORD_SIZE
#define GP100_SETTINGS_DSP_BYTES 3u
#define GP100_SETTINGS_EXTENDED_RECORD_SIZE (GP100_SETTINGS_DSP_OFFSET + GP100_SETTINGS_DSP_BYTES)
/* OGS5 appends the global tempo: Tempo source word (0 patch, 1 global) and the global BPM word (0 = not set yet,
 * else 40..250). All zero = every patch plays its own tempo. */
#define GP100_SETTINGS_TEMPO_OFFSET GP100_SETTINGS_EXTENDED_RECORD_SIZE
#define GP100_SETTINGS_TEMPO_BYTES 4u
#define GP100_SETTINGS_TEMPO_RECORD_SIZE (GP100_SETTINGS_TEMPO_OFFSET + GP100_SETTINGS_TEMPO_BYTES)
/* OGS6 appends the output balance word: half decibels, -40..40, positive = the right side is louder. */
#define GP100_SETTINGS_BALANCE_OFFSET GP100_SETTINGS_TEMPO_RECORD_SIZE
#define GP100_SETTINGS_BALANCE_BYTES 2u
#define GP100_SETTINGS_BALANCE_RECORD_SIZE (GP100_SETTINGS_BALANCE_OFFSET + GP100_SETTINGS_BALANCE_BYTES)
/* OGS7 appends a second set of output settings: one for the 6.3 mm jacks, one for headphones. One converter feeds all
 * of them, so one set plays at a time. It is in the usual words; the other one waits here, and a switch swaps them.
 * Words: 1 = the phones' set plays; 1 = a second set exists; no cab L, no cab R, out L, out R, balance, master volume;
 * then the 15 Global EQ values. All zero = only the jacks' set, as before. */
#define GP100_SETTINGS_OUTPUTS_OFFSET GP100_SETTINGS_BALANCE_RECORD_SIZE
#define GP100_SETTINGS_OUTPUTS_BYTES (8u * 2u + GP100_SYSEX_GLOBAL_PARAMETER_COUNT * 4u)
#define GP100_SETTINGS_OUTPUTS_RECORD_SIZE (GP100_SETTINGS_OUTPUTS_OFFSET + GP100_SETTINGS_OUTPUTS_BYTES)
/* OGS8 appends the count-in's clicks and what the tuner has more than Valeton's.
 * Clicks: the drum sound of the first beat and of the others (1..13) and their volume in percent (25..200). Three words; 0 = as
 * before (ride bell, closed hi-hat, 100 %). */
#define GP100_SETTINGS_CLICK_OFFSET GP100_SETTINGS_OUTPUTS_RECORD_SIZE
#define GP100_SETTINGS_CLICK_BYTES 6u
#define GP100_SETTINGS_CLICK_RECORD_SIZE (GP100_SETTINGS_CLICK_OFFSET + GP100_SETTINGS_CLICK_BYTES)
#define GP100_SETTINGS_CLICK_SOUNDS 13
#define GP100_SETTINGS_CLICK_FIRST_DEFAULT 12    /* ride bell */
#define GP100_SETTINGS_CLICK_OTHER_DEFAULT 7     /* closed hi-hat */
#define GP100_SETTINGS_CLICK_VOLUME_DEFAULT 100
#define GP100_SETTINGS_CLICK_VOLUME_MIN 25
#define GP100_SETTINGS_CLICK_VOLUME_MAX 200
/* Tuner: capo (frets, 0..12), view (gp100_tuner_view_t) and the player's own two tunings, each a number of strings
 * (0 = never set) and 7 notes (0 = E0). */
#define GP100_SETTINGS_TUNER_OFFSET GP100_SETTINGS_CLICK_RECORD_SIZE
#define GP100_SETTINGS_TUNER_BYTES (2u + GP100_TUNER_OWN_COUNT * (1u + GP100_TUNER_MAX_STRINGS))
#define GP100_SETTINGS_TUNER_RECORD_SIZE (GP100_SETTINGS_TUNER_OFFSET + GP100_SETTINGS_TUNER_BYTES)
#define GP100_SETTINGS_PAYLOAD_SIZE 0x80u
#define GP100_SETTINGS_CRC_OFFSET 0x80u
#define GP100_SETTINGS_SLOT_COUNT 279u
#define GP100_SETTINGS_LEGACY_48_RECORD_SIZE 0x48u
#define GP100_SETTINGS_LEGACY_48_SLOT_COUNT 512u
#define GP100_SETTINGS_LEGACY_44_RECORD_SIZE 0x44u
#define GP100_SETTINGS_LEGACY_44_SLOT_COUNT 542u
#define GP100_SETTINGS_V210_VERSION_WORD UINT16_C(0x0201)
#define GP100_SETTINGS_V210_DATA_REVISION UINT16_C(0x0012)

typedef enum gp100_settings_repair {
    GP100_SETTINGS_REPAIR_NONE = 0u,
    GP100_SETTINGS_REPAIR_CURRENT_PRESET = UINT32_C(1) << 0,
    GP100_SETTINGS_REPAIR_FOOTSWITCH = UINT32_C(1) << 1,
    GP100_SETTINGS_REPAIR_RHYTHM = UINT32_C(1) << 2,
    GP100_SETTINGS_REPAIR_TUNER = UINT32_C(1) << 3,
    GP100_SETTINGS_REPAIR_LANGUAGE = UINT32_C(1) << 4,
    GP100_SETTINGS_REPAIR_LOOPER = UINT32_C(1) << 5,
    GP100_SETTINGS_REPAIR_LEVELS = UINT32_C(1) << 6,
    GP100_SETTINGS_REPAIR_USB = UINT32_C(1) << 7,
    GP100_SETTINGS_REPAIR_TAP_SYNC = UINT32_C(1) << 8,
    GP100_SETTINGS_REPAIR_OUTPUT = UINT32_C(1) << 9,
    GP100_SETTINGS_REPAIR_REVISION = UINT32_C(1) << 10,
    GP100_SETTINGS_REPAIR_GLOBAL_EQ = UINT32_C(1) << 11,
    GP100_SETTINGS_REPAIR_RESERVED_FLAGS = UINT32_C(1) << 12,
    GP100_SETTINGS_REPAIR_LIMITER = UINT32_C(1) << 13
} gp100_settings_repair_t;

typedef enum gp100_settings_format {
    GP100_SETTINGS_FORMAT_CURRENT_84 = 0,
    GP100_SETTINGS_FORMAT_LEGACY_48,
    GP100_SETTINGS_FORMAT_LEGACY_44
} gp100_settings_format_t;

typedef struct gp100_settings_record {
    uint8_t bytes[GP100_SETTINGS_TUNER_RECORD_SIZE];
} gp100_settings_record_t;

typedef enum gp100_settings_field {
    GP100_SETTINGS_CURRENT_PRESET = 0x00,
    GP100_SETTINGS_FOOTSWITCH_MODE = 0x02,
    GP100_SETTINGS_DRUM_GENRE = 0x04,
    GP100_SETTINGS_DRUM_STYLE = 0x06,
    GP100_SETTINGS_DRUM_STYLE_IN_GENRE = 0x08,
    GP100_SETTINGS_DRUM_TEMPO = 0x0a,
    GP100_SETTINGS_DRUM_VOLUME = 0x0c,
    GP100_SETTINGS_TUNER_REFERENCE_HZ = 0x0e,
    GP100_SETTINGS_TUNER_MODE = 0x10,
    GP100_SETTINGS_LANGUAGE_INDEX = 0x12,
    GP100_SETTINGS_LOOPER_POSITION = 0x14,
    GP100_SETTINGS_QUICK_REMOVE = 0x16,   /* unused: older firmware's "hold EDIT removes" (0/1, still repaired) */
    GP100_SETTINGS_UNSAVED_WARNING_OFF = 0x18, /* 0/1: 1 = no "unsaved changes" warning when PARA changes preset (the other free flag word; 0 = warn keeps old records unchanged) */
    GP100_SETTINGS_LOOP_RECORD_VOLUME = 0x1a,
    GP100_SETTINGS_LOOP_PLAYBACK_VOLUME = 0x1c,
    GP100_SETTINGS_MASTER_VOLUME = 0x1e,
    GP100_SETTINGS_INPUT_LEVEL_DB = 0x20,
    GP100_SETTINGS_USB_MONITOR_LEVEL_DB = 0x22,
    GP100_SETTINGS_USB_RECORD_SOURCE_LEFT = 0x24,
    GP100_SETTINGS_USB_RECORD_SOURCE_RIGHT = 0x26,
    GP100_SETTINGS_FIRMWARE_VERSION = 0x28,
    GP100_SETTINGS_USB_RECORD_LEVEL_DB = 0x2a,
    GP100_SETTINGS_DATA_REVISION = 0x2c,
    GP100_SETTINGS_TAP_SYNC_PRE = 0x2e,
    GP100_SETTINGS_TAP_SYNC_WAH = 0x30,
    GP100_SETTINGS_TAP_SYNC_DISTORTION = 0x32,
    GP100_SETTINGS_TAP_SYNC_AMPLIFIER = 0x34,
    GP100_SETTINGS_TAP_SYNC_NOISE_GATE = 0x36,
    GP100_SETTINGS_TAP_SYNC_CABINET = 0x38,
    GP100_SETTINGS_TAP_SYNC_MODULATION = 0x3a,
    GP100_SETTINGS_TAP_SYNC_DELAY = 0x3c,
    GP100_SETTINGS_TAP_SYNC_REVERB = 0x3e,
    GP100_SETTINGS_NO_CAB_LEFT = 0x40,
    GP100_SETTINGS_NO_CAB_RIGHT = 0x42,
    GP100_SETTINGS_LIMITER_ENABLED = 0x84,
    GP100_SETTINGS_LIMITER_THRESHOLD_DB = 0x86,
    GP100_SETTINGS_LIMITER_CEILING_DB = 0x88,
    GP100_SETTINGS_LIMITER_RELEASE_DB_PER_SEC = 0x8a,
    GP100_SETTINGS_OUTPUT_LEFT = 0x8c,
    GP100_SETTINGS_OUTPUT_RIGHT = 0x8e,
    GP100_SETTINGS_TEMPO_SOURCE = GP100_SETTINGS_TEMPO_OFFSET,        /* 0 = each patch's tempo, 1 = one global tempo */
    GP100_SETTINGS_GLOBAL_BPM = GP100_SETTINGS_TEMPO_OFFSET + 2,      /* the global tempo; 0 = never set */
    GP100_SETTINGS_OUTPUT_BALANCE = GP100_SETTINGS_BALANCE_OFFSET,    /* half dB; 0 = centre, positive = right louder */
    /* get gives the default for a stored 0, and set stores 0 for the default */
    GP100_SETTINGS_CLICK_FIRST = GP100_SETTINGS_CLICK_OFFSET,
    GP100_SETTINGS_CLICK_OTHER = GP100_SETTINGS_CLICK_OFFSET + 2,
    GP100_SETTINGS_CLICK_VOLUME = GP100_SETTINGS_CLICK_OFFSET + 4,
    /* Drum menu options (0/1). They reuse tap-sync flag words of effects that have no tempo:
     * nothing reads those, and they are already stored and repaired as 0/1. */
    GP100_SETTINGS_DRUM_BPM_FROM_PATCH = GP100_SETTINGS_TAP_SYNC_WAH,
    GP100_SETTINGS_LOOPER_DRUMS_OUT = GP100_SETTINGS_TAP_SYNC_DISTORTION,   /* DRUM in the Looper: 0 = drums play with the loop, 1 = out
                                                                             * (was "Start with loop"; drums now always join at the loop start) */
    GP100_SETTINGS_DRUM_COUNT_IN = GP100_SETTINGS_TAP_SYNC_AMPLIFIER,
    /* Looper menu options, in three more unused tap-sync words. Sync and Drum bar go above 1,
     * so the repair allows them their own range. */
    GP100_SETTINGS_LOOPER_DUB_AFTER_REC = GP100_SETTINGS_TAP_SYNC_NOISE_GATE, /* 0 play, 1 overdub */
    GP100_SETTINGS_LOOPER_SYNC = GP100_SETTINGS_TAP_SYNC_CABINET,             /* 0 off, 1..3 = 1/4, 1/8, 1/16 */
    GP100_SETTINGS_LOOPER_DRUM_BAR = GP100_SETTINGS_TAP_SYNC_REVERB           /* 2 = hide, else show (0 and 1 were Auto/Show) */
} gp100_settings_field_t;

uint32_t gp100_settings_stored_crc(
    const gp100_settings_record_t *record);
bool gp100_settings_validate(
    const gp100_settings_record_t *record);
void gp100_settings_update_crc(gp100_settings_record_t *record);
bool gp100_settings_equal(const gp100_settings_record_t *left,
                          const gp100_settings_record_t *right);

bool gp100_settings_get_i16(
    const gp100_settings_record_t *record,
    gp100_settings_field_t field,
    int16_t *value);
bool gp100_settings_set_i16(
    gp100_settings_record_t *record,
    gp100_settings_field_t field,
    int16_t value);

/* Two sets of output settings (see OGS7 above): master volume, balance, no cab, output sources and Global EQ. */
bool gp100_settings_phones_active(const gp100_settings_record_t *record);
/* True once a second set exists, so the screens name the set they show. */
bool gp100_settings_has_two_outputs(const gp100_settings_record_t *record);
/* Swaps the two sets. The first switch makes the phones' set: a copy of the jacks' with the cabinets on. */
void gp100_settings_switch_output(gp100_settings_record_t *record);

/* The values of one set by number, for the Editor: 0 and 1 no cab L and R, 2 and 3 what the outputs L and R play
 * (gp100_output_source_t), 4 balance (half dB), 5 master volume, then the 15 Global EQ values
 * (gp100_global_eq_parameter_t). It does not matter which set plays. */
#define GP100_SETTINGS_OUTPUT_EQ_VALUE 6u
#define GP100_SETTINGS_OUTPUT_VALUES (GP100_SETTINGS_OUTPUT_EQ_VALUE + GP100_SYSEX_GLOBAL_PARAMETER_COUNT)
/* A phones' set that does not exist yet reads as the one the first switch would make. */
void gp100_settings_get_output_values(const gp100_settings_record_t *record, bool phones,
                                      float values[GP100_SETTINGS_OUTPUT_VALUES]);
/* Stores one value, limited to its range, and writes back what was stored. A change for the phones makes their set
 * if there is none; the set that plays stays the same. False for an unknown value number or a value that is no number. */
bool gp100_settings_set_output_value(gp100_settings_record_t *record, bool phones, size_t index, float *value);

/* Copy the five drum settings and report whether any value changed. */
bool gp100_settings_copy_drums(gp100_settings_record_t *target,
                               const gp100_settings_record_t *source);

bool gp100_settings_get_global_eq(
    const gp100_settings_record_t *record,
    gp100_sysex_global_state_t *global_eq);
bool gp100_settings_set_global_eq(
    gp100_settings_record_t *record,
    const gp100_sysex_global_state_t *global_eq);

/* Install the 15 recovered factory Global EQ words. */
bool gp100_settings_set_factory_global_eq(
    gp100_settings_record_t *record);

/* Refresh the two metadata words stamped by the V2.1 settings-snapshot path.
 * This does not update the journal CRC. */
bool gp100_settings_stamp_v210_snapshot(
    gp100_settings_record_t *record);

/* Apply the field-repair policy recovered from factory routine 0x14f10.
 * The return value is a bitwise gp100_settings_repair_t summary. A
 * changed record receives a fresh current-format CRC. language_count is the
 * number of identifiers installed in the runtime language catalog. */
uint32_t gp100_settings_normalize(
    gp100_settings_record_t *record,
    size_t language_count);

bool gp100_settings_slot_address(size_t slot, uint32_t *address);

/* Scan the current-format journal newest to oldest, as loader 0x19c34 does. */
bool gp100_settings_find_latest(
    const uint8_t *flash_region,
    size_t flash_region_size,
    gp100_settings_record_t *record,
    size_t *record_slot,
    size_t *next_slot);

/* Scan current format, then the two factory legacy formats and migrate. */
bool gp100_settings_find_latest_compatible(
    const uint8_t *flash_region,
    size_t flash_region_size,
    gp100_settings_record_t *record,
    gp100_settings_format_t *source_format,
    size_t *source_slot,
    size_t *next_slot);

#ifdef __cplusplus
}
#endif

#endif
