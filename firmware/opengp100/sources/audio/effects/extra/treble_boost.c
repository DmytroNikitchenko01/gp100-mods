#include "audio/effects/extra/extra_effect.h"

#include <math.h>

#include "audio/effects/extra/circuit.h"

/* After the Dallas Rangemaster: one germanium transistor behind a small capacitor. Its input takes only some 8k, so the guitar's own
 * pickup is part of the filter: with it (Pickup Real, a 2.5 H and 6k single coil, our estimate) the boost is a hump around
 * 1.5 kHz, not a rising treble. Buffer is what the circuit does behind a buffered input. Range takes a larger capacitor, as clones have
 * it. The transistor cuts off softly on one side and goes far on the other: mostly second harmonic. */

enum { BOOST, RANGE, PICKUP, LEVEL, KNOBS };

#define OUTPUT 0.2f
#define INPUT_OHMS 8.1e3f
#define GAIN 85.0f

typedef struct treble_boost {
    float now[KNOBS];
    float level, gain;
    gp100_circuit_filter_t input;
    struct {
        gp100_circuit_kept_t input;
        float dc[2];
        gp100_circuit_over_t over;
    } side[2];
    bool follows; /* gp100_circuit_sides */
} treble_boost_t;

static const gp100_circuit_filter_t dc_block = {0.9985f, -0.9985f, 0.0f, -0.997f, 0.0f};
/* 2.17 V to the cut-off, 5.9 V to the other end; within 0.1 V of the equation of the stage. */
static const gp100_circuit_curve_t transistor = {-0.094123f, -4.9073f, 0.19395f, -6.2175f, 6.0f};

static void set(treble_boost_t *drive)
{
    const float range = drive->now[RANGE], real = 1.0f - drive->now[PICKUP];
    const float c = 1.0e-9f * (range < 1.0f ? 4.7f + 6.8f * range : 11.5f + 15.2f * (range - 1.0f));

    drive->input = gp100_circuit_bilinear((float[3]){0.0f, c * INPUT_OHMS, 0.0f},
                                          (float[3]){1.0f, c * (INPUT_OHMS + 6.0e3f * real), c * 2.5f * real});
    drive->gain = GAIN;
    drive->level = gp100_circuit_level(drive->now[LEVEL]) * OUTPUT * drive->now[BOOST] * 0.01f;
}

static void reset(void *state, const float *knobs)
{
    treble_boost_t *drive = state;

    *drive = (treble_boost_t){0};
    for (size_t i = 0u; i < KNOBS; ++i) {
        drive->now[i] = knobs[i];
    }
    set(drive);
}

static void process(void *state, const float *knobs, float *audio, size_t frame_count, bool on)
{
    treble_boost_t *drive = state;
    const size_t sides = gp100_circuit_sides(&drive->follows, &drive->side[0], &drive->side[1], sizeof(drive->side[0]), audio, frame_count);

    (void)on;
    for (size_t start = 0u; start < frame_count; start += GP100_CIRCUIT_RUN) {
        const size_t frames = frame_count - start < GP100_CIRCUIT_RUN ? frame_count - start : GP100_CIRCUIT_RUN;
        const float level = drive->level;

        const gp100_circuit_filter_t input = drive->input;
        const bool moved = gp100_circuit_follow(drive->now, knobs, KNOBS);

        if (moved) {
            set(drive);
        }
        for (size_t side = 0u; side < sides; ++side) {
            float *run = &audio[2u * start + side];
            float points[GP100_CIRCUIT_POINTS];

            gp100_circuit_filter_kept(&drive->input, moved ? &input : NULL, &drive->side[side].input, run, frames);
            gp100_circuit_gain(drive->gain, 0.0f, run, frames);
            gp100_upsample_four_block(&drive->side[side].over.up, run, frames, points);
            gp100_circuit_curve(&transistor, points, 4u * frames);
            gp100_decimate_four_block(&drive->side[side].over.down, points, run, frames);
            gp100_circuit_filter(&dc_block, drive->side[side].dc, run, frames);
            gp100_circuit_gain(level, (drive->level - level) / (float)frames, run, frames);
        }
    }
    gp100_circuit_copy_side(sides, audio, frame_count);
}

static const char *const ranges[] = {"Treb", "Mid", "Full"};
static const char *const pickups[] = {"Real", "Buffer"};
static const gp100_extra_parameter_t parameters[KNOBS] = {
    [BOOST] = {"Boost", 0.0f, 100.0f, 70.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [RANGE] = {"Range", 0.0f, 2.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, ranges},
    [PICKUP] = {"Pickup", 0.0f, 1.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, pickups},
    [LEVEL] = {"Level", 0.0f, 100.0f, 50.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL}
};

const gp100_extra_effect_t gp100_extra_treble_boost = {
    .id = UINT32_C(0x4f470243), .name = "Dallas Rangemaster", .short_name = "RngMs",
    .shelf = GP100_EXTRA_DRIVE, .cost = 10u,
    .parameter_count = KNOBS, .parameters = parameters,
    .state_bytes = sizeof(treble_boost_t),
    .color = GP100_EXTRA_RGB(150, 152, 156),
    .glyph = {0x0001, 0x0003, 0x0007, 0x001E, 0x0078, 0x01E0, 0x0780, 0x3E00, 0x7800},
    .reset = reset, .process = process
};
