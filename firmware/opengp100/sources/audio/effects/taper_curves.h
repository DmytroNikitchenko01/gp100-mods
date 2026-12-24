#ifndef GP100_TAPER_CURVES_H
#define GP100_TAPER_CURVES_H

#include <stdint.h>

/* What a knob from 0 to 99 stands for, in 1/10,000: the curves that several amplifiers and drives have in common, once
 * for all of them. A curve that only one effect uses stays in that effect.
 *
 * The first six are floor(x^n * 10000) with x = (floor(knob * 2.55) - 2) / 251, the factory's rule. */
extern const uint16_t gp100_taper_linear[100]; /* n = 1 */
extern const uint16_t gp100_taper_1_5[100];
extern const uint16_t gp100_taper_square[100];
extern const uint16_t gp100_taper_2_5[100];
extern const uint16_t gp100_taper_cube[100];
extern const uint16_t gp100_taper_fourth[100];
/* Logarithmic pots, 0.25 (a) and 0.05 (b) at the middle. */
extern const uint16_t gp100_taper_log_a[100];
extern const uint16_t gp100_taper_log_b[100];

/* Exactly the float that the decimal fraction 0.nnnn stands for. (A product with 0.0001f is not.) */
static inline float gp100_taper_value(const uint16_t taper[100], uint8_t knob)
{
    return (float)taper[knob] / 10000.0f;
}

#endif
