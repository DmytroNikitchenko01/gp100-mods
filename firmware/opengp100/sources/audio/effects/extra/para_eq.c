#include "audio/effects/extra/extra_effect.h"

#include <math.h>

#include "audio/dsp/knob_follow_internal.h"
#include "audio/dsp/knob_ramp_internal.h"

/* A parametric equalizer: a low cut, one bell and a high cut, 12 dB per octave each, for when three fixed tone knobs miss the spot.
 * Nothing is modelled on a device. All three are the same trapezoidal state-variable filter with other output weights; the bell
 * has the shape of the usual cookbook peaking filter. A cut at the end of its range (20 Hz, 20 kHz) and a Gain of 0 dB are off,
 * and with everything off and Level at 0 the sound passes unchanged, bit for bit. */

enum { LOW_CUT, HIGH_CUT, FREQ, GAIN, WIDTH, LEVEL, KNOBS };
enum { BANDS = 3 };

#define LOW_CUT_OFF 20.0f
#define HIGH_CUT_OFF 20000.0f
#define FADE_STEP (1.0f / 256.0f) /* a filter that is switched on or off fades over 6 ms */
#define BUTTERWORTH 1.41421356f

typedef struct band {
    float a1, a2, a3;    /* the filter */
    float m0, m1, m2;    /* what it gives of its input, its band-pass and its low-pass */
    float amount;        /* 0 = off, 1 = on */
    float memory[2][2];
} band_t;

typedef struct para_eq {
    float now[KNOBS]; /* the knobs on their way to where they were turned */
    float level;
    band_t band[BANDS];
} para_eq_t;

static void set_band(band_t *band, float hz, float damping)
{
    const float g = tanf(3.14159265f / 44100.0f * hz);

    band->a1 = 1.0f / (1.0f + g * (g + damping));
    band->a2 = g * band->a1;
    band->a3 = g * band->a2;
}

static void set_low_cut(para_eq_t *eq)
{
    band_t *band = &eq->band[0];
    set_band(band, eq->now[LOW_CUT], BUTTERWORTH);
    band->m0 = 1.0f;
    band->m1 = -BUTTERWORTH;
    band->m2 = -1.0f;
}

static void set_bell(para_eq_t *eq)
{
    band_t *band = &eq->band[1];
    const float a = powf(10.0f, eq->now[GAIN] * 0.025f);
    const float damping = 1.0f / (eq->now[WIDTH] * a);
    set_band(band, eq->now[FREQ], damping);
    band->m0 = 1.0f;
    band->m1 = damping * (a * a - 1.0f);
    band->m2 = 0.0f;
}

static void set_high_cut(para_eq_t *eq)
{
    band_t *band = &eq->band[2];
    set_band(band, eq->now[HIGH_CUT], BUTTERWORTH);
    band->m0 = 0.0f;
    band->m1 = 0.0f;
    band->m2 = 1.0f;
}

static bool wanted(const float *knobs, size_t band)
{
    return band == 0u ? knobs[LOW_CUT] > LOW_CUT_OFF : band == 1u ? knobs[GAIN] != 0.0f : knobs[HIGH_CUT] < HIGH_CUT_OFF;
}

static void reset(void *state, const float *knobs)
{
    para_eq_t *eq = state;
    size_t i;

    *eq = (para_eq_t){0};
    for (i = 0u; i < KNOBS; ++i) {
        eq->now[i] = knobs[i];
    }
    eq->level = powf(10.0f, knobs[LEVEL] * 0.05f);
    set_low_cut(eq);
    set_bell(eq);
    set_high_cut(eq);
    for (i = 0u; i < BANDS; ++i) {
        eq->band[i].amount = wanted(knobs, i) ? 1.0f : 0.0f;
    }
}

static __attribute__((noinline)) void run_band(band_t *band, bool on, float *audio, size_t frames)
{
    const float target = on ? 1.0f : 0.0f;

    if (!on && band->amount == 0.0f) {
        return;
    }
    for (size_t side = 0u; side < 2u; ++side) {
        float ic1 = band->memory[side][0], ic2 = band->memory[side][1], amount = band->amount;

        for (size_t i = 0u; i < frames; ++i) {
            const float in = audio[2u * i + side];
            const float v3 = in - ic2;
            const float v1 = band->a1 * ic1 + band->a2 * v3;
            const float v2 = ic2 + band->a2 * ic1 + band->a3 * v3;
            const float out = band->m0 * in + band->m1 * v1 + band->m2 * v2;

            ic1 = 2.0f * v1 - ic1;
            ic2 = 2.0f * v2 - ic2;
            if (amount != target) {
                amount = on ? fminf(amount + FADE_STEP, 1.0f) : fmaxf(amount - FADE_STEP, 0.0f);
            }
            audio[2u * i + side] = in + amount * (out - in);
        }
        band->memory[side][0] = ic1;
        band->memory[side][1] = ic2;
        if (side == 1u) {
            band->amount = amount;
        }
    }
    if (band->amount == 0.0f) {
        band->memory[0][0] = band->memory[0][1] = band->memory[1][0] = band->memory[1][1] = 0.0f;
    }
}

/* One step of a knob; whether it moved. */
static bool follow(para_eq_t *eq, const float *knobs, size_t knob)
{
    if (eq->now[knob] == knobs[knob]) {
        return false;
    }
    eq->now[knob] = gp100_knob_follow(eq->now[knob], knobs[knob]);
    return true;
}

static void process(void *state, const float *knobs, float *audio, size_t frame_count, bool on)
{
    para_eq_t *eq = state;
    const float level = gp100_gain_follow(eq->level, powf(10.0f, knobs[LEVEL] * 0.05f));

    (void)on;
    for (size_t start = 0u; start < frame_count;) {
        bool moving;
        size_t end;

        if (follow(eq, knobs, LOW_CUT)) {
            set_low_cut(eq);
        }
        if (follow(eq, knobs, HIGH_CUT)) {
            set_high_cut(eq);
        }
        moving = follow(eq, knobs, FREQ);
        moving = follow(eq, knobs, GAIN) || moving;
        moving = follow(eq, knobs, WIDTH) || moving;
        if (moving) {
            set_bell(eq);
        }
        moving = false;
        for (size_t i = 0u; i < LEVEL; ++i) {
            moving = moving || eq->now[i] != knobs[i];
        }
        end = gp100_knob_run_end(start, frame_count, moving);
        for (size_t i = 0u; i < BANDS; ++i) {
            run_band(&eq->band[i], wanted(knobs, i), &audio[2u * start], end - start);
        }
        start = end;
    }
    if (eq->level != 1.0f || level != 1.0f) {
        const float step = (level - eq->level) / (float)frame_count;
        float gain = eq->level;

        for (size_t i = 0u; i < frame_count; ++i) {
            gain += step;
            audio[2u * i] *= gain;
            audio[2u * i + 1u] *= gain;
        }
        eq->level = level;
    }
}

static const gp100_extra_parameter_t parameters[KNOBS] = {
    [LOW_CUT] = {"Low Cut", LOW_CUT_OFF, 500.0f, LOW_CUT_OFF, 5.0f, GP100_EXTRA_HZ, 0u, NULL},
    [HIGH_CUT] = {"Hi Cut", 1000.0f, HIGH_CUT_OFF, HIGH_CUT_OFF, 200.0f, GP100_EXTRA_HZ, 0u, NULL},
    [FREQ] = {"Freq", 40.0f, 8000.0f, 800.0f, 20.0f, GP100_EXTRA_HZ, 0u, NULL},
    [GAIN] = {"Gain", -15.0f, 15.0f, 0.0f, 0.0f, GP100_EXTRA_DB, 0u, NULL},
    [WIDTH] = {"Q", 0.3f, 8.0f, 1.0f, 0.1f, GP100_EXTRA_NUMBER, 0u, NULL},
    [LEVEL] = {"Level", -12.0f, 12.0f, 0.0f, 0.0f, GP100_EXTRA_DB, 0u, NULL}
};

const gp100_extra_effect_t gp100_extra_para_eq = {
    .id = UINT32_C(0x4f470230), .name = "Parametric EQ", .short_name = "ParEQ",
    .shelf = GP100_EXTRA_TONE, .cost = 4u,
    .parameter_count = KNOBS, .parameters = parameters,
    .state_bytes = sizeof(para_eq_t),
    .color = GP100_EXTRA_RGB(70, 130, 170),
    .glyph = {0x0080, 0x0140, 0x0220, 0x0220, 0x0410, 0x3C1E, 0x4001, 0x4001, 0x0000},
    .reset = reset, .process = process
};
