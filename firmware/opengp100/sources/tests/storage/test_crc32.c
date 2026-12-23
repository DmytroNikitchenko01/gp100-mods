/* gp100_crc32 looks bytes up in a table: it must give what the bitwise CRC-32 gives. */
#include "storage/preset_record.h"

#include <stdint.h>
#include <stdio.h>
#include <string.h>

static uint32_t bitwise_crc32(const uint8_t *bytes, size_t size)
{
    uint32_t crc = UINT32_MAX;

    for (size_t index = 0u; index < size; ++index) {
        crc ^= bytes[index];
        for (unsigned bit = 0u; bit < 8u; ++bit) {
            crc = (crc >> 1) ^ (UINT32_C(0xedb88320) & (0u - (crc & 1u)));
        }
    }
    return ~crc;
}

int main(void)
{
    static uint8_t buffer[4096];
    uint32_t seed = 1u;

    if (gp100_crc32("123456789", 9u) != UINT32_C(0xcbf43926) ||
        gp100_crc32(NULL, 0u) != 0u || gp100_crc32(NULL, 1u) != 0u) {
        printf("check values differ\n");
        return 1;
    }
    for (size_t index = 0u; index < sizeof(buffer); ++index) {
        seed = seed * 1664525u + 1013904223u;
        buffer[index] = (uint8_t)(seed >> 24);
    }
    for (size_t size = 0u; size <= sizeof(buffer); size += size < 600u ? 1u : 97u) {
        for (size_t offset = 0u; offset < 4u && offset + size <= sizeof(buffer); ++offset) {
            if (gp100_crc32(buffer + offset, size) != bitwise_crc32(buffer + offset, size)) {
                printf("crc of %zu bytes at %zu differs\n", size, offset);
                return 1;
            }
        }
    }
    return 0;
}
