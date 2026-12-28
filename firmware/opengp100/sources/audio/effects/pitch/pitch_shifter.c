#include "pitch_shifter.h"
#include "audio/dsp/knob_ramp_internal.h"

#include <math.h>
#include <stdint.h>
#include <string.h>

/* Pitch shifter with splices at period boundaries (a SOLA-style shifter).
 *
 * Each voice reads the shared input history through one pointer moving at the pitch ratio: faster than the input for a
 * higher voice, slower for a lower one. When the pointer comes too close to the newest input (up) or falls too far
 * behind it (down), it jumps back or forward by L samples, where L is the lag at which the signal before the pointer
 * best matches itself: a whole number of periods for a note, the best compromise for a chord. The old pointer then fades
 * out over a raised cosine while the new one fades in. Because the two pointers read the same waveform in phase, the
 * level does not wobble and the spectrum stays a clean line.
 *
 * A chord repeats only after the common period of its notes (a power chord on the low E: 1070 samples, 24 ms). The lower
 * voice therefore jumps as soon as the input repeats itself in what lies ahead of the pointer: after one or a few periods
 * of a single note, later only for a chord. And when a string is struck it jumps to the newest input at once, where no lag
 * would fit anyway: the attack is heard about 2 ms late instead of up to 24, and it is not cut by a splice.
 *
 * The search: a running autocorrelation of the input (16-sample sums, kept up to date as the input arrives) picks the
 * period multiple, 8-sample sums place it to within a few samples, and the full signal places it between samples. At
 * most one search runs per audio block: the two voices take turns. Trying every lag of the full signal instead gave no
 * cleaner chords, nor did shifting two or three frequency bands apart from each other.
 *
 * P-Bend and Hammy use one voice of the same engine (gp100_pitch_mono_*) at a ratio that may change every block. */

/* The longest jump (lag_min at most 192 below an octave of drift, then the span) stays inside the autocorrelation, the
 * 16-sample groups and, with the pointer at its furthest, the search windows inside the history. */
_Static_assert(GP100_PITCH_MONO_ACF_LAGS + 3u >= (192u + GP100_PITCH_MONO_LAG_SPAN) / 16u,
               "ACF lags cover the mono span");
_Static_assert(GP100_PITCH_ACF_LAGS + 3u >= (384u + GP100_PITCH_LAG_SPAN) / 16u, "ACF lags cover Pitch's span at +24");
_Static_assert(GP100_PITCH_ACF_LAGS_MAX + 4u <= GP100_PITCH_GROUPS, "ACF lags fit the group ring");
_Static_assert(192u + GP100_PITCH_MONO_LAG_SPAN + 12u <= 2600u, "the mono voice falls back at most MAX_DELAY");

#define HISTORY_MASK (GP100_PITCH_HISTORY_SAMPLES - 1u)
#define COARSE_MASK (GP100_PITCH_COARSE_SAMPLES - 1u)
#define MIN_DELAY 3.0f                /* cubic interpolation reads two samples ahead of the pointer */
#define MAX_DELAY 2600.0f             /* keeps the search windows inside the history */
#define LAG_MIN 64u
#define COARSE_WINDOW 32u             /* 256 samples */
#define COARSE_RADIUS 3u              /* 8-sample groups either side of the autocorrelation's pick */
#define REFINE_RADIUS 3u              /* the 8-sample search places the lag to within about two samples */
#define REFINE_WINDOW 64u
#define CHORD_REFINE_WINDOW 128u      /* Pitch: a chord needs the longer one */
#define SEARCH_LAGS (2u * (COARSE_RADIUS > REFINE_RADIUS ? COARSE_RADIUS : REFINE_RADIUS) + 1u)
#define SEARCH_WINDOW CHORD_REFINE_WINDOW
#define DOWN_MARGIN 12.0f             /* a pointer that jumps forward stays this far behind the newest input */
#define FADE_MAX 256u
#define FADE_BUDGET 192.0f            /* fade length times the pointer's drift, in samples */
#define LAG_BIAS 0.1f                 /* prefer the jump that keeps the voice closer to the input */
#define DOWN_LAG_MIN 384u             /* the lower voice's shortest jump: fewer jumps for high notes */
#define SILENT_LAG 352u
#define ATTACK_RISE 2.5f              /* an attack: the treble has this many times the energy of any block before it */
#define ATTACK_FLOOR 1.0e-7f
#define ATTACK_GAP 16u                /* blocks: the strings of one strum are one attack */
#define ATTACK_DELAY 32.0f            /* where the voice goes on: the attack may have begun just before the block */
#define ATTACK_FADE 96u
#define WET_GAIN 1.5f
#define RUN_FRAMES 64u                /* frames per pass of the voice loops */

/* Pointer speed for -24 to +24 semitones: 2^(n/12). */
static const float pitch_ratios[49] = {
    0x1p-2f, 0x1.0f38fap-2f, 0x1.1f59acp-2f, 0x1.306fep-2f,
    0x1.428a3p-2f, 0x1.55b81p-2f, 0x1.6a09e6p-2f, 0x1.7f910ep-2f,
    0x1.965feap-2f, 0x1.ae89fap-2f, 0x1.c823ep-2f, 0x1.e3437ep-2f,
    0x1p-1f, 0x1.0f38fap-1f, 0x1.1f59acp-1f, 0x1.306fep-1f,
    0x1.428a3p-1f, 0x1.55b81p-1f, 0x1.6a09e6p-1f, 0x1.7f910ep-1f,
    0x1.965feap-1f, 0x1.ae89fap-1f, 0x1.c823ep-1f, 0x1.e3437ep-1f,
    0x1p+0f, 0x1.0f38fap+0f, 0x1.1f59acp+0f, 0x1.306fep+0f,
    0x1.428a3p+0f, 0x1.55b81p+0f, 0x1.6a09e6p+0f, 0x1.7f910ep+0f,
    0x1.965feap+0f, 0x1.ae89fap+0f, 0x1.c823ep+0f, 0x1.e3437ep+0f,
    0x1p+1f, 0x1.0f38fap+1f, 0x1.1f59acp+1f, 0x1.306fep+1f,
    0x1.428a3p+1f, 0x1.55b81p+1f, 0x1.6a09e6p+1f, 0x1.7f910ep+1f,
    0x1.965feap+1f, 0x1.ae89fap+1f, 0x1.c823ep+1f, 0x1.e3437ep+1f,
    0x1p+2f
};

static float history_at(const gp100_pitch_shifter_t *shifter, uint32_t index)
{
    return shifter->history[index & HISTORY_MASK];
}

/* The input `delay` samples before sample `newest` (Catmull-Rom interpolation). Always inlined: the voice loops call it
 * every sample, and with four callers GCC would stop inlining it on its own. */
static inline __attribute__((always_inline)) float read_at(const gp100_pitch_shifter_t *shifter, uint32_t newest,
                                                           float delay)
{
    uint32_t back = (uint32_t)delay;
    float t = 1.0f - (delay - (float)back);
    uint32_t i = newest - back - 1u;
    float xm1 = history_at(shifter, i - 1u);
    float x0 = history_at(shifter, i);
    float x1 = history_at(shifter, i + 1u);
    float x2 = history_at(shifter, i + 2u);
    float c1 = 0.5f * (x1 - xm1);
    float c2 = xm1 - 2.5f * x0 + 2.0f * x1 - 0.5f * x2;
    float c3 = 0.5f * (x2 - xm1) + 1.5f * (x0 - x1);

    return ((c3 * t + c2) * t + c1) * t + x0;
}

static float drift_of(float ratio)
{
    return fabsf(ratio - 1.0f);
}

static uint32_t fade_length(float ratio)
{
    float drift = drift_of(ratio);
    float length = drift > 0.0f ? FADE_BUDGET / drift : (float)FADE_MAX;

    return length >= (float)FADE_MAX ? FADE_MAX : (length < 16.0f ? 16u : (uint32_t)length);
}

/* The shortest jump: long enough that the fade ends before the next jump, and that one voice jumps at most every other
 * 64-frame block. */
static uint32_t lag_min(float ratio)
{
    float drift = drift_of(ratio);
    float by_fade = ceilf((float)fade_length(ratio) * drift);
    float by_blocks = ceilf(128.0f * drift);
    float lag = by_fade > by_blocks ? by_fade : by_blocks;

    return lag > (float)LAG_MIN ? (uint32_t)lag : LAG_MIN;
}

static float up_threshold(float ratio)
{
    return MIN_DELAY + 1.0f + (float)fade_length(ratio) * (ratio - 1.0f);
}

static float down_threshold(float ratio, uint32_t lag_span)
{
    return (float)(lag_min(ratio) + lag_span) + DOWN_MARGIN;
}

/* Samples until the voice must jump (0 = now), or a large number when it does not need to. */
static float samples_until_jump(const gp100_pitch_voice_t *voice, float ratio, uint32_t lag_span)
{
    if (ratio > 1.0f) {
        float left = (voice->delay - up_threshold(ratio)) / (ratio - 1.0f);
        return left > 0.0f ? left : 0.0f;
    }
    if (ratio < 1.0f) {
        float left = (down_threshold(ratio, lag_span) - voice->delay) / (1.0f - ratio);
        return left > 0.0f ? left : 0.0f;
    }
    /* Unison: no drift, but come back close to the input after a change from a lower pitch (soon, not urgently: a jump in the
     * middle of the last one's fade clicks). */
    return voice->fade_left == 0u && voice->delay > (float)(LAG_MIN + REFINE_RADIUS) + DOWN_MARGIN ? 64.0f : 1.0e9f;
}

/* Dot product of two contiguous runs, four partial sums so the multiply-adds do not wait for each other. */
static float dot(const float *a, const float *b, size_t n)
{
    float s0 = 0.0f;
    float s1 = 0.0f;
    float s2 = 0.0f;
    float s3 = 0.0f;
    size_t k;

    for (k = 0u; k + 4u <= n; k += 4u) {
        s0 += a[k] * b[k];
        s1 += a[k + 1u] * b[k + 1u];
        s2 += a[k + 2u] * b[k + 2u];
        s3 += a[k + 3u] * b[k + 3u];
    }
    for (; k < n; ++k) {
        s0 += a[k] * b[k];
    }
    return (s0 + s1) + (s2 + s3);
}

/* `n` values of a ring buffer from index `first` on, as one contiguous run: in place, or copied to `copy` where the run
 * wraps around the end of the buffer. */
static const float *run_of(const float *ring, uint32_t mask, uint32_t first, uint32_t n, float *copy)
{
    uint32_t at = first & mask;
    uint32_t k;

    if (at + n <= mask + 1u) {
        return &ring[at];
    }
    for (k = 0u; k < n; ++k) {
        copy[k] = ring[(first + k) & mask];
    }
    return copy;
}

/* Normalised correlation of `reference` (n values) with the windows of `candidates` starting at 0..count-1: the start of
 * the best one, and its position between samples from a parabola through the neighbouring scores (-0.5..0.5).
 * Not inlined: best_lag calls it twice, and a search block runs from a cold cache, where one shared copy is cheaper. */
static __attribute__((noinline, noclone)) float best_window(const float *reference, const float *candidates, size_t n,
                                                           size_t count)
{
    float scores[SEARCH_LAGS];
    float energy = 0.0f;
    float reference_energy = 0.0f;
    size_t best = 0u;
    size_t s;

    for (s = 0u; s < n; ++s) {
        energy += candidates[s] * candidates[s];
        reference_energy += reference[s] * reference[s];
    }
    for (s = 0u; s < count; ++s) {
        scores[s] = dot(reference, candidates + s, n) / sqrtf(energy * reference_energy + 1.0e-20f);
        if (scores[s] > scores[best]) {
            best = s;
        }
        if (s + 1u < count) {
            energy += candidates[s + n] * candidates[s + n] - candidates[s] * candidates[s];
            if (energy < 0.0f) {
                energy = 0.0f;
            }
        }
    }
    if (best > 0u && best + 1u < count) {
        float curve = scores[best - 1u] - 2.0f * scores[best] + scores[best + 1u];
        if (curve < 0.0f) {
            float offset = 0.5f * (scores[best - 1u] - scores[best + 1u]) / curve;
            if (offset > -0.5f && offset < 0.5f) {
                return (float)best + offset;
            }
        }
    }
    return (float)best;
}

/* The lag (samples, within [low, high]) at which the signal before `end` best matches itself: `direction` -1 for an
 * earlier copy (the pointer jumps back), +1 for a later one.
 * 1. The running autocorrelation of 16-sample sums gives the period multiple (it costs nothing here).
 * 2. 8-sample sums, a few lags around it, place it to within a few samples.
 * 3. The full signal, a few lags around that, places it between samples. */
static float best_lag(const gp100_pitch_shifter_t *shifter, uint32_t end, int direction, uint32_t low, uint32_t high)
{
    float reference_copy[SEARCH_WINDOW];
    float candidates_copy[SEARCH_WINDOW + SEARCH_LAGS - 1u];
    const float *reference;
    const float *candidates;
    uint32_t group = (shifter->written >> 4) - 1u;    /* the newest whole 16-sample group */
    float inverse_root_now = shifter->inverse_root[group & (GP100_PITCH_GROUPS - 1u)];
    uint32_t lag16_low = (low + 15u) >> 4;
    uint32_t lag16_high = high >> 4;
    uint32_t lag16 = lag16_low;
    float best_score = -1.0e30f;
    float centre;
    uint32_t coarse_end = (end >> 3) - 1u;
    uint32_t first;
    uint32_t start;
    uint32_t stop;
    uint32_t count;
    uint32_t lag;

    if (shifter->energy <= 1.0e-9f) {
        /* silence: any jump will do. The lower voice ends as close to the input as it can. The upper one must not: when a
         * note starts it soon needs the next jump, and by then a whole period of the note has to be there. */
        return (float)(shifter->mono ? (low + high) / 2u : direction < 0 ? low + SILENT_LAG : high);
    }
    if (lag16_low < 4u) {
        lag16_low = 4u;
    }
    if (lag16_high > 3u + shifter->acf_lags) {
        lag16_high = 3u + shifter->acf_lags;
    }
    for (lag = lag16_low; lag <= lag16_high; ++lag) {
        float inverse_root_then = shifter->inverse_root[(group - lag) & (GP100_PITCH_GROUPS - 1u)];
        float position = lag16_high > lag16_low ? (float)(lag - lag16_low) / (float)(lag16_high - lag16_low) : 0.0f;
        float score = shifter->acf[lag - 4u] * inverse_root_now * inverse_root_then -
                      LAG_BIAS * (direction < 0 ? position : 1.0f - position);
        if (score > best_score) {
            best_score = score;
            lag16 = lag;
        }
    }

    /* 8-sample sums: COARSE_RADIUS groups of 8 either side of 2*lag16 */
    {
        uint32_t lag8_low = (low + 7u) >> 3;
        uint32_t lag8_high = high >> 3;
        uint32_t from = 2u * lag16 > lag8_low + COARSE_RADIUS ? 2u * lag16 - COARSE_RADIUS : lag8_low;
        uint32_t to = 2u * lag16 + COARSE_RADIUS < lag8_high ? 2u * lag16 + COARSE_RADIUS : lag8_high;

        if (to < from) {
            to = from;
        }
        if (to - from >= SEARCH_LAGS) {
            to = from + SEARCH_LAGS - 1u;
        }
        count = to - from + 1u;
        reference = run_of(shifter->coarse, COARSE_MASK, coarse_end - (COARSE_WINDOW - 1u), COARSE_WINDOW, reference_copy);
        first = direction < 0 ? coarse_end - to - (COARSE_WINDOW - 1u) : coarse_end + from - (COARSE_WINDOW - 1u);
        candidates = run_of(shifter->coarse, COARSE_MASK, first, COARSE_WINDOW + count - 1u, candidates_copy);
        centre = best_window(reference, candidates, COARSE_WINDOW, count);
        centre = 8.0f * (direction < 0 ? (float)to - centre : (float)from + centre);
    }

    /* full signal: REFINE_RADIUS samples either side */
    start = centre - (float)REFINE_RADIUS > (float)low ? (uint32_t)(centre + 0.5f) - REFINE_RADIUS : low;
    stop = start + 2u * REFINE_RADIUS < high ? start + 2u * REFINE_RADIUS : high;
    if (stop < start) {
        stop = start;
    }
    count = stop - start + 1u;
    {
        const uint32_t window = shifter->mono ? REFINE_WINDOW : CHORD_REFINE_WINDOW;

        reference = run_of(shifter->history, HISTORY_MASK, end - (window - 1u), window, reference_copy);
        first = direction < 0 ? end - stop - (window - 1u) : end + start - (window - 1u);
        candidates = run_of(shifter->history, HISTORY_MASK, first, window + count - 1u, candidates_copy);
        centre = best_window(reference, candidates, window, count);
    }
    /* window index -> lag: going back, later windows are shorter lags */
    return direction < 0 ? (float)stop - centre : (float)start + centre;
}

/* The pointer goes on at `new_delay`; the old one fades out over `fade` samples. */
static void splice(gp100_pitch_voice_t *voice, float new_delay, uint32_t fade)
{
    /* the fade turns the phasor by pi/fade per sample (at most pi/16): short series are exact in float */
    float angle = fade > 0u ? 3.14159265f / (float)fade : 0.0f;
    float a2 = angle * angle;

    voice->fade_delay = voice->delay;
    voice->delay = new_delay;
    voice->fade_left = fade;
    voice->fade_cos = 1.0f;
    voice->fade_sin = 0.0f;
    voice->fade_turn_cos = 1.0f - a2 * (0.5f - a2 * (1.0f / 24.0f - a2 * (1.0f / 720.0f)));
    voice->fade_turn_sin = angle * (1.0f - a2 * (1.0f / 6.0f - a2 * (1.0f / 120.0f)));
}

/* `low` and `high`: the lags the jump may have. */
static void jump_within(gp100_pitch_shifter_t *shifter, gp100_pitch_voice_t *voice, float ratio, uint32_t low,
                        uint32_t high)
{
    uint32_t newest = shifter->written - 1u;
    uint32_t end = newest - (uint32_t)voice->delay;     /* the input sample at the pointer */
    uint32_t fade = fade_length(ratio);
    float new_delay;

    if (ratio > 1.0f) {
        float lag = best_lag(shifter, end, -1, low, high);
        new_delay = voice->delay + lag;
        /* the old pointer keeps closing in during the fade: shorten the fade if it would reach the newest input */
        if ((voice->delay - MIN_DELAY) < (float)fade * (ratio - 1.0f)) {
            fade = (uint32_t)((voice->delay - MIN_DELAY) / (ratio - 1.0f));
            if (fade < 16u) {
                fade = 16u;                         /* right after a knob change: the old pointer waits at MIN_DELAY */
            }
        }
    } else {
        float room = voice->delay - DOWN_MARGIN;
        float lag;

        if (room < (float)LAG_MIN) {
            return;
        }
        if ((float)high > room) {
            high = (uint32_t)room;
        }
        if (low > high) {
            low = high;
        }
        lag = best_lag(shifter, end, +1, low, high);
        new_delay = voice->delay - lag;
    }
    if (new_delay > MAX_DELAY) {
        new_delay = MAX_DELAY;
    }
    splice(voice, new_delay, fade);
}

static void jump(gp100_pitch_shifter_t *shifter, gp100_pitch_voice_t *voice, float ratio)
{
    uint32_t low = lag_min(ratio);

    jump_within(shifter, voice, ratio, low, low + shifter->lag_span);
}

/* The lag, in 16-sample groups within [low, high], after which the input of the last 20 to 40 ms repeats itself best; of
 * equally good ones the shortest. It costs a look at the running autocorrelation, so it can be asked in every block. */
static uint32_t common_period(const gp100_pitch_shifter_t *shifter, uint32_t low, uint32_t high)
{
    uint32_t group = (shifter->written >> 4) - 1u;
    uint32_t last = high >> 4;
    uint32_t lag = (low + 15u) >> 4;
    uint32_t best = lag;
    float inverse_root_now = shifter->inverse_root[group & (GP100_PITCH_GROUPS - 1u)];
    float bias = 0.0f;
    float best_score = -1.0e30f;
    float bias_step;

    if (shifter->energy <= 1.0e-9f) {
        return best;
    }
    if (last > 3u + shifter->acf_lags) {
        last = 3u + shifter->acf_lags;
    }
    bias_step = last > lag ? LAG_BIAS / (float)(last - lag) : 0.0f;
    for (; lag <= last; ++lag) {
        float score = shifter->acf[lag - 4u] * inverse_root_now *
                      shifter->inverse_root[(group - lag) & (GP100_PITCH_GROUPS - 1u)] - bias;

        bias += bias_step;
        if (score > best_score) {
            best_score = score;
            best = lag;
        }
    }
    return best;
}

/* The lower voice falls behind the input. As soon as the input repeats itself within what lies ahead of the pointer, it
 * jumps forward by that lag: a single note keeps it close to the input, only a chord lets it fall back a whole common
 * period. */
static void plan_down_jump(gp100_pitch_shifter_t *shifter, float ratio)
{
    gp100_pitch_voice_t *voice = &shifter->low;
    uint32_t low = lag_min(ratio);
    uint32_t high = low + shifter->lag_span;
    uint32_t period;

    if (low < DOWN_LAG_MIN) {
        low = DOWN_LAG_MIN;
    }
    if (voice->fade_left != 0u || voice->delay < (float)(low + 8u) + DOWN_MARGIN) {
        return;
    }
    period = 16u * common_period(shifter, low, high);
    if (voice->delay >= (float)(period + 8u) + DOWN_MARGIN) {
        jump_within(shifter, voice, ratio, period - 24u, period + 24u);
    }
}

/* At the start of a block: start the jump that is due first. The upper voice jumps up to three blocks early. A block never
 * searches twice (that would double its worst case): the voices take turns, which is enough because one voice needs a jump
 * at most every other block (lag_min). Only right after a knob change can the waiting voice reach MIN_DELAY; it then holds
 * there until the next block. */
static void plan_jumps(gp100_pitch_shifter_t *shifter, float high_ratio, float low_ratio, size_t frame_count)
{
    float soon = 3.0f * (float)frame_count;

    if (samples_until_jump(&shifter->high, high_ratio, shifter->lag_span) <= soon) {
        jump(shifter, &shifter->high, high_ratio);
    } else if (low_ratio < 1.0f) {
        plan_down_jump(shifter, low_ratio);
    } else if (samples_until_jump(&shifter->low, low_ratio, shifter->lag_span) <= soon) {
        jump(shifter, &shifter->low, low_ratio);
    }
}

/* Was a string struck in the run of input that starts at `first`? Its treble (the second difference) then has far more
 * energy than any block before it. Held notes, chords that beat, vibrato and hiss do not reach that. */
static bool attack_in(gp100_pitch_shifter_t *shifter, uint32_t first, size_t run)
{
    float before = history_at(shifter, first - 1u);
    float step_before = before - history_at(shifter, first - 2u);
    float energy = 0.0f;
    float loudest = ATTACK_FLOOR;
    size_t i;

    for (i = 0u; i < run; ++i) {
        float now = history_at(shifter, first + (uint32_t)i);
        float step = now - before;
        float bend = step - step_before;

        energy += bend * bend;
        before = now;
        step_before = step;
    }
    for (i = 0u; i < GP100_PITCH_ATTACK_BLOCKS; ++i) {
        loudest = shifter->treble[i] > loudest ? shifter->treble[i] : loudest;
    }
    shifter->treble[shifter->treble_at] = energy;
    shifter->treble_at = shifter->treble_at + 1u < GP100_PITCH_ATTACK_BLOCKS ? shifter->treble_at + 1u : 0u;
    if (shifter->attack_wait != 0u) {
        --shifter->attack_wait;
        return false;
    }
    if (energy <= ATTACK_RISE * loudest) {
        return false;
    }
    shifter->attack_wait = ATTACK_GAP;
    return true;
}

/* Every 16 samples: the newest 16-sample sum enters the running autocorrelation (time constant about 18 ms). */
static void update_autocorrelation(gp100_pitch_shifter_t *shifter, uint32_t group)
{
    float g = shifter->coarse[(group << 1) & COARSE_MASK] + shifter->coarse[((group << 1) + 1u) & COARSE_MASK];
    const float keep = 0.98f;
    uint32_t slot = group & (GP100_PITCH_GROUPS - 1u);
    const float *older = &shifter->groups[slot + GP100_PITCH_GROUPS - 4u];     /* lag 4 groups, then further back */
    size_t lag;

    shifter->groups[slot] = g;
    shifter->groups[slot + GP100_PITCH_GROUPS] = g;
    shifter->energy = keep * shifter->energy + g * g;
    shifter->inverse_root[slot] = 1.0f / sqrtf(shifter->energy + 1.0e-20f);  /* here, not in the search: keeps that block short */
    for (lag = 0u; lag < shifter->acf_lags; ++lag) {
        shifter->acf[lag] = keep * shifter->acf[lag] + g * older[-(ptrdiff_t)lag];
    }
}

/* The left channel of a run of frames enters the history, the 8-sample sums and the autocorrelation. Always inlined,
 * like read_at, so that Pitch's loops stay as they were when the mono voice below was added. */
static inline __attribute__((always_inline)) void write_history(gp100_pitch_shifter_t *shifter,
                                                                const float *interleaved_stereo, size_t run)
{
    uint32_t first = shifter->written;
    size_t frame;

    for (frame = 0u; frame < run; ++frame) {
        uint32_t newest = first + (uint32_t)frame;
        float input = interleaved_stereo[frame * 2u];

        shifter->history[newest & HISTORY_MASK] = input;
        shifter->coarse_sum += input;
        if ((newest & 7u) == 7u) {
            shifter->coarse[(newest >> 3) & COARSE_MASK] = shifter->coarse_sum;
            shifter->coarse_sum = 0.0f;
            if ((newest & 15u) == 15u) {
                update_autocorrelation(shifter, newest >> 4);
            }
        }
    }
    shifter->written = first + (uint32_t)run;
}

/* One voice over a run of frames whose input is already in the history (the first one at `newest`). The state is held in
 * locals so it stays in registers for the whole run. */
static void run_voice(const gp100_pitch_shifter_t *shifter, gp100_pitch_voice_t *voice, uint32_t newest, float step,
                      float *out, size_t frame_count)
{
    float delay = voice->delay;
    float fade_delay = voice->fade_delay;
    float c = voice->fade_cos;
    float s = voice->fade_sin;
    const float turn_cos = voice->fade_turn_cos;
    const float turn_sin = voice->fade_turn_sin;
    uint32_t fade_left = voice->fade_left;
    float previous_input = voice->previous_filter_input;
    float previous_output = voice->previous_filter_output;
    size_t frame;

    for (frame = 0u; frame < frame_count; ++frame, ++newest) {
        float value = read_at(shifter, newest, delay);
        float filter_input;
        float output;

        if (fade_left != 0u) {
            float old = read_at(shifter, newest, fade_delay);
            float next_c = c * turn_cos - s * turn_sin;

            value = value * (0.5f - 0.5f * c) + old * (0.5f + 0.5f * c);
            s = s * turn_cos + c * turn_sin;
            c = next_c;
            fade_delay += step;
            if (fade_delay < MIN_DELAY) {
                fade_delay = MIN_DELAY;
            }
            --fade_left;
        }
        delay += step;
        if (delay < MIN_DELAY) {
            delay = MIN_DELAY;
        } else if (delay > MAX_DELAY) {
            delay = MAX_DELAY;
        }
        filter_input = value * WET_GAIN;
        output = filter_input * 0x1.11cf44p-1f +
                 previous_input * 0x1.11cf44p-1f -
                 previous_output * 0x1.1cf444p-4f;
        previous_input = filter_input;
        previous_output = output;
        out[frame] = output;
    }
    voice->delay = delay;
    voice->fade_delay = fade_delay;
    voice->fade_cos = c;
    voice->fade_sin = s;
    voice->fade_left = fade_left;
    voice->previous_filter_input = previous_input;
    voice->previous_filter_output = previous_output;
}

/* run_voice for a pointer whose speed changes by `step_delta` every sample (a bend). */
static void run_voice_ramp(const gp100_pitch_shifter_t *shifter, gp100_pitch_voice_t *voice, uint32_t newest,
                           float step, float step_delta, float *out, size_t frame_count)
{
    float delay = voice->delay;
    float fade_delay = voice->fade_delay;
    float c = voice->fade_cos;
    float s = voice->fade_sin;
    const float turn_cos = voice->fade_turn_cos;
    const float turn_sin = voice->fade_turn_sin;
    uint32_t fade_left = voice->fade_left;
    float previous_input = voice->previous_filter_input;
    float previous_output = voice->previous_filter_output;
    size_t frame;

    for (frame = 0u; frame < frame_count; ++frame, ++newest) {
        float value = read_at(shifter, newest, delay);
        float filter_input;
        float output;

        if (fade_left != 0u) {
            float old = read_at(shifter, newest, fade_delay);
            float next_c = c * turn_cos - s * turn_sin;

            value = value * (0.5f - 0.5f * c) + old * (0.5f + 0.5f * c);
            s = s * turn_cos + c * turn_sin;
            c = next_c;
            fade_delay += step;
            if (fade_delay < MIN_DELAY) {
                fade_delay = MIN_DELAY;
            }
            --fade_left;
        }
        delay += step;
        step += step_delta;
        if (delay < MIN_DELAY) {
            delay = MIN_DELAY;
        } else if (delay > MAX_DELAY) {
            delay = MAX_DELAY;
        }
        filter_input = value * WET_GAIN;
        output = filter_input * 0x1.11cf44p-1f +
                 previous_input * 0x1.11cf44p-1f -
                 previous_output * 0x1.1cf444p-4f;
        previous_input = filter_input;
        previous_output = output;
        out[frame] = output;
    }
    voice->delay = delay;
    voice->fade_delay = fade_delay;
    voice->fade_cos = c;
    voice->fade_sin = s;
    voice->fade_left = fade_left;
    voice->previous_filter_input = previous_input;
    voice->previous_filter_output = previous_output;
}

/* A new pitch is slid to like P-Bend's (a time constant of 10 ms): a pointer that changes its speed at once, in the middle of
 * a fade or close to the newest input, clicks. */
static float bend_to(float bend, int8_t pitch)
{
    const float rest = (float)pitch - bend;

    return fabsf(rest) < 0.01f ? (float)pitch : bend + 0.135f * rest;
}

static float ratio_of(float bend, int8_t pitch)
{
    return bend == (float)pitch ? pitch_ratios[(int)pitch + 24] : exp2f(bend * (1.0f / 12.0f));
}

static bool parameters_valid(int8_t high_pitch,
                             int8_t low_pitch,
                             uint8_t dry,
                             uint8_t high_level,
                             uint8_t low_level)
{
    return high_pitch >= 0 && high_pitch <= 24 &&
           low_pitch >= -24 && low_pitch <= 0 && dry <= 99u &&
           high_level <= 99u && low_level <= 99u;
}

static void set_parameters(gp100_pitch_shifter_t *shifter,
                           int8_t high_pitch,
                           int8_t low_pitch,
                           uint8_t dry,
                           uint8_t high_level,
                           uint8_t low_level,
                           bool at_once)
{
    shifter->high_pitch = high_pitch;
    shifter->low_pitch = low_pitch;
    if (!at_once) {
        return;
    }
    shifter->high_bend = (float)high_pitch;
    shifter->low_bend = (float)low_pitch;
    shifter->dry_mix = (float)dry * 0.01f;
    shifter->high_mix = (float)high_level * 0.01f;
    shifter->low_mix = (float)low_level * 0.01f;
}

bool gp100_pitch_shifter_reset(gp100_pitch_shifter_t *shifter,
                                    int8_t high_pitch,
                                    int8_t low_pitch,
                                    uint8_t dry,
                                    uint8_t high_level,
                                    uint8_t low_level)
{
    if (shifter == NULL || !parameters_valid(
            high_pitch, low_pitch, dry, high_level, low_level)) {
        return false;
    }
    memset(shifter, 0, sizeof(*shifter));
    set_parameters(shifter, high_pitch, low_pitch, dry, high_level, low_level, true);
    shifter->high.delay = MIN_DELAY + 1.0f;
    shifter->low.delay = MIN_DELAY + 1.0f;
    shifter->acf_lags = GP100_PITCH_ACF_LAGS;
    shifter->lag_span = GP100_PITCH_LAG_SPAN;
    shifter->configured = true;
    return true;
}

bool gp100_pitch_shifter_process(gp100_pitch_shifter_t *shifter,
                                      int8_t high_pitch,
                                      int8_t low_pitch,
                                      uint8_t dry,
                                      uint8_t high_level,
                                      uint8_t low_level,
                                      float *interleaved_stereo,
                                      size_t frame_count,
                                      bool enabled)
{
    size_t frame;
    float high_ratio;
    float low_ratio;
    float high_step;
    float low_step;
    float high_step_delta = 0.0f;
    float low_step_delta = 0.0f;

    if (shifter == NULL || !shifter->configured || !parameters_valid(
            high_pitch, low_pitch, dry, high_level, low_level) ||
        (frame_count != 0u && interleaved_stereo == NULL) ||
        frame_count > SIZE_MAX / 2u) {
        return false;
    }
    set_parameters(shifter, high_pitch, low_pitch, dry, high_level, low_level, !enabled);
    if (!enabled || frame_count == 0u) {
        return true;
    }
    high_ratio = ratio_of(shifter->high_bend, high_pitch);
    low_ratio = ratio_of(shifter->low_bend, low_pitch);
    high_step = 1.0f - high_ratio;
    low_step = 1.0f - low_ratio;
    if (shifter->high_bend != (float)high_pitch || shifter->low_bend != (float)low_pitch) {
        shifter->high_bend = bend_to(shifter->high_bend, high_pitch);
        shifter->low_bend = bend_to(shifter->low_bend, low_pitch);

        const float high_end = ratio_of(shifter->high_bend, high_pitch);
        const float low_end = ratio_of(shifter->low_bend, low_pitch);

        high_step_delta = (high_ratio - high_end) / (float)frame_count;
        low_step_delta = (low_ratio - low_end) / (float)frame_count;
        high_ratio = fmaxf(high_ratio, high_end);       /* jumps are planned for the faster drift */
        low_ratio = fminf(low_ratio, low_end);
    }
    plan_jumps(shifter, high_ratio, low_ratio, frame_count);
    while (frame_count != 0u) {
        size_t run = frame_count < RUN_FRAMES ? frame_count : RUN_FRAMES;
        uint32_t first = shifter->written;
        float high[RUN_FRAMES];
        float low[RUN_FRAMES];

        /* the voices read at least MIN_DELAY behind each frame, so the whole run can enter the history first */
        write_history(shifter, interleaved_stereo, run);
        if (attack_in(shifter, first, run) && low_ratio < 1.0f && shifter->low.delay > ATTACK_DELAY + (float)LAG_MIN) {
            if (shifter->low.fade_left != 0u && shifter->low.fade_cos > 0.0f) {
                shifter->low.delay = shifter->low.fade_delay;       /* in the middle of a fade: go on from the louder one */
            }
            splice(&shifter->low, ATTACK_DELAY, ATTACK_FADE);
        }
        if (high_step_delta == 0.0f && low_step_delta == 0.0f) {
            run_voice(shifter, &shifter->high, first, high_step, high, run);
            run_voice(shifter, &shifter->low, first, low_step, low, run);
        } else {
            run_voice_ramp(shifter, &shifter->high, first, high_step, high_step_delta, high, run);
            run_voice_ramp(shifter, &shifter->low, first, low_step, low_step_delta, low, run);
            high_step += high_step_delta * (float)run;
            low_step += low_step_delta * (float)run;
        }

        const float high_before = shifter->high_mix, low_before = shifter->low_mix, dry_before = shifter->dry_mix;
        shifter->high_mix = gp100_gain_follow(high_before, (float)high_level * 0.01f);
        shifter->low_mix = gp100_gain_follow(low_before, (float)low_level * 0.01f);
        shifter->dry_mix = gp100_gain_follow(dry_before, (float)dry * 0.01f);
        gp100_gain_ramp_t high_ramp = gp100_gain_ramp(high_before, shifter->high_mix, run);
        gp100_gain_ramp_t low_ramp = gp100_gain_ramp(low_before, shifter->low_mix, run);
        gp100_gain_ramp_t dry_ramp = gp100_gain_ramp(dry_before, shifter->dry_mix, run);
        for (frame = 0u; frame < run; ++frame) {
            float output = high[frame] * gp100_gain_ramp_next(&high_ramp) * 0.7f +
                           low[frame] * gp100_gain_ramp_next(&low_ramp) * 0.7f +
                           interleaved_stereo[frame * 2u] * gp100_gain_ramp_next(&dry_ramp);

            interleaved_stereo[frame * 2u] = output;
            interleaved_stereo[frame * 2u + 1u] = output;
        }
        interleaved_stereo += run * 2u;
        frame_count -= run;
    }
    return true;
}

void gp100_pitch_shifter_voices(gp100_pitch_shifter_t *shifter,
                                const float *interleaved_stereo,
                                float *high,
                                float *low,
                                size_t frame_count)
{
    const float high_ratio = pitch_ratios[(int)shifter->high_pitch + 24];
    const float low_ratio = pitch_ratios[(int)shifter->low_pitch + 24];

    plan_jumps(shifter, high_ratio, low_ratio, frame_count);
    while (frame_count != 0u) {
        size_t run = frame_count < RUN_FRAMES ? frame_count : RUN_FRAMES;
        uint32_t first = shifter->written;

        write_history(shifter, interleaved_stereo, run);
        if (attack_in(shifter, first, run) && low_ratio < 1.0f && shifter->low.delay > ATTACK_DELAY + (float)LAG_MIN) {
            if (shifter->low.fade_left != 0u && shifter->low.fade_cos > 0.0f) {
                shifter->low.delay = shifter->low.fade_delay;
            }
            splice(&shifter->low, ATTACK_DELAY, ATTACK_FADE);
        }
        run_voice(shifter, &shifter->high, first, 1.0f - high_ratio, high, run);
        run_voice(shifter, &shifter->low, first, 1.0f - low_ratio, low, run);
        interleaved_stereo += run * 2u;
        high += run;
        low += run;
        frame_count -= run;
    }
}

void gp100_pitch_mono_reset(gp100_pitch_mono_t *mono, float ratio)
{
    memset(mono, 0, sizeof(*mono));
    mono->shifter.high.delay = MIN_DELAY + 1.0f;
    mono->shifter.acf_lags = GP100_PITCH_MONO_ACF_LAGS;
    mono->shifter.mono = true;
    mono->shifter.lag_span = GP100_PITCH_MONO_LAG_SPAN;
    mono->shifter.configured = true;
    mono->ratio = ratio;
}

void gp100_pitch_mono_process(gp100_pitch_mono_t *mono,
                              float ratio,
                              const float *interleaved_stereo,
                              float *out,
                              size_t frame_count)
{
    gp100_pitch_shifter_t *shifter = &mono->shifter;
    const float start = mono->ratio;
    float plan_ratio = ratio;
    float step = 1.0f - start;
    const float step_delta = frame_count != 0u ? ((1.0f - ratio) - step) / (float)frame_count : 0.0f;

    /* Plan the jump with the block's end ratio, or with the start ratio while the drift slows down (the start is then
     * the faster one and decides when the pointer reaches its limit). */
    if (drift_of(start) > drift_of(ratio) && (start - 1.0f) * (ratio - 1.0f) > 0.0f) {
        plan_ratio = start;
    }
    if (samples_until_jump(&shifter->high, plan_ratio, shifter->lag_span) <= 3.0f * (float)frame_count) {
        jump(shifter, &shifter->high, plan_ratio);
    }
    while (frame_count != 0u) {
        size_t run = frame_count < RUN_FRAMES ? frame_count : RUN_FRAMES;
        uint32_t first = shifter->written;

        write_history(shifter, interleaved_stereo, run);
        run_voice_ramp(shifter, &shifter->high, first, step, step_delta, out, run);
        step += step_delta * (float)run;
        interleaved_stereo += run * 2u;
        out += run;
        frame_count -= run;
    }
    mono->ratio = ratio;
}
