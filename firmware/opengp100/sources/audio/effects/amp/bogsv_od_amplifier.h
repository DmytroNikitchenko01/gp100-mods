#ifndef GP100_BOGSV_OD_AMPLIFIER_H
#define GP100_BOGSV_OD_AMPLIFIER_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "clean_stage_internal.h"

typedef struct gp100_bogsv_od_filter
{
    float x[3], y[3];
} gp100_bogsv_od_filter_t;
typedef struct gp100_bogsv_od_amplifier
{
    gp100_bogsv_od_filter_t input[2], gain_filter, notch, voicing;
    gp100_bogsv_od_filter_t envelope, tone, presence_filter;
    gp100_clean_stage_t power_stage;
    float gain, gain_target, presence, master, master_target;
    float bass, bass_target, middle, middle_target, treble, treble_target;
    float presence_scale; /* on the way to PRESENCE */
    bool configured;
} gp100_bogsv_od_amplifier_t;
bool gp100_bogsv_od_amplifier_reset(
    gp100_bogsv_od_amplifier_t *amplifier, uint8_t gain, uint8_t presence,
    uint8_t master, uint8_t bass, uint8_t middle, uint8_t treble);
bool gp100_bogsv_od_amplifier_process(
    gp100_bogsv_od_amplifier_t *amplifier, uint8_t gain, uint8_t presence,
    uint8_t master, uint8_t bass, uint8_t middle, uint8_t treble,
    float *interleaved_stereo, size_t frame_count, bool enabled);
#endif
