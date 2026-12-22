#ifndef GP100_FX_RECIPES_H
#define GP100_FX_RECIPES_H

#include "fx_builder.h"

#ifdef __cplusplus
extern "C" {
#endif

/* Reference recipes as blobs (used by the tests and the sim, not by the firmware; the pedal has no built-in recipes), GENERATED from src/gp100mods/data/recipes (.ogfx files) by tools/gen_fx_tables.py (fx_recipes.c).
 * Harm Trem: harmonic tremolo, lows and highs pulse in opposite phase.
 * Controls: 0 Rate (Hz, 0.5..12), 1 Depth, 2 Tone (crossover 200..3000 Hz), 3 VOL (50 = unity). */
extern const uint8_t GP100_FXB_BLOB_HARM_TREM[];
extern const size_t GP100_FXB_BLOB_HARM_TREM_SIZE;

#ifdef __cplusplus
}
#endif

#endif
