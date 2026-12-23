#include "tuner/tuner_model.h"

#include <math.h>
#include <stdio.h>

#define CHECK(condition) \
    do { if (!(condition)) { fprintf(stderr, "line %d: %s\n", __LINE__, #condition); return 1; } } while (0)
#define LOOK_MS 12u                             /* the detector answers about every 12 ms */

static uint32_t now;

static float cents_from_a4(float cents)
{
    return 440.0f * exp2f(cents / 1200.0f);
}

/* The detector hears `hz` for `looks` looks. */
static bool play(gp100_tuner_model_t *model, float hz, unsigned looks)
{
    bool shown = false;

    while (looks-- > 0u) {
        now += LOOK_MS;
        shown = gp100_tuner_track(model, GP100_TUNER_PITCH_FOUND, hz, false, now);
    }
    return shown;
}

static void attack(gp100_tuner_model_t *model)
{
    (void)gp100_tuner_track(model, GP100_TUNER_PITCH_UNCLEAR, 0.0f, true, now);
}

static void hear_nothing(gp100_tuner_model_t *model, uint32_t milliseconds)
{
    for (const uint32_t end = now + milliseconds; now < end; now += 6u) {
        (void)gp100_tuner_track(model, GP100_TUNER_PITCH_SILENCE, 0.0f, false, now);
    }
}

static int test_controls(void)
{
    gp100_tuner_model_t model;

    gp100_tuner_reset(&model);
    CHECK(model.reference_hz == 440u && model.output_mode == GP100_TUNER_OUTPUT_MUTE);
    CHECK(gp100_tuner_audio_source(model.output_mode) == GP100_TUNER_AUDIO_SILENCE);
    CHECK(gp100_tuner_set_output_mode(&model, GP100_TUNER_OUTPUT_THRU));
    CHECK(gp100_tuner_audio_source(model.output_mode) == GP100_TUNER_AUDIO_EFFECTS);
    CHECK(gp100_tuner_set_output_mode(&model, GP100_TUNER_OUTPUT_BYPASS));
    CHECK(gp100_tuner_audio_source(model.output_mode) == GP100_TUNER_AUDIO_DRY);
    CHECK(!gp100_tuner_set_output_mode(&model, (gp100_tuner_output_mode_t)3));
    CHECK(!gp100_tuner_set_output_mode(&model, (gp100_tuner_output_mode_t)-1));
    CHECK(!gp100_tuner_set_reference(&model, 434u) && !gp100_tuner_set_reference(&model, 446u));
    CHECK(gp100_tuner_set_reference(&model, 435u) && gp100_tuner_set_reference(&model, 445u));
    return 0;
}

static int test_notes(void)
{
    static const char *const names[12] = {"E", "F", "F#", "G", "G#", "A", "A#", "B", "C", "C#", "D", "D#"};
    gp100_tuner_model_t model;

    CHECK(gp100_tuner_note_frequency(440u, 53u) == 440.0f);
    CHECK(fabsf(gp100_tuner_note_frequency(440u, 44u) - 261.6256f) < 0.002f);
    CHECK(gp100_tuner_note_frequency(434u, 53u) == 0.0f && gp100_tuner_note_frequency(440u, 93u) == 0.0f);
    for (uint8_t note = 0u; note < GP100_TUNER_NOTE_COUNT; ++note) {
        char name[3];

        gp100_tuner_reset(&model);
        CHECK(gp100_tuner_set_reference(&model, 442u));
        CHECK(play(&model, gp100_tuner_note_frequency(442u, note), 2u) && model.reading.valid);
        CHECK(model.reading.stable_note_index == note && model.reading.target_note_index == note);
        CHECK(fabsf(model.reading.cents) < 0.02f);
        gp100_tuner_note_name(note, name);
        CHECK(name[0] == names[note % 12u][0] && name[1] == names[note % 12u][1]);
    }
    gp100_tuner_reset(&model);
    CHECK(!play(&model, 0.0f, 5u) && !play(&model, 10.0f, 5u) && !play(&model, 5000.0f, 5u) && !play(&model, NAN, 5u));
    CHECK(!model.reading.valid);
    return 0;
}

/* The first note shows at the second answer; one stray answer never shows. */
static int test_first_answer(void)
{
    gp100_tuner_model_t model;

    gp100_tuner_reset(&model);
    CHECK(!play(&model, 220.0f, 1u) && !model.reading.valid);
    CHECK(!play(&model, 110.0f, 1u) && !model.reading.valid);
    CHECK(play(&model, 110.2f, 1u) && model.reading.valid && model.reading.stable_note_index == 29u);
    CHECK(!play(&model, 220.0f, 1u) && model.reading.stable_note_index == 29u);
    CHECK(play(&model, 110.0f, 1u));
    /* Silence: the reading stays for a moment, then the screen asks for a string. */
    hear_nothing(&model, GP100_TUNER_HOLD_MS - 20u);
    CHECK(model.reading.valid);
    hear_nothing(&model, 40u);
    CHECK(!model.reading.valid);
    return 0;
}

static int test_cents(void)
{
    gp100_tuner_model_t model;
    float before;

    gp100_tuner_reset(&model);
    play(&model, cents_from_a4(-19.7f), 30u);
    CHECK(fabsf(model.reading.cents + 19.7f) < 0.02f && fabsf(model.reading.target_cents + 19.7f) < 0.02f);
    /* A turn of the peg shows almost at once ... */
    play(&model, cents_from_a4(-5.0f), 8u);
    CHECK(fabsf(model.reading.cents + 5.0f) < 1.5f);
    /* ... a tremble of half a cent hardly moves the needle. */
    play(&model, cents_from_a4(-5.0f), 60u);
    before = model.reading.cents;
    play(&model, cents_from_a4(-4.5f), 1u);
    CHECK(fabsf(model.reading.cents - before) < 0.1f);
    /* The shown note changes past the middle between two notes, and does not flicker there. */
    play(&model, cents_from_a4(53.0f), 40u);
    CHECK(model.reading.stable_note_index == 53u && fabsf(model.reading.cents - 53.0f) < 0.1f);
    play(&model, cents_from_a4(58.0f), 40u);
    CHECK(model.reading.stable_note_index == 54u && fabsf(model.reading.cents + 42.0f) < 0.1f);
    play(&model, cents_from_a4(47.0f), 40u);
    CHECK(model.reading.stable_note_index == 54u && fabsf(model.reading.cents + 53.0f) < 0.1f);
    return 0;
}

/* Another string: at once after an attack, after a moment without one; an overtone that outlasts its note later. */
static int test_new_note(void)
{
    gp100_tuner_model_t model;

    gp100_tuner_reset(&model);
    play(&model, 110.0f, 50u);
    attack(&model);
    CHECK(model.reading.valid && model.reading.stable_note_index == 29u);
    CHECK(play(&model, 146.83f, 2u) && model.reading.stable_note_index == 34u);
    CHECK(fabsf(model.reading.cents) < 0.1f);

    CHECK(!play(&model, 110.0f, 2u) && model.reading.stable_note_index == 34u);
    CHECK(play(&model, 110.0f, 4u) && model.reading.stable_note_index == 29u);

    CHECK(!play(&model, 220.0f, 10u) && model.reading.stable_note_index == 29u);
    CHECK(play(&model, 110.0f, 1u));
    CHECK(play(&model, 220.0f, 20u) && model.reading.stable_note_index == 41u);
    attack(&model);
    CHECK(play(&model, 110.0f, 2u) && model.reading.stable_note_index == 29u);
    return 0;
}

/* Drop D: E2 on the low string is 200 cents above D2; a string held in tune gets its mark. */
static int test_tuning_targets(void)
{
    gp100_tuner_model_t model;
    unsigned looks = 0u;

    gp100_tuner_reset(&model);
    CHECK(gp100_tuner_set_tuning(&model, 3u) && !gp100_tuner_set_tuning(&model, GP100_TUNER_TUNING_COUNT));
    CHECK(gp100_tuner_tuning(3u)->string_count == 6u && gp100_tuner_tuning(GP100_TUNER_TUNING_COUNT) == NULL);
    play(&model, 82.407f, 60u);
    CHECK(model.reading.target_string == 0u && model.reading.target_note_index == 22u);
    CHECK(fabsf(model.reading.target_cents - 200.0f) < 0.1f && model.tuned_mask == 0u);
    attack(&model);
    while (model.tuned_mask == 0u && ++looks < 100u) {
        play(&model, 110.0f, 1u);
    }
    CHECK(model.tuned_mask == 2u && looks * LOOK_MS >= GP100_TUNER_TUNED_MS && looks * LOOK_MS < GP100_TUNER_TUNED_MS + 50u);
    CHECK(model.reading.target_string == 1u);

    /* The footswitches choose a string; it stays the target whatever is played. */
    CHECK(gp100_tuner_step_string(&model, 1) && model.string_manual && model.reading.target_string == 2u);
    CHECK(fabsf(model.reading.target_cents + 500.0f) < 0.1f);
    CHECK(gp100_tuner_step_string(&model, -1) && gp100_tuner_step_string(&model, -1) &&
          gp100_tuner_step_string(&model, -1) && model.reading.target_string == 5u);
    gp100_tuner_set_string_manual(&model, false);
    CHECK(play(&model, 110.0f, 1u) && model.reading.target_string == 1u);
    CHECK(gp100_tuner_set_tuning(&model, GP100_TUNER_TUNING_CHROMATIC) && !gp100_tuner_step_string(&model, 1));

    /* Bass 5: the lowest string at the lowest reference. */
    CHECK(gp100_tuner_set_tuning(&model, 11u) && gp100_tuner_set_reference(&model, 435u));
    play(&model, gp100_tuner_note_frequency(435u, 7u), 3u);
    CHECK(model.reading.target_note_index == 7u && fabsf(model.reading.target_cents) < 0.1f);
    return 0;
}

/* Out of tune, a dropout and another reference start the half second anew. */
static int test_in_tune_time(void)
{
    gp100_tuner_model_t model;

    gp100_tuner_reset(&model);
    gp100_tuner_set_tuning(&model, 1u);
    play(&model, 110.0f, 35u);
    CHECK(model.tuned_mask == 0u && model.in_tune_ms > 300u);
    play(&model, 110.0f * exp2f(8.0f / 1200.0f), 20u);
    CHECK(model.in_tune_ms == 0u && model.tuned_mask == 0u);
    play(&model, 110.0f, 35u);
    CHECK(model.tuned_mask == 0u);
    now += 200u;
    play(&model, 110.0f, 1u);
    CHECK(model.tuned_mask == 0u && model.in_tune_ms < 450u);
    play(&model, 110.0f, 50u);
    CHECK(model.tuned_mask == 2u);
    CHECK(gp100_tuner_set_reference(&model, 445u) && model.tuned_mask == 0u && !model.reading.valid);
    play(&model, 110.0f, 2u);
    CHECK(fabsf(model.reading.target_cents + 19.56f) < 0.1f);
    /* The clock runs over. */
    now = UINT32_MAX - 100u;
    gp100_tuner_reset(&model);
    play(&model, 110.0f, 30u);
    CHECK(model.reading.valid && model.tracked_count == 29u);
    return 0;
}

int main(void)
{
    return test_controls() || test_notes() || test_first_answer() || test_cents() || test_new_note() ||
           test_tuning_targets() || test_in_tune_time();
}
