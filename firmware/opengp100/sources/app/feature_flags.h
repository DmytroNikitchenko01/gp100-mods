#ifndef GP100_FEATURE_FLAGS_H
#define GP100_FEATURE_FLAGS_H

/*
 * Build-time feature switches stored in a small reserved flash block, written by the gp100-mods app into the update file.
 * Little-endian layout, at flash offset GP100_FEATURE_FLAGS_FLASH_OFFSET:
 *   0x00  char[4]  magic "GPFL"
 *   0x04  u16      version (1)
 *   0x06  u16      block size (0x40)
 *   0x08  u32      flags
 *   0x0C  u32      ~flags (integrity: a damaged or erased block means "no flags")
 *   0x10  48 bytes screen theme (ui/ui_palette.h), or 0xFF: the built-in colors
 */

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define GP100_FEATURE_FLAGS_FLASH_OFFSET 0x001CBF00u
#define GP100_FEATURE_FLAGS_BYTES        0x40u
#define GP100_FEATURE_THEME_OFFSET       0x10u

#define GP100_FEATURE_STARTER_PRESET     (1u << 0)   /* offer the built-in "Starter" preset in slot P01 while it is empty */

#define GP100_FEATURE_FINE_MASTER_VOLUME (1u << 1)   /* finer steps at the quiet end of MASTER (see audio_output.h) */

#define GP100_FEATURE_NO_LIVE_PREVIEW    (1u << 2)   /* the effect picker does not play the highlighted effect while browsing */

#define GP100_FEATURE_LEFT_HOLD_TAP_TEMPO (1u << 3)  /* holding the LEFT footswitch in Play toggles tap tempo (stock); off: it switches Patch/Stomp like the right one */

#define GP100_FEATURE_PATCH_BPM_DEFAULT  (1u << 4)   /* a new install starts with Global BPM off (each patch its own BPM); without it Global BPM starts on */

#define GP100_FEATURE_LOUD_COUNT_IN      (1u << 6)   /* the looper counts in with the ride bell on every beat, not with the hi-hat */

#define GP100_FEATURE_NO_LOOPER          (1u << 7)   /* the Looper cannot be opened */

#define GP100_FEATURE_NO_DRUMS           (1u << 8)   /* the drum machine cannot be started */

#define GP100_FEATURE_CLASSIC_NAMES      (1u << 5)   /* effects are shown with the names they had until 0.5.5 */

/* Parse a block. Returns the flags, or 0 if the block is missing or invalid. */
uint32_t gp100_feature_flags_parse(const uint8_t *block, size_t bytes);

/* The running firmware's screen theme, GP100_FEATURE_FLAGS_BYTES - GP100_FEATURE_THEME_OFFSET bytes. */
static inline const uint8_t *gp100_feature_theme(void)
{
    return (const uint8_t *)(uintptr_t)(0x60000000u + GP100_FEATURE_FLAGS_FLASH_OFFSET + GP100_FEATURE_THEME_OFFSET);
}

/* Flags of the running firmware (reads the block from the XIP flash window). */
uint32_t gp100_feature_flags(void);

static inline bool gp100_feature_enabled(uint32_t flag) { return (gp100_feature_flags() & flag) != 0u; }

#endif
