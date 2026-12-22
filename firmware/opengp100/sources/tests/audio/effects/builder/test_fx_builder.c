#include "audio/effects/builder/fx_builder.h"
#include "audio/effects/builder/fx_recipes.h"

#include <math.h>
#include <stdio.h>
#include <string.h>

#define FRAMES 44100u
#define NO GP100_FXB_NO_BUFFER

static gp100_fx_builder_t builder;
static gp100_fxb_recipe_t HT;
static float audio[FRAMES * 2u];
static float input[FRAMES * 2u];
static int failures;

#define CHECK(condition, ...) do { if (!(condition)) { fprintf(stderr, __VA_ARGS__); fputc('\n', stderr); ++failures; } } while (0)

static void sine(float *out, float hz, float amplitude)
{
    for (size_t f = 0u; f < FRAMES; ++f) {
        const float x = amplitude * sinf(6.2831853f * hz * (float)f / 44100.0f);
        out[2u * f] = x;
        out[2u * f + 1u] = x;
    }
}

static float rms(const float *x, size_t from, size_t to)
{
    double sum = 0.0;
    for (size_t f = from; f < to; ++f) sum += (double)x[2u * f] * x[2u * f];
    return (float)sqrt(sum / (double)(to - from));
}

/* Run the whole buffer in calls of `step` frames. */
static void run(const float *controls, size_t step)
{
    for (size_t start = 0u; start < FRAMES; start += step) {
        const size_t n = FRAMES - start < step ? FRAMES - start : step;
        CHECK(gp100_fx_builder_process(&builder, controls, audio + 2u * start, n, true), "process failed");
    }
}

/* Envelope of one band, in 10 ms windows. */
static void envelope(const float *x, float *env, size_t windows)
{
    for (size_t w = 0u; w < windows; ++w) env[w] = rms(x, 441u * w, 441u * (w + 1u));
}

static float correlation(const float *a, const float *b, size_t n)
{
    double ma = 0.0, mb = 0.0, ab = 0.0, aa = 0.0, bb = 0.0;
    for (size_t i = 0u; i < n; ++i) { ma += a[i]; mb += b[i]; }
    ma /= (double)n; mb /= (double)n;
    for (size_t i = 0u; i < n; ++i) {
        ab += (a[i] - ma) * (b[i] - mb);
        aa += (a[i] - ma) * (a[i] - ma);
        bb += (b[i] - mb) * (b[i] - mb);
    }
    return (float)(ab / sqrt(aa * bb));
}

static void test_depth_zero_is_flat(void)
{
    /* Depth 0: lows + highs sum back to the input level (Linkwitz-Riley), at every Tone setting. */
    static const float tones[3] = {0.0f, 50.0f, 99.0f};
    static const float freqs[4] = {80.0f, 440.0f, 1500.0f, 6000.0f};
    for (size_t t = 0u; t < 3u; ++t) {
        for (size_t i = 0u; i < 4u; ++i) {
            const float controls[4] = {4.0f, 0.0f, tones[t], 49.5f};   /* Level 49.5 = gain 1 */
            sine(audio, freqs[i], 0.3f);
            CHECK(gp100_fx_builder_reset(&builder, &HT, controls, NULL, 0u), "reset failed");
            run(controls, 64u);
            {
                const float db = 20.0f * log10f(rms(audio, 22050u, FRAMES) / (0.3f / sqrtf(2.0f)));
                CHECK(fabsf(db) < 0.05f, "depth 0, tone %.0f, %.0f Hz: %.3f dB", tones[t], freqs[i], db);
            }
        }
    }
}

static void test_bands_pulse_in_opposite_phase(void)
{
    /* Full depth, Tone 800 Hz-ish: a 100 Hz tone and a 6 kHz tone pulse against each other. */
    static float low_out[FRAMES * 2u], env_low[100], env_high[100];
    const float controls[4] = {4.0f, 99.0f, 50.0f, 49.5f};
    float swing;

    sine(audio, 100.0f, 0.3f);
    gp100_fx_builder_reset(&builder, &HT, controls, NULL, 0u);
    run(controls, 64u);
    memcpy(low_out, audio, sizeof(audio));
    sine(audio, 6000.0f, 0.3f);
    gp100_fx_builder_reset(&builder, &HT, controls, NULL, 0u);
    run(controls, 64u);
    envelope(low_out, env_low, 100u);
    envelope(audio, env_high, 100u);
    CHECK(correlation(env_low, env_high, 100u) < -0.9f, "bands not opposite: %.3f",
          correlation(env_low, env_high, 100u));
    swing = 0.0f;
    for (size_t w = 0u; w < 100u; ++w) swing = fmaxf(swing, env_low[w]);
    CHECK(swing > 0.15f, "low band peak too small: %.3f", swing);
    swing = 1.0f;
    for (size_t w = 0u; w < 100u; ++w) swing = fminf(swing, env_low[w]);
    CHECK(swing < 0.03f, "low band does not dip at full depth: %.3f", swing);
}

static void test_call_size_does_not_matter(void)
{
    static float reference[FRAMES * 2u];
    const float controls[4] = {7.0f, 80.0f, 30.0f, 60.0f};

    sine(input, 220.0f, 0.4f);
    memcpy(audio, input, sizeof(audio));
    gp100_fx_builder_reset(&builder, &HT, controls, NULL, 0u);
    run(controls, 64u);
    memcpy(reference, audio, sizeof(audio));
    memcpy(audio, input, sizeof(audio));
    gp100_fx_builder_reset(&builder, &HT, controls, NULL, 0u);
    run(controls, 37u);
    CHECK(memcmp(reference, audio, sizeof(audio)) == 0, "37-frame calls differ from 64-frame calls");
    memcpy(audio, input, sizeof(audio));
    gp100_fx_builder_reset(&builder, &HT, controls, NULL, 0u);
    run(controls, 1000u);
    CHECK(memcmp(reference, audio, sizeof(audio)) == 0, "1000-frame calls differ from 64-frame calls");
}

static void test_off_and_bad_controls(void)
{
    const float controls[4] = {4.0f, 99.0f, 50.0f, 50.0f};
    const float bad[4] = {NAN, INFINITY, -500.0f, 1e9f};

    sine(input, 440.0f, 0.3f);
    memcpy(audio, input, sizeof(audio));
    gp100_fx_builder_reset(&builder, &HT, controls, NULL, 0u);
    CHECK(gp100_fx_builder_process(&builder, controls, audio, FRAMES, false), "off failed");
    CHECK(memcmp(audio, input, sizeof(audio)) == 0, "off changed the audio");

    CHECK(gp100_fx_builder_process(&builder, bad, audio, FRAMES, true), "bad controls failed");
    for (size_t i = 0u; i < FRAMES * 2u; ++i) {
        if (!isfinite(audio[i]) || fabsf(audio[i]) > 1.5f) {
            CHECK(0, "bad controls gave %g at %zu", audio[i], i);
            break;
        }
    }
    CHECK(!gp100_fx_builder_process(NULL, controls, audio, 64u, true), "NULL builder accepted");
}

static gp100_fxb_recipe_t base(void)
{
    return HT;
}

static void test_invalid_recipes_are_refused(void)
{
    gp100_fxb_recipe_t r;

    r = base();
    CHECK(gp100_fxb_recipe_valid(&r), "harm trem not valid");
    CHECK(!gp100_fxb_recipe_valid(NULL), "NULL valid");
    r = base(); r.block_count = 0u;
    CHECK(!gp100_fxb_recipe_valid(&r), "empty recipe valid");
    r = base(); r.block_count = GP100_FXB_MAX_BLOCKS + 1u;
    CHECK(!gp100_fxb_recipe_valid(&r), "too many blocks valid");
    r = base(); r.block[2].type = GP100_FXB_TYPE_COUNT;
    CHECK(!gp100_fxb_recipe_valid(&r), "unknown block type valid");
    r = base(); r.block[0].type = GP100_FXB_NONE;
    CHECK(!gp100_fxb_recipe_valid(&r), "NONE block valid");
    r = base(); r.block[2].in[0] = 5u;   /* buffer 5 is never written */
    CHECK(!gp100_fxb_recipe_valid(&r), "read of unwritten buffer valid");
    r = base(); r.block[2].in[0] = 3u;   /* control buffer into an audio input */
    CHECK(!gp100_fxb_recipe_valid(&r), "control into audio input valid");
    r = base(); r.block[2].in[1] = 1u;   /* audio buffer into a control input */
    CHECK(!gp100_fxb_recipe_valid(&r), "audio into control input valid");
    r = base(); r.block[1].out[0] = 0u;  /* LFO (control) over the audio buffer */
    CHECK(!gp100_fxb_recipe_valid(&r), "control written to audio buffer valid");
    r = base(); r.block[0].out[1] = GP100_FXB_MAX_BUFFERS;
    CHECK(!gp100_fxb_recipe_valid(&r), "buffer out of range valid");
    r = base(); r.block[0].out[1] = 1u;  /* both split outputs into one buffer */
    CHECK(!gp100_fxb_recipe_valid(&r), "same buffer twice valid");
    r = base(); r.block[2].in[0] = NO;
    CHECK(!gp100_fxb_recipe_valid(&r), "missing required input valid");
    r = base(); r.block[4].out[0] = NO;
    CHECK(!gp100_fxb_recipe_valid(&r), "missing required output valid");
    r = base(); r.block[1].in[0] = 0u;   /* LFO has no inputs */
    CHECK(!gp100_fxb_recipe_valid(&r), "wired unused input valid");
    r = base(); r.block[3].param[0] = NAN;
    CHECK(!gp100_fxb_recipe_valid(&r), "NaN parameter valid");
    r = base(); r.map[0].control = 4u;
    CHECK(!gp100_fxb_recipe_valid(&r), "map to missing control valid");
    r = base(); r.map[0].block = 5u;
    CHECK(!gp100_fxb_recipe_valid(&r), "map to missing block valid");
    r = base(); r.map[0].param = GP100_FXB_BLOCK_PARAMS;
    CHECK(!gp100_fxb_recipe_valid(&r), "map to missing parameter valid");
    r = base(); r.map[2].min = 0.0f;     /* exponential (Tone) needs min > 0 */
    CHECK(!gp100_fxb_recipe_valid(&r), "exponential from 0 valid");
    r = base(); r.map[1].curve = 7u;
    CHECK(!gp100_fxb_recipe_valid(&r), "unknown curve valid");
    r = base(); r.map[0].min = 0.0f;     /* DIRECT ignores min and max */
    CHECK(gp100_fxb_recipe_valid(&r), "direct map with min 0 refused");
    r = base(); r.map[1].max = INFINITY;
    CHECK(!gp100_fxb_recipe_valid(&r), "infinite map range valid");
    r = base(); r.control_count = GP100_FXB_MAX_CONTROLS + 1u;
    CHECK(!gp100_fxb_recipe_valid(&r), "too many controls valid");
    r = base();
    CHECK(!gp100_fx_builder_reset(&builder, NULL, NULL, NULL, 0u), "reset with NULL recipe accepted");
}

int main(void)
{
    CHECK(gp100_fxb_parse(GP100_FXB_BLOB_HARM_TREM, GP100_FXB_BLOB_HARM_TREM_SIZE, &HT) == GP100_FXB_OK, "harm trem blob");
    test_depth_zero_is_flat();
    test_bands_pulse_in_opposite_phase();
    test_call_size_does_not_matter();
    test_off_and_bad_controls();
    test_invalid_recipes_are_refused();
    if (failures != 0) {
        fprintf(stderr, "%d failure(s)\n", failures);
        return 1;
    }
    puts("fx_builder: ok");
    return 0;
}
