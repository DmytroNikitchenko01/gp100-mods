#ifndef GP100_EQUALIZER_H
#define GP100_EQUALIZER_H

#include "audio/dsp/audio_biquad.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define GP100_EQUALIZER_BAND_COUNT 5u
#define GP100_EQUALIZER_SAMPLE_RATE 44100.0f

typedef enum gp100_equalizer_type {
    GP100_EQUALIZER_1 = 0,
    GP100_EQUALIZER_2 = 1,
    GP100_EQUALIZER_MESS = 2
} gp100_equalizer_type_t;

typedef struct gp100_equalizer_band {
    gp100_biquad_channel_state_t state;
    /* right channel's history; equals state while the input is dual mono */
    gp100_biquad_channel_state_t state_right;
    float parameter;
    float frequency_hz;
    float gain_db;
    float two_q;
    float alpha;            /* sin(w) / 2Q of the RBJ peaking design */
    float minus_two_cos;    /* b1 == a1 before normalization */
    float amplitude;        /* 10^(gain/40) the filter runs with; glides */
    float amplitude_target; /* 10^(gain/40) of the knob */
    float normalized[4];    /* b0, b1 (== a1), b2, a2, each divided by a0 */
} gp100_equalizer_band_t;

typedef struct gp100_equalizer {
    gp100_equalizer_type_t type;
    gp100_equalizer_band_t bands[GP100_EQUALIZER_BAND_COUNT];
    float level;
    bool configured;
    /* frames the right channel still runs on its own histories after the
     * last stereo block */
    uint32_t right_hold;
} gp100_equalizer_t;

/* EQ 1/EQ 2 use five gains plus level; Mess EQ uses five gains. */
bool gp100_equalizer_reset(
    gp100_equalizer_t *equalizer,
    gp100_equalizer_type_t type,
    const float *parameters);

/*
 * Processes interleaved stereo through five peaking filters. A dual-mono
 * block (L == R bit for bit, the factory route up to the first stereo
 * effect) is filtered once and copied to both channels, as the factory
 * modules do; after a stereo effect each channel is filtered on its own,
 * and for 0.74 s more once the input is dual mono again, while the right
 * channel's own signal dies away. A knob change glides: band gains over
 * about 15 ms, the level over about 40 ms. While off (enabled false) a
 * knob change applies at once, so nothing glides in when it comes on.
 */
bool gp100_equalizer_process(
    gp100_equalizer_t *equalizer,
    const float *parameters,
    float *interleaved_stereo,
    size_t frame_count,
    bool enabled);

#ifdef __cplusplus
}
#endif

#endif
