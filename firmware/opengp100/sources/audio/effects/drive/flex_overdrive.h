#ifndef GP100_FLEX_OVERDRIVE_H
#define GP100_FLEX_OVERDRIVE_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "audio/dsp/dc_blocker_internal.h"
#include "audio/dsp/antialias_internal.h"
#include "audio/dsp/decimation_internal.h"

typedef struct gp100_flex_overdrive_filter {
    float x1, x2;
    float y1, y2;
} gp100_flex_overdrive_filter_t;

typedef struct gp100_flex_overdrive {
    gp100_flex_overdrive_filter_t input_filter;
    gp100_flex_overdrive_filter_t gain_filter;
    gp100_flex_overdrive_filter_t tone_filter;
    gp100_flex_overdrive_filter_t mode_filter[3];
    gp100_fir40_ring_t oversample_history;
    gp100_dc_blocker_t dc_blocker;
    gp100_upsample_four_t upsampler;
    gp100_dry_delay_t dry_delay;
    float volume, volume_target;
    float blend, blend_target;
    float gain, tone;
    float mode_share;           /* 0 .. 1: from the mode before to `mode` while the switch turns */
    uint8_t mode, mode_before;
    bool configured;
} gp100_flex_overdrive_t;

bool gp100_flex_overdrive_reset(gp100_flex_overdrive_t *effect,
                                     uint8_t gain, uint8_t tone,
                                     uint8_t volume, uint8_t mode,
                                     uint8_t blend);
bool gp100_flex_overdrive_process(gp100_flex_overdrive_t *effect,
                                       uint8_t gain, uint8_t tone,
                                       uint8_t volume, uint8_t mode,
                                       uint8_t blend,
                                       float *interleaved_stereo,
                                       size_t frame_count, bool enabled);

#endif
