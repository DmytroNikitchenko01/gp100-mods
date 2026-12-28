#include "audio/effects/extra/extra_effect.h"

#include <math.h>

#include "audio/effects/extra/circuit.h"

/* After the Boss HM-2 Heavy Metal, the Swedish chainsaw when everything is on full, as here by default. From its circuit: a transistor
 * stage that clips lopsided, an op-amp with one diode one way and two the other, a germanium pair in series that swallows
 * what is below 0.2 V (the gating between the notes) and a silicon pair to ground, one straight after the other; then the "color
 * mix", an op-amp with a hump at 87 Hz on the Low pot and two, at 960 Hz and 1.28 kHz, on the High pot.
 * The first transistor is a plain gain here (it clips only from about 0.3 V), and Dist is even in dB; the pedal's pot does nearly
 * all of its work in its first tenth. */

enum { DIST, LOW, HIGH, LEVEL, KNOBS };

#define OUTPUT 0.07f

typedef struct chainsaw {
    float now[KNOBS];
    float level, gain, stage_gain;
    gp100_circuit_mix_t mix;
    struct {
        float input[2], top[2], dc[2];
        float bias, driven, leg, feedback, treble;
        float mix[GP100_CIRCUIT_LEGS][2];
        gp100_circuit_over_t over;
    } side[2];
    bool follows; /* gp100_circuit_sides */
} chainsaw_t;

static const gp100_circuit_filter_t
    input = {0.992014397f, -0.992014397f, 0.0f, -0.984028795f, 0.0f},                    /* 113 Hz */
    top = {0.0978246471f, 0.195649294f, 0.0978246471f, -0.747463744f, 0.138762332f},     /* 5.3 and 6.1 kHz */
    low_leg = {0.0495852304f, -0.0658826543f, 0.0162974239f, -1.99636782f, 0.996520315f}, /* 3.3k over the gyrators */
    high_leg_a = {0.237722255f, -0.078451213f, -0.159271042f, -1.94028659f, 0.958500967f},
    high_leg_b = {0.265947846f, -0.0638507237f, -0.202097122f, -1.91874514f, 0.950995692f},
    dc_block = {0.9985f, -0.9985f, 0.0f, -0.997f, 0.0f};

static void set(chainsaw_t *saw)
{
    const float total = 23.7f + 0.35f * saw->now[DIST]; /* dB at 1 kHz up to the last clippers */
    const float pot = fminf(fmaxf((total - 45.0f) * (1.0f / 13.7f), 0.0f), 1.0f);
    const float turned[GP100_CIRCUIT_POTS] = {saw->now[LOW] * 0.01f, saw->now[HIGH] * 0.01f};

    saw->stage_gain = 220.0f / (297.0f - 250.0f * pot);
    saw->gain = powf(10.0f, total * 0.05f) / (1.0f + saw->stage_gain);
    gp100_circuit_mix_set(&saw->mix, turned);
}

static void reset(void *state, const float *knobs)
{
    chainsaw_t *saw = state;

    *saw = (chainsaw_t){.mix = {.legs = {&low_leg, &high_leg_a, &high_leg_b}, .leg_count = 3u, .pot_ratio = 10.0f / 3.3f}};
    for (size_t i = 0u; i < KNOBS; ++i) {
        saw->now[i] = knobs[i];
    }
    saw->level = gp100_circuit_level(knobs[LEVEL]) * OUTPUT;
    set(saw);
}

/* The clippers of one side, at 176.4 kHz. The first and the last, which turn the wave into a square, average their curve along the
 * line between two samples (as gp100_circuit_curve does); the two between them only bend it.
 *
 * First the second transistor, which ends at +4.1 and -2.7 V. Its feedback resistor keeps its mean at rest, through the coupling
 * capacitor (`bias`): for soft notes a second low cut at 113 Hz, for loud ones a wave that is longer on the short side. That is
 * where the pedal's even harmonics come from. Then the op-amp, whose feedback holds one diode one way and two the other. Last the
 * germanium pair between two 10k and the silicon pair behind it: a clip less a smaller, steeper one. */
static __attribute__((noinline)) void clippers(chainsaw_t *saw, size_t side, float *run, size_t frames)
{
    const size_t count = 4u * frames;
    const float leg_pole = 0.00256f; /* 47n and the gain pot: 72 Hz at full gain */
    const float stage_gain = saw->stage_gain;
    float points[GP100_CIRCUIT_POINTS];
    float bias = saw->side[side].bias, leg = saw->side[side].leg, feedback = saw->side[side].feedback;
    float u = saw->side[side].driven, root = sqrtf(1.0f + u * u);
    float treble = saw->side[side].treble, w = treble * 1.8373f, last_root = sqrtf(1.0f + w * w);

    gp100_upsample_four_block(&saw->side[side].over.up, run, frames, points);
    for (size_t i = 0u; i < count; ++i) {
        const float next_u = (points[i + 1u] - bias) * (1.0f / 3.4f), next_root = sqrtf(1.0f + next_u * next_u);
        const float sum = root + next_root, both = root * next_root;
        const float clipped = 0.7f + (3.4f * (u + next_u) * both - 0.35f * sum * sum) / (sum * both);
        const float before = treble;
        float next_w, next_last_root;

        u = next_u;
        root = next_root;
        bias += 0.004025f * clipped;
        leg += leg_pole * (clipped - leg);
        feedback += 0.2262f * (stage_gain * (clipped - leg) - feedback);                    /* 7.2 kHz */
        treble += 0.3f * (clipped + gp100_circuit_soft(feedback, 1.2f, 0.6f) - treble); /* 1n at the silicon pair: 10 kHz */
        next_w = treble * 1.8373f;
        next_last_root = sqrtf(1.0f + next_w * next_w);
        points[i] = 0.5771f * (w + next_w) / (last_root + next_last_root) -
            gp100_circuit_soft(0.2115f * (before + treble), 0.0985f, 0.0985f);
        w = next_w;
        last_root = next_last_root;
    }
    gp100_decimate_four_block(&saw->side[side].over.down, points, run, frames);
    saw->side[side].bias = bias;
    saw->side[side].driven = u;
    saw->side[side].leg = leg;
    saw->side[side].feedback = feedback;
    saw->side[side].treble = treble;
}

static void process(void *state, const float *knobs, float *audio, size_t frame_count, bool on)
{
    chainsaw_t *saw = state;
    const size_t sides = gp100_circuit_sides(&saw->follows, &saw->side[0], &saw->side[1], sizeof(saw->side[0]), audio, frame_count);

    (void)on;
    for (size_t start = 0u; start < frame_count; start += GP100_CIRCUIT_RUN) {
        const size_t frames = frame_count - start < GP100_CIRCUIT_RUN ? frame_count - start : GP100_CIRCUIT_RUN;
        const float gain = saw->gain;
        float level;

        if (gp100_circuit_follow(saw->now, knobs, KNOBS)) {
            set(saw);
        }
        level = gp100_circuit_level(saw->now[LEVEL]) * OUTPUT;
        for (size_t side = 0u; side < sides; ++side) {
            float *run = &audio[2u * start + side];

            gp100_circuit_filter(&input, saw->side[side].input, run, frames);
            gp100_circuit_filter(&top, saw->side[side].top, run, frames);
            gp100_circuit_gain(gain, (saw->gain - gain) / (float)frames, run, frames);
            clippers(saw, side, run, frames);
            gp100_circuit_filter(&dc_block, saw->side[side].dc, run, frames);
            gp100_circuit_mix(&saw->mix, saw->side[side].mix, run, frames);
            gp100_circuit_gain(saw->level, (level - saw->level) / (float)frames, run, frames);
        }
        saw->level = level;
    }
    gp100_circuit_copy_side(sides, audio, frame_count);
}

static const gp100_extra_parameter_t parameters[KNOBS] = {
    [DIST] = {"Dist", 0.0f, 100.0f, 100.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [LOW] = {"Low", 0.0f, 100.0f, 100.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [HIGH] = {"High", 0.0f, 100.0f, 100.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [LEVEL] = {"Level", 0.0f, 100.0f, 50.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL}
};

const gp100_extra_effect_t gp100_extra_chainsaw = {
    .id = UINT32_C(0x4f470244), .name = "Boss HM-2 Heavy Metal", .short_name = "HM-2",
    .shelf = GP100_EXTRA_DRIVE, .cost = 18u,
    .parameter_count = KNOBS, .parameters = parameters,
    .state_bytes = sizeof(chainsaw_t),
    .color = GP100_EXTRA_RGB(40, 40, 44),
    .glyph = {0x0000, 0x1248, 0x3FFC, 0x7FFF, 0x7FFF, 0x3FFC, 0x1248, 0x0000, 0x0000},
    .reset = reset, .process = process
};
