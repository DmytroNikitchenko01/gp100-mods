#ifndef GP100_NAM_RATE_H
#define GP100_NAM_RATE_H

/*
 * The network's sample rate. Captures are trained at 48 kHz and the pedal's audio runs at 44.1 kHz; at 44.1 a capture plays
 * with everything in it 8 % too low. So the network runs at 12/11 of the pedal's rate, 48.109 kHz: 0.23 % (4 cents) from the
 * right one. Seven real captures stay within 0.4 dB of a true 48 kHz run in every third of an octave that is at most 40 dB below
 * the loudest (at 44.1: up to 7.4 dB off). The exact ratio, 160/147, would need 14 KB of filter instead of 1.
 *
 * 64 frames are 69.8 of the network's. It works in tiles of six frames and is slow with a remainder, so it gets 66 or 72 a
 * block (4 and 7 times in 11 blocks), and up to 5 frames wait for the next one. The way there and back delays the sound by
 * GP100_NAM_RATE_DELAY / 529200 s = 0.58 ms. Flat within 0.1 dB up to 16 kHz.
 */

#include <stddef.h>
#include <stdint.h>

#define GP100_NAM_RATE_FRAMES 64u         /* the pedal's block */
#define GP100_NAM_RATE_MAX_FRAMES 72u     /* the most the network gets for one: NAM_A2LITE_MAX_BUFFER_SIZE (cmake/core.cmake) */
#define GP100_NAM_RATE_TILE 6u

/* Time is counted in ticks of 1 / 529200 s: a sample of the pedal lasts 12, one of the network 11. */
#define GP100_NAM_RATE_PEDAL_TICKS 12u
#define GP100_NAM_RATE_NET_TICKS 11u
#define GP100_NAM_RATE_TAPS 264u          /* 22 samples of the pedal, 24 of the network */
#define GP100_NAM_RATE_WAIT 43u           /* how much the output waits so that the network is always ahead of it */
#define GP100_NAM_RATE_DELAY (GP100_NAM_RATE_TAPS - 1u + GP100_NAM_RATE_WAIT)

/* The samples before a block that its filters still reach: one filter length, and up to 5 samples for what waits. */
#define GP100_NAM_RATE_PEDAL_PAST (GP100_NAM_RATE_TAPS / GP100_NAM_RATE_PEDAL_TICKS + 4u)
#define GP100_NAM_RATE_NET_PAST (GP100_NAM_RATE_TAPS / GP100_NAM_RATE_NET_TICKS + 4u)

typedef struct gp100_nam_rate {
    float pedal[GP100_NAM_RATE_PEDAL_PAST + GP100_NAM_RATE_FRAMES];
    float net[GP100_NAM_RATE_NET_PAST + GP100_NAM_RATE_MAX_FRAMES];
    int32_t lead;     /* ticks from the network's next sample to the start of the pedal's next block, -6..54 */
} gp100_nam_rate_t;

void gp100_nam_rate_reset(gp100_nam_rate_t *rate);
/* 64 samples of the pedal in; returns how many the network gets (66 or 72). */
size_t gp100_nam_rate_up(gp100_nam_rate_t *rate, const float in[GP100_NAM_RATE_FRAMES], float out[GP100_NAM_RATE_MAX_FRAMES]);
/* What the network made of them (`count` from gp100_nam_rate_up); gives 64 samples of the pedal. */
void gp100_nam_rate_down(gp100_nam_rate_t *rate, const float *in, size_t count, float out[GP100_NAM_RATE_FRAMES]);

#endif
