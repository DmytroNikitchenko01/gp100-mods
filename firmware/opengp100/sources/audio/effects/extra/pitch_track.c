#include "audio/effects/extra/pitch_track.h"

#define LAGS GP100_PITCH_TRACK_LAGS
#define FORGET 0.989637f      /* exp(-1 / 96) */
#define LOW_PASS 0.192379f    /* 1.5 kHz */
#define SEARCH_EVERY 32u      /* taken samples: 2.9 ms */
#define FIRST_LAG 8u          /* 1378 Hz */
#define NEAR_BEST 0.9f        /* the first peak this close to the best is the period, not a multiple of it */
#define CLEAR 0.8f            /* below this there is no pitch */
#define QUIET 1e-5f           /* the energy of -70 dB in the window */

void gp100_pitch_track_reset(gp100_pitch_track_t *track)
{
    for (size_t i = 0u; i < 2u * LAGS; ++i) {
        track->history[i] = 0.0f;
        track->energies[i] = 0.0f;
    }
    for (size_t i = 0u; i < LAGS; ++i) {
        track->product[i] = 0.0f;
    }
    track->low[0] = track->low[1] = track->low[2] = 0.0f;
    track->taken = 0u;
    track->next = LAGS - 1u;
    track->until_search = SEARCH_EVERY;
    track->energy = 0.0f;
    track->period = 0.0f;
    track->valid = false;
}

static float likeness(const gp100_pitch_track_t *track, uint32_t lag)
{
    return 2.0f * track->product[lag] / (track->energy + track->energies[track->next + lag] + 1e-9f);
}

static void search(gp100_pitch_track_t *track)
{
    float peak_at[24], peak[24], best = 0.0f;
    size_t peaks = 0u;
    uint32_t lag = 1u;
    float before, here = likeness(track, 1u), after;

    track->valid = false;
    if (track->energy < QUIET) {
        return;
    }
    while (lag < LAGS - 1u && here > 0.0f) { /* the slope down from lag 0 */
        here = likeness(track, ++lag);
    }
    while (lag < LAGS - 2u && peaks < 24u) {
        float top = 0.0f, top_at = 0.0f;
        before = 0.0f;
        for (; lag < LAGS - 1u && here <= 0.0f; before = here, here = likeness(track, ++lag)) {
        }
        for (; lag < LAGS - 1u && here > 0.0f; before = here, here = after, ++lag) {
            after = likeness(track, lag + 1u);
            if (here > top && here >= before && here >= after) {
                const float bend = before - 2.0f * here + after;
                top = here;
                top_at = (float)lag + (bend < 0.0f ? 0.5f * (before - after) / bend : 0.0f);
            }
        }
        if (top_at >= (float)FIRST_LAG) {
            peak_at[peaks] = top_at;
            peak[peaks++] = top;
            best = top > best ? top : best;
        }
    }
    for (size_t i = 0u; i < peaks; ++i) {
        if (peak[i] >= NEAR_BEST * best) {
            if (peak[i] > CLEAR) {
                track->period = 4.0f * peak_at[i];
                track->valid = true;
            }
            return;
        }
    }
}

static void take(gp100_pitch_track_t *track, float value)
{
    const uint32_t next = track->next == 0u ? LAGS - 1u : track->next - 1u;
    const float *history = &track->history[next];
    float *product = track->product;

    track->next = next;
    track->history[next] = value;
    track->history[next + LAGS] = value;
    track->energy = FORGET * track->energy + value * value;
    track->energies[next] = track->energy;
    track->energies[next + LAGS] = track->energy;
    #pragma GCC unroll 4
    for (size_t lag = 0u; lag < LAGS; ++lag) {
        product[lag] = FORGET * product[lag] + value * history[lag];
    }
    if (--track->until_search == 0u) {
        track->until_search = SEARCH_EVERY;
        search(track);
    }
}

void gp100_pitch_track_process(gp100_pitch_track_t *track, const float *audio, size_t frame_count)
{
    for (size_t i = 0u; i < frame_count; ++i) {
        track->low[0] += LOW_PASS * (0.5f * (audio[2u * i] + audio[2u * i + 1u]) - track->low[0]);
        track->low[1] += LOW_PASS * (track->low[0] - track->low[1]);
        track->low[2] += LOW_PASS * (track->low[1] - track->low[2]);
        if (++track->taken == 4u) {
            track->taken = 0u;
            take(track, track->low[2]);
        }
    }
}
