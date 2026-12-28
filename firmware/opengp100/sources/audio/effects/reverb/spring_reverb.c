#include "spring_reverb.h"
#include "reverb_fdn_internal.h"

static const gp100_reverb_fdn_profile_t spring_profile = {
    {2027u, 2239u, 2549u, 2633u},
    0.9f, 0.0f,
    0.0f, 0.0f,
    0.21371379494667053f, 0.21371379494667053f,
    0.31344690918922424f,
    1.0f,
    0.015f, 1.0f,
    false, true, true, false, false, false, false,
    {733u, 829u, 1087u, 907u}, 12.0f, 0.7f, 0.0f,
    false
};

/* The Tone knob's range is 0..100 (V2.1's rule, effect_parameter_rules.c); the shared FDN takes 0..99, so 100
 * plays as 99 instead of making every block (and a preset recall) fail. */
static uint8_t knob_tone(uint8_t value)
{
    return value == 100u ? 99u : value;
}

bool gp100_spring_reverb_reset(gp100_spring_reverb_t *reverb,
                                    uint8_t mix,
                                    uint8_t tone,
                                    uint8_t decay,
                                    bool trail)
{
    return gp100_reverb_fdn_reset(reverb, &spring_profile, mix,
                                       0u, decay, knob_tone(tone), 0, 0, trail);
}

bool gp100_spring_reverb_process(gp100_spring_reverb_t *reverb,
                                      uint8_t mix,
                                      uint8_t tone,
                                      uint8_t decay,
                                      bool trail,
                                      float *audio,
                                      size_t frames,
                                      bool enabled)
{
    return gp100_reverb_fdn_process(reverb, &spring_profile, mix,
                                         0u, decay, knob_tone(tone), 0, 0, trail,
                                         audio, frames, enabled);
}
