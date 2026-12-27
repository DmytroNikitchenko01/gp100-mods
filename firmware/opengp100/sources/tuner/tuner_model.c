#include "tuner_model.h"

#include <math.h>
#include <string.h>

#define A4_NOTE_INDEX 53u
#define SAME_NOTE_CENTS 60.0f       /* a pitch nearer than this to the shown one is the same string being tuned */
#define AGREE_CENTS 25.0f           /* two answers this near to each other mean the same new note */
#define LEAVE_NOTE_CENTS 56.0f      /* the shown note changes past the middle, so it does not flicker there */
#define ATTACK_MS 250u              /* a new pitch this soon after an attack is the string that was struck */
#define SETTLE_MS 40u
#define SETTLE_OVERTONE_MS 200u
#define SMOOTH_MS 60.0f             /* time constant of the shown pitch while it moves less than ... */
#define SMOOTH_CENTS 2.0f           /* ... this; it follows a bigger move that much faster */

/* E0 = 0: C2 20, D2 22, E2 24, G2 27, A2 29, D3 34, G3 39, B3 43, E4 48; bass E1 12, B0 7. */
static const gp100_tuner_tuning_t tunings[GP100_TUNER_OWN_FIRST] = {
    {"Chromatic", 0u, {0u}},
    {"Standard", 6u, {24u, 29u, 34u, 39u, 43u, 48u}},
    {"Half down", 6u, {23u, 28u, 33u, 38u, 42u, 47u}},
    {"Drop D", 6u, {22u, 29u, 34u, 39u, 43u, 48u}},
    {"D standard", 6u, {22u, 27u, 32u, 37u, 41u, 46u}},
    {"Drop C", 6u, {20u, 27u, 32u, 37u, 41u, 46u}},
    {"Open G", 6u, {22u, 27u, 34u, 39u, 43u, 46u}},
    {"Open D", 6u, {22u, 29u, 34u, 38u, 41u, 46u}},
    {"DADGAD", 6u, {22u, 29u, 34u, 39u, 41u, 46u}},
    {"7-string", 7u, {19u, 24u, 29u, 34u, 39u, 43u, 48u}},
    {"Bass 4", 4u, {12u, 17u, 22u, 27u}},
    {"Bass 5", 5u, {7u, 12u, 17u, 22u, 27u}},
};

static gp100_tuner_tuning_t own_tunings[GP100_TUNER_OWN_COUNT] = {
    {"Own 1", 6u, {24u, 29u, 34u, 39u, 43u, 48u}},
    {"Own 2", 6u, {24u, 29u, 34u, 39u, 43u, 48u}},
};

static bool reference_is_valid(uint16_t reference_hz)
{
    return reference_hz >= GP100_TUNER_REFERENCE_MIN_HZ &&
           reference_hz <= GP100_TUNER_REFERENCE_MAX_HZ;
}

static bool output_mode_is_valid(gp100_tuner_output_mode_t mode)
{
    return (unsigned int)mode <=
           (unsigned int)GP100_TUNER_OUTPUT_BYPASS;
}

static bool model_is_valid(const gp100_tuner_model_t *model)
{
    return model != NULL && reference_is_valid(model->reference_hz) &&
           output_mode_is_valid(model->output_mode);
}

static char note_letter(uint8_t note_index)
{
    static const char letters[12] = {
        'E', 'F', 'F', 'G', 'G', 'A', 'A', 'B', 'C', 'C', 'D', 'D'
    };

    return letters[note_index % 12u];
}

static bool note_is_sharp(uint8_t note_index)
{
    uint8_t pitch_class = note_index % 12u;

    return pitch_class == 2u || pitch_class == 4u ||
           pitch_class == 6u || pitch_class == 9u ||
           pitch_class == 11u;
}

/* Target string (nearest, or the manual choice), cents from it and the "tuned" marks. */
static void update_target(gp100_tuner_model_t *model, uint32_t elapsed_ms)
{
    const gp100_tuner_tuning_t *tuning = gp100_tuner_tuning(model->tuning);
    gp100_tuner_reading_t *r = &model->reading;
    uint8_t string = 0u;
    uint8_t index;

    if (tuning == NULL || tuning->string_count == 0u) {
        r->target_note_index = r->stable_note_index;
        r->target_string = 0u;
        r->target_cents = r->cents;
        return;
    }
    if (model->string_manual && model->manual_string < tuning->string_count) {
        string = model->manual_string;
    } else {
        float best = 1.0e9f;
        for (index = 0u; index < tuning->string_count; ++index) {
            float distance = fabsf(r->pitch_cents - (float)gp100_tuner_string_note(model, index) * 100.0f);
            if (distance < best) {
                best = distance;
                string = index;
            }
        }
    }
    if (string != r->target_string) {
        model->in_tune_ms = 0u;
    }
    r->target_string = string;
    r->target_note_index = gp100_tuner_string_note(model, string);
    r->target_cents = r->pitch_cents - (float)r->target_note_index * 100.0f;
    if (fabsf(r->target_cents) <= GP100_TUNER_IN_TUNE_CENTS) {
        elapsed_ms += model->in_tune_ms;
        model->in_tune_ms = elapsed_ms < GP100_TUNER_TUNED_MS ? (uint16_t)elapsed_ms : GP100_TUNER_TUNED_MS;
        if (model->in_tune_ms >= GP100_TUNER_TUNED_MS) {
            model->tuned_mask |= (uint8_t)(1u << string);
        }
    } else {
        model->in_tune_ms = 0u;
    }
}

/* Show this pitch: the note it belongs to and how far it is from the target. */
static void show_pitch(gp100_tuner_model_t *model, float pitch, bool new_note, uint32_t elapsed_ms)
{
    gp100_tuner_reading_t *r = &model->reading;

    if (new_note || fabsf(pitch - (float)r->stable_note_index * 100.0f) > LEAVE_NOTE_CENTS) {
        const float note = floorf(pitch / 100.0f + 0.5f);
        r->stable_note_index = note < 0.0f ? 0u
            : note > (float)(GP100_TUNER_NOTE_COUNT - 1u) ? GP100_TUNER_NOTE_COUNT - 1u : (uint8_t)note;
    }
    r->valid = true;
    r->pitch_cents = pitch;
    r->cents = pitch - (float)r->stable_note_index * 100.0f;
    update_target(model, elapsed_ms);
    float speed = r->target_cents * GP100_TUNER_STROBE_SPEED;
    speed = fminf(fmaxf(speed, -GP100_TUNER_STROBE_FASTEST), GP100_TUNER_STROBE_FASTEST);
    model->strobe += speed * (float)elapsed_ms * 0.001f;
    model->strobe -= floorf(model->strobe);
}

const gp100_tuner_tuning_t *gp100_tuner_tuning(uint8_t index)
{
    return index < GP100_TUNER_OWN_FIRST ? &tunings[index]
         : index < GP100_TUNER_TUNING_COUNT ? &own_tunings[index - GP100_TUNER_OWN_FIRST] : NULL;
}

uint8_t gp100_tuner_string_note(const gp100_tuner_model_t *model, uint8_t string)
{
    const gp100_tuner_tuning_t *tuning = gp100_tuner_tuning(model->tuning);
    return (uint8_t)(tuning != NULL && string < tuning->string_count ? tuning->notes[string] + model->capo : 0u);
}

/* The targets are other notes now: nothing is tuned yet, and what sounds is looked at anew. */
static void targets_changed(gp100_tuner_model_t *model)
{
    model->tuned_mask = 0u;
    model->in_tune_ms = 0u;
    if (model->reading.valid) {
        update_target(model, 0u);
    } else if (gp100_tuner_tuning(model->tuning)->string_count != 0u) {
        model->reading.target_note_index = gp100_tuner_string_note(model, model->reading.target_string);
    }
}

bool gp100_tuner_set_capo(gp100_tuner_model_t *model, uint8_t frets)
{
    if (model == NULL || frets > GP100_TUNER_CAPO_MAX) {
        return false;
    }
    if (model->capo != frets) {
        model->capo = frets;
        targets_changed(model);
    }
    return true;
}

bool gp100_tuner_set_view(gp100_tuner_model_t *model, uint8_t view)
{
    if (model == NULL || view >= GP100_TUNER_VIEW_COUNT) {
        return false;
    }
    model->view = view;
    return true;
}

bool gp100_tuner_set_own(uint8_t own, uint8_t string_count, const uint8_t *notes)
{
    if (own >= GP100_TUNER_OWN_COUNT) {
        return false;
    }
    if (string_count == 0u) {
        string_count = tunings[1].string_count;
        notes = tunings[1].notes;
    }
    if (string_count < GP100_TUNER_OWN_MIN_STRINGS || string_count > GP100_TUNER_MAX_STRINGS) {
        return false;
    }
    for (uint8_t string = 0u; string < string_count; ++string) {
        if (notes[string] < GP100_TUNER_OWN_LOWEST || notes[string] > GP100_TUNER_OWN_HIGHEST) {
            return false;
        }
    }
    memset(own_tunings[own].notes, 0, sizeof(own_tunings[own].notes));
    memcpy(own_tunings[own].notes, notes, string_count);
    own_tunings[own].string_count = string_count;
    return true;
}

bool gp100_tuner_set_own_note(gp100_tuner_model_t *model, uint8_t string, uint8_t note)
{
    if (model == NULL || model->tuning < GP100_TUNER_OWN_FIRST || model->tuning >= GP100_TUNER_TUNING_COUNT) {
        return false;
    }
    const uint8_t own = (uint8_t)(model->tuning - GP100_TUNER_OWN_FIRST);
    gp100_tuner_tuning_t next = own_tunings[own];
    if (string >= next.string_count) {
        return false;
    }
    next.notes[string] = note;
    if (!gp100_tuner_set_own(own, next.string_count, next.notes)) {
        return false;
    }
    targets_changed(model);
    return true;
}

bool gp100_tuner_set_own_strings(gp100_tuner_model_t *model, uint8_t string_count)
{
    if (model == NULL || model->tuning < GP100_TUNER_OWN_FIRST || model->tuning >= GP100_TUNER_TUNING_COUNT ||
        string_count < GP100_TUNER_OWN_MIN_STRINGS || string_count > GP100_TUNER_MAX_STRINGS) {
        return false;
    }
    const uint8_t own = (uint8_t)(model->tuning - GP100_TUNER_OWN_FIRST);
    gp100_tuner_tuning_t next = own_tunings[own];
    for (uint8_t string = next.string_count; string < string_count; ++string) {
        const unsigned note = next.notes[string - 1u] + 5u;
        next.notes[string] = (uint8_t)(note < GP100_TUNER_OWN_HIGHEST ? note : GP100_TUNER_OWN_HIGHEST);
    }
    (void)gp100_tuner_set_own(own, string_count, next.notes);
    if (model->manual_string >= string_count) {
        model->string_manual = false;
        model->manual_string = 0u;
    }
    if (model->reading.target_string >= string_count) {
        model->reading.target_string = 0u;
    }
    targets_changed(model);
    return true;
}

bool gp100_tuner_set_tuning(gp100_tuner_model_t *model, uint8_t index)
{
    if (model == NULL || index >= GP100_TUNER_TUNING_COUNT) {
        return false;
    }
    model->tuning = index;
    model->string_manual = false;
    model->manual_string = 0u;
    model->tuned_mask = 0u;
    model->in_tune_ms = 0u;
    gp100_tuner_clear_history(model);
    model->reading.target_string = 0u;
    if (gp100_tuner_tuning(index)->string_count != 0u) {
        model->reading.target_note_index = gp100_tuner_string_note(model, 0u);
    }
    return true;
}

bool gp100_tuner_step_string(gp100_tuner_model_t *model, int direction)
{
    const gp100_tuner_tuning_t *tuning;
    uint8_t count;
    uint8_t current;

    if (model == NULL || (tuning = gp100_tuner_tuning(model->tuning)) == NULL ||
        tuning->string_count == 0u) {
        return false;
    }
    count = tuning->string_count;
    current = model->string_manual ? model->manual_string : model->reading.target_string;
    if (current >= count) {
        current = 0u;
    }
    return gp100_tuner_set_string(model, direction < 0 ? (uint8_t)((current + count - 1u) % count)
                                                       : (uint8_t)((current + 1u) % count));
}

bool gp100_tuner_set_string(gp100_tuner_model_t *model, uint8_t string)
{
    const gp100_tuner_tuning_t *tuning;

    if (model == NULL || (tuning = gp100_tuner_tuning(model->tuning)) == NULL ||
        string >= tuning->string_count) {
        return false;
    }
    model->manual_string = string;
    model->string_manual = true;
    model->in_tune_ms = 0u;
    if (model->reading.valid) {
        update_target(model, 0u);
    } else {
        model->reading.target_string = model->manual_string;
        model->reading.target_note_index = gp100_tuner_string_note(model, model->manual_string);
    }
    return true;
}

void gp100_tuner_set_string_manual(gp100_tuner_model_t *model, bool manual)
{
    if (model == NULL) {
        return;
    }
    model->string_manual = manual;
    model->manual_string = model->reading.target_string;
    model->in_tune_ms = 0u;
}

void gp100_tuner_note_name(uint8_t note_index, char name[3])
{
    name[0] = note_letter(note_index);
    name[1] = note_is_sharp(note_index) ? '#' : '\0';
    name[2] = '\0';
}

void gp100_tuner_clear_history(gp100_tuner_model_t *model)
{
    if (model == NULL) {
        return;
    }
    model->reading.valid = false;
    model->tracked_count = 0u;
    model->candidate_count = 0u;
    model->in_tune_ms = 0u;
}

void gp100_tuner_reset(gp100_tuner_model_t *model)
{
    if (model == NULL) {
        return;
    }
    memset(model, 0, sizeof(*model));
    model->reference_hz = GP100_TUNER_REFERENCE_DEFAULT_HZ;
    model->output_mode = GP100_TUNER_OUTPUT_MUTE;
}

bool gp100_tuner_set_reference(
    gp100_tuner_model_t *model,
    uint16_t reference_hz)
{
    if (model == NULL || !reference_is_valid(reference_hz)) {
        return false;
    }
    if (model->reference_hz != reference_hz) {
        gp100_tuner_clear_history(model);
        model->tuned_mask = 0u;
        model->reference_hz = reference_hz;
    }
    return true;
}

bool gp100_tuner_set_output_mode(
    gp100_tuner_model_t *model,
    gp100_tuner_output_mode_t mode)
{
    if (model == NULL || !output_mode_is_valid(mode)) {
        return false;
    }
    model->output_mode = mode;
    return true;
}

gp100_tuner_audio_source_t gp100_tuner_audio_source(
    gp100_tuner_output_mode_t mode)
{
    switch (mode) {
    case GP100_TUNER_OUTPUT_BYPASS:
        return GP100_TUNER_AUDIO_DRY;
    case GP100_TUNER_OUTPUT_THRU:
        return GP100_TUNER_AUDIO_EFFECTS;
    case GP100_TUNER_OUTPUT_MUTE:
    default:
        return GP100_TUNER_AUDIO_SILENCE;
    }
}

float gp100_tuner_note_frequency(
    uint16_t reference_hz,
    uint8_t note_index)
{
    if (!reference_is_valid(reference_hz) ||
        note_index >= GP100_TUNER_NOTE_COUNT) {
        return 0.0f;
    }
    return (float)reference_hz * exp2f((float)((int)note_index - (int)A4_NOTE_INDEX) / 12.0f);
}

/* A quiet string's overtones outlast its fundamental: a jump by 2, 3 or 4 times the frequency, either way. */
static bool is_overtone(float difference)
{
    difference = fabsf(difference);
    return fabsf(difference - 1200.0f) < SAME_NOTE_CENTS || fabsf(difference - 1902.0f) < SAME_NOTE_CENTS ||
           fabsf(difference - 2400.0f) < SAME_NOTE_CENTS;
}

/* True when `pitch`, away from the shown one, has proved to be a new note. */
static bool new_note_confirmed(gp100_tuner_model_t *model, float pitch, uint32_t now_ms)
{
    const bool struck = !model->reading.valid ||
        (model->attacked && now_ms - model->attack_ms < ATTACK_MS);
    const uint32_t settle_ms = struck ? 0u
        : is_overtone(pitch - model->reading.pitch_cents) ? SETTLE_OVERTONE_MS : SETTLE_MS;

    if (model->candidate_count == 0u || now_ms - model->candidate_last_ms > 60u ||
        fabsf(pitch - model->candidate_cents) > AGREE_CENTS) {
        model->candidate_start_ms = now_ms;
        model->candidate_count = 0u;
    }
    model->candidate_cents = pitch;
    model->candidate_last_ms = now_ms;
    if (model->candidate_count < UINT8_MAX) {
        ++model->candidate_count;
    }
    return model->candidate_count >= 2u && now_ms - model->candidate_start_ms >= settle_ms;
}

bool gp100_tuner_track(gp100_tuner_model_t *model, gp100_tuner_pitch_result_t result, float hz, bool attack,
                       uint32_t now_ms)
{
    uint32_t elapsed;
    float pitch;

    if (!model_is_valid(model)) {
        return false;
    }
    if (attack) {
        model->attacked = true;
        model->attack_ms = now_ms;
    }
    elapsed = now_ms - model->tracked_ms;
    if (model->reading.valid && elapsed >= GP100_TUNER_HOLD_MS) {
        gp100_tuner_clear_history(model);
    }
    if (result != GP100_TUNER_PITCH_FOUND || !(hz > 0.0f)) {
        return false;
    }
    pitch = 1200.0f * log2f(hz / (float)model->reference_hz) + (float)A4_NOTE_INDEX * 100.0f;
    if (!(pitch > -50.0f && pitch < (float)GP100_TUNER_NOTE_COUNT * 100.0f - 50.0f)) {
        return false;
    }

    if (!model->reading.valid || fabsf(pitch - model->reading.pitch_cents) > SAME_NOTE_CENTS) {
        if (!new_note_confirmed(model, pitch, now_ms)) {
            return false;
        }
        model->attacked = false;
        model->tracked_count = 1u;
        model->in_tune_ms = 0u;
        elapsed = 0u;
        show_pitch(model, pitch, true, 0u);
    } else {
        /* The average of the first answers, then a smoothing that lets a turn of the tuning peg through at once. */
        const float move = pitch - model->reading.pitch_cents;
        const float smooth_ms = fabsf(move) > SMOOTH_CENTS ? SMOOTH_MS * SMOOTH_CENTS / fabsf(move) : SMOOTH_MS;
        float share = (float)elapsed / (smooth_ms + (float)elapsed);

        if (model->tracked_count < UINT16_MAX) {
            ++model->tracked_count;
        }
        if (share * (float)model->tracked_count < 1.0f) {
            share = 1.0f / (float)model->tracked_count;
        }
        /* A dropout is no time spent in tune. */
        show_pitch(model, model->reading.pitch_cents + share * move, false, elapsed > 60u ? 0u : elapsed);
    }
    model->candidate_count = 0u;
    model->tracked_ms = now_ms;
    return true;
}

bool gp100_tuner_wants_strum(const gp100_tuner_model_t *model)
{
    return model != NULL && model->view == GP100_TUNER_VIEW_STRUM && gp100_tuner_tuning(model->tuning) != NULL &&
           gp100_tuner_tuning(model->tuning)->string_count != 0u;
}

uint8_t gp100_tuner_string_hz(const gp100_tuner_model_t *model, float hz[GP100_TUNER_MAX_STRINGS])
{
    const uint8_t count = gp100_tuner_wants_strum(model) ? gp100_tuner_tuning(model->tuning)->string_count : 0u;

    for (uint8_t string = 0u; string < count; ++string) {
        hz[string] = gp100_tuner_note_frequency(model->reference_hz, gp100_tuner_string_note(model, string));
    }
    return count;
}

void gp100_tuner_show_strum(gp100_tuner_model_t *model, const gp100_strum_result_t *result)
{
    if (model == NULL || result == NULL) {
        return;
    }
    model->strum_shown = !result->single;
    if (model->strum_shown) {
        model->strum = *result;
    }
}
