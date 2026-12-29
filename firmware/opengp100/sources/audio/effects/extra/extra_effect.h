#ifndef GP100_EXTRA_EFFECT_H
#define GP100_EXTRA_EFFECT_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "storage/preset_record.h"

/* An effect of our own in one file: everything the firmware has to know about it stands in one constant descriptor, so a new
 * effect is a new file here, a line in extra_effects.h and a line in cmake/core.cmake. The catalog, the knobs, the texts, the picker, the
 * charge, the fades and the picture all read the descriptor. How to write one: docs/new-effects.md.
 *
 * The app can leave an effect out of the firmware it builds (tools/effect_map.py): its code and its descriptor are then not there,
 * and gp100_extra_effect() gives NULL. Nothing else may point into the file of an effect. */

/* What a knob shows behind its number. */
typedef enum gp100_extra_unit {
    GP100_EXTRA_NUMBER,    /* "37" */
    GP100_EXTRA_SIGNED,    /* "+3", "-3", "0" */
    GP100_EXTRA_HZ,        /* "0.52Hz" below 20, "750Hz" above; follows the tempo as a speed when `sync` names its switch */
    GP100_EXTRA_MS,        /* "350ms"; follows the tempo as a time when `sync` names its switch */
    GP100_EXTRA_DB,        /* "+3dB" */
    GP100_EXTRA_LIST       /* `labels`, one per whole number from 0; {0, 1} without labels is Off / On */
} gp100_extra_unit_t;

typedef struct gp100_extra_parameter {
    const char *name;                       /* up to 7 characters fit under a knob */
    float minimum, maximum, default_value;
    float step;                             /* one click of the knob; 0 = 1 (0.1 for a range that starts between 0 and 1) */
    uint8_t unit;                           /* gp100_extra_unit_t */
    uint8_t sync;                           /* 1 + the number of the Sync switch this speed or time follows, 0 = none */
    const char *const *labels;
} gp100_extra_parameter_t;

/* On which shelf of the pedal's picker it stands (beside OG100, where all of these are). */
typedef enum gp100_extra_shelf {
    GP100_EXTRA_DYNAMICS, GP100_EXTRA_DRIVE, GP100_EXTRA_WAH, GP100_EXTRA_PITCH, GP100_EXTRA_TONE,
    GP100_EXTRA_MODULATION, GP100_EXTRA_DELAY, GP100_EXTRA_REVERB
} gp100_extra_shelf_t;

enum {
    /* Plays its input back later (a line of more than about 2 ms): switched on, its input fades in, not its output. */
    GP100_EXTRA_HAS_LINES = 1u,
    /* Is called while it is switched off too, with on = false, and does its own fades: for effects that listen while they
     * are off. It must then leave the dry signal alone. */
    GP100_EXTRA_ALWAYS_RUNS = 2u
};

#define GP100_EXTRA_MAX_PARAMETERS 10u
#define GP100_EXTRA_GLYPH_ROWS 9u

typedef struct gp100_extra_effect {
    uint32_t id;                            /* 0x4f4702xx: what presets store. Never changed, never used again */
    const char *name;                       /* up to 23 characters */
    const char *short_name;                 /* up to 5 */
    uint8_t shelf;                          /* gp100_extra_shelf_t */
    uint8_t flags;
    uint8_t cost;                           /* its charge, as in storage/patch_chain.c: units of 10,000 cycles, measured on the pedal */
    uint8_t parameter_count;                /* 1 .. GP100_EXTRA_MAX_PARAMETERS; knob n is stored in slot n */
    const gp100_extra_parameter_t *parameters;
    size_t state_bytes;
    uint16_t color;                         /* of its box, RGB565 */
    uint16_t glyph[GP100_EXTRA_GLYPH_ROWS]; /* the sign on the box, 15 pixels a row, the leftmost is 0x4000 */
    /* Puts `state` to rest. It also runs in the audio interrupt (when a block is switched off), so it may clear a few KB at most:
     * long lines are not cleared, they count how much of them is filled (extra_line.h). `state` was zeroed when it was given out. */
    void (*reset)(void *state, const float *knobs);
    /* Interleaved stereo, in place, frame_count <= 64. `knobs` hold what the player set, in the knobs' units; a speed or a time that
     * follows the tempo arrives here in Hz or ms, within its range. A knob may jump from one call to the next: smooth what clicks.
     * With "Trail" on, a delay or reverb that is switched off is called with silence and its output is added to the dry signal. */
    void (*process)(void *state, const float *knobs, float *audio, size_t frame_count, bool on);
    /* Instead of `process` (leave that out), for an effect that does its own timing: also gets the length of a beat (a quarter
     * note) at the current tempo, in ms: 240 (250 BPM) to 1500 (40 BPM). It can change from one call to the next. */
    void (*process_beat)(void *state, const float *knobs, float *audio, size_t frame_count, bool on, uint16_t beat_ms);
} gp100_extra_effect_t;

#define GP100_EXTRA_RGB(r, g, b) ((uint16_t)((((r) & 0xf8) << 8) | (((g) & 0xfc) << 3) | ((b) >> 3)))

#endif
