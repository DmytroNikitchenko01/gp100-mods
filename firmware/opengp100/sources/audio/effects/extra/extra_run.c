#include "audio/effects/extra/extra_run.h"

#include "audio/effects/effect_catalog.h"

#include <string.h>

#define CHUNK_FRAMES 64u

typedef struct family_state {
    void *state;
    bool *loaded;
    uint16_t *algorithm;
} family_state_t;

static family_state_t state_of(gp100_effect_processor_t *processor, gp100_effect_family_t family)
{
    switch (family) {
    case GP100_EFFECT_PRE_FX:
        return (family_state_t){processor->pre_fx, &processor->pre_fx_loaded, &processor->pre_fx_algorithm};
    case GP100_EFFECT_DISTORTION:
        return (family_state_t){processor->distortion, &processor->distortion_loaded, &processor->distortion_algorithm};
    case GP100_EFFECT_MODULATION:
        return (family_state_t){processor->modulation, &processor->modulation_loaded, &processor->modulation_algorithm};
    case GP100_EFFECT_DELAY:
        return (family_state_t){processor->delay, &processor->delay_loaded, &processor->delay_algorithm};
    case GP100_EFFECT_REVERB:
        return (family_state_t){processor->reverb, &processor->reverb_loaded, &processor->reverb_algorithm};
    default:
        return (family_state_t){NULL, NULL, NULL};
    }
}

void gp100_extra_restart(gp100_effect_processor_t *processor, gp100_effect_family_t family)
{
    const family_state_t at = state_of(processor, family);
    if (at.loaded != NULL) {
        *at.loaded = false;
    }
}

bool gp100_extra_trail_on(const gp100_extra_effect_t *extra, const float *stored)
{
    for (size_t i = 0u; i < extra->parameter_count; ++i) {
        if (strcmp(extra->parameters[i].name, "Trail") == 0) {
            return stored[i] >= 0.5f;
        }
    }
    return false;
}

/* A speed or time that follows the tempo, in Hz or ms. One that lies outside the knob's range moves in by octaves, so it stays in
 * step with the beat. */
static float from_tempo(const gp100_extra_parameter_t *knob, float selector, uint16_t beat_ms)
{
    const float ms = (float)beat_ms * gp100_effect_tempo_beats((size_t)(selector < 0.0f ? 0.0f : selector));
    float value = knob->unit == GP100_EXTRA_HZ ? 1000.0f / ms : ms;
    for (int i = 0; i < 8 && value > knob->maximum; ++i) {
        value *= 0.5f;
    }
    for (int i = 0; i < 8 && value < knob->minimum; ++i) {
        value *= 2.0f;
    }
    return value > knob->maximum ? knob->maximum : value < knob->minimum ? knob->minimum : value;
}

static void process(const gp100_extra_effect_t *extra, void *state, const float *knobs, float *audio, size_t frames, bool on,
                    uint16_t beat_ms)
{
    if (extra->process_beat != NULL) {
        extra->process_beat(state, knobs, audio, frames, on, beat_ms);
    } else {
        extra->process(state, knobs, audio, frames, on);
    }
}

bool gp100_extra_run(gp100_effect_processor_t *processor, gp100_effect_family_t family,
                     const gp100_effect_slot_state_t *slot, const gp100_extra_effect_t *extra, const float *stored,
                     float *interleaved_stereo, size_t frame_count, bool prepare_only, bool initialize)
{
    const family_state_t at = state_of(processor, family);
    float knobs[GP100_EXTRA_MAX_PARAMETERS];

    if (at.state == NULL) {
        return false;
    }
    for (size_t i = 0u; i < extra->parameter_count; ++i) {
        const gp100_extra_parameter_t *knob = &extra->parameters[i];
        const float value = stored[i];
        knobs[i] = knob->sync != 0u && stored[knob->sync - 1u] >= 0.5f
            ? from_tempo(knob, value, processor->tempo_period_ms)
            : value > knob->maximum ? knob->maximum : value >= knob->minimum ? value : knob->minimum;
    }
    if (initialize || !*at.loaded || *at.algorithm != slot->algorithm_index) {
        extra->reset(at.state, knobs);
        *at.algorithm = slot->algorithm_index;
        *at.loaded = true;
    }
    if (prepare_only) {
        return true;
    }
    const bool always = (extra->flags & GP100_EXTRA_ALWAYS_RUNS) != 0u;
    const bool tail = !slot->enabled && !always && gp100_extra_trail_on(extra, stored);
    if (!slot->enabled && !always && !tail) {
        return true;
    }
    while (frame_count != 0u) {
        const size_t frames = frame_count < CHUNK_FRAMES ? frame_count : CHUNK_FRAMES;
        if (tail) {
            float wet[CHUNK_FRAMES * 2u];
            for (size_t i = 0u; i < frames * 2u; ++i) {
                wet[i] = 0.0f;
            }
            process(extra, at.state, knobs, wet, frames, true, processor->tempo_period_ms);
            for (size_t i = 0u; i < frames * 2u; ++i) {
                interleaved_stereo[i] += wet[i];
            }
        } else {
            process(extra, at.state, knobs, interleaved_stereo, frames, slot->enabled, processor->tempo_period_ms);
        }
        interleaved_stereo += frames * 2u;
        frame_count -= frames;
    }
    return true;
}
