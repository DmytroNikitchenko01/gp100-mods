/* board/memset_memcpy.c, built here under other names so that the host's own memset and memcpy stay in place. */
#include <stdint.h>
#include <string.h>

#define memcpy gp100_test_memcpy
#define memset gp100_test_memset
#include "board/memset_memcpy.c"
#undef memcpy
#undef memset

#define BUFFER_BYTES 640u
#define BASE 64u
#define MAX_COUNT 300u

static unsigned char s_actual[BUFFER_BYTES] __attribute__((aligned(8)));
static unsigned char s_expected[BUFFER_BYTES] __attribute__((aligned(8)));
static unsigned char s_source[BUFFER_BYTES] __attribute__((aligned(8)));

static uint32_t fill(unsigned char *buffer, uint32_t seed)
{
    for (size_t i = 0u; i < BUFFER_BYTES; ++i) {
        seed = seed * 1664525u + 1013904223u;
        buffer[i] = (unsigned char)(seed >> 24);
    }
    return seed;
}

static int same(void)
{
    for (size_t i = 0u; i < BUFFER_BYTES; ++i) {
        if (s_actual[i] != s_expected[i]) {
            return 0;
        }
    }
    return 1;
}

int main(void)
{
    uint32_t seed = 1u;

    /* Every count up to 300 bytes, every destination alignment and, for memcpy, every source alignment (matching
     * and mismatched), against byte-by-byte references; the bytes around the range must stay untouched. */
    for (size_t count = 0u; count <= MAX_COUNT; ++count) {
        for (size_t to = BASE; to < BASE + 4u; ++to) {
            for (size_t from = BASE; from < BASE + 4u; ++from) {
                (void)fill(s_source, seed);
                seed = fill(s_actual, seed + 7u);
                for (size_t i = 0u; i < BUFFER_BYTES; ++i) {
                    s_expected[i] = s_actual[i];
                }
                for (size_t i = 0u; i < count; ++i) {
                    s_expected[to + i] = s_source[from + i];
                }
                if (gp100_test_memcpy(s_actual + to, s_source + from, count) != s_actual + to || !same()) {
                    return 1;
                }
            }
            /* A copy to a lower, overlapping address works too, as with newlib's byte loop. */
            for (size_t down = 1u; down <= 40u; ++down) {
                seed = fill(s_actual, seed);
                for (size_t i = 0u; i < BUFFER_BYTES; ++i) {
                    s_expected[i] = s_actual[i];
                }
                for (size_t i = 0u; i < count; ++i) {
                    s_expected[to + i] = s_actual[to + down + i];
                }
                if (gp100_test_memcpy(s_actual + to, s_actual + to + down, count) != s_actual + to || !same()) {
                    return 3;
                }
            }
            for (int value = -1; value <= 256; value += 97) {
                seed = fill(s_actual, seed);
                for (size_t i = 0u; i < BUFFER_BYTES; ++i) {
                    s_expected[i] = s_actual[i];
                }
                for (size_t i = 0u; i < count; ++i) {
                    s_expected[to + i] = (unsigned char)value;
                }
                if (gp100_test_memset(s_actual + to, value, count) != s_actual + to || !same()) {
                    return 2;
                }
            }
        }
    }
    return 0;
}
