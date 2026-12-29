/* app/audio_retry.h: a pedal that started without sound tries again, quickly at first, and stops when it plays. */
#include <stdio.h>

#include "app/audio_retry.h"

#define CHECK(x) do { if (!(x)) { fprintf(stderr, "line %d: %s\n", __LINE__, #x); return 1; } } while (0)

static uint32_t tries_until(gp100_audio_retry_t *retry, uint32_t from, uint32_t ms)
{
    uint32_t n = 0u;
    for (uint32_t t = 0u; t < ms; ++t) {
        n += gp100_audio_retry_due(retry, from + t) ? 1u : 0u;
    }
    return n;
}

int main(void)
{
    gp100_audio_retry_t retry = {0};

    CHECK(tries_until(&retry, 0u, 20000u) == 0u);                /* a start that worked is never repeated */
    gp100_audio_retry_failed(&retry, 0xfffffff0u);               /* also across the wrap of the clock */
    CHECK(!gp100_audio_retry_due(&retry, 0xfffffff0u + 499u));
    CHECK(gp100_audio_retry_due(&retry, 0xfffffff0u + 500u));
    CHECK(!gp100_audio_retry_due(&retry, 0xfffffff0u + 501u));

    retry = (gp100_audio_retry_t){0};
    gp100_audio_retry_failed(&retry, 0u);
    CHECK(tries_until(&retry, 0u, 10001u) == 20u);
    CHECK(tries_until(&retry, 10001u, 20000u) == 4u);            /* every five seconds, for as long as it takes */
    retry.wanted = false;
    CHECK(tries_until(&retry, 30001u, 20000u) == 0u && retry.tries == 24u);
    return 0;
}
