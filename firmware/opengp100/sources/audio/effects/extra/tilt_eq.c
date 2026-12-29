#include "audio/effects/extra/extra_effect.h"

#include <math.h>

#include "audio/dsp/knob_follow_internal.h"
#include "audio/dsp/knob_ramp_internal.h"

/* One knob from dark to bright: the lows go down by as much as the highs go up, around a middle that stays where it is, so the
 * loudness hardly moves. The idea is that of the Tonelux Tilt (650 Hz, 6 dB each way); the filter, one pole and one zero, is ours.
 * With Tilt and Level at 0 the sound passes unchanged, bit for bit. */

enum { TILT, PIVOT, LEVEL, KNOBS };

typedef struct tilt_eq {
    float now[KNOBS];
    float direct, low; /* the output is direct * input + low * (the input through a low-pass) */
    float pole;
    float level;
    float memory[2];
} tilt_eq_t;

/* H(s) = (A s + 1) / (s + A), s in units of the pivot: 1 / A at the bottom, 1 at the pivot, A at the top. */
static void set_filter(tilt_eq_t *eq)
{
    const float a = powf(10.0f, eq->now[TILT] * 0.05f);
    const float g = a * tanf(3.14159265f / 44100.0f * eq->now[PIVOT]);

    eq->direct = a;
    eq->low = 1.0f / a - a;
    eq->pole = g / (1.0f + g);
}

static void reset(void *state, const float *knobs)
{
    tilt_eq_t *eq = state;

    *eq = (tilt_eq_t){.now = {knobs[TILT], knobs[PIVOT], knobs[LEVEL]}, .level = powf(10.0f, knobs[LEVEL] * 0.05f)};
    set_filter(eq);
}

static void process(void *state, const float *knobs, float *audio, size_t frame_count, bool on)
{
    tilt_eq_t *eq = state;
    const float level = gp100_gain_follow(eq->level, powf(10.0f, knobs[LEVEL] * 0.05f));
    const float level_step = (level - eq->level) / (float)frame_count;
    float gain = eq->level;

    (void)on;
    for (size_t start = 0u; start < frame_count;) {
        const float direct_before = eq->direct, low_before = eq->low;
        size_t end;

        if (eq->now[TILT] != knobs[TILT] || eq->now[PIVOT] != knobs[PIVOT]) {
            eq->now[TILT] = gp100_knob_follow(eq->now[TILT], knobs[TILT]);
            eq->now[PIVOT] = gp100_knob_follow(eq->now[PIVOT], knobs[PIVOT]);
            set_filter(eq);
        }
        end = gp100_knob_run_end(start, frame_count, eq->now[TILT] != knobs[TILT] || eq->now[PIVOT] != knobs[PIVOT]);
        /* the gains go straight from one step of the knobs to the next */
        gp100_gain_ramp_t direct_ramp = gp100_gain_ramp(direct_before, eq->direct, end - start);
        gp100_gain_ramp_t low_ramp = gp100_gain_ramp(low_before, eq->low, end - start);
        for (size_t i = start; i < end; ++i) {
            const float direct = gp100_gain_ramp_next(&direct_ramp), high_cut = gp100_gain_ramp_next(&low_ramp);

            gain += level_step;
            for (size_t side = 0u; side < 2u; ++side) {
                const float in = audio[2u * i + side];
                const float step = (in - eq->memory[side]) * eq->pole;
                const float low = eq->memory[side] + step;

                eq->memory[side] = low + step;
                audio[2u * i + side] = (direct * in + high_cut * low) * gain;
            }
        }
        start = end;
    }
    eq->level = level;
}

static const gp100_extra_parameter_t parameters[KNOBS] = {
    [TILT] = {"Tilt", -12.0f, 12.0f, 0.0f, 0.0f, GP100_EXTRA_DB, 0u, NULL},
    [PIVOT] = {"Pivot", 200.0f, 2000.0f, 650.0f, 10.0f, GP100_EXTRA_HZ, 0u, NULL},
    [LEVEL] = {"Level", -12.0f, 12.0f, 0.0f, 0.0f, GP100_EXTRA_DB, 0u, NULL}
};

const gp100_extra_effect_t gp100_extra_tilt_eq = {
    .id = UINT32_C(0x4f470231), .name = "Tilt EQ", .short_name = "Tilt",
    .shelf = GP100_EXTRA_TONE, .cost = 2u,
    .parameter_count = KNOBS, .parameters = parameters,
    .state_bytes = sizeof(tilt_eq_t),
    .color = GP100_EXTRA_RGB(96, 150, 120),
    .glyph = {0x0003, 0x000C, 0x0030, 0x00C0, 0x0380, 0x0D80, 0x31C0, 0x43E0, 0x07F0},
    .reset = reset, .process = process
};
