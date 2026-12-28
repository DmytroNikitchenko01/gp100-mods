#include "output_limiter.h"

#include <math.h>

#define PEAK_QUEUE_SIZE (GP100_LIMITER_WINDOW_FRAMES + 1u)

void gp100_output_limiter_configure(gp100_output_limiter_config_t *config,
                                   bool enabled, int16_t threshold_db,
                                   int16_t ceiling_db, int16_t release_db_per_sec,
                                   float full_scale)
{
    if (!enabled) {
        config->enabled = false;
        return;
    }
    if (config->enabled && config->threshold_db == threshold_db &&
        config->ceiling_db == ceiling_db &&
        config->release_db_per_sec == release_db_per_sec &&
        config->full_scale == full_scale) {
        return;
    }
    const float threshold = powf(10.0f, (float)threshold_db / 20.0f);
    const float ceiling = powf(10.0f, (float)ceiling_db / 20.0f);
    config->threshold = threshold * full_scale;
    config->ceiling = ceiling * full_scale;
    config->makeup = ceiling / threshold;
    config->release_multiplier =
        powf(10.0f, (float)release_db_per_sec / (20.0f * GP100_LIMITER_SAMPLE_RATE));
    config->threshold_db = threshold_db;
    config->ceiling_db = ceiling_db;
    config->release_db_per_sec = release_db_per_sec;
    config->full_scale = full_scale;
    config->enabled = true;
}

static float stereo_peak(float left, float right)
{
    left = fabsf(left);
    right = fabsf(right);
    return left > right ? left : right;
}

/* Keep a monotonic queue so tracking the largest peak in the window does
 * not require rescanning the delay line for each stereo frame. */
static float window_peak(gp100_output_limiter_t *limiter, float peak)
{
    unsigned head = limiter->peak_head;
    unsigned tail = limiter->peak_tail;
    const uint32_t frame = limiter->frame++;

    if (head != tail &&
        frame - limiter->peaks[head].frame > GP100_LIMITER_LOOKAHEAD_FRAMES) {
        head = (head + 1u) % PEAK_QUEUE_SIZE;
    }
    while (head != tail) {
        const unsigned previous = (tail + PEAK_QUEUE_SIZE - 1u) % PEAK_QUEUE_SIZE;
        if (limiter->peaks[previous].level > peak) {
            break;
        }
        tail = previous;
    }
    limiter->peaks[tail] = (gp100_output_limiter_peak_t){peak, frame};
    limiter->peak_head = head;
    limiter->peak_tail = (tail + 1u) % PEAK_QUEUE_SIZE;
    return limiter->peaks[head].level;
}

static float clamp_sample(float sample, float ceiling)
{
    return sample > ceiling ? ceiling : sample < -ceiling ? -ceiling : sample;
}

/* Scales a pair under the ceiling, keeping the ratio of the two channels. */
static void keep_ceiling(float *left, float *right, float ceiling)
{
    const float peak = stereo_peak(*left, *right);
    if (peak > ceiling) {
        const float ceiling_gain = ceiling / peak;
        *left *= ceiling_gain;
        *right *= ceiling_gain;
    }
    *left = clamp_sample(*left, ceiling);
    *right = clamp_sample(*right, ceiling);
}

static float finite_sample(float sample)
{
    return isfinite(sample) ? sample : 0.0f;
}

static void delay_stereo(gp100_output_limiter_t *limiter, float left, float right)
{
    const unsigned position = limiter->position;
    limiter->delay[position][0] = left;
    limiter->delay[position][1] = right;
    limiter->position = (position + 1u) % GP100_LIMITER_WINDOW_FRAMES;
}

void gp100_output_limiter_process(gp100_output_limiter_t *limiter,
                                 const gp100_output_limiter_config_t *config,
                                 float *samples, size_t frames)
{
    if (!config->enabled && !limiter->active) {
        /* Leave the live signal untouched and keep history for a quiet toggle. */
        for (size_t frame = 0u; frame < frames; ++frame, samples += 2) {
            delay_stereo(limiter, finite_sample(samples[0]), finite_sample(samples[1]));
        }
        limiter->bypass_history = true;
        return;
    }
    if (!limiter->active) {
        limiter->peak_head = 0u;
        limiter->peak_tail = 0u;
        /* Switched on while the guitar sounds, it starts with the gain that this loudness needs. From 1 it would come in with the
         * full makeup and nothing taken off: a burst at the ceiling. */
        float loudest = 0.0f;
        if (limiter->bypass_history) {
            for (size_t i = 0u; i < GP100_LIMITER_WINDOW_FRAMES; ++i) {
                loudest = fmaxf(loudest, stereo_peak(limiter->delay[i][0], limiter->delay[i][1]));
            }
        }
        limiter->gain = loudest > config->threshold ? config->threshold / loudest : 1.0f;
        for (size_t i = 0u; i < GP100_LIMITER_WINDOW_FRAMES; ++i) {
            limiter->gain_history[i] = limiter->gain;
        }
        limiter->gain_sum = (double)GP100_LIMITER_WINDOW_FRAMES * limiter->gain;
        limiter->hold_frames = loudest > config->threshold ? GP100_LIMITER_HOLD_FRAMES : 0u;
        limiter->threshold = limiter->threshold_target = config->threshold;
        limiter->ceiling = limiter->ceiling_target = config->ceiling;
        limiter->makeup = config->makeup;
        limiter->glide_frames = 0u;
        limiter->wet_frames = limiter->bypass_history ? 0u : GP100_LIMITER_LOOKAHEAD_FRAMES;
        limiter->active = true;
    }

    /* A new Threshold or Ceiling glides there in equal steps of dB instead of stepping, so turning a knob does not
     * click (in a straight line the first sample from -60 dB up would already be the click). While it glides, the makeup gain is the ratio of the two (one division per frame), so limited peaks
     * stay on the gliding ceiling; at the end everything lands exactly on the config's values. */
    if (config->threshold != limiter->threshold_target || config->ceiling != limiter->ceiling_target) {
        limiter->threshold_target = config->threshold;
        limiter->ceiling_target = config->ceiling;
        limiter->threshold_step =
            powf(config->threshold / limiter->threshold, 1.0f / (float)GP100_LIMITER_GLIDE_FRAMES);
        limiter->ceiling_step =
            powf(config->ceiling / limiter->ceiling, 1.0f / (float)GP100_LIMITER_GLIDE_FRAMES);
        limiter->glide_frames = GP100_LIMITER_GLIDE_FRAMES;
    }
    /* Locals, so that the stores to samples do not reload them every frame. */
    float threshold = limiter->threshold;
    float ceiling = limiter->ceiling;
    float makeup = limiter->makeup;
    unsigned glide_frames = limiter->glide_frames;

    for (size_t frame = 0u; frame < frames; ++frame, samples += 2) {
        const float left = finite_sample(samples[0]);
        const float right = finite_sample(samples[1]);
        const float peak = window_peak(limiter, stereo_peak(left, right));
        if (glide_frames != 0u) {
            if (--glide_frames == 0u) {
                threshold = limiter->threshold_target;
                ceiling = limiter->ceiling_target;
                makeup = config->makeup;
            } else {
                threshold *= limiter->threshold_step;
                ceiling *= limiter->ceiling_step;
                makeup = ceiling / threshold;
            }
        }
        const float required_gain = peak > threshold
            ? threshold / peak : 1.0f;
        /* After a peak the gain waits for the next half wave before it rises. Rising in between, it followed the
         * wave itself: a low note came out with odd harmonics, the more the faster the release. */
        if (required_gain <= limiter->gain) {
            limiter->gain = required_gain;
            limiter->hold_frames = GP100_LIMITER_HOLD_FRAMES;
        } else if (required_gain < 1.0f && required_gain <= limiter->gain * 1.001f) {
            limiter->hold_frames = GP100_LIMITER_HOLD_FRAMES; /* as high a peak, sampled beside its top */
        } else if (limiter->hold_frames != 0u) {
            --limiter->hold_frames;
        } else {
            const float released_gain = limiter->gain * config->release_multiplier;
            limiter->gain = required_gain < released_gain ? required_gain : released_gain;
        }

        /* Every gain in this moving average saw the delayed frame in its
         * peak window. Averaging gives a smooth attack without overshoot. */
        const unsigned position = limiter->position;
        limiter->gain_sum += (double)limiter->gain - limiter->gain_history[position];
        limiter->gain_history[position] = limiter->gain;
        delay_stereo(limiter, left, right);

        /* Without limiting the window holds only gains of exactly 1.0 and their sum is exact: then the average
         * is 1 and the double division (about 29 cycles) is skipped. */
        const float gain = limiter->gain_sum == (double)GP100_LIMITER_WINDOW_FRAMES
            ? makeup
            : makeup * (float)(limiter->gain_sum / GP100_LIMITER_WINDOW_FRAMES);
        float output_left = limiter->delay[limiter->position][0] * gain;
        float output_right = limiter->delay[limiter->position][1] * gain;

        if (config->enabled) {
            if (limiter->wet_frames < GP100_LIMITER_LOOKAHEAD_FRAMES) {
                ++limiter->wet_frames;
            }
            /* Enforce the ceiling (the gliding one) during a toggle or live settings change, when the smoothing window can
             * contain gains from the previous settings. Before the fade below, not after it: holding the untouched signal,
             * still in it, under a low ceiling at once would be a click. */
            keep_ceiling(&output_left, &output_right, ceiling);
        } else if (limiter->wet_frames != 0u) {
            --limiter->wet_frames;
            /* Switching off, the wet part keeps the ceiling while it fades: after a lower Threshold its makeup
             * runs ahead of the averaged gain, and nothing below limits the sum. */
            keep_ceiling(&output_left, &output_right, ceiling);
        }
        if (limiter->wet_frames < GP100_LIMITER_LOOKAHEAD_FRAMES) {
            const float done = (float)limiter->wet_frames / GP100_LIMITER_LOOKAHEAD_FRAMES;
            const float wet = done * done * (3.0f - 2.0f * done);   /* no corner at either end */
            output_left = left + (output_left - left) * wet;
            output_right = right + (output_right - right) * wet;
        }

        samples[0] = output_left;
        samples[1] = output_right;
    }
    limiter->threshold = threshold;
    limiter->ceiling = ceiling;
    limiter->makeup = makeup;
    limiter->glide_frames = glide_frames;
    if (!config->enabled && limiter->wet_frames == 0u) {
        limiter->active = false;
        limiter->bypass_history = true;
    }
}
