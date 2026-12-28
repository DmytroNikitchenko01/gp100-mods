#ifndef GP100_NAM_H
#define GP100_NAM_H

/*
 * NAM block: plays a Neural Amp Modeler A2-Lite capture (tone3000's float32 Cortex-M7 kernel in t3k/, capture files in a2f_blob.h, NOTICE-NAM.md).
 *
 * Mono: the left input channel runs through the network and the result goes to both outputs, like the cabinet.
 * The captures are trained at 48 kHz and the pedal's audio runs at 44.1 kHz: nam_rate.h takes the audio to 48.1 kHz for the
 * network and back, which delays it by 0.58 ms. What the block costs: cpu_cost in patch_chain.c.
 */

#include "a2f_blob.h"
#include "nam_rate.h"
#include "t3k/nam_a2lite.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef enum gp100_nam_control {
    GP100_NAM_CAPTURE,
    GP100_NAM_INPUT,
    GP100_NAM_OUTPUT,
    GP100_NAM_CONTROL_COUNT
} gp100_nam_control_t;

/* The Capture control counts the user capture slots from 1 (storage/capture_store.h); 0 is not a capture. */
#define GP100_NAM_USER_CAPTURES 10u
#define GP100_NAM_CAPTURE_COUNT (1u + GP100_NAM_USER_CAPTURES)
#define GP100_NAM_MIN_INPUT_DB (-12.0f)
#define GP100_NAM_MAX_INPUT_DB 12.0f
#define GP100_NAM_MIN_OUTPUT_DB (-24.0f)
#define GP100_NAM_MAX_OUTPUT_DB 12.0f
#define GP100_NAM_BLOCK 64u
/* Networks that can run at once. One, normally: the ring buffers fill most of the fast memory and one network already
 * needs half of the chain's CPU units. The test build option GP100_NAM_UNLIMITED (cmake) lifts the chain's refusal of NAM blocks
 * (they are charged nothing) and adds extra networks whose memory is in SDRAM, to measure what several really cost. */
#if defined(GP100_NAM_UNLIMITED)
#define GP100_NAM_CORES 4u
#else
#define GP100_NAM_CORES 1u
#endif
/* When the block is switched on (or the chain rebuilt) the network starts with the history of endless silence
 * (nam_a2lite_idle), so it can play at once. From zeros it answered for about 40 ms with a thump up to 10x its idle output,
 * and was muted for 2048 samples. The short fade is for the capture's own idle output, which need not be zero. */
#define GP100_NAM_FADE_SAMPLES 128u

/*
 * The network's ring buffers (116 KB, read and written in every audio block) live in ONE fast memory area
 * (on the pedal: cacheable on-chip OCRAM, see linker/gp100_flexspi.ld and BOARD_ConfigMPU; in SDRAM the block
 * spent half its time waiting for memory). So only one NAM block can run at a time: the first one reset after a
 * chain rebuild gets it, any other NAM block passes the audio through. The chain editor allows only one.
 */
typedef struct gp100_nam_core {
    nam_a2lite_state_t state;           /* the ring buffers, about 116 KB (the capture and the engine's small hot part live in nam.c) */
    gp100_nam_rate_t rate;
    float input[GP100_NAM_BLOCK];
    float net_input[GP100_NAM_RATE_MAX_FRAMES];     /* the same at the network's rate */
    float net_output[GP100_NAM_RATE_MAX_FRAMES];
    float output[GP100_NAM_BLOCK];
} gp100_nam_core_t;

/* What the effect-state pool holds for a NAM block. */
typedef struct gp100_nam {
    gp100_nam_core_t *core;   /* NULL: no capture bound, or the networks are all taken by other NAM blocks */
    float input_gain;
    float output_gain;
    float fade;
    uint16_t capture_index;
    uint32_t generation; /* the capture store's generation (gp100_nam_captures_changed) when last checked */
    uint32_t capture_crc; /* checksum field of the capture file when it was bound (0: none) */
    uint8_t slot;    /* which network (memory area) this block owns, once loaded */
    bool loaded;     /* a capture is bound and the network can run */
    bool running;    /* was enabled in the previous block */
    bool at_rest;    /* the network has not run since it was given the history of silence */
} gp100_nam_t;

/* Where the user captures live: slot is 0-based; returns the file in flash (or NULL for an empty slot) and its maximum size. */
typedef const uint8_t *(*gp100_nam_user_capture_reader_t)(uint8_t slot, size_t *size);
void gp100_nam_set_user_capture_reader(gp100_nam_user_capture_reader_t reader);

/* Capture files in flash or in the upload buffer, whichever kind this build plays: the checksum field (0 when the
 * file is not one) and a full check (header, checksum, shape). */
uint32_t gp100_nam_capture_crc_field(const void *file);
bool gp100_nam_capture_valid(const void *file, size_t size);

/* Returns the capture's blob, or NULL when the slot holds none. */
const uint8_t *gp100_nam_capture_blob(uint16_t index, size_t *size);
/* Label for the Capture control: the capture's own name, or "Empty 3" for a slot with no capture (valid for a
 * short time only: it points into a static buffer). NULL for an invalid index. */
const char *gp100_nam_capture_label(uint16_t index);

/* Selects the capture named by controls[GP100_NAM_CAPTURE] and clears all history. false: no usable capture, or
 * the network is owned by another NAM block (this block then passes the audio through). */
bool gp100_nam_reset(gp100_nam_t *nam, const float controls[GP100_NAM_CONTROL_COUNT]);
/* True when the Capture control changed, or a capture write changed the block's own capture (or the block has none
 * loaded), since the block last bound one, so it must be reset. A write to another slot only updates nam->generation. */
bool gp100_nam_needs_reload(gp100_nam_t *nam, const float controls[GP100_NAM_CONTROL_COUNT]);
/* Call after a capture slot was written or deleted (or a write failed): a NAM block whose capture changed rebinds it. */
void gp100_nam_captures_changed(void);
/*
 * Loading a capture and giving the network the history of silence take 30 % of a block each: too much for the audio interrupt of a
 * full chain. Once this was called, gp100_nam_process leaves both to gp100_nam_service, which the main loop calls: the block fades
 * out, is silent until the main loop has been there, and fades in. A block switched off is made ready for the next time at once.
 * Without it (the host tests) gp100_nam_process and gp100_effect_processor_process do everything themselves.
 */
void gp100_nam_defer_to_service(bool deferred);
bool gp100_nam_deferred(void);
/* True when it did something. */
bool gp100_nam_service(void);
/* Processes interleaved stereo in place; frame_count must be a multiple of 64. Disabled = audio untouched. */
void gp100_nam_process(gp100_nam_t *nam, const float controls[GP100_NAM_CONTROL_COUNT],
                       float *samples, size_t frame_count, bool enabled);

/*
 * Overload guard. The audio interrupt reports how long each block took (gp100_nam_guard_observe). If NAM was running
 * and the audio used all of the block time (100 % or more) for six blocks in a row, every NAM block switches itself off
 * (passes the audio through) until the chain is rebuilt (gp100_nam_guard_clear) or a NAM block is switched off and on
 * again, instead of starving the rest of the pedal. The first blocks after NAM starts are ignored: the network is cleared and the caches are cold.
 */
#define GP100_NAM_GUARD_HOT_PERCENT 100u
#define GP100_NAM_GUARD_HOT_BLOCKS 6u
#define GP100_NAM_GUARD_GRACE_BLOCKS 64u
void gp100_nam_guard_observe(uint32_t block_cycles, uint32_t budget_cycles);
bool gp100_nam_guard_tripped(void);
void gp100_nam_guard_clear(void);
/* The chain is being rebuilt (the audio does not run the effects meanwhile): clears the guard and frees the network
 * for the next gp100_nam_reset. */
void gp100_nam_chain_reset(void);
/* For the About page: NAM blocks loaded since the chain was last rebuilt, and whether one ran in the last block. */
uint32_t gp100_nam_loaded_count(void);
bool gp100_nam_running(void);
/* Load of the whole audio interrupt (percent of the block) in the block that tripped the guard. */
uint32_t gp100_nam_guard_trip_percent(void);

/* Cycle counter for timing NAM itself (the board supplies it; without one the numbers stay 0). */
void gp100_nam_set_cycle_counter(uint32_t (*read)(void));
/* Longest time one NAM block took to run, in cycles, since the last reset (start-up blocks excluded). */
uint32_t gp100_nam_peak_cycles(void);
void gp100_nam_reset_peak(void);
/* Largest sample (absolute, 1.0 = the effect chain's full scale) going into and coming out of the network since
 * the last gp100_nam_reset_peak (diagnostics: shows the network makes sound, and not NaN or clipping). */
void gp100_nam_peak_levels(float *input, float *output);

#endif
