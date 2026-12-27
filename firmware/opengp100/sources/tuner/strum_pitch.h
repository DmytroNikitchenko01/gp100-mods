#ifndef GP100_STRUM_PITCH_H
#define GP100_STRUM_PITCH_H

#include <stdbool.h>
#include <stdint.h>

#include "tuner_pitch.h"

#ifdef __cplusplus
extern "C" {
#endif

/* The pitch of every string of a strum at once, for a tuning that is known.
 *
 * Half a second of the sound after the pick. Each string is a row of partials whose place depends on two numbers: how far the string is
 * off, and how stiff it is. One string after the other is moved to where its partials explain most of the sound that the others leave
 * (least squares under a Hann window), a few times round, because strings share partials: the third of E2 is B3, the fourth is E4.
 * The work is cut into short steps for the main loop. */
#define GP100_STRUM_STRINGS 7u
#define GP100_STRUM_PARTIALS 8u
#define GP100_STRUM_RATE_HZ (GP100_TUNER_PITCH_RATE_HZ / 2.0f)
#define GP100_STRUM_WINDOW 2752u             /* 0.5 s */
#define GP100_STRUM_HISTORY 4096u            /* a power of two */
#define GP100_STRUM_AFTER_PICK 660u          /* 0.12 s: the pick has reached the last string */
#define GP100_STRUM_AGAIN 1378u              /* 0.25 s until the next look at the same strum */
#define GP100_STRUM_BLOCK 8u
#define GP100_STRUM_BLOCKS (GP100_STRUM_WINDOW / GP100_STRUM_BLOCK)
#define GP100_STRUM_RANGE_CENTS 60.0f
#define GP100_STRUM_ALL_PARTIALS (GP100_STRUM_STRINGS * GP100_STRUM_PARTIALS)
#define GP100_STRUM_KERNEL_STEPS 32u         /* per 1 / length of the window */
#define GP100_STRUM_KERNEL_REACH 6u

typedef struct gp100_strum_result {
    bool single;                             /* one string alone: the needle's detector is the better one, nothing else is set */
    uint8_t string_count;
    uint8_t sounding;                        /* a bit per string: it rings */
    float cents[GP100_STRUM_STRINGS];        /* from the string's note */
    float level[GP100_STRUM_STRINGS];        /* what only this string explains, against the strongest one, dB */
} gp100_strum_result_t;

typedef struct gp100_strum {
    float history[GP100_STRUM_HISTORY];
    uint32_t taken;                          /* of the samples of gp100_tuner_pitch_t */
    uint32_t written;
    uint32_t since_pick;
    uint32_t since_look;
    bool picked;
    /* What the detector for one string says of this pick: a strum gives it no steady note. */
    uint32_t answers;
    uint32_t steady;
    float last_hz;
    float steady_hz;
    /* the look that is going on */
    uint16_t step;                           /* 0 = none */
    uint8_t string_count;
    uint8_t partial_count[GP100_STRUM_STRINGS];
    float hz[GP100_STRUM_STRINGS];
    float cents[GP100_STRUM_STRINGS];
    float stiffness[GP100_STRUM_STRINGS];
    float score[GP100_STRUM_STRINGS];
    float sound[GP100_STRUM_WINDOW];
    /* The sound around each partial, shifted to 0 Hz, one value per GP100_STRUM_BLOCK samples. */
    float part[GP100_STRUM_STRINGS][GP100_STRUM_PARTIALS][GP100_STRUM_BLOCKS][2];
    float part_hz[GP100_STRUM_STRINGS][GP100_STRUM_PARTIALS];
    /* The other strings' partials and what is needed to take them out of a candidate. */
    uint32_t other_count;
    float other_hz[GP100_STRUM_ALL_PARTIALS];
    float other_lower[GP100_STRUM_ALL_PARTIALS][GP100_STRUM_ALL_PARTIALS];    /* Cholesky; the diagonal holds its reciprocals */
    float other_value[GP100_STRUM_ALL_PARTIALS][2];
    float across[GP100_STRUM_PARTIALS][GP100_STRUM_ALL_PARTIALS];
    float kernel[GP100_STRUM_KERNEL_STEPS * GP100_STRUM_KERNEL_REACH + 2u];
} gp100_strum_t;

void gp100_strum_reset(gp100_strum_t *strum);

/* Take the new samples of the detector and what gp100_tuner_pitch_read() has just answered (at least every 150 ms). */
void gp100_strum_take(gp100_strum_t *strum, const gp100_tuner_pitch_t *pitch, gp100_tuner_pitch_result_t answer, float hz, bool attack);

/* Do one step of the work, if there is something to do. hz: the notes of the strings, from the lowest up, read when a look begins.
 * True when a look is finished; *result is filled in then. */
bool gp100_strum_step(gp100_strum_t *strum, const float *hz, uint8_t string_count, gp100_strum_result_t *result);

#ifdef __cplusplus
}
#endif

#endif
