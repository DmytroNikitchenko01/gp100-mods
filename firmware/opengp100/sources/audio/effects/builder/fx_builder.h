#ifndef GP100_FX_BUILDER_H
#define GP100_FX_BUILDER_H

#include "audio/dsp/audio_biquad.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/*
 * Effect builder: runs a "recipe" (a small list of blocks wired through buffers) instead of hand-written DSP.
 * A recipe is data only. Blocks run in list order, each over a whole chunk of audio, so the engine overhead is
 * one dispatch per block per chunk. Feedback between blocks is not possible by design (a block can only read
 * buffers written earlier in the same chunk); only DELAY has feedback, inside itself.
 *
 * Buffers: 0 is the effect's own audio (input on entry, output on exit). Others are scratch. A buffer holds either
 * audio (interleaved stereo) or control (mono, one value per frame); the first block that writes it decides which.
 * Controls are the effect's pedal knobs (own unit and range). Maps connect a control to a block parameter with a
 * curve; one control can drive several parameters.
 * A switch (engine 2) is a control with named options: its value is the option's number, and each of its maps (curve
 * STEPS) holds one parameter value per option. Section 6 of the blob:
 *   u8 switches; per switch: u8 control, u8 n, n x (u8 length, text)
 *   then, for every STEPS map in map order: n x f32 (n = its switch's options)
 *
 * The blob format ("Format v1") is in notes/PLAN_fx_builder.md; the block table (ports, parameter ranges and
 * defaults, cost) is generated from src/gp100mods/fxbuilder/blocks.json (fx_block_table.c).
 */
#define GP100_FXB_ENGINE_VERSION 2u   /* 2: switches (controls with named options) */
#define GP100_FXB_CHUNK_FRAMES 64u
#define GP100_FXB_MAX_BLOCKS 24u
#define GP100_FXB_MAX_BUFFERS 16u
#define GP100_FXB_MAX_CONTROLS 10u   /* = GP100_EFFECT_MAX_PARAMETERS */
#define GP100_FXB_MAX_MAPS 32u
#define GP100_FXB_BLOCK_PARAMS 12u
#define GP100_FXB_NO_BUFFER 0xffu
#define GP100_FXB_MAX_CURVES 4u       /* drawn curves (CURVE and SHAPER blocks) */
#define GP100_FXB_MAX_POINTS 32u
#define GP100_FXB_CURVE_STEPS 256u    /* a curve is played from a table of this many steps */
#define GP100_FXB_MAX_BLOB 4096u   /* = one slot sector (storage/fx_slot_store.h) */
#define GP100_FXB_NAME_MAX 12u
#define GP100_FXB_SHORT_MAX 6u
#define GP100_FXB_CONTROL_NAME_MAX 7u
#define GP100_FXB_MIN_OPTIONS 2u      /* of a switch */
#define GP100_FXB_MAX_OPTIONS 8u
#define GP100_FXB_OPTION_NAME_MAX 7u  /* what the pedal's knob box shows */
#define GP100_FXB_MAX_VALUES (GP100_FXB_MAX_MAPS * GP100_FXB_MAX_OPTIONS)
/* Memory a recipe may use for its delay rings (DELAY, DIFFUSE, MULTITAP): every ring is sized from its own longest time, rounded
 * up to a power of two of stereo frames (8 bytes each). The DSP pool is GP100_PATCH_DSP_POOL (12 MB). */
#define GP100_FXB_MEMORY_BUDGET (512u * 1024u)
#define GP100_FXB_RING_MIN_FRAMES 256u
#define GP100_FXB_RING_MAX_FRAMES (GP100_FXB_MEMORY_BUDGET / 8u)
#define GP100_FXB_DEFAULT_BPM 120.0f

typedef enum gp100_fxb_block_type {
    GP100_FXB_NONE = 0,
    GP100_FXB_SPLIT = 1,
    GP100_FXB_LFO = 2,
    GP100_FXB_VCA = 3,
    GP100_FXB_MIX = 4,
    GP100_FXB_FILTER = 5,
    GP100_FXB_ENV = 6,
    GP100_FXB_DELAY = 7,
    GP100_FXB_SHAPER = 8,
    GP100_FXB_PAN = 9,
    GP100_FXB_ALLPASS = 10,
    GP100_FXB_DIFFUSE = 11,
    GP100_FXB_OSC = 12,
    GP100_FXB_RING = 13,
    GP100_FXB_SH = 14,
    GP100_FXB_STEP = 15,
    GP100_FXB_SLEW = 16,
    GP100_FXB_MATH = 17,
    GP100_FXB_COMP = 18,
    GP100_FXB_GATE = 19,
    GP100_FXB_CRUSH = 20,
    GP100_FXB_MULTITAP = 21,
    GP100_FXB_TANK = 22,
    GP100_FXB_CURVE = 23,
    GP100_FXB_PITCH = 24,
    GP100_FXB_STUTTER = 25,
    GP100_FXB_TYPE_COUNT
} gp100_fxb_block_type_t;

typedef enum gp100_fxb_curve {
    GP100_FXB_LINEAR = 0,
    GP100_FXB_EXPONENTIAL = 1,  /* min and max must both be > 0; for Hz and similar */
    GP100_FXB_DIRECT = 2,       /* the control is already in the block's unit (e.g. a Rate in Hz); min and max unused */
    GP100_FXB_STEPS = 3         /* of a switch only: one value per option (recipe.value); min and max unused. Unlike a knob it
                                 * may also set a block's note value (sync); other fixed parameters stay out of reach */
} gp100_fxb_curve_t;

enum { GP100_FXB_RING_NONE = 0, GP100_FXB_RING_DELAY = 1, GP100_FXB_RING_DIFFUSE = 2, GP100_FXB_RING_MULTITAP = 3, GP100_FXB_RING_TANK = 4,
       GP100_FXB_RING_PITCH = 5, GP100_FXB_RING_STUTTER = 6 };
enum { GP100_FXB_KIND_UNSET = 0, GP100_FXB_KIND_AUDIO = 1, GP100_FXB_KIND_CONTROL = 2 };

/* One row per block type, generated (fx_block_table.c). */
typedef struct gp100_fxb_block_info {
    uint8_t type, version, cost;   /* cost in tenths of a charge unit */
    uint8_t in_kind[2], in_required[2];
    uint8_t out_kind[2], out_required[2];
    uint8_t param_count;
    uint8_t ring;          /* GP100_FXB_RING_*: needs a delay ring */
    uint8_t cost_param;    /* the parameter that scales the cost (a count), 0xff = none */
    uint8_t cost_per;      /* tenths of a charge unit per unit of that parameter */
    uint16_t fixed_mask;   /* bit n: parameter n is a count; a pedal knob may not drive it */
    uint8_t points;        /* the block can carry a drawn curve */
    struct { float min, max, def; } param[GP100_FXB_BLOCK_PARAMS];
    uint16_t choice_mask;  /* bit n: parameter n picks from a list (off/on, a shape): whole numbers only */
} gp100_fxb_block_info_t;
extern const gp100_fxb_block_info_t GP100_FXB_BLOCK_INFO[GP100_FXB_TYPE_COUNT];

typedef struct gp100_fxb_block {
    uint8_t type;
    uint8_t in[2];
    uint8_t out[2];
    float param[GP100_FXB_BLOCK_PARAMS];
} gp100_fxb_block_t;

typedef struct gp100_fxb_map {
    uint8_t control;   /* index into the recipe's controls */
    uint8_t block;
    uint8_t param;
    uint8_t curve;
    float min, max;   /* LINEAR / EXPONENTIAL: control min -> min, control max -> max */
} gp100_fxb_map_t;

/* A drawn curve: lines between points, left to right; x and y are 0..65535 for 0..1. The first x is 0 and the last 65535; two points at
 * the same x are a jump. bend (-100..100) shapes the line to the next point: 0 straight, above 0 starts slowly, below 0 starts fast. */
typedef struct gp100_fxb_point {
    uint16_t x, y;
    int8_t bend;
} gp100_fxb_point_t;

typedef struct gp100_fxb_points {
    uint8_t block;
    uint8_t count;
    gp100_fxb_point_t point[GP100_FXB_MAX_POINTS];
} gp100_fxb_points_t;

typedef struct gp100_fxb_control {
    char name[GP100_FXB_CONTROL_NAME_MAX + 1u];
    uint8_t unit;   /* 0 none, 1 Hz, 2 ms, 3 %, 4 dB, 5 x */
    uint8_t options;   /* 0 = knob, else a switch: unit 0, min 0, max options - 1, def whole */
    float min, max, def;
} gp100_fxb_control_t;

typedef struct gp100_fxb_recipe {
    char name[GP100_FXB_NAME_MAX + 1u];
    char short_name[GP100_FXB_SHORT_MAX + 1u];
    uint8_t group;   /* gp100_effect_family_t */
    uint8_t block_count;
    uint8_t control_count;
    uint8_t map_count;
    gp100_fxb_control_t control[GP100_FXB_MAX_CONTROLS];
    gp100_fxb_block_t block[GP100_FXB_MAX_BLOCKS];
    gp100_fxb_map_t map[GP100_FXB_MAX_MAPS];
    uint8_t curve_count;
    gp100_fxb_points_t curve[GP100_FXB_MAX_CURVES];
    float value[GP100_FXB_MAX_VALUES];   /* the STEPS maps' values: one run of `options` values per map, in map order */
} gp100_fxb_recipe_t;

typedef enum gp100_fxb_status {
    GP100_FXB_OK = 0,
    GP100_FXB_ERR_MAGIC,     /* not a recipe */
    GP100_FXB_ERR_FORMAT,    /* format version this firmware does not know */
    GP100_FXB_ERR_NEWER,     /* needs a newer engine, unknown required section or unknown block: "needs newer firmware" */
    GP100_FXB_ERR_LENGTH,
    GP100_FXB_ERR_CRC,
    GP100_FXB_ERR_SECTION,   /* truncated, duplicated or missing section */
    GP100_FXB_ERR_INVALID    /* the content does not pass gp100_fxb_recipe_valid */
} gp100_fxb_status_t;

/* Parses a blob. Unknown optional sections and unknown parameter ids are skipped, missing parameters get the block's
 * default, out-of-range values are clamped. On any error the recipe is left unusable (block_count 0). */
gp100_fxb_status_t gp100_fxb_parse(const uint8_t *blob, size_t length, gp100_fxb_recipe_t *recipe);

/* True if the recipe is safe to run: known block types, buffers in range, only reads buffers written earlier,
 * audio/control kinds match, drawn curves well formed (one per block, x from 0 to 1 and never going back), maps point at real controls and parameters (never at a fixed one), all numbers finite,
 * and the delay rings fit GP100_FXB_MEMORY_BUDGET. */
bool gp100_fxb_recipe_valid(const gp100_fxb_recipe_t *recipe);

/* DSP cost in charge units (patch_chain scale): sum of the block costs in tenths (plus cost_per * the count parameter),
 * rounded up, at least 1. */
unsigned gp100_fxb_recipe_cost(const gp100_fxb_recipe_t *recipe);
/* Stereo frames of the ring of block `block` (a power of two), 0 for a block without one. Sized from the block's longest
 * time: its value, every knob map on it, plus modulation (DELAY, MULTITAP, DIFFUSE); a synced DELAY reserves a note value at
 * 60 BPM (at most GP100_FXB_RING_MAX_FRAMES). */
size_t gp100_fxb_ring_frames(const gp100_fxb_recipe_t *recipe, size_t block);
/* Bytes of external memory the recipe needs (all rings, 8 bytes per frame). */
size_t gp100_fxb_recipe_memory(const gp100_fxb_recipe_t *recipe);

/* The name of option `option` of the switch on control `control`, read from the blob. False if the blob has no such name
 * (any bytes are safe: nothing is read outside `length`). */
bool gp100_fxb_option_name(const uint8_t *blob, size_t length, unsigned control, unsigned option,
                           char name[GP100_FXB_OPTION_NAME_MAX + 1u]);

/* Value 0..1 of a drawn curve at x 0..1 (at a jump: the value after it). */
float gp100_fxb_points_at(const gp100_fxb_points_t *points, float x);

/* Per-block running state. */
typedef struct gp100_fxb_split_state {
    float frequency;   /* the coefficients below are for this frequency */
    gp100_biquad_coefficients_t low, high;
    gp100_stereo_biquad_t low_stage[2], high_stage[2];
} gp100_fxb_split_state_t;

typedef struct gp100_fxb_lfo_state {
    float phase;   /* 0..1 */
    float depth;   /* applied depth (smoothed) */
} gp100_fxb_lfo_state_t;

typedef struct gp100_fxb_gain_state {
    float gain[2];   /* applied gains (smoothed) */
} gp100_fxb_gain_state_t;

typedef struct gp100_fxb_filter_state {
    gp100_stereo_biquad_t stage;
    gp100_biquad_coefficients_t coefficients;
    float key[4];   /* mode, frequency, q, gain the coefficients were made for */
    bool valid;
} gp100_fxb_filter_state_t;

typedef struct gp100_fxb_env_state {
    float level;
} gp100_fxb_env_state_t;

typedef struct gp100_fxb_delay_state {
    float *line;       /* mask + 1 stereo frames, not cleared: only `filled` frames are valid */
    uint32_t mask;
    uint32_t write;
    uint32_t filled;
    float time;        /* applied time in frames: glides to a new one */
    float mod;         /* applied reach of the control input in frames (smoothed) */
    float level;
    float damp_state[2];
    float hp_lp[2];    /* low cut in the feedback path */
} gp100_fxb_delay_state_t;

typedef struct gp100_fxb_shaper_state {
    float drive;   /* applied linear drive (smoothed) */
    float level;
    float last[2]; /* the driven sample before */
    float dc_x[2], dc_y[2];
} gp100_fxb_shaper_state_t;

typedef struct gp100_fxb_pan_state {
    float gain[2];
} gp100_fxb_pan_state_t;

typedef struct gp100_fxb_allpass_state {
    float z[12][2];
    float fb[2];
    float coefficient;
    bool valid;
} gp100_fxb_allpass_state_t;

typedef struct gp100_fxb_diffuse_state {
    float *line;
    uint32_t mask, write, filled;
    float time, mod;   /* applied, in frames, as in DELAY */
} gp100_fxb_diffuse_state_t;

typedef struct gp100_fxb_osc_state {
    float phase;
} gp100_fxb_osc_state_t;

typedef struct gp100_fxb_sh_state {   /* SH and STEP */
    float phase, value, target;
    uint32_t rng, index;
} gp100_fxb_sh_state_t;

typedef struct gp100_fxb_slew_state {
    float level;
} gp100_fxb_slew_state_t;

typedef struct gp100_fxb_comp_state {
    float env, gain;
} gp100_fxb_comp_state_t;

typedef struct gp100_fxb_gate_state {
    float env, gain;
    uint32_t hold;
    bool open;
} gp100_fxb_gate_state_t;

typedef struct gp100_fxb_crush_state {
    float held[2], phase;
} gp100_fxb_crush_state_t;

typedef struct gp100_fxb_multitap_state {
    float *line;
    uint32_t mask, write, filled;
    float time[4], level[4];   /* applied (smoothed) */
    float damp_state[2];
    float hp_lp[2];
} gp100_fxb_multitap_state_t;

/* Reverb core: four delay lines with a Hadamard feedback matrix, damping, a low cut, two input diffusers per side and an optional
 * pitch-shifted (shimmer) return. The block works in GP100_FXB_TANK_FRAMES stereo frames of ring memory, split as plain float arrays. */
#define GP100_FXB_TANK_FRAMES 11264u
#define GP100_FXB_TANK_LINE 4096u     /* floats per delay line (power of two) */
#define GP100_FXB_TANK_DIFF 512u      /* floats per input diffuser */
#define GP100_FXB_TANK_SHIFT 4096u    /* floats of the pitch shifter buffer */
typedef struct gp100_fxb_tank_state {
    float *line;                  /* 4 x TANK_LINE */
    float *diff;                  /* 4 x TANK_DIFF */
    float *shift;                 /* TANK_SHIFT */
    uint32_t write, dwrite, swrite;
    float phase;
    float damp_state[4], hp_lp[4];
    float freeze;                 /* applied 0..1 (smoothed) */
    float mono;                   /* last output (mono sum) for the shimmer */
    float level, size;            /* applied (smoothed) */
} gp100_fxb_tank_state_t;

typedef struct gp100_fxb_curve_state {
    float phase;         /* 0..1 */
    float depth;         /* applied depth (smoothed) */
    float value;         /* applied curve value (smoothed) */
    float fast, slow;    /* note detector envelopes */
    uint32_t wait;       /* frames until the next note may be found */
    bool armed, resting; /* resting: mode "once" has played to its end */
} gp100_fxb_curve_state_t;

/* Two read points in a short ring: one plays, and before it runs out the other fades in at the best matching place. */
#define GP100_FXB_PITCH_RING 2048u      /* stereo frames of audio */
#define GP100_FXB_PITCH_COARSE 512u     /* the same as mono at a quarter of the rate, to look for the place quickly */
#define GP100_FXB_PITCH_FRAMES (GP100_FXB_PITCH_RING + GP100_FXB_PITCH_COARSE / 2u)
typedef struct gp100_fxb_pitch_state {
    float *line;
    float *coarse;
    uint32_t write;            /* frames written: the newest is write - 1 */
    float sum;                 /* of the last 0..3 frames, for `coarse` */
    float distance, next;      /* frames behind the newest */
    float level;
    uint32_t fade;             /* frames left of the crossfade, 0 = none */
    int direction;             /* of the running search: 1 further back, -1 closer to now, 0 = none */
    uint32_t from, tried;      /* frame the search compares with, places tried so far */
    uint32_t best;
    float least;
} gp100_fxb_pitch_state_t;

#define GP100_FXB_STUTTER_FADE 220u
typedef struct gp100_fxb_stutter_state {
    float *line;
    uint32_t mask, write, filled;
    uint32_t start;      /* `write` when the hold began */
    uint32_t have;       /* `filled` at that moment */
    uint32_t length, fade, position, held;
    float mix;           /* 0 live .. 1 the repeating piece */
    bool gap;            /* recording stopped during a long hold */
} gp100_fxb_stutter_state_t;

typedef union gp100_fxb_block_state {
    gp100_fxb_split_state_t split;
    gp100_fxb_lfo_state_t lfo;
    gp100_fxb_gain_state_t gain;
    gp100_fxb_filter_state_t filter;
    gp100_fxb_env_state_t env;
    gp100_fxb_delay_state_t delay;
    gp100_fxb_shaper_state_t shaper;
    gp100_fxb_pan_state_t pan;
    gp100_fxb_allpass_state_t allpass;
    gp100_fxb_diffuse_state_t diffuse;
    gp100_fxb_osc_state_t osc;
    gp100_fxb_sh_state_t sh;
    gp100_fxb_slew_state_t slew;
    gp100_fxb_comp_state_t comp;
    gp100_fxb_gate_state_t gate;
    gp100_fxb_crush_state_t crush;
    gp100_fxb_multitap_state_t multitap;
    gp100_fxb_tank_state_t tank;
    gp100_fxb_curve_state_t curve;
    gp100_fxb_pitch_state_t pitch;
    gp100_fxb_stutter_state_t stutter;
} gp100_fxb_block_state_t;

typedef struct gp100_fx_builder {
    gp100_fxb_recipe_t recipe;   /* own copy: the blob can live anywhere */
    float param[GP100_FXB_MAX_BLOCKS][GP100_FXB_BLOCK_PARAMS];   /* recipe params with the controls applied */
    gp100_fxb_block_state_t state[GP100_FXB_MAX_BLOCKS];
    float buffer[GP100_FXB_MAX_BUFFERS][GP100_FXB_CHUNK_FRAMES * 2u];
    float table[GP100_FXB_MAX_CURVES + 1u][GP100_FXB_CURVE_STEPS + 1u];   /* the drawn curves; the last one is the straight line */
    uint8_t table_of[GP100_FXB_MAX_BLOCKS];
    uint32_t ring_frames[GP100_FXB_MAX_BLOCKS];   /* per block, 0 = none */
    float knob[GP100_FXB_MAX_MAPS];   /* what each map gives its parameter now, on its way to what the control asks for */
    float before[GP100_FXB_MAX_BLOCKS][GP100_FXB_BLOCK_PARAMS];   /* `param` at the end of the last chunk: the blocks go straight from it to `param` */
    bool knobs_jump;       /* the next chunk starts at the controls: after a reset and while switched off */
    float bpm;             /* the pedal's tempo (sync); GP100_FXB_DEFAULT_BPM until set */
    uint8_t *memory;       /* the rings, as given to reset */
    uint16_t muted;        /* chunks of silence left after the recipe blew up */
    bool configured;
    uint32_t generation;   /* set by the owner: which version of the user slots this was built from */
} gp100_fx_builder_t;

/* controls: the effect's pedal parameters in the control's own unit, recipe->control_count of them (NULL = defaults).
 * memory: gp100_fxb_recipe_memory(recipe) bytes (may be NULL when 0); it is not cleared. */
bool gp100_fx_builder_reset(gp100_fx_builder_t *builder, const gp100_fxb_recipe_t *recipe,
                            const float *controls, void *memory, size_t memory_bytes);
/* Parse + reset. Returns the parse status; a refused recipe leaves the builder unconfigured (process returns false). */
gp100_fxb_status_t gp100_fx_builder_reset_blob(gp100_fx_builder_t *builder, const uint8_t *blob, size_t length,
                                               const float *controls, void *memory, size_t memory_bytes);
/* Forgets what the blocks hold (echoes, tails, filters), as after a reset, without reading the recipe again. */
void gp100_fx_builder_restart(gp100_fx_builder_t *builder);
/* The tempo the synced parameters (sync 1..12) follow; takes effect on the next process call and survives reset. */
void gp100_fx_builder_set_tempo(gp100_fx_builder_t *builder, float bpm);
/* Off = audio untouched (instant, like the other effects). A recipe whose output runs away (NaN, or above 1e6) is silent for
 * 50 chunks and starts again. */
bool gp100_fx_builder_process(gp100_fx_builder_t *builder, const float *controls,
                              float *interleaved_stereo, size_t frame_count, bool enabled);

#ifdef __cplusplus
}
#endif

#endif
