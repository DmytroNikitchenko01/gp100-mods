#include "audio/effects/dynamics/compressor.h"

#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#define RATE 44100u
#define BLOCK 64u
#define CHECK(condition) do { if (!(condition)) { fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #condition); return 1; } } while (0)

typedef struct {
    int c4;                                /* 0: Ross, 1: C4 */
    uint8_t sustain, attack, output, clip;
    gp100_comp_t ross;
    gp100_comp4_t four;
} pedal_t;

static pedal_t s_pedal;

static pedal_t *plug_in(int c4, uint8_t sustain, uint8_t attack)
{
    s_pedal = (pedal_t){.c4 = c4, .sustain = sustain, .attack = attack, .output = 50u, .clip = 10u};
    return (c4 ? gp100_comp4_reset(&s_pedal.four, sustain, attack, 50u, 10u) : gp100_comp_reset(&s_pedal.ross, sustain, 50u)) ? &s_pedal : NULL;
}

static bool play(pedal_t *p, float *audio, size_t frames, bool on)
{
    return p->c4 ? gp100_comp4_process(&p->four, p->sustain, p->attack, p->output, p->clip, audio, frames, on)
                 : gp100_comp_process(&p->ross, p->sustain, p->output, audio, frames, on);
}

typedef struct { float peak, last_peak, fundamental, rest; } heard_t;

/* A tone of `level` dB for `seconds`. The last 0.25 s: its peak, its fundamental and everything else (as RMS). */
static heard_t tone(pedal_t *p, float hertz, float level, float seconds)
{
    const size_t blocks = (size_t)(seconds * (float)RATE) / BLOCK;
    const size_t tail = RATE / 4u / BLOCK;
    const float amplitude = powf(10.0f, level / 20.0f);
    heard_t h = {0};
    double s = 0.0, c = 0.0, all = 0.0;
    size_t n = 0u, counted = 0u;

    /* whole periods in the part that is measured */
    hertz = roundf(hertz * (float)(tail * BLOCK) / (float)RATE) * (float)RATE / (float)(tail * BLOCK);

    for (size_t b = 0u; b < blocks; ++b) {
        float audio[2u * BLOCK];
        for (size_t i = 0u; i < BLOCK; ++i, ++n) {
            audio[2u * i] = audio[2u * i + 1u] = amplitude * (float)sin(2.0 * 3.14159265358979 * hertz * (double)n / RATE);
        }
        play(p, audio, BLOCK, true);
        for (size_t i = 0u; i < BLOCK; ++i) {
            const float y = audio[2u * i];
            h.peak = fmaxf(h.peak, fabsf(y));
            if (b + tail >= blocks) {
                const double angle = 2.0 * 3.14159265358979 * hertz * (double)(n - BLOCK + i) / RATE;
                h.last_peak = fmaxf(h.last_peak, fabsf(y));
                s += y * sin(angle);
                c += y * cos(angle);
                all += (double)y * y;
                ++counted;
            }
        }
    }
    s /= (double)counted;
    c /= (double)counted;
    h.fundamental = (float)sqrt(2.0 * (s * s + c * c));
    h.rest = (float)sqrt(fmax(0.0, all / (double)counted - 2.0 * (s * s + c * c)));
    return h;
}

static float db(float x) { return 20.0f * log10f(fmaxf(x, 1.0e-9f)); }

/* A low note comes out as clean as a high one: the gain does not follow the wave. */
static int test_low_notes_are_clean(void)
{
    for (int c4 = 0; c4 < 2; ++c4) {
        for (unsigned sustain = 50u; sustain <= 99u; sustain += 49u) {
            const float notes[] = {32.0f, 40.0f, 84.0f, 220.0f};
            for (size_t i = 0u; i < 4u; ++i) {
                const heard_t h = tone(plug_in(c4, (uint8_t)sustain, 0u), notes[i], -20.0f, 1.5f);
                if (h.rest >= 0.004f * h.fundamental) {
                    fprintf(stderr, "c4 %d sustain %u, %.0f Hz: %.4f\n", c4, sustain, (double)notes[i], (double)(h.rest / h.fundamental));
                }
                CHECK(h.rest < 0.004f * h.fundamental);
            }
        }
    }
    return 0;
}

/* The knob does something from its first step, never makes the usual string quieter, and holds up quiet notes. */
static int test_sustain(void)
{
    for (int c4 = 0; c4 < 2; ++c4) {
        float quiet = -100.0f;
        const float usual = db(tone(plug_in(c4, 0u, 60u), 220.0f, -20.0f, 1.0f).last_peak);
        for (unsigned sustain = 0u; sustain <= 90u; sustain += 10u) {
            const float now = db(tone(plug_in(c4, (uint8_t)sustain, 60u), 220.0f, -45.0f, 1.0f).last_peak);
            const float loud = db(tone(plug_in(c4, (uint8_t)sustain, 60u), 220.0f, -20.0f, 1.0f).last_peak);
            CHECK(now > quiet + 0.8f || now > usual - 8.0f);
            CHECK(fabsf(loud - usual) < 1.5f);
            quiet = now;
        }
        /* 25 dB of playing become a few, but not none */
        const float soft = db(tone(plug_in(c4, 90u, 60u), 220.0f, -35.0f, 1.0f).last_peak);
        const float hard = db(tone(plug_in(c4, 90u, 60u), 220.0f, -10.0f, 1.0f).last_peak);
        CHECK(hard - soft > 2.0f && hard - soft < 5.0f);
    }
    return 0;
}

/* The pick stands out by a few dB, not by the whole gain; C4's Attack says by how much. (C4's detector has a filter that is
 * a sample late: a sudden 1 kHz tone gets 2 or 3 dB more for its first 0.05 ms.) */
static int test_the_pick(void)
{
    const heard_t ross = tone(plug_in(0, 90u, 0u), 220.0f, -10.0f, 1.0f);
    const heard_t fast = tone(plug_in(1, 90u, 0u), 220.0f, -10.0f, 1.0f);
    const heard_t slow = tone(plug_in(1, 90u, 99u), 220.0f, -10.0f, 1.0f);

    CHECK(db(ross.peak) - db(ross.last_peak) > 1.0f && db(ross.peak) - db(ross.last_peak) < 5.0f);
    CHECK(db(fast.peak) - db(fast.last_peak) < 3.0f);
    CHECK(db(slow.peak) - db(slow.last_peak) > db(fast.peak) - db(fast.last_peak) + 2.0f);
    CHECK(db(slow.peak) - db(slow.last_peak) < 8.0f);
    return 0;
}

/* Hiss below any string gets no more gain from Sustain, and the first note after it is not swallowed. */
static int test_silence_is_not_lifted(void)
{
    for (int c4 = 0; c4 < 2; ++c4) {
        const float least = db(tone(plug_in(c4, 0u, 60u), 1000.0f, -80.0f, 2.0f).last_peak);
        pedal_t *p = plug_in(c4, 60u, 60u);
        CHECK(db(tone(p, 1000.0f, -80.0f, 2.0f).last_peak) < least + 1.5f);
        const heard_t note = tone(p, 1000.0f, -40.0f, 0.02f);
        const heard_t fresh = tone(plug_in(c4, 60u, 60u), 1000.0f, -40.0f, 0.02f);
        CHECK(db(note.peak) > db(fresh.peak) - 3.0f);
        float zero[2u * BLOCK] = {0};
        for (int i = 0; i < 3000; ++i) {
            memset(zero, 0, sizeof(zero));
            CHECK(play(p, zero, BLOCK, true));
        }
        CHECK(isfinite(zero[0]) && fabsf(zero[0]) < 1.0e-6f);
    }
    return 0;
}

/* Both channels get one gain: left and right keep their ratio, and a sound on the right alone is heard. */
static int test_stereo(void)
{
    for (int c4 = 0; c4 < 2; ++c4) {
        pedal_t *p = plug_in(c4, 70u, 60u);
        for (size_t b = 0u; b < 200u; ++b) {
            float audio[2u * BLOCK];
            for (size_t i = 0u; i < BLOCK; ++i) {
                audio[2u * i] = 0.3f * sinf(0.05f * (float)(b * BLOCK + i));
                audio[2u * i + 1u] = -0.5f * audio[2u * i];
            }
            CHECK(play(p, audio, BLOCK, true));
            for (size_t i = 0u; i < BLOCK; ++i) {
                CHECK(fabsf(audio[2u * i + 1u] + 0.5f * audio[2u * i]) < 1.0e-5f);
            }
        }
    }
    return 0;
}

/* Knobs moved while it is off: it comes on as a preset load would give it, and the sound is not touched before. A knob moved while it is on
 * does not jump. */
static int test_knobs(void)
{
    static pedal_t moved, loaded;
    for (int c4 = 0; c4 < 2; ++c4) {
        float audio[2u * BLOCK], other[2u * BLOCK];
        moved = *plug_in(c4, 0u, 0u);
        moved.clip = 0u;
        CHECK(!c4 || gp100_comp4_reset(&moved.four, 0u, 0u, 50u, 0u));
        moved.sustain = moved.attack = moved.clip = 99u;
        for (size_t i = 0u; i < 2u * BLOCK; ++i) {
            audio[i] = other[i] = 0.4f * sinf(0.03f * (float)i);
        }
        for (int b = 0; b < 200; ++b) {
            CHECK(play(&moved, audio, BLOCK, false));
        }
        CHECK(memcmp(audio, other, sizeof(audio)) == 0);
        loaded = *plug_in(c4, 99u, 99u);
        loaded.clip = 99u;
        CHECK(!c4 || gp100_comp4_reset(&loaded.four, 99u, 99u, 50u, 99u));
        CHECK(play(&moved, audio, BLOCK, true) && play(&loaded, other, BLOCK, true));
        for (size_t i = 0u; i < 2u * BLOCK; ++i) {
            CHECK(fabsf(audio[i] - other[i]) < 1.0e-5f);
        }

        pedal_t *p = plug_in(c4, 20u, 60u);
        float before = 0.0f;
        for (int b = 0; b < 600; ++b) {
            float steady[2u * BLOCK];
            for (size_t i = 0u; i < 2u * BLOCK; ++i) {
                steady[i] = 0.1f;                          /* a constant shows every jump of the gain */
            }
            if (b == 300) {
                p->sustain = 90u;
                p->output = 90u;
            }
            CHECK(play(p, steady, BLOCK, true));
            for (size_t i = 0u; i < BLOCK; ++i) {
                CHECK(b < 200 || fabsf(steady[2u * i] - before) < 0.002f);
                before = steady[2u * i];
            }
        }
    }
    return 0;
}

static int test_validation(void)
{
    gp100_comp_t ross;
    gp100_comp4_t four;
    float audio[2] = {0.0f, 0.0f};

    CHECK(!gp100_comp_reset(NULL, 0u, 0u) && !gp100_comp_reset(&ross, 100u, 0u) && !gp100_comp_reset(&ross, 0u, 100u));
    CHECK(gp100_comp_reset(&ross, 0u, 0u));
    CHECK(!gp100_comp_process(&ross, 100u, 0u, audio, 1u, true) && !gp100_comp_process(&ross, 0u, 100u, audio, 1u, true));
    CHECK(!gp100_comp_process(&ross, 0u, 0u, NULL, 1u, true) && gp100_comp_process(&ross, 0u, 0u, NULL, 0u, true));
    CHECK(!gp100_comp4_reset(NULL, 0u, 0u, 0u, 0u) && !gp100_comp4_reset(&four, 100u, 0u, 0u, 0u));
    CHECK(!gp100_comp4_reset(&four, 0u, 100u, 0u, 0u) && !gp100_comp4_reset(&four, 0u, 0u, 100u, 0u));
    CHECK(!gp100_comp4_reset(&four, 0u, 0u, 0u, 100u) && gp100_comp4_reset(&four, 0u, 0u, 0u, 0u));
    CHECK(!gp100_comp4_process(&four, 0u, 0u, 0u, 100u, audio, 1u, true) && !gp100_comp4_process(&four, 0u, 0u, 0u, 0u, NULL, 1u, true));
    return 0;
}

int main(void)
{
    return test_low_notes_are_clean() || test_sustain() || test_the_pick() || test_silence_is_not_lifted() || test_stereo() || test_knobs() ||
           test_validation();
}
