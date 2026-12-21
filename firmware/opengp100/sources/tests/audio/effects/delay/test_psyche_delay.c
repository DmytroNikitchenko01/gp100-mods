#include "audio/effects/delay/psyche_delay.h"
#include "audio/effects/effect_catalog.h"

#include <math.h>
#include <stdbool.h>
#include <string.h>

static gp100_psyche_delay_t state;

static gp100_psyche_params_t params(void)
{
    gp100_psyche_params_t p;
    memset(&p, 0, sizeof(p));
    p.mix = 1.0f;
    p.time_ms = 100.0f;
    p.feedback = 0.5f;
    return p;
}

/* Like the audio binding: a delay's state is cleared before it is reset for a new chain. */
static bool reset_cleared(const gp100_psyche_params_t *p)
{
    memset(&state, 0, sizeof(state));
    return gp100_psyche_delay_reset(&state, p);
}

int main(void)
{
    gp100_psyche_params_t p = params();
    float audio[2];
    float peak = 0.0f;
    size_t peak_at = 0u;
    size_t frame;

    /* Bad settings are refused. */
    p.time_ms = 5.0f;
    if (gp100_psyche_delay_reset(&state, &p)) return 1;
    p = params();
    p.pitch = 13;
    if (gp100_psyche_delay_reset(&state, &p)) return 2;
    p = params();
    if (!reset_cleared(&p)) return 3;

    /* An impulse comes back after the delay time, then at half level. */
    for (frame = 0u; frame < 14000u; ++frame) {
        audio[0] = frame == 0u ? 1.0f : 0.0f;
        audio[1] = 0.0f;
        if (!gp100_psyche_delay_process(&state, &p, audio, 1u, true) ||
            !isfinite(audio[0]) || !isfinite(audio[1])) {
            return 4;
        }
        if (frame > 100u && frame < 6000u && fabsf(audio[0]) > peak) {
            peak = fabsf(audio[0]);
            peak_at = frame;
        }
        if (frame > 5000u && frame < 8000u && fabsf(audio[0]) > 0.3f) {
            return 5; /* nothing between the first two echoes */
        }
    }
    if (peak_at < 4408u || peak_at > 4412u || peak < 0.9f) return 6;

    /* Pitch shifting keeps the tail finite and the output bounded. */
    p = params();
    p.pitch = 7;
    p.detune = 0.2f;
    p.cross = 1.0f;
    p.feedback = 0.95f;
    p.reverse = true;
    p.stereo_reverse = true;
    p.spread = 0.5f;
    if (!reset_cleared(&p)) return 7;
    for (frame = 0u; frame < 200000u; ++frame) {
        audio[0] = 0.3f * sinf((float)frame * 0.05f);
        audio[1] = audio[0];
        if (!gp100_psyche_delay_process(&state, &p, audio, 1u, true) ||
            !isfinite(audio[0]) || !isfinite(audio[1]) ||
            fabsf(audio[0]) > 8.0f || fabsf(audio[1]) > 8.0f) {
            return 8;
        }
    }

    /* Off: the audio passes untouched at once, with no tail. */
    {
        static float block[64 * 2];
        for (size_t i = 0u; i < 128u; ++i) block[i] = 0.25f;
        if (!gp100_psyche_delay_process(&state, &p, block, 64u, false)) return 9;
        for (size_t i = 0u; i < 128u; ++i) {
            if (block[i] != 0.25f) return 10;
        }
        if (state.running) return 11;

        /* On again with silence in: the old echoes in the line never come back. */
        for (frame = 0u; frame < 3u * 44100u; frame += 64u) {
            memset(block, 0, sizeof(block));
            if (!gp100_psyche_delay_process(&state, &p, block, 64u, true)) return 12;
            for (size_t i = 0u; i < 128u; ++i) {
                if (block[i] != 0.0f) return 13;
            }
        }
    }

    /* After switching on, a new impulse still echoes at the delay time. */
    p = params();
    if (!reset_cleared(&p)) return 14;
    audio[0] = audio[1] = 0.0f;
    if (!gp100_psyche_delay_process(&state, &p, audio, 1u, false)) return 15;
    peak = 0.0f;
    peak_at = 0u;
    for (frame = 0u; frame < 6000u; ++frame) {
        audio[0] = frame == 100u ? 1.0f : 0.0f;
        audio[1] = 0.0f;
        if (!gp100_psyche_delay_process(&state, &p, audio, 1u, true)) return 16;
        if (frame > 200u && fabsf(audio[0]) > peak) {
            peak = fabsf(audio[0]);
            peak_at = frame;
        }
    }
    if (peak_at < 4508u || peak_at > 4512u || peak < 0.9f) return 17;

    /* Time goes up to 2 s: the echo comes back after 88200 frames. */
    p = params();
    p.time_ms = 2000.0f;
    if (!reset_cleared(&p)) return 18;
    p.time_ms = 2001.0f;
    if (gp100_psyche_delay_reset(&state, &p)) return 19;
    p.time_ms = 2000.0f;
    peak = 0.0f;
    peak_at = 0u;
    for (frame = 0u; frame < 90000u; ++frame) {
        audio[0] = frame == 0u ? 1.0f : 0.0f;
        audio[1] = 0.0f;
        if (!gp100_psyche_delay_process(&state, &p, audio, 1u, true)) return 20;
        if (frame > 100u && fabsf(audio[0]) > peak) {
            peak = fabsf(audio[0]);
            peak_at = frame;
        }
    }
    if (peak_at < 88198u || peak_at > 88202u || peak < 0.9f) return 21;

    /* Sync (parameter 10): Time becomes a note value, Tap Tempo turns it on. */
    {
        float stored[GP100_PARAMETERS_PER_FAMILY] = {0.0f};
        gp100_parameter_rule_t rule;
        uint16_t changed = 0u;
        char text[16];

        if (gp100_effect_parameter_count(GP100_EFFECT_DELAY, GP100_DELAY_PSYCHE) != 10u) return 22;
        if (!gp100_effect_parameter_rule(GP100_EFFECT_DELAY, GP100_DELAY_PSYCHE, 1u, stored, &rule) ||
            rule.maximum != 2000.0f) return 23;
        stored[1] = 400.0f;
        if (!gp100_effect_apply_parameter_change(GP100_EFFECT_DELAY, GP100_DELAY_PSYCHE, 9u, 1.0f,
                                                 stored, &changed) ||
            stored[9] != 1.0f || stored[1] != 4.0f) return 24;
        if (gp100_effect_format_parameter_value(GP100_EFFECT_DELAY, GP100_DELAY_PSYCHE, 1u, 7.0f,
                                                stored, text, sizeof(text)) < 0 ||
            strcmp(text, "1/8") != 0) return 25;
        if ((gp100_effect_tempo_sync_selector_slots(GP100_EFFECT_DELAY, GP100_DELAY_PSYCHE) &
             (1u << 9)) == 0u) return 26;
        if (gp100_effect_format_parameter_value(GP100_EFFECT_DELAY, GP100_DELAY_PSYCHE, 9u, 1.0f,
                                                stored, text, sizeof(text)) < 0) return 27;
    }
    return 0;
}
