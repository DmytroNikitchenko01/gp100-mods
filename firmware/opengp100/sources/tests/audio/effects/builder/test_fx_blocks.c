#include "audio/effects/builder/fx_builder.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define NO GP100_FXB_NO_BUFFER
#define N 44100u

static int failures;
#define CHECK(condition, ...) do { if (!(condition)) { fprintf(stderr, __VA_ARGS__); fputc('\n', stderr); ++failures; } } while (0)

static gp100_fx_builder_t builder;
static float audio[N * 2u];
static float scratch[N * 2u];

static gp100_fxb_recipe_t recipe_of(const gp100_fxb_block_t *blocks, unsigned count)
{
    gp100_fxb_recipe_t r;
    memset(&r, 0, sizeof(r));
    r.block_count = (uint8_t)count;
    memcpy(r.block, blocks, count * sizeof(blocks[0]));
    return r;
}

static gp100_fxb_block_t blk(uint8_t type, uint8_t in0, uint8_t in1, uint8_t out0, uint8_t out1)
{
    gp100_fxb_block_t b;
    memset(&b, 0, sizeof(b));
    b.type = type; b.in[0] = in0; b.in[1] = in1; b.out[0] = out0; b.out[1] = out1;
    for (size_t p = 0u; p < GP100_FXB_BLOCK_PARAMS; ++p) b.param[p] = GP100_FXB_BLOCK_INFO[type].param[p].def;
    return b;
}

static void sine(float *out, float hz, float amp, size_t n)
{
    for (size_t f = 0u; f < n; ++f) out[2u * f] = out[2u * f + 1u] = amp * sinf(6.2831853f * hz * (float)f / 44100.0f);
}

static float rms_tail(const float *x, size_t n)
{
    double sum = 0.0;
    for (size_t f = n / 2u; f < n; ++f) sum += (double)x[2u * f] * x[2u * f];
    return (float)sqrt(sum / (double)(n - n / 2u));
}

static float gain_db(const gp100_fxb_recipe_t *r, float hz)
{
    sine(audio, hz, 0.1f, N);
    CHECK(gp100_fx_builder_reset(&builder, r, NULL, NULL, 0u), "reset");
    gp100_fx_builder_process(&builder, NULL, audio, N, true);
    return 20.0f * log10f(rms_tail(audio, N) / (0.1f / sqrtf(2.0f)));
}

static void test_filter(void)
{
    gp100_fxb_block_t b = blk(GP100_FXB_FILTER, 0u, NO, 0u, NO);
    gp100_fxb_recipe_t r;
    float g;

    b.param[1] = 1000.0f; b.param[2] = 0.70710678f;   /* LP 1 kHz Butterworth */
    r = recipe_of(&b, 1u);
    g = gain_db(&r, 100.0f); CHECK(fabsf(g) < 0.1f, "LP 100 Hz %.2f dB", g);
    g = gain_db(&r, 1000.0f); CHECK(fabsf(g + 3.0f) < 0.3f, "LP at cutoff %.2f dB", g);
    g = gain_db(&r, 8000.0f); CHECK(g < -32.0f, "LP 8 kHz %.2f dB", g);
    b.param[0] = 1.0f; r = recipe_of(&b, 1u);   /* HP */
    g = gain_db(&r, 8000.0f); CHECK(fabsf(g) < 0.1f, "HP 8 kHz %.2f dB", g);
    g = gain_db(&r, 100.0f); CHECK(g < -18.0f, "HP 100 Hz %.2f dB", g);
    b.param[0] = 2.0f; b.param[2] = 4.0f; r = recipe_of(&b, 1u);   /* BP Q 4 */
    g = gain_db(&r, 1000.0f); CHECK(fabsf(g) < 0.1f, "BP centre %.2f dB", g);
    g = gain_db(&r, 250.0f); CHECK(g < -10.0f, "BP off centre %.2f dB", g);
    b.param[0] = 3.0f; b.param[2] = 1.0f; b.param[3] = 12.0f; r = recipe_of(&b, 1u);   /* peak +12 */
    g = gain_db(&r, 1000.0f); CHECK(fabsf(g - 12.0f) < 0.3f, "peak +12 dB at centre %.2f dB", g);
    g = gain_db(&r, 60.0f); CHECK(fabsf(g) < 0.5f, "peak far away %.2f dB", g);
    b.param[3] = -12.0f; r = recipe_of(&b, 1u);
    g = gain_db(&r, 1000.0f); CHECK(fabsf(g + 12.0f) < 0.3f, "peak -12 dB at centre %.2f dB", g);

    {   /* modulated: LFO (almost constant 0.5 control) moves LP 1 kHz by mod octaves: mod 2 -> 1 octave... 2^(2*0.5) = 2 kHz */
        gp100_fxb_block_t two[2];
        two[0] = blk(GP100_FXB_LFO, NO, NO, 1u, NO); two[0].param[0] = 0.05f; two[0].param[1] = 1.0f;
        two[1] = blk(GP100_FXB_FILTER, 0u, 1u, 0u, NO);
        two[1].param[1] = 1000.0f; two[1].param[2] = 0.70710678f; two[1].param[4] = 2.0f;
        r = recipe_of(two, 2u);
        g = gain_db(&r, 2000.0f);
        CHECK(g > -3.5f && g < -0.5f, "modulated LP: about -2 dB at 2 kHz expected (cutoff drifts up slowly), %.2f", g);
        two[1].param[4] = 0.0f; r = recipe_of(two, 2u);
        g = gain_db(&r, 2000.0f); CHECK(g < -9.0f, "unmodulated LP at 2 kHz %.2f", g);
    }
}

static void test_env(void)
{
    gp100_fxb_block_t two[2];
    gp100_fxb_recipe_t r;
    float level[4];

    two[0] = blk(GP100_FXB_ENV, 0u, NO, 1u, NO); two[0].param[0] = 5.0f; two[0].param[1] = 100.0f; two[0].param[2] = 2.0f;
    /* use the control to gate the audio: VCA out = in * (1 - control) */
    two[1] = blk(GP100_FXB_VCA, 0u, 1u, 0u, NO);
    r = recipe_of(two, 2u);
    for (size_t f = 0u; f < N; ++f) audio[2u * f] = audio[2u * f + 1u] = 0.25f;   /* steady DC: env -> 0.25 * 2 = 0.5 */
    CHECK(gp100_fx_builder_reset(&builder, &r, NULL, NULL, 0u), "reset");
    gp100_fx_builder_process(&builder, NULL, audio, N, true);
    level[0] = 1.0f - audio[2u * 2000u] / 0.25f;   /* env at 45 ms */
    CHECK(fabsf(level[0] - 0.5f) < 0.02f, "env follows to %.3f (0.5 expected)", level[0]);
    level[1] = 1.0f - audio[2u * 100u] / 0.25f;    /* early: rising */
    CHECK(level[1] > 0.0f && level[1] < 0.45f, "env attack too fast/slow: %.3f at 2 ms", level[1]);
    /* release: signal stops, control must fall (and never go out of 0..1) */
    two[0].param[2] = 32.0f; r = recipe_of(two, 2u);
    for (size_t f = 0u; f < N; ++f) audio[2u * f] = audio[2u * f + 1u] = f < 4000u ? 0.9f : 0.0f;
    gp100_fx_builder_reset(&builder, &r, NULL, NULL, 0u);
    gp100_fx_builder_process(&builder, NULL, audio, N, true);
    level[2] = 1.0f - audio[2u * 3999u] / 0.9f;
    CHECK(level[2] > 0.99f && level[2] <= 1.0f, "env must clamp at 1: %.4f", level[2]);
    memset(scratch, 0, sizeof(scratch));
    for (size_t f = 0u; f < N; ++f) scratch[2u * f] = scratch[2u * f + 1u] = f < 4000u ? 0.01f : 0.0f;
    /* control after the stop: measure via VCA of a constant 1.0 signal in a second pass */
    two[0].param[2] = 1.0f; r = recipe_of(two, 2u);
    for (size_t f = 0u; f < N; ++f) audio[2u * f] = audio[2u * f + 1u] = 0.0f;
    gp100_fx_builder_reset(&builder, &r, NULL, NULL, 0u);
    gp100_fx_builder_process(&builder, NULL, audio, N, true);
    CHECK(fabsf(audio[0]) == 0.0f, "silence stays silent");
}

static float env_after_burst(float release_ms, size_t gap)
{
    /* burst of 0.8 for 4000 frames, then silence; return the control `gap` frames after the burst (via ENV -> VCA of a constant) */
    gp100_fxb_block_t b[3];
    gp100_fxb_recipe_t r;
    static float x[N * 2u];
    b[0] = blk(GP100_FXB_ENV, 0u, NO, 1u, NO); b[0].param[0] = 1.0f; b[0].param[1] = release_ms;
    b[1] = blk(GP100_FXB_VCA, 0u, 1u, 0u, NO);
    r = recipe_of(b, 2u);
    for (size_t f = 0u; f < N; ++f) x[2u * f] = x[2u * f + 1u] = f < 4000u ? 0.8f : 0.0f;
    memcpy(audio, x, sizeof(audio));
    gp100_fx_builder_reset(&builder, &r, NULL, NULL, 0u);
    gp100_fx_builder_process(&builder, NULL, audio, N, true);
    /* audio after the burst is in*(1-c) = 0, so measure with a second constant path: rerun with DC after the burst */
    for (size_t f = 4000u; f < N; ++f) x[2u * f] = x[2u * f + 1u] = 1e-4f;
    memcpy(audio, x, sizeof(audio));
    gp100_fx_builder_reset(&builder, &r, NULL, NULL, 0u);
    gp100_fx_builder_process(&builder, NULL, audio, N, true);
    return 1.0f - audio[2u * (4000u + gap)] / 1e-4f;
}

static void test_env_release(void)
{
    /* release 100 ms: after 100 ms (4410 frames) the level is about 1/e of ~0.8 */
    const float c = env_after_burst(100.0f, 4410u);
    CHECK(fabsf(c - 0.8f * 0.3679f) < 0.03f, "env release 100 ms: %.3f (0.294 expected)", c);
}

static void test_delay(void)
{
    gp100_fxb_block_t b = blk(GP100_FXB_DELAY, 0u, NO, 0u, NO);
    gp100_fxb_recipe_t r;
    static float mem[GP100_FXB_RING_MAX_FRAMES * 2u];

    b.param[0] = 100.0f; b.param[1] = 0.5f;   /* 100 ms = 4410 frames, feedback 0.5 */
    r = recipe_of(&b, 1u);
    CHECK(gp100_fxb_recipe_memory(&r) == 65536u, "delay memory %zu (100 ms -> 8192 frames)", gp100_fxb_recipe_memory(&r));
    CHECK(!gp100_fx_builder_reset(&builder, &r, NULL, NULL, 0u), "delay without memory accepted");
    CHECK(!gp100_fx_builder_reset(&builder, &r, NULL, mem, 65536u - 4u), "delay with too little memory accepted");
    memset(mem, 0xff, sizeof(mem));   /* garbage (NaN): only the written part may be heard */
    memset(audio, 0, sizeof(audio));
    audio[0] = audio[1] = 1.0f;
    CHECK(gp100_fx_builder_reset(&builder, &r, NULL, mem, sizeof(mem)), "reset");
    gp100_fx_builder_process(&builder, NULL, audio, 20000u, true);
    CHECK(audio[0] == 0.0f && audio[2u * 4409u] == 0.0f, "wet signal before the delay time");
    CHECK(fabsf(audio[2u * 4410u] - 1.0f) < 1e-5f, "first echo %.5f", audio[2u * 4410u]);
    CHECK(fabsf(audio[2u * 8820u] - 0.5f) < 1e-5f, "second echo (feedback 0.5) %.5f", audio[2u * 8820u]);
    CHECK(fabsf(audio[2u * 13230u] - 0.25f) < 1e-5f, "third echo %.5f", audio[2u * 13230u]);
    CHECK(fabsf(audio[2u * 4411u]) < 1e-5f, "echo is one frame wide");
    /* fractional time interpolates; damp 1 smears the feedback */
    b.param[0] = 100.0f + 0.5f / 44.1f; b.param[1] = 0.0f; r = recipe_of(&b, 1u);
    memset(audio, 0, sizeof(audio)); audio[0] = audio[1] = 1.0f;
    gp100_fx_builder_reset(&builder, &r, NULL, mem, sizeof(mem));
    gp100_fx_builder_process(&builder, NULL, audio, 6000u, true);
    CHECK(fabsf(audio[2u * 4410u] - 0.5f) < 0.01f && fabsf(audio[2u * 4411u] - 0.5f) < 0.01f, "fractional delay %.3f %.3f",
          audio[2u * 4410u], audio[2u * 4411u]);
    /* level */
    b.param[0] = 100.0f; b.param[3] = 0.5f; r = recipe_of(&b, 1u);
    memset(audio, 0, sizeof(audio)); audio[0] = audio[1] = 1.0f;
    gp100_fx_builder_reset(&builder, &r, NULL, mem, sizeof(mem));
    gp100_fx_builder_process(&builder, NULL, audio, 6000u, true);
    CHECK(fabsf(audio[2u * 4410u] - 0.5f) < 1e-5f, "level 0.5: %.4f", audio[2u * 4410u]);
    /* damp: a feedback echo is lower in level and smeared */
    b.param[3] = 1.0f; b.param[1] = 0.8f; b.param[4] = 1.0f; r = recipe_of(&b, 1u);
    memset(audio, 0, sizeof(audio)); audio[0] = audio[1] = 1.0f;
    gp100_fx_builder_reset(&builder, &r, NULL, mem, sizeof(mem));
    gp100_fx_builder_process(&builder, NULL, audio, 12000u, true);
    CHECK(audio[2u * 8820u] < 0.2f && audio[2u * 8820u] > 0.0f, "damped second echo %.4f", audio[2u * 8820u]);
    /* long run stays finite and bounded with max feedback */
    b.param[0] = 370.0f; b.param[1] = 0.95f; b.param[4] = 0.0f; r = recipe_of(&b, 1u);
    sine(audio, 300.0f, 0.5f, N);
    gp100_fx_builder_reset(&builder, &r, NULL, mem, sizeof(mem));
    for (int k = 0; k < 10; ++k) {
        sine(audio, 300.0f, 0.5f, N);
        gp100_fx_builder_process(&builder, NULL, audio, N, true);
    }
    for (size_t i = 0u; i < N * 2u; ++i) if (!isfinite(audio[i]) || fabsf(audio[i]) > 40.0f) { CHECK(0, "unbounded delay"); break; }
}

static void test_delay_modulated(void)
{
    gp100_fxb_block_t b[2];
    gp100_fxb_recipe_t r;
    static float mem[GP100_FXB_RING_MAX_FRAMES * 2u];

    b[0] = blk(GP100_FXB_LFO, NO, NO, 1u, NO); b[0].param[0] = 0.05f; b[0].param[1] = 1.0f;   /* control ~ 0.5 */
    b[1] = blk(GP100_FXB_DELAY, 0u, 1u, 0u, NO); b[1].param[0] = 10.0f; b[1].param[2] = 10.0f;   /* 10 ms + 10 ms * 0.5 = 15 ms */
    r = recipe_of(b, 2u);
    memset(audio, 0, sizeof(audio)); audio[0] = audio[1] = 1.0f;
    gp100_fx_builder_reset(&builder, &r, NULL, mem, sizeof(mem));
    gp100_fx_builder_process(&builder, NULL, audio, 2000u, true);
    {
        size_t peak = 0u;
        for (size_t f = 1u; f < 2000u; ++f) if (audio[2u * f] > audio[2u * peak]) peak = f;
        CHECK(peak > 655u && peak < 668u, "modulated delay peak at %zu (about 661 expected)", peak);
    }
}

static void test_shaper(void)
{
    gp100_fxb_block_t b = blk(GP100_FXB_SHAPER, 0u, NO, 0u, NO);
    gp100_fxb_recipe_t r;
    float peak;

    r = recipe_of(&b, 1u);   /* soft, drive 0 */
    sine(audio, 440.0f, 0.05f, N);
    gp100_fx_builder_reset(&builder, &r, NULL, NULL, 0u);
    gp100_fx_builder_process(&builder, NULL, audio, N, true);
    CHECK(fabsf(rms_tail(audio, N) / (0.05f / sqrtf(2.0f)) - 1.0f) < 0.01f, "soft clip small signal not unity");
    b.param[1] = 36.0f; r = recipe_of(&b, 1u);
    sine(audio, 440.0f, 0.5f, N);
    gp100_fx_builder_reset(&builder, &r, NULL, NULL, 0u);
    gp100_fx_builder_process(&builder, NULL, audio, N, true);
    peak = 0.0f; for (size_t i = 0u; i < N * 2u; ++i) peak = fmaxf(peak, fabsf(audio[i]));
    CHECK(peak < 1.000001f && peak > 0.99f, "soft clip peak %.4f", peak);
    b.param[0] = 1.0f; b.param[1] = 6.0f; b.param[2] = 0.5f; r = recipe_of(&b, 1u);   /* hard, +6 dB, level 0.5 */
    sine(audio, 440.0f, 0.9f, N);
    gp100_fx_builder_reset(&builder, &r, NULL, NULL, 0u);
    gp100_fx_builder_process(&builder, NULL, audio, N, true);
    peak = 0.0f; for (size_t i = 0u; i < N * 2u; ++i) peak = fmaxf(peak, fabsf(audio[i]));
    CHECK(fabsf(peak - 0.5f) < 1e-4f, "hard clip peak %.4f (0.5 expected)", peak);
    b.param[0] = 2.0f; b.param[1] = 12.0f; b.param[2] = 1.0f; r = recipe_of(&b, 1u);   /* asym: no DC left, even harmonics */
    sine(audio, 220.0f, 0.5f, N);
    gp100_fx_builder_reset(&builder, &r, NULL, NULL, 0u);
    gp100_fx_builder_process(&builder, NULL, audio, N, true);
    {
        double mean = 0.0, pos = 0.0, neg = 0.0;
        for (size_t f = N / 2u; f < N; ++f) { mean += audio[2u * f]; pos = fmax(pos, audio[2u * f]); neg = fmin(neg, audio[2u * f]); }
        mean /= (double)(N / 2u);
        CHECK(fabs(mean) < 0.01, "asym DC %.4f", mean);
        CHECK(fabs(pos + neg) > 0.05, "asym curve is symmetric (+%.3f %.3f)", pos, neg);
    }
}

static void test_pan(void)
{
    gp100_fxb_block_t b = blk(GP100_FXB_PAN, 0u, NO, 0u, NO);
    gp100_fxb_recipe_t r;
    static const float pans[5] = {-1.0f, -0.5f, 0.0f, 0.5f, 1.0f};
    static const float left[5] = {1.0f, 1.0f, 1.0f, 0.5411961f, 0.0f};   /* sqrt2 cos(angle) capped at 1 */

    for (size_t i = 0u; i < 5u; ++i) {
        b.param[0] = pans[i]; r = recipe_of(&b, 1u);
        for (size_t f = 0u; f < 256u; ++f) audio[2u * f] = audio[2u * f + 1u] = 1.0f;
        gp100_fx_builder_reset(&builder, &r, NULL, NULL, 0u);
        gp100_fx_builder_process(&builder, NULL, audio, 256u, true);
        CHECK(fabsf(audio[2u * 255u] - left[i]) < 1e-4f, "pan %.1f left %.4f (%.4f)", pans[i], audio[2u * 255u], left[i]);
        CHECK(fabsf(audio[2u * 255u + 1u] - left[4u - i]) < 1e-4f, "pan %.1f right %.4f (%.4f)", pans[i], audio[2u * 255u + 1u], left[4u - i]);
    }
    {   /* modulated: control 0.5 -> no change; mod 1 at control ~0.5 */
        gp100_fxb_block_t two[2];
        two[0] = blk(GP100_FXB_LFO, NO, NO, 1u, NO); two[0].param[0] = 0.05f; two[0].param[1] = 1.0f;
        two[1] = blk(GP100_FXB_PAN, 0u, 1u, 0u, NO); two[1].param[1] = 2.0f;
        r = recipe_of(two, 2u);
        for (size_t f = 0u; f < 256u; ++f) audio[2u * f] = audio[2u * f + 1u] = 1.0f;
        gp100_fx_builder_reset(&builder, &r, NULL, NULL, 0u);
        gp100_fx_builder_process(&builder, NULL, audio, 256u, true);
        CHECK(fabsf(audio[2u * 255u] - 1.0f) < 0.01f && fabsf(audio[2u * 255u + 1u] - 1.0f) < 0.01f, "pan mod at centre");
    }
}

static void test_cost_and_memory(void)
{
    gp100_fxb_block_t b[3] = {blk(GP100_FXB_DELAY, 0u, NO, 0u, NO), blk(GP100_FXB_DELAY, 0u, NO, 0u, NO), blk(GP100_FXB_DELAY, 0u, NO, 0u, NO)};
    gp100_fxb_recipe_t r = recipe_of(b, 2u);

    CHECK(gp100_fxb_recipe_valid(&r), "two delays");
    CHECK(gp100_fxb_recipe_memory(&r) == 2u * 65536u, "two delay memory (100 ms = 8192 frames each)");
    CHECK(gp100_fxb_recipe_cost(&r) == 4u, "two delays cost %u (32 tenths = 4)", gp100_fxb_recipe_cost(&r));
    r = recipe_of(b, 3u);
    CHECK(gp100_fxb_recipe_valid(&r), "three delays of 100 ms (192 KB) must fit the budget");
    r = recipe_of(b, 1u);
    r.block[0].type = GP100_FXB_PAN;
    CHECK(gp100_fxb_recipe_cost(&r) == 1u, "cost of one pan %u", gp100_fxb_recipe_cost(&r));
}

int main(void)
{
    test_filter();
    test_env();
    test_env_release();
    test_delay();
    test_delay_modulated();
    test_shaper();
    test_pan();
    test_cost_and_memory();
    if (failures != 0) { fprintf(stderr, "%d failure(s)\n", failures); return 1; }
    puts("fx_blocks: ok");
    return 0;
}
