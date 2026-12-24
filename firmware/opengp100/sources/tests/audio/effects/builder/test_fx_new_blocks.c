/* The blocks added before the first release (types 10..21), tempo sync, delay ring sizing, the memory budget, limits. */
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
static float memory_block[GP100_FXB_RING_MAX_FRAMES * 2u];

static gp100_fxb_block_t blk(uint8_t type, uint8_t in0, uint8_t in1, uint8_t out0, uint8_t out1)
{
    gp100_fxb_block_t b;
    memset(&b, 0, sizeof(b));
    b.type = type; b.in[0] = in0; b.in[1] = in1; b.out[0] = out0; b.out[1] = out1;
    for (size_t p = 0u; p < GP100_FXB_BLOCK_PARAMS; ++p) b.param[p] = GP100_FXB_BLOCK_INFO[type].param[p].def;
    return b;
}

static gp100_fxb_recipe_t recipe_of(const gp100_fxb_block_t *blocks, unsigned count)
{
    gp100_fxb_recipe_t r;
    memset(&r, 0, sizeof(r));
    r.block_count = (uint8_t)count;
    memcpy(r.block, blocks, count * sizeof(blocks[0]));
    return r;
}

static void sine(float *out, float hz, float amp, size_t n)
{
    for (size_t f = 0u; f < n; ++f) out[2u * f] = out[2u * f + 1u] = amp * sinf(6.2831853f * hz * (float)f / 44100.0f);
}

static void fill(float *out, float value, size_t n)
{
    for (size_t f = 0u; f < n; ++f) out[2u * f] = out[2u * f + 1u] = value;
}

static float rms_tail(const float *x, size_t n)
{
    double sum = 0.0;
    for (size_t f = n / 2u; f < n; ++f) sum += (double)x[2u * f] * x[2u * f];
    return (float)sqrt(sum / (double)(n - n / 2u));
}

static void run(const gp100_fxb_recipe_t *r, const float *controls, size_t frames)
{
    CHECK(gp100_fx_builder_reset(&builder, r, controls, memory_block, sizeof(memory_block)), "reset refused");
    gp100_fx_builder_process(&builder, controls, audio, frames, true);
}

static int crossings(const float *x, size_t n)
{
    int c = 0;
    for (size_t f = 1u; f < n; ++f) if ((x[2u * (f - 1u)] < 0.0f) != (x[2u * f] < 0.0f)) ++c;
    return c;
}

/* ---- allpass: unity magnitude, -180 degrees at freq for 2 stages (dry + wet cancels), feedback stays bounded */
static void test_allpass(void)
{
    gp100_fxb_block_t b[2];
    gp100_fxb_recipe_t r;
    float dry[N * 2u];

    b[0] = blk(GP100_FXB_ALLPASS, 0u, NO, 1u, NO);
    b[0].param[0] = 2.0f; b[0].param[1] = 800.0f;
    b[1] = blk(GP100_FXB_MIX, 0u, 1u, 0u, NO);   /* dry + wet */
    r = recipe_of(b, 2u);
    sine(audio, 800.0f, 0.5f, N); memcpy(dry, audio, sizeof(dry));
    run(&r, NULL, N);
    CHECK(rms_tail(audio, N) < 0.5f * 0.7071f * 0.03f, "2 stages at freq must null against the dry signal: %.4f", rms_tail(audio, N));
    b[1].in[1] = NO; b[1].in[0] = 1u; b[1].out[0] = 0u;   /* wet alone: unity gain */
    r = recipe_of(b, 2u);
    for (unsigned stages = 2u; stages <= 12u; stages += 5u) {
        r.block[0].param[0] = (float)stages;
        sine(audio, 1500.0f, 0.5f, N);
        run(&r, NULL, N);
        CHECK(fabsf(rms_tail(audio, N) / (0.5f * 0.70710678f) - 1.0f) < 0.01f, "allpass %u stages is not unity: %.4f", stages,
              rms_tail(audio, N) / (0.5f * 0.70710678f));
    }
    r.block[0].param[3] = 0.9f;   /* feedback at the limit stays finite */
    for (int k = 0; k < 5; ++k) {
        sine(audio, 300.0f, 0.5f, N);
        run(&r, NULL, N);
    }
    for (size_t i = 0u; i < N * 2u; ++i) if (!isfinite(audio[i]) || fabsf(audio[i]) > 60.0f) { CHECK(0, "allpass feedback unbounded"); break; }
    CHECK(gp100_fxb_recipe_cost(&r) == 5u, "allpass 12 stages cost %u (6 + 12 * 3 = 42 tenths -> 5)", gp100_fxb_recipe_cost(&r));
}

/* ---- diffuse: impulse response of a Schroeder allpass, unity magnitude */
static void test_diffuse(void)
{
    gp100_fxb_block_t b = blk(GP100_FXB_DIFFUSE, 0u, NO, 0u, NO);
    gp100_fxb_recipe_t r;
    const size_t length = 441u;   /* 10 ms */

    b.param[0] = 10.0f; b.param[1] = 0.5f;
    r = recipe_of(&b, 1u);
    CHECK(gp100_fxb_recipe_memory(&r) == 512u * 8u, "diffuse 10 ms ring (443 frames -> 512): %zu bytes", gp100_fxb_recipe_memory(&r));
    memset(audio, 0, sizeof(audio)); audio[0] = audio[1] = 1.0f;
    memset(memory_block, 0xff, gp100_fxb_recipe_memory(&r));   /* garbage (NaN) in the ring: only written frames may be heard */
    CHECK(gp100_fx_builder_reset(&builder, &r, NULL, memory_block, sizeof(memory_block)), "reset");
    gp100_fx_builder_process(&builder, NULL, audio, 2000u, true);
    CHECK(fabsf(audio[0] + 0.5f) < 1e-6f, "diffuse first sample %.5f (-g expected)", audio[0]);
    CHECK(fabsf(audio[2u * length] - (1.0f - 0.25f)) < 1e-5f, "diffuse echo %.5f (1 - g^2 expected)", audio[2u * length]);
    sine(audio, 1000.0f, 0.5f, N);
    run(&r, NULL, N);
    CHECK(fabsf(rms_tail(audio, N) / (0.5f * 0.70710678f) - 1.0f) < 0.01f, "diffuse is not unity: %.4f", rms_tail(audio, N) / (0.5f * 0.70710678f));
}

/* ---- osc */
static void test_osc(void)
{
    gp100_fxb_block_t b[2];
    gp100_fxb_recipe_t r;
    float peak;

    b[0] = blk(GP100_FXB_OSC, NO, NO, 0u, NO);
    b[0].param[1] = 441.0f; b[0].param[3] = 0.8f;
    for (int wave = 0; wave < 4; ++wave) {
        b[0].param[0] = (float)wave;
        r = recipe_of(b, 1u);
        run(&r, NULL, N);
        CHECK(abs(crossings(audio, N) - (wave == 3 ? 2 : 2) * 441) <= 2 || wave == 3, "osc wave %d crossings %d (882 expected)", wave, crossings(audio, N));
        peak = 0.0f;
        for (size_t i = 0u; i < N * 2u; ++i) peak = fmaxf(peak, fabsf(audio[i]));
        CHECK(peak > 0.78f && peak < 0.9f, "osc wave %d peak %.3f (level 0.8)", wave, peak);
        CHECK(audio[0] == audio[1], "osc is mono on both sides");
    }
    b[0].param[0] = 3.0f; r = recipe_of(b, 1u);   /* saw: one reset per period, rising */
    run(&r, NULL, N);
    {
        int falls = 0;
        for (size_t f = 1u; f < N; ++f) if (audio[2u * f] < audio[2u * (f - 1u)] - 0.3f && !(audio[2u * (f - 1u)] < audio[2u * (f - 2u)] - 0.3f)) ++falls;
        CHECK(falls >= 440 && falls <= 442, "saw falls %d (441 expected)", falls);
    }
    /* the control input scales the frequency: LFO ~0.5 -> mod 2 octaves = x2 */
    b[0] = blk(GP100_FXB_LFO, NO, NO, 1u, NO); b[0].param[0] = 0.05f; b[0].param[1] = 1.0f;
    b[1] = blk(GP100_FXB_OSC, 1u, NO, 0u, NO); b[1].param[1] = 441.0f; b[1].param[2] = 2.0f; b[1].param[3] = 0.8f;
    r = recipe_of(b, 2u);
    run(&r, NULL, N);
    CHECK(abs(crossings(audio, N) - 1966) <= 40, "osc modulated crossings %d (1966 expected: the LFO control rises 0.5..0.65 in this second)", crossings(audio, N));
}

static void test_ring(void)
{
    gp100_fxb_block_t b[2];
    gp100_fxb_recipe_t r;

    b[0] = blk(GP100_FXB_OSC, NO, NO, 1u, NO); b[0].param[1] = 1000.0f; b[0].param[3] = 1.0f;
    b[1] = blk(GP100_FXB_RING, 0u, 1u, 0u, NO); b[1].param[0] = 2.0f;
    r = recipe_of(b, 2u);
    fill(audio, 0.25f, 512u);
    CHECK(gp100_fx_builder_reset(&builder, &r, NULL, NULL, 0u), "reset");
    gp100_fx_builder_process(&builder, NULL, audio, 512u, true);
    CHECK(fabsf(audio[2u * 11u] - 0.25f * 2.0f * sinf(6.2831853f * 1000.0f * 11.0f / 44100.0f)) < 1e-5f, "ring modulation value");
    CHECK(audio[2u * 100u] == audio[2u * 100u + 1u], "ring both sides");
}

/* a control source read back as audio: out = 1 - control (VCA of a constant 1) */
static void read_control(gp100_fxb_block_t *source, gp100_fxb_recipe_t *r, const gp100_fxb_block_t *more, unsigned extra, size_t frames)
{
    gp100_fxb_block_t b[6];
    unsigned n = 0u;

    b[n++] = *source;
    for (unsigned i = 0u; i < extra; ++i) b[n++] = more[i];
    b[n++] = blk(GP100_FXB_VCA, 0u, 1u, 0u, NO);   /* reads the last control written to buffer 1 */
    *r = recipe_of(b, n);
    fill(audio, 1.0f, frames);
    run(r, NULL, frames);
    for (size_t f = 0u; f < frames; ++f) audio[2u * f] = 1.0f - audio[2u * f];
}

static void test_sh_and_step(void)
{
    gp100_fxb_block_t s = blk(GP100_FXB_SH, NO, NO, 1u, NO);
    gp100_fxb_recipe_t r;
    float lo = 9.0f, hi = -9.0f;
    int changes = 0;

    s.param[0] = 100.0f / 2.0f;   /* 50 Hz: 882 frames per step */
    s.param[3] = 0.8f;
    read_control(&s, &r, NULL, 0u, N);
    for (size_t f = 0u; f < N; ++f) {
        lo = fminf(lo, audio[2u * f]); hi = fmaxf(hi, audio[2u * f]);
        if (f > 0u && audio[2u * f] != audio[2u * (f - 1u)]) ++changes;
    }
    CHECK(lo >= 0.0f && hi <= 0.8f + 1e-6f && hi > 0.4f, "sh range %.3f..%.3f (0..depth 0.8)", lo, hi);
    CHECK(changes >= 48 && changes <= 51, "sh changed %d times in a second at 50 Hz", changes);
    /* sampled from a control: the step block (constant 0.7) */
    {
        gp100_fxb_block_t src[2];
        src[0] = blk(GP100_FXB_STEP, NO, NO, 2u, NO); src[0].param[2] = 1.0f; src[0].param[4] = 0.7f;
        src[1] = blk(GP100_FXB_SH, 2u, NO, 1u, NO); src[1].param[0] = 50.0f;
        read_control(&src[0], &r, &src[1], 1u, 4000u);
        CHECK(fabsf(audio[2u * 3000u] - 0.7f) < 1e-6f, "sh of a constant 0.7: %.4f", audio[2u * 3000u]);
    }
    /* glide: from 0 to the target takes time */
    s.param[0] = 0.1f; s.param[2] = 100.0f; s.param[3] = 1.0f;
    {
        gp100_fxb_block_t src[2];
        src[0] = blk(GP100_FXB_STEP, NO, NO, 2u, NO); src[0].param[2] = 1.0f; src[0].param[4] = 1.0f;
        src[1] = blk(GP100_FXB_SH, 2u, NO, 1u, NO); src[1].param[0] = 0.1f; src[1].param[2] = 100.0f;
        read_control(&src[0], &r, &src[1], 1u, 8820u);
        CHECK(fabsf(audio[2u * 4410u] - (1.0f - expf(-1.0f))) < 0.03f, "glide after one time constant %.3f (0.632)", audio[2u * 4410u]);
    }
    /* step: plays s1..s4 in a loop, one per tick, glide 0 */
    {
        gp100_fxb_block_t st = blk(GP100_FXB_STEP, NO, NO, 1u, NO);
        st.param[0] = 10.0f; st.param[2] = 4.0f;
        st.param[4] = 0.1f; st.param[5] = 0.3f; st.param[6] = 0.5f; st.param[7] = 0.9f; st.param[8] = 0.7f;
        read_control(&st, &r, NULL, 0u, 4u * 4410u + 10u);
        CHECK(fabsf(audio[2u * 100u] - 0.1f) < 1e-6f && fabsf(audio[2u * 4500u] - 0.3f) < 1e-6f &&
              fabsf(audio[2u * 9000u] - 0.5f) < 1e-6f && fabsf(audio[2u * 13500u] - 0.9f) < 1e-6f, "step sequence %.2f %.2f %.2f %.2f",
              audio[2u * 100u], audio[2u * 4500u], audio[2u * 9000u], audio[2u * 13500u]);
        CHECK(fabsf(audio[2u * (4u * 4410u + 5u)] - 0.1f) < 1e-6f, "step loops after length 4 (s5 is not played): %.2f", audio[2u * (4u * 4410u + 5u)]);
    }
}

static void test_slew_and_math(void)
{
    gp100_fxb_block_t b[3];
    gp100_fxb_recipe_t r;

    /* slew: a step 0 -> 1 (s1 = 1) rises with rise ms, exponential */
    b[0] = blk(GP100_FXB_STEP, NO, NO, 2u, NO); b[0].param[2] = 1.0f; b[0].param[4] = 1.0f;
    b[1] = blk(GP100_FXB_SLEW, 2u, NO, 1u, NO); b[1].param[0] = 100.0f;
    read_control(&b[0], &r, &b[1], 1u, 4411u);
    CHECK(fabsf(audio[2u * 4410u] - (1.0f - expf(-1.0f))) < 0.02f, "slew after one time constant %.3f (0.632)", audio[2u * 4410u]);
    /* math: step 0.6 and step 0.3 */
    b[0] = blk(GP100_FXB_STEP, NO, NO, 2u, NO); b[0].param[2] = 1.0f; b[0].param[4] = 0.6f;
    b[1] = blk(GP100_FXB_STEP, NO, NO, 3u, NO); b[1].param[2] = 1.0f; b[1].param[4] = 0.3f;
    b[2] = blk(GP100_FXB_MATH, 2u, 3u, 1u, NO);
    {
        static const float expect[4] = {0.9f, 0.18f, 0.3f, 0.6f};
        for (int op = 0; op < 4; ++op) {
            b[2].param[0] = (float)op;
            read_control(&b[0], &r, &b[1], 2u, 300u);
            CHECK(fabsf(audio[2u * 200u] - expect[op]) < 1e-5f, "math op %d: %.4f (%.2f expected)", op, audio[2u * 200u], expect[op]);
        }
        b[2].param[0] = 0.0f; b[2].param[1] = -1.0f; b[2].param[3] = 0.5f;   /* -0.6 + 0.3 + 0.5 = 0.2 */
        read_control(&b[0], &r, &b[1], 2u, 300u);
        CHECK(fabsf(audio[2u * 200u] - 0.2f) < 1e-5f, "math scale/offset %.4f", audio[2u * 200u]);
        b[2].param[1] = 2.0f; b[2].param[3] = 1.0f;   /* clamped to 1 */
        read_control(&b[0], &r, &b[1], 2u, 300u);
        CHECK(audio[2u * 200u] == 1.0f, "math clamps to 1: %.3f", audio[2u * 200u]);
        b[2].in[1] = NO; b[2].param[0] = 1.0f; b[2].param[1] = 1.0f; b[2].param[3] = 0.0f;   /* b unconnected: a passes through */
        read_control(&b[0], &r, &b[1], 2u, 300u);
        CHECK(fabsf(audio[2u * 200u] - 0.6f) < 1e-5f, "math with b unconnected %.4f", audio[2u * 200u]);
    }
}

static void test_comp(void)
{
    gp100_fxb_block_t b[2];
    gp100_fxb_recipe_t r;
    float level;

    b[0] = blk(GP100_FXB_COMP, 0u, NO, 0u, NO);
    b[0].param[0] = -20.0f; b[0].param[1] = 4.0f; b[0].param[2] = 1.0f; b[0].param[3] = 50.0f;
    r = recipe_of(b, 1u);
    sine(audio, 1000.0f, 0.5f, N);   /* -6 dBFS peak: 14 dB over, 10.5 dB reduction -> peak 0.149 */
    run(&r, NULL, N);
    level = 0.0f;
    for (size_t f = N * 3u / 4u; f < N; ++f) level = fmaxf(level, fabsf(audio[2u * f]));
    CHECK(fabsf(level - 0.5f * powf(10.0f, -10.5f / 20.0f)) < 0.012f, "comp output peak %.4f (0.149 expected)", level);
    sine(audio, 1000.0f, 0.05f, N);   /* -26 dBFS: below the threshold, untouched */
    run(&r, NULL, N);
    level = 0.0f;
    for (size_t f = N * 3u / 4u; f < N; ++f) level = fmaxf(level, fabsf(audio[2u * f]));
    CHECK(fabsf(level - 0.05f) < 0.001f, "comp below threshold %.4f", level);
    b[0].param[4] = 6.0f; r = recipe_of(b, 1u);   /* makeup +6 dB on the quiet signal */
    sine(audio, 1000.0f, 0.05f, N);
    run(&r, NULL, N);
    level = 0.0f;
    for (size_t f = N * 3u / 4u; f < N; ++f) level = fmaxf(level, fabsf(audio[2u * f]));
    CHECK(fabsf(level - 0.05f * 1.9953f) < 0.002f, "comp makeup %.4f", level);
    /* gain reduction output as a control: DC 0.5 (-6 dB) -> reduction = 1 - 0.2985 */
    b[0] = blk(GP100_FXB_COMP, 0u, NO, 1u, 2u);
    b[0].param[0] = -20.0f; b[0].param[1] = 4.0f; b[0].param[2] = 1.0f;
    b[1] = blk(GP100_FXB_VCA, 0u, 2u, 0u, NO);
    r = recipe_of(b, 2u);
    fill(audio, 0.5f, N);
    run(&r, NULL, N);
    CHECK(fabsf(audio[2u * 40000u] - 0.5f * powf(10.0f, -10.5f / 20.0f)) < 0.003f, "comp reduction control: %.4f", audio[2u * 40000u]);
}

static void test_gate(void)
{
    gp100_fxb_block_t b = blk(GP100_FXB_GATE, 0u, NO, 0u, NO);
    gp100_fxb_recipe_t r;
    float loud, quiet;

    b.param[0] = -40.0f; b.param[1] = 1.0f; b.param[2] = 100.0f; b.param[3] = 20.0f; b.param[4] = -80.0f;
    r = recipe_of(&b, 1u);
    sine(audio, 440.0f, 0.5f, N);
    for (size_t f = N / 2u; f < N; ++f) audio[2u * f] = audio[2u * f + 1u] = 0.002f * sinf(6.2831853f * 440.0f * (float)f / 44100.0f);   /* -54 dB */
    run(&r, NULL, N);
    loud = 0.0f; quiet = 0.0f;
    for (size_t f = 2000u; f < 20000u; ++f) loud = fmaxf(loud, fabsf(audio[2u * f]));
    for (size_t f = N - 4000u; f < N; ++f) quiet = fmaxf(quiet, fabsf(audio[2u * f]));
    CHECK(loud > 0.49f, "gate open: %.3f", loud);
    CHECK(quiet < 0.00005f, "gate closed after hold + release: %.6f (was 0.002)", quiet);
    /* the hold time keeps it open: 0.1 s after the loud part ends the signal still passes */
    {
        float held = 0.0f;
        for (size_t f = N / 2u + 441u; f < N / 2u + 2000u; ++f) held = fmaxf(held, fabsf(audio[2u * f]));
        CHECK(held > 0.0015f, "gate hold %.5f", held);
    }
    b.param[4] = -20.0f; r = recipe_of(&b, 1u);   /* floor -20 dB: the quiet part is reduced by 20 dB, not muted */
    for (size_t f = N / 2u; f < N; ++f) audio[2u * f] = audio[2u * f + 1u] = 0.002f * sinf(6.2831853f * 440.0f * (float)f / 44100.0f);
    sine(audio, 440.0f, 0.5f, N / 2u);
    run(&r, NULL, N);
    quiet = 0.0f;
    for (size_t f = N - 4000u; f < N; ++f) quiet = fmaxf(quiet, fabsf(audio[2u * f]));
    CHECK(fabsf(quiet - 0.0002f) < 0.00004f, "gate floor -20 dB: %.6f (0.0002 expected)", quiet);
}

static void test_crush(void)
{
    gp100_fxb_block_t b = blk(GP100_FXB_CRUSH, 0u, NO, 0u, NO);
    gp100_fxb_recipe_t r;
    int distinct;
    float seen[64];

    b.param[0] = 3.0f; b.param[1] = 44100.0f;   /* 3 bits: steps of 1/4 */
    r = recipe_of(&b, 1u);
    sine(audio, 440.0f, 0.9f, N);
    run(&r, NULL, N);
    distinct = 0;
    for (size_t f = 0u; f < N; ++f) {
        int known = 0;
        CHECK(fabsf(audio[2u * f] * 4.0f - roundf(audio[2u * f] * 4.0f)) < 1e-4f, "crush value %.4f is not a multiple of 1/4", audio[2u * f]);
        for (int i = 0; i < distinct; ++i) if (seen[i] == audio[2u * f]) known = 1;
        if (!known && distinct < 64) seen[distinct++] = audio[2u * f];
    }
    CHECK(distinct <= 9, "crush 3 bits: %d levels (-1..1 in steps of 1/4)", distinct);
    b.param[0] = 16.0f; b.param[1] = 11025.0f; r = recipe_of(&b, 1u);   /* rate /4: each sample held for 4 frames */
    sine(audio, 440.0f, 0.5f, N);
    run(&r, NULL, N);
    CHECK(audio[2u * 99u] == audio[2u * 100u] && audio[2u * 100u] == audio[2u * 101u] && audio[2u * 101u] == audio[2u * 102u], "crush holds 4 frames");
    CHECK(audio[2u * 102u] != audio[2u * 103u], "crush changes after 4 frames");
    b.param[0] = 1.0f; b.param[1] = 44100.0f; r = recipe_of(&b, 1u);   /* 1 bit: only -1, 0, +1 */
    sine(audio, 440.0f, 0.9f, N);
    run(&r, NULL, N);
    for (size_t f = 0u; f < 2000u; ++f) CHECK(audio[2u * f] == 0.0f || fabsf(audio[2u * f]) == 1.0f, "crush 1 bit: %.3f", audio[2u * f]);
}

static void test_multitap(void)
{
    gp100_fxb_block_t b = blk(GP100_FXB_MULTITAP, 0u, NO, 0u, NO);
    gp100_fxb_recipe_t r;

    b.param[0] = 3.0f;
    b.param[1] = 100.0f; b.param[2] = 200.0f; b.param[3] = 300.0f; b.param[4] = 999.0f;
    b.param[5] = 0.6f; b.param[6] = 0.5f; b.param[7] = 0.4f; b.param[8] = 0.9f;
    r = recipe_of(&b, 1u);
    CHECK(gp100_fxb_recipe_memory(&r) == 16384u * 8u, "multitap memory %zu (300 ms -> 16384 frames)", gp100_fxb_recipe_memory(&r));
    memset(audio, 0, sizeof(audio)); audio[0] = audio[1] = 1.0f;
    memset(memory_block, 0xff, gp100_fxb_recipe_memory(&r));
    run(&r, NULL, 20000u);
    CHECK(fabsf(audio[2u * 4410u] - 0.6f) < 1e-5f && fabsf(audio[2u * 8820u] - 0.5f) < 1e-5f && fabsf(audio[2u * 13230u] - 0.4f) < 1e-5f,
          "multitap echoes %.4f %.4f %.4f", audio[2u * 4410u], audio[2u * 8820u], audio[2u * 13230u]);
    CHECK(audio[0] == 0.0f && fabsf(audio[2u * 4411u]) < 1e-6f && fabsf(audio[2u * 17640u]) < 1e-6f, "multitap: nothing else (4th tap is off)");
    b.param[0] = 1.0f; b.param[9] = 0.5f; r = recipe_of(&b, 1u);   /* one tap with feedback: it repeats */
    memset(audio, 0, sizeof(audio)); audio[0] = audio[1] = 1.0f;
    run(&r, NULL, 20000u);
    CHECK(fabsf(audio[2u * 4410u] - 0.6f) < 1e-5f && fabsf(audio[2u * 8820u] - 0.3f) < 1e-5f, "multitap feedback %.4f %.4f", audio[2u * 4410u], audio[2u * 8820u]);
    b.param[0] = 4.0f; r = recipe_of(&b, 1u);
    CHECK(gp100_fxb_recipe_cost(&r) == 4u, "multitap 4 taps cost %u (14 + 4 * 6 = 38 tenths)", gp100_fxb_recipe_cost(&r));
}

/* ---- tempo sync */
static void test_sync(void)
{
    gp100_fxb_block_t b[2];
    gp100_fxb_recipe_t r;

    /* LFO 1/4 note: 2 Hz at 120 BPM, 1 Hz at 60 BPM; 1/8T = 3 Hz at 60 BPM... */
    b[0] = blk(GP100_FXB_LFO, NO, NO, 1u, NO); b[0].param[3] = 4.0f; b[0].param[0] = 17.0f;
    {
        static const struct { float bpm; float sync; float hz; } cases[] = {{120, 4, 2.0f}, {60, 4, 1.0f}, {90, 7, 3.0f}, {60, 6, 1.5f}, {60, 9, 3.0f}};
        for (size_t i = 0u; i < sizeof(cases) / sizeof(cases[0]); ++i) {
            gp100_fxb_block_t v = blk(GP100_FXB_VCA, 0u, 1u, 0u, NO);
            b[0].param[3] = cases[i].sync; b[0].param[2] = 0.0f; b[0].param[1] = 1.0f;
            {
                gp100_fxb_block_t seq[2] = {b[0], v};
                r = recipe_of(seq, 2u);
            }
            fill(audio, 1.0f, N * 2u > 88200u ? N : N);
            CHECK(gp100_fx_builder_reset(&builder, &r, NULL, NULL, 0u), "reset");
            gp100_fx_builder_set_tempo(&builder, cases[i].bpm);
            gp100_fx_builder_process(&builder, NULL, audio, N, true);
            for (size_t f = 0u; f < N; ++f) audio[2u * f] = 1.0f - audio[2u * f] - 0.5f;
            CHECK(abs(crossings(audio, N) - (int)(2.0f * cases[i].hz)) <= 1, "lfo sync %g at %g BPM: %d crossings (%g Hz)", cases[i].sync,
                  cases[i].bpm, crossings(audio, N), cases[i].hz);
        }
    }
    /* delay 1/4 at 120 BPM = 500 ms; at 60 BPM 1 s (the ring is made for 60 BPM); at 30 BPM 2 s does not fit: halves to 1 s */
    {
        gp100_fxb_block_t d = blk(GP100_FXB_DELAY, 0u, NO, 0u, NO);
        static const struct { float bpm; size_t echo; } cases[] = {{120, 22050u}, {60, 44100u}, {30, 44100u}};
        d.param[5] = 4.0f;
        r = recipe_of(&d, 1u);
        CHECK(gp100_fxb_ring_frames(&r, 0u) == 65536u, "synced 1/4 delay reserves a 60 BPM ring (%zu frames)", gp100_fxb_ring_frames(&r, 0u));
        for (size_t i = 0u; i < 3u; ++i) {
            static float out[88200u * 2u];
            memset(out, 0, sizeof(out)); out[0] = out[1] = 1.0f;
            CHECK(gp100_fx_builder_reset(&builder, &r, NULL, memory_block, sizeof(memory_block)), "reset");
            gp100_fx_builder_set_tempo(&builder, cases[i].bpm);
            gp100_fx_builder_process(&builder, NULL, out, 60000u, true);
            CHECK(fabsf(out[2u * cases[i].echo] - 1.0f) < 0.05f, "synced delay at %g BPM: echo %.3f at frame %zu", cases[i].bpm,
                  out[2u * cases[i].echo], cases[i].echo);
        }
    }
    /* 1/1 at 60 BPM = 4 s: reserved ring is capped at the budget (65536 frames) */
    {
        gp100_fxb_block_t d = blk(GP100_FXB_DELAY, 0u, NO, 0u, NO);
        d.param[5] = 1.0f;
        r = recipe_of(&d, 1u);
        CHECK(gp100_fxb_ring_frames(&r, 0u) == GP100_FXB_RING_MAX_FRAMES && gp100_fxb_recipe_valid(&r), "1/1 delay ring is capped by the budget");
    }
}

/* ---- ring sizing, the budget, fixed parameters, limits, cost */
static void test_memory_and_limits(void)
{
    gp100_fxb_block_t d[3];
    gp100_fxb_recipe_t r;

    d[0] = blk(GP100_FXB_DELAY, 0u, NO, 0u, NO);
    d[0].param[0] = 742.0f;
    r = recipe_of(d, 1u);
    CHECK(gp100_fxb_ring_frames(&r, 0u) == 32768u, "742 ms -> 32768 frames (%zu)", gp100_fxb_ring_frames(&r, 0u));
    r.block[0].param[0] = 743.0f;
    CHECK(gp100_fxb_ring_frames(&r, 0u) == 65536u, "743 ms -> 65536 frames");
    r.block[0].param[0] = 1400.0f; r.block[0].param[2] = 20.0f;
    CHECK(gp100_fxb_ring_frames(&r, 0u) == 65536u && gp100_fxb_recipe_valid(&r), "the longest delay (1400 ms + 20 ms mod) fits one budget");
    /* a knob map on the time reserves for the knob's top value */
    r.block[0].param[0] = 100.0f; r.block[0].param[2] = 0.0f;
    CHECK(gp100_fxb_ring_frames(&r, 0u) == 8192u, "100 ms -> 8192");
    r.control_count = 1u; strcpy(r.control[0].name, "T"); r.control[0].min = 0.0f; r.control[0].max = 99.0f; r.control[0].def = 50.0f;
    r.map_count = 1u; r.map[0] = (gp100_fxb_map_t){0u, 0u, 0u, GP100_FXB_LINEAR, 50.0f, 700.0f};
    CHECK(gp100_fxb_ring_frames(&r, 0u) == 32768u, "time mapped up to 700 ms: %zu frames", gp100_fxb_ring_frames(&r, 0u));
    r.map[0].curve = GP100_FXB_DIRECT; r.control[0].max = 1400.0f;
    CHECK(gp100_fxb_ring_frames(&r, 0u) == 65536u, "time driven directly by a 0..1400 knob");
    r.map[0] = (gp100_fxb_map_t){0u, 0u, 2u, GP100_FXB_LINEAR, 0.0f, 20.0f};   /* mod reaches 20 ms: 100 ms + 20 ms still 8192 */
    r.control[0].max = 99.0f;
    CHECK(gp100_fxb_ring_frames(&r, 0u) == 8192u, "mod mapped to 20 ms");
    r.block[0].param[0] = 180.0f;   /* 180 ms + 20 ms mod = 200 ms = 8820 frames + 2 -> 16384 */
    CHECK(gp100_fxb_ring_frames(&r, 0u) == 16384u, "180 ms + mod 20 ms: %zu", gp100_fxb_ring_frames(&r, 0u));

    /* budget exactly full is valid, one more ring is not */
    d[0] = blk(GP100_FXB_DELAY, 0u, NO, 1u, NO); d[0].param[0] = 742.0f;
    d[1] = blk(GP100_FXB_DELAY, 0u, NO, 2u, NO); d[1].param[0] = 742.0f;
    r = recipe_of(d, 2u);
    r.block[0].out[0] = 1u; r.block[1].out[0] = 0u; r.block[1].in[0] = 0u;
    CHECK(gp100_fxb_recipe_memory(&r) == GP100_FXB_MEMORY_BUDGET && gp100_fxb_recipe_valid(&r), "two 742 ms delays fill the budget exactly");
    d[2] = blk(GP100_FXB_DIFFUSE, 0u, NO, 3u, NO); d[2].param[0] = 1.0f;
    r = recipe_of(d, 3u);
    CHECK(gp100_fxb_recipe_memory(&r) == GP100_FXB_MEMORY_BUDGET + 2048u && !gp100_fxb_recipe_valid(&r), "one more (tiny) ring is over the budget");
    CHECK(!gp100_fx_builder_reset(&builder, &r, NULL, memory_block, sizeof(memory_block)), "over-budget recipe was started");

    /* fixed parameters cannot be driven by a knob */
    {
        static const struct { uint8_t type; uint8_t param; } fixed[] = {{GP100_FXB_ALLPASS, 0}, {GP100_FXB_LFO, 3}, {GP100_FXB_DELAY, 5}, {GP100_FXB_SH, 1},
                                                                       {GP100_FXB_STEP, 1}, {GP100_FXB_STEP, 2}, {GP100_FXB_MULTITAP, 0}};
        for (size_t i = 0u; i < sizeof(fixed) / sizeof(fixed[0]); ++i) {
            gp100_fxb_block_t b = blk(fixed[i].type, 0u, NO, 0u, NO);
            const gp100_fxb_block_info_t *info = &GP100_FXB_BLOCK_INFO[fixed[i].type];
            gp100_fxb_recipe_t fr;
            b.in[0] = info->in_kind[0] == GP100_FXB_KIND_AUDIO ? 0u : NO;
            b.out[0] = info->out_kind[0] == GP100_FXB_KIND_AUDIO ? 0u : 1u;
            b.in[1] = NO;
            fr = recipe_of(&b, 1u);
            CHECK(gp100_fxb_recipe_valid(&fr), "type %u should be valid on its own", fixed[i].type);
            fr.control_count = 1u; strcpy(fr.control[0].name, "K"); fr.control[0].max = 1.0f; fr.control[0].def = 0.5f;
            fr.map_count = 1u; fr.map[0] = (gp100_fxb_map_t){0u, 0u, fixed[i].param, GP100_FXB_LINEAR, 0.0f, 1.0f};
            CHECK(!gp100_fxb_recipe_valid(&fr), "a knob on fixed parameter %u of type %u was accepted", fixed[i].param, fixed[i].type);
            fr.map[0].param = (uint8_t)(fixed[i].param == 1u ? 0u : 1u);   /* another parameter is fine (when there is one) */
            if (fr.map[0].param < info->param_count && !(info->fixed_mask >> fr.map[0].param & 1u)) {
                CHECK(gp100_fxb_recipe_valid(&fr), "a knob on a free parameter of type %u was refused", fixed[i].type);
            }
        }
    }
    /* limits: 24 blocks, 16 buffers, 12 parameters, 32 maps */
    {
        gp100_fxb_block_t many[GP100_FXB_MAX_BLOCKS + 1u];
        for (unsigned i = 0u; i < GP100_FXB_MAX_BLOCKS + 1u; ++i) many[i] = blk(GP100_FXB_VCA, 0u, NO, 0u, NO);
        r = recipe_of(many, GP100_FXB_MAX_BLOCKS);
        CHECK(gp100_fxb_recipe_valid(&r), "24 blocks");
        r.block_count = GP100_FXB_MAX_BLOCKS + 1u;
        CHECK(!gp100_fxb_recipe_valid(&r), "25 blocks");
        r = recipe_of(many, 1u);
        r.block[0].out[0] = 0u;
        d[0] = blk(GP100_FXB_SPLIT, 0u, NO, 15u, 14u);   /* the last buffer index is 15 */
        r = recipe_of(d, 1u);
        CHECK(gp100_fxb_recipe_valid(&r), "buffers 15 and 14");
        r.block[0].out[0] = 16u;
        CHECK(!gp100_fxb_recipe_valid(&r), "buffer 16");
        CHECK(GP100_FXB_BLOCK_INFO[GP100_FXB_STEP].param_count == GP100_FXB_BLOCK_PARAMS, "step uses all 12 parameters");
    }
    /* cost grows with the count parameter */
    {
        gp100_fxb_block_t a = blk(GP100_FXB_ALLPASS, 0u, NO, 0u, NO);
        r = recipe_of(&a, 1u);
        a.param[0] = 2.0f; r = recipe_of(&a, 1u);
        CHECK(gp100_fxb_recipe_cost(&r) == 2u, "allpass 2 stages: 6 + 6 = 12 tenths -> %u", gp100_fxb_recipe_cost(&r));
        a.param[0] = 12.0f; r = recipe_of(&a, 1u);
        CHECK(gp100_fxb_recipe_cost(&r) == 5u, "allpass 12 stages: 6 + 36 = 42 tenths -> %u", gp100_fxb_recipe_cost(&r));
    }
}

/* A finite long run of every new block with its defaults; the output hash pins the sound (a shipped block's sound is frozen:
 * change it only with a new block version). Taken from the first version of each block; x86-64 gcc, no FMA contraction. */
static const uint64_t GOLDEN[GP100_FXB_TYPE_COUNT] = {
    [10] = UINT64_C(0x348a08c28575b58b),
    [11] = UINT64_C(0x56ebdc76d8975247),
    [12] = UINT64_C(0xa288e403893c4859),
    [13] = UINT64_C(0x80cd0e470657bef5),
    [14] = UINT64_C(0xb78bb1269859b1bf),
    [15] = UINT64_C(0x9c14c11c063c92cb),
    [16] = UINT64_C(0x57ec153722dddcaf),
    [17] = UINT64_C(0x9d16ae25369d204f),
    [18] = UINT64_C(0x8dece208a734d9b3),
    [19] = UINT64_C(0x3c241976fe5c4f53),
    [20] = UINT64_C(0xf894b46fc7281d03),
    [21] = UINT64_C(0x77fdbb6629c42ef1),
    [22] = UINT64_C(0x5381b35c61d3b332),
    [23] = UINT64_C(0xb797baa8a702c213),
    [24] = UINT64_C(0xf4cbe93ad40074a3),
    [25] = UINT64_C(0xe650484d1e8c977d),
};

static void test_all_blocks_stay_finite(void)
{
    for (unsigned type = GP100_FXB_ALLPASS; type < GP100_FXB_TYPE_COUNT; ++type) {
        gp100_fxb_block_t src = blk(GP100_FXB_LFO, NO, NO, 1u, 2u);
        gp100_fxb_block_t b = blk((uint8_t)type, 0u, 1u, 0u, 3u);
        const gp100_fxb_block_info_t *info = &GP100_FXB_BLOCK_INFO[type];
        gp100_fxb_block_t seq[3];
        gp100_fxb_recipe_t r;
        unsigned count = 2u;

        if (info->in_kind[0] != GP100_FXB_KIND_AUDIO) b.in[0] = 1u;
        if (info->in_kind[1] == GP100_FXB_KIND_AUDIO) b.in[1] = 0u;
        if (info->in_kind[1] == GP100_FXB_KIND_UNSET) b.in[1] = NO;
        if (info->in_kind[0] == GP100_FXB_KIND_UNSET) b.in[0] = NO;
        if (info->out_kind[0] != GP100_FXB_KIND_AUDIO) b.out[0] = 4u;
        if (info->out_kind[1] == GP100_FXB_KIND_UNSET) b.out[1] = NO;
        if (info->out_kind[1] == GP100_FXB_KIND_CONTROL) b.out[1] = 5u;
        if (info->out_kind[1] == GP100_FXB_KIND_AUDIO) b.out[1] = 6u;
        for (size_t p = 0u; p < info->param_count; ++p) {
            if (type == GP100_FXB_ALLPASS && p == 3u) b.param[p] = 0.8f;   /* strong feedback */
            if (type == GP100_FXB_MULTITAP && p == 9u) b.param[p] = 0.9f;
            if (type == GP100_FXB_DIFFUSE && p == 1u) b.param[p] = 0.9f;
            if (type == GP100_FXB_PITCH && p == 0u) b.param[p] = 7.0f;
            if (type == GP100_FXB_STUTTER && p == 0u) b.param[p] = 90.0f;
            if (type == GP100_FXB_CURVE && p == 0u) b.param[p] = 7.0f;
        }
        seq[0] = src; seq[1] = b;
        if (info->out_kind[0] == GP100_FXB_KIND_CONTROL) seq[count++] = blk(GP100_FXB_VCA, 0u, 4u, 0u, NO);   /* hear the control */
        r = recipe_of(seq, count);
        if (!gp100_fxb_recipe_valid(&r)) { CHECK(0, "type %u: test wiring is invalid", type); continue; }
        uint64_t hash = UINT64_C(1469598103934665603);
        CHECK(gp100_fx_builder_reset(&builder, &r, NULL, memory_block, sizeof(memory_block)), "type %u reset", type);
        for (int k = 0; k < 8; ++k) {
            sine(audio, 220.0f + 100.0f * (float)k, 0.8f, N / 2u);
            gp100_fx_builder_process(&builder, NULL, audio, N / 2u, true);
            for (size_t i = 0u; i < N; ++i) {
                uint32_t u;
                if (!isfinite(audio[i]) || fabsf(audio[i]) > 200.0f) { CHECK(0, "type %u not finite or unbounded (%.3f)", type, audio[i]); k = 99; break; }
                memcpy(&u, &audio[i], 4u);
                hash = (hash ^ u) * UINT64_C(1099511628211);
            }
        }
        if (getenv("FX_PRINT_GOLDEN") != NULL) printf("    [%u] = UINT64_C(0x%016llx),\n", type, (unsigned long long)hash);
        else CHECK(hash == GOLDEN[type], "type %u: its sound changed (hash %016llx)", type, (unsigned long long)hash);
    }
}

int main(void)
{
    test_allpass();
    test_diffuse();
    test_osc();
    test_ring();
    test_sh_and_step();
    test_slew_and_math();
    test_comp();
    test_gate();
    test_crush();
    test_multitap();
    test_sync();
    test_memory_and_limits();
    test_all_blocks_stay_finite();
    if (failures != 0) fprintf(stderr, "%d failure(s)\n", failures);
    return failures == 0 ? 0 : 1;
}
