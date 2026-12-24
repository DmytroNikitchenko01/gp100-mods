#ifndef GP100_POWER_CURVE_INTERNAL_H
#define GP100_POWER_CURVE_INTERNAL_H

/* 1 - (1 - drive / 1024)^1024, the amplifiers' stand-in for 1 - exp(-drive).
 * Squaring p = 1 - drive / 1024 ten times throws away what makes a quiet
 * signal: next to 1 a float moves in steps of 2^-24, so every drive below
 * 3e-5 gave 0 and small ones a staircase (the end of a note broke off or
 * crackled). The same ten squarings on q = 1 - p, 1 - (1 - q)^2 = 2q - q^2,
 * keep all 24 bits of q. */
static inline float gp100_power_curve(float drive)
{
    float q = drive * (1.0f / 1024.0f);
    unsigned i;

    #pragma GCC unroll 10
    for (i = 0u; i < 10u; ++i) {
        q = (q + q) - q * q;
    }
    return q;
}

#endif
