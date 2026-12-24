/* Round-3 additions: drawn curves (CURVE, SHAPER), new-note trigger, speed inputs, PITCH, STUTTER, tank freeze. */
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

static double energy(size_t from, size_t to, unsigned channel)
{
    double sum = 0.0;
    for (size_t f = from; f < to; ++f) sum += (double)audio[2u * f + channel] * audio[2u * f + channel];
    return sum;
}

static float control[N];

/* Runs the recipe and records what the block writes to control buffer 1. */
static void run_control(const gp100_fxb_recipe_t *r, size_t frames)
{
    memset(memory_block, 0xff, sizeof(memory_block));
    CHECK(gp100_fx_builder_reset(&builder, r, NULL, memory_block, sizeof(memory_block)), "reset refused");
    for (size_t f = 0u; f + 64u <= frames; f += 64u) {
        gp100_fx_builder_process(&builder, NULL, audio + 2u * f, 64u, true);
        memcpy(control + f, builder.buffer[1], 64u * sizeof(float));
    }
}

static void draw(gp100_fxb_recipe_t *r, unsigned block, unsigned count, const gp100_fxb_point_t *points)
{
    gp100_fxb_points_t *p = &r->curve[r->curve_count++];
    p->block = (uint8_t)block; p->count = (uint8_t)count;
    memcpy(p->point, points, count * sizeof(*points));
}

static void plucks(float hz, float amp, size_t every, float seconds)
{
    for (size_t f = 0u; f < N; ++f) {
        const float t = (float)(f % every) / 44100.0f, p = 6.2831853f * hz * t;
        audio[2u * f] = audio[2u * f + 1u] = amp * expf(-t / seconds) * (sinf(p) + 0.5f * sinf(2.0f * p) + 0.3f * sinf(3.0f * p)) / 1.8f;
    }
}

static const gp100_fxb_point_t DOWN[] = {{0, 65535, 0}, {65535, 0, 0}};
static const gp100_fxb_point_t SQUARE[] = {{0, 0, 0}, {32768, 0, 0}, {32768, 65535, 0}, {65535, 65535, 0}};

static void test_points(void)
{
    gp100_fxb_points_t p = {.block = 0u, .count = 4u};
    memcpy(p.point, SQUARE, sizeof(SQUARE));
    CHECK(gp100_fxb_points_at(&p, 0.49f) == 0.0f && gp100_fxb_points_at(&p, 0.51f) == 1.0f, "jump");
    p.count = 2u; memcpy(p.point, DOWN, sizeof(DOWN));
    CHECK(fabsf(gp100_fxb_points_at(&p, 0.25f) - 0.75f) < 1e-4f, "line");
    CHECK(gp100_fxb_points_at(&p, 1.0f) == 0.0f && gp100_fxb_points_at(&p, 0.0f) == 1.0f, "ends");
    p.point[0].bend = 60; CHECK(gp100_fxb_points_at(&p, 0.5f) > 0.6f, "bend up holds the start");
    p.point[0].bend = -60; CHECK(gp100_fxb_points_at(&p, 0.5f) < 0.4f, "bend down leaves it fast");
    for (int bend = -100; bend <= 100; bend += 100) {
        float last = 1.0f;
        p.point[0].bend = (int8_t)bend;
        for (int i = 0; i <= 1000; ++i) {
            const float y = gp100_fxb_points_at(&p, (float)i / 1000.0f);
            CHECK(y <= last + 1e-6f && y >= 0.0f, "bend %d is not monotonic at %d", bend, i);
            last = y;
        }
    }
}

static void test_validation(void)
{
    gp100_fxb_block_t b[5];
    gp100_fxb_recipe_t r;
    gp100_fxb_point_t bad[2];

    for (unsigned i = 0u; i < 5u; ++i) b[i] = blk(GP100_FXB_SHAPER, 0u, NO, 0u, NO);
    r = recipe_of(b, 5u);
    for (unsigned i = 0u; i < 4u; ++i) draw(&r, i, 2u, DOWN);
    CHECK(gp100_fxb_recipe_valid(&r), "four curves");
    r.curve_count = 5u; CHECK(!gp100_fxb_recipe_valid(&r), "five curves accepted");
    r.curve_count = 2u; r.curve[1].block = 0u; CHECK(!gp100_fxb_recipe_valid(&r), "two curves on one block accepted");
    r.curve[1].block = 5u; CHECK(!gp100_fxb_recipe_valid(&r), "curve on a missing block accepted");
    r.curve_count = 1u;
    r.curve[0].count = 1u; CHECK(!gp100_fxb_recipe_valid(&r), "one point accepted");
    r.curve[0].count = 33u; CHECK(!gp100_fxb_recipe_valid(&r), "33 points accepted");
    memcpy(bad, DOWN, sizeof(bad)); bad[0].x = 1u;
    r.curve_count = 0u; draw(&r, 0u, 2u, bad); CHECK(!gp100_fxb_recipe_valid(&r), "start after 0 accepted");
    memcpy(bad, DOWN, sizeof(bad)); bad[0].bend = 101;
    r.curve_count = 0u; draw(&r, 0u, 2u, bad); CHECK(!gp100_fxb_recipe_valid(&r), "bend 101 accepted");
    b[0] = blk(GP100_FXB_VCA, 0u, NO, 0u, NO); r = recipe_of(b, 1u); draw(&r, 0u, 2u, DOWN);
    CHECK(!gp100_fxb_recipe_valid(&r), "curve on a vca accepted");
}

static void test_curve_loop(void)
{
    gp100_fxb_block_t b = blk(GP100_FXB_CURVE, NO, NO, 1u, 2u);
    gp100_fxb_recipe_t r;
    float jump = 0.0f;

    b.param[0] = 2.0f; b.param[4] = 0.0f;
    r = recipe_of(&b, 1u); draw(&r, 0u, 2u, DOWN);
    memset(audio, 0, sizeof(audio));
    run_control(&r, 44096u);
    CHECK(fabsf(control[5512] - 0.75f) < 0.01f, "quarter of a 0.5 s cycle: %.3f", control[5512]);
    CHECK(fabsf(control[22050 + 11025] - 0.5f) < 0.01f, "second cycle: %.3f", control[33075]);
    b.param[4] = 5.0f; r = recipe_of(&b, 1u); draw(&r, 0u, 4u, SQUARE);
    run_control(&r, 44096u);
    for (size_t f = 1u; f < 44096u; ++f) jump = fmaxf(jump, fabsf(control[f] - control[f - 1u]));
    CHECK(jump < 0.01f, "smooth 5 ms leaves a step of %.3f", jump);
    b.param[2] = 4.0f; b.param[4] = 0.0f; r = recipe_of(&b, 1u); draw(&r, 0u, 2u, DOWN);   /* 1/4 at 120 BPM = 0.5 s */
    run_control(&r, 44096u);
    CHECK(fabsf(control[11025] - 0.5f) < 0.01f, "synced: %.3f", control[11025]);
}

static unsigned restarts(size_t frames)
{
    unsigned n = 0u;
    for (size_t f = 1u; f < frames; ++f) n += control[f] - control[f - 1u] > 0.02f;
    return n;
}

static void test_curve_notes(void)
{
    static const float HZ[] = {82.4f, 110.0f, 196.0f, 330.0f, 660.0f};
    gp100_fxb_block_t b = blk(GP100_FXB_CURVE, 0u, NO, 1u, 2u);
    gp100_fxb_recipe_t r;

    b.param[0] = 5.0f; b.param[3] = 1.0f; b.param[4] = 0.0f;   /* once, 200 ms */
    r = recipe_of(&b, 1u); draw(&r, 0u, 2u, DOWN);
    for (size_t i = 0u; i < 5u; ++i) {
        for (unsigned loud = 0u; loud < 2u; ++loud) {
            plucks(HZ[i], loud ? 0.8f : 0.03f, 11025u, 0.25f);   /* a note every 250 ms: 8 in 2 s */
            run_control(&r, N - 64u);
            CHECK(restarts(N - 128u) == 8u, "%.0f Hz %s: %u notes found, 8 played", HZ[i], loud ? "loud" : "soft", restarts(N - 128u));
        }
        plucks(HZ[i], 0.5f, N, 1.0f);   /* one long ringing note */
        run_control(&r, N - 64u);
        CHECK(restarts(N - 128u) == 1u, "%.0f Hz long note: %u restarts", HZ[i], restarts(N - 128u));
    }
    CHECK(control[40000] == 0.0f, "once rests at its last value: %.3f", control[40000]);
    memset(audio, 0, sizeof(audio));
    run_control(&r, 20032u);
    for (size_t f = 0u; f < 20000u; ++f) if (control[f] != 0.0f) { CHECK(0, "plays without a note at %zu: %.3f", f, control[f]); break; }
}

static void test_speed_input(void)
{
    gp100_fxb_block_t b[2];
    gp100_fxb_recipe_t r;
    unsigned wraps = 0u;

    for (unsigned type = 0u; type < 2u; ++type) {   /* a constant control of 1 with mod 2 octaves = 4 times the speed */
        b[0] = blk(GP100_FXB_ENV, 0u, NO, 3u, NO); b[0].param[0] = 0.1f; b[0].param[2] = 32.0f;
        b[1] = type ? blk(GP100_FXB_CURVE, NO, 3u, 1u, NO) : blk(GP100_FXB_LFO, 3u, NO, 1u, NO);
        b[1].param[0] = 2.0f; b[1].param[type ? 6 : 4] = 2.0f;
        r = recipe_of(b, 2u);
        for (size_t i = 0u; i < 2u * N; ++i) audio[i] = 0.5f;
        run_control(&r, 44096u);
        wraps = 0u;
        for (size_t f = 1u; f < 44000u; ++f) wraps += control[f - 1u] < 0.5f && control[f] >= 0.5f;
        CHECK(wraps >= 7u && wraps <= 9u, "type %u: %u cycles in a second, 8 expected", type, wraps);
    }
}

static void test_drawn_shaper(void)
{
    static const gp100_fxb_point_t INVERT[] = {{0, 65535, 0}, {65535, 0, 0}};
    static const gp100_fxb_point_t LIFT[] = {{0, 65535, 0}, {65535, 65535, 0}};
    gp100_fxb_block_t b[2] = {blk(GP100_FXB_SHAPER, 0u, NO, 0u, NO)};
    gp100_fxb_recipe_t r;
    double diff = 0.0, level;

    b[0].param[0] = 3.0f; r = recipe_of(b, 1u);   /* nothing drawn: a straight line */
    for (size_t f = 0u; f < N; ++f) audio[2u * f] = audio[2u * f + 1u] = 0.7f * sinf(0.1f * (float)f);
    run(&r, N);
    for (size_t f = 20000u; f < 40000u; ++f) diff += fabs(audio[2u * f] - 0.7 * sinf(0.1f * (float)f));
    CHECK(diff / 20000.0 < 0.02, "straight line changes the sound: %.4f", diff / 20000.0);
    draw(&r, 0u, 2u, INVERT); diff = 0.0;
    for (size_t f = 0u; f < N; ++f) audio[2u * f] = audio[2u * f + 1u] = 0.7f * sinf(0.1f * (float)f);
    run(&r, N);
    for (size_t f = 20000u; f < 40000u; ++f) diff += fabs(audio[2u * f] + 0.7 * sinf(0.1f * (float)f));
    CHECK(diff / 20000.0 < 0.02, "falling line inverts: %.4f", diff / 20000.0);
    r.curve_count = 0u; draw(&r, 0u, 2u, LIFT);
    memset(audio, 0, sizeof(audio));
    run(&r, 2000u);
    for (size_t i = 0u; i < 4000u; ++i) CHECK(audio[i] == 0.0f, "silence in, %.4f out (DC of the drawing)", audio[i]);
    /* drive from a control */
    b[0] = blk(GP100_FXB_ENV, 0u, NO, 1u, NO); b[0].param[0] = 0.1f; b[0].param[1] = 2000.0f; b[0].param[2] = 32.0f;
    b[1] = blk(GP100_FXB_SHAPER, 0u, 1u, 0u, NO); b[1].param[3] = 20.0f;
    r = recipe_of(b, 2u);
    for (size_t f = 0u; f < N; ++f) audio[2u * f] = audio[2u * f + 1u] = 0.1f * sinf(0.1f * (float)f);
    run(&r, N);
    level = sqrt(energy(20000u, 40000u, 0) / 20000.0);
    CHECK(level > 0.45 && level < 0.75, "0.1 driven +20 dB by the control: rms %.3f", level);
}

static double tone(double hz, size_t from, size_t to)   /* amplitude at hz (Hann window) */
{
    double re = 0.0, im = 0.0, w = 0.0;
    for (size_t f = from; f < to; ++f) {
        const double h = 0.5 - 0.5 * cos(6.283185307 * (double)(f - from) / (double)(to - from));
        re += h * audio[2u * f] * cos(6.283185307 * hz * (double)f / 44100.0);
        im += h * audio[2u * f] * sin(6.283185307 * hz * (double)f / 44100.0);
        w += h;
    }
    return 2.0 * sqrt(re * re + im * im) / w;
}

static void test_pitch(void)
{
    static const float SEMI[] = {12.0f, 7.0f, 5.0f, 0.1f, -0.1f, -5.0f, -12.0f, -24.0f};
    static const float HZ[] = {82.4f, 220.0f, 659.3f};
    gp100_fxb_block_t b[2] = {blk(GP100_FXB_PITCH, 0u, NO, 0u, NO)};
    gp100_fxb_recipe_t r;

    for (size_t s = 0u; s < 8u; ++s) {
        for (size_t h = 0u; h < 3u; ++h) {
            const double want = HZ[h] * pow(2.0, SEMI[s] / 12.0);
            double got, step = 0.0;
            b[0].param[0] = SEMI[s]; r = recipe_of(b, 1u);
            for (size_t f = 0u; f < N; ++f) audio[2u * f] = audio[2u * f + 1u] = 0.5f * sinf(6.2831853f * HZ[h] * (float)f / 44100.0f);
            run(&r, N);
            got = tone(want, 8000u, 80000u);
            for (size_t f = 8000u; f < 80000u; ++f) step = fmax(step, fabs(audio[2u * f] - audio[2u * f - 2u]));
            CHECK(got > 0.45 && got < 0.53, "%.1f semitones of %.0f Hz: %.3f at %.1f Hz (0.5 expected)", SEMI[s], HZ[h], got, want);
            CHECK(step < 0.5 * 6.2832 * want / 44100.0 * 1.35 + 0.002, "%.1f semitones of %.0f Hz clicks: step %.4f", SEMI[s], HZ[h], step);
        }
    }
    b[0].param[0] = 0.0f; b[0].param[3] = 24.0f; b[0].in[1] = 1u;   /* limits: control 1 * 24 is held at +12 */
    b[1] = b[0]; b[0] = blk(GP100_FXB_ENV, 0u, NO, 1u, NO); b[0].param[0] = 0.1f; b[0].param[1] = 2000.0f; b[0].param[2] = 32.0f;
    r = recipe_of(b, 2u);
    for (size_t f = 0u; f < N; ++f) audio[2u * f] = audio[2u * f + 1u] = 0.5f * sinf(6.2831853f * 220.0f * (float)f / 44100.0f);
    run(&r, N);
    CHECK(tone(440.0, 8000u, 80000u) > 0.45, "pitch by control: %.3f at 440 Hz", tone(440.0, 8000u, 80000u));
}

static void test_stutter(void)
{
    gp100_fxb_block_t b[2] = {blk(GP100_FXB_STUTTER, 0u, NO, 0u, NO)};
    gp100_fxb_recipe_t r;
    float step;

    for (unsigned reverse = 0u; reverse < 2u; ++reverse) {
        b[0].param[0] = 100.0f; b[0].param[3] = (float)reverse; r = recipe_of(b, 1u);
        for (size_t f = 0u; f < N; ++f) audio[2u * f] = audio[2u * f + 1u] = 0.5f * sinf(6.2831853f * 200.0f * (float)f / 44100.0f);
        memset(memory_block, 0xff, sizeof(memory_block));
        CHECK(gp100_fx_builder_reset(&builder, &r, NULL, memory_block, sizeof(memory_block)), "stutter reset");
        gp100_fx_builder_process(&builder, NULL, audio, 20000u, true);
        CHECK(audio[2u * 12345u] == 0.5f * sinf(6.2831853f * 200.0f * 12345.0f / 44100.0f), "stutter off changes the audio");
        for (size_t f = 20000u; f < 60000u; ++f) audio[2u * f] = audio[2u * f + 1u] = 0.0f;   /* the player stops: the piece must go on */
        builder.recipe.block[0].param[2] = 1.0f;
        gp100_fx_builder_process(&builder, NULL, audio + 40000u, 40000u, true);
        CHECK(energy(50000u, 60000u, 0) / 10000.0 > 0.1, "stutter holds the piece: %.4f", energy(50000u, 60000u, 0) / 10000.0);
        for (size_t f = 30000u; f < 34000u; ++f) CHECK(fabsf(audio[2u * f] - audio[2u * (f + 4410u)]) < 1e-6f, "period at %zu", f);
        builder.recipe.block[0].param[2] = 0.0f;
        gp100_fx_builder_process(&builder, NULL, audio + 120000u, 28000u, true);
        CHECK(audio[2u * 60500u] == 0.5f * sinf(6.2831853f * 200.0f * 60500.0f / 44100.0f), "live again after the hold");
        step = 0.0f;
        for (size_t f = 20001u; f < 88000u; ++f) step = fmaxf(step, fabsf(audio[2u * f] - audio[2u * f - 2u]));
        CHECK(step < 0.03f, "stutter clicks: step %.3f", step);
    }
    b[0].param[0] = 1000.0f; b[0].param[2] = 1.0f; r = recipe_of(b, 1u);   /* held from the start: nothing recorded, garbage memory */
    for (size_t i = 0u; i < 2u * N; ++i) audio[i] = 0.3f;
    run(&r, N);
    for (size_t i = 0u; i < 2u * N; ++i) if (!isfinite(audio[i])) { CHECK(0, "stutter plays unwritten memory at %zu", i); break; }
    b[0].param[1] = 1.0f; r = recipe_of(b, 1u);   /* 1/1 does not fit the memory: halved until it does */
    CHECK(gp100_fxb_recipe_memory(&r) == GP100_FXB_MEMORY_BUDGET, "synced 1/1 memory");
    run(&r, N);
    CHECK(builder.param[0][0] == 1000.0f, "2 s at 120 BPM is halved to 1 s: %.0f", builder.param[0][0]);
}

static void test_tank_freeze(void)
{
    gp100_fxb_block_t b = blk(GP100_FXB_TANK, 0u, NO, 0u, NO);
    gp100_fxb_recipe_t r;
    double start, end;
    static float big[2u * 44100u];

    b.param[5] = 0.5f; r = recipe_of(&b, 1u);
    plucks(220.0f, 0.5f, 11025u, 0.3f);
    memset(memory_block, 0xff, sizeof(memory_block));
    CHECK(gp100_fx_builder_reset(&builder, &r, NULL, memory_block, sizeof(memory_block)), "tank reset");
    gp100_fx_builder_process(&builder, NULL, audio, 44100u, true);
    builder.recipe.block[0].param[8] = 1.0f;
    gp100_fx_builder_process(&builder, NULL, audio + 88200u, 44100u, true);   /* new notes come in: they must not be added */
    start = energy(50000u, 88000u, 0);
    for (int s = 0; s < 30; ++s) {
        for (size_t f = 0u; f < 88200u; ++f) big[f] = 0.9f;
        gp100_fx_builder_process(&builder, NULL, big, 44100u, true);
    }
    memcpy(audio + 88200u, big, sizeof(big));
    end = energy(50000u, 88000u, 0);
    CHECK(start > 1.0 && fabs(10.0 * log10(end / start)) < 1.0, "frozen tail after 30 s: %.2f dB", 10.0 * log10(end / start));
    builder.recipe.block[0].param[8] = 0.0f;
    for (int s = 0; s < 10; ++s) { memset(big, 0, sizeof(big)); gp100_fx_builder_process(&builder, NULL, big, 44100u, true); }
    CHECK(fabsf(big[88000]) < 1e-4f, "the tail dies after the freeze: %.5f", big[88000]);
}

int main(void)
{
    test_points();
    test_validation();
    test_curve_loop();
    test_curve_notes();
    test_speed_input();
    test_drawn_shaper();
    test_pitch();
    test_stutter();
    test_tank_freeze();
    if (failures != 0) fprintf(stderr, "%d failure(s)\n", failures);
    return failures == 0 ? 0 : 1;
}
