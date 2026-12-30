#ifndef GP100_VENDOR_SYSEX_OG_EDIT_H
#define GP100_VENDOR_SYSEX_OG_EDIT_H

/* OpenGP100 live-edit protocol (version 1). Our own commands for native
 * ("OG") patches; the Valeton domains stay as they are. Binary payloads are
 * nibble coded like the rest of the protocol. Every request gets a reply
 * whose first raw byte is a status code (gp100_og_edit_status_t). */

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "looper/looper_engine.h"
#include "storage/expression_calibration_record.h"
#include "storage/preset_record.h"
#include "storage/settings_record.h"
#include "tuner/tuner_model.h"
#include "vendor_sysex.h"

#ifdef __cplusplus
extern "C" {
#endif

/* 22: WATCH and CHANGED, the footswitch mode 2, momentary, the count-in's sounds and volume, and the settings from COUNT_IN on have the author's order.
 * The author's own firmware counts another way: his 15 has everything up to 20 here, his 16 is the footswitch mode. The app tells
 * them apart by the version at the end of HELLO, which our 15 and 16 did not have. */
/* 21: READ_TUNER tells every string of a strum, LOOPER_BUTTON 3 */
/* 20: READ_PEDAL, SET_CALIBRATION, READ_LOOPER, LOOPER_BUTTON, MOVE_PRESET, and the settings of the Looper and its menu */
/* 19: SET_EXPRESSION for three links, CABINET_DELETE, HELLO ends with the firmware's version, tuner: capo, view and own tunings */
/* 18: cabinets have more knobs than VOL (cab/cabinet_shape.h) */
/* 17: READ_EFFECTS */
/* 16: SET_PEDAL_VOLUME */
/* 15: SET_INPUT */
/* 14: 198 presets (READ_NAMES, RECALL, SAVE_AS); 99 before */
/* 13: READ_SETTINGS and SET_SETTING: the Global menu from the computer */
#define GP100_OG_EDIT_PROTOCOL_VERSION 16u
#define GP100_OG_EDIT_BASE UINT32_C(0x4f470000)
#define GP100_OG_EDIT_HELLO UINT32_C(0x4f470000)        /* read */
/* read: [OK, preset u16 le, modified, blocks or 0xff, output set that plays (protocol 11: 0 jacks, 1 phones)] */
#define GP100_OG_EDIT_STATUS UINT32_C(0x4f470001)
/* read, raw [] or [1] = also restart the peak values: [OK, then the bytes the firmware's diagnostics reader
 * writes (gp100_og_edit_set_diagnostics_reader; layout in app/application.c)]. BAD_REQUEST when there is none. */
#define GP100_OG_EDIT_DIAGNOSTICS UINT32_C(0x4f470002)
/* read, no payload (protocol 15): [OK, families, u64 le for each of them]: the effects this firmware has, bit n = algorithm n. The
 * player chooses them in the app when the update file is made (gp100_effect_available). */
#define GP100_OG_EDIT_READ_EFFECTS UINT32_C(0x4f470003)
/* read, no payload (protocol 16): [OK]. For 5 s from now CHANGED comes by itself, without a question, whenever a hand, a foot or another
 * MIDI device changed something: the preset, which one plays, a setting, the drums. What this program changes itself is not told. */
#define GP100_OG_EDIT_WATCH UINT32_C(0x4f470004)
/* sent by the pedal, at most every 30 ms: [OK]. Read what you show again. */
#define GP100_OG_EDIT_CHANGED UINT32_C(0x4f470005)
#define GP100_OG_EDIT_READ_PATCH UINT32_C(0x4f470010)   /* read, raw [chunk] */
#define GP100_OG_EDIT_READ_NAMES UINT32_C(0x4f470012)   /* read, raw [start, count] */
#define GP100_OG_EDIT_SET_PARAM UINT32_C(0x4f470020)    /* write, raw [block id, index, f32 le] */
#define GP100_OG_EDIT_SET_ENABLED UINT32_C(0x4f470021)  /* write, raw [block id, on] */
/* A knob or a switch of the working preset: handled while the audio interrupt runs, so it must not touch the looper. */
#define GP100_OG_EDIT_IS_KNOB(address) ((address) == GP100_OG_EDIT_SET_PARAM || (address) == GP100_OG_EDIT_SET_ENABLED)
/* write, raw [block id, switches]: 0 none, bit 0 footswitch -, bit 1 footswitch +, or GP100_PATCH_FOOTSWITCH_EXP (4)
 * for the expression pedal's toe switch, allowed only for the block the expression pedal is linked to */
#define GP100_OG_EDIT_SET_FOOTSWITCH UINT32_C(0x4f470022)
/* write, raw [block id, MIDI switch] (protocol 16): 0 none, 1 to 15 = CC 102 to 116 switches this effect on (0) and off (127) */
#define GP100_OG_EDIT_SET_MIDI_SWITCH UINT32_C(0x4f470023)
#define GP100_OG_EDIT_REPLACE_BLOCK UINT32_C(0x4f470030) /* write, raw [position, family, algorithm u16 le] */
#define GP100_OG_EDIT_INSERT_BLOCK UINT32_C(0x4f470031) /* write, raw [position, family, algorithm u16 le] */
#define GP100_OG_EDIT_REMOVE_BLOCK UINT32_C(0x4f470032) /* write, raw [position] */
#define GP100_OG_EDIT_MOVE_BLOCK UINT32_C(0x4f470033)   /* write, raw [from, to] */
#define GP100_OG_EDIT_NEW_PATCH UINT32_C(0x4f470034)    /* write, no payload: empty native chain (name/levels kept) */
#define GP100_OG_EDIT_SET_EXPRESSION UINT32_C(0x4f470040) /* write, raw [block id, parameter, heel f32, toe f32] or [0xff] = clear.
 * One more byte = which of the GP100_PATCH_EXPRESSION_LINKS links (from protocol 15); without it the first one, and [0xff] clears all */
#define GP100_OG_EDIT_SET_FIELDS UINT32_C(0x4f470041)   /* write, raw [name 12 bytes NUL padded, level u16 le, tempo u16 le] */
/* write, raw [heel f32 le, toe f32 le], 0 to 99 (protocol 15): the volume of this preset at both ends of the expression pedal, as in
 * Global > EXP Setting > VOL Range. Twice 99 = the pedal leaves the volume alone. Heard at once, wherever the pedal stands. */
#define GP100_OG_EDIT_SET_PEDAL_VOLUME UINT32_C(0x4f470042)
/* write, raw [allowed 0/1] (protocol 7): 0 = the pedal refuses to start USB audio streams (sound card off), 1 = allowed
 * (the default after power-up). Works with any preset. */
#define GP100_OG_EDIT_SET_USB_AUDIO UINT32_C(0x4f470050)
/* Protocol 8: [standalone, USB] changes RAM only. Protocol 9: [standalone, Auto USB, Full power]
 * persists all three. HELLO appends those three bytes, or zeros if unconfigured. */
#define GP100_OG_EDIT_SET_DSP_LIMIT UINT32_C(0x4f470051)
/* The two sets of output settings (protocol 11): 0 = the output jacks, 1 = headphones. One plays, both can be read and
 * changed. The value numbers are those of gp100_settings_get_output_values. Changes are heard at once and saved. */
/* read, raw [] = the set that plays, or [set]: [OK, set that plays, 1 = the phones' set exists, set, values f32 le] */
#define GP100_OG_EDIT_READ_OUTPUT UINT32_C(0x4f470052)
/* write, raw [set, value number, f32 le]: [OK, f32 le that was stored]: the value is limited to its range */
#define GP100_OG_EDIT_SET_OUTPUT UINT32_C(0x4f470053)
/* write, raw [set]: let this set play */
#define GP100_OG_EDIT_SELECT_OUTPUT UINT32_C(0x4f470054)
/* The settings of the Global menu that have no command of their own (protocol 13). They are numbered by
 * gp100_og_edit_setting_t; a new one goes to the end. Changes work at once and are saved, as on the pedal. */
/* read, no payload: [OK, count, values i16 le] */
#define GP100_OG_EDIT_READ_SETTINGS UINT32_C(0x4f470058)
/* write, raw [number, value i16 le]: [OK, i16 le that was stored]: the value is limited to its range */
#define GP100_OG_EDIT_SET_SETTING UINT32_C(0x4f470059)
/* write, raw [0 guitar, 1 computer] (protocol 15): what the computer plays runs through the effects in place of the guitar. 1 lasts
 * ten seconds (GP100_COMPUTER_INPUT_SECONDS) and must be sent again before they are over. Never stored. */
#define GP100_OG_EDIT_SET_INPUT UINT32_C(0x4f47005a)
/* The built-in expression pedal (protocol 15). Positions are those of its calibration, 0 to 255. */
/* read, no payload: [OK, position now, highest position since the last READ_PEDAL, heel, toe, where the toe switch acts], all u16 le */
#define GP100_OG_EDIT_READ_PEDAL UINT32_C(0x4f47005b)
/* write, raw [heel, toe, pressed hard], u16 le each: BAD_PARAMETER if gp100_expression_calibration_values_are_usable says no. The main
 * loop stores it after the reply; READ_PEDAL shows the result. */
#define GP100_OG_EDIT_SET_CALIBRATION UINT32_C(0x4f47005c)
/* The Looper (protocol 15), on whatever screen the pedal is. Its volumes and options are settings (SET_SETTING). */
/* read, no payload: [OK, state (gp100_looper_state_t), flags (1 a new take waits for the count-in or the drums, 2 the drums play, 4 the last
 * overdub can be taken back, or brought back when 8 is set too, 16 this firmware was built without the Looper), beat of the count-in or 0, beats of the count-in, then frames u32 le: length of the loop, position, room] */
#define GP100_OG_EDIT_READ_LOOPER UINT32_C(0x4f47005d)
/* write, raw [gp100_looper_button_t]: what the Looper screen's footswitches do, and 3 = undo or redo of the last overdub */
#define GP100_OG_EDIT_LOOPER_BUTTON UINT32_C(0x4f47005e)
#define GP100_OG_EDIT_SAVE UINT32_C(0x4f470060)         /* write, no payload: save current preset in place */
/* write, raw [slot, name 12 bytes NUL padded]: store a COPY of the edit buffer under that name in another slot; the edit
 * buffer, its name and its unsaved mark are left as they are (protocol 5) */
#define GP100_OG_EDIT_SAVE_AS UINT32_C(0x4f470061)
#define GP100_OG_EDIT_RECALL UINT32_C(0x4f470062)       /* write, raw [position]: load stored preset (also "discard") */

/* write, raw [from, to] (protocol 15): the preset at position `from` goes to `to`, those between move up by one, as in Global > Presets. Only
 * the order is written, in one piece, no preset. The main loop does it after the reply; STATUS and READ_NAMES show the result. */
#define GP100_OG_EDIT_MOVE_PRESET UINT32_C(0x4f470063)

/* NAM capture store (protocol 6). A capture file (a2f_blob.h) is sent in pieces into a staging buffer, then committed
 * into one of GP100_CAPTURE_SLOT_COUNT flash slots; slot numbers are 0-based here (the NAM block's Capture control
 * shows them as 1..n). Commit and delete are done by the main loop after the reply, so the
 * client reads CAPTURE_LIST to see the result. */
/* read, raw [slot]: [OK, slot, present, length u16 le, crc u32 le, name 24 bytes NUL padded] */
#define GP100_OG_EDIT_CAPTURE_LIST UINT32_C(0x4f470070)
/* write, raw [slot, length u16 le]: start a new transfer (forgets an unfinished one) */
#define GP100_OG_EDIT_CAPTURE_BEGIN UINT32_C(0x4f470071)
/* write, raw [offset u16 le, up to GP100_OG_EDIT_CAPTURE_PIECE bytes]: offset must not leave a gap */
#define GP100_OG_EDIT_CAPTURE_DATA UINT32_C(0x4f470072)
/* write, raw [slot]: check the whole file (header, length, checksum, shape) and store it in the slot */
#define GP100_OG_EDIT_CAPTURE_COMMIT UINT32_C(0x4f470073)
/* write, raw [slot]: erase the slot */
#define GP100_OG_EDIT_CAPTURE_DELETE UINT32_C(0x4f470074)
#define GP100_OG_EDIT_CAPTURE_PIECE 64u
/* write, raw [slot]: empty this user cabinet slot, as before the first upload (protocol 15). Done by the main loop too; Valeton's own
 * read command for user cabinets shows the result (metadata all 0xff). Uploads are Valeton's commands: vendor_sysex_cabinet.c */
#define GP100_OG_EDIT_CABINET_DELETE UINT32_C(0x4f470075)

/* User effect slots (protocol 10): effect-builder recipes (audio/effects/builder/fx_builder.h, blob "Format v1") in
 * GP100_FX_SLOT_COUNT flash slots (storage/fx_slot_store.h); slot numbers are 0-based, the effect shows as modulation
 * algorithm id 0x4f470100 + slot. Same style as the NAM capture store: staged transfer, commit and delete are done by
 * the main loop after the reply, so the client reads FXSLOT_LIST to see the result. */
/* read, raw [slot]: [OK, slot, state (0 empty, 1 ok, 2 needs newer firmware, 3 damaged), length u16 le, cost,
 * control count, name 13 bytes NUL padded, recipe engine version this firmware runs (GP100_FXB_ENGINE_VERSION)] */
#define GP100_OG_EDIT_FXSLOT_LIST UINT32_C(0x4f470078)
/* read, raw [slot, offset u16 le]: [OK, slot, state, length u16 le, up to GP100_OG_EDIT_FXSLOT_PIECE bytes of the blob] */
#define GP100_OG_EDIT_FXSLOT_READ UINT32_C(0x4f470079)
/* write, raw [slot, length u16 le]: start a new transfer (forgets an unfinished one) */
#define GP100_OG_EDIT_FXSLOT_BEGIN UINT32_C(0x4f47007a)
/* write, raw [offset u16 le, up to GP100_OG_EDIT_FXSLOT_PIECE bytes]: offset must not leave a gap */
#define GP100_OG_EDIT_FXSLOT_DATA UINT32_C(0x4f47007b)
/* write, raw [slot]: check the whole blob (gp100_fxb_parse) and store it in the slot. BAD_PARAMETER if it does not parse. */
#define GP100_OG_EDIT_FXSLOT_COMMIT UINT32_C(0x4f47007c)
/* write, raw [slot]: erase the slot */
#define GP100_OG_EDIT_FXSLOT_DELETE UINT32_C(0x4f47007d)
/* read, raw [slot]: [OK, count, positions...] the stored presets (0-based positions, at most 120) that use the slot's effect;
 * the app warns before it overwrites a slot that presets use. BAD_REQUEST when the application cannot tell. */
#define GP100_OG_EDIT_FXSLOT_USAGE UINT32_C(0x4f47007e)
#define GP100_OG_EDIT_FXSLOT_PIECE 64u
#define GP100_OG_EDIT_FXSLOT_USAGE_MAX 120u   /* what a reply of GP100_SYSEX_FACTORY_MAX_MESSAGE_BYTES holds */

/* The tuner (protocol 12): the computer opens the pedal's own tuner and shows what it hears. */
/* read, no payload: [OK, open, a note sounds, note, target note, target string, chosen string or 0xff = the nearest, tuning,
 * output mode, tuned strings (bits), reference Hz u16 le, cents from the note f32 le, cents from the target f32 le].
 * With the payload [1] (protocol 15) two more: capo, view.
 * With [2] (protocol 16) also: the strings of the last strum, or 0 = none is shown; which of them ring (bits); 7 times i16 le, how far
 * the string is off in tenths of a cent.
 * Notes: 0 = E0, 53 = A4. The rest is only meaningful while the tuner is open. */
#define GP100_OG_EDIT_READ_TUNER UINT32_C(0x4f470055)
/* write, raw [what (gp100_og_edit_tuner_value_t), value u16 le]. All but OPEN are REJECTED while the tuner is closed.
 * Tuning, output mode and reference are settings and saved, as on the pedal. */
#define GP100_OG_EDIT_SET_TUNER UINT32_C(0x4f470056)
/* read, raw [tuning]: [OK, tuning, number of tunings, strings (0 = chromatic), their notes 7 bytes, name 12 bytes NUL padded].
 * From protocol 15 the last two are the player's own */
#define GP100_OG_EDIT_READ_TUNING UINT32_C(0x4f470057)
#define GP100_OG_EDIT_TUNER_NEAREST 0xffu

typedef enum gp100_og_edit_tuner_value {
    GP100_OG_EDIT_TUNER_OPEN = 0,    /* 1 opens the tuner, 0 goes back to Play */
    GP100_OG_EDIT_TUNER_TUNING = 1,
    GP100_OG_EDIT_TUNER_OUTPUT = 2,  /* gp100_tuner_output_mode_t */
    GP100_OG_EDIT_TUNER_REFERENCE = 3,
    GP100_OG_EDIT_TUNER_STRING = 4,  /* 0 = the lowest, GP100_OG_EDIT_TUNER_NEAREST = follow the played string */
    /* From protocol 15: */
    GP100_OG_EDIT_TUNER_CAPO = 5,    /* frets, 0 to 12 */
    GP100_OG_EDIT_TUNER_VIEW = 6,    /* gp100_tuner_view_t: what the pedal's screen shows */
    GP100_OG_EDIT_TUNER_OWN_NOTE = 7,    /* string << 8 | note, of the chosen tuning, which must be one of the player's own */
    GP100_OG_EDIT_TUNER_OWN_STRINGS = 8  /* its number of strings, 4 to 7 */
} gp100_og_edit_tuner_value_t;

typedef enum gp100_og_edit_setting {
    GP100_OG_EDIT_SETTING_USB_RECORD_LEFT = 0,  /* 0 dry, 1 effect */
    GP100_OG_EDIT_SETTING_USB_RECORD_RIGHT,
    GP100_OG_EDIT_SETTING_USB_RECORD_LEVEL,     /* dB */
    GP100_OG_EDIT_SETTING_USB_MONITOR_LEVEL,    /* dB: the computer's sound in the pedal's outputs */
    GP100_OG_EDIT_SETTING_INPUT_LEVEL,          /* dB */
    GP100_OG_EDIT_SETTING_FOOTSWITCH_MODE,      /* 0 patch, 1 stomp, 2 momentary (protocol 16) */
    GP100_OG_EDIT_SETTING_TAP_PRE,
    GP100_OG_EDIT_SETTING_TAP_MODULATION,
    GP100_OG_EDIT_SETTING_TAP_DELAY,
    GP100_OG_EDIT_SETTING_TEMPO_SOURCE,         /* 0 every patch its own, 1 one for all */
    GP100_OG_EDIT_SETTING_GLOBAL_BPM,
    GP100_OG_EDIT_SETTING_LIMITER,
    GP100_OG_EDIT_SETTING_LIMITER_THRESHOLD,
    GP100_OG_EDIT_SETTING_LIMITER_CEILING,
    GP100_OG_EDIT_SETTING_LIMITER_RELEASE,
    GP100_OG_EDIT_SETTING_QUICK_REMOVE,
    GP100_OG_EDIT_SETTING_NO_UNSAVED_WARNING,
    GP100_OG_EDIT_SETTING_COUNT_IN,             /* protocol 15 from here: 0 off, 1 one bar */
    GP100_OG_EDIT_SETTING_AFTER_REC,            /* 0 play, 1 overdub */
    GP100_OG_EDIT_SETTING_LOOP_SYNC,            /* 0 off, 1..3 = 1/4, 1/8, 1/16 */
    GP100_OG_EDIT_SETTING_CLICK_FIRST,          /* count-in sounds, 1..13 (protocol 15) */
    GP100_OG_EDIT_SETTING_CLICK_OTHER,
    GP100_OG_EDIT_SETTING_CLICK_VOLUME,         /* percent, 25..200 */
    GP100_OG_EDIT_SETTING_LOOPER_RECORD_LEVEL,  /* 0 to 99 */
    GP100_OG_EDIT_SETTING_LOOPER_PLAY_LEVEL,    /* 0 to 99 */
    GP100_OG_EDIT_SETTING_LOOPER_POSITION,      /* gp100_looper_position_t: 0 after, 1 before the effects. A change clears the loop. */
    GP100_OG_EDIT_SETTING_LOOPER_DRUMS_OUT,     /* 1 = the drums do not play with the loop */
    GP100_OG_EDIT_SETTING_LOOPER_DRUM_BAR,      /* 0 and 1 show, 2 hide */
    GP100_OG_EDIT_SETTING_DRUM_FROM_PRESET,     /* 1 = the drums have the preset's tempo */
    GP100_OG_EDIT_SETTING_COUNT
} gp100_og_edit_setting_t;

#define GP100_OG_EDIT_CHUNK_BYTES 96u
#define GP100_OG_EDIT_CHUNK_COUNT \
    ((GP100_PRESET_RECORD_SIZE + GP100_OG_EDIT_CHUNK_BYTES - 1u) / GP100_OG_EDIT_CHUNK_BYTES)
#define GP100_OG_EDIT_NAMES_MAX 8u
#define GP100_OG_EDIT_NAME_BYTES GP100_PRESET_NAME_SIZE

typedef enum gp100_og_edit_status {
    GP100_OG_EDIT_OK = 0,
    GP100_OG_EDIT_BAD_REQUEST = 1,
    GP100_OG_EDIT_NOT_NATIVE = 2,
    GP100_OG_EDIT_BAD_BLOCK = 3,
    GP100_OG_EDIT_BAD_PARAMETER = 4,
    GP100_OG_EDIT_CPU_LIMIT = 5,
    GP100_OG_EDIT_MEMORY_LIMIT = 6,
    GP100_OG_EDIT_FULL = 7,
    GP100_OG_EDIT_REJECTED = 8
} gp100_og_edit_status_t;

typedef enum gp100_og_edit_result {
    GP100_OG_EDIT_UNHANDLED = 0,
    GP100_OG_EDIT_RESPONSE = 2
} gp100_og_edit_result_t;

typedef struct gp100_og_edit_effect {
    uint8_t saved_limits[GP100_SETTINGS_DSP_BYTES]; /* zero if unchanged */
    bool outputs_changed;                           /* take over `settings` (output sets and SET_SETTING) */
    gp100_settings_record_t settings;
    bool preset_changed;
    bool pedal_volume_changed;   /* edit buffer was modified: rebuild audio */
    bool save_requested;
    bool save_as_requested;
    uint16_t save_as_position;
    char save_as_name[GP100_OG_EDIT_NAME_BYTES + 1u];
    bool recall_requested;
    uint16_t recall_position;
} gp100_og_edit_effect_t;

bool gp100_og_edit_is_address(uint32_t address);

/* READ_TUNER and READ_TUNING. */
gp100_og_edit_result_t gp100_og_edit_read_tuner(
    const gp100_sysex_view_t *request,
    const gp100_tuner_model_t *tuner,
    bool open,
    uint8_t *response,
    size_t capacity,
    size_t *length);

/* Takes a SET_TUNER request apart; false if it is not well formed. */
bool gp100_og_edit_decode_tuner(const gp100_sysex_view_t *request, gp100_og_edit_tuner_value_t *what, uint16_t *value);

/* What the capture commands left for the main loop to do (flash writes cannot happen inside the SysEx handler).
 * Returns true once per job; for a store job data points at the staged file (valid until the next BEGIN). */
typedef struct gp100_og_edit_capture_job {
    uint8_t slot;
    bool erase;
    const uint8_t *data;
    size_t size;
} gp100_og_edit_capture_job_t;
bool gp100_og_edit_take_capture_job(gp100_og_edit_capture_job_t *job);
/* The same for CABINET_DELETE: true once per request, with the user slot. */
bool gp100_og_edit_take_cabinet_delete(uint8_t *slot);

/* The same for SET_CALIBRATION and MOVE_PRESET. */
bool gp100_og_edit_take_calibration(gp100_expression_calibration_values_t *values);
bool gp100_og_edit_take_preset_move(uint8_t *from, uint8_t *to);

/* The five numbers of READ_PEDAL; set by the application. */
typedef void (*gp100_og_edit_pedal_reader_t)(uint16_t values[5]);
void gp100_og_edit_set_pedal_reader(gp100_og_edit_pedal_reader_t reader);

/* READ_LOOPER. */
gp100_og_edit_result_t gp100_og_edit_read_looper(
    const gp100_sysex_view_t *request,
    const gp100_looper_engine_t *looper,
    bool available, bool drums_play,
    uint8_t *response,
    size_t capacity,
    size_t *length);

/* Which stored presets use user effect slot `slot`: fills positions (at most capacity), returns the count; set by the application. */
typedef size_t (*gp100_og_edit_fx_usage_reader_t)(uint8_t slot, uint16_t *positions, size_t capacity);
void gp100_og_edit_set_fx_usage_reader(gp100_og_edit_fx_usage_reader_t reader);

/* The same for the user effect slots: data points at a whole slot (GP100_FX_SLOT_BYTES, the unused part 0xff). */
bool gp100_og_edit_take_fx_slot_job(gp100_og_edit_capture_job_t *job);

/* Reports a stored capture (NULL data = empty slot); set by the application. */
typedef const uint8_t *(*gp100_og_edit_capture_reader_t)(uint8_t slot, size_t *size);
void gp100_og_edit_set_capture_reader(gp100_og_edit_capture_reader_t reader);

/* Fills out (at most capacity bytes) with the firmware's load/health numbers, returns the length written;
 * reset_peaks restarts the peak values after reading them. */
typedef size_t (*gp100_og_edit_diagnostics_reader_t)(uint8_t *out, size_t capacity, bool reset_peaks);
void gp100_og_edit_set_diagnostics_reader(gp100_og_edit_diagnostics_reader_t reader);

/* Called with true/false when the PC app allows or refuses USB audio streams (SET_USB_AUDIO); set by the application. */
typedef void (*gp100_og_edit_usb_audio_handler_t)(bool allowed);
void gp100_og_edit_set_usb_audio_handler(gp100_og_edit_usb_audio_handler_t handler);
/* The same for SET_INPUT: true = the computer plays instead of the guitar. */
void gp100_og_edit_set_input_handler(gp100_og_edit_usb_audio_handler_t handler);

/* Handles every command that needs only the edit buffer. `preset` is edited
 * in place (pass a copy); `effect` tells the caller what else to do. */
gp100_og_edit_result_t gp100_og_edit_handle(
    const gp100_sysex_view_t *request,
    gp100_preset_record_t *preset,
    const gp100_settings_record_t *settings,
    uint16_t current_position,
    bool preset_modified,
    gp100_og_edit_effect_t *effect,
    uint8_t *response,
    size_t response_capacity,
    size_t *response_length);

/* names: count entries of GP100_OG_EDIT_NAME_BYTES each (NUL padded). */
bool gp100_og_edit_build_names(
    uint32_t address,
    uint8_t start,
    uint8_t count,
    const char names[][GP100_OG_EDIT_NAME_BYTES],
    uint8_t *response,
    size_t response_capacity,
    size_t *response_length);

/* Reply with only a status byte (used when the caller rejects a command). */
bool gp100_og_edit_build_status(
    uint32_t address,
    gp100_og_edit_status_t status,
    uint8_t *response,
    size_t response_capacity,
    size_t *response_length);

#ifdef __cplusplus
}
#endif

#endif
