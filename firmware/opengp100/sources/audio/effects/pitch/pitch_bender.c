#include "pitch_bender.h"

#include <math.h>
#include <string.h>

/* P-Bend on the Pitch shifter's engine (one voice). Range moves the pitch linearly in semitones from L-Pitch (0) to
 * H-Pitch (99). The bend is smoothed once per block (time constant about 10 ms), and within the block the voice's speed
 * moves linearly to the new ratio, so an expression pedal sweep has no steps. */
#define BEND_SMOOTHING 0.135f

static bool parameters_valid(int8_t high_pitch,
                             int8_t low_pitch,
                             uint8_t wet,
                             uint8_t dry,
                             float range)
{
    return high_pitch >= 0 && high_pitch <= 12 &&
           low_pitch >= -12 && low_pitch <= 0 && wet <= 99u &&
           dry <= 99u && range >= 0.0f && range <= 99.0f;
}

static float target_semitones(int8_t high_pitch, int8_t low_pitch, float range)
{
    return (float)low_pitch + range / 99.0f * (float)(high_pitch - low_pitch);
}

static void set_mix(gp100_pitch_bender_t *bender, uint8_t wet, uint8_t dry)
{
    bender->wet_mix = (float)wet * 0.01f;
    bender->dry_mix = (float)dry * 0.01f;
}

bool gp100_pitch_bender_reset(gp100_pitch_bender_t *bender,
                                   int8_t high_pitch,
                                   int8_t low_pitch,
                                   uint8_t wet,
                                   uint8_t dry,
                                   float range)
{
    if (bender == NULL || !parameters_valid(
            high_pitch, low_pitch, wet, dry, range)) {
        return false;
    }
    memset(bender, 0, sizeof(*bender));
    bender->semitones = target_semitones(high_pitch, low_pitch, range);
    gp100_pitch_mono_reset(&bender->voice, exp2f(bender->semitones * (1.0f / 12.0f)));
    set_mix(bender, wet, dry);
    bender->configured = true;
    return true;
}

bool gp100_pitch_bender_process(gp100_pitch_bender_t *bender,
                                     int8_t high_pitch,
                                     int8_t low_pitch,
                                     uint8_t wet,
                                     uint8_t dry,
                                     float range,
                                     float *interleaved_stereo,
                                     size_t frame_count,
                                     bool enabled)
{
    float shifted[64];
    size_t done = 0u;
    size_t frame;

    if (bender == NULL || !bender->configured || !parameters_valid(
            high_pitch, low_pitch, wet, dry, range) ||
        (frame_count != 0u && interleaved_stereo == NULL) ||
        frame_count > SIZE_MAX / 2u) {
        return false;
    }
    set_mix(bender, wet, dry);
    if (!enabled) {
        /* a knob or the pedal moved while bypassed is in place, not glided to, when the block comes back */
        bender->semitones = target_semitones(high_pitch, low_pitch, range);
        bender->bypassed = true;
        return true;
    }
    if (bender->bypassed) {
        /* Switched on again: start afresh, as after a preset load. The history still holds the input from before the
         * bypass, which the voice would play first. */
        gp100_pitch_mono_reset(&bender->voice, exp2f(bender->semitones * (1.0f / 12.0f)));
        bender->bypassed = false;
    }
    bender->semitones += BEND_SMOOTHING *
        (target_semitones(high_pitch, low_pitch, range) - bender->semitones);
    while (done < frame_count) {
        size_t run = frame_count - done < 64u ? frame_count - done : 64u;
        float *audio = interleaved_stereo + done * 2u;

        gp100_pitch_mono_process(&bender->voice, exp2f(bender->semitones * (1.0f / 12.0f)), audio, shifted, run);
        for (frame = 0u; frame < run; ++frame) {
            float output = shifted[frame] * bender->wet_mix * 0.7f +
                           audio[frame * 2u] * bender->dry_mix;

            audio[frame * 2u] = output;
            audio[frame * 2u + 1u] = output;
        }
        done += run;
    }
    return true;
}
