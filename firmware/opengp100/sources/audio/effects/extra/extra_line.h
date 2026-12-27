#ifndef GP100_EXTRA_LINE_H
#define GP100_EXTRA_LINE_H

#include <stddef.h>
#include <stdint.h>

/* A delay line for the effects of this folder. The samples are the owner's array of a power of two. It needs no clearing: what was
 * not written since the last gp100_extra_line_reset reads as silence. */
typedef struct gp100_extra_line {
    uint32_t next;    /* where the next sample goes */
    uint32_t filled;  /* samples written since the reset, up to the size */
} gp100_extra_line_t;

static inline void gp100_extra_line_reset(gp100_extra_line_t *line)
{
    line->next = 0u;
    line->filled = 0u;
}

static inline void gp100_extra_line_write(gp100_extra_line_t *line, float *samples, uint32_t size, float value)
{
    samples[line->next] = value;
    line->next = (line->next + 1u) & (size - 1u);
    if (line->filled < size) {
        ++line->filled;
    }
}

/* The sample written `delay` writes ago: 1 = the newest, at most `size`. */
static inline float gp100_extra_line_read(const gp100_extra_line_t *line, const float *samples, uint32_t size,
                                          uint32_t delay)
{
    return delay <= line->filled ? samples[(line->next - delay) & (size - 1u)] : 0.0f;
}

/* Between two samples, on a straight line. 1 <= delay < size - 1. Dulls the treble: fine for what moves or is filtered anyway. */
static inline float gp100_extra_line_linear(const gp100_extra_line_t *line, const float *samples, uint32_t size,
                                            float delay)
{
    const uint32_t whole = (uint32_t)delay;
    const float part = delay - (float)whole;
    const float a = gp100_extra_line_read(line, samples, size, whole);
    const float b = gp100_extra_line_read(line, samples, size, whole + 1u);
    return a + part * (b - a);
}

/* Between two samples, on a cubic through four. 2 <= delay < size - 2. */
static inline float gp100_extra_line_cubic(const gp100_extra_line_t *line, const float *samples, uint32_t size,
                                           float delay)
{
    const uint32_t whole = (uint32_t)delay;
    const float t = delay - (float)whole;
    const float y0 = gp100_extra_line_read(line, samples, size, whole - 1u);
    const float y1 = gp100_extra_line_read(line, samples, size, whole);
    const float y2 = gp100_extra_line_read(line, samples, size, whole + 1u);
    const float y3 = gp100_extra_line_read(line, samples, size, whole + 2u);
    const float c1 = 0.5f * (y2 - y0);
    const float c3 = 1.5f * (y1 - y2) + 0.5f * (y3 - y0);
    const float c2 = y0 - y1 + c1 - c3;
    return ((c3 * t + c2) * t + c1) * t + y1;
}

#endif
