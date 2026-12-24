#ifndef GP100_MESS2C1_AMPLIFIER_H
#define GP100_MESS2C1_AMPLIFIER_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "audio/dsp/clip_stage.h"

typedef struct gp100_mess2c1_filter
{
    float x[3], y[3];
} gp100_mess2c1_filter_t;

typedef struct gp100_mess2c1_amplifier
{
    gp100_mess2c1_filter_t input_filter;
    gp100_mess2c1_filter_t anti_alias_filter;
    gp100_mess2c1_filter_t tone_filter;
    gp100_mess2c1_filter_t gain_filter;
    gp100_mess2c1_filter_t presence_filter;
    gp100_clip_stage_t clip_stage;
    float direct_current; /* follows the mean of the clipped signal (8 Hz) and is taken off it */
    float gain, gain_target;
    float presence;
    float master, master_target;
    float bass, bass_target;
    float middle, middle_target;
    float treble, treble_target;
    bool configured;
} gp100_mess2c1_amplifier_t;

bool gp100_mess2c1_amplifier_reset(
    gp100_mess2c1_amplifier_t *amplifier, uint8_t gain, uint8_t presence,
    uint8_t master, uint8_t bass, uint8_t middle, uint8_t treble);

bool gp100_mess2c1_amplifier_process(
    gp100_mess2c1_amplifier_t *amplifier, uint8_t gain, uint8_t presence,
    uint8_t master, uint8_t bass, uint8_t middle, uint8_t treble,
    float *interleaved_stereo, size_t frame_count, bool enabled);

#endif
