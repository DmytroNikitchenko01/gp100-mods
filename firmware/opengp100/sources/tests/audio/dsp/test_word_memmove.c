#include "audio/dsp/word_memmove.h"

#include <stdint.h>
#include <string.h>

/* The firmware's memmove (board/memmove.c), under another name so the host's own memmove stays in place. */
#define memmove board_memmove
#include "board/memmove.c"
#undef memmove

#define BUFFER_BYTES 768u
#define BASE 256u
#define MAX_COUNT 300u
#define MAX_DISTANCE 40

static unsigned char s_actual[BUFFER_BYTES] __attribute__((aligned(8)));
static unsigned char s_expected[BUFFER_BYTES] __attribute__((aligned(8)));

static void fill(unsigned char *buffer, uint32_t seed)
{
    for (size_t i = 0u; i < BUFFER_BYTES; ++i) {
        seed = seed * 1664525u + 1013904223u;
        buffer[i] = (unsigned char)(seed >> 24);
    }
}

/* Reference: copy through a scratch buffer, which is always correct for overlapping ranges. */
static void reference_move(unsigned char *buffer, size_t to, size_t from, size_t count)
{
    unsigned char scratch[MAX_COUNT];

    for (size_t i = 0u; i < count; ++i) {
        scratch[i] = buffer[from + i];
    }
    for (size_t i = 0u; i < count; ++i) {
        buffer[to + i] = scratch[i];
    }
}

typedef void *(*move_function_t)(void *, const void *, size_t);

static int check_one(move_function_t move, size_t to, size_t from, size_t count, uint32_t seed)
{
    void *result;

    fill(s_actual, seed);
    fill(s_expected, seed);
    reference_move(s_expected, to, from, count);
    result = move(s_actual + to, s_actual + from, count);
    if (result != s_actual + to) {
        return 1;
    }
    for (size_t i = 0u; i < BUFFER_BYTES; ++i) {
        if (s_actual[i] != s_expected[i]) {
            return 2;
        }
    }
    return 0;
}

/* Both the inline word copy and the firmware's memmove, which takes a short path for 4, 8 and 12 aligned bytes. */
static int check(size_t to, size_t from, size_t count, uint32_t seed)
{
    const int failure = check_one(gp100_word_memmove, to, from, count, seed);

    return failure != 0 ? failure : check_one(board_memmove, to, from, count, seed);
}

int main(void)
{
    uint32_t seed = 1u;

    /* Every count, every source alignment and every distance up to 40 bytes either way: overlapping moves in both
     * directions, adjacent ranges, matching and mismatched alignment, and the zero-length and same-address cases. */
    for (size_t count = 0u; count <= MAX_COUNT; ++count) {
        for (size_t source_offset = 0u; source_offset < 8u; ++source_offset) {
            for (int distance = -MAX_DISTANCE; distance <= MAX_DISTANCE; ++distance) {
                const size_t from = BASE + source_offset;
                const size_t to = (size_t)((long)from + distance);
                const int failure = check(to, from, count, seed++);

                if (failure != 0) {
                    return failure;
                }
            }
        }
    }
    /* Ranges far apart, in both orders. */
    for (size_t count = 0u; count <= 200u; ++count) {
        for (size_t offset = 0u; offset < 8u; ++offset) {
            if (check(8u + offset, 500u, count, seed++) != 0 ||
                check(500u + offset, 8u, count, seed++) != 0) {
                return 3;
            }
        }
    }
    /* The history shift the amp models do every sample: 36 floats up by 4. */
    {
        float history[40];
        float expected[40];

        for (size_t i = 0u; i < 40u; ++i) {
            history[i] = (float)i * 0.25f - 3.0f;
        }
        memcpy(expected, history, sizeof(expected));
        for (size_t i = 36u; i-- > 0u;) {
            expected[i + 4u] = expected[i];
        }
        gp100_word_memmove(&history[4], history, 36u * sizeof(float));
        if (memcmp(history, expected, sizeof(history)) != 0) {
            return 4;
        }
    }
    return 0;
}
