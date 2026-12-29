#include "nam.h"

#include <stdatomic.h>
#include <math.h>
#include <stdio.h>
#include <string.h>


/* The one network (see gp100_nam_core_t). On the Cortex-M7 build it goes to the cacheable OCRAM section. */
#if defined(__ARM_ARCH_7EM__)
#define GP100_NAM_FAST_MEMORY __attribute__((section(".ocram_cached"), aligned(32)))
#else
#define GP100_NAM_FAST_MEMORY
#endif
static gp100_nam_core_t s_core GP100_NAM_FAST_MEMORY;
/* The engine's hot part (the capture's weights packed for the kernels, 7.5 KB, and the per-layer descriptors, 2 KB) goes
 * to plain DTCM (.bss), as tone3000 recommends: nothing there competes with the ring buffers for the data cache. */
static nam_a2lite_weights_t s_weights;
static nam_a2lite_t s_engine;
static gp100_nam_t *volatile s_core_owner[GP100_NAM_CORES];
static bool s_bound[GP100_NAM_CORES];   /* the network's engine is bound to its weights and rings (once) */
#if defined(GP100_NAM_UNLIMITED)
/* Test build: more networks, in SDRAM (slower: its cache does not allocate on writes), each with its own hot part. */
typedef struct gp100_nam_extra {
    gp100_nam_core_t core;
    nam_a2lite_weights_t weights;
    nam_a2lite_t engine;
} gp100_nam_extra_t;
static gp100_nam_extra_t s_extra[GP100_NAM_CORES - 1u] __attribute__((section(".sdram_bss"), aligned(32)));
#endif

static gp100_nam_core_t *core_at(unsigned slot)
{
#if defined(GP100_NAM_UNLIMITED)
    if (slot != 0u) {
        return &s_extra[slot - 1u].core;
    }
#endif
    (void)slot;
    return &s_core;
}

static nam_a2lite_weights_t *weights_at(unsigned slot)
{
#if defined(GP100_NAM_UNLIMITED)
    if (slot != 0u) {
        return &s_extra[slot - 1u].weights;
    }
#endif
    (void)slot;
    return &s_weights;
}

static nam_a2lite_t *engine_at(unsigned slot)
{
#if defined(GP100_NAM_UNLIMITED)
    if (slot != 0u) {
        return &s_extra[slot - 1u].engine;
    }
#endif
    (void)slot;
    return &s_engine;
}

static volatile bool s_guard_tripped;
static volatile bool s_ran_this_block;
static volatile uint32_t s_hot_blocks;
static volatile uint32_t s_grace_blocks;
static volatile uint32_t s_trip_percent;
static volatile uint32_t s_loaded_count;
static volatile bool s_running_last;
static volatile uint32_t s_peak_cycles;
static volatile float s_peak_input;
static volatile float s_peak_output;
static uint32_t (*s_read_cycles)(void);

void gp100_nam_set_cycle_counter(uint32_t (*read)(void))
{
    s_read_cycles = read;
}

uint32_t gp100_nam_peak_cycles(void)
{
    return s_peak_cycles;
}

void gp100_nam_reset_peak(void)
{
    s_peak_cycles = 0u;
    s_peak_input = 0.0f;
    s_peak_output = 0.0f;
}

void gp100_nam_peak_levels(float *input, float *output)
{
    if (input != NULL) {
        *input = s_peak_input;
    }
    if (output != NULL) {
        *output = s_peak_output;
    }
}

uint32_t gp100_nam_loaded_count(void)
{
    return s_loaded_count;
}

bool gp100_nam_running(void)
{
    return s_running_last;
}

void gp100_nam_guard_observe(uint32_t block_cycles, uint32_t budget_cycles)
{
    if (budget_cycles == 0u) {
        return;
    }
    s_running_last = s_ran_this_block;
    if (s_grace_blocks != 0u) {
        --s_grace_blocks;
        s_hot_blocks = 0u;
        s_ran_this_block = false;
        return;
    }
    if ((uint64_t)block_cycles * 100u >= (uint64_t)budget_cycles * GP100_NAM_GUARD_HOT_PERCENT) {
        if (s_hot_blocks < UINT32_MAX) {
            ++s_hot_blocks;
        }
    } else {
        s_hot_blocks = 0u;
    }
    if (s_hot_blocks >= GP100_NAM_GUARD_HOT_BLOCKS && s_ran_this_block) {
        s_trip_percent = (uint32_t)((uint64_t)block_cycles * 100u / budget_cycles);
        s_guard_tripped = true;
    }
    s_ran_this_block = false;
}

bool gp100_nam_guard_tripped(void)
{
    return s_guard_tripped;
}

uint32_t gp100_nam_guard_trip_percent(void)
{
    return s_trip_percent;
}

void gp100_nam_guard_clear(void)
{
    s_loaded_count = 0u;
    s_guard_tripped = false;
    s_hot_blocks = 0u;
    s_grace_blocks = GP100_NAM_GUARD_GRACE_BLOCKS;
}

/* The block that waits for the main loop, which has its network while this is set; and what it is to load. */
static gp100_nam_t *volatile s_request;
static float s_request_controls[GP100_NAM_CONTROL_COUNT];
static bool s_request_silent;
static bool s_deferred;

void gp100_nam_chain_reset(void)
{
    s_request = NULL;
    gp100_nam_guard_clear();
    for (unsigned i = 0u; i < GP100_NAM_CORES; ++i) {
        s_core_owner[i] = NULL;
    }
}

#define INPUT_LIMIT 0.999f
#define FADE_STEP (1.0f / (float)GP100_NAM_FADE_SAMPLES)
_Static_assert(NAM_A2LITE_MAX_BUFFER_SIZE == GP100_NAM_RATE_MAX_FRAMES && GP100_NAM_BLOCK == GP100_NAM_RATE_FRAMES,
               "the network takes what the resampler gives it (cmake/core.cmake)");

static gp100_nam_user_capture_reader_t s_user_reader;

void gp100_nam_set_user_capture_reader(gp100_nam_user_capture_reader_t reader)
{
    s_user_reader = reader;
}

uint32_t gp100_nam_capture_crc_field(const void *file)
{
    return a2f_capture_crc_field(file);
}

bool gp100_nam_capture_valid(const void *file, size_t size)
{
    return a2f_capture_parse(file, (unsigned)size, NULL, NULL) == 0;
}

const uint8_t *gp100_nam_capture_blob(uint16_t index, size_t *size)
{
    if (index == 0u || index > GP100_NAM_USER_CAPTURES || s_user_reader == NULL) {
        return NULL;
    }
    size_t max_size = 0u;
    const uint8_t *file = s_user_reader((uint8_t)(index - 1u), &max_size);
    if (file == NULL || gp100_nam_capture_crc_field(file) == 0u) {
        return NULL;
    }
    if (size != NULL) {
        *size = max_size;
    }
    return file;
}

const char *gp100_nam_capture_label(uint16_t index)
{
    static char label[28];
    if (index == 0u || index >= GP100_NAM_CAPTURE_COUNT) {
        return NULL;
    }
    size_t size = 0u;
    const uint8_t *file = gp100_nam_capture_blob(index, &size);
    if (file == NULL || size < 68u) {
        (void)snprintf(label, sizeof(label), "Empty %u", (unsigned)index);
        return label;
    }
    memcpy(label, file + 44, 24);
    label[24] = '\0';
    for (size_t i = 0u; label[i] != '\0'; ++i) {
        if ((unsigned char)label[i] < 0x20u || (unsigned char)label[i] > 0x7eu) {
            label[i] = '?';
        }
    }
    if (label[0] == '\0') {
        (void)snprintf(label, sizeof(label), "User %u", (unsigned)index);
    }
    return label;
}

static float db_to_gain(float db)
{
    return powf(10.0f, db * 0.05f);
}

static float clamp_db(float value, float low, float high)
{
    return value < low ? low : value > high ? high : value;
}

static void read_gains(const float controls[GP100_NAM_CONTROL_COUNT], float *input, float *output)
{
    *input = db_to_gain(clamp_db(controls[GP100_NAM_INPUT], GP100_NAM_MIN_INPUT_DB, GP100_NAM_MAX_INPUT_DB));
    *output = db_to_gain(clamp_db(controls[GP100_NAM_OUTPUT], GP100_NAM_MIN_OUTPUT_DB, GP100_NAM_MAX_OUTPUT_DB));
}

static uint32_t s_capture_generation;

void gp100_nam_captures_changed(void)
{
    ++s_capture_generation;
}

/* The capture file each user slot held when it last passed the full check (header, CRC-32 of the whole 7.5 KB file,
 * weight count, finite weights), as its checksum field and the store's generation then. The check runs inside the
 * audio callback on a Capture change; a file with the same checksum field that no capture write can have touched
 * since (the generation is the same) is the file that passed, so it is not read again. 0: not checked. */
static uint32_t s_checked_crc[GP100_NAM_USER_CAPTURES];
static uint32_t s_checked_generation[GP100_NAM_USER_CAPTURES];

/* The capture's weights, or NULL when the file fails the check. index: 1 .. GP100_NAM_USER_CAPTURES. */
static const float *checked_weights(uint16_t index, const uint8_t *blob, size_t size)
{
    const unsigned slot = index - 1u;
    const uint32_t crc = gp100_nam_capture_crc_field(blob);
    const float *weights = NULL;

    if (crc != 0u && s_checked_crc[slot] == crc && s_checked_generation[slot] == s_capture_generation) {
        return (const float *)(const void *)(blob + A2F_HEADER_BYTES);   /* where a2f_capture_parse points */
    }
    s_checked_crc[slot] = 0u;
    if (a2f_capture_parse(blob, (unsigned)size, &weights, NULL) != 0) {
        return NULL;
    }
    s_checked_crc[slot] = crc;
    s_checked_generation[slot] = s_capture_generation;
    return weights;
}

static uint32_t capture_crc_now(uint16_t index)
{
    const uint8_t *blob = gp100_nam_capture_blob(index, NULL);
    return blob != NULL ? gp100_nam_capture_crc_field(blob) : 0u;
}

bool gp100_nam_needs_reload(gp100_nam_t *nam, const float controls[GP100_NAM_CONTROL_COUNT])
{
    if (nam == NULL || controls == NULL) {
        return false;
    }
    if ((long)nam->capture_index != lroundf(controls[GP100_NAM_CAPTURE])) {
        return true;
    }
    if (nam->generation == s_capture_generation) {
        return false;
    }
    /* A capture slot was written. Only this block's own capture matters: a block that plays it keeps playing while
     * its file (checksum field) is the same; a block that could not load one tries again. */
    if (!nam->loaded || capture_crc_now(nam->capture_index) != nam->capture_crc) {
        return true;
    }
    nam->generation = s_capture_generation;
    return false;
}

bool gp100_nam_reset(gp100_nam_t *nam, const float controls[GP100_NAM_CONTROL_COUNT])
{
    size_t size = 0u;
    const uint8_t *blob;
    long index;

    if (nam == NULL || controls == NULL) {
        return false;
    }
    memset(nam, 0, sizeof(*nam));
    read_gains(controls, &nam->input_gain, &nam->output_gain);
    index = lroundf(controls[GP100_NAM_CAPTURE]);
    if (index < 0 || index >= (long)GP100_NAM_CAPTURE_COUNT) {
        return false;
    }
    nam->capture_index = (uint16_t)index;
    nam->generation = s_capture_generation;
    blob = gp100_nam_capture_blob(nam->capture_index, &size);
    if (blob == NULL) {
        return false;
    }
    nam->capture_crc = gp100_nam_capture_crc_field(blob);
    unsigned slot = GP100_NAM_CORES;   /* the network this block already owns, else the first free one */
    for (unsigned i = 0u; i < GP100_NAM_CORES && slot == GP100_NAM_CORES; ++i) {
        if (s_core_owner[i] == nam) {
            slot = i;
        }
    }
    for (unsigned i = 0u; i < GP100_NAM_CORES && slot == GP100_NAM_CORES; ++i) {
        if (s_core_owner[i] == NULL) {
            slot = i;
        }
    }
    if (slot == GP100_NAM_CORES) {
        return false;
    }
    s_core_owner[slot] = nam;
    gp100_nam_core_t *const core = core_at(slot);
    const float *weights = checked_weights(nam->capture_index, blob, size);
    if (weights == NULL || nam_a2lite_load_weights(weights_at(slot), weights, (int)A2F_WEIGHTS) != 0) {
        s_core_owner[slot] = NULL;
        return false;
    }
    /* The layer descriptors point into this network's weights and rings, which never move: after the first bind the
     * capture loaded above is already in place. */
    if (!s_bound[slot]) {
        nam_a2lite_init(engine_at(slot), weights_at(slot), &core->state);   /* binds and clears the ring buffers */
        s_bound[slot] = true;
    }
    nam->slot = (uint8_t)slot;
    nam->core = core;
    nam_a2lite_idle(engine_at(slot));   /* here and not at the first block: a preset change does this outside the audio interrupt */
    nam->at_rest = true;
    nam->loaded = true;
    ++s_loaded_count;
    return true;
}

void gp100_nam_defer_to_service(bool deferred)
{
    s_deferred = deferred;
}

bool gp100_nam_deferred(void)
{
    return s_deferred;
}

bool gp100_nam_service(void)
{
    gp100_nam_t *const nam = s_request;

    if (nam == NULL) {
        return false;
    }
    if (gp100_nam_needs_reload(nam, s_request_controls)) {
        (void)gp100_nam_reset(nam, s_request_controls);
    } else if (nam->loaded) {
        nam_a2lite_idle(engine_at(nam->slot));
        nam->at_rest = true;
    }
    atomic_thread_fence(memory_order_seq_cst);
    s_request = NULL;
    return true;
}

/* In the audio interrupt: the main loop is to make this block ready. One at a time; the next one asks again in its next block. */
static void request_service(gp100_nam_t *nam, const float controls[GP100_NAM_CONTROL_COUNT], bool silent)
{
    if (s_request == NULL) {
        memcpy(s_request_controls, controls, sizeof(s_request_controls));
        s_request_silent = silent;
        atomic_thread_fence(memory_order_seq_cst);
        s_request = nam;
    }
}

void gp100_nam_process(gp100_nam_t *nam, const float controls[GP100_NAM_CONTROL_COUNT],
                       float *samples, size_t frame_count, bool enabled)
{
    float target_input;
    float target_output;
    bool leaving = false;                /* another capture was chosen: this one fades out */

    if (nam == NULL || controls == NULL || samples == NULL) {
        return;
    }
    if (s_deferred) {
        if (s_request == nam) {
            if (!enabled) {
                s_guard_tripped = false;
                s_hot_blocks = 0u;
            } else if (s_request_silent && !s_guard_tripped) {
                memset(samples, 0, sizeof(float) * 2u * frame_count);
            }
            return;
        }
        leaving = gp100_nam_needs_reload(nam, controls);
        const bool has_network = nam->loaded && nam->slot < GP100_NAM_CORES && s_core_owner[nam->slot] == nam;
        const bool sounds = enabled && has_network && !s_guard_tripped;
        if (leaving ? !(sounds && nam->running && nam->fade > 0.0f) : has_network && !nam->at_rest && !(enabled && nam->running)) {
            nam->running = false;
            request_service(nam, controls, has_network);
            if (sounds) {
                memset(samples, 0, sizeof(float) * 2u * frame_count);
            }
            if (!enabled) {
                s_guard_tripped = false;
                s_hot_blocks = 0u;
            }
            return;
        }
    }
    if (!enabled) {
        /* Switching a NAM block off is also how to retry after the overload guard has switched NAM off. */
        nam->running = false;
        s_guard_tripped = false;
        s_hot_blocks = 0u;
        return;
    }
    gp100_nam_core_t *const core = nam->core;
    if (!nam->loaded || core == NULL || nam->slot >= GP100_NAM_CORES || s_core_owner[nam->slot] != nam || s_guard_tripped) {
        nam->running = false;
        return;
    }
    s_ran_this_block = true;
    if (!nam->running) {
        /* Switched on: start as after a long silence, with a short fade. */
        if (!nam->at_rest) {
            nam_a2lite_idle(engine_at(nam->slot));
        }
        nam->at_rest = false;
        gp100_nam_rate_reset(&core->rate);
        nam->fade = 0.0f;
        nam->running = true;
        s_grace_blocks = GP100_NAM_GUARD_GRACE_BLOCKS;
    }
    read_gains(controls, &target_input, &target_output);
    float peak_in = s_peak_input;
    float peak_out = s_peak_output;
    const uint32_t started = s_read_cycles != NULL ? s_read_cycles() : 0u;

#if defined(__ARM_ARCH_7EM__)
    /* Flush denormals to zero (tone3000: they are slow on the M7 FPU and a decaying signal makes them); only for the
     * time NAM runs, so the other effects are not touched. */
    uint32_t fpscr;
    __asm__ volatile("vmrs %0, fpscr" : "=r"(fpscr));
    __asm__ volatile("vmsr fpscr, %0" : : "r"(fpscr | (3u << 24)));
#endif
    for (size_t first = 0u; first + GP100_NAM_BLOCK <= frame_count; first += GP100_NAM_BLOCK) {
        const float input_step = (target_input - nam->input_gain) / (float)GP100_NAM_BLOCK;
        const float output_step = (target_output - nam->output_gain) / (float)GP100_NAM_BLOCK;
        float *block = samples + 2u * first;
        float input_gain = nam->input_gain;
        float output_gain = nam->output_gain;

        for (size_t i = 0u; i < GP100_NAM_BLOCK; ++i) {
            float value = block[2u * i] * input_gain;
            input_gain += input_step;
            value = value > INPUT_LIMIT ? INPUT_LIMIT : value < -INPUT_LIMIT ? -INPUT_LIMIT : value;
            peak_in = fmaxf(peak_in, fabsf(value));
            core->input[i] = value;
        }
        {
            const float *const engine_in[1] = {core->net_input};
            float *const engine_out[1] = {core->net_output};
            const size_t count = gp100_nam_rate_up(&core->rate, core->input, core->net_input);
            nam_a2lite_process(engine_at(nam->slot), engine_in, engine_out, (int)count);
            gp100_nam_rate_down(&core->rate, core->net_output, count, core->output);
        }
        for (size_t i = 0u; i < GP100_NAM_BLOCK; ++i) {
            float value = core->output[i] * output_gain * nam->fade;
            output_gain += output_step;
            if (leaving) {
                nam->fade = nam->fade > FADE_STEP ? nam->fade - FADE_STEP : 0.0f;
            } else if (nam->fade < 1.0f) {
                nam->fade += FADE_STEP;
                if (nam->fade > 1.0f) {
                    nam->fade = 1.0f;
                }
            }
            block[2u * i] = value;
            block[2u * i + 1u] = value;
            /* NaN would fail every comparison: count it as huge so the diagnostics show it */
            peak_out = !(fabsf(value) <= peak_out) ? (value == value ? fabsf(value) : 1e30f) : peak_out;
        }
        nam->input_gain = target_input;
        nam->output_gain = target_output;
    }
#if defined(__ARM_ARCH_7EM__)
    __asm__ volatile("vmsr fpscr, %0" : : "r"(fpscr));
#endif
    s_peak_input = peak_in;
    s_peak_output = peak_out;
    if (s_read_cycles != NULL && s_grace_blocks == 0u) {
        const uint32_t used = s_read_cycles() - started;
        if (used > s_peak_cycles) {
            s_peak_cycles = used;
        }
    }
}
