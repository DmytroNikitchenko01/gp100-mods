#include "audio/effects/wah/c_wah2.h"

#include <math.h>
#include <stdio.h>
#include <string.h>

static gp100_c_wah2_t wah;

/* Peak of the response to a 1 s sine sweep, measured with a bank of test tones. */
static float response_at(float range, float hz)
{
    float audio[128];
    float energy = 0.0f;

    gp100_c_wah2_reset(&wah, range);
    for (size_t block = 0u; block < 200u; ++block) {
        for (size_t f = 0u; f < 64u; ++f) {
            const float x = 0.1f * sinf(6.2831853f * hz * (float)(block * 64u + f) / 44100.0f);
            audio[2u * f] = x;
            audio[2u * f + 1u] = x;
        }
        gp100_c_wah2_process(&wah, range, 50.0f, audio, 64u, true);
        if (block >= 100u) {
            for (size_t f = 0u; f < 64u; ++f) {
                energy += audio[2u * f] * audio[2u * f];
            }
        }
    }
    return energy;
}

static float peak_hz(float range)
{
    float best = 0.0f;
    float best_hz = 0.0f;
    for (float hz = 300.0f; hz < 3000.0f; hz *= 1.02f) {
        const float e = response_at(range, hz);
        if (e > best) {
            best = e;
            best_hz = hz;
        }
    }
    return best_hz;
}

int main(void)
{
    /* Reference output: impulse at Range 50 after the ramp. */
    static const float ref_impulse[12] = {
        0.0f, 0.0f, 0.466635466f, -0.189270556f, 0.0892599523f, 0.104272112f, 0.110021651f,
        0.108554274f, 0.101872958f, 0.0913438126f, 0.0779616088f, 0.0625028461f
    };
    float audio[128];

    gp100_c_wah2_reset(&wah, 50.0f);
    memset(audio, 0, sizeof(audio));
    audio[0] = 1.0f;
    audio[1] = 1.0f;
    gp100_c_wah2_process(&wah, 50.0f, 50.0f, audio, 64u, true);
    for (size_t i = 0u; i < 12u; ++i) {
        if (fabsf(audio[2u * i] - ref_impulse[i]) > 2e-5f || audio[2u * i] != audio[2u * i + 1u]) {
            fprintf(stderr, "impulse %zu: %.9g vs %.9g\n", i, audio[2u * i], ref_impulse[i]);
            return 1;
        }
    }

    /* Off leaves the audio alone. */
    for (size_t i = 0u; i < 128u; ++i) audio[i] = (float)i * 0.01f;
    gp100_c_wah2_process(&wah, 50.0f, 50.0f, audio, 64u, false);
    for (size_t i = 0u; i < 128u; ++i) {
        if (audio[i] != (float)i * 0.01f) return 2;
    }

    /* VOL scales the output: 99 is 99/50 of 50. */
    {
        float a[128], b[128];
        gp100_c_wah2_reset(&wah, 30.0f);
        for (size_t i = 0u; i < 128u; ++i) a[i] = sinf((float)i);
        memcpy(b, a, sizeof(a));
        gp100_c_wah2_process(&wah, 30.0f, 50.0f, a, 64u, true);
        gp100_c_wah2_reset(&wah, 30.0f);
        gp100_c_wah2_process(&wah, 30.0f, 99.0f, b, 64u, true);
        for (size_t i = 0u; i < 128u; ++i) {
            if (fabsf(b[i] - a[i] * 1.98f) > 1e-5f) return 3;
        }
    }

    /* A VOL move glides over 896 frames too, then sits exactly on the new gain. */
    gp100_c_wah2_reset(&wah, 30.0f);
    memset(audio, 0, sizeof(audio));
    gp100_c_wah2_process(&wah, 30.0f, 50.0f, audio, 64u, true);
    gp100_c_wah2_process(&wah, 30.0f, 99.0f, audio, 64u, true);
    if (fabsf(wah.gain - (1.0f + 0.98f * 64.0f / 896.0f)) > 1e-6f) return 7;
    for (size_t block = 0u; block < 14u; ++block) {
        gp100_c_wah2_process(&wah, 30.0f, 99.0f, audio, 64u, true);
    }
    if (wah.gain != 99.0f * (1.0f / 50.0f)) return 8;
    /* A VOL moved while off is in place on the first block on: no glide in. */
    gp100_c_wah2_process(&wah, 30.0f, 10.0f, audio, 64u, false);
    gp100_c_wah2_process(&wah, 30.0f, 10.0f, audio, 64u, true);
    if (wah.gain != 10.0f * (1.0f / 50.0f)) return 9;
    /* A Range moved while off is in place on the first frame on: no ramp in. */
    gp100_c_wah2_process(&wah, 99.0f, 10.0f, audio, 64u, false);
    gp100_c_wah2_process(&wah, 99.0f, 10.0f, audio, 1u, true);
    if (wah.ramp_frames != 0u || wah.coefficients_dirty || wah.current[4] != wah.target[4]) return 10;

    /* A pedal move glides over 896 frames, then sits exactly on the new setting. */
    gp100_c_wah2_reset(&wah, 0.0f);
    memset(audio, 0, sizeof(audio));
    gp100_c_wah2_process(&wah, 99.0f, 50.0f, audio, 64u, true);
    if (wah.ramp_frames != 896u - 64u || wah.current[4] >= wah.target[4]) return 4;
    for (size_t block = 0u; block < 14u; ++block) {
        gp100_c_wah2_process(&wah, 99.0f, 50.0f, audio, 64u, true);
    }
    if (wah.ramp_frames != 0u || wah.coefficients_dirty || wah.current[4] != wah.target[4]) return 5;

    /* The peak sweeps 462 Hz (heel) .. 2217 Hz (toe), with the treble network around it. */
    {
        const float heel = peak_hz(0.0f);
        const float toe = peak_hz(99.0f);
        if (heel < 420.0f || heel > 520.0f || toe < 2000.0f || toe > 2450.0f) {
            fprintf(stderr, "peaks %.0f %.0f\n", heel, toe);
            return 6;
        }
    }
    return 0;
}
