#include "audio/engine/effect_pool.h"

#ifdef NDEBUG
#undef NDEBUG
#endif
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define BYTES 4096u

static uint8_t memory[BYTES];

static void all(const uint8_t *from, size_t count, uint8_t value)
{
    for (size_t i = 0u; i < count; ++i) {
        assert(from[i] == value);
    }
}

/* Every chain writes a number of its own into all it was given. A new one must find zeros, and the playing one must keep its own
 * whatever is staged, given up or cleared ahead. */
int main(void)
{
    gp100_effect_pool_t pool;
    unsigned switches = 0u, refused = 0u, ready = 0u;

    memset(memory, 0xa5, sizeof(memory));
    gp100_effect_pool_reset(&pool, memory, BYTES);
    gp100_effect_pool_rebuilt(&pool, 0u);
    srand(76u);
    uint8_t *playing = memory;
    size_t playing_bytes = 0u;
    uint8_t mark = 1u;
    for (unsigned step = 0u; step < 200000u; ++step) {
        for (int slices = rand() % 12; slices > 0; --slices) {
            if (!gp100_effect_pool_clear_ahead(&pool, 1u + (size_t)(rand() % 600))) {
                ++ready;
                break;
            }
        }
        all(playing, playing_bytes, mark);
        const size_t need = rand() % 10 == 0 ? (size_t)(rand() % (BYTES + 1u)) : (size_t)(rand() % 1500) & ~(size_t)7u;
        uint8_t *const next = gp100_effect_pool_stage(&pool, need);
        if (next == NULL) {
            assert(need + playing_bytes > BYTES);
            ++refused;
            /* The way without a second chain: stopped, and laid out from the start. */
            memset(memory, 0, need);
            gp100_effect_pool_rebuilt(&pool, need);
            playing = memory;
        } else {
            assert(next >= memory && next + need <= memory + BYTES);
            assert(next + need <= playing || playing + playing_bytes <= next || need == 0u || playing_bytes == 0u);
            all(next, need, 0u);
            all(playing, playing_bytes, mark);
            const uint8_t new_mark = (uint8_t)(1u + step % 250u);
            memset(next, new_mark == mark ? 251 : new_mark, need);
            all(playing, playing_bytes, mark);
            if (rand() % 4 == 0) {
                continue;               /* another preset was chosen before the change */
            }
            gp100_effect_pool_switch(&pool);
            mark = new_mark == mark ? 251u : new_mark;
            playing = next;
            playing_bytes = need;
            ++switches;
            continue;
        }
        playing_bytes = need;
        mark = (uint8_t)(1u + step % 250u);
        memset(playing, mark, playing_bytes);
    }
    assert(switches > 1000u && refused > 100u && ready > 100u);
    printf("effect pool: %u changes, %u refused\n", switches, refused);
    return 0;
}
