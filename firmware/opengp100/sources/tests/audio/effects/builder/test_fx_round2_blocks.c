/* Round-2 additions: delay low cut + spread (ping-pong), multitap low cut, diffuse control input, the tank (reverb core). */
#include "audio/effects/builder/fx_builder.h"

#include <math.h>
#include <stdio.h>
#include <string.h>

#define NO GP100_FXB_NO_BUFFER
#define N 88200u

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

static void run(const gp100_fxb_recipe_t *r, size_t frames)
{
    memset(memory_block, 0xff, sizeof(memory_block));   /* garbage: only what a block wrote may be heard */
    CHECK(gp100_fx_builder_reset(&builder, r, NULL, memory_block, sizeof(memory_block)), "reset refused");
    gp100_fx_builder_process(&builder, NULL, audio, frames, true);
}

static void impulse(void)
{
    memset(audio, 0, sizeof(audio));
    audio[0] = audio[1] = 1.0f;
}

static double energy(size_t from, size_t to, unsigned channel)
{
    double sum = 0.0;
    for (size_t f = from; f < to; ++f) sum += (double)audio[2u * f + channel] * audio[2u * f + channel];
    return sum;
}

static void test_delay_lowcut(void)
{
    gp100_fxb_block_t b = blk(GP100_FXB_DELAY, 0u, NO, 0u, NO);
    gp100_fxb_recipe_t r;
    double plain, cut;

    b.param[0] = 100.0f; b.param[1] = 0.8f;
    r = recipe_of(&b, 1u);
    for (size_t f = 0u; f < N; ++f) audio[2u * f] = audio[2u * f + 1u] = 0.0f;
    for (size_t f = 0u; f < 4410u; ++f) audio[2u * f] = audio[2u * f + 1u] = 0.5f;   /* a DC burst: only low end */
    run(&r, 30000u);
    plain = energy(8820u, 30000u, 0);
    b.param[6] = 300.0f; r = recipe_of(&b, 1u);
    for (size_t f = 0u; f < N; ++f) audio[2u * f] = audio[2u * f + 1u] = 0.0f;
    for (size_t f = 0u; f < 4410u; ++f) audio[2u * f] = audio[2u * f + 1u] = 0.5f;
    run(&r, 30000u);
    cut = energy(8820u, 30000u, 0);
    CHECK(cut < 0.5 * plain, "delay low cut: repeats of a low-end burst %.3f vs %.3f without", cut, plain);
    CHECK(cut > 0.0, "delay low cut: the first echo must stay");
}

static void test_delay_spread(void)
{
    gp100_fxb_block_t b = blk(GP100_FXB_DELAY, 0u, NO, 0u, NO);
    gp100_fxb_recipe_t r;

    b.param[0] = 100.0f; b.param[1] = 0.6f; b.param[7] = 1.0f;   /* full ping-pong */
    r = recipe_of(&b, 1u);
    memset(audio, 0, sizeof(audio));
    audio[0] = 1.0f;                                              /* left only */
    run(&r, 30000u);
    CHECK(fabsf(audio[2u * 4410u]) > 0.5f && fabsf(audio[2u * 4410u + 1u]) < 1e-6f, "ping-pong: first echo on the left (%.3f / %.3f)", audio[2u * 4410u], audio[2u * 4410u + 1u]);
    CHECK(fabsf(audio[2u * 8820u + 1u]) > 0.2f && fabsf(audio[2u * 8820u]) < 1e-6f, "ping-pong: second echo on the right (%.3f / %.3f)", audio[2u * 8820u], audio[2u * 8820u + 1u]);
    CHECK(fabsf(audio[2u * 13230u]) > 0.1f && fabsf(audio[2u * 13230u + 1u]) < 1e-6f, "ping-pong: third echo back on the left");
}

static void test_multitap_lowcut(void)
{
    gp100_fxb_block_t b = blk(GP100_FXB_MULTITAP, 0u, NO, 0u, NO);
    gp100_fxb_recipe_t r;
    double plain, cut;

    b.param[0] = 1.0f; b.param[1] = 100.0f; b.param[5] = 1.0f; b.param[9] = 0.8f;
    r = recipe_of(&b, 1u);
    memset(audio, 0, sizeof(audio));
    for (size_t f = 0u; f < 4410u; ++f) audio[2u * f] = audio[2u * f + 1u] = 0.5f;
    run(&r, 30000u);
    plain = energy(8820u, 30000u, 0);
    b.param[11] = 300.0f; r = recipe_of(&b, 1u);
    memset(audio, 0, sizeof(audio));
    for (size_t f = 0u; f < 4410u; ++f) audio[2u * f] = audio[2u * f + 1u] = 0.5f;
    run(&r, 30000u);
    cut = energy(8820u, 30000u, 0);
    CHECK(cut < 0.5 * plain, "multitap low cut: %.3f vs %.3f", cut, plain);
}

static void test_diffuse_control(void)
{
    gp100_fxb_block_t seq[3];
    gp100_fxb_recipe_t r;
    float with_control[2000], without[2000];

    seq[0] = blk(GP100_FXB_LFO, NO, NO, 1u, NO);          /* a control source */
    seq[0].out[0] = 1u;
    seq[1] = blk(GP100_FXB_DIFFUSE, 0u, 1u, 0u, NO);
    seq[1].param[0] = 10.0f; seq[1].param[1] = 0.6f; seq[1].param[2] = 3.0f;
    r = recipe_of(seq, 2u);
    if (!gp100_fxb_recipe_valid(&r)) { CHECK(0, "diffuse with a control input should be a valid recipe"); return; }
    impulse();
    run(&r, 6000u);
    for (int i = 0; i < 2000; ++i) with_control[i] = audio[2 * (400 + i)];
    seq[1].param[2] = 0.0f; r = recipe_of(seq, 2u);
    impulse();
    run(&r, 6000u);
    for (int i = 0; i < 2000; ++i) without[i] = audio[2 * (400 + i)];
    {
        double diff = 0.0;
        for (int i = 0; i < 2000; ++i) diff += fabs((double)with_control[i] - without[i]);
        CHECK(diff > 1e-3, "diffuse mod: the control input changes nothing (%.6f)", diff);
    }
}

static void test_tank(void)
{
    gp100_fxb_block_t b = blk(GP100_FXB_TANK, 0u, NO, 0u, NO);
    gp100_fxb_recipe_t r;
    double early, late, later;
    float peak = 0.0f;

    r = recipe_of(&b, 1u);
    CHECK(gp100_fxb_recipe_valid(&r), "tank recipe is valid");
    CHECK(gp100_fxb_recipe_memory(&r) == GP100_FXB_TANK_FRAMES * 8u, "tank memory %zu (88 KB expected)", gp100_fxb_recipe_memory(&r));
    impulse();
    run(&r, N);
    early = energy(2000u, 12000u, 0) + energy(2000u, 12000u, 1);
    late = energy(30000u, 40000u, 0) + energy(30000u, 40000u, 1);
    later = energy(78000u, 88000u, 0) + energy(78000u, 88000u, 1);
    CHECK(early > 1e-6, "tank makes a tail (%.8f)", early);
    CHECK(late < early && later < late, "tank tail decays: %.8f %.8f %.8f", early, late, later);
    CHECK(audio[0] == 0.0f, "tank: wet only, nothing before the first line");

    b.param[1] = 0.97f; b.param[5] = 1.0f; b.param[3] = 0.0f; r = recipe_of(&b, 1u);   /* worst case: long decay, full shimmer, no low cut */
    for (size_t f = 0u; f < N; ++f) audio[2u * f] = audio[2u * f + 1u] = 0.9f * sinf(0.05f * (float)f) * (f < 20000u ? 1.0f : 0.0f);
    run(&r, N);
    for (size_t i = 0u; i < 2u * N; ++i) {
        if (!isfinite(audio[i])) { CHECK(0, "tank not finite at %zu", i); break; }
        if (fabsf(audio[i]) > peak) peak = fabsf(audio[i]);
    }
    CHECK(peak < 20.0f, "tank at decay 0.97 + shimmer 1 stays bounded (peak %.2f)", peak);

    b.param[1] = 0.7f; b.param[5] = 0.0f; b.param[7] = 1.0f; r = recipe_of(&b, 1u);
    impulse();
    run(&r, N);
    {
        double l = energy(2000u, 12000u, 0), rr = energy(2000u, 12000u, 1);
        CHECK(fabs(l - rr) > 1e-4 * (l + rr), "tank: the two sides differ (decorrelated): %.6f %.6f", l, rr);
    }
}

int main(void)
{
    test_delay_lowcut();
    test_delay_spread();
    test_multitap_lowcut();
    test_diffuse_control();
    test_tank();
    if (failures != 0) fprintf(stderr, "%d failure(s)\n", failures);
    return failures == 0 ? 0 : 1;
}
