#include "c_wah2.h"

#include <math.h>
#include <string.h>

/*
 * A Cry Baby style wah, checked against reference output (see the notes).
 *
 * Signal flow (each stage one sample behind the previous, as in the original):
 *   y0 = 1st-order high-pass at 3428 Hz of x
 *   s2 = x + hp_mix * y0                       treble lift that grows with the pedal
 *   y2 = band-pass 3428 Hz, Q = notch_q (s2)
 *   s3 = s2 + notch_mix * y2                   notch_mix is about -0.9: takes most of that band out again
 *   y3 = band-pass at the pedal frequency (462..2217 Hz), Q = 9.8 (heel) .. 3.2 (toe)
 *   out = dry * s3 + wet_gain * y3
 * All filters are bilinear (prewarped at 3428 Hz). A new pedal value ramps the controls linearly over 20 ms.
 */

#define SAMPLE_RATE 44100.0f
#define FIXED_W 21536.875f          /* 3427.7 Hz in rad/s */
#define TWO_PI 6.28318548f

static float db_to_gain(float db) { return exp2f(db * 0.166096404f); }        /* 10^(db/20) */
static float midi_to_hz(float note) { return 440.0f * exp2f((note - 69.0f) / 12.0f); }

static void set_targets(gp100_c_wah2_t *w, float p)
{
    const float p2 = p * p;
    const float q = p - 1.0f;
    const float notch_db = p2 * -15.4137001f - 16.9186001f;

    w->target[0] = p2 * 9.29209995f + 0.707899988f - 1.0f;
    w->target[1] = (0.115914389f - q * q * q * q * 0.0489118546f) * 2.0f;
    w->target[2] = db_to_gain(notch_db) - 1.0f;
    w->target[3] = (p2 * p2 * 2.94149995f + 2.9851861f) * 2.0f;
    w->target[4] = midi_to_hz(p * 27.1699982f + 69.8300018f) * TWO_PI;
    w->target[5] = 1.0f / (p * 0.21074f + 0.10227f);
    w->target[6] = db_to_gain(notch_db + 10.6400003f) * 0.754499972f;
    w->target[7] = 1.0f;
}

static void start_ramp(gp100_c_wah2_t *w)
{
    const float rate = 1.0f / (float)GP100_C_WAH2_RAMP_FRAMES;
    bool moving = false;

    for (size_t i = 0u; i < 8u; ++i) {
        w->step[i] = (w->target[i] - w->current[i]) * rate;
        if ((double)(w->step[i] * w->step[i]) < 1e-15) {
            w->step[i] = 0.0f;
            w->current[i] = w->target[i];
        } else {
            moving = true;
        }
    }
    w->ramp_frames = moving ? GP100_C_WAH2_RAMP_FRAMES : 0u;
    w->coefficients_dirty = true;
}

static void update_coefficients(gp100_c_wah2_t *w)
{
    const float *c = w->current;
    float t2, t3;

    w->sq[1] = c[4] * c[4];
    w->b[3] = c[4] * w->k;
    t2 = (w->sq[2] + w->sq[0]) * c[6];
    t3 = (w->sq[0] + w->sq[1]) * c[5];
    w->a1[2] = (w->sq[3] + w->sq[2]) * c[6] * -2.0f;
    w->a1[3] = (w->sq[1] + w->sq[3]) * c[5] * -2.0f;
    w->norm[2] = 1.0f / (t2 + w->b[2]);
    w->norm[3] = 1.0f / (t3 + w->b[3]);
    w->a2[2] = w->b[2] - t2;
    w->a2[3] = w->b[3] - t3;
}

void gp100_c_wah2_reset(gp100_c_wah2_t *w, float range)
{
    const float k = FIXED_W * (cosf(FIXED_W / (2.0f * SAMPLE_RATE)) /
                               sinf(FIXED_W / (2.0f * SAMPLE_RATE)));
    float p;

    memset(w, 0, sizeof(*w));
    w->k = k;
    w->sq[0] = k * k;
    w->sq[2] = FIXED_W * FIXED_W;
    w->sq[3] = -(k * k);
    w->b[0] = k / (k + FIXED_W);
    w->a1[0] = (k - FIXED_W) / (k + FIXED_W);
    w->norm[0] = 1.0f;
    w->norm[1] = 1.0f;
    w->b[2] = FIXED_W * k;
    p = range < 0.0f ? 0.0f : range > 99.0f ? 1.0f : range / 99.0f;
    set_targets(w, p);
    memcpy(w->current, w->target, sizeof(w->current));
    w->pedal = range;
    update_coefficients(w);
}

void gp100_c_wah2_process(gp100_c_wah2_t *w, float range, float volume,
                          float *audio, size_t frames, bool enabled)
{
    const float target_gain = (volume < 0.0f ? 0.0f : volume) * (1.0f / 50.0f);
    float gain;
    float gain_step;

    if (!enabled) {
        /* off: a VOL moved now is in place when it comes on (that block starts on it, as after a reset); so is a
         * Range moved now or still ramping (the first frame on jumps to the target) */
        w->gain_set = false;
        if (range != w->pedal) {
            w->pedal = range;
            set_targets(w, range < 0.0f ? 0.0f : range > 99.0f ? 1.0f : range / 99.0f);
            w->coefficients_dirty = true;
        }
        w->ramp_frames = 0u;
        return;
    }
    /* A new VOL glides there in a straight line over 20 ms, like Range (the first block after a reset starts on
     * it). */
    if (!w->gain_set || target_gain != w->gain_target) {
        w->gain_rate = fabsf(target_gain - w->gain) * (1.0f / (float)GP100_C_WAH2_RAMP_FRAMES);
        if (!w->gain_set) {
            w->gain = target_gain;
            w->gain_set = true;
        }
        w->gain_target = target_gain;
    }
    gain = w->gain;
    gain_step = 0.0f;
    if (gain != target_gain && frames != 0u) {
        const float move = w->gain_rate * (float)frames;

        w->gain = fabsf(target_gain - gain) <= move ? target_gain
                  : gain + (target_gain > gain ? move : -move);
        gain_step = (w->gain - gain) / (float)frames;
    }
    if (range != w->pedal) {
        w->pedal = range;
        set_targets(w, range < 0.0f ? 0.0f : range > 99.0f ? 1.0f : range / 99.0f);
        start_ramp(w);
    }
    for (size_t f = 0u; f < frames; ++f) {
        float y[4];
        const float x = (audio[2u * f] + audio[2u * f + 1u]) * 0.5f;

        if (w->coefficients_dirty) {
            /* Every sample of the ramp moves the controls one step; then one last update at the target. */
            if (w->ramp_frames > 0u) {
                for (size_t i = 0u; i < 8u; ++i) {
                    w->current[i] += w->step[i];
                }
                --w->ramp_frames;
            } else {
                memcpy(w->current, w->target, sizeof(w->current));
                memset(w->step, 0, sizeof(w->step));
                w->coefficients_dirty = false;
            }
            update_coefficients(w);
        }
        w->in[0] = x;
        w->in1[0] = x;
        for (size_t k = 0u; k < 4u; ++k) {
            if (k == 1u) {
                continue;
            }
            y[k] = ((w->in[k] - w->in2[k]) * w->b[k] + w->out1[k] * w->a1[k] +
                    w->a2[k] * w->out2[k]) * w->norm[k];
            w->out2[k] = w->out1[k];
            w->out1[k] = y[k];
            w->in2[k] = w->in1[k];
            w->in1[k] = w->in[k];
        }
        {
            const float s2 = w->in[2];
            const float wet = y[3] * w->current[3] + w->current[1] * w->in[3];

            gain += gain_step;
            w->in[2] = y[0] * w->current[0] + x;
            w->in[3] = y[2] * w->current[2] + s2;
            audio[2u * f] = wet * gain;
            audio[2u * f + 1u] = wet * gain;
        }
    }
}
