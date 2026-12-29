#include "effect_pool.h"

#include <string.h>

void gp100_effect_pool_reset(gp100_effect_pool_t *pool, uint8_t *memory, size_t bytes)
{
    *pool = (gp100_effect_pool_t){.memory = memory, .bytes = bytes};
}

void gp100_effect_pool_rebuilt(gp100_effect_pool_t *pool, size_t used)
{
    pool->active = (gp100_effect_pool_part_t){0u, used};
    pool->staged = pool->zero = (gp100_effect_pool_part_t){0};
}

uint8_t *gp100_effect_pool_stage(gp100_effect_pool_t *pool, size_t need)
{
    if (need > pool->bytes - (pool->active.to - pool->active.from)) {
        return NULL;
    }
    const size_t from = pool->active.from != 0u ? 0u : pool->bytes - need;
    const size_t to = from + need;
    const size_t zero_from = pool->zero.from > from ? pool->zero.from : from;
    const size_t zero_to = pool->zero.to < to ? pool->zero.to : to;

    if (zero_from >= zero_to) {
        memset(pool->memory + from, 0, need);
    } else {
        memset(pool->memory + from, 0, zero_from - from);
        memset(pool->memory + zero_to, 0, to - zero_to);
        /* The chain is at an end of the pool: what stays zero is on its other side. */
        if (from == 0u) {
            pool->zero.from = zero_to;
        } else {
            pool->zero.to = zero_from;
        }
    }
    pool->staged = (gp100_effect_pool_part_t){from, to};
    return pool->memory + from;
}

void gp100_effect_pool_switch(gp100_effect_pool_t *pool)
{
    pool->active = pool->staged;
    pool->staged = (gp100_effect_pool_part_t){0};
}

bool gp100_effect_pool_clear_ahead(gp100_effect_pool_t *pool, size_t slice)
{
    const bool top = pool->active.from != 0u;
    const size_t from = top ? 0u : pool->active.to;
    const size_t to = top ? pool->active.from : pool->bytes;
    gp100_effect_pool_part_t *const zero = &pool->zero;

    if (zero->from >= zero->to) {
        zero->from = zero->to = top ? from : to;   /* begin where the next chain goes */
    }
    if (zero->from > from) {
        slice = zero->from - from < slice ? zero->from - from : slice;
        zero->from -= slice;
        memset(pool->memory + zero->from, 0, slice);
        return true;
    }
    if (zero->to < to) {
        slice = to - zero->to < slice ? to - zero->to : slice;
        memset(pool->memory + zero->to, 0, slice);
        zero->to += slice;
        return true;
    }
    return false;
}
