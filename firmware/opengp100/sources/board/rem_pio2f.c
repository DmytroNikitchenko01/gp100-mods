/* The firmware's __ieee754_rem_pio2f, in place of newlib's. It is tanf()'s argument reduction, y = x - n * pi/2, and
 * nothing else here uses it. newlib's version also reduces numbers up to 10^38, with a table of 198 pieces of 2/pi and a
 * multi-word multiplication: 3 KB of the flash and of ITCM. The effects take the tangent of pi * frequency / 44100, below
 * pi/2. For |x| below 3/4 pi this is newlib's own calculation, bit for bit; above, a plain one, good for a few turns.
 *
 * Copyright (C) 1993 by Sun Microsystems, Inc. All rights reserved.
 * Developed at SunPro, a Sun Microsystems, Inc. business. Permission to use, copy, modify, and distribute this software is
 * freely granted, provided that this notice is preserved. (newlib, libm/math/ef_rem_pio2.c) */
#include <math.h>
#include <stdint.h>
#include <string.h>

int32_t __ieee754_rem_pio2f(float x, float *y);

__attribute__((section(".ramfunc.rem_pio2f")))
int32_t __ieee754_rem_pio2f(float x, float *y)
{
    static const float two_over_pi = 6.3661980629e-01f; /* 0x3f22f984 */
    static const float pio2_1 = 1.5707855225e+00f;      /* 0x3fc90f80, the first 17 bits of pi/2 */
    static const float pio2_1t = 1.0804334124e-05f;     /* 0x37354443, pi/2 - pio2_1 */
    static const float pio2_2 = 1.0804273188e-05f;      /* 0x37354400, the second 17 bits */
    static const float pio2_2t = 6.0770999344e-11f;     /* 0x2e85a308, pi/2 - pio2_1 - pio2_2 */
    const float magnitude = fabsf(x);
    uint32_t bits;
    int32_t n = 0;
    float first, rest;

    memcpy(&bits, &magnitude, sizeof(bits));
    if (bits <= 0x3f490fd8u) { /* pi/4: nothing to reduce */
        y[0] = x;
        y[1] = 0.0f;
        return 0;
    }
    if (bits < 0x4016cbe4u) { /* 3/4 pi */
        n = 1;
    } else {
        n = (int32_t)(magnitude * two_over_pi + 0.5f);
    }
    first = magnitude - (float)n * pio2_1;
    if ((bits & 0xfffffff0u) == 0x3fc90fd0u) { /* close to pi/2: needs the second piece */
        first -= pio2_2;
        rest = pio2_2t;
    } else {
        rest = (float)n * pio2_1t;
    }
    y[0] = first - rest;
    y[1] = (first - y[0]) - rest;
    if (x < 0.0f) {
        y[0] = -y[0];
        y[1] = -y[1];
        return -n;
    }
    return n;
}
