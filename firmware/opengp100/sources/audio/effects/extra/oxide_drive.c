#include "audio/effects/extra/extra_effect.h"

#include <math.h>

#include "audio/effects/extra/circuit.h"

/* After the Fulltone OCD, from the values of its versions 1.7 and 1.4: an op-amp whose gain falls below 1 kHz, a hard clip into the
 * body diodes of two transistors (1.4: one side goes through a germanium diode more and clips later, which adds even
 * harmonics), a second op-amp and a treble control that shunts to ground. HP feeds that control from a lower resistance: brighter
 * and louder. */

enum { DRIVE, TONE, MODE, VERSION, LEVEL, KNOBS };

#define OUTPUT 0.42f /* set by ear and meter: near the dry level */

typedef struct oxide_drive {
    float now[KNOBS];
    float level;
    gp100_circuit_filter_t feedback, tone;
    gp100_circuit_curve_t clip;
    struct {
        float input[2], source[2], second[2], roll[2], dc[2];
        gp100_circuit_kept_t feedback, tone;
        float node;
        gp100_circuit_over_t over;
    } side[2];
    bool follows; /* gp100_circuit_sides */
} oxide_drive_t;

static const gp100_circuit_filter_t
    input = {0.998925463f, -0.998925463f, 0.0f, -0.997850926f, 0.0f},   /* 22n into 470k */
    source = {422.523304f, -422.523304f, 0.0f, -0.85910254f, 0.0f},     /* 1M over 2.2k and 68n */
    second = {3.83500493f, -3.83500493f, 0.0f, -0.994202562f, 0.0f},    /* 150k over 39k and 100n */
    roll = {0.258655119f, 0.258655119f, 0.0f, -0.482689761f, 0.0f},     /* 150k and 220p */
    dc_block = {0.9985f, -0.9985f, 0.0f, -0.997f, 0.0f};

static void set(oxide_drive_t *drive)
{
    const float feedback = 0.018f + (powf(100.0f, drive->now[DRIVE] * 0.01f) - 1.0f) * (1.0f / 99.0f); /* megohms */
    const float series = 33.0e3f + (13.2e3f - 33.0e3f) * drive->now[MODE]; /* HP puts 22k beside the 33k */
    const float shunt = 1.0e3f + 100.0f * drive->now[TONE], load = 100.0e3f, c = 47.0e-9f;
    const float version = drive->now[VERSION];

    drive->feedback = gp100_circuit_bilinear((float[3]){feedback, 0.0f, 0.0f}, (float[3]){1.0f, feedback * 220.0e-6f, 0.0f});
    drive->tone = gp100_circuit_bilinear(
        (float[3]){load, c * shunt * load, 0.0f},
        (float[3]){load + series, c * (shunt * load + series * shunt + series * load), 0.0f});
    drive->clip = (gp100_circuit_curve_t){0.0f, 0.59005f + 0.07947f * version, 1.8822f - 0.2539f * version,
                                          0.095738f * version, 1.0e3f};
}

static void reset(void *state, const float *knobs)
{
    oxide_drive_t *drive = state;

    *drive = (oxide_drive_t){0};
    for (size_t i = 0u; i < KNOBS; ++i) {
        drive->now[i] = knobs[i];
    }
    drive->level = gp100_circuit_level(knobs[LEVEL]) * OUTPUT;
    set(drive);
}

static void process(void *state, const float *knobs, float *audio, size_t frame_count, bool on)
{
    oxide_drive_t *drive = state;
    const size_t sides = gp100_circuit_sides(&drive->follows, &drive->side[0], &drive->side[1], sizeof(drive->side[0]), audio, frame_count);

    (void)on;
    for (size_t start = 0u; start < frame_count; start += GP100_CIRCUIT_RUN) {
        const size_t frames = frame_count - start < GP100_CIRCUIT_RUN ? frame_count - start : GP100_CIRCUIT_RUN;
        float level;

        const gp100_circuit_filter_t feedback = drive->feedback, tone = drive->tone;
        const bool moved = gp100_circuit_follow(drive->now, knobs, KNOBS);

        if (moved) {
            set(drive);
        }
        level = gp100_circuit_level(drive->now[LEVEL]) * OUTPUT;
        for (size_t side = 0u; side < sides; ++side) {
            float *run = &audio[2u * start + side];
            float points[GP100_CIRCUIT_POINTS], dry[GP100_CIRCUIT_RUN];
            float node = drive->side[side].node;

            gp100_circuit_filter(&input, drive->side[side].input, run, frames);
            for (size_t i = 0u; i < frames; ++i) {
                dry[i] = run[2u * i];
            }
            gp100_circuit_filter(&source, drive->side[side].source, run, frames);
            gp100_circuit_filter_kept(&drive->feedback, moved ? &feedback : NULL, &drive->side[side].feedback, run, frames);
            for (size_t i = 0u; i < frames; ++i) {
                run[2u * i] += dry[i];
            }
            gp100_upsample_four_block(&drive->side[side].over.up, run, frames, points);
            points[0] = node;
            for (size_t i = 1u; i <= 4u * frames; ++i) { /* 10k and 1n: 15.9 kHz */
                node += 0.4323f * (points[i] - node);
                points[i] = node;
            }
            drive->side[side].node = node;
            gp100_circuit_curve(&drive->clip, points, 4u * frames);
            gp100_decimate_four_block(&drive->side[side].over.down, points, run, frames);
            for (size_t i = 0u; i < frames; ++i) {
                dry[i] = run[2u * i];
            }
            gp100_circuit_filter(&second, drive->side[side].second, run, frames);
            gp100_circuit_filter(&roll, drive->side[side].roll, run, frames);
            for (size_t i = 0u; i < frames; ++i) {
                run[2u * i] += dry[i];
            }
            gp100_circuit_filter_kept(&drive->tone, moved ? &tone : NULL, &drive->side[side].tone, run, frames);
            gp100_circuit_filter(&dc_block, drive->side[side].dc, run, frames);
            gp100_circuit_gain(drive->level, (level - drive->level) / (float)frames, run, frames);
        }
        drive->level = level;
    }
    gp100_circuit_copy_side(sides, audio, frame_count);
}

static const char *const modes[] = {"LP", "HP"};
static const char *const versions[] = {"1.7", "1.4"};
static const gp100_extra_parameter_t parameters[KNOBS] = {
    [DRIVE] = {"Drive", 0.0f, 100.0f, 50.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [TONE] = {"Tone", 0.0f, 100.0f, 50.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [MODE] = {"Peak", 0.0f, 1.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, modes},
    [VERSION] = {"Ver", 0.0f, 1.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, versions},
    [LEVEL] = {"Level", 0.0f, 100.0f, 50.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL}
};

const gp100_extra_effect_t gp100_extra_oxide_drive = {
    .id = UINT32_C(0x4f470242), .name = "Fulltone OCD", .short_name = "OCD",
    .shelf = GP100_EXTRA_DRIVE, .cost = 13u,
    .parameter_count = KNOBS, .parameters = parameters,
    .state_bytes = sizeof(oxide_drive_t),
    .color = GP100_EXTRA_RGB(222, 220, 208),
    .glyph = {0x0000, 0x3C1E, 0x4221, 0x4221, 0x0220, 0x0220, 0x4221, 0x3C1E, 0x0000},
    .reset = reset, .process = process
};
