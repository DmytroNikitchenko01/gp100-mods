#ifndef GP100_CABINET_H
#define GP100_CABINET_H

#include "audio/dsp/partitioned_convolution.h"
#include "audio/effects/cab/cabinet_shape.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define GP100_CABINET_RECORD_SIZE 0x1020u
#define GP100_CABINET_NAME_SIZE 16u
#define GP100_CABINET_RESERVED_SIZE 16u
#define GP100_CABINET_TAP_COUNT 1024u
#define GP100_CABINET_FACTORY_COUNT 40u
#define GP100_CABINET_USER_COUNT 20u
#define GP100_CABINET_COUNT 60u
#define GP100_CABINET_PARTITION_COUNT \
    (GP100_CABINET_TAP_COUNT / \
     GP100_PARTITIONED_CONVOLUTION_BLOCK_SAMPLES)
#define GP100_CABINET_SPECTRUM_COUNT \
    (GP100_CABINET_PARTITION_COUNT * \
     (GP100_PARTITIONED_CONVOLUTION_FFT_SAMPLES / 2u + 1u))

typedef struct gp100_cabinet {
    char name[GP100_CABINET_NAME_SIZE + 1u];
    gp100_partitioned_convolution_t convolution;
    gp100_complex_t
        impulse_spectra[GP100_CABINET_SPECTRUM_COUNT];
    gp100_complex_t
        input_spectra[GP100_CABINET_SPECTRUM_COUNT];
    float level;
    float output_scale;
    bool level_set;  /* false after a reset: the next call takes its level at once */
    bool configured;
    bool running;   /* was enabled in the previous block */
} gp100_cabinet_t;

/* What a cabinet block takes from the effects' memory. */
typedef struct gp100_cabinet_memory {
    gp100_cabinet_t cabinet;
    gp100_cabinet_extras_t extras;
} gp100_cabinet_memory_t;

/* Returns the absolute offset of a factory (0..39) or user (40..59) record. */
bool gp100_cabinet_flash_offset(size_t cabinet_index,
                                     uint32_t *flash_offset);

void gp100_cabinet_reset(gp100_cabinet_t *cabinet);

/* What makes factory cabinet 0..39 as loud as the others; 0 dB for the user's own. */
float gp100_cabinet_trim_db(size_t cabinet_index);

/* Call it after gp100_cabinet_load_record(), which sets 0 dB. */
void gp100_cabinet_set_trim(gp100_cabinet_t *cabinet, float trim_db);

/*
 * Decodes the 16-byte name, 16 reserved bytes, and 1,024 signed Q23 taps.
 * Loading a new impulse clears convolution history but preserves level slew.
 */
bool gp100_cabinet_load_record(gp100_cabinet_t *cabinet,
                                    const uint8_t *record,
                                    size_t record_size);

/*
 * Processes interleaved stereo in place. The left input drives a mono FIR and
 * its result is copied to both channels. frame_count must be a multiple of 64.
 * The first call after a reset (a preset load) starts at level_parameter; after
 * that the level slews toward it once per call. While it moves, the
 * output ramps linearly across the call from the previous call's level to the
 * new one. A bypassed call takes the level at once but does not alter audio. The first bypassed
 * call after an enabled one clears the convolution history, so switching on
 * again starts from silence.
 */
bool gp100_cabinet_process(gp100_cabinet_t *cabinet,
                               float level_parameter,
                               float *interleaved_stereo,
                               size_t frame_count,
                               bool enabled);

/* The same with the other knobs (GP100_CABINET_LOW_CUT ... in cabinet_shape.h; knobs[GP100_CABINET_VOL] is the level). With all
 * of them at 0 the output is gp100_cabinet_process()'s, bit for bit; Spread and Room make it stereo. */
bool gp100_cabinet_process_shaped(gp100_cabinet_t *cabinet,
                                  gp100_cabinet_extras_t *extras,
                                  const float *knobs,
                                  float *interleaved_stereo,
                                  size_t frame_count,
                                  bool enabled);

/* Makes the record of another cabinet the second one of the block. `choice`: the Second knob's value. first_record is the loaded
 * cabinet's. NULL or an empty record: none. */
void gp100_cabinet_load_second(gp100_cabinet_t *cabinet, gp100_cabinet_extras_t *extras, unsigned choice,
                               const uint8_t *first_record, const uint8_t *second_record);

#ifdef __cplusplus
}
#endif

#endif
