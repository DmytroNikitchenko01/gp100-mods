#include "audio/effects/modulation/g_chorus.h"
#include "audio/effects/tone/acoustic_simulator.h"
#include "audio/effects/wah/auto_wah.h"
#include "audio/effects/wah/step_filter.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>

/* Switching an effect on must not jump in level: at their defaults these four were 4 to 6 dB off with a played riff.
 * Here four seconds of plucked power chords with the treble of fresh strings. */
#define FRAMES (4u * 44100u / 64u * 64u)

static float block[128];

static float guitar(size_t n)
{
    static const float roots[4] = {82.41f, 110.0f, 146.83f, 98.0f};
    const float t = (float)(n % 22050u) / 44100.0f;
    const float root = roots[(n / 22050u) % 4u];
    double sum = 0.0;
    unsigned h;
    for (h = 1u; h < 40u; ++h)
        sum += (sin(6.283185307 * root * h * t) + sin(6.283185307 * root * 1.5 * h * t)) * exp(-t * (1.0 + 0.15 * h)) / pow(h, 0.7);
    return (float)(sum * 0.05);
}

typedef enum { ACOUSTIC, AUTO_WAH, STEP, CE1 } effect_t;
static const char *const names[] = {"Acoustic Sim", "Auto Wah", "Step Filter", "CE-1"};

static bool run(effect_t effect, bool reset)
{
    static gp100_ac_sim_t acoustic;
    static gp100_auto_wah_t wah;
    static gp100_step_filter_t step;
    static gp100_g_chorus_t chorus;
    switch (effect) {
    case ACOUSTIC:
        return reset ? gp100_ac_sim_reset(&acoustic, 50u, 50u, 50u, 2u)
                     : gp100_ac_sim_process(&acoustic, 50u, 50u, 50u, 2u, block, 64u, true);
    case AUTO_WAH:
        return reset ? gp100_auto_wah_reset(&wah, 50u, 0.5f, 50u, 25u, 70u, 60u, false)
                     : gp100_auto_wah_process(&wah, 50u, 0.5f, 50u, 25u, 70u, 60u, false, 500u, block, 64u, true);
    case STEP:
        return reset ? gp100_step_filter_reset(&step, 10u, 30u, 55u, 85u, 0.5f, false)
                     : gp100_step_filter_process(&step, 10u, 30u, 55u, 85u, 0.5f, false, 500u, block, 64u, true);
    case CE1:
        return reset ? gp100_g_chorus_reset(&chorus, 50u, 0.5f, 50u, false)
                     : gp100_g_chorus_process(&chorus, 50u, 0.5f, 50u, false, 500u, block, 64u, true);
    }
    return false;
}

int main(void)
{
    int failures = 0;
    unsigned e;
    for (e = ACOUSTIC; e <= CE1; ++e) {
        double in = 0.0, out = 0.0;
        size_t n, i;
        double level;
        if (!run((effect_t)e, true)) return 99;
        for (n = 0u; n < FRAMES; n += 64u) {
            for (i = 0u; i < 64u; ++i) {
                block[2u * i] = block[2u * i + 1u] = guitar(n + i);
                in += 2.0 * block[2u * i] * block[2u * i];
            }
            if (!run((effect_t)e, false)) return 99;
            for (i = 0u; i < 128u; ++i) out += block[i] * block[i];
        }
        level = 10.0 * log10(out / in);
        printf("%-14s %+.1f dB\n", names[e], level);
        if (fabs(level) > 2.5) ++failures;
    }
    return failures;
}
