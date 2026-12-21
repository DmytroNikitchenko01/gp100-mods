#ifndef GP100_DC_BLOCKER_INTERNAL_H
#define GP100_DC_BLOCKER_INTERNAL_H

/* One-pole DC blocker, y = x - x[n-1] + 0.9984586 y[n-1]: -3 dB at 10.8 Hz, -1.1 dB at 20 Hz, -0.29 dB at
 * 41 Hz. The pole is that of Yellow OD's output stage, which keeps its asymmetric clipper's DC out.
 * All zero (memset) is at rest. */
typedef struct gp100_dc_blocker {
    float x1;
    float y1;
} gp100_dc_blocker_t;

static inline float gp100_dc_block(gp100_dc_blocker_t *state, float input)
{
    const float output = input - state->x1 + 0.9984586f * state->y1;

    state->x1 = input;
    state->y1 = output;
    return output;
}

#endif
