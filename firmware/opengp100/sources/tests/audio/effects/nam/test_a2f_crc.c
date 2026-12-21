/* a2f_crc32 must keep giving the CRC-32 that capture files carry (written by gp100mods/nam/convert.py). */
#include "audio/effects/nam/a2f_blob.h"

#include <stdint.h>
#include <stdio.h>

/* The bitwise form the table replaces. */
static uint32_t reference_crc32(const uint8_t *p, unsigned n)
{
    uint32_t c = 0xFFFFFFFFu;
    while (n--) {
        c ^= *p++;
        for (int k = 0; k < 8; k++) c = (c >> 1) ^ (0xEDB88320u & (0u - (c & 1u)));
    }
    return ~c;
}

int main(void)
{
    static uint8_t data[A2F_FILE_BYTES + 3u];
    uint32_t state = 0x12345678u;
    const uint8_t check[] = "123456789";

    if (a2f_crc32(check, 9u) != 0xCBF43926u) {   /* the standard CRC-32 check value */
        puts("a2f_crc32 check value");
        return 1;
    }
    if (a2f_crc32(data, 0u) != 0u) {
        puts("a2f_crc32 of nothing");
        return 2;
    }
    for (unsigned i = 0; i < sizeof(data); i++) {
        state = state * 1664525u + 1013904223u;
        data[i] = (uint8_t)(state >> 24);
    }
    for (unsigned offset = 0; offset < 4u; offset++) {
        for (unsigned n = 0; n + offset <= sizeof(data); n += n < 64u ? 1u : 61u) {
            if (a2f_crc32(data + offset, n) != reference_crc32(data + offset, n)) {
                printf("a2f_crc32 offset %u length %u\n", offset, n);
                return 3;
            }
        }
    }
    if (a2f_crc32(data + 12, A2F_FILE_BYTES - 12u) != reference_crc32(data + 12, A2F_FILE_BYTES - 12u)) {
        puts("a2f_crc32 of a capture-sized file");
        return 4;
    }
    return 0;
}
