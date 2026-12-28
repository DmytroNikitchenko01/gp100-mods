#include "audio/effects/extra/extra_effect.h"

#include <math.h>

#include "audio/effects/extra/circuit.h"

/* After the Boss MT-2 Metal Zone, from its circuit: 36 dB of a hump at 1 kHz before the distortion, up to 48 dB of gain into a pair of
 * diodes, a second pair of humps (105 Hz and 4.9 kHz) behind it, then the tone controls: Low and High on one op-amp and a middle
 * that sweeps from 200 Hz to 5 kHz. The gyrators count the gain of their transistors (250), which
 * flattens the hump at 105 Hz; the buffers are left out. The middle is an ordinary bell of the
 * same reach, 15 dB each way. */

enum { DIST, LOW, HIGH, MID, MID_FREQ, LEVEL, KNOBS };

#define OUTPUT 0.26f

typedef struct metal_area {
    float now[KNOBS];
    float level;
    gp100_circuit_filter_t gain, middle;
    gp100_circuit_mix_t mix;
    struct {
        float input[2], hump[2], hump_top[2], divider[2], gain[2], shelf[2], high[2], low[2], middle[2];
        float mix[GP100_CIRCUIT_LEGS][2];
        gp100_circuit_over_t over;
    } side[2];
    bool follows; /* gp100_circuit_sides */
} metal_area_t;

static const gp100_circuit_filter_t
    input = {0.992498356f, -0.992498356f, 0.0f, -0.984996712f, 0.0f},                  /* 15n into 100k */
    hump = {6.76663832f, -9.00494196f, 2.23830364f, -1.91512673f, 0.932439381f},       /* 220k over the 1 kHz gyrator */
    hump_top = {0.366877281f, 0.366877281f, 0.0f, -0.266245438f, 0.0f},                /* 220k and 100p */
    divider = {0.0239032022f, 0.0f, -0.0239032022f, -1.8968966f, 0.897582462f},       /* 10k into 10k and 47n; 33n into 100k */
    shelf = {0.352996122f, -0.255187524f, 0.0f, -0.902191402f, 0.0f},                  /* 10k into 4.7k and 15n */
    high = {0.442414351f, -0.1049493f, -0.337465052f, -1.30893186f, 0.680533037f},    /* 3.3k over the 4.9 kHz gyrator */
    low = {0.0102036776f, -0.0140075266f, 0.00380384899f, -1.99491141f, 0.995111307f}, /* 3.3k over the 105 Hz gyrator */
    low_leg = {0.243397224f, -0.438690843f, 0.195293619f, -1.9939366f, 0.994161972f},  /* 22k over those of the tone controls */
    high_leg = {6.59910216f, -6.59910216f, 0.0f, -0.319820433f, 0.0f};
/* 2.2k into two silicon diodes. The op-amps' own ends, 4 V, are left out: the diodes are long flat there. */
static const gp100_circuit_curve_t clip = {0.0f, 0.6025f, 1.8191f, 0.0f, 1.0e3f};

static void set(metal_area_t *metal)
{
    const float feedback = 1.0f + 250.0f * (powf(100.0f, metal->now[DIST] * 0.01f) - 1.0f) * (1.0f / 99.0f); /* over 1k */
    const float corner = feedback * 47.0e-9f; /* with 47p */
    const float turned[GP100_CIRCUIT_POTS] = {metal->now[LOW] * 0.01f, metal->now[HIGH] * 0.01f};
    const float a = powf(10.0f, (metal->now[MID] - 50.0f) * (15.0f / 50.0f / 40.0f));
    const float w = 1.0f / (88200.0f * tanf(3.14159265f / 44100.0f * metal->now[MID_FREQ]));

    metal->gain = gp100_circuit_bilinear((float[3]){1.0f + feedback, corner, 0.0f}, (float[3]){1.0f, corner, 0.0f});
    metal->middle = gp100_circuit_bilinear((float[3]){1.0f, w * a, w * w}, (float[3]){1.0f, w / a, w * w});
    gp100_circuit_mix_set(&metal->mix, turned);
}

static void reset(void *state, const float *knobs)
{
    metal_area_t *metal = state;

    *metal = (metal_area_t){.mix = {.legs = {&low_leg, &high_leg, NULL}, .leg_count = 2u, .pot_ratio = 100.0f / 22.0f}};
    for (size_t i = 0u; i < KNOBS; ++i) {
        metal->now[i] = knobs[i];
    }
    metal->level = gp100_circuit_level(knobs[LEVEL]) * OUTPUT;
    set(metal);
}

static void process(void *state, const float *knobs, float *audio, size_t frame_count, bool on)
{
    metal_area_t *metal = state;
    const size_t sides = gp100_circuit_sides(&metal->follows, &metal->side[0], &metal->side[1], sizeof(metal->side[0]), audio, frame_count);

    (void)on;
    for (size_t start = 0u; start < frame_count; start += GP100_CIRCUIT_RUN) {
        const size_t frames = frame_count - start < GP100_CIRCUIT_RUN ? frame_count - start : GP100_CIRCUIT_RUN;
        float level;

        if (gp100_circuit_follow(metal->now, knobs, KNOBS)) {
            set(metal);
        }
        level = gp100_circuit_level(metal->now[LEVEL]) * OUTPUT;
        for (size_t side = 0u; side < sides; ++side) {
            float *run = &audio[2u * start + side];
            float points[GP100_CIRCUIT_POINTS], branch[GP100_CIRCUIT_RUN * 2u], dry[GP100_CIRCUIT_RUN];

            gp100_circuit_filter(&input, metal->side[side].input, run, frames);
            for (size_t i = 0u; i < frames; ++i) {
                dry[i] = run[2u * i];
            }
            gp100_circuit_filter(&hump, metal->side[side].hump, run, frames);
            gp100_circuit_filter(&hump_top, metal->side[side].hump_top, run, frames);
            for (size_t i = 0u; i < frames; ++i) {
                run[2u * i] += dry[i];
            }
            gp100_circuit_filter(&divider, metal->side[side].divider, run, frames);
            gp100_circuit_filter(&metal->gain, metal->side[side].gain, run, frames);
            gp100_upsample_four_block(&metal->side[side].over.up, run, frames, points);
            gp100_circuit_curve(&clip, points, 4u * frames);
            gp100_decimate_four_block(&metal->side[side].over.down, points, run, frames);
            gp100_circuit_filter(&shelf, metal->side[side].shelf, run, frames);
            for (size_t i = 0u; i < frames; ++i) {
                dry[i] = branch[2u * i] = run[2u * i];
            }
            gp100_circuit_filter(&high, metal->side[side].high, branch, frames);
            gp100_circuit_filter(&low, metal->side[side].low, run, frames);
            for (size_t i = 0u; i < frames; ++i) {
                run[2u * i] += dry[i] + branch[2u * i];
            }
            gp100_circuit_mix(&metal->mix, metal->side[side].mix, run, frames);
            for (size_t i = 0u; i < frames; ++i) {
                run[2u * i] = fminf(fmaxf(run[2u * i], -4.0f), 4.0f);
            }
            gp100_circuit_filter(&metal->middle, metal->side[side].middle, run, frames);
            gp100_circuit_gain(metal->level, (level - metal->level) / (float)frames, run, frames);
        }
        metal->level = level;
    }
    gp100_circuit_copy_side(sides, audio, frame_count);
}

static const gp100_extra_parameter_t parameters[KNOBS] = {
    [DIST] = {"Dist", 0.0f, 100.0f, 60.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [LOW] = {"Low", 0.0f, 100.0f, 50.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [HIGH] = {"High", 0.0f, 100.0f, 50.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [MID] = {"Mid", 0.0f, 100.0f, 50.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [MID_FREQ] = {"MidFreq", 200.0f, 5000.0f, 800.0f, 20.0f, GP100_EXTRA_HZ, 0u, NULL},
    [LEVEL] = {"Level", 0.0f, 100.0f, 50.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL}
};

const gp100_extra_effect_t gp100_extra_metal_area = {
    .id = UINT32_C(0x4f470245), .name = "Boss MT-2 Metal Zone", .short_name = "MT-2",
    .shelf = GP100_EXTRA_DRIVE, .cost = 14u,
    .parameter_count = KNOBS, .parameters = parameters,
    .state_bytes = sizeof(metal_area_t),
    .color = GP100_EXTRA_RGB(74, 76, 84),
    .glyph = {0x4001, 0x6003, 0x5005, 0x4809, 0x4411, 0x4221, 0x4141, 0x4081, 0x4001},
    .reset = reset, .process = process
};
