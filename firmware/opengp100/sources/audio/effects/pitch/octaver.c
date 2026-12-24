#include "octaver.h"

#include <stdint.h>

/* Both voices come from the pitch shifter, which jumps by whole periods of the note. The taps that used to sweep through
 * the delay here met in any phase: a steady note became a bundle of tones 10 to 50 cents beside the octave.
 * The gains keep each voice as loud as it was on a guitar. */
#define LOW_GAIN 0.81f
#define HIGH_GAIN 1.0f
#define KNOB_SMOOTHING 0.00452488f   /* 5 ms */
#define RUN_FRAMES 64u

static bool parameters_valid(uint8_t low_octave,
                             uint8_t high_octave,
                             uint8_t dry)
{
    return low_octave <= 99u && high_octave <= 99u && dry <= 99u;
}

static void set_targets(gp100_octaver_t *octaver,
                        uint8_t low_octave,
                        uint8_t high_octave,
                        uint8_t dry)
{
    octaver->target_low_mix = (float)low_octave * (0.01f * LOW_GAIN);
    octaver->target_high_mix = (float)high_octave * (0.01f * HIGH_GAIN);
    octaver->target_dry_mix = (float)dry * 0.01f;
}

/* The levels are in place at once: after a reset, and moved while the octaver is off. */
static void settle_levels(gp100_octaver_t *octaver)
{
    octaver->low_mix = octaver->target_low_mix;
    octaver->high_mix = octaver->target_high_mix;
    octaver->dry_mix = octaver->target_dry_mix;
}

bool gp100_octaver_reset(gp100_octaver_t *octaver,
                              uint8_t low_octave,
                              uint8_t high_octave,
                              uint8_t dry)
{
    if (octaver == NULL || !parameters_valid(low_octave, high_octave, dry) ||
        !gp100_pitch_shifter_reset(&octaver->shifter, 12, -12, 0u, 0u, 0u)) {
        return false;
    }
    set_targets(octaver, low_octave, high_octave, dry);
    settle_levels(octaver);
    octaver->configured = true;
    return true;
}

bool gp100_octaver_process(gp100_octaver_t *octaver,
                                uint8_t low_octave,
                                uint8_t high_octave,
                                uint8_t dry,
                                float *interleaved_stereo,
                                size_t frame_count,
                                bool enabled)
{
    if (octaver == NULL || !octaver->configured ||
        !parameters_valid(low_octave, high_octave, dry) ||
        (frame_count != 0u && interleaved_stereo == NULL) ||
        frame_count > SIZE_MAX / 2u) {
        return false;
    }
    set_targets(octaver, low_octave, high_octave, dry);
    if (!enabled) {
        settle_levels(octaver);
        return true;
    }
    while (frame_count != 0u) {
        const size_t run = frame_count < RUN_FRAMES ? frame_count : RUN_FRAMES;
        float high[RUN_FRAMES];
        float low[RUN_FRAMES];
        size_t frame;

        for (frame = 0u; frame < run; ++frame) {
            interleaved_stereo[frame * 2u] =
                (interleaved_stereo[frame * 2u] + interleaved_stereo[frame * 2u + 1u]) * 0.5f;
        }
        gp100_pitch_shifter_voices(&octaver->shifter, interleaved_stereo, high, low, run);
        for (frame = 0u; frame < run; ++frame) {
            float output;

            octaver->low_mix += KNOB_SMOOTHING * (octaver->target_low_mix - octaver->low_mix);
            octaver->high_mix += KNOB_SMOOTHING * (octaver->target_high_mix - octaver->high_mix);
            octaver->dry_mix += KNOB_SMOOTHING * (octaver->target_dry_mix - octaver->dry_mix);
            output = low[frame] * octaver->low_mix + high[frame] * octaver->high_mix +
                     interleaved_stereo[frame * 2u] * octaver->dry_mix;
            interleaved_stereo[frame * 2u] = output;
            interleaved_stereo[frame * 2u + 1u] = output;
        }
        interleaved_stereo += run * 2u;
        frame_count -= run;
    }
    return true;
}
