#include "feature_flags.h"
#include "gp100_version.h"

#include <string.h>

/* The app looks for this string to know the build has the live-preview switch (bit 2). */
__attribute__((used)) const char gp100_live_preview_marker[] = "GP100-LIVE-PREVIEW-1";

/* The app looks for this string to know the build has the left-hold tap tempo switch (bit 3). */
__attribute__((used)) const char gp100_left_hold_tap_marker[] = "GP100-LEFT-HOLD-TAP-1";

/* The app looks for this string to know the build has the Global BPM default switch (bit 4). */
__attribute__((used)) const char gp100_global_bpm_marker[] = "GP100-GLOBAL-BPM-DEFAULT-1";

/* The app looks for this string to know the build has the classic effect names (bit 5). */
__attribute__((used)) const char gp100_classic_names_marker[] = "GP100-CLASSIC-NAMES-1";

/* The app looks for this string to know the build has the loud count-in (bit 6). */
__attribute__((used)) const char gp100_loud_count_in_marker[] = "GP100-LOUD-COUNT-IN-1";

/* The app looks for this string to know the build can leave out the Looper and the drum machine (bits 7 and 8). */
__attribute__((used)) const char gp100_leave_out_marker[] = "GP100-LEAVE-OUT-1";

/* The app reads the version of an update file here. */
__attribute__((used)) const char gp100_version_marker[] = "GP100-VERSION-" GP100_FIRMWARE_VERSION;

static uint32_t rd32(const uint8_t *p)
{
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

uint32_t gp100_feature_flags_parse(const uint8_t *block, size_t bytes)
{
    uint32_t flags;

    if (block == NULL || bytes < GP100_FEATURE_FLAGS_BYTES || memcmp(block, "GPFL", 4) != 0) { return 0u; }
    if ((uint32_t)(block[4] | (block[5] << 8)) != 1u || (uint32_t)(block[6] | (block[7] << 8)) != GP100_FEATURE_FLAGS_BYTES) { return 0u; }
    flags = rd32(block + 8);
    return (rd32(block + 12) == ~flags) ? flags : 0u;
}

uint32_t gp100_feature_flags(void)
{
    if (*(const volatile char *)gp100_live_preview_marker != 'G' ||
        *(const volatile char *)gp100_left_hold_tap_marker != 'G' ||
        *(const volatile char *)gp100_global_bpm_marker != 'G' ||
        *(const volatile char *)gp100_classic_names_marker != 'G' ||
        *(const volatile char *)gp100_loud_count_in_marker != 'G' ||
        *(const volatile char *)gp100_leave_out_marker != 'G' ||
        *(const volatile char *)gp100_version_marker != 'G') { return 0u; }   /* a real read keeps the markers in the image */
    return gp100_feature_flags_parse((const uint8_t *)(uintptr_t)(0x60000000u + GP100_FEATURE_FLAGS_FLASH_OFFSET),
                                     GP100_FEATURE_FLAGS_BYTES);
}
