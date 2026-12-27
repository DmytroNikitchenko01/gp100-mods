#ifndef GP100_CABINET_SHAPE_H
#define GP100_CABINET_SHAPE_H

#include "audio/dsp/partitioned_convolution.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/* What a cabinet block does besides its impulse and VOL: two cuts, the microphone's place, a second cabinet and the room.
 * A knob at 0 does nothing at all: a block with all of them at 0 is the plain cabinet, bit for bit. Presets from before these
 * knobs have 0 in their slots. */

enum {
    GP100_CABINET_VOL,
    GP100_CABINET_LOW_CUT,      /* 0 = off, 1 .. 99 = 20 .. 500 Hz */
    GP100_CABINET_HIGH_CUT,     /* 0 = off, 1 .. 99 = 20 .. 1 kHz */
    GP100_CABINET_MIC,          /* -50 = the cone's edge (dark), 0 = as recorded, 50 = its middle (bright) */
    GP100_CABINET_DISTANCE,     /* 0 = as recorded, 99 = away from the speaker: without the bass of a close microphone */
    GP100_CABINET_SECOND,       /* 0 = off, 1 .. 60 = cabinet 0 .. 59 */
    GP100_CABINET_BLEND,        /* -50 = the first cabinet alone, 0 = both alike, 50 = the second alone */
    GP100_CABINET_SPREAD,       /* 0 = both in the middle, 99 = the first left, the second right */
    GP100_CABINET_ROOM,         /* two microphones 2.5 m away */
    GP100_CABINET_PARAMETER_COUNT
};

enum {
    GP100_CABINET_FILTERS = 5,
    GP100_CABINET_FRAMES = 64,
    GP100_CABINET_ROOM_SAMPLES = 2048,      /* power of two */
    GP100_CABINET_TAIL_LINES = 4,
    GP100_CABINET_TAIL_SAMPLES = 1024,      /* power of two */
    GP100_CABINET_ALIGN_SAMPLES = 64        /* how much later or earlier the second cabinet may answer */
};

/* State variable, trapezoidal: out = m0 in + m1 band + m2 low. While its knob moves the six numbers go from the last block's to
 * this one's sample by sample. */
typedef struct gp100_cabinet_filter {
    float now[6];                               /* a1, a2, a3, m0, m1, m2 */
    float last[6];
    float band, low;
} gp100_cabinet_filter_t;

typedef struct gp100_cabinet_shape {
    float now[GP100_CABINET_PARAMETER_COUNT];   /* where the knobs are on their way to where they were turned */
    float first[2], second[2], room;            /* the gains of the last block; [0] left, [1] right */
    gp100_cabinet_filter_t filters[GP100_CABINET_FILTERS];
    float likeness;                             /* of the two cabinets, -1 .. 1: how much louder they are together */
    size_t second_active;                       /* partitions of the second impulse */
    float room_low, room_high;                  /* the room's own filters */
    float tail_damp[GP100_CABINET_TAIL_LINES];
    uint32_t room_position;
    uint8_t choice;                             /* the second cabinet, as its knob: 0 = none */
    uint8_t filters_on;                         /* bit = filter */
    uint8_t filters_moving;                     /* now and last differ */
    uint8_t room_dirty;                         /* parts of the room's memory still to clear, one per block */
    bool settled;                               /* false: take the knobs at once */
    bool room_on;
} gp100_cabinet_shape_t;

/* What a cabinet needs beside its first impulse: 34 KB, in the cached OCRAM for the first cabinet of a chain, in the SDRAM for
 * others. */
typedef struct gp100_cabinet_extras {
    gp100_cabinet_shape_t shape;
    gp100_complex_t second_spectra[16u * (GP100_PARTITIONED_CONVOLUTION_FFT_SAMPLES / 2u + 1u)];
    float second_overlap[GP100_PARTITIONED_CONVOLUTION_BLOCK_SAMPLES];
    float room[GP100_CABINET_ROOM_SAMPLES];
    float tail[GP100_CABINET_TAIL_LINES][GP100_CABINET_TAIL_SAMPLES];
} gp100_cabinet_extras_t;

/* The hertz a cut's knob stands for; 0 = off. */
float gp100_cabinet_low_cut_hz(float knob);
float gp100_cabinet_high_cut_hz(float knob);

/* The second cabinet's number for the knob's value: 0 = none, else 1 + its index. */
unsigned gp100_cabinet_second_choice(float knob);

/* Makes `second_record` (both as in the flash) the second cabinet: as loud as the first, moved and turned round so that the two
 * do not cancel each other. The room's memory is the work space, and second_record may be extras->tail; the room starts empty.
 * False: that record is empty. Not in the audio interrupt (about a millisecond). `state` holds the first cabinet. */
bool gp100_cabinet_shape_load_second(gp100_cabinet_shape_t *shape, gp100_cabinet_extras_t *extras,
                                     gp100_partitioned_convolution_t *state,
                                     const uint8_t *first_record, const uint8_t *second_record);

/* What rings (filters, second cabinet, room) stops; the knobs are taken at once at the next block. */
void gp100_cabinet_shape_clear(gp100_cabinet_shape_t *shape, gp100_cabinet_extras_t *extras);

/* Is there anything to do beside the plain cabinet? */
bool gp100_cabinet_shape_needed(const gp100_cabinet_shape_t *shape, const float *knobs);

/* One block: the cuts and the microphone on `mono` (before the convolution: its order does not matter), then both sides of the
 * output from the first cabinet's and the second's (NULL: none) signal, with the room. */
void gp100_cabinet_shape_input(gp100_cabinet_shape_t *shape, const float *knobs, float *mono);
void gp100_cabinet_shape_output(gp100_cabinet_shape_t *shape, gp100_cabinet_extras_t *extras, const float *knobs,
                                const float *first, const float *second, float *stereo);

#endif
