#include "audio/effects/pitch/octaver.h"

#include <math.h>
#include <stdio.h>
#include <string.h>

#define RATE 44100u
#define FRAMES (3u * RATE)

static float audio[2u * FRAMES];

/* The energy of the last second that is not at `hertz`, in dB of the energy that is. */
static double false_tones(double hertz)
{
    const double omega = 2.0 * 3.14159265358979 * hertz / (double)RATE;
    double in_phase = 0.0;
    double quadrature = 0.0;
    double all = 0.0;
    double note;
    size_t frame;

    for (frame = FRAMES - RATE; frame < FRAMES; ++frame) {
        const double y = (double)audio[2u * frame];

        in_phase += y * sin(omega * (double)frame);
        quadrature += y * cos(omega * (double)frame);
        all += y * y;
    }
    note = 2.0 * (in_phase * in_phase + quadrature * quadrature) / (double)RATE;
    return 10.0 * log10((all - note) / note);
}

static int play(double hertz, uint8_t low, uint8_t high)
{
    static gp100_octaver_t octaver;
    size_t frame;

    for (frame = 0u; frame < FRAMES; ++frame) {
        audio[2u * frame] = audio[2u * frame + 1u] =
            0.2f * (float)sin(2.0 * 3.14159265358979 * hertz * (double)frame / (double)RATE);
    }
    if (!gp100_octaver_reset(&octaver, low, high, 0u)) {
        return 0;
    }
    for (frame = 0u; frame + 64u <= FRAMES; frame += 64u) {
        if (!gp100_octaver_process(&octaver, low, high, 0u, &audio[2u * frame], 64u, true)) {
            return 0;
        }
    }
    return 1;
}

/* A held note gives its octaves and nothing beside them. The sweeping taps of old gave a bundle of tones beside the octave:
 * at 82 and 440 Hz hardly anything was at the octave itself. */
static int test_octaves_in_tune(void)
{
    static const double notes[] = {82.0, 196.0, 330.0, 440.0, 660.0};
    size_t i;

    for (i = 0u; i < sizeof(notes) / sizeof(notes[0]); ++i) {
        double low;
        double high;

        if (!play(notes[i], 99u, 0u)) {
            return 1;
        }
        low = false_tones(0.5 * notes[i]);
        if (!play(notes[i], 0u, 99u)) {
            return 1;
        }
        high = false_tones(2.0 * notes[i]);
        if (!(low < -30.0) || !(high < -30.0)) {
            fprintf(stderr, "octaver at %g Hz: false tones %.1f dB below, %.1f dB above\n", notes[i], low, high);
            return 2;
        }
    }
    return 0;
}

int main(void)
{
    static gp100_octaver_t octaver;
    float frame[2] = {1.5f, 0.5f};
    uint32_t written;

    /* The first frame is the dry signal, the mean of both sides. */
    if (!gp100_octaver_reset(&octaver, 50u, 50u, 50u) ||
        !gp100_octaver_process(&octaver, 50u, 50u, 50u, frame, 1u, true) ||
        fabsf(frame[0] - 0.5f) > 0.000001f || frame[0] != frame[1]) {
        fprintf(stderr, "octaver signal test failed: out=%g\n", (double)frame[0]);
        return 1;
    }
    /* A level turned while it plays glides, one turned while it is off is in place. */
    written = octaver.shifter.written;
    frame[0] = 0.25f;
    frame[1] = -0.5f;
    if (!gp100_octaver_process(&octaver, 50u, 50u, 99u, audio, 1u, true) || octaver.dry_mix > 0.51f ||
        !gp100_octaver_process(&octaver, 99u, 99u, 99u, frame, 1u, false) || fabsf(octaver.dry_mix - 0.99f) > 0.000001f ||
        frame[0] != 0.25f || frame[1] != -0.5f || octaver.shifter.written != written + 1u ||
        gp100_octaver_reset(NULL, 0u, 0u, 0u) ||
        gp100_octaver_process(&octaver, 100u, 0u, 0u, frame, 1u, true) ||
        gp100_octaver_process(&octaver, 0u, 0u, 0u, NULL, 1u, true)) {
        fprintf(stderr, "octaver bypass/validation test failed\n");
        return 2;
    }
    return test_octaves_in_tune() == 0 ? 0 : 3;
}
