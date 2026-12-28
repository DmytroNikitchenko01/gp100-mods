#include "audio/effects/extra/extra_effect.h"

#include <math.h>

#include "audio/effects/extra/circuit.h"

/* After the Foxx Tone Machine: a transistor splits the sound into a copy and its mirror image, two germanium diodes take the
 * lower of the two, which doubles the pitch, and a transistor with 35 dB of gain drives it into a germanium clipper. Octave off leaves
 * one diode, which passes the whole wave: the plain fuzz. The octave is clearest on one note above the 12th fret; chords growl. Mid Fat is the
 * usual change of the tone control's 3.3n to 18n, which fills its hole at 800 Hz. */

enum { FUZZ, TONE, OCTAVE, MIDDLE, LEVEL, KNOBS };

#define OUTPUT 0.9f

typedef struct octave_fuzz {
    float now[KNOBS];
    float level;
    gp100_circuit_filter_t tone;
    struct {
        float input[2], tone[2], dc[2];
        float blocked, bias, base;
        gp100_circuit_over_t over;
    } side[2];
    bool follows; /* gp100_circuit_sides */
} octave_fuzz_t;

static const gp100_circuit_filter_t
    input = {27.8285399f, -55.6570798f, 27.8285399f, -1.98767831f, 0.987827394f}, /* the first two transistors: x 28, 86 Hz, Q 1 */
    dc_block = {0.9985f, -0.9985f, 0.0f, -0.997f, 0.0f};
static void set(octave_fuzz_t *box)
{
    const float x = box->now[TONE] * 0.01f, load = 42.0e3f;
    const float c1 = (3.3f + 14.7f * box->now[MIDDLE]) * 1.0e-9f, c2 = 47.0e-9f, r1 = 22.0e3f;
    const float upper = 50.0e3f * (1.0f - x), lower = 4.7e3f + 50.0e3f * x;
    const float q = r1 + lower, m = c2 * r1 * lower, e = c1 * upper;

    /* c1 and the pot's upper part to the output; r1, c2 to ground and the lower part; the next stage's 42k */
    box->tone = gp100_circuit_bilinear(
        (float[3]){1.0f, c1 * (q + upper), c1 * m},
        (float[3]){1.0f + q / load, c1 * q + c2 * r1 + e + (m + q * e) / load, c1 * m + c2 * r1 * e + m * e / load});
}

/* What the Fuzz pot, 220 ohms at its foot, leaves for the third transistor (13.6k of bias resistors). */
static float sustain(float knob)
{
    const float lower = 0.22f + 0.5f * knob;
    const float loaded = lower * 13.6f / (lower + 13.6f);

    return loaded / (loaded + 50.0f - 0.5f * knob);
}

static void reset(void *state, const float *knobs)
{
    octave_fuzz_t *box = state;

    *box = (octave_fuzz_t){0};
    for (size_t i = 0u; i < KNOBS; ++i) {
        box->now[i] = knobs[i];
    }
    box->level = gp100_circuit_level(knobs[LEVEL]) * OUTPUT;
    set(box);
}

/* The mean size of the straight line from a to b. */
static inline float mean_size(float a, float b)
{
    const float sizes = fabsf(a) + fabsf(b);

    return a * b >= 0.0f ? 0.5f * sizes : (a * a + b * b) / (2.0f * sizes);
}

/* From the first two transistors, which end at about 2.3 V, to the germanium pair behind the third. Both diodes of the octave: -|v|, its
 * corner rounded by 0.1 V. One: the wave itself, as far as the 100k that feeds the diode can follow it. The third transistor's emitter
 * capacitor holds its mean current, so a loud signal moves its bias and the pulses that come out get narrow: `bias`. The last
 * clip is averaged along the line between two samples, as in gp100_circuit_curve. */
static inline __attribute__((always_inline)) void run_fuzz(octave_fuzz_t *box, size_t side, float *points, size_t count, float both)
{
    const float one = 1.0f - both;
    const float gain = sustain(box->now[FUZZ]);
    float previous = gp100_circuit_soft(points[0], 2.5f, 2.1f);
    float blocked = box->side[side].blocked, bias = box->side[side].bias;
    float u = box->side[side].base, root = sqrtf(1.0f + u * u);

    for (size_t i = 0u; i < count; ++i) {
        const float v = gp100_circuit_soft(points[i + 1u], 2.5f, 2.1f);
        float lower = 0.0f, base, next_u, next_root;

        if (both != 0.0f) {
            const float size = mean_size(previous, v);
            lower = -both * (size < 0.2f ? 2.5f * size * size : size - 0.1f);
        }
        if (one != 0.0f) {
            lower += one * gp100_circuit_soft(0.45f * (previous + v), 1.1f, 1.45f);
        }
        previous = v;
        blocked += 0.0002f * (lower - blocked); /* 5.6 Hz: 10u into the pot */
        base = (lower - blocked) * gain - bias;
        /* mA, near 0.196 (e^(base / 26 mV) - 1), into 10u beside 1k */
        bias += 5.67e-4f * ((base > 0.0f ? base * (7.6f + 310.0f * base) : fmaxf(7.6f * base, -0.196f)) - bias);
        next_u = base * 166.43f;
        next_root = sqrtf(1.0f + next_u * next_u);
        points[i] = -0.1585f * (u + next_u) / (root + next_root);
        u = next_u;
        root = next_root;
    }
    box->side[side].blocked = blocked;
    box->side[side].bias = bias;
    box->side[side].base = u;
}

static __attribute__((noinline)) void fuzz(octave_fuzz_t *box, size_t side, float *points, size_t count)
{
    if (box->now[OCTAVE] == 1.0f) {
        run_fuzz(box, side, points, count, 1.0f);
    } else if (box->now[OCTAVE] == 0.0f) {
        run_fuzz(box, side, points, count, 0.0f);
    } else { /* while the switch glides */
        run_fuzz(box, side, points, count, box->now[OCTAVE]);
    }
}

static void process(void *state, const float *knobs, float *audio, size_t frame_count, bool on)
{
    octave_fuzz_t *box = state;
    const size_t sides = gp100_circuit_sides(&box->follows, &box->side[0], &box->side[1], sizeof(box->side[0]), audio, frame_count);

    (void)on;
    for (size_t start = 0u; start < frame_count; start += GP100_CIRCUIT_RUN) {
        const size_t frames = frame_count - start < GP100_CIRCUIT_RUN ? frame_count - start : GP100_CIRCUIT_RUN;
        float level;

        if (gp100_circuit_follow(box->now, knobs, KNOBS)) {
            set(box);
        }
        level = gp100_circuit_level(box->now[LEVEL]) * OUTPUT;
        for (size_t side = 0u; side < sides; ++side) {
            float *run = &audio[2u * start + side];
            float points[GP100_CIRCUIT_POINTS];

            gp100_circuit_filter(&input, box->side[side].input, run, frames);
            gp100_upsample_four_block(&box->side[side].over.up, run, frames, points);
            fuzz(box, side, points, 4u * frames);
            gp100_decimate_four_block(&box->side[side].over.down, points, run, frames);
            gp100_circuit_filter(&box->tone, box->side[side].tone, run, frames);
            gp100_circuit_filter(&dc_block, box->side[side].dc, run, frames);
            gp100_circuit_gain(box->level * 6.3f, (level - box->level) * 6.3f / (float)frames, run, frames);
        }
        box->level = level;
    }
    gp100_circuit_copy_side(sides, audio, frame_count);
}

static const char *const middles[] = {"Stock", "Fat"};
static const gp100_extra_parameter_t parameters[KNOBS] = {
    [FUZZ] = {"Fuzz", 0.0f, 100.0f, 70.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [TONE] = {"Tone", 0.0f, 100.0f, 50.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [OCTAVE] = {"Octave", 0.0f, 1.0f, 1.0f, 0.0f, GP100_EXTRA_LIST, 0u, NULL},
    [MIDDLE] = {"Mid", 0.0f, 1.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, middles},
    [LEVEL] = {"Level", 0.0f, 100.0f, 50.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL}
};

const gp100_extra_effect_t gp100_extra_octave_fuzz = {
    .id = UINT32_C(0x4f470240), .name = "Foxx Tone Machine", .short_name = "FoxxT",
    .shelf = GP100_EXTRA_DRIVE, .cost = 15u,
    .parameter_count = KNOBS, .parameters = parameters,
    .state_bytes = sizeof(octave_fuzz_t),
    .color = GP100_EXTRA_RGB(190, 60, 50),
    .glyph = {0x4001, 0x6003, 0x7007, 0x3FFE, 0x399E, 0x3FFE, 0x1FFC, 0x07F0, 0x01C0},
    .reset = reset, .process = process
};
