#include "studio_comp.h"

#include "audio/dsp/audio_pcm.h"

#include <math.h>
#include <string.h>

#define SAMPLES_PER_MS 44.1f
#define DB_PER_LOG2 6.020599913f

static float fader_gain(float db)
{
    return db <= GP100_STUDIO_COMP_MUTE_DB ? 0.0f : exp2f(db / DB_PER_LOG2);
}

static float smoothing_step(float ms)
{
    /* The time marks a 63% move toward the new gain reduction. */
    return ms <= 0.0f ? 1.0f : -expm1f(-1.0f / (ms * SAMPLES_PER_MS));
}

/* The level holds the highest peak of up to 16 ms: a half wave of the lowest string. Following the wave itself, the gain would shake within every
 * period (1.2 % distortion on a low E at the default times). A release shorter than 64 ms holds it for a quarter of that only, and with a release
 * of 0 the gain follows every sample, as asked. */
#define HOLD_LONGEST_MS 16.0f
#define HOLD_OF_RELEASE 0.25f

/* The gain after a block: one block's glide toward the target, landing on it exactly. */
static float glide(float gain, float target, float move)
{
    return fabsf(target - gain) <= move ? target : gain + (target > gain ? move : -move);
}

static void configure(gp100_studio_comp_t *comp, const float controls[])
{
    memcpy(comp->controls, controls, sizeof(comp->controls));
    comp->wet_target = fader_gain(controls[GP100_STUDIO_COMP_WET]);
    comp->dry_target = fader_gain(controls[GP100_STUDIO_COMP_DRY]);
    comp->threshold_peak = GP100_EFFECT_DSP_FULL_SCALE *
                           exp2f(controls[GP100_STUDIO_COMP_THRESHOLD] / DB_PER_LOG2);
    comp->attack_step = smoothing_step(controls[GP100_STUDIO_COMP_ATTACK]);
    comp->release_step = smoothing_step(controls[GP100_STUDIO_COMP_RELEASE]);
    comp->piece_frames = (uint32_t)(fminf(controls[GP100_STUDIO_COMP_RELEASE] * HOLD_OF_RELEASE, HOLD_LONGEST_MS) *
                                    SAMPLES_PER_MS / (float)GP100_STUDIO_COMP_PIECES);
    const float ratio = controls[GP100_STUDIO_COMP_RATIO];
    comp->ratio_slope = ratio >= GP100_STUDIO_COMP_INFINITE_RATIO
        ? 1.0f : 1.0f - 1.0f / fminf(ratio, GP100_STUDIO_COMP_MAX_RATIO);
    comp->knee_log2 = controls[GP100_STUDIO_COMP_KNEE] / DB_PER_LOG2;
}

static float target_for(const gp100_studio_comp_t *comp, float peak)
{
    if (peak <= comp->threshold_peak || comp->ratio_slope <= 0.0f) {
        return 0.0f;
    }
    /* The soft knee starts at threshold. It reaches full ratio
     * one knee width above threshold with a continuous slope. */
    const float half_knee = 0.5f * comp->knee_log2;
    const float excess = log2f(peak / comp->threshold_peak);
    return comp->ratio_slope * (excess < comp->knee_log2
        ? 0.25f / half_knee * excess * excess
        : excess - half_knee);
}

/* A piece is complete: the oldest one does not count any more. */
static void finish_piece(gp100_studio_comp_t *comp)
{
    float held = comp->piece_peak;

    for (size_t piece = 0u; piece + 1u < GP100_STUDIO_COMP_PIECES; ++piece) {
        comp->peak[piece] = comp->peak[piece + 1u];
        held = fmaxf(held, comp->peak[piece]);
    }
    comp->peak[GP100_STUDIO_COMP_PIECES - 1u] = comp->piece_peak;
    comp->piece_peak = 0.0f;
    comp->piece_position = 0u;
    if (held != comp->level) {
        comp->level = held;
        comp->target_log2 = target_for(comp, held);
    }
}

void gp100_studio_comp_reset(gp100_studio_comp_t *comp,
                             const float controls[GP100_STUDIO_COMP_CONTROL_COUNT])
{
    *comp = (gp100_studio_comp_t){0};
    configure(comp, controls);
}

void gp100_studio_comp_process(gp100_studio_comp_t *comp,
                               const float controls[GP100_STUDIO_COMP_CONTROL_COUNT],
                               float *samples, size_t frames, bool enabled)
{
    if (!enabled) {
        comp->active = false;
        comp->reduction_log2 = 0.0f;
        comp->target_log2 = comp->level = comp->piece_peak = 0.0f;
        memset(comp->peak, 0, sizeof(comp->peak));
        return;
    }
    if (frames == 0u) {
        return;
    }
    if (memcmp(comp->controls, controls, sizeof(comp->controls)) != 0) {
        configure(comp, controls);
        /* A new Wet or Dry glides there in a straight line over 20 ms instead of one block. */
        comp->wet_rate = fabsf(comp->wet_target - comp->wet_gain) * (1.0f / (float)GP100_STUDIO_COMP_GLIDE_FRAMES);
        comp->dry_rate = fabsf(comp->dry_target - comp->dry_gain) * (1.0f / (float)GP100_STUDIO_COMP_GLIDE_FRAMES);
        comp->target_log2 = target_for(comp, comp->level);
    }

    float wet = comp->active ? comp->wet_gain : comp->wet_target;
    float dry = comp->active ? comp->dry_gain : comp->dry_target;
    const float wet_end = glide(wet, comp->wet_target, comp->wet_rate * (float)frames);
    const float dry_end = glide(dry, comp->dry_target, comp->dry_rate * (float)frames);
    const float inverse_frames = 1.0f / (float)frames;
    const float wet_step = (wet_end - wet) * inverse_frames;
    const float dry_step = (dry_end - dry) * inverse_frames;
    float reduction = comp->reduction_log2;

    for (size_t frame = 0u; frame < frames; ++frame, samples += 2) {
        const float peak = fmaxf(fabsf(samples[0]), fabsf(samples[1]));
        if (comp->piece_frames == 0u) {
            comp->target_log2 = target_for(comp, peak);
        } else {
            if (comp->piece_position >= comp->piece_frames) {
                finish_piece(comp);
            }
            ++comp->piece_position;
            comp->piece_peak = fmaxf(comp->piece_peak, peak);
            if (peak > comp->level) {
                comp->level = peak;
                comp->target_log2 = target_for(comp, peak);
            }
        }
        const float target = comp->target_log2;
        const float step = target > reduction ? comp->attack_step : comp->release_step;
        reduction += step * (target - reduction);
        if (target == 0.0f && reduction < 0.000001f) {
            reduction = 0.0f;
        }
        wet += wet_step;
        dry += dry_step;
        const float gain = dry + wet * (reduction > 0.0f ? exp2f(-reduction) : 1.0f);
        samples[0] *= gain;
        samples[1] *= gain;
    }
    comp->wet_gain = wet_end;
    comp->dry_gain = dry_end;
    comp->reduction_log2 = reduction;
    comp->active = true;
}
