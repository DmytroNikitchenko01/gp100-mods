#ifndef GP100_AUDIO_RETRY_H
#define GP100_AUDIO_RETRY_H

#include <stdbool.h>
#include <stdint.h>

/* When the main loop tries again to start the sound after a start that failed: twice a second for ten seconds, then every five
 * seconds. One try takes up to about 50 ms, in which a press waits. */
#define GP100_AUDIO_RETRY_MS 500u
#define GP100_AUDIO_RETRY_QUICK_TRIES 20u
#define GP100_AUDIO_RETRY_SLOW_MS 5000u

typedef struct {
    bool wanted;              /* a start failed, nobody stopped the sound since */
    uint32_t last_ms;
    uint32_t tries;           /* since the start of the pedal, kept after a success for DIAGNOSTICS */
} gp100_audio_retry_t;

static inline void gp100_audio_retry_failed(gp100_audio_retry_t *retry, uint32_t now_ms)
{
    retry->wanted = true;
    retry->last_ms = now_ms;
}

/* True when it is time for the next try, which counts from then on. */
static inline bool gp100_audio_retry_due(gp100_audio_retry_t *retry, uint32_t now_ms)
{
    const uint32_t wait = retry->tries < GP100_AUDIO_RETRY_QUICK_TRIES ? GP100_AUDIO_RETRY_MS : GP100_AUDIO_RETRY_SLOW_MS;

    if (!retry->wanted || (uint32_t)(now_ms - retry->last_ms) < wait) {
        return false;
    }
    retry->last_ms = now_ms;
    ++retry->tries;
    return true;
}

#endif
