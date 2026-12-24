#ifndef GP100_MATCH_CL_AMPLIFIER_H
#define GP100_MATCH_CL_AMPLIFIER_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "audio/dsp/decimation8_internal.h"
#include "clean_stage_internal.h"

typedef struct gp100_match_cl_filter
{
    float x[3];
    float y[3];
} gp100_match_cl_filter_t;

typedef struct gp100_match_cl_amplifier
{
    gp100_match_cl_filter_t input_filter;
    gp100_match_cl_filter_t bass_filter;
    gp100_match_cl_filter_t middle_filter;
    gp100_match_cl_filter_t tone_filter;
    gp100_match_cl_filter_t presence_filter;
    float interpolation_history[4];  /* Matchless CL */
    gp100_upsample_four_t upsampler; /* Matchless OD */
    float last_rise[3];              /* Matchless OD: roots at the last point, less 1 */
    gp100_fir40_ring_t reconstruction_history;
    float gain, gain_target;
    float master, master_target;
    float presence, presence_target;
    float bass, bass_target;
    float middle, middle_target;
    float treble, treble_target;
    bool configured;
} gp100_match_cl_amplifier_t;

bool gp100_match_cl_amplifier_reset(
    gp100_match_cl_amplifier_t *amplifier, uint8_t gain, uint8_t presence,
    uint8_t master, uint8_t bass, uint8_t middle, uint8_t treble);

bool gp100_match_cl_amplifier_process(
    gp100_match_cl_amplifier_t *amplifier, uint8_t gain, uint8_t presence,
    uint8_t master, uint8_t bass, uint8_t middle, uint8_t treble,
    float *interleaved_stereo, size_t frame_count, bool enabled);

#endif
