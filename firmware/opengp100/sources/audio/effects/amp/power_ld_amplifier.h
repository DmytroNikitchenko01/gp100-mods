#ifndef GP100_POWER_LD_AMPLIFIER_H
#define GP100_POWER_LD_AMPLIFIER_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "audio/dsp/decimation8_internal.h"
typedef struct gp100_power_ld_filter
{
    float x[3], y[3];
} gp100_power_ld_filter_t;
typedef struct gp100_power_ld_amplifier
{
    gp100_power_ld_filter_t input_filter[3], tone_filter, presence_filter;
    float input_history[5];
    gp100_fir40_ring_t nonlinear_history;
    float gain, gain_target, presence, presence_target, master, master_target;
    float bass, bass_target, middle, middle_target, treble, treble_target;
    bool configured;
} gp100_power_ld_amplifier_t;
bool gp100_power_ld_amplifier_reset(gp100_power_ld_amplifier_t *,
                                         uint8_t gain, uint8_t presence,
                                         uint8_t master, uint8_t bass,
                                         uint8_t middle, uint8_t treble);
bool gp100_power_ld_amplifier_process(gp100_power_ld_amplifier_t *,
                                           uint8_t gain, uint8_t presence,
                                           uint8_t master, uint8_t bass,
                                           uint8_t middle, uint8_t treble,
                                           float *interleaved_stereo,
                                           size_t frame_count, bool enabled);
#endif
