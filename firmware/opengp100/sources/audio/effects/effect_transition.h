#ifndef GP100_EFFECT_TRANSITION_H
#define GP100_EFFECT_TRANSITION_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* A block switched on or off fades between its input and its output over this many frames (2.9 ms). */
#define GP100_EFFECT_FADE_FRAMES 128u

/* Values of settled other than these two send the slot through gp100_effect_transition_process. */
#define GP100_EFFECT_SETTLED_OFF 0u
#define GP100_EFFECT_SETTLED_ON 1u
#define GP100_EFFECT_MOVING 2u

/* The on/off state of one family's slot in a processor. While settled equals the slot's enabled flag
 * the processor runs the effect exactly as it always has. */
typedef struct gp100_effect_transition {
    uint8_t settled;
    bool target;          /* where the slot is going */
    bool fade_input;      /* fade what enters the effect, not what leaves it (effect_transition.c) */
    uint8_t cleanup;      /* work left once the slot is off (effect_transition.c) */
    uint16_t position;    /* 0 = input only, GP100_EFFECT_FADE_FRAMES = effect output only */
} gp100_effect_transition_t;

static inline void gp100_effect_transition_settle(gp100_effect_transition_t *transition, bool on)
{
    transition->settled = on ? GP100_EFFECT_SETTLED_ON : GP100_EFFECT_SETTLED_OFF;
    transition->target = on;
    transition->fade_input = false;
    transition->cleanup = 0u;
    transition->position = on ? GP100_EFFECT_FADE_FRAMES : 0u;
}

#ifdef __cplusplus
}
#endif

#endif
