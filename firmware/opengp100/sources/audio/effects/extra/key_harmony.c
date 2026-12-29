#include "audio/effects/extra/extra_effect.h"

#include <math.h>

#include "audio/effects/extra/extra_line.h"
#include "audio/effects/extra/pitch_track.h"

/* A harmony in key, as the harmonizers of Boss and DigiTech: a second voice a third, fourth ... above or below that keeps to the
 * notes of the scale. For single notes. The pitch is found from both sides together (pitch_track.h); each side is then shifted
 * for itself. The shifter reads its line faster or slower and jumps by exactly one period of the note, so the splices are not
 * heard. The interval holds within a note, so a bend or a vibrato goes along; a chord fades the voice out. */

enum { KEY, SCALE, VOICE, LEVEL, TONE, DRY, KNOBS };

#define LINE_SIZE 2048u
#define NEAREST 64.0f          /* samples: how close behind the input the voice reads */
#define NEW_NOTE 0.6f          /* semitones from the note before the interval is chosen again */
#define UNKNOWN_PERIOD 400.0f

typedef struct key_harmony {
    float samples[2][LINE_SIZE];
    gp100_extra_line_t line[2];
    gp100_pitch_track_t track;
    float note;                /* the one the interval was chosen for, as a MIDI number; below 0 = none yet */
    float period;
    float ratio, ratio_target;
    float delay, next_delay;   /* the reading point and the one it fades to */
    float fade, fade_step;     /* 1 .. 0 while it does */
    float presence;            /* of the voice: 0 without a pitch */
    float dry, wet, pole;      /* on their way */
    float tone[2][2];
} key_harmony_t;

static const uint8_t scales[7][7] = {
    {0, 2, 4, 5, 7, 9, 11}, /* major */
    {0, 2, 3, 5, 7, 8, 10}, /* minor */
    {0, 2, 3, 5, 7, 8, 11}, /* harmonic minor */
    {0, 2, 3, 5, 7, 9, 10}, /* dorian */
    {0, 2, 4, 5, 7, 9, 10}, /* mixolydian */
    {0, 1, 3, 5, 7, 8, 10}, /* phrygian */
    {0, 2, 4, 6, 7, 9, 11}  /* lydian */
};
static const int8_t voice_steps[10] = {-7, -5, -4, -3, -2, 2, 3, 4, 5, 7};

/* How many semitones the voice lies from `note`. A note outside the scale goes with the next one below it. */
static int interval(const float *knobs, int note)
{
    const uint8_t *scale = scales[(int)knobs[SCALE]];
    const int place = (note + 120 - (int)knobs[KEY]) % 12;
    int degree = 6;
    while (scale[degree] > place) {
        --degree;
    }
    const int wanted = degree + voice_steps[(int)knobs[VOICE]] + 7; /* 7 up, so that it is never below 0 */
    return (int)scale[wanted % 7] + 12 * (wanted / 7 - 1) - (int)scale[degree];
}

static void follow(key_harmony_t *harmony, const float *knobs)
{
    if (harmony->track.valid) {
        const float note = 69.0f + 12.0f * log2f(44100.0f / (440.0f * harmony->track.period));
        harmony->period = harmony->track.period;
        if (fabsf(note - harmony->note) > NEW_NOTE) {
            harmony->note = floorf(note + 0.5f);
        }
    }
    if (harmony->note >= 0.0f) {
        harmony->ratio_target = exp2f((float)interval(knobs, (int)harmony->note) * (1.0f / 12.0f));
    }
}

static float pole_of(const float *knobs)
{
    return 1.0f - expf(-6.2831853f * 1.4f / 44100.0f * knobs[TONE]);
}

/* The voice reads faster than the input comes, so the fade must be over before a reading point meets the input: a voice that just
 * went from an octave below to one above may be much nearer to it than the fade's length allows for. */
static void hurry(key_harmony_t *harmony, float drift)
{
    if (harmony->fade <= 0.0f || drift >= 0.0f) {
        return;
    }
    const float room = fmaxf(fminf(harmony->delay, harmony->next_delay) - 4.0f, 1.0f);
    if (harmony->fade * -drift > room * harmony->fade_step) {
        harmony->fade_step = harmony->fade * -drift / room;
    }
}

static void reset(void *state, const float *knobs)
{
    key_harmony_t *harmony = state;
    for (size_t side = 0u; side < 2u; ++side) {
        gp100_extra_line_reset(&harmony->line[side]);
        harmony->tone[side][0] = 0.0f;
        harmony->tone[side][1] = 0.0f;
    }
    gp100_pitch_track_reset(&harmony->track);
    harmony->note = -1.0f;
    harmony->period = UNKNOWN_PERIOD;
    harmony->ratio = harmony->ratio_target = 1.0f;
    harmony->delay = harmony->next_delay = NEAREST + UNKNOWN_PERIOD;
    harmony->fade = 0.0f;
    harmony->fade_step = 0.0f;
    harmony->presence = 0.0f;
    harmony->dry = knobs[DRY] * 0.01f;
    harmony->wet = knobs[LEVEL] * 0.01f;
    harmony->pole = pole_of(knobs);
}

static void process(void *state, const float *knobs, float *audio, size_t frame_count, bool on)
{
    key_harmony_t *harmony = state;
    const float dry_target = knobs[DRY] * 0.01f, wet_target = knobs[LEVEL] * 0.01f;

    (void)on;
    gp100_pitch_track_process(&harmony->track, audio, frame_count);
    const bool was_silent = harmony->presence < 0.01f;
    follow(harmony, knobs);
    /* A new interval glides in over 5 ms, unless nothing sounds yet. */
    harmony->ratio = was_silent ? harmony->ratio_target
                                : harmony->ratio + 0.25f * (harmony->ratio_target - harmony->ratio);
    harmony->pole += 0.125f * (pole_of(knobs) - harmony->pole);

    const float drift = 1.0f - harmony->ratio;
    const float presence_target = harmony->track.valid ? 1.0f : 0.0f;
    const float presence_step = harmony->track.valid ? 1.0f / 132.0f : 1.0f / 1323.0f; /* 3 ms in, 30 ms out */
    const float pole = harmony->pole;

    hurry(harmony, drift);
    for (size_t i = 0u; i < frame_count; ++i) {
        harmony->dry += 0.0156f * (dry_target - harmony->dry);
        harmony->wet += 0.0156f * (wet_target - harmony->wet);
        harmony->presence = presence_target > harmony->presence
            ? fminf(harmony->presence + presence_step, 1.0f) : fmaxf(harmony->presence - presence_step, presence_target);

        harmony->delay += drift;
        harmony->next_delay += drift;
        if (harmony->fade <= 0.0f) {
            const float fade_length = 0.5f * harmony->period;
            const bool too_near = drift < 0.0f && harmony->delay < NEAREST + 2.0f - drift * fade_length;
            const bool too_far = drift >= 0.0f && harmony->delay > NEAREST + 4.0f + harmony->period;
            if (too_near || too_far) {
                harmony->next_delay = harmony->delay + (too_near ? harmony->period : -harmony->period);
                harmony->fade = 1.0f;
                harmony->fade_step = 1.0f / fade_length;
                hurry(harmony, drift);
            }
        }
        for (size_t side = 0u; side < 2u; ++side) {
            const float in = audio[2u * i + side];
            const gp100_extra_line_t *line = &harmony->line[side];
            gp100_extra_line_write(&harmony->line[side], harmony->samples[side], LINE_SIZE, in);
            float voice = gp100_extra_line_cubic(line, harmony->samples[side], LINE_SIZE, harmony->delay);
            if (harmony->fade > 0.0f) {
                const float next = gp100_extra_line_cubic(line, harmony->samples[side], LINE_SIZE, harmony->next_delay);
                voice = next + harmony->fade * (voice - next);
            }
            harmony->tone[side][0] += pole * (voice - harmony->tone[side][0]);
            harmony->tone[side][1] += pole * (harmony->tone[side][0] - harmony->tone[side][1]);
            audio[2u * i + side] = harmony->dry * in + harmony->wet * harmony->presence * harmony->tone[side][1];
        }
        if (harmony->fade > 0.0f) {
            harmony->fade -= harmony->fade_step;
            if (harmony->fade <= 0.0f) {
                harmony->delay = harmony->next_delay;
            }
        }
    }
}

static const char *const keys[] = {"C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"};
static const char *const scale_names[] = {"Major", "Minor", "HMin", "Dor", "Mixo", "Phryg", "Lyd"};
static const char *const voices[] = {"-Oct", "-6th", "-5th", "-4th", "-3rd", "+3rd", "+4th", "+5th", "+6th", "+Oct"};
static const gp100_extra_parameter_t parameters[KNOBS] = {
    [KEY] = {"Key", 0.0f, 11.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, keys},
    [SCALE] = {"Scale", 0.0f, 6.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, scale_names},
    [VOICE] = {"Voice", 0.0f, 9.0f, 5.0f, 0.0f, GP100_EXTRA_LIST, 0u, voices},
    [LEVEL] = {"Level", 0.0f, 100.0f, 70.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [TONE] = {"Tone", 1000.0f, 10000.0f, 6000.0f, 500.0f, GP100_EXTRA_HZ, 0u, NULL},
    [DRY] = {"Dry", 0.0f, 100.0f, 100.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL}
};

const gp100_extra_effect_t gp100_extra_key_harmony = {
    .id = UINT32_C(0x4f470236), .name = "Key Harmony", .short_name = "KeyHm",
    .shelf = GP100_EXTRA_PITCH, .flags = GP100_EXTRA_HAS_LINES, .cost = 10u,
    .parameter_count = KNOBS, .parameters = parameters,
    .state_bytes = sizeof(key_harmony_t),
    .color = GP100_EXTRA_RGB(96, 140, 220),
    .glyph = {0x0000, 0x0C0C, 0x0A0A, 0x0909, 0x0808, 0x3838, 0x7878, 0x3030, 0x0000},
    .reset = reset, .process = process
};
