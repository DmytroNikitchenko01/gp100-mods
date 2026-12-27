#ifndef GP100_EXTRA_PITCH_TRACK_H
#define GP100_EXTRA_PITCH_TRACK_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/* The pitch of a single note, for the effects of this folder that follow one (key_harmony, mono_synth): McLeod's normalised
 * square difference on the signal at a quarter of the sample rate, with a window that forgets (time constant 96 samples there, 8.7 ms)
 * instead of one that is computed anew. 58 Hz to 1.4 kHz. A new note is found after about two of its periods: 25 ms on the
 * low E, 11 ms on the open G, 5 ms from the high E up. A chord has no pitch: `valid` is false, or it follows one of the notes. */
#define GP100_PITCH_TRACK_LAGS 192u /* of 1 / 11025 s: 0 .. 191 */

typedef struct gp100_pitch_track {
    float low[3];                                  /* three one-poles before every fourth sample is taken */
    uint32_t taken;                                /* samples since the last one that was */
    uint32_t next;                                 /* counts down through the first half of the two histories */
    uint32_t until_search;
    float energy;
    float history[2u * GP100_PITCH_TRACK_LAGS];    /* newest first from `next` on: every value is stored twice */
    float energies[2u * GP100_PITCH_TRACK_LAGS];
    float product[GP100_PITCH_TRACK_LAGS];
    float period;                                  /* of the last valid pitch, in samples of 44.1 kHz; 0 before the first */
    bool valid;
} gp100_pitch_track_t;

void gp100_pitch_track_reset(gp100_pitch_track_t *track);

/* Takes in the middle of both sides of interleaved stereo. */
void gp100_pitch_track_process(gp100_pitch_track_t *track, const float *audio, size_t frame_count);

#endif
