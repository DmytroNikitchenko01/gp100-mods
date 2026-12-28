#define TEST_CAPTURE_SCALE 0.15f
#include "test_capture.h"
#include "audio/effects/nam/nam.h"

#include "audio/effects/effect_catalog.h"
#include "audio/effects/effect_processor.h"
#include "audio/effects/extra/extra_effects.h"
#include "storage/patch_chain.h"
#include "ui/screens/effect_picker.h"

#ifdef NDEBUG
#undef NDEBUG
#endif
#include <assert.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>

#define FRAMES 256u
#define WARM_SAMPLES 8192u      /* more than the network looks back */

static gp100_nam_t *new_nam(const float controls[GP100_NAM_CONTROL_COUNT])
{
    gp100_nam_t *nam = malloc(sizeof(*nam));
    assert(nam != NULL);
    gp100_nam_chain_reset();   /* as a chain rebuild does: frees the one network */
    assert(gp100_nam_reset(nam, controls));
    return nam;
}

static void guitar(float *stereo, size_t frames, size_t first_frame)
{
    for (size_t i = 0; i < frames; ++i) {
        const float t = (float)(first_frame + i) / 44100.0f;
        const float v = 0.12f * sinf(6.2831853f * 196.0f * t) + 0.05f * sinf(6.2831853f * 587.0f * t);
        stereo[2u * i] = v;
        stereo[2u * i + 1u] = -v;   /* the right channel is ignored */
    }
}

/* Fills the network's memory, on the same guitar signal every time. */
static void warm(gp100_nam_t *nam, const float controls[GP100_NAM_CONTROL_COUNT])
{
    float block[2u * 64u];
    for (size_t first = 0u; first < WARM_SAMPLES; first += 64u) {
        guitar(block, 64u, first);
        gp100_nam_process(nam, controls, block, 64u, true);
    }
}

static void test_capture_files(void)
{
    size_t size = 0u;
    const uint8_t *blob = test_capture(&size);
    const float *weights = NULL;
    char name[25];
    assert(size == A2F_FILE_BYTES && gp100_nam_capture_valid(blob, size));
    assert(a2f_capture_parse(blob, (unsigned)size, &weights, name) == 0 && weights != NULL);
    assert(strcmp(name, "Test capture") == 0);
    /* a flipped bit, a short file and a file of the other kind are refused */
    {
        static uint8_t copy[A2F_FILE_BYTES] __attribute__((aligned(4)));
        memcpy(copy, blob, size);
        copy[100] ^= 1u;
        assert(a2f_capture_parse(copy, (unsigned)size, NULL, NULL) == -2);
        assert(a2f_capture_parse(blob, (unsigned)size - 4u, NULL, NULL) == -1);
        copy[0] = 'R';
        assert(a2f_capture_parse(copy, (unsigned)size, NULL, NULL) == -1 && gp100_nam_capture_crc_field(copy) == 0u);
    }
    /* the slots: Capture 1 is the first one, there is no built-in capture (0 is not a capture) */
    assert(gp100_nam_capture_blob(0u, &size) == NULL && gp100_nam_capture_label(0u) == NULL);
    assert(gp100_nam_capture_blob(1u, &size) == blob);
    assert(strcmp(gp100_nam_capture_label(1u), "Test capture") == 0);
    assert(gp100_nam_capture_blob(2u, &size) == NULL && strcmp(gp100_nam_capture_label(2u), "Empty 2") == 0);
    assert(GP100_NAM_CAPTURE_COUNT == 11u);
}

static void test_process(void)
{
    const float controls[GP100_NAM_CONTROL_COUNT] = {1.0f, 0.0f, 0.0f};
    float in[2u * FRAMES], out[2u * FRAMES], split[2u * FRAMES];
    gp100_nam_t *a = new_nam(controls);
    gp100_nam_t *b;
    double energy = 0.0;

    warm(a, controls);
    guitar(in, FRAMES, 0u);
    memcpy(out, in, sizeof(in));
    gp100_nam_process(a, controls, out, FRAMES, true);
    for (size_t i = 0u; i < FRAMES; ++i) {
        assert(isfinite(out[2u * i]));
        assert(out[2u * i] == out[2u * i + 1u]);
        assert(fabsf(out[2u * i]) < 1.5f);
        energy += (double)out[2u * i] * out[2u * i];
    }
    assert(energy > 1e-6);

    /* One call of 256 frames equals four calls of 64. */
    b = new_nam(controls);
    warm(b, controls);
    memcpy(split, in, sizeof(in));
    for (size_t first = 0u; first < FRAMES; first += 64u) {
        gp100_nam_process(b, controls, split + 2u * first, 64u, true);
    }
    assert(memcmp(out, split, sizeof(out)) == 0);

    /* Disabled leaves the audio alone. */
    memcpy(out, in, sizeof(in));
    gp100_nam_process(b, controls, out, FRAMES, false);
    assert(memcmp(out, in, sizeof(in)) == 0);
    free(a);
    free(b);
}

static void test_gain_and_fade(void)
{
    float controls[GP100_NAM_CONTROL_COUNT] = {1.0f, 0.0f, 0.0f};
    float quiet[2u * FRAMES], loud[2u * FRAMES];
    gp100_nam_t *nam = new_nam(controls);

    /* After switching on it plays at once, with a short fade and without a thump: no block of the start is louder than the
     * settled output, and the first ones are not silent. */
    double settled_peak = 0.0, start_peak = 0.0;
    for (size_t first = 0u; first < 8192u; first += 64u) {
        guitar(loud, 64u, first);
        gp100_nam_process(nam, controls, loud, 64u, true);
        for (size_t i = 0u; i < 64u; ++i) {
            const double v = fabs(loud[2u * i]);
            if (first < 1024u) {
                start_peak = v > start_peak ? v : start_peak;
            } else if (first >= 4096u) {
                settled_peak = v > settled_peak ? v : settled_peak;
            }
        }
    }
    assert(settled_peak > 0.0 && start_peak <= 1.2 * settled_peak && start_peak >= 0.5 * settled_peak);
    free(nam);

    /* Output -12 dB is about a quarter of the amplitude of 0 dB once the network has settled. */
    double rms[2];
    for (int pass = 0; pass < 2; ++pass) {
        controls[GP100_NAM_OUTPUT] = pass == 0 ? 0.0f : -12.0f;
        nam = new_nam(controls);
        for (size_t first = 0u; first < 4096u; first += FRAMES) {
            guitar(quiet, FRAMES, first);
            gp100_nam_process(nam, controls, quiet, FRAMES, true);
        }
        rms[pass] = 0.0;
        for (size_t i = 0u; i < FRAMES; ++i) {
            rms[pass] += (double)quiet[2u * i] * quiet[2u * i];
        }
        free(nam);
    }
    assert(rms[0] > 0.0 && fabs(sqrt(rms[1] / rms[0]) - 0.2512) < 0.01);
}

/* The history of silence, computed in one pass, is the one real silence leaves: the same samples from the first one on, whether
 * the network was silent for longer than it looks back or was given that history after it had played something. */
static void test_rest(void)
{
    static nam_a2lite_state_t state[2];
    static nam_a2lite_weights_t weights;
    static nam_a2lite_t engine[2];
    const float *values = NULL;
    size_t size = 0u;
    const uint8_t *blob = test_capture(&size);
    float in[60], out[2][60];

    assert(a2f_capture_parse(blob, (unsigned)size, &values, NULL) == 0);
    assert(nam_a2lite_load_weights(&weights, values, (int)A2F_WEIGHTS) == 0);
    for (unsigned e = 0u; e < 2u; ++e) {
        nam_a2lite_init(&engine[e], &weights, &state[e]);
    }
    for (unsigned block = 0u; block < 400u; ++block) {
        const float *const from[1] = {in};
        float *const to[2][1] = {{out[0]}, {out[1]}};
        for (size_t i = 0u; i < 60u; ++i) {
            in[i] = block < 200u ? 0.0f : 0.3f * sinf((float)(block * 60u + i) * 0.02f);
        }
        if (block < 200u) {
            nam_a2lite_process(&engine[0], from, to[0], 60);
            for (size_t i = 0u; i < 60u; ++i) {
                in[i] = 0.5f * sinf((float)(block * 60u + i) * 0.05f);
            }
            nam_a2lite_process(&engine[1], from, to[1], 60);
            continue;
        }
        if (block == 200u) {
            nam_a2lite_idle(&engine[1]);
        }
        nam_a2lite_process(&engine[0], from, to[0], 60);
        nam_a2lite_process(&engine[1], from, to[1], 60);
        assert(memcmp(out[0], out[1], sizeof(out[0])) == 0);
    }
}

/* Level of the network's answer to a quiet tone, the network alone at `rate`. */
static double network_level(double hz, double rate)
{
    static nam_a2lite_state_t state;
    static nam_a2lite_weights_t weights;
    static nam_a2lite_t engine;
    const float *values = NULL;
    size_t size = 0u;
    const uint8_t *blob = test_capture(&size);
    double re = 0.0, im = 0.0;
    size_t n = 0u;

    assert(a2f_capture_parse(blob, (unsigned)size, &values, NULL) == 0);
    assert(nam_a2lite_load_weights(&weights, values, (int)A2F_WEIGHTS) == 0);
    nam_a2lite_init(&engine, &weights, &state);
    while (n < 48000u) {
        float in[60], out[60];
        const float *const engine_in[1] = {in};
        float *const engine_out[1] = {out};
        for (size_t i = 0u; i < 60u; ++i) {
            in[i] = 0.01f * (float)sin(6.283185307179586 * hz * (double)(n + i) / rate);
        }
        nam_a2lite_process(&engine, engine_in, engine_out, 60);
        for (size_t i = 0u; i < 60u; ++i, ++n) {
            if (n >= 12000u) {
                const double w = 1.0 - cos(6.283185307179586 * (double)(n - 12000u) / 36000.0);
                re += w * out[i] * cos(6.283185307179586 * hz * (double)n / rate);
                im += w * out[i] * sin(6.283185307179586 * hz * (double)n / rate);
            }
        }
    }
    return 10.0 * log10((re * re + im * im) / (36000.0 * 36000.0));
}

/* The block answers a tone like the network alone at 48.11 kHz (nam_rate.h), not like the network at 44.1. Not compared with
 * 48.000: random weights at dilations of up to 239 frames make a comb so fine that 0.23 % is up to 1.6 dB. Seven real captures
 * came within 0.4 dB of 48 kHz in every third of an octave (nam_rate.h); at 44.1 they were up to 7.4 dB off. */
static void test_network_rate(void)
{
    static const double tones[] = {500.0, 1500.0, 2500.0, 4000.0, 6000.0, 9000.0};
    const float controls[GP100_NAM_CONTROL_COUNT] = {1.0f, 0.0f, 0.0f};
    double worst = 0.0, worst_at_44 = 0.0;

    for (size_t t = 0u; t < sizeof(tones) / sizeof(tones[0]); ++t) {
        gp100_nam_t *nam = new_nam(controls);
        double re = 0.0, im = 0.0;
        for (size_t n = 0u; n < 48000u;) {
            float block[2u * 64u];
            for (size_t i = 0u; i < 64u; ++i) {
                block[2u * i] = block[2u * i + 1u] =
                    0.01f * (float)sin(6.283185307179586 * tones[t] * (double)(n + i) / 44100.0);
            }
            gp100_nam_process(nam, controls, block, 64u, true);
            for (size_t i = 0u; i < 64u; ++i, ++n) {
                if (n >= 12000u && n < 48000u) {
                    const double w = 1.0 - cos(6.283185307179586 * (double)(n - 12000u) / 36000.0);
                    re += w * block[2u * i] * cos(6.283185307179586 * tones[t] * (double)n / 44100.0);
                    im += w * block[2u * i] * sin(6.283185307179586 * tones[t] * (double)n / 44100.0);
                }
            }
        }
        const double level = 10.0 * log10((re * re + im * im) / (36000.0 * 36000.0));
        worst = fmax(worst, fabs(level - network_level(tones[t], 44100.0 * 12.0 / 11.0)));
        worst_at_44 = fmax(worst_at_44, fabs(level - network_level(tones[t], 44100.0)));
        free(nam);
    }
    assert(worst < 0.2 && worst_at_44 > 2.0);
}

static void test_invalid_capture_passes_audio(void)
{
    const float controls[GP100_NAM_CONTROL_COUNT] = {5.0f, 0.0f, 0.0f};
    float in[2u * 64u], out[2u * 64u];
    gp100_nam_t *nam = malloc(sizeof(*nam));
    assert(!gp100_nam_reset(nam, controls));
    guitar(in, 64u, 0u);
    memcpy(out, in, sizeof(in));
    gp100_nam_process(nam, controls, out, 64u, true);
    assert(memcmp(out, in, sizeof(in)) == 0);
    free(nam);
}

static void test_catalog_entry(void)
{
    const gp100_effect_family_t family = GP100_EFFECT_PRE_FX;
    const uint16_t model = GP100_PRE_FX_NAM;
    static const char *const names[] = {"Capture", "Input", "Output"};
    static const char *const values[] = {"Test capture", "0dB", "0dB"};
    gp100_effect_group_t group;
    uint16_t index;
    assert(gp100_effect_picker_find((gp100_picker_effect_t){family, model}, &group, &index));
    assert(group == GP100_EFFECT_GROUP_OG100);
    assert(strcmp(gp100_effect_picker_group_name(group), "OG100") == 0);
    assert(gp100_effect_picker_count(GP100_EFFECT_GROUP_OG100) == 10u + GP100_EXTRA_EFFECT_COUNT);
    assert(strcmp(gp100_effect_algorithm_name(family, model), "NAM") == 0);
    assert(gp100_effect_parameter_count(family, model) == GP100_NAM_CONTROL_COUNT);
    for (size_t i = 0; i < GP100_NAM_CONTROL_COUNT; ++i) {
        char text[16];
        gp100_parameter_rule_t rule;
        assert(strcmp(gp100_effect_parameter_name(family, model, i), names[i]) == 0);
        assert(gp100_effect_parameter_rule(family, model, i, NULL, &rule));
        assert(gp100_effect_format_parameter_value(family, model, i, rule.default_value,
                                                    NULL, text, sizeof(text)) > 0);
        assert(strcmp(text, values[i]) == 0);
    }
    assert(gp100_effect_processor_state_size_for(family, model) >= sizeof(gp100_nam_t));
    assert(gp100_effect_processor_state_size_for(family, model) >= gp100_effect_processor_state_size(family));
    assert(gp100_effect_processor_state_size_for(family, 0u) == gp100_effect_processor_state_size(family));
}

static void test_chain_budget(void)
{
    gp100_preset_record_t preset;
    gp100_patch_init(&preset);
    /* One NAM and a cabinet fit; a second NAM is refused (only one network can run). */
    assert(gp100_patch_insert(&preset, 0u, GP100_EFFECT_PRE_FX, GP100_PRE_FX_NAM) == GP100_PATCH_OK);
    assert(gp100_patch_insert(&preset, 1u, GP100_EFFECT_CABINET, 0u) == GP100_PATCH_OK);
#if defined(GP100_NAM_UNLIMITED)
    assert(gp100_patch_insert(&preset, 2u, GP100_EFFECT_PRE_FX, GP100_PRE_FX_NAM) == GP100_PATCH_OK);
    assert(gp100_patch_count(&preset) == 3u && gp100_patch_validate(&preset));
    return;
#else
    assert(gp100_patch_insert(&preset, 2u, GP100_EFFECT_PRE_FX, GP100_PRE_FX_NAM) == GP100_PATCH_CPU_LIMIT);
    assert(gp100_patch_count(&preset) == 2u && gp100_patch_validate(&preset));
#endif
    /* A Comp still fits next to it. */
    assert(gp100_patch_insert(&preset, 0u, GP100_EFFECT_PRE_FX, 0u) == GP100_PATCH_OK);
}

#if defined(GP100_NAM_UNLIMITED)
/* Test build: every block gets its own network and they run side by side. */
static void test_one_network(void)
{
    const float controls[GP100_NAM_CONTROL_COUNT] = {1.0f, 0.0f, 0.0f};
    float in[2u * 64u], a_out[2u * 64u], b_out[2u * 64u];
    gp100_nam_t *a = new_nam(controls);
    gp100_nam_t *b = malloc(sizeof(*b));
    assert(b != NULL && gp100_nam_reset(b, controls) && a->slot != b->slot);
    gp100_nam_t *more[GP100_NAM_CORES - 2u];
    for (unsigned i = 0u; i < GP100_NAM_CORES - 2u; ++i) {
        more[i] = malloc(sizeof(*more[i]));
        assert(more[i] != NULL && gp100_nam_reset(more[i], controls));
    }
    gp100_nam_t *over = malloc(sizeof(*over));
    assert(over != NULL && !gp100_nam_reset(over, controls));   /* all networks taken */
    warm(a, controls);
    warm(b, controls);
    for (size_t first = 0u; first < 512u; first += 64u) {
        guitar(in, 64u, first);
        memcpy(a_out, in, sizeof(in));
        memcpy(b_out, in, sizeof(in));
        gp100_nam_process(a, controls, a_out, 64u, true);
        gp100_nam_process(b, controls, b_out, 64u, true);
        assert(memcmp(a_out, in, sizeof(in)) != 0);
    }
    /* Both networks hold the same capture and saw the same input: the same output. */
    assert(memcmp(a_out, b_out, sizeof(a_out)) == 0);
    free(a);
    free(b);
    for (unsigned i = 0u; i < GP100_NAM_CORES - 2u; ++i) {
        free(more[i]);
    }
    free(over);
}
#else
static void test_one_network(void)
{
    const float controls[GP100_NAM_CONTROL_COUNT] = {1.0f, 0.0f, 0.0f};
    float in[2u * 64u], out[2u * 64u];
    gp100_nam_t *first = new_nam(controls);
    gp100_nam_t *second = malloc(sizeof(*second));

    /* A second NAM block in the same chain does not get the network and passes the audio through. */
    assert(second != NULL && !gp100_nam_reset(second, controls));
    guitar(in, 64u, 0u);
    memcpy(out, in, sizeof(in));
    gp100_nam_process(second, controls, out, 64u, true);
    assert(memcmp(out, in, sizeof(in)) == 0);
    gp100_nam_process(first, controls, out, 64u, true);
    /* The owner may reset again (preset recall without a rebuild). */
    assert(gp100_nam_reset(first, controls));
    /* After a rebuild the other block can have it, and the old owner stops using it. */
    gp100_nam_chain_reset();
    assert(gp100_nam_reset(second, controls));
    memcpy(out, in, sizeof(in));
    gp100_nam_process(first, controls, out, 64u, true);
    assert(memcmp(out, in, sizeof(in)) == 0);
    free(first);
    free(second);
}

#endif

static void settle(void)
{
    /* The first blocks after NAM starts are ignored. */
    for (unsigned i = 0u; i < GP100_NAM_GUARD_GRACE_BLOCKS; ++i) {
        gp100_nam_guard_observe(100u, 1000u);
    }
}

static void test_overload_guard(void)
{
    const float controls[GP100_NAM_CONTROL_COUNT] = {1.0f, 0.0f, 0.0f};
    float in[2u * 64u], out[2u * 64u];
    gp100_nam_t *nam = new_nam(controls);
    gp100_nam_guard_clear();

    /* Overload without NAM running does not blame NAM. */
    settle();
    for (unsigned i = 0u; i < 20u; ++i) {
        gp100_nam_guard_observe(1100u, 1000u);
    }
    assert(!gp100_nam_guard_tripped());
    gp100_nam_guard_observe(100u, 1000u);

    /* NAM running: 95 % busy is fine, however long. */
    guitar(in, 64u, 0u);
    memcpy(out, in, sizeof(in));
    gp100_nam_process(nam, controls, out, 64u, true);
    settle();
    for (unsigned i = 0u; i < 50u; ++i) {
        gp100_nam_process(nam, controls, out, 64u, true);
        gp100_nam_guard_observe(950u, 1000u);
    }
    assert(!gp100_nam_guard_tripped());
    /* A short overload (fewer blocks than the limit) is fine too. */
    for (unsigned i = 0u; i < GP100_NAM_GUARD_HOT_BLOCKS - 1u; ++i) {
        gp100_nam_process(nam, controls, out, 64u, true);
        gp100_nam_guard_observe(1200u, 1000u);
    }
    gp100_nam_process(nam, controls, out, 64u, true);
    gp100_nam_guard_observe(500u, 1000u);
    assert(!gp100_nam_guard_tripped());
    /* Six blocks in a row at 100 % or more with NAM running: tripped, and NAM then passes the audio through. */
    for (unsigned i = 0u; i < GP100_NAM_GUARD_HOT_BLOCKS; ++i) {
        gp100_nam_process(nam, controls, out, 64u, true);
        gp100_nam_guard_observe(1200u, 1000u);
    }
    assert(gp100_nam_guard_tripped() && gp100_nam_guard_trip_percent() == 120u);
    memcpy(out, in, sizeof(in));
    gp100_nam_process(nam, controls, out, 64u, true);
    assert(memcmp(out, in, sizeof(in)) == 0);
    /* Stomping the block off and on again retries. */
    gp100_nam_process(nam, controls, out, 64u, false);
    assert(!gp100_nam_guard_tripped());
    memcpy(out, in, sizeof(in));
    gp100_nam_process(nam, controls, out, 64u, true);
    assert(memcmp(out, in, sizeof(in)) != 0);
    /* Rebuilding the chain clears it too. */
    for (unsigned i = 0u; i < GP100_NAM_GUARD_HOT_BLOCKS; ++i) {
        gp100_nam_process(nam, controls, out, 64u, true);
        gp100_nam_guard_observe(1200u, 1000u);
    }
    settle();
    gp100_nam_guard_clear();
    assert(!gp100_nam_guard_tripped());
    free(nam);
}

/* Another capture in the same slot: one weight bit and the checksum change. Twice gives the original back. */
static void rewrite_capture(uint8_t *file)
{
    file[A2F_HEADER_BYTES + 100u] ^= 1u;
    const uint32_t crc = a2f_crc32(file + 12, A2F_FILE_BYTES - 12u);
    memcpy(file + 8, &crc, 4);
}

static void test_reload_triggers(void)
{
    float controls[GP100_NAM_CONTROL_COUNT] = {1.0f, 0.0f, 0.0f};
    uint8_t *file = (uint8_t *)(uintptr_t)test_capture(NULL);
    gp100_nam_t *nam = new_nam(controls);
    assert(!gp100_nam_needs_reload(nam, controls));
    controls[GP100_NAM_CAPTURE] = 3.0f;
    assert(gp100_nam_needs_reload(nam, controls));      /* a new Capture choice */
    controls[GP100_NAM_CAPTURE] = 1.0f;
    assert(!gp100_nam_needs_reload(nam, controls));
    gp100_nam_captures_changed();                        /* another slot was written: the block keeps playing */
    assert(!gp100_nam_needs_reload(nam, controls));
    rewrite_capture(file);
    gp100_nam_captures_changed();                        /* its own slot was written */
    assert(gp100_nam_needs_reload(nam, controls));
    assert(gp100_nam_reset(nam, controls));
    assert(!gp100_nam_needs_reload(nam, controls));
    rewrite_capture(file);
    file[0] ^= 0xffu;                                    /* its own slot was deleted */
    gp100_nam_captures_changed();
    assert(gp100_nam_needs_reload(nam, controls));
    assert(!gp100_nam_reset(nam, controls));
    file[0] ^= 0xffu;                                    /* and written again: a block without a capture retries */
    gp100_nam_captures_changed();
    assert(gp100_nam_needs_reload(nam, controls));
    assert(gp100_nam_reset(nam, controls));
    assert(!gp100_nam_needs_reload(nam, controls));
    free(nam);
}

/* With the main loop doing the slow part: the audio never loads, a new capture comes in through a fade out, silence and a fade in,
 * and a block switched off is ready again before it is switched on. */
static void test_service(void)
{
    float controls[GP100_NAM_CONTROL_COUNT] = {1.0f, 0.0f, 0.0f};
    uint8_t *file = (uint8_t *)(uintptr_t)test_capture(NULL);
    float block[2u * 64u], start[2u * 64u];
    gp100_nam_t *nam = new_nam(controls);

    gp100_nam_defer_to_service(true);
    guitar(start, 64u, 0u);
    gp100_nam_process(nam, controls, start, 64u, true);
    for (unsigned i = 1u; i < 100u; ++i) {
        guitar(block, 64u, i * 64u);
        gp100_nam_process(nam, controls, block, 64u, true);
        assert(!gp100_nam_service());
    }
    rewrite_capture(file);
    gp100_nam_captures_changed();
    float last = fabsf(block[126]);
    for (unsigned i = 100u; i < 110u; ++i) {
        guitar(block, 64u, i * 64u);
        gp100_nam_process(nam, controls, block, 64u, true);
        for (size_t frame = 0u; frame < 64u; ++frame) {
            assert(i < 102u || block[2u * frame] == 0.0f);      /* two blocks of fade, then silent for as long as it takes */
        }
        assert(gp100_nam_needs_reload(nam, controls));
        last = fabsf(block[126]);
    }
    assert(last == 0.0f && gp100_nam_service() && !gp100_nam_service());
    assert(!gp100_nam_needs_reload(nam, controls));
    guitar(block, 64u, 0u);
    gp100_nam_process(nam, controls, block, 64u, true);
    assert(block[0] == 0.0f && block[126] != 0.0f);

    /* Off: untouched, and got ready in the background. On again: the very samples of the first start. */
    rewrite_capture(file);
    gp100_nam_captures_changed();
    guitar(block, 64u, 0u);
    gp100_nam_process(nam, controls, block, 64u, false);
    assert(block[2] != 0.0f && gp100_nam_service());
    guitar(block, 64u, 0u);
    gp100_nam_process(nam, controls, block, 64u, true);
    assert(memcmp(block, start, sizeof(block)) == 0);
    guitar(block, 64u, 0u);
    gp100_nam_process(nam, controls, block, 64u, false);
    assert(gp100_nam_service() && !gp100_nam_service());
    gp100_nam_process(nam, controls, block, 64u, false);
    assert(!gp100_nam_service());
    guitar(block, 64u, 0u);
    gp100_nam_process(nam, controls, block, 64u, true);
    assert(memcmp(block, start, sizeof(block)) == 0);

    /* Off and on faster than the main loop comes by: silent, not wrong. */
    gp100_nam_process(nam, controls, block, 64u, false);
    guitar(block, 64u, 0u);
    gp100_nam_process(nam, controls, block, 64u, true);
    assert(block[20] == 0.0f && gp100_nam_service());

    /* An empty slot passes the audio, before and after the service. */
    controls[GP100_NAM_CAPTURE] = 2.0f;
    gp100_nam_process(nam, controls, block, 64u, false);
    assert(gp100_nam_service());
    guitar(block, 64u, 0u);
    gp100_nam_process(nam, controls, block, 64u, true);
    guitar(start, 64u, 0u);
    assert(memcmp(block, start, sizeof(block)) == 0);
    gp100_nam_defer_to_service(false);
    gp100_nam_chain_reset();
    free(nam);
}

/* A capture that passed the full check is not read again until a capture write (gp100_nam_captures_changed). */
static void test_capture_check_after_write(void)
{
    const float controls[GP100_NAM_CONTROL_COUNT] = {1.0f, 0.0f, 0.0f};
    uint8_t *file = (uint8_t *)(uintptr_t)test_capture(NULL);
    gp100_nam_t *nam = new_nam(controls);
    file[A2F_HEADER_BYTES + 100u] ^= 1u;                 /* the body changes, the checksum field does not */
    assert(gp100_nam_reset(nam, controls));              /* nothing was written: the checked file is trusted */
    gp100_nam_captures_changed();
    assert(!gp100_nam_reset(nam, controls));             /* after a write the checksum is checked again */
    file[A2F_HEADER_BYTES + 100u] ^= 1u;
    gp100_nam_captures_changed();
    assert(gp100_nam_reset(nam, controls));
    free(nam);
}

int main(void)
{
    gp100_nam_set_user_capture_reader(test_capture_reader);
    test_capture_files();
    test_process();
    test_gain_and_fade();
    test_rest();
    test_service();
    test_network_rate();
    test_invalid_capture_passes_audio();
    test_catalog_entry();
    test_chain_budget();
    test_one_network();
    test_overload_guard();
    test_reload_triggers();
    test_capture_check_after_write();
    return 0;
}
