#ifndef GP100_BAD_KT_OD_AMPLIFIER_H
#define GP100_BAD_KT_OD_AMPLIFIER_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "audio/dsp/decimation8_internal.h"

typedef struct gp100_bad_kt_od_filter
{
    float x[3];
    float y[3];
} gp100_bad_kt_od_filter_t;

typedef struct gp100_bad_kt_od_amplifier
{
    gp100_bad_kt_od_filter_t input_filter[2];
    gp100_bad_kt_od_filter_t edge_filter;
    gp100_bad_kt_od_filter_t tone_filter;
    gp100_bad_kt_od_filter_t output_filter[3];
    gp100_bad_kt_od_filter_t presence_filter;
    float interpolation_history[4];
    gp100_fir40_ring_t reconstruction_history;
    float gain;
    float gain_target;
    float presence;
    float master;
    float master_target;
    float bass;
    float bass_target;
    float edge;
    float edge_target;
    float treble;
    float treble_target;
    float presence_b0, presence_a1; /* on the way to PRESENCE */
    bool configured;
} gp100_bad_kt_od_amplifier_t;

bool gp100_bad_kt_od_amplifier_reset(
    gp100_bad_kt_od_amplifier_t *amplifier, uint8_t gain, uint8_t presence,
    uint8_t master, uint8_t bass, uint8_t edge, uint8_t treble);

bool gp100_bad_kt_od_amplifier_process(
    gp100_bad_kt_od_amplifier_t *amplifier, uint8_t gain, uint8_t presence,
    uint8_t master, uint8_t bass, uint8_t edge, uint8_t treble,
    float *interleaved_stereo, size_t frame_count, bool enabled);

#endif
