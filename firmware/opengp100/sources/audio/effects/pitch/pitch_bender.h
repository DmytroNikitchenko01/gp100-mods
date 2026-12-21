#ifndef GP100_PITCH_BENDER_H
#define GP100_PITCH_BENDER_H

#include "pitch_shifter.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef struct gp100_pitch_bender {
    gp100_pitch_mono_t voice;
    float semitones;        /* the bend, smoothed */
    float wet_mix;
    float dry_mix;
    bool bypassed;          /* the last block was bypassed: the history is stale */
    bool configured;
} gp100_pitch_bender_t;

/* H-Pitch is 0..12; L-Pitch is -12..0; Wet/Dry are 0..99; Range is 0..99 and may be fractional (the expression pedal
 * moves it): 0 plays L-Pitch, 99 plays H-Pitch. */
bool gp100_pitch_bender_reset(gp100_pitch_bender_t *bender,
                                   int8_t high_pitch,
                                   int8_t low_pitch,
                                   uint8_t wet,
                                   uint8_t dry,
                                   float range);

bool gp100_pitch_bender_process(gp100_pitch_bender_t *bender,
                                     int8_t high_pitch,
                                     int8_t low_pitch,
                                     uint8_t wet,
                                     uint8_t dry,
                                     float range,
                                     float *interleaved_stereo,
                                     size_t frame_count,
                                     bool enabled);

#endif
