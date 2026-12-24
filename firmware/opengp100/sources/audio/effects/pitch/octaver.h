#ifndef GP100_OCTAVER_H
#define GP100_OCTAVER_H

#include "audio/effects/pitch/pitch_shifter.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/* An octave up and an octave down beside the dry signal: the two voices of the pitch shifter. */
typedef struct gp100_octaver {
    gp100_pitch_shifter_t shifter;
    float low_mix;              /* gliding to the targets */
    float high_mix;
    float dry_mix;
    float target_low_mix;
    float target_high_mix;
    float target_dry_mix;
    bool configured;
} gp100_octaver_t;

/* Low Oct, High Oct and Dry are 0..99. */
bool gp100_octaver_reset(gp100_octaver_t *octaver,
                              uint8_t low_octave,
                              uint8_t high_octave,
                              uint8_t dry);

bool gp100_octaver_process(gp100_octaver_t *octaver,
                                uint8_t low_octave,
                                uint8_t high_octave,
                                uint8_t dry,
                                float *interleaved_stereo,
                                size_t frame_count,
                                bool enabled);

#endif
