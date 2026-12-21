#include "audio/effects/drive/flex_overdrive.h"
#include "audio/effects/drive/lazaro.h"
#include "audio/effects/drive/super_overdrive.h"
#include "audio/effects/drive/taichi_overdrive.h"

#include <math.h>
#include <stdbool.h>
#include <stdio.h>

/* Drives with an asymmetric clipper must not leave DC at their output. Each runs 1 s of a 441 Hz sine at -10 dBFS in
 * 64-frame blocks, default knobs; the mean of 220 whole periods from 0.5 s on must stay below -80 dBFS (it was about
 * -30 dBFS for these four). */
typedef bool (*process_fn)(void *effect, float *audio, size_t frames);

static bool taichi(void *e, float *a, size_t n)
{ return gp100_taichi_overdrive_process(e, 50u, 50u, 50u, 50u, a, n, true); }
static bool super(void *e, float *a, size_t n)
{ return gp100_super_overdrive_process(e, 50u, 50u, 50u, a, n, true); }
static bool lazaro(void *e, float *a, size_t n)
{ return gp100_lazaro_process(e, 50u, 50u, 50u, a, n, true); }
static bool flex(void *e, float *a, size_t n)
{ return gp100_flex_overdrive_process(e, 50u, 50u, 50u, 0u, 50u, a, n, true); }

static double output_dc(void *effect, process_fn process)
{
    float block[128];
    double sum = 0.0;
    size_t n = 0u, b, frame;
    for (b = 0u; b < 689u; ++b) {
        for (frame = 0u; frame < 64u; ++frame)
            block[frame * 2u] = block[frame * 2u + 1u] =
                0.316f * sinf(6.2831855f * (float)((n + frame) % 100u) / 100.0f);
        if (!process(effect, block, 64u)) return 1.0;
        for (frame = 0u; frame < 64u; ++frame, ++n)
            if (n >= 22050u && n < 44050u) sum += block[frame * 2u];
    }
    return sum / 22000.0;
}

int main(void)
{
    static gp100_taichi_overdrive_t taichi_state;
    static gp100_super_overdrive_t super_state;
    static gp100_lazaro_t lazaro_state;
    static gp100_flex_overdrive_t flex_state;
    const struct { const char *name; void *state; process_fn process; bool reset; } cases[] = {
        {"TaiChi OD", &taichi_state, taichi,
         gp100_taichi_overdrive_reset(&taichi_state, 50u, 50u, 50u, 50u)},
        {"Super OD", &super_state, super, gp100_super_overdrive_reset(&super_state, 50u, 50u, 50u)},
        {"Lazaro", &lazaro_state, lazaro, gp100_lazaro_reset(&lazaro_state, 50u, 50u, 50u)},
        {"Flex OD", &flex_state, flex, gp100_flex_overdrive_reset(&flex_state, 50u, 50u, 50u, 0u, 50u)},
    };
    size_t i;
    int failed = 0;
    for (i = 0u; i < sizeof(cases) / sizeof(cases[0]); ++i) {
        const double dc = cases[i].reset ? output_dc(cases[i].state, cases[i].process) : 1.0;
        if (!(fabs(dc) < 1e-4)) {
            fprintf(stderr, "%s: DC %.6f at the output\n", cases[i].name, dc);
            failed = 1;
        }
    }
    return failed;
}
