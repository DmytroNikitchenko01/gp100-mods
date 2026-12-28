#ifndef GP100_TUNER_MODEL_H
#define GP100_TUNER_MODEL_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "strum_pitch.h"
#include "tuner_pitch.h"

#ifdef __cplusplus
extern "C" {
#endif

#define GP100_TUNER_REFERENCE_MIN_HZ 435u
#define GP100_TUNER_REFERENCE_MAX_HZ 445u
#define GP100_TUNER_REFERENCE_DEFAULT_HZ 440u
#define GP100_TUNER_NOTE_COUNT 93u
/* A reading stays this long without a new one. */
#define GP100_TUNER_HOLD_MS 300u
/* The player's own tunings are the last ones; until they are set they are Standard. */
#define GP100_TUNER_OWN_COUNT 2u
#define GP100_TUNER_OWN_FIRST 12u
#define GP100_TUNER_TUNING_COUNT (GP100_TUNER_OWN_FIRST + GP100_TUNER_OWN_COUNT)
#define GP100_TUNER_OWN_MIN_STRINGS 4u
#define GP100_TUNER_OWN_LOWEST 7u            /* B0 and E5: nothing a string is tuned to lies outside, also not with a capo */
#define GP100_TUNER_OWN_HIGHEST 60u
#define GP100_TUNER_CAPO_MAX 12u
#define GP100_TUNER_TUNING_CHROMATIC 0u
#define GP100_TUNER_MAX_STRINGS 7u
/* A string counts as tuned after this long within GP100_TUNER_IN_TUNE_CENTS. */
#define GP100_TUNER_TUNED_MS 500u
#define GP100_TUNER_IN_TUNE_CENTS 3.0f

typedef enum gp100_tuner_output_mode {
    GP100_TUNER_OUTPUT_MUTE = 0,
    GP100_TUNER_OUTPUT_THRU = 1,
    GP100_TUNER_OUTPUT_BYPASS = 2
} gp100_tuner_output_mode_t;

typedef enum gp100_tuner_view {
    GP100_TUNER_VIEW_NEEDLE = 0,
    GP100_TUNER_VIEW_STROBE = 1,    /* bars that stand still when the string is in tune */
    GP100_TUNER_VIEW_STRUM = 2,     /* a mark for every string, always: nothing here tells one string from a strum (TODO T20) */
    GP100_TUNER_VIEW_COUNT
} gp100_tuner_view_t;

/* The bars of the strobe move by this many widths of a bar pair per second and cent, and four times as fast in the fine row. */
#define GP100_TUNER_STROBE_SPEED 0.5f
#define GP100_TUNER_STROBE_FINE 4u
#define GP100_TUNER_STROBE_FASTEST 7.0f      /* faster ones would seem to stand still or turn round on a screen */

typedef enum gp100_tuner_audio_source {
    GP100_TUNER_AUDIO_DRY,
    GP100_TUNER_AUDIO_EFFECTS,
    GP100_TUNER_AUDIO_SILENCE
} gp100_tuner_audio_source_t;

typedef struct gp100_tuner_reading {
    bool valid;
    uint8_t stable_note_index;  /* the shown note; 0 = E0, 53 = A4 */
    float cents;                /* from the shown note */
    float pitch_cents;          /* above E0 */
    /* What the screen tunes towards: the shown note (Chromatic) or a string of the tuning. */
    uint8_t target_note_index;
    uint8_t target_string;
    float target_cents;
} gp100_tuner_reading_t;

/* A tuning: strings from the lowest up, as note indexes (0 = E0, 24 = E2). */
typedef struct gp100_tuner_tuning {
    const char *name;
    uint8_t string_count; /* 0 = Chromatic */
    uint8_t notes[GP100_TUNER_MAX_STRINGS];
} gp100_tuner_tuning_t;

typedef struct gp100_tuner_model {
    uint16_t reference_hz;
    gp100_tuner_output_mode_t output_mode;
    /* The pitch on the screen: when it last got an answer, and how many it averages. */
    uint32_t tracked_ms;
    uint16_t tracked_count;
    /* Another pitch than the shown one, until it has proved to be a new note. */
    float candidate_cents;
    uint32_t candidate_start_ms;
    uint32_t candidate_last_ms;
    uint8_t candidate_count;
    bool attacked;
    uint32_t attack_ms;
    gp100_tuner_reading_t reading;
    /* Tuning and string choice (the tuning is saved; the rest resets when the tuner opens). */
    uint8_t tuning;
    bool string_manual;
    uint8_t manual_string;
    uint8_t tuned_mask;
    uint16_t in_tune_ms;
    uint8_t capo;               /* frets; the strings of a tuning sound that much higher */
    uint8_t view;               /* gp100_tuner_view_t */
    float strobe;               /* 0..1: how far the bars have moved, to the right when too high */
    bool strum_shown;           /* `strum` has the last look; without one the marks are dashes */
    gp100_strum_result_t strum;
    /* Tuner EDIT menu. */
    bool menu_open;
    uint8_t menu_row;
} gp100_tuner_model_t;

void gp100_tuner_reset(gp100_tuner_model_t *model);

/* The tuning table; NULL past GP100_TUNER_TUNING_COUNT. */
const gp100_tuner_tuning_t *gp100_tuner_tuning(uint8_t index);

/* Choose a tuning: back to the nearest string, no strings marked tuned, no reading until the next note. */
bool gp100_tuner_set_tuning(gp100_tuner_model_t *model, uint8_t index);

/* The note a string of the chosen tuning is tuned to, with the capo. */
uint8_t gp100_tuner_string_note(const gp100_tuner_model_t *model, uint8_t string);

bool gp100_tuner_set_capo(gp100_tuner_model_t *model, uint8_t frets);

bool gp100_tuner_set_view(gp100_tuner_model_t *model, uint8_t view);

/* One of the player's own tunings (0 to GP100_TUNER_OWN_COUNT - 1), strings from the lowest up. 0 strings = Standard again. False,
 * and nothing changed, for another number of strings than 4 to 7 or a note that is out of range. */
bool gp100_tuner_set_own(uint8_t own, uint8_t string_count, const uint8_t *notes);

/* Change one note, or the number of strings (new ones: a fourth above the last), of the chosen tuning if it is one's own. */
bool gp100_tuner_set_own_note(gp100_tuner_model_t *model, uint8_t string, uint8_t note);
bool gp100_tuner_set_own_strings(gp100_tuner_model_t *model, uint8_t string_count);

/* Footswitch string choice: step to the next lower (-1) or higher (+1) string, wrapping.
 * Switches to manual. False for Chromatic. */
bool gp100_tuner_step_string(gp100_tuner_model_t *model, int direction);

/* Choose a string of the tuning by its number (0 = the lowest). Switches to manual. False if there is no such string. */
bool gp100_tuner_set_string(gp100_tuner_model_t *model, uint8_t string);

/* Back to the nearest string (manual off) or manual on the current target. */
void gp100_tuner_set_string_manual(gp100_tuner_model_t *model, bool manual);

/* Note name with '#', e.g. "D#"; buffer of at least 3 bytes. */
void gp100_tuner_note_name(uint8_t note_index, char name[3]);

/* Forget the readings (signal gone): the screen shows "Play a string" until the next note. */
void gp100_tuner_clear_history(gp100_tuner_model_t *model);

bool gp100_tuner_set_reference(
    gp100_tuner_model_t *model,
    uint16_t reference_hz);

bool gp100_tuner_set_output_mode(
    gp100_tuner_model_t *model,
    gp100_tuner_output_mode_t mode);

gp100_tuner_audio_source_t gp100_tuner_audio_source(
    gp100_tuner_output_mode_t mode);

/* Take one look of the detector (tuner_pitch.h) at now_ms; hz counts for GP100_TUNER_PITCH_FOUND only. A first note
 * shows after two answers that agree. A pitch far from the shown one is a new note after two answers if a string was
 * just struck, otherwise when it lasts (longer for an overtone of the shown note: a string that rings out). */
bool gp100_tuner_track(gp100_tuner_model_t *model, gp100_tuner_pitch_result_t result, float hz, bool attack,
                       uint32_t now_ms);

/* The view shows whole strums and the tuning has strings. */
bool gp100_tuner_wants_strum(const gp100_tuner_model_t *model);

/* What the strings of the tuning should sound, from the lowest up; how many there are. */
uint8_t gp100_tuner_string_hz(const gp100_tuner_model_t *model, float hz[GP100_TUNER_MAX_STRINGS]);

/* A look at a pick is finished (strum_pitch.h). */
void gp100_tuner_show_strum(gp100_tuner_model_t *model, const gp100_strum_result_t *result);

/* 0 is E0, 53 is A4, 92 is C8. */
float gp100_tuner_note_frequency(
    uint16_t reference_hz,
    uint8_t note_index);

#ifdef __cplusplus
}
#endif

#endif
