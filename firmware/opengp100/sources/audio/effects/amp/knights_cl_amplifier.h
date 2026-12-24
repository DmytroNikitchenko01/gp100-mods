#ifndef GP100_KNIGHTS_CL_AMPLIFIER_H
#define GP100_KNIGHTS_CL_AMPLIFIER_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "clean_stage_internal.h"

typedef struct gp100_knights_cl_filter
{
    float x[3], y[3];
} gp100_knights_cl_filter_t;

/* All zero (memset) is a stage at rest. */
typedef struct gp100_knights_stage
{
    gp100_upsample_four_t upsampler;
    gp100_fir40_ring_t history;
} gp100_knights_stage_t;

typedef struct gp100_knights_cl_amplifier
{
    gp100_knights_cl_filter_t voicing[3];
    gp100_knights_cl_filter_t gain_filter;
    gp100_knights_cl_filter_t tone_filter;
    gp100_knights_stage_t power_stage;
    float gain, gain_target;
    float volume, volume_target;
    float bass, bass_target;
    float middle, middle_target;
    float treble, treble_target;
    bool configured;
} gp100_knights_cl_amplifier_t;

bool gp100_knights_cl_amplifier_reset(
    gp100_knights_cl_amplifier_t *amplifier, uint8_t gain, uint8_t volume,
    uint8_t bass, uint8_t middle, uint8_t treble);

bool gp100_knights_cl_amplifier_process(
    gp100_knights_cl_amplifier_t *amplifier, uint8_t gain, uint8_t volume,
    uint8_t bass, uint8_t middle, uint8_t treble, float *interleaved_stereo,
    size_t frame_count, bool enabled);

#endif
