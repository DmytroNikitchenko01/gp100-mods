#ifndef GP100_TUNER_PITCH_H
#define GP100_TUNER_PITCH_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* The tuner's ear: the period of the guitar signal from the converter, found by comparing the signal with itself one
 * period later (the normalized square difference of McLeod and Wyvill, "A smarter way to find pitch", 2005).
 *
 * The audio callback feeds it; it keeps the last 186 ms, low-passed and at a quarter of the sample rate. The main loop
 * asks for the pitch. After a new note only the samples since its attack count, so the first answer comes after about
 * two periods of the string and the answers get steadier as the note goes on. */
#define GP100_TUNER_PITCH_RATE_HZ 11025u
#define GP100_TUNER_PITCH_DECIMATION 4u
#define GP100_TUNER_PITCH_HISTORY 2048u     /* a power of two */
#define GP100_TUNER_PITCH_HOP 64u           /* new samples: 5.8 ms; two of them between answers on a known note */
#define GP100_TUNER_PITCH_WINDOW (GP100_TUNER_PITCH_HISTORY - GP100_TUNER_PITCH_HOP)       /* the longest look: 180 ms */
#define GP100_TUNER_PITCH_MIN_LAG 4u        /* 2756 Hz */
#define GP100_TUNER_PITCH_MAX_LAG 480u      /* 23 Hz */
#define GP100_TUNER_PITCH_HOPS 8u           /* 46 ms: longer than any period, whose peaks are no new attacks */

typedef struct gp100_tuner_pitch {
    /* Written by the audio callback. */
    float history[GP100_TUNER_PITCH_HISTORY];
    float filter[3][2];
    volatile uint32_t written;              /* samples since the reset; the newest is at written - 1 */
    uint32_t phase;
    /* The main loop's. */
    uint32_t analyzed;
    uint32_t start;                         /* first sample of the note that sounds now */
    float hop_energy[GP100_TUNER_PITCH_HOPS];       /* newest first */
    float loudest;                          /* of this note's hops */
    bool silent;
    float period;                           /* the last look's answer, in samples; 0: it had none */
    float heard;                            /* this note's last answer; 0: none since the attack */
    float window[GP100_TUNER_PITCH_WINDOW];
    float similarity[GP100_TUNER_PITCH_MAX_LAG + 1u];
} gp100_tuner_pitch_t;

typedef enum gp100_tuner_pitch_result {
    GP100_TUNER_PITCH_WAIT = 0,             /* not enough new samples yet */
    GP100_TUNER_PITCH_SILENCE,              /* no string sounds */
    GP100_TUNER_PITCH_UNCLEAR,              /* something sounds, but it has no clear pitch (attack, two strings, noise) */
    GP100_TUNER_PITCH_FOUND
} gp100_tuner_pitch_result_t;

void gp100_tuner_pitch_reset(gp100_tuner_pitch_t *pitch);

/* Guitar samples at 44.1 kHz, full scale = 1; every `stride`-th value. frames must be a multiple of the decimation. */
void gp100_tuner_pitch_feed(gp100_tuner_pitch_t *pitch, const float *samples, size_t frames, size_t stride);

/* One look at the signal, when at least a hop of new samples has come since the last one. *hz is set for FOUND only;
 * *attack: a new note began since the last look. */
gp100_tuner_pitch_result_t gp100_tuner_pitch_read(gp100_tuner_pitch_t *pitch, float *hz, bool *attack);

#ifdef __cplusplus
}
#endif

#endif
