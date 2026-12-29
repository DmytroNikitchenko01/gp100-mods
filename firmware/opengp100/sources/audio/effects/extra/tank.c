#include "audio/effects/extra/tank.h"

#include <string.h>

#include "audio/dsp/lfo_internal.h"

/* The lines lie in the SDRAM and do not fit the data cache, so nearly every cache line of a block is a miss. The loops below go by
 * cache lines of 8 samples and ask for the one after the next while they work on this one. Where the ring ends, that one is at its
 * start; past the block's last sample they ask for nothing. */
enum { FETCH_LINE = 8, FETCH_AHEAD = 2 * FETCH_LINE };

static inline __attribute__((always_inline)) void fetch_at(const float *samples, uint32_t size, uint32_t at)
{
    __builtin_prefetch(&samples[at >= size ? at - size : at]);
}

/* samples[at] is what the loop needs next, `left` samples before the end of the block. */
static inline __attribute__((always_inline)) void fetch(const float *samples, uint32_t size, uint32_t at, size_t left)
{
    if (left > FETCH_LINE) {
        fetch_at(samples, size, at + (uint32_t)(left > FETCH_AHEAD ? FETCH_AHEAD : left - 1u));
    }
}

/* Before the loop: the second cache line, which the loop itself does not ask for. */
static inline __attribute__((always_inline)) void fetch_second(const float *samples, uint32_t size, uint32_t at, size_t frames)
{
    if (frames > FETCH_LINE) {
        fetch_at(samples, size, at + FETCH_LINE);
    }
}

/* How many samples from here on lie in a row, at most a cache line's worth. */
static inline __attribute__((always_inline)) size_t row(size_t left, uint32_t to_end)
{
    const size_t most = left < FETCH_LINE ? left : FETCH_LINE;
    return most < to_end ? most : to_end;
}

void gp100_tank_write(gp100_extra_line_t *line, float *samples, uint32_t size, const float *in, size_t frames)
{
    uint32_t next = line->next;

    fetch_second(samples, size, next, frames);
    for (size_t i = 0u; i < frames;) {
        const size_t run = row(frames - i, size - next);

        fetch(samples, size, next, frames - i);
        #pragma GCC unroll 1
        for (size_t k = 0u; k < run; ++k) {
            samples[next + k] = in[i + k];
        }
        i += run;
        next = next + (uint32_t)run == size ? 0u : next + (uint32_t)run;
    }
    line->next = next;
    line->filled = line->filled + frames < size ? line->filled + (uint32_t)frames : size;
}

void gp100_tank_add(const gp100_extra_line_t *line, const float *samples, uint32_t size, uint32_t delay, float gain,
                    float *out, size_t frames)
{
    const uint32_t back = delay + (uint32_t)frames;
    size_t i = back > line->filled ? back - line->filled : 0u; /* before that: silence */
    uint32_t at = line->next + size - back + (uint32_t)i;

    if (i >= frames) {
        return;
    }
    if (at >= size) {
        at -= size;
    }
    fetch_second(samples, size, at, frames - i);
    while (i < frames) {
        const size_t run = row(frames - i, size - at);
        const float *from = &samples[at];
        float *to = &out[i];

        fetch(samples, size, at, frames - i);
        if (run == FETCH_LINE) {
            #pragma GCC unroll 8
            for (size_t k = 0u; k < FETCH_LINE; ++k) {
                to[k] += gain * from[k];
            }
        } else {
            #pragma GCC unroll 1
            for (size_t k = 0u; k < run; ++k) {
                to[k] += gain * from[k];
            }
        }
        i += run;
        at = at + (uint32_t)run == size ? 0u : at + (uint32_t)run;
    }
}

void gp100_tank_allpass(gp100_extra_line_t *line, float *samples, uint32_t size, uint32_t delay, float gain, float *audio,
                        size_t frames)
{
    const size_t silent = delay > line->filled ? delay - line->filled : 0u;
    uint32_t next = line->next;
    uint32_t at = next >= delay ? next - delay : next + size - delay;

    fetch_second(samples, size, at, frames);
    if (delay != size) {
        fetch_second(samples, size, next, frames);
    }
    for (size_t i = 0u; i < frames;) {
        const size_t run = row(frames - i, size - (at > next ? at : next));

        fetch(samples, size, at, frames - i);
        if (delay != size) {
            fetch(samples, size, next, frames - i);
        }
        #pragma GCC unroll 1
        for (size_t k = 0u; k < run; ++k) {
            const float old = i + k < silent ? 0.0f : samples[at + k];
            const float now = audio[i + k] - gain * old;
            samples[next + k] = now;
            audio[i + k] = gain * now + old;
        }
        i += run;
        next = next + (uint32_t)run == size ? 0u : next + (uint32_t)run;
        at = at + (uint32_t)run == size ? 0u : at + (uint32_t)run;
    }
    line->next = next;
    line->filled = line->filled + frames < size ? line->filled + (uint32_t)frames : size;
}

void gp100_tank_allpass_moving(gp100_extra_line_t *line, float *samples, uint32_t size, float from, float to, float gain,
                               float *audio, size_t frames)
{
    const float slope = (to - from) / (float)frames;
    uint32_t next = line->next;
    uint32_t filled = line->filled;

    {
        const uint32_t whole = (uint32_t)from;

        fetch_second(samples, size, next >= whole ? next - whole : next + size - whole, frames);
        fetch_second(samples, size, next, frames);
    }
    for (size_t i = 0u; i < frames;) {
        const uint32_t first = (uint32_t)from;

        fetch(samples, size, next >= first ? next - first : next + size - first, frames - i);
        fetch(samples, size, next, frames - i);
        for (const size_t end = i + row(frames - i, FETCH_LINE); i < end; ++i) {
            const uint32_t whole = (uint32_t)from;
            const float part = from - (float)whole;
            const uint32_t at = next >= whole ? next - whole : next + size - whole;
            const uint32_t before = at == 0u ? size - 1u : at - 1u;
            const float old = whole < filled ? samples[at] + part * (samples[before] - samples[at]) : 0.0f;
            const float now = audio[i] - gain * old;
            samples[next] = now;
            audio[i] = gain * now + old;
            next = next + 1u == size ? 0u : next + 1u;
            filled += filled < size ? 1u : 0u;
            from += slope;
        }
    }
    line->next = next;
    line->filled = filled;
}

void gp100_tank_reset(gp100_tank_t *tank)
{
    memset(tank, 0, offsetof(gp100_tank_t, in_1));
    tank->half[0].at = (float)GP100_TANK_AP_A;
    tank->half[1].at = (float)GP100_TANK_AP_B;
}

typedef struct half_lines {
    float *moving, *wide, *second, *end;
    uint16_t moving_length, wide_length, second_length, end_length;
} half_lines_t;

__attribute__((noinline)) static void run_half(gp100_tank_half_t *half, const half_lines_t *is, float *audio, size_t frames, float goal, float damping, float damping_slope,
                     float decay, float slope, float diffusion)
{
    float low = half->low;

    gp100_tank_allpass_moving(&half->moving, is->moving, is->moving_length + GP100_TANK_MOVE, half->at, goal, -0.7f, audio,
                              frames);
    half->at = goal;
    gp100_tank_write(&half->wide, is->wide, is->wide_length + 64u, audio, frames);
    memset(audio, 0, frames * sizeof(*audio));
    gp100_tank_add(&half->wide, is->wide, is->wide_length + 64u, is->wide_length, 1.0f, audio, frames);
    for (size_t i = 0u; i < frames; ++i) {
        decay += slope;
        damping += damping_slope;
        low += damping * (audio[i] - low);
        audio[i] = decay * low;
    }
    half->low = low;
    gp100_tank_allpass(&half->second, is->second, is->second_length + 64u, is->second_length, diffusion, audio, frames);
    gp100_tank_write(&half->end, is->end, is->end_length + 64u, audio, frames);
}

void gp100_tank_process(gp100_tank_t *tank, float *mono, float *left, float *right, size_t frames, float seconds,
                        float damping, float move)
{
    /* The loop is 32,000 samples, passed with four gains; the measured decay is 1.09 times the formula's. */
    const float decay_goal = powf(10.0f, -0.593f / seconds);
    const float level_goal = 0.5f * powf(seconds * (1.0f / 1.5f), -0.31f);
    const float decay_step = (decay_goal - tank->decay) * 0.05f, level_step = (level_goal - tank->level) * 0.05f; /* 30 ms */
    float decay = tank->decay == 0.0f ? decay_goal : tank->decay; /* 0: the first block */
    float level = tank->level == 0.0f ? level_goal : tank->level;
    const float decay_end = tank->decay == 0.0f || decay + decay_step == decay ? decay_goal : decay + decay_step;
    const float level_end = tank->level == 0.0f || level + level_step == level ? level_goal : level + level_step;
    const float decay_slope = (decay_end - decay) / (float)frames, level_slope = (level_end - level) / (float)frames;
    const float damping_from = tank->damping == 0.0f ? damping : tank->damping; /* straight through the block */
    const float damping_slope = (damping - damping_from) / (float)frames;
    const float diffusion = fminf(fmaxf(decay_end + 0.15f, 0.25f), 0.5f);
    const half_lines_t a = {tank->moving_a, tank->long_a, tank->second_a, tank->end_a,
                            GP100_TANK_AP_A, GP100_TANK_LONG_A, GP100_TANK_AP2_A, GP100_TANK_END_A};
    const half_lines_t b = {tank->moving_b, tank->long_b, tank->second_b, tank->end_b,
                            GP100_TANK_AP_B, GP100_TANK_LONG_B, GP100_TANK_AP2_B, GP100_TANK_END_B};
    gp100_tank_half_t *const half_a = &tank->half[0];
    gp100_tank_half_t *const half_b = &tank->half[1];
    float to_a[64] = {0.0f}, to_b[64] = {0.0f};

    if (frames == 0u) {
        return;
    }
    gp100_tank_allpass(&tank->input[0], tank->in_1, GP100_TANK_IN_1, GP100_TANK_IN_1, 0.75f, mono, frames);
    gp100_tank_allpass(&tank->input[1], tank->in_2, GP100_TANK_IN_2, GP100_TANK_IN_2, 0.75f, mono, frames);
    gp100_tank_allpass(&tank->input[2], tank->in_3, GP100_TANK_IN_3, GP100_TANK_IN_3, 0.625f, mono, frames);
    gp100_tank_allpass(&tank->input[3], tank->in_4, GP100_TANK_IN_4, GP100_TANK_IN_4, 0.625f, mono, frames);

    /* Each half hears the end of the other one. */
    gp100_tank_add(&half_a->end, a.end, a.end_length + 64u, a.end_length - (uint32_t)frames, 1.0f, to_b, frames);
    gp100_tank_add(&half_b->end, b.end, b.end_length + 64u, b.end_length - (uint32_t)frames, 1.0f, to_a, frames);
    for (size_t i = 0u; i < frames; ++i) {
        const float gain = decay + decay_slope * (float)(i + 1u);
        to_a[i] = mono[i] + gain * to_a[i];
        to_b[i] = mono[i] + gain * to_b[i];
    }

    tank->phase += gp100_lfo_increment(0.9f / 44100.0f) * (uint32_t)frames;
    run_half(half_a, &a, to_a, frames, (float)GP100_TANK_AP_A + move * gp100_lfo_sine(tank->phase), damping_from, damping_slope, decay,
             decay_slope, diffusion);
    run_half(half_b, &b, to_b, frames, (float)GP100_TANK_AP_B + move * gp100_lfo_sine(tank->phase + 0x40000000u), damping_from, damping_slope,
             decay, decay_slope, diffusion);

    memset(left, 0, frames * sizeof(*left));
    memset(right, 0, frames * sizeof(*right));
    gp100_tank_add(&half_b->wide, b.wide, b.wide_length + 64u, 394u, 1.0f, left, frames);
    gp100_tank_add(&half_b->wide, b.wide, b.wide_length + 64u, 4407u, 1.0f, left, frames);
    gp100_tank_add(&half_b->second, b.second, b.second_length + 64u, 2835u, -1.0f, left, frames);
    gp100_tank_add(&half_b->end, b.end, b.end_length + 64u, 2958u, 1.0f, left, frames);
    gp100_tank_add(&half_a->wide, a.wide, a.wide_length + 64u, 2949u, -1.0f, left, frames);
    gp100_tank_add(&half_a->second, a.second, a.second_length + 64u, 277u, -1.0f, left, frames);
    gp100_tank_add(&half_a->end, a.end, a.end_length + 64u, 1580u, -1.0f, left, frames);
    gp100_tank_add(&half_a->wide, a.wide, a.wide_length + 64u, 523u, 1.0f, right, frames);
    gp100_tank_add(&half_a->wide, a.wide, a.wide_length + 64u, 5375u, 1.0f, right, frames);
    gp100_tank_add(&half_a->second, a.second, a.second_length + 64u, 1820u, -1.0f, right, frames);
    gp100_tank_add(&half_a->end, a.end, a.end_length + 64u, 3961u, 1.0f, right, frames);
    gp100_tank_add(&half_b->wide, b.wide, b.wide_length + 64u, 3128u, -1.0f, right, frames);
    gp100_tank_add(&half_b->second, b.second, b.second_length + 64u, 496u, -1.0f, right, frames);
    gp100_tank_add(&half_b->end, b.end, b.end_length + 64u, 179u, -1.0f, right, frames);
    for (size_t i = 0u; i < frames; ++i) {
        level += level_slope;
        left[i] *= level;
        right[i] *= level;
    }
    tank->decay = decay_end;
    tank->damping = damping;
    tank->level = level_end;
}
