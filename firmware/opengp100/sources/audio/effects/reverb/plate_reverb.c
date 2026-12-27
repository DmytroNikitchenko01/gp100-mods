#include "plate_reverb.h"
#include "reverb_fdn_internal.h"

static const gp100_reverb_fdn_profile_t plate_profile = {
    {2048u, 2401u, 3125u, 3481u},
    0.55f, 0.4f,
    0.0f, 0.0f,
    0.1727f, 0.0f,
    1.111311674118042f,
    0.9f,
    0.015f, 1.0f,
    true, false, false, false, false, false, false,
    {1277u, 1511u, 1931u, 2129u}, 8.0f, 0.7f, 0.7f,
    false
};

/* The Decay knob's range is 0..100 (V2.1's rule, effect_parameter_rules.c); the shared FDN takes 0..99, so 100
 * plays as 99 instead of making every block (and a preset recall) fail. */
static uint8_t knob_decay(uint8_t value)
{
    return value == 100u ? 99u : value;
}

bool gp100_plate_reverb_reset(gp100_plate_reverb_t *reverb,
                                   uint8_t mix,
                                   uint8_t decay,
                                   uint8_t damping,
                                   bool trail)
{
    return gp100_reverb_fdn_reset(reverb, &plate_profile, mix,
                                       50u, knob_decay(decay), damping, 0, 0, trail);
}

bool gp100_plate_reverb_process(gp100_plate_reverb_t *reverb,
                                     uint8_t mix,
                                     uint8_t decay,
                                     uint8_t damping,
                                     bool trail,
                                     float *audio,
                                     size_t frames,
                                     bool enabled)
{
    return gp100_reverb_fdn_process(reverb, &plate_profile, mix,
                                         50u, knob_decay(decay), damping, 0, 0, trail,
                                         audio, frames, enabled);
}
