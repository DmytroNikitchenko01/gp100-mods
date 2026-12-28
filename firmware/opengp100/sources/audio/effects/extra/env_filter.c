#include "audio/effects/extra/extra_effect.h"

#include <math.h>

#include "audio/dsp/knob_follow_internal.h"

/* An envelope filter after the Musitronics Mu-Tron III: a state-variable filter whose two light-dependent resistors follow
 * the loudness. The corner at rest, the top of the sweep, the Q and the times come from the parts in the schematic (1.8 or 4 nF,
 * 220 kOhm beside the photocells, 4.7 uF for the envelope), by way of a circuit model, not from a measured pedal. The gain at
 * a high Peak is held back: the pedal's own is 31 dB. Both sides share one envelope, so the filters move together. */

enum { SENS, PEAK, MODE, RANGE, DRIVE, LEVEL, KNOBS };
enum { MODE_LOW, MODE_BAND, MODE_HIGH };

#define STRIDE 4u /* samples between two settings of the filter */
#define ATTACK 0.01452f       /* 1 - exp(-1 / 1.55 ms) */
#define RELEASE 0.0001026f    /* 221 ms from full to nothing, a straight line as the capacitor's */
#define CELL_LIGHT 0.02242f   /* 4 ms, per STRIDE */
#define CELL_DARK 0.01501f    /* 6 ms */
#define CORNER_LOW 180.9f     /* Hz at rest: 220 kOhm and 4 nF */
#define CORNER_HIGH 401.9f    /* 220 kOhm and 1.8 nF */
#define CLIP 0.4f             /* the output bends towards 1 / sqrt(CLIP) */

typedef struct env_filter {
    float envelope; /* the capacitor, 0 .. 1 */
    float light;    /* the photocells */
    float corner, damping, sens;
    float mix[3];   /* how much of low, band and high pass goes out: the mode, on its way */
    float first[2], second[2];
} env_filter_t;

typedef struct targets {
    float corner, damping, sens, mix[3];
} targets_t;

static targets_t targets_of(const float *knobs)
{
    const float q = 1.78f * powf(9.94f, knobs[PEAK] * 0.01f);
    const float level = powf(10.0f, knobs[LEVEL] * 0.05f);
    const int mode = (int)knobs[MODE];
    targets_t to = {
        .corner = (knobs[RANGE] >= 0.5f ? CORNER_HIGH : CORNER_LOW) * (3.1415927f / 44100.0f),
        .damping = 1.0f / q,
        .sens = powf(10.0f, knobs[SENS] * 0.05f),
        .mix = {0.0f, 0.0f, 0.0f}
    };
    /* The band pass peaks at +9.5 dB with the lowest Q and at +13.5 dB with the highest; the others keep their pass band. */
    to.mix[mode] = level * (mode == MODE_BAND ? 3.0f * powf(q * (1.0f / 1.78f), 0.2f) / q : 1.7f / sqrtf(q));
    return to;
}

static void reset(void *state, const float *knobs)
{
    env_filter_t *filter = state;
    const targets_t to = targets_of(knobs);
    *filter = (env_filter_t){.light = knobs[DRIVE] >= 0.5f ? 1.0f : 0.0f, .corner = to.corner, .damping = to.damping,
                             .sens = to.sens, .mix = {to.mix[0], to.mix[1], to.mix[2]}};
}

static void process(void *state, const float *knobs, float *audio, size_t frame_count, bool on)
{
    env_filter_t *filter = state;
    const targets_t to = targets_of(knobs);
    const bool down = knobs[DRIVE] >= 0.5f;

    (void)on;
    for (size_t start = 0u; start < frame_count; start += STRIDE) {
        const size_t frames = frame_count - start < STRIDE ? frame_count - start : STRIDE;
        const float per_frame = 1.0f / (float)frames;
        float mix[3], slope[3];

        filter->corner = gp100_knob_follow(filter->corner, to.corner);
        filter->damping = gp100_knob_follow(filter->damping, to.damping);
        filter->sens = gp100_knob_follow(filter->sens, to.sens);
        for (size_t k = 0u; k < 3u; ++k) {
            mix[k] = filter->mix[k];
            filter->mix[k] = gp100_knob_follow(filter->mix[k], to.mix[k]);
            slope[k] = (filter->mix[k] - mix[k]) * per_frame;
        }

        float envelope = filter->envelope;
        for (size_t i = start; i < start + frames; ++i) {
            float loudness = 0.5f * fabsf(audio[2u * i] + audio[2u * i + 1u]) * filter->sens;
            loudness = loudness > 1.0f ? 1.0f : loudness;
            envelope = loudness > envelope ? envelope + ATTACK * (loudness - envelope) : envelope - RELEASE;
            envelope = envelope > 0.0f ? envelope : 0.0f;
        }
        filter->envelope = envelope;
        const float lamp = down ? 1.0f - envelope : envelope;
        filter->light += (lamp > filter->light ? CELL_LIGHT : CELL_DARK) * (lamp - filter->light);

        /* The photocell's resistance falls with the 0.933rd power of its light (fitted with a root); beside the 220 kOhm
         * that gives 16.7 times the resting corner at full light: 3.0 or 6.7 kHz. */
        const float light = filter->light;
        const float x = filter->corner * (1.0f + 15.7f * light * (1.3583f - 0.6877f * sqrtf(light) + 0.3294f * light));
        const float x2 = x * x;
        const float g = x * (1.0f + x2 * (0.3333333f + x2 * (0.1333333f + x2 * 0.0539683f))); /* tan x */
        const float damping = filter->damping;
        const float a1 = 1.0f / (1.0f + g * (g + damping));

        for (size_t side = 0u; side < 2u; ++side) {
            float first = filter->first[side], second = filter->second[side];
            float m0 = mix[0], m1 = mix[1], m2 = mix[2];
            for (size_t i = start; i < start + frames; ++i) {
                const float in = audio[2u * i + side];
                const float high = (in - (g + damping) * first - second) * a1;
                const float band = g * high + first;
                const float low = g * band + second;
                first = g * high + band;
                second = g * band + low;
                m0 += slope[0];
                m1 += slope[1];
                m2 += slope[2];
                const float out = m0 * low + m1 * band + m2 * high;
                audio[2u * i + side] = out / sqrtf(1.0f + CLIP * out * out);
            }
            filter->first[side] = first;
            filter->second[side] = second;
        }
    }
}

static const char *const modes[] = {"LP", "BP", "HP"};
static const char *const ranges[] = {"Low", "High"};
static const char *const drives[] = {"Up", "Down"};
static const gp100_extra_parameter_t parameters[KNOBS] = {
    [SENS] = {"Sens", -18.0f, 31.0f, 0.0f, 0.0f, GP100_EXTRA_DB, 0u, NULL},
    [PEAK] = {"Peak", 0.0f, 100.0f, 40.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [MODE] = {"Mode", 0.0f, 2.0f, 1.0f, 0.0f, GP100_EXTRA_LIST, 0u, modes},
    [RANGE] = {"Range", 0.0f, 1.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, ranges},
    [DRIVE] = {"Drive", 0.0f, 1.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, drives},
    [LEVEL] = {"Level", -12.0f, 12.0f, 0.0f, 0.0f, GP100_EXTRA_DB, 0u, NULL}
};

const gp100_extra_effect_t gp100_extra_env_filter = {
    .id = UINT32_C(0x4f470234), .name = "Mu-Tron III", .short_name = "MuTrn",
    .shelf = GP100_EXTRA_WAH, .cost = 4u,
    .parameter_count = KNOBS, .parameters = parameters,
    .state_bytes = sizeof(env_filter_t),
    .color = GP100_EXTRA_RGB(120, 128, 140),
    .glyph = {0x0080, 0x01C0, 0x0140, 0x0360, 0x0220, 0x0630, 0x0C18, 0x780F, 0x0000},
    .reset = reset, .process = process
};
