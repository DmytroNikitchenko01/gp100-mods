/* On-pedal effect benchmark (test builds only; patch_tree.py adds it to an OpenGP100 sources tree).
 *
 * The PC asks for one algorithm at a time:
 *   BENCH_START  (write, raw [family, algorithm u16 le, seed u32 le]) queues the job and answers OK at once;
 *   BENCH_RESULT (read, no payload) answers [OK, state, result words...], state 0 idle, 1 running, 2 done.
 * The job runs in the main loop (MIDI requests are handled with interrupts off, an audio block's worth of work
 * there would stop the sound). Every timed block runs with interrupts off and is counted with the DWT cycle
 * counter, so the numbers are the effect's own cycles: no USB, display or audio interrupt in them.
 *
 * Per algorithm, on its own processor and state (an SDRAM arena at the same address modulo 64 KB as the real
 * effect state, so cache sets line up the way they do in a chain):
 *   hash phase   12 blocks exactly like the emulator bench (gp100-deps/bench/driver.c, seed = 12345 + its id):
 *                default knobs, new random knobs at blocks 4 and 8; FNV-1a of every output block -> the same
 *                hash as the emulator when the pedal computes bit for bit what the emulator does
 *   warm         32 settling blocks at default knobs, then 64 timed blocks
 *   cold         16 blocks, each after cleaning and invalidating both caches (worst case after other work)
 *   glide        64 timed blocks, new random knobs every 8 blocks (the coefficient paths while knobs move)
 */
#include "audio/effects/effect_catalog.h"
#include "audio/effects/effect_processor.h"
#include "board/board.h"
#include "fsl_common.h"

#include <stdint.h>
#include <string.h>

#define HW_BENCH_FRAMES 64u
#define HW_BENCH_HASH_BLOCKS 12u
#define HW_BENCH_SETTLE_BLOCKS 700u /* 1 s: knob glides last up to 170 blocks after the jump to the defaults, and Freeze holds after 0.3 s */
#define HW_BENCH_WARM_BLOCKS 64u
#define HW_BENCH_COLD_BLOCKS 16u
#define HW_BENCH_GLIDE_BLOCKS 64u
#define HW_BENCH_ARENA_BYTES (3u * 1024u * 1024u)
#define HW_BENCH_ALIGN_SPAN 0x10000u

enum {
    HW_BENCH_IDLE = 0,
    HW_BENCH_RUNNING = 1,
    HW_BENCH_DONE = 2,
};

enum {                      /* result words */
    HW_R_STATUS,            /* 0 ok, 1 no such algorithm, 2 state too big, 3 bind/prepare refused */
    HW_R_STATE_BYTES,
    HW_R_FIRST,             /* cycles of the first block after prepare */
    HW_R_HASH,
    HW_R_PROCESSED,         /* blocks of the hash phase the processor reported as processed */
    HW_R_STATUS_BITS,       /* 1 << gp100_effect_processor_result_t of every hash-phase block */
    HW_R_HASH_MAX,
    HW_R_WARM_MIN,
    HW_R_WARM_MED,
    HW_R_WARM_MAX,
    HW_R_COLD_MED,
    HW_R_COLD_MAX,
    HW_R_GLIDE_MIN,
    HW_R_GLIDE_MED,
    HW_R_GLIDE_MAX,
    HW_R_COUNT
};

bool gp100_hw_bench_request(const uint8_t *raw, size_t length);
size_t gp100_hw_bench_result(uint8_t *out, size_t capacity);
void gp100_hw_bench_service(void);

extern uint8_t __effect_state_start__[];
#if defined(HW_BENCH_FAST_CABINET)
extern gp100_cabinet_t s_firstCabinet;             /* audio_binding.c; patch_tree.py drops its `static` */
#endif
#if defined(HW_BENCH_CABINET_EXTRAS)
extern gp100_cabinet_extras_t s_firstCabinetExtras;     /* 0.20.0 and later: its second cabinet, filters and room, in the OCRAM */
#endif
static bool s_hwBenchSdramCabinet;                 /* bit 15 of the algorithm: a cabinet as the second one of a chain */

/* The bench borrows the looper's memory (this file is included at the end of application.c): since 0.11.0 the SDRAM has less
 * than 1 MB free. A recorded loop is lost when a bench runs. */
#define s_hwBenchArena ((uint8_t *)s_looperStorage)
_Static_assert(sizeof(s_looperStorage) >= HW_BENCH_ARENA_BYTES + HW_BENCH_ALIGN_SPAN, "the bench's memory fits the looper's");
GP100_SDRAM_BSS_SECTION_ALIGN(static gp100_effect_processor_t s_hwBenchProcessor, 32);
static float s_hwBenchAudio[HW_BENCH_FRAMES * 2u];
/* Not in the DTCM: with the first cabinet and the user effect slots there is no room for it. */
GP100_SDRAM_BSS_SECTION_ALIGN(static uint32_t s_hwBenchCycles[HW_BENCH_WARM_BLOCKS], 32);
static volatile uint8_t s_hwBenchState;
static uint8_t s_hwBenchFamily;
static uint16_t s_hwBenchAlgorithm;
static uint32_t s_hwBenchSeed;
static uint32_t s_hwBenchResult[HW_R_COUNT];
static uint32_t s_hwBenchRng;
static uint32_t s_hwBenchSample;

/* --- the emulator bench's signal and knobs, unchanged (driver.c) --- */
static uint32_t hw_bench_rng(void)
{
    s_hwBenchRng = s_hwBenchRng * 1664525u + 1013904223u;
    return s_hwBenchRng;
}

static float hw_bench_signal_at(uint32_t n, uint32_t channel)
{
    static const float level[4] = {0.05f, 0.2f, 0.5f, 0.9f};
    float phase1 = (float)((n * 7u) % 400u) / 400.f;
    float phase2 = (float)((n * 3u + channel * 50u) % 441u) / 441.f;
    float tri1 = phase1 < .5f ? 4.f * phase1 - 1.f : 3.f - 4.f * phase1;
    float tri2 = phase2 < .5f ? 4.f * phase2 - 1.f : 3.f - 4.f * phase2;
    float noise = ((float)(hw_bench_rng() >> 9) / 8388608.f - .5f) * .02f;
    return level[(n / (HW_BENCH_FRAMES * 3u)) & 3u] * (.7f * tri1 + .3f * tri2) + noise;
}

static void hw_bench_set_parameters(gp100_effect_family_t family, size_t algorithm, gp100_effect_slot_state_t *slot,
                                    int random)
{
    size_t count = gp100_effect_parameter_count(family, algorithm);
    for (size_t i = 0; i < count; ++i) {
        gp100_parameter_rule_t rule;
        if (!gp100_effect_parameter_rule(family, algorithm, i, slot->parameters, &rule)) continue;
        float value = rule.default_value;
        if (random) {
            uint32_t span = (uint32_t)(rule.maximum - rule.minimum) + 1u;
            value = rule.minimum + (float)(hw_bench_rng() % (span ? span : 1u));
        }
        (void)gp100_effect_apply_parameter_change(family, algorithm, i, value, slot->parameters, NULL);
    }
}
/* --- */

static bool hw_bench_read_asset(void *context, uint32_t flashOffset, uint8_t *destination, size_t size)
{
    (void)context;
    if (destination == NULL || flashOffset > BOARD_FLASH_SIZE || size > BOARD_FLASH_SIZE - flashOffset) {
        return false;
    }
    memcpy(destination, (const uint8_t *)(uintptr_t)(UINT32_C(0x60000000) + flashOffset), size);
    return true;
}

static void hw_bench_fill(void)
{
    for (uint32_t i = 0; i < HW_BENCH_FRAMES; ++i, ++s_hwBenchSample) {
        s_hwBenchAudio[i * 2u] = hw_bench_signal_at(s_hwBenchSample, 0);
        s_hwBenchAudio[i * 2u + 1u] = hw_bench_signal_at(s_hwBenchSample, 1);
    }
}

/* One block with interrupts off; cold = clean and invalidate both caches first (inside the same critical section). */
static uint32_t hw_bench_block(gp100_effect_family_t family, const gp100_effect_slot_state_t *slot, bool cold,
                               gp100_effect_processor_result_t *result)
{
    const uint32_t mask = DisableGlobalIRQ();
    if (cold) {
        SCB_CleanInvalidateDCache();
        SCB_InvalidateICache();
    }
    const uint32_t start = DWT->CYCCNT;
    *result = gp100_effect_processor_process(&s_hwBenchProcessor, family, slot, s_hwBenchAudio, HW_BENCH_FRAMES);
    const uint32_t cycles = DWT->CYCCNT - start;
    EnableGlobalIRQ(mask);
    return cycles;
}

static void hw_bench_stats(uint32_t *values, size_t count, uint32_t *low, uint32_t *median, uint32_t *high)
{
    for (size_t i = 1; i < count; ++i) {           /* insertion sort, at most 64 values */
        const uint32_t v = values[i];
        size_t j = i;
        while (j > 0u && values[j - 1u] > v) {
            values[j] = values[j - 1u];
            --j;
        }
        values[j] = v;
    }
    if (low) *low = values[0];
    if (median) *median = values[count / 2u];
    if (high) *high = values[count - 1u];
}

static void hw_bench_run(void)
{
    const gp100_effect_family_t family = (gp100_effect_family_t)s_hwBenchFamily;
    const size_t algorithm = s_hwBenchAlgorithm;
    uint32_t *r = s_hwBenchResult;
    gp100_effect_processor_result_t res;

    memset(r, 0, sizeof(s_hwBenchResult));
    if ((unsigned)family >= GP100_EFFECT_FAMILY_COUNT || algorithm >= gp100_effect_algorithm_count(family) ||
        !gp100_effect_available(family, algorithm)) {
        r[HW_R_STATUS] = 1u;
        return;
    }
    size_t bytes = gp100_effect_processor_state_size_for(family, algorithm);
    r[HW_R_STATE_BYTES] = (uint32_t)bytes;
    if (bytes > HW_BENCH_ARENA_BYTES) {
        r[HW_R_STATUS] = 2u;
        return;
    }
    /* same address modulo 64 KB as the first block of a real chain */
    const uintptr_t want = (uintptr_t)__effect_state_start__ % HW_BENCH_ALIGN_SPAN;
    const uintptr_t have = (uintptr_t)s_hwBenchArena % HW_BENCH_ALIGN_SPAN;
    uint8_t *state = s_hwBenchArena + ((want - have + HW_BENCH_ALIGN_SPAN) % HW_BENCH_ALIGN_SPAN);
#if defined(HW_BENCH_FAST_CABINET)
    /* A chain's first cabinet lives in DTCM. The bench's chain is empty, so that state is free. */
    if (family == GP100_EFFECT_CABINET && !s_hwBenchSdramCabinet) {
        state = (uint8_t *)&s_firstCabinet;
        /* state_size_for() counts the extras too, which are elsewhere here: clearing that many bytes from s_firstCabinet on wipes the
         * USB's and the main loop's memory, and the pedal has to be unplugged. */
        bytes = sizeof(s_firstCabinet);
    }
#endif

    gp100_effect_processor_reset(&s_hwBenchProcessor);
    memset(state, 0, bytes);
    gp100_effect_slot_state_t slot;
    memset(&slot, 0, sizeof(slot));
    slot.enabled = true;
    slot.algorithm_loaded = true;
    slot.algorithm_index = (uint16_t)algorithm;
    slot.family = family;
    slot.instance_id = 0;
    hw_bench_set_parameters(family, algorithm, &slot, 0);
    const bool bound = gp100_effect_processor_bind(&s_hwBenchProcessor, family, state);
#if defined(HW_BENCH_CABINET_EXTRAS)
    if (bound && state == (uint8_t *)&s_firstCabinet) {
        memset(&s_firstCabinetExtras, 0, sizeof(s_firstCabinetExtras));
        gp100_effect_processor_set_cabinet_extras(&s_hwBenchProcessor, &s_firstCabinetExtras);
    }
#endif
    if (!bound ||
        (family == GP100_EFFECT_CABINET &&
         !gp100_effect_processor_set_asset_reader(&s_hwBenchProcessor, hw_bench_read_asset, NULL)) ||
        !gp100_effect_processor_set_tempo_bpm(&s_hwBenchProcessor, 120) ||
        !gp100_effect_processor_prepare_slot(&s_hwBenchProcessor, family, &slot)) {
        r[HW_R_STATUS] = 3u;
        return;
    }

    s_hwBenchRng = s_hwBenchSeed;
    s_hwBenchSample = 0;
    uint32_t hash = 2166136261u;
    for (uint32_t b = 0; b < HW_BENCH_HASH_BLOCKS; ++b) {
        if (b == 4u || b == 8u) hw_bench_set_parameters(family, algorithm, &slot, 1);
        hw_bench_fill();
        const uint32_t cycles = hw_bench_block(family, &slot, false, &res);
        if (b == 0u) r[HW_R_FIRST] = cycles;
        if (cycles > r[HW_R_HASH_MAX]) r[HW_R_HASH_MAX] = cycles;
        r[HW_R_STATUS_BITS] |= 1u << (uint32_t)res;
        if (res == GP100_EFFECT_PROCESSOR_PROCESSED) r[HW_R_PROCESSED]++;
        const uint8_t *bytes8 = (const uint8_t *)s_hwBenchAudio;
        for (size_t k = 0; k < sizeof(s_hwBenchAudio); ++k) {
            hash ^= bytes8[k];
            hash *= 16777619u;
        }
    }
    r[HW_R_HASH] = hash;

    hw_bench_set_parameters(family, algorithm, &slot, 0);
    for (uint32_t b = 0; b < HW_BENCH_SETTLE_BLOCKS; ++b) {
        hw_bench_fill();
        (void)hw_bench_block(family, &slot, false, &res);
    }
    for (uint32_t b = 0; b < HW_BENCH_WARM_BLOCKS; ++b) {
        hw_bench_fill();
        s_hwBenchCycles[b] = hw_bench_block(family, &slot, false, &res);
    }
    hw_bench_stats(s_hwBenchCycles, HW_BENCH_WARM_BLOCKS, &r[HW_R_WARM_MIN], &r[HW_R_WARM_MED], &r[HW_R_WARM_MAX]);

    for (uint32_t b = 0; b < HW_BENCH_COLD_BLOCKS; ++b) {
        hw_bench_fill();
        s_hwBenchCycles[b] = hw_bench_block(family, &slot, true, &res);
    }
    hw_bench_stats(s_hwBenchCycles, HW_BENCH_COLD_BLOCKS, NULL, &r[HW_R_COLD_MED], &r[HW_R_COLD_MAX]);

    for (uint32_t b = 0; b < HW_BENCH_GLIDE_BLOCKS; ++b) {
        if (b % 8u == 0u) hw_bench_set_parameters(family, algorithm, &slot, 1);
        hw_bench_fill();
        s_hwBenchCycles[b] = hw_bench_block(family, &slot, false, &res);
    }
    hw_bench_stats(s_hwBenchCycles, HW_BENCH_GLIDE_BLOCKS, &r[HW_R_GLIDE_MIN], &r[HW_R_GLIDE_MED], &r[HW_R_GLIDE_MAX]);
    gp100_effect_processor_reset(&s_hwBenchProcessor);
}

bool gp100_hw_bench_request(const uint8_t *raw, size_t length)
{
    if (length != 7u || s_hwBenchState == HW_BENCH_RUNNING) {
        return false;
    }
    s_hwBenchFamily = raw[0];
    s_hwBenchAlgorithm = (uint16_t)((raw[1] | (raw[2] << 8)) & 0x7fff);
    s_hwBenchSdramCabinet = (raw[2] & 0x80u) != 0u;
    s_hwBenchSeed = (uint32_t)raw[3] | ((uint32_t)raw[4] << 8) | ((uint32_t)raw[5] << 16) | ((uint32_t)raw[6] << 24);
    s_hwBenchState = HW_BENCH_RUNNING;
    return true;
}

size_t gp100_hw_bench_result(uint8_t *out, size_t capacity)
{
    const size_t n = 2u + 4u * HW_R_COUNT;
    if (capacity < n) {
        return 0u;
    }
    out[0] = 0u;
    out[1] = s_hwBenchState;
    for (size_t i = 0; i < HW_R_COUNT; ++i) {
        const uint32_t v = s_hwBenchState == HW_BENCH_DONE ? s_hwBenchResult[i] : 0u;
        out[2u + 4u * i] = (uint8_t)v;
        out[3u + 4u * i] = (uint8_t)(v >> 8);
        out[4u + 4u * i] = (uint8_t)(v >> 16);
        out[5u + 4u * i] = (uint8_t)(v >> 24);
    }
    return n;
}

static void hw_bench_panel_service(void);

void gp100_hw_bench_service(void)
{
    hw_bench_panel_service();
    if (s_hwBenchState != HW_BENCH_RUNNING) {
        return;
    }
    hw_bench_run();
    s_hwBenchState = HW_BENCH_DONE;
}

/* --- what the tuner shows (tunertest.py) --- */
void gp100_hw_bench_tuner(uint32_t values[8]);
#if defined(HW_BENCH_TUNER)
static uint32_t s_hwBenchLooks, s_hwBenchLookSum;
static uint32_t s_hwBenchAttackMs;
static uint32_t s_hwBenchDraws, s_hwBenchDrawSum;

static void gp100_hw_bench_tuner_draw(uint32_t cycles)
{
    ++s_hwBenchDraws;
    s_hwBenchDrawSum += cycles / 64u;
}

static void gp100_hw_bench_tuner_look(int result, uint32_t cycles, bool attack)
{
    if (result == GP100_TUNER_PITCH_WAIT) {
        return;
    }
    ++s_hwBenchLooks;
    s_hwBenchLookSum += cycles / 64u;
    if (attack) {
        s_hwBenchAttackMs = g_gp100_board_state.milliseconds;
    }
}

/* What one step of a look at a strum costs (strumtest.py). */
static uint32_t s_hwBenchStrumSteps, s_hwBenchStrumSum, s_hwBenchStrumMax, s_hwBenchStrumLooks;

void gp100_hw_bench_tuner_strum(uint32_t cycles, uint32_t step)
{
    static uint32_t before;

    if (step == 0u && before > 2u) {              /* a look is finished: */
        ++s_hwBenchStrumLooks;
    }
    before = step;
    if (step != 0u) {
        ++s_hwBenchStrumSteps;
        s_hwBenchStrumSum += cycles / 64u;
        s_hwBenchStrumMax = cycles > s_hwBenchStrumMax ? cycles : s_hwBenchStrumMax;
    }
}

void gp100_hw_bench_tuner(uint32_t values[8])
{
    const gp100_tuner_reading_t *reading = &s_runtime.ui.tuner.reading;

    values[0] = g_gp100_board_state.milliseconds;
    values[1] = reading->valid ? 1u + reading->stable_note_index : 0u;
    memcpy(&values[2], &reading->pitch_cents, 4u);
    values[3] = s_hwBenchAttackMs;
    values[4] = s_hwBenchLooks;
    values[5] = s_hwBenchLookSum;               /* in 64 cycles */
    values[6] = s_hwBenchDraws;
    values[7] = s_hwBenchDrawSum;
    if (gp100_tuner_wants_strum(&s_runtime.ui.tuner)) {
        const gp100_tuner_model_t *model = &s_runtime.ui.tuner;

        values[0] = s_hwBenchStrumLooks;
        if (model->strum_shown) {                /* 0x100 | the strings that ring, and the cents of six strings */
            values[1] = 0x100u | model->strum.sounding;
            memcpy(&values[2], model->strum.cents, 6u * 4u);
        } else {
            values[4] = s_hwBenchStrumSteps;
            values[5] = s_hwBenchStrumSum;
            values[6] = s_hwBenchStrumMax;
        }
    }
}
#else
void gp100_hw_bench_tuner(uint32_t values[8])
{
    memset(values, 0, 8u * sizeof(values[0]));
}
#endif

/* The level and direction of every pin of GPIO1, 2, 3 and 5: pins.py watches them while someone plugs a jack. */
void gp100_hw_bench_pins(uint32_t values[8])
{
    GPIO_Type *const ports[4] = {GPIO1, GPIO2, GPIO3, GPIO5};
    CLOCK_EnableClock(kCLOCK_Gpio2);
    CLOCK_EnableClock(kCLOCK_Gpio5);
    for (size_t i = 0u; i < 4u; ++i) {
        values[i] = ports[i]->PSR;
        values[4u + i] = ports[i]->GDIR;
    }
}

/* pins.py. Page 0: the latest two ADC values (u16). Pages 1 to 4: 32 pads each, in the order of IOMUXC's registers, then the
 * three of GPIO5: [function | forced input << 3, pull and keeper bits (PAD_CTL 12 to 16)]. */
size_t gp100_hw_bench_pads(uint8_t page, uint8_t out[64])
{
    if (page == 0u) {
        uint16_t samples[GP100_ADC_CHANNEL_COUNT] = {0u};
        (void)GP100_AnalogReadLatest(samples, NULL);
        for (size_t i = 0u; i < 2u; ++i) {
            out[2u * i] = (uint8_t)samples[i];
            out[2u * i + 1u] = (uint8_t)(samples[i] >> 8);
        }
        return 4u;
    }
    size_t n = 0u;
    for (size_t pad = (page - 1u) * 32u; pad < page * 32u && pad < 127u; ++pad) {
        const volatile uint32_t *const snvs = (const volatile uint32_t *)IOMUXC_SNVS_BASE;
        const uint32_t mux = pad < 124u ? IOMUXC->SW_MUX_CTL_PAD[pad] : snvs[pad - 124u];
        const uint32_t control = pad < 124u ? IOMUXC->SW_PAD_CTL_PAD[pad] : snvs[pad - 124u + 6u];
        out[n++] = (uint8_t)((mux & 7u) | ((mux >> 4) & 1u) << 3);
        out[n++] = (uint8_t)((control >> 12) & 0x1fu);
    }
    return n;
}

/* A weak pull-up (100 kOhm, 33 uA into a short) on pads that nothing uses, neither here nor in Valeton's firmware: a contact to
 * ground shows only with one. Only while the pad is a GPIO input; `false` puts back what was there. */
void gp100_hw_bench_pull_up(bool on)
{
    static const struct { uint8_t pad, port, bit; } pads[] = {
        {54u, 1u, 12u},                                                        /* AD_B0_12 */
        {102u, 2u, 28u}, {103u, 2u, 29u}, {104u, 2u, 30u}, {105u, 2u, 31u},    /* B1_12 to B1_15 */
        {112u, 3u, 0u}, {113u, 3u, 1u}, {114u, 3u, 2u}, {115u, 3u, 3u},        /* SD_B1_00 to SD_B1_03 */
    };
    GPIO_Type *const ports[4] = {NULL, GPIO1, GPIO2, GPIO3};
    static uint32_t before[ARRAY_SIZE(pads)];
    static uint16_t changed;

    for (size_t i = 0u; i < ARRAY_SIZE(pads); ++i) {
        volatile uint32_t *const control = &IOMUXC->SW_PAD_CTL_PAD[pads[i].pad];
        const bool input = (IOMUXC->SW_MUX_CTL_PAD[pads[i].pad] & 7u) == 5u &&
            (ports[pads[i].port]->GDIR >> pads[i].bit & 1u) == 0u;
        if (on && input && (changed >> i & 1u) == 0u) {
            before[i] = *control;
            changed |= (uint16_t)(1u << i);
            *control = (before[i] & ~UINT32_C(0x1f000)) | UINT32_C(0x1b000);   /* hysteresis, 100 K up, pull, enabled */
        } else if (!on && (changed >> i & 1u) != 0u) {
            *control = before[i];
            changed &= (uint16_t)~(1u << i);
        }
    }
}

/* The fill of the USB playback buffer when an audio block reads it: the first 1024 blocks after the first packet one by
 * one, then how often each fill was seen. target: the reserve a stream starts with (0: the firmware's own). */
volatile uint8_t gp100_hw_bench_target;
GP100_SDRAM_BSS_SECTION_ALIGN(static uint8_t s_hwBenchFill[1024], 4);
GP100_SDRAM_BSS_SECTION_ALIGN(static uint16_t s_hwBenchFillCount[256], 4);
static volatile uint16_t s_hwBenchFillAt;
static uint8_t s_hwBenchFillPage;

void gp100_hw_bench_fill(size_t available);
void gp100_hw_bench_fill(size_t available)
{
    const uint8_t fill = available > 255u ? 255u : (uint8_t)available;

    if (s_hwBenchFillAt == 0u && fill == 0u) {
        return;
    }
    if (s_hwBenchFillAt < sizeof(s_hwBenchFill)) {
        s_hwBenchFill[s_hwBenchFillAt++] = fill;
    } else if (s_hwBenchFillCount[fill] != UINT16_MAX) {
        ++s_hwBenchFillCount[fill];
    }
}

void gp100_hw_bench_fill_select(uint8_t page, uint8_t target)
{
    if (page == 255u) {
        const uint32_t mask = DisableGlobalIRQ();
        memset(s_hwBenchFill, 0, sizeof(s_hwBenchFill));
        memset(s_hwBenchFillCount, 0, sizeof(s_hwBenchFillCount));
        s_hwBenchFillAt = 0u;
        gp100_hw_bench_target = target;
        EnableGlobalIRQ(mask);
    } else {
        s_hwBenchFillPage = page;
    }
}

void gp100_hw_bench_fill_page(uint32_t values[8])
{
    const size_t at = 32u * s_hwBenchFillPage;

    memset(values, 0, 32u);
    if (at < sizeof(s_hwBenchFill)) {
        memcpy(values, s_hwBenchFill + at, 32u);
    } else if (at - sizeof(s_hwBenchFill) < sizeof(s_hwBenchFillCount)) {
        memcpy(values, (const uint8_t *)s_hwBenchFillCount + (at - sizeof(s_hwBenchFill)), 32u);
    }
}

/* --- transfers to the panel that fail (panelstress.py) ---
 * Counted since boot: byte transfers, pixel transfers, how many of each failed; the status and the number of the first failure;
 * how often a byte transfer "ended" while the module was still sending; the longest time it stayed busy after a refusal. */
#include "display/display_transport.h"
#include "display/gp100_display.h"
#include "fsl_gpio.h"
#include "fsl_lpspi.h"

status_t gp100_hw_bench_panel(status_t status, bool pixels);
void gp100_hw_bench_panel_start(uint8_t mode);
void gp100_hw_bench_panel_result(uint32_t values[8]);

static volatile uint32_t s_hwBenchPanel[8];
static volatile uint8_t s_hwBenchPanelMode;

status_t gp100_hw_bench_panel(status_t status, bool pixels)
{
    ++s_hwBenchPanel[pixels ? 1 : 0];
    if (status != kStatus_Success) {
        const uint32_t start = DWT->CYCCNT;
        while ((LPSPI_GetStatusFlags(LPSPI1) & (uint32_t)kLPSPI_ModuleBusyFlag) != 0u && DWT->CYCCNT - start < 600000u) {
        }
        const uint32_t cycles = DWT->CYCCNT - start;
        if (s_hwBenchPanel[2] + s_hwBenchPanel[3] == 0u) {
            s_hwBenchPanel[4] = (uint32_t)status;
            s_hwBenchPanel[5] = s_hwBenchPanel[0] + s_hwBenchPanel[1];
        }
        ++s_hwBenchPanel[pixels ? 3 : 2];
        s_hwBenchPanel[7] = cycles > s_hwBenchPanel[7] ? cycles : s_hwBenchPanel[7];
    } else if (!pixels && (LPSPI_GetStatusFlags(LPSPI1) & (uint32_t)kLPSPI_ModuleBusyFlag) != 0u) {
        ++s_hwBenchPanel[6];
    }
    return status;
}

/* The way up to 0.7.0: nothing waits for the last byte. */
static void hw_bench_panel_window_without_wait(void)
{
    static const uint8_t bytes[5][4] = {{0x2au}, {0u, 0u, 0u, 15u}, {0x2bu}, {0u, 0u, 0u, 15u}, {0x2cu}};

    for (size_t i = 0u; i < 5u; ++i) {
        lpspi_transfer_t transfer = {.txData = (uint8_t *)(uintptr_t)bytes[i], .rxData = NULL,
                                     .dataSize = (i & 1u) != 0u ? 4u : 1u, .configFlags = kLPSPI_MasterPcs0};
        GPIO_PinWrite(GPIO3, 15u, (uint8_t)(i & 1u));                      /* D/C */
        if (gp100_hw_bench_panel(LPSPI_MasterTransferBlocking(LPSPI1, &transfer), false) != kStatus_Success) {
            break;
        }
    }
    GPIO_PinWrite(GPIO3, 15u, 1u);
}

/* Every message with mode 1 or 2 sets 4000 windows (20,000 byte transfers): 1 without the wait for the last byte, 2 as the
 * firmware does it, 3 the same with a pixel transfer after each (400 windows). 0: the picture comes back. 255: clear the
 * counters. */
void gp100_hw_bench_panel_start(uint8_t mode)
{
    if (mode == 255u) {
        for (size_t i = 0u; i < 8u; ++i) {
            s_hwBenchPanel[i] = 0u;
        }
        return;
    }
    s_hwBenchPanelMode = mode;
}

void gp100_hw_bench_panel_result(uint32_t values[8])
{
    for (size_t i = 0u; i < 8u; ++i) {
        values[i] = s_hwBenchPanel[i];
    }
}

static void hw_bench_panel_service(void)
{
    static bool working;
    const uint8_t mode = s_hwBenchPanelMode;

    if (mode == 0u) {
        if (working) {                              /* the picture comes back */
            working = false;
            s_framebuffer.dirty = true;
            (void)GP100_ApplicationRender();
        }
        return;
    }
    working = true;
    for (size_t i = 0u; i < (mode == 3u ? 400u : 4000u); ++i) {
        if (mode == 1u) {
            hw_bench_panel_window_without_wait();
        } else {
            (void)GP100_DisplaySetWindow(0u, 0u, 16u, 16u);
        }
        if (mode == 3u) {
            (void)GP100_DisplayTransferRgb565Blocking(s_framebuffer.transfer_pixels, 256u);
        }
    }
}
