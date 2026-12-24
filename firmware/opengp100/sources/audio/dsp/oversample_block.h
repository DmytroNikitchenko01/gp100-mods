#ifndef GP100_OVERSAMPLE_BLOCK_H
#define GP100_OVERSAMPLE_BLOCK_H

#include <stddef.h>

#include "audio/dsp/antialias_internal.h"
#include "audio/dsp/decimation_internal.h"

/* The 4x oversampled clipping stages of the drives, for a run of samples at a time and once for all effects: inlined at
 * every use the way up and the way down take 0.7 KB of the flash each time. The results are those of the inline
 * functions they are made of, bit for bit.
 *
 * `audio` is interleaved stereo. A stage reads and replaces the left samples only, so a drive runs its filters up to the
 * stage for some samples, keeps what it needs afterwards (the dry signal) on the right, calls the stage, and goes on. */

/* Samples per call where the oversampled signal is held on the stack (0.5 to 1 KB). */
#define GP100_OVERSAMPLE_CHUNK 32u

/* points[4n .. 4n + 4] are what gp100_upsample_four gives for sample n: 4 * frames + 1 values. */
void gp100_upsample_four_block(gp100_upsample_four_t *state, const float *audio, size_t frames, float *points);

/* samples[4n .. 4n + 3] -> sample n. */
void gp100_decimate_four_block(gp100_fir40_ring_t *ring, const float *samples, float *audio, size_t frames);
/* The same filter summed from the newest value to the oldest, which rounds differently. */
void gp100_decimate_four_rising_block(gp100_fir40_ring_t *ring, const float *samples, float *audio, size_t frames);

/* gp100_hard_clip_four, with gp100_decimate_four_block. */
void gp100_hard_clip_block(gp100_upsample_four_t *upsampler, gp100_fir40_ring_t *ring, float limit,
                           float *audio, size_t frames);

/* gp100_smooth_curve_four with three terms whose offsets are zero, with gp100_decimate_four_block. */
void gp100_smooth_curve_block(gp100_upsample_four_t *upsampler, gp100_fir40_ring_t *ring,
                              const gp100_smooth_term_t terms[3], float *audio, size_t frames);

/* gp100_exp_clip_four * wet + the mean of the unclipped line * through, with gp100_decimate_four_rising_block.
 * through = 0: the clipped signal alone, `wet` does not count. */
typedef struct gp100_diode_clip {
    float positive_drive, positive;
    float negative_drive, negative;
    float wet, through;
} gp100_diode_clip_t;

void gp100_diode_clip_block(gp100_upsample_four_t *upsampler, gp100_fir40_ring_t *ring, const gp100_diode_clip_t *clip,
                            float *audio, size_t frames);

#endif
