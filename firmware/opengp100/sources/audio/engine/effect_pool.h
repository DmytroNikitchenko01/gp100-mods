#ifndef GP100_EFFECT_POOL_H
#define GP100_EFFECT_POOL_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/* The memory the effects of a chain live in. The playing chain sits at one end, the next one is built at the other, so that both
 * are there at a preset change. A chain gets its part full of zeros; clearing a delay's takes 5 ms, so the free part is
 * cleared ahead, a slice at a time. */
typedef struct gp100_effect_pool_part {
    size_t from, to;                    /* offsets from the start of the pool */
} gp100_effect_pool_part_t;

typedef struct gp100_effect_pool {
    uint8_t *memory;
    size_t bytes;
    gp100_effect_pool_part_t active;    /* the playing chain's */
    gp100_effect_pool_part_t staged;    /* the next chain's, since gp100_effect_pool_stage */
    gp100_effect_pool_part_t zero;      /* known to be zero, outside the other two */
} gp100_effect_pool_t;

void gp100_effect_pool_reset(gp100_effect_pool_t *pool, uint8_t *memory, size_t bytes);
/* The chain is stopped and was laid out anew from the start of the pool. */
void gp100_effect_pool_rebuilt(gp100_effect_pool_t *pool, size_t used);
/* Zeroed memory for the next chain beside the playing one, or NULL: it does not fit. A chain staged before is given up. */
uint8_t *gp100_effect_pool_stage(gp100_effect_pool_t *pool, size_t need);
/* The staged chain plays now, the old one is free. */
void gp100_effect_pool_switch(gp100_effect_pool_t *pool);
/* Clears up to `slice` bytes of what is free while nothing is staged. False: all of it is zero. */
bool gp100_effect_pool_clear_ahead(gp100_effect_pool_t *pool, size_t slice);

#endif
