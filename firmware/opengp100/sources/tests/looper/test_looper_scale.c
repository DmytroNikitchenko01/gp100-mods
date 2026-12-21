/* scale_sample() divides in 32 bits when the product fits: it must give what the 64-bit division gives, for
 * every level and for samples far outside the 24-bit range too. */
#include "looper/looper_engine.c"

#include <stdio.h>

static int32_t reference(int32_t sample, uint8_t level)
{
    return (int32_t)(((int64_t)sample * level) / 100);
}

int main(void)
{
    static const int32_t edges[] = {
        INT32_MIN, INT32_MIN + 1, -2147483547, -21474837, -21474836, -8421505, -8421504, -8388609, -8388608,
        -8388500, -101, -100, -99, -51, -50, -49, -1, 0, 1, 49, 50, 51, 99, 100, 101, 8388500, 8388607,
        8388608, 8421504, 8421505, 21474836, 21474837, 2147483547, INT32_MAX - 1, INT32_MAX};
    uint32_t seed = 12345u;
    unsigned level;
    size_t i;

    for (level = 0u; level <= UINT8_MAX; ++level) {
        for (i = 0u; i < sizeof(edges) / sizeof(edges[0]); ++i) {
            if (scale_sample(edges[i], (uint8_t)level) != reference(edges[i], (uint8_t)level)) {
                printf("scale_sample(%ld, %u) differs\n", (long)edges[i], level);
                return 1;
            }
        }
        for (i = 0u; i < 20000u; ++i) {
            int32_t sample;

            seed = seed * 1664525u + 1013904223u;
            /* Half of them 24-bit, half anywhere in int32. */
            sample = (i & 1u) ? (int32_t)seed : (int32_t)(seed >> 8) - 8388608;
            if (scale_sample(sample, (uint8_t)level) != reference(sample, (uint8_t)level)) {
                printf("scale_sample(%ld, %u) differs\n", (long)sample, level);
                return 1;
            }
        }
    }
    return 0;
}
