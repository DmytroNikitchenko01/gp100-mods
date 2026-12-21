#ifndef GP100_UK900_AMPLIFIER_H
#define GP100_UK900_AMPLIFIER_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "audio/dsp/decimation8_internal.h"

typedef struct gp100_uk900_filter
{
    float x[3];
    float y[3];
} gp100_uk900_filter_t;

typedef struct gp100_uk900_amplifier
{
    gp100_uk900_filter_t input_filter;
    gp100_uk900_filter_t reconstruction_filter;
    gp100_uk900_filter_t tone_filter;
    gp100_uk900_filter_t presence_filter;
    float input_history[5];
    gp100_fir40_ring_t nonlinear_history;
    float gain, gain_target;
    float presence, presence_target;
    float master, master_target;
    float bass, bass_target;
    float middle, middle_target;
    float treble, treble_target;
    bool configured;
} gp100_uk900_amplifier_t;

bool gp100_uk900_amplifier_reset(gp100_uk900_amplifier_t *amplifier,
                                      uint8_t gain, uint8_t presence,
                                      uint8_t master, uint8_t bass,
                                      uint8_t middle, uint8_t treble);

bool gp100_uk900_amplifier_process(gp100_uk900_amplifier_t *amplifier,
                                        uint8_t gain, uint8_t presence,
                                        uint8_t master, uint8_t bass,
                                        uint8_t middle, uint8_t treble,
                                        float *interleaved_stereo,
                                        size_t frame_count, bool enabled);

#endif
