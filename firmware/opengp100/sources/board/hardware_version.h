#ifndef GP100_HARDWARE_VERSION_H
#define GP100_HARDWARE_VERSION_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/* Valeton's product information in the flash; the text of the hardware version ("V1.0.0") is at 0x38 of it. */
#define GP100_HARDWARE_VERSION_ADDRESS UINT32_C(0x6007f038)
#define GP100_HARDWARE_VERSION_BYTES 16u

/* Two boards exist. From hardware V1.0.0 on the converter only needs its registers. The other board, whose version is
 * lower or was never written (erased flash), holds the converter in reset until GPIO1_IO14 goes high, and wants other
 * registers. The rule is that of the factory's V2.1.0 (0x1523c in the update file): V or v, then a first number >= 1. */
static inline bool gp100_hardware_is_v1(const uint8_t *text, size_t size)
{
    uint32_t major = 0u;
    if (size == 0u || (text[0] != 'V' && text[0] != 'v'))
    {
        return false;
    }
    for (size_t i = 1u; i < size && i <= 3u && text[i] >= '0' && text[i] <= '9'; ++i)
    {
        major = major * 10u + (uint32_t)(text[i] - '0');
    }
    return major >= 1u;
}

static inline bool GP100_HardwareIsV1(void)
{
    return gp100_hardware_is_v1((const uint8_t *)(uintptr_t)GP100_HARDWARE_VERSION_ADDRESS,
                                GP100_HARDWARE_VERSION_BYTES);
}

#endif
