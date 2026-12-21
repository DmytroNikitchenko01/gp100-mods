#include "audio/effects/drive/bass_distortion.h"
#include "audio/effects/drive/blues_overdrive.h"
#include "audio/effects/drive/darktale.h"
#include "audio/effects/drive/flex_overdrive.h"
#include "audio/effects/drive/green_overdrive.h"
#include "audio/effects/drive/la_charger.h"
#include "audio/effects/drive/lazaro.h"
#include "audio/effects/drive/penesas.h"
#include "audio/effects/drive/plustortion.h"
#include "audio/effects/drive/scream_overdrive.h"
#include "audio/effects/drive/sm_distortion.h"
#include "audio/effects/drive/super_overdrive.h"
#include "audio/effects/drive/taichi_overdrive.h"
#include "audio/effects/drive/tube_clipper.h"

#include <math.h>
#include <stdio.h>

/* A knob turned 10 -> 90 while the drive is off must be at 90 when it is switched on (one block off is enough),
 * and Penesas Tone/VOL and Bass Dist Bass must get there within 30 ms while the drive is on. */

#define LO 10u
#define HI 90u

static float audio[128];

static void silence(void)
{
    unsigned i;
    for (i = 0u; i < 128u; ++i) audio[i] = 0.0f;
}

#define CHECK(cond, code)                                                     \
    do {                                                                      \
        if (!(cond)) {                                                        \
            fprintf(stderr, "drive knob test %d failed: %s\n", code, #cond);  \
            return code;                                                      \
        }                                                                     \
    } while (0)

static int off_snaps(void)
{
    static gp100_penesas_t pa, pb;
    static gp100_bass_distortion_t ba, bb;
    static gp100_blues_overdrive_t bla, blb;
    static gp100_green_overdrive_t ga, gb;
    static gp100_super_overdrive_t sa, sb;
    static gp100_scream_overdrive_t ca, cb;
    static gp100_flex_overdrive_t fa, fb;
    static gp100_taichi_overdrive_t ta, tb;
    static gp100_lazaro_t la, lb;
    static gp100_sm_distortion_t ma, mb;
    static gp100_la_charger_t ra, rb;
    static gp100_darktale_t da, db;
    static gp100_plustortion_t xa, xb;
    static gp100_tube_clipper_t ua, ub;

    silence();
    CHECK(gp100_penesas_reset(&pa, LO, LO, LO) && gp100_penesas_reset(&pb, HI, HI, HI) &&
          gp100_penesas_process(&pa, HI, HI, HI, audio, 64u, false), 1);
    CHECK(pa.gain == pb.gain && pa.tone == pb.tone && pa.output_level == pb.output_level, 2);
    CHECK(gp100_bass_distortion_reset(&ba, 50u, 50u, 50u, LO, LO) &&
          gp100_bass_distortion_reset(&bb, 50u, 50u, 50u, HI, HI) &&
          gp100_bass_distortion_process(&ba, 50u, 50u, 50u, HI, HI, audio, 64u, false), 3);
    CHECK(ba.bass == bb.bass && ba.treble == bb.treble, 4);
    CHECK(gp100_blues_overdrive_reset(&bla, LO, 50u, 50u) && gp100_blues_overdrive_reset(&blb, HI, 50u, 50u) &&
          gp100_blues_overdrive_process(&bla, HI, 50u, 50u, audio, 64u, false) && bla.gain == blb.gain, 5);
    CHECK(gp100_green_overdrive_reset(&ga, LO, LO, 50u) && gp100_green_overdrive_reset(&gb, HI, HI, 50u) &&
          gp100_green_overdrive_process(&ga, HI, HI, 50u, audio, 64u, false) &&
          ga.gain == gb.gain && ga.tone == gb.tone, 6);
    CHECK(gp100_super_overdrive_reset(&sa, LO, LO, 50u) && gp100_super_overdrive_reset(&sb, HI, HI, 50u) &&
          gp100_super_overdrive_process(&sa, HI, HI, 50u, audio, 64u, false) &&
          sa.gain == sb.gain && sa.tone == sb.tone, 7);
    CHECK(gp100_scream_overdrive_reset(&ca, LO, LO, 50u, false, true) &&
          gp100_scream_overdrive_reset(&cb, HI, HI, 50u, false, true) &&
          gp100_scream_overdrive_process(&ca, HI, HI, 50u, false, true, audio, 64u, false) &&
          ca.gain == cb.gain && ca.tone == cb.tone, 8);
    CHECK(gp100_flex_overdrive_reset(&fa, LO, LO, 50u, 0u, 50u) && gp100_flex_overdrive_reset(&fb, HI, HI, 50u, 0u, 50u) &&
          gp100_flex_overdrive_process(&fa, HI, HI, 50u, 0u, 50u, audio, 64u, false) &&
          fa.gain == fb.gain && fa.tone == fb.tone, 9);
    CHECK(gp100_taichi_overdrive_reset(&ta, LO, LO, 50u, 50u) && gp100_taichi_overdrive_reset(&tb, HI, HI, 50u, 50u) &&
          gp100_taichi_overdrive_process(&ta, HI, HI, 50u, 50u, audio, 64u, false) &&
          ta.gain == tb.gain && ta.tone == tb.tone, 10);
    CHECK(gp100_lazaro_reset(&la, LO, LO, 50u) && gp100_lazaro_reset(&lb, HI, HI, 50u) &&
          gp100_lazaro_process(&la, HI, HI, 50u, audio, 64u, false) &&
          la.drive == lb.drive && la.blend == lb.blend && la.tone_index == lb.tone_index, 11);
    CHECK(gp100_sm_distortion_reset(&ma, LO, LO, 50u) && gp100_sm_distortion_reset(&mb, HI, HI, 50u) &&
          gp100_sm_distortion_process(&ma, HI, HI, 50u, audio, 64u, false) &&
          ma.gain == mb.gain && ma.tone == mb.tone, 12);
    CHECK(gp100_la_charger_reset(&ra, LO, 50u, LO) && gp100_la_charger_reset(&rb, HI, 50u, HI) &&
          gp100_la_charger_process(&ra, HI, 50u, HI, audio, 64u, false) &&
          ra.gain == rb.gain && ra.volume == rb.volume, 13);
    CHECK(gp100_darktale_reset(&da, LO, 50u, 50u) && gp100_darktale_reset(&db, HI, 50u, 50u) &&
          gp100_darktale_process(&da, HI, 50u, 50u, audio, 64u, false) && da.gain == db.gain, 14);
    CHECK(gp100_plustortion_reset(&xa, LO, LO) && gp100_plustortion_reset(&xb, HI, HI) &&
          gp100_plustortion_process(&xa, HI, HI, audio, 64u, false) &&
          xa.drive_b0 == xb.drive_b0 && xa.drive_b1 == xb.drive_b1 && xa.drive_a1 == xb.drive_a1 &&
          xa.volume == xb.volume_target, 15);
    CHECK(gp100_tube_clipper_reset(&ua, LO, 50u, 50u, 50u) && gp100_tube_clipper_reset(&ub, HI, 50u, 50u, 50u) &&
          gp100_tube_clipper_process(&ua, HI, 50u, 50u, 50u, audio, 64u, false) && ua.gain == ub.gain, 16);
    return 0;
}

static int fast_enough(void)
{
    static gp100_penesas_t pa, pb;
    static gp100_bass_distortion_t ba, bb;
    unsigned block;
    CHECK(gp100_penesas_reset(&pa, 50u, LO, LO) && gp100_penesas_reset(&pb, 50u, HI, HI), 21);
    CHECK(gp100_bass_distortion_reset(&ba, 50u, 50u, 50u, LO, 50u) &&
          gp100_bass_distortion_reset(&bb, 50u, 50u, 50u, HI, 50u), 22);
    /* 21 blocks = 30.5 ms */
    for (block = 0u; block < 21u; ++block) {
        silence();
        CHECK(gp100_penesas_process(&pa, 50u, HI, HI, audio, 64u, true), 23);
        silence();
        CHECK(gp100_bass_distortion_process(&ba, 50u, 50u, 50u, HI, 50u, audio, 64u, true), 24);
    }
    CHECK(pa.tone == pb.tone && pa.output_level == pb.output_level, 25);
    CHECK(ba.bass == bb.bass, 26);
    return 0;
}

static void tone_block(unsigned block)
{
    unsigned i;
    for (i = 0u; i < 64u; ++i) {
        const float v = 0.3f * sinf(0.0313f * (float)(block * 64u + i));
        audio[2u * i] = v;
        audio[2u * i + 1u] = v;
    }
}

static int close_to(float value, float expected)
{
    return fabsf(value - expected) <= 1e-5f * fabsf(expected) + 1e-12f;
}

/* TaiChi, Super, Lazaro and Flex end in a DC blocker after VOL. VOL turned 90 -> 10 while off must scale its
 * state with it, so switching on does not start with a step at the old level. */
#define DC_CASE(type, reset_call, process_on, process_off, code)                                       \
    do {                                                                                                \
        static type fx;                                                                                 \
        gp100_dc_blocker_t before;                                                                      \
        float volume_before, scale;                                                                     \
        unsigned block;                                                                                 \
        CHECK(reset_call, code);                                                                        \
        for (block = 0u; block < 200u; ++block) { /* Lazaro fades VOL in from 0 after a reset */         \
            tone_block(block);                                                                          \
            CHECK(process_on, code + 1);                                                                \
        }                                                                                               \
        before = fx.dc_blocker;                                                                         \
        volume_before = fx.volume;                                                                      \
        CHECK(before.x1 != 0.0f && before.y1 != 0.0f, code + 2);                                        \
        for (block = 0u; block < 400u; ++block) {                                                       \
            silence();                                                                                  \
            CHECK(process_off, code + 3);                                                               \
        }                                                                                               \
        CHECK(fx.volume < volume_before * 0.5f, code + 4);                                              \
        scale = fx.volume / volume_before;                                                              \
        CHECK(close_to(fx.dc_blocker.x1, before.x1 * scale) && close_to(fx.dc_blocker.y1, before.y1 * scale), \
              code + 5);                                                                                \
    } while (0)

static int dc_follows_volume(void)
{
    DC_CASE(gp100_taichi_overdrive_t, gp100_taichi_overdrive_reset(&fx, 80u, 50u, 90u, 50u),
            gp100_taichi_overdrive_process(&fx, 80u, 50u, 90u, 50u, audio, 64u, true),
            gp100_taichi_overdrive_process(&fx, 80u, 50u, 10u, 50u, audio, 64u, false), 30);
    DC_CASE(gp100_super_overdrive_t, gp100_super_overdrive_reset(&fx, 80u, 50u, 90u),
            gp100_super_overdrive_process(&fx, 80u, 50u, 90u, audio, 64u, true),
            gp100_super_overdrive_process(&fx, 80u, 50u, 10u, audio, 64u, false), 40);
    DC_CASE(gp100_lazaro_t, gp100_lazaro_reset(&fx, 80u, 50u, 90u),
            gp100_lazaro_process(&fx, 80u, 50u, 90u, audio, 64u, true),
            gp100_lazaro_process(&fx, 80u, 50u, 10u, audio, 64u, false), 50);
    DC_CASE(gp100_flex_overdrive_t, gp100_flex_overdrive_reset(&fx, 80u, 50u, 90u, 0u, 50u),
            gp100_flex_overdrive_process(&fx, 80u, 50u, 90u, 0u, 50u, audio, 64u, true),
            gp100_flex_overdrive_process(&fx, 80u, 50u, 10u, 0u, 50u, audio, 64u, false), 60);
    return 0;
}

int main(void)
{
    int result = off_snaps();
    if (result != 0) return result;
    result = fast_enough();
    if (result != 0) return result;
    return dc_follows_volume();
}
