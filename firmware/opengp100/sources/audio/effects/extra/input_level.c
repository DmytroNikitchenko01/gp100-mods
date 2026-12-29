#include "audio/effects/extra/extra_effect.h"

#include <math.h>

/* Global > I/O > input gain as a block, so that a preset can have its own: put it first in the chain. The same range and, like
 * there, what gets louder than full scale is cut off. It adds to the global one. At 0 dB nothing changes, bit for bit. */

enum { GAIN, KNOBS };

typedef struct input_level {
    float knob, gain;
} input_level_t;

static void reset(void *state, const float *knobs)
{
    *(input_level_t *)state = (input_level_t){knobs[GAIN], powf(10.0f, knobs[GAIN] * 0.05f)};
}

static float limited(float sample)
{
    return sample > 1.0f ? 1.0f : sample < -1.0f ? -1.0f : sample;
}

static void process(void *state, const float *knobs, float *audio, size_t frame_count, bool on)
{
    input_level_t *level = state;
    const float target = knobs[GAIN] == level->knob ? level->gain : powf(10.0f, knobs[GAIN] * 0.05f);
    const float step = (target - level->gain) / (float)frame_count;
    float gain = level->gain;

    (void)on;
    level->knob = knobs[GAIN];
    level->gain = target;
    if (gain == 1.0f && target == 1.0f) {
        return;
    }
    for (size_t i = 0u; i < frame_count; ++i) {
        gain += step;
        audio[2u * i] = limited(audio[2u * i] * gain);
        audio[2u * i + 1u] = limited(audio[2u * i + 1u] * gain);
    }
}

static const gp100_extra_parameter_t parameters[KNOBS] = {
    [GAIN] = {"Gain", -20.0f, 20.0f, 0.0f, 0.0f, GP100_EXTRA_DB, 0u, NULL}
};

const gp100_extra_effect_t gp100_extra_input_level = {
    .id = UINT32_C(0x4f470238), .name = "Input Level", .short_name = "Input",
    .shelf = GP100_EXTRA_DYNAMICS, .cost = 1u,
    .parameter_count = KNOBS, .parameters = parameters,
    .state_bytes = sizeof(input_level_t),
    .color = GP100_EXTRA_RGB(110, 140, 190),
    .glyph = {0x0003, 0x0003, 0x001B, 0x001B, 0x00DB, 0x00DB, 0x06DB, 0x06DB, 0x36DB},
    .reset = reset, .process = process
};
