#include "clear_sky_reverb.h"
#include "reverb_fdn_internal.h"

static const gp100_reverb_fdn_profile_t clear_sky_profile = {
    {2048u, 2187u, 2401u, 3125u},
    0.4f, 0.5f,
    -0.25f, 0.025f,
    0.21371379494667053f, 0.05129130929708481f,
    0.7123792767524719f,
    0.9f,
    0.1f, 0.5f,
    false, false, false, false, false, false, false,
    {1277u, 1381u, 1511u, 1931u}, 12.0f, 0.7f, 0.0f,
    false
};

bool gp100_clear_sky_reverb_reset(
    gp100_clear_sky_reverb_t *reverb,
    uint8_t mix,
    uint8_t decay,
    bool trail)
{
    return gp100_reverb_fdn_reset(reverb, &clear_sky_profile, mix,
                                       75u, decay, 0u, 0, 0, trail);
}

bool gp100_clear_sky_reverb_process(
    gp100_clear_sky_reverb_t *reverb,
    uint8_t mix,
    uint8_t decay,
    bool trail,
    float *audio,
    size_t frames,
    bool enabled)
{
    return gp100_reverb_fdn_process(reverb, &clear_sky_profile, mix,
                                         75u, decay, 0u, 0, 0, trail,
                                         audio, frames, enabled);
}
