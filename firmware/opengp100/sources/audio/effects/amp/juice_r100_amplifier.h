#ifndef GP100_JUICE_R100_AMPLIFIER_H
#define GP100_JUICE_R100_AMPLIFIER_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "audio/effects/amp/precise_tone.h"
#include "audio/effects/amp/smooth_tube.h"

typedef struct gp100_juice_r100_filter
{
    float x[3];
    float y[3];
} gp100_juice_r100_filter_t;

typedef struct gp100_juice_r100_amplifier
{
    gp100_juice_r100_filter_t input_filter[3];
    gp100_precise_tone_state_t tone_filter;
    gp100_smooth_tube_t tube;
    float gain, gain_target;
    float master, master_target;
    float bass, bass_target;
    float middle, middle_target;
    float treble, treble_target;
    bool configured;
} gp100_juice_r100_amplifier_t;

bool gp100_juice_r100_amplifier_reset(
    gp100_juice_r100_amplifier_t *amplifier, uint8_t gain, uint8_t master,
    uint8_t bass, uint8_t middle, uint8_t treble);

bool gp100_juice_r100_amplifier_process(
    gp100_juice_r100_amplifier_t *amplifier, uint8_t gain, uint8_t master,
    uint8_t bass, uint8_t middle, uint8_t treble, float *interleaved_stereo,
    size_t frame_count, bool enabled);

#endif
