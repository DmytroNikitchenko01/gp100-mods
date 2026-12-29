#include "audio/dsp/knob_follow_internal.h"

#include <stdio.h>

/* A moving knob must land exactly on its target, from any start, so the effects stop redoing coefficients. */
static int lands(float current, float target, unsigned max_steps)
{
    unsigned step;
    for (step = 0u; step < max_steps; ++step) {
        const float next = gp100_knob_follow(current, target);
        if (next == target) return 1;
        if (!(fabsf(target - next) < fabsf(target - current))) return 0;
        current = next;
    }
    return 0;
}

int main(void)
{
    static const float values[] = {0.0f, 1e-6f, 0.0177f, 0.25f, 0.5f, 0.99f, 1.0f, 1.0000001f, 7.85f, 177.4f};
    const unsigned count = sizeof(values) / sizeof(values[0]);
    unsigned i, j;
    if (gp100_knob_follow(0.5f, 0.5f) != 0.5f) return 1;
    for (i = 0u; i < count; ++i) {
        for (j = 0u; j < count; ++j) {
            /* 1300 sub-blocks (0.24 s): 177.4 to 0 takes about 1215. */
            if (!lands(values[i], values[j], 1300u) || !lands(-values[i], values[j], 1300u)) {
                fprintf(stderr, "knob follow stuck: %g -> %g\n", values[i], values[j]);
                return 2;
            }
        }
    }
    return 0;
}
