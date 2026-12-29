/* What audio_binding.c and audio_transport.c need of the SDK to run on the computer. */
#ifndef GP100_TEST_FSL_COMMON_H
#define GP100_TEST_FSL_COMMON_H

#include <stdint.h>

static inline uint32_t DisableGlobalIRQ(void) { return 0u; }
static inline void EnableGlobalIRQ(uint32_t primask) { (void)primask; }
#define __DMB() ((void)0)

#endif
