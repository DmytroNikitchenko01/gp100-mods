#include "audio/effects/extra/extra_effect.h"

#include <math.h>

#include "audio/dsp/knob_ramp_internal.h"
#include "audio/effects/extra/circuit.h"

/* After the first Marshall Bluesbreaker pedal (the black one), which the King of Tone and the Morning Glory grew from. One Gain pot
 * sits in two places: it raises the first op-amp's gain and lowers the resistance into the second, whose feedback is four diodes
 * behind 6.8k: they bend the sound more than they clip it. Mode Dist adds the later pedals' second pair of diodes to
 * ground (its 1k is our guess). Ver II has the other parts some units left the factory with: less gain and a flatter middle. */

enum { GAIN, TONE, MODE, VERSION, LEVEL, KNOBS };

#define OUTPUT 0.7f

typedef struct blues_drive {
    float now[KNOBS];
    float level, first_gain, second_gain;
    gp100_circuit_filter_t source, coupling, tone;
    gp100_circuit_curve_t clip;
    struct {
        float input[2];
        gp100_circuit_kept_t source, coupling, tone;
        gp100_circuit_over_t over;
    } side[2];
    bool follows; /* gp100_circuit_sides */
} blues_drive_t;

static const gp100_circuit_filter_t input = {0.9988677f, -0.9988677f, 0.0f, -0.9977354f, 0.0f}; /* 10n into 1M */

static void set(blues_drive_t *drive)
{
    const float gain = drive->now[GAIN] * 0.01f, mode = drive->now[MODE], version = drive->now[VERSION];
    const float series = 109.4e3f - 100.0e3f * gain;
    const float r2 = 4.7e3f + 22.3e3f * version, r3 = 3.3e3f + 29.7e3f * version, c = 10.0e-9f;
    const float top = 26.0e3f - 250.0f * drive->now[TONE], bottom = 250.0f * drive->now[TONE];
    const float r = 6.8e3f, load = 1.0f + r / 100.0e3f, cr = c * r, k = load - 1.0f;

    /* 100k over R2 beside (R3 and 10n), and 10n to ground */
    drive->source = gp100_circuit_bilinear((float[3]){0.0f, 100.0e3f * c, 100.0e3f * c * c * (r2 + r3)},
                                           (float[3]){1.0f, c * (2.0f * r2 + r3), c * c * r2 * r3});
    drive->first_gain = gain;
    drive->coupling = gp100_circuit_bilinear((float[3]){0.0f, series * 110.0e-9f, 0.0f},
                                             (float[3]){1.0f, series * 110.0e-9f, 0.0f});
    drive->second_gain = 1000.0f / series; /* volts to milliamperes */
    /* 1k and the pot's upper part to the wiper, its lower part and 10n to ground; 6.8k from the wiper, 10n and 100k to ground */
    drive->tone = gp100_circuit_bilinear(
        (float[3]){1.0f, c * bottom, 0.0f},
        (float[3]){load + top * k / r,
                   c * bottom * (load + top * k / r) + cr * (1.0f + top / r) + c * top * load,
                   c * bottom * cr * (1.0f + top / r) + c * top * cr});
    drive->clip = (gp100_circuit_curve_t){
        8.2006f - 7.8652f * mode, 0.73384f - 0.19564f * mode, 287.19f + 170.50f * mode, 0.0f, 0.4f};
}

static void reset(void *state, const float *knobs)
{
    blues_drive_t *drive = state;

    *drive = (blues_drive_t){0};
    for (size_t i = 0u; i < KNOBS; ++i) {
        drive->now[i] = knobs[i];
    }
    drive->level = gp100_circuit_level(knobs[LEVEL]) * OUTPUT;
    set(drive);
}

static void process(void *state, const float *knobs, float *audio, size_t frame_count, bool on)
{
    blues_drive_t *drive = state;
    const size_t sides = gp100_circuit_sides(&drive->follows, &drive->side[0], &drive->side[1], sizeof(drive->side[0]), audio, frame_count);

    (void)on;
    for (size_t start = 0u; start < frame_count; start += GP100_CIRCUIT_RUN) {
        const size_t frames = frame_count - start < GP100_CIRCUIT_RUN ? frame_count - start : GP100_CIRCUIT_RUN;
        float level;

        const gp100_circuit_filter_t source = drive->source, coupling = drive->coupling, tone = drive->tone;
        const float first_before = drive->first_gain, second_before = drive->second_gain;
        const bool moved = gp100_circuit_follow(drive->now, knobs, KNOBS);

        if (moved) {
            set(drive);
        }
        level = gp100_circuit_level(drive->now[LEVEL]) * OUTPUT;
        for (size_t side = 0u; side < sides; ++side) {
            float *run = &audio[2u * start + side];
            float points[GP100_CIRCUIT_POINTS], dry[GP100_CIRCUIT_RUN];

            gp100_circuit_filter(&input, drive->side[side].input, run, frames);
            for (size_t i = 0u; i < frames; ++i) {
                dry[i] = run[2u * i];
            }
            gp100_circuit_filter_kept(&drive->source, moved ? &source : NULL, &drive->side[side].source, run, frames);
            gp100_gain_ramp_t first = gp100_gain_ramp(first_before, drive->first_gain, frames);
            gp100_gain_ramp_t second = gp100_gain_ramp(second_before, drive->second_gain, frames);
            for (size_t i = 0u; i < frames; ++i) { /* the op-amp ends at its supply */
                run[2u * i] = fminf(fmaxf(dry[i] + gp100_gain_ramp_next(&first) * run[2u * i], -3.7f), 3.7f) *
                              gp100_gain_ramp_next(&second);
            }
            gp100_circuit_filter_kept(&drive->coupling, moved ? &coupling : NULL, &drive->side[side].coupling, run, frames);
            gp100_upsample_four_block(&drive->side[side].over.up, run, frames, points);
            gp100_circuit_curve(&drive->clip, points, 4u * frames);
            gp100_decimate_four_block(&drive->side[side].over.down, points, run, frames);
            gp100_circuit_filter_kept(&drive->tone, moved ? &tone : NULL, &drive->side[side].tone, run, frames);
            gp100_circuit_gain(drive->level, (level - drive->level) / (float)frames, run, frames);
        }
        drive->level = level;
    }
    gp100_circuit_copy_side(sides, audio, frame_count);
}

static const char *const modes[] = {"OD", "Dist"};
static const char *const versions[] = {"I", "II"};
static const gp100_extra_parameter_t parameters[KNOBS] = {
    [GAIN] = {"Gain", 0.0f, 100.0f, 65.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [TONE] = {"Tone", 0.0f, 100.0f, 50.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [MODE] = {"Mode", 0.0f, 1.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, modes},
    [VERSION] = {"Ver", 0.0f, 1.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, versions},
    [LEVEL] = {"Level", 0.0f, 100.0f, 50.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL}
};

const gp100_extra_effect_t gp100_extra_blues_drive = {
    .id = UINT32_C(0x4f470241), .name = "Marshall Bluesbreaker", .short_name = "BlBrk",
    .shelf = GP100_EXTRA_DRIVE, .cost = 11u,
    .parameter_count = KNOBS, .parameters = parameters,
    .state_bytes = sizeof(blues_drive_t),
    .color = GP100_EXTRA_RGB(52, 74, 130),
    .glyph = {0x0000, 0x7C1F, 0x4411, 0x4631, 0x4551, 0x4491, 0x4411, 0x7C1F, 0x0000},
    .reset = reset, .process = process
};
