#ifndef GP100_LAZARO_H
#define GP100_LAZARO_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "audio/dsp/dc_blocker_internal.h"
#include "audio/dsp/antialias_internal.h"
#include "audio/dsp/decimation_internal.h"

typedef struct gp100_lazaro_filter { float x1, x2, y1, y2; }
    gp100_lazaro_filter_t;

typedef struct gp100_lazaro {
    gp100_lazaro_filter_t input_filter;
    gp100_lazaro_filter_t gain_filter;
    gp100_lazaro_filter_t nonlinear_filter[2];
    gp100_lazaro_filter_t tone_filter;
    gp100_fir40_ring_t oversample_history[2];
    gp100_dc_blocker_t dc_blocker;
    gp100_upsample_four_t upsampler[2];
    float volume;
    float volume_target;
    float drive, blend, tone_index;
    bool configured;
} gp100_lazaro_t;

bool gp100_lazaro_reset(gp100_lazaro_t *effect,
                             uint8_t gain, uint8_t tone, uint8_t volume);
bool gp100_lazaro_process(gp100_lazaro_t *effect,
                               uint8_t gain, uint8_t tone, uint8_t volume,
                               float *interleaved_stereo, size_t frame_count,
                               bool enabled);
#endif
