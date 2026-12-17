#ifndef GP100_TUNER_MODEL_H
#define GP100_TUNER_MODEL_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define GP100_TUNER_REFERENCE_MIN_HZ 435u
#define GP100_TUNER_REFERENCE_MAX_HZ 445u
#define GP100_TUNER_REFERENCE_DEFAULT_HZ 440u
#define GP100_TUNER_NOTE_COUNT 93u
#define GP100_TUNER_SIGNAL_WINDOW_MS 150u
/* Bass 5 B0 at A=435 Hz can produce just four edges in 150 ms. */
#define GP100_TUNER_SIGNAL_MINIMUM_EDGES 4u
#define GP100_TUNER_HISTORY_LENGTH 64u
#define GP100_TUNER_STABLE_VOTES 12u
#define GP100_TUNER_FACTORY_PERIOD_CLOCK_HZ 48000000u
#define GP100_TUNER_FACTORY_INTERVAL_COUNT 12u
#define GP100_TUNER_HALF_CENTS_PER_NOTE 200
#define GP100_TUNER_TUNING_COUNT 12u
#define GP100_TUNER_TUNING_CHROMATIC 0u
#define GP100_TUNER_MAX_STRINGS 7u
/* Readings (about one per millisecond) within GP100_TUNER_IN_TUNE_CENTS before a string counts as tuned. */
#define GP100_TUNER_TUNED_READINGS 500u
#define GP100_TUNER_IN_TUNE_CENTS 3.0f

typedef enum gp100_tuner_output_mode {
    GP100_TUNER_OUTPUT_MUTE = 0,
    GP100_TUNER_OUTPUT_THRU = 1,
    GP100_TUNER_OUTPUT_BYPASS = 2
} gp100_tuner_output_mode_t;

typedef enum gp100_tuner_audio_source {
    GP100_TUNER_AUDIO_DRY,
    GP100_TUNER_AUDIO_EFFECTS,
    GP100_TUNER_AUDIO_SILENCE
} gp100_tuner_audio_source_t;

typedef struct gp100_tuner_reading {
    bool valid;
    uint8_t current_note_index;
    uint8_t stable_note_index;
    char note_letter;
    bool sharp;
    uint8_t octave;
    float cents; /* Signed musical cents. */
    int8_t needle_step;
    /* Pitch in cents above E0 (shown note * 100 + cents). */
    float pitch_cents;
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

typedef enum gp100_tuner_reduction_path {
    GP100_TUNER_REDUCTION_NONE = 0,
    GP100_TUNER_REDUCTION_SINGLE_INTERVAL,
    GP100_TUNER_REDUCTION_TWO_INTERVAL,
    GP100_TUNER_REDUCTION_DISPLACED_TWO_INTERVAL,
    GP100_TUNER_REDUCTION_THREE_INTERVAL_TWO_GROUP,
    GP100_TUNER_REDUCTION_THREE_INTERVAL,
    GP100_TUNER_REDUCTION_FOUR_INTERVAL_TWO_GROUP,
    GP100_TUNER_REDUCTION_FOUR_INTERVAL
} gp100_tuner_reduction_path_t;

typedef struct gp100_tuner_period_result {
    uint32_t normalized_period;
    gp100_tuner_reduction_path_t path;
} gp100_tuner_period_result_t;

typedef struct gp100_tuner_model {
    uint16_t reference_hz;
    gp100_tuner_output_mode_t output_mode;
    uint8_t note_history[GP100_TUNER_HISTORY_LENGTH];
    /* Absolute pitch per reading: note index * 200 + signed half-cents. */
    int16_t pitch_half_cents_history[GP100_TUNER_HISTORY_LENGTH];
    size_t history_position;
    size_t history_count;
    uint8_t stable_note_index;
    /* Live capture tracker. A service tick alone is not a new pitch observation. */
    uint32_t capture_sequence;
    uint32_t tracked_period;
    uint32_t tracked_ms;
    uint32_t candidate_period;
    uint32_t candidate_start_ms;
    uint32_t candidate_last_ms;
    uint8_t candidate_count;
    float needle_cents;
    bool needle_initialized;
    gp100_tuner_reading_t reading;
    /* Tuning and string choice (the tuning is saved; the rest resets when the tuner opens). */
    uint8_t tuning;
    bool string_manual;
    uint8_t manual_string;
    uint8_t tuned_mask;
    uint16_t in_tune_readings;
    /* Tuner EDIT menu. */
    bool menu_open;
    uint8_t menu_row;
} gp100_tuner_model_t;

void gp100_tuner_reset(gp100_tuner_model_t *model);

/* The tuning table; NULL past GP100_TUNER_TUNING_COUNT. */
const gp100_tuner_tuning_t *gp100_tuner_tuning(uint8_t index);

/* Choose a tuning: back to the nearest string, no strings marked tuned, no reading until the next note. */
bool gp100_tuner_set_tuning(gp100_tuner_model_t *model, uint8_t index);

/* Footswitch string choice: step to the next lower (-1) or higher (+1) string, wrapping.
 * Switches to manual. False for Chromatic. */
bool gp100_tuner_step_string(gp100_tuner_model_t *model, int direction);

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

/*
 * Convert one detector result into the product's note/cents display model.
 * Returns false for a null model, NaN, or a frequency outside E0..C8.
 */
bool gp100_tuner_update_frequency(
    gp100_tuner_model_t *model,
    float frequency_hz,
    gp100_tuner_reading_t *reading);

/* Convert the factory reducer's normalized 48 MHz period to hertz. */
float gp100_tuner_frequency_from_factory_period(
    uint32_t normalized_period);

/* Select a factory note and update its 64-sample display history. */
bool gp100_tuner_update_factory_period(
    gp100_tuner_model_t *model,
    uint32_t normalized_period,
    gp100_tuner_reading_t *reading);

/* Reproduce the factory's twelve-interval grouping and rejection cascade. */
bool gp100_tuner_reduce_factory_intervals(
    const uint32_t intervals[GP100_TUNER_FACTORY_INTERVAL_COUNT],
    gp100_tuner_period_result_t *result);

/* Reduce a factory capture window and feed it into the portable display model. */
bool gp100_tuner_update_factory_intervals(
    gp100_tuner_model_t *model,
    const uint32_t intervals[GP100_TUNER_FACTORY_INTERVAL_COUNT],
    gp100_tuner_reading_t *reading);

/* Service the live tuner once per tick. NULL means no usable window. A repeated
 * edge sequence can expire a stale reading but cannot confirm a new pitch. */
bool gp100_tuner_track_capture(gp100_tuner_model_t *model, const uint32_t *intervals,
                               uint32_t sequence, uint32_t now_ms);

/* Reference-frequency table entry: index 0 is E0, 53 is A4, 92 is C8. */
float gp100_tuner_note_frequency(
    uint16_t reference_hz,
    uint8_t note_index);

#ifdef __cplusplus
}
#endif

#endif
