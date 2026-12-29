#include "mod_verb_reverb.h"
#include "reverb_fdn_internal.h"

static const gp100_reverb_fdn_profile_t mod_verb_profile = {
    {2048u, 2187u, 2401u, 3125u},
    0.45f, 0.5f,
    0.0f, 0.0f,
    0.21371379494667053f, 0.05699034407734871f,
    0.42742758989334106f,
    0.95f,
    0.05f, 1.0f,
    false, false, false, true, true, false, false,
    {1277u, 1381u, 1511u, 1931u}, 24.0f, 1.0f, 0.0f,
    true
};

bool gp100_mod_verb_reverb_reset(
    gp100_mod_verb_reverb_t *reverb,
    uint8_t mix,
    uint8_t predelay,
    uint8_t decay,
    int8_t lo_end,
    int8_t hi_end,
    bool trail)
{
    return gp100_reverb_fdn_reset(reverb, &mod_verb_profile, mix,
                                       predelay, decay, 0u, lo_end,
                                       hi_end, trail);
}

bool gp100_mod_verb_reverb_process(
    gp100_mod_verb_reverb_t *reverb,
    uint8_t mix,
    uint8_t predelay,
    uint8_t decay,
    int8_t lo_end,
    int8_t hi_end,
    bool trail,
    float *audio,
    size_t frames,
    bool enabled)
{
    return gp100_reverb_fdn_process(reverb, &mod_verb_profile, mix,
                                         predelay, decay, 0u, lo_end,
                                         hi_end, trail, audio, frames,
                                         enabled);
}
