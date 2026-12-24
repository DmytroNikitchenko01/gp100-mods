#include "rotary.h"

#include <math.h>
#include <string.h>

/*
 * A rotating speaker, checked against reference output (see the notes).
 *
 * (L+R)/2 goes through a small crossover: the top part feeds the horn line, the bottom part the drum line.
 * Each rotor is read by two microphones (A, B = A + Spread) through two paths each (direct and reflection):
 * the delay (Doppler), the level (Distance) and, for the horn, a resonant low-pass follow one rotor angle
 * from a skewed 128-step sine. The rotor speed glides to the Slow or Fast speed (Accel); a Slow speed of 0
 * parks the rotor. The original runs at 44.1 kHz, so the constants below are for 44.1 kHz.
 */

#define SAMPLES_PER_MS 44.1000023f
#define MASK (GP100_ROTARY_LINE - 1u)
#define RAMP_BLOCKS 14
#define RAMP_RATE 0.00111607148f            /* 1 / (14 blocks * 64 frames): 20 ms */
#define TICK_STEP 0.159847617f              /* 110.145 Hz LFO updates, in 64-frame blocks */
#define LFO_INTERP 0.00250250008f           /* 1.001 / 400 frames */
#define STEPS_PER_HZ 1.16210449f            /* 128 table steps / 110.145 Hz */

static const float rotor_table[128] = {
    0.146632135f, 0.0999835208f, 0.0527137779f, 0.00490486622f, -0.0433561318f, -0.0919766203f,
    -0.140858054f, -0.189895496f, -0.238977104f, -0.287983656f, -0.336787969f, -0.385254443f,
    -0.433238417f, -0.480585843f, -0.52713275f, -0.572704971f, -0.617118061f, -0.660177231f,
    -0.701677918f, -0.741406262f, -0.779140651f, -0.814653218f, -0.847712636f, -0.878086805f,
    -0.905547202f, -0.929873168f, -0.950857103f, -0.968310237f, -0.982068062f, -0.991995871f,
    -0.997993767f, -1.0f, -0.997993767f, -0.991995871f, -0.982068062f, -0.968310237f,
    -0.950857103f, -0.929873168f, -0.905547202f, -0.878086805f, -0.847712636f, -0.814653218f,
    -0.779140651f, -0.741406262f, -0.701677918f, -0.660177231f, -0.617118061f, -0.572704971f,
    -0.52713275f, -0.480585843f, -0.433238417f, -0.385254443f, -0.336787969f, -0.287983656f,
    -0.238977104f, -0.189895496f, -0.140858054f, -0.0919766203f, -0.0433561318f, 0.00490486622f,
    0.0527137779f, 0.0999835208f, 0.146632135f, 0.192582399f, 0.237761557f, 0.282100946f,
    0.325535774f, 0.368004799f, 0.409450263f, 0.449817508f, 0.489054918f, 0.527113676f,
    0.563947678f, 0.599513471f, 0.63376987f, 0.66667825f, 0.698202074f, 0.728307068f,
    0.756960988f, 0.784133673f, 0.809796929f, 0.833924472f, 0.856491864f, 0.877476573f,
    0.896857798f, 0.914616585f, 0.930735528f, 0.945199192f, 0.957993686f, 0.969106734f,
    0.978527904f, 0.986248195f, 0.992260396f, 0.996558845f, 0.999139488f, 1.0f,
    0.999139488f, 0.996558845f, 0.992260396f, 0.986248195f, 0.978527904f, 0.969106734f,
    0.957993686f, 0.945199192f, 0.930735528f, 0.914616585f, 0.896857798f, 0.877476573f,
    0.856491864f, 0.833924472f, 0.809796929f, 0.784133673f, 0.756960988f, 0.728307068f,
    0.698202074f, 0.66667825f, 0.63376987f, 0.599513471f, 0.563947678f, 0.527113676f,
    0.489054918f, 0.449817508f, 0.409450263f, 0.368004799f, 0.325535774f, 0.282100946f,
    0.237761557f, 0.192582399f
};

/* Crossover (values at 44.1 kHz): lane 1 is only a one-sample register. */
static const float xg[4] = {0.979342103f, 0.0f, 0.590829968f, 0.784410775f};
static const float xh[4] = {0.10481374f, 0.0f, 0.273055524f, 0.0340968892f};
/* Horn lane low-pass: base and LFO coefficients (2800/2350 Hz and 840/705 Hz in rad/sample). */
static const float hf_base[4] = {0.398920655f, 0.334808409f, 0.398920655f, 0.334808409f};
static const float hf_lfo[4] = {0.119676203f, 0.100442521f, 0.119676203f, 0.100442521f};
static const float horn_ms[4] = {0.44f, 1.53999996f, 0.44f, 1.53999996f};
static const float drum_ms[4] = {0.400000006f, 1.62000012f, 0.400000006f, 1.62000012f};
static const float lane_sign[4] = {1.0f, -1.0f, 1.0f, -1.0f};

static float midi_to_hz(float note) { return 440.0f * exp2f((note - 69.0f) / 12.0f); }

static float table_at(float position)
{
    const int i = (int)position;
    const int j = i + 1 > 127 ? i - 127 : i + 1;
    return (rotor_table[j] - rotor_table[i]) * (position - (float)i) + rotor_table[i];
}

static float clamp01(float v) { return v < 0.0f ? 0.0f : v > 1.0f ? 1.0f : v; }

/* Setters: each runs only when its control changes. */
static void apply(gp100_rotary_t *r, const gp100_rotary_params_t *p, bool all)
{
    gp100_rotary_params_t *a = &r->applied;
    const bool speeds = all || p->fast != a->fast || p->horn_slow != a->horn_slow ||
                        p->horn_fast != a->horn_fast || p->drum_slow != a->drum_slow ||
                        p->drum_fast != a->drum_fast;

    if (speeds) {
        r->trbl_slow_hz = clamp01(p->horn_slow) * 1.44000006f;
        r->trbl_fast_hz = clamp01(p->horn_fast) * 10.3600006f + 1.44000006f;
        r->bass_slow_hz = clamp01(p->drum_slow) * 1.44000006f;
        r->bass_fast_hz = clamp01(p->drum_fast) * 9.55999947f + 1.44000006f;
        r->trbl_target = p->fast ? r->trbl_fast_hz : r->trbl_slow_hz;
        r->bass_target = p->fast ? r->bass_fast_hz : r->bass_slow_hz;
    }
    if (all || p->accel != a->accel) {
        const float v = clamp01(p->accel);
        r->trbl_accel = midi_to_hz(v * 90.0f - 90.0f) * 0.0570429899f;
        r->bass_accel = midi_to_hz(v * 90.0f - 121.0f) * 0.0570429899f;
    }
    if (all || p->spread != a->spread) {
        r->trbl_spread = clamp01(p->spread) * 64.0f;
        r->bass_spread = r->trbl_spread;
    }
    if (all || p->balance != a->balance || p->distance != a->distance) {
        r->balance = clamp01(p->balance);
        r->dist = 1.0f - clamp01(p->distance);
        r->gain_counter = 0;
    }
    if (all || p->mix != a->mix) {
        r->wet_target = clamp01(p->mix);
        r->wet_changed = true;
    }
    *a = *p;
}

__attribute__((cold)) void gp100_rotary_reset(gp100_rotary_t *r, const gp100_rotary_params_t *p)
{
    memset(r, 0, sizeof(*r));
    r->pan = 0.5f;
    r->tick_acc = 1.0f;
    apply(r, p, true);
    /* Enable without fade: the wet level starts at its value; the lane gains fade in over 20 ms. */
    r->wet = r->wet_target;
    r->wet_changed = false;
}

static void control_tick(gp100_rotary_t *r)
{
    const float rate = RAMP_RATE;
    float acc;

    if (!r->wet_changed) {
        if (--r->wet_counter == 0) {
            r->wet = r->wet_target;
            r->wet_step = 0.0f;
        }
    } else {
        const float step = (r->wet_target - r->wet) * rate;

        r->wet_changed = false;
        r->wet_step = step;
        if ((double)(step * step) < 1e-15) {
            r->wet_step = 0.0f;
            r->wet = r->wet_target;
        }
        if (step * step > 0.0f) {
            r->wet_counter = RAMP_BLOCKS;
        }
    }
    if (r->gain_counter < 1) {
        const float t0 = r->tg[0], t2 = r->tg[2], b0 = r->bg[0], b2 = r->bg[2];
        const float bal = r->balance, pan = r->pan, d = r->dist;

        r->gain_counter = RAMP_BLOCKS;
        r->tg_step[0] = ((1.0f - pan) * bal * 1.26531994f - t0) * rate;
        r->tg_step[2] = (bal * pan * 1.26531994f - t2) * rate;
        r->tg_step[1] = (t2 * 0.400000006f - r->tg[1]) * rate;
        r->tg_step[3] = (t0 * 0.400000006f - r->tg[3]) * rate;
        r->bg_step[0] = (float)(((double)(1.0f - bal) * (double)pan * 0.58492000298976876 - (double)b0) *
                                (double)rate);
        r->bg_step[2] = (float)(((double)(1.0f - pan) * (double)(1.0f - bal) * 0.58492000298976876 -
                                 (double)b2) * (double)rate);
        r->bg_step[1] = (b2 * 0.400000006f - r->bg[1]) * rate;
        r->bg_step[3] = (b0 * 0.400000006f - r->bg[3]) * rate;
        r->tm_step[0] = (t0 * d - r->tm[0]) * rate;
        r->tm_step[2] = (t2 * d - r->tm[2]) * rate;
        r->tm_step[1] = (-(r->tg[1] * d) - r->tm[1]) * rate;
        r->tm_step[3] = (-(r->tg[3] * d) - r->tm[3]) * rate;
        r->bm_step[0] = (b0 * d - r->bm[0]) * rate;
        r->bm_step[2] = (b2 * d - r->bm[2]) * rate;
        r->bm_step[1] = (-(r->bg[1] * d) - r->bm[1]) * rate;
        r->bm_step[3] = (-(r->bg[3] * d) - r->bm[3]) * rate;
    } else {
        --r->gain_counter;
    }
    acc = r->tick_acc - TICK_STEP;
    r->tick_acc = acc;
    if (acc < 0.0f) {
        float bspd = (r->bass_target - r->bass_speed) * r->bass_accel + r->bass_speed + 1e-12f;
        float tspd = (r->trbl_target - r->trbl_speed) * r->trbl_accel + r->trbl_speed + 1e-12f;
        float ph;

        r->tick_acc = acc + 1.0f;
        r->bass_speed = bspd;
        r->trbl_speed = tspd;
        if (r->trbl_target == 0.0f) {      /* Slow = 0: park the horn */
            float e = (r->trbl_spread * 0.5f + r->trbl_phase) - 32.0f;
            if (e >= 64.0f) e += -128.0f; else if (e < -64.0f) e += 128.0f;
            r->trbl_phase -= e * 0.0171128977f + 1e-12f;
        }
        if (r->bass_target == 0.0f) {
            float e = (r->bass_phase - r->bass_spread * 0.5f) - 32.0f;
            if (e >= 64.0f) e += -128.0f; else if (e < -64.0f) e += 128.0f;
            r->bass_phase -= e * 0.0171128977f + 1e-12f;
        }
        ph = tspd * STEPS_PER_HZ + r->trbl_phase;
        r->trbl_phase = ph >= 128.0f ? ph - 128.0f : ph;
        r->lfo_step[0] = (table_at(r->trbl_phase) - r->lfo[0]) * LFO_INTERP;
        ph = r->trbl_spread + r->trbl_phase;
        if (ph >= 128.0f) ph += -128.0f;
        r->lfo_step[1] = (table_at(ph) - r->lfo[1]) * LFO_INTERP;
        ph = bspd * STEPS_PER_HZ + r->bass_phase;
        r->bass_phase = ph >= 128.0f ? ph - 128.0f : ph;
        r->lfo_step[2] = (table_at(r->bass_phase) - r->lfo[2]) * LFO_INTERP;
        ph = r->bass_phase - r->bass_spread;
        if (ph < 0.0f) ph += 128.0f;
        r->lfo_step[3] = (table_at(ph) - r->lfo[3]) * LFO_INTERP;
    }
}

static float read_line(const float *line, uint32_t newest, float delay)
{
    const int whole = (int)delay;
    const float a = line[(newest - (uint32_t)whole) & MASK];
    const float b = line[(newest - (uint32_t)whole - 1u) & MASK];
    return (delay - (float)whole) * (b - a) + a;
}

/*
 * The frames between two control ticks, on local copies of the state: the per-sample code used to load and store
 * every gain, step, filter and LFO value through r. Same arithmetic in the same order.
 */
static void process_run(gp100_rotary_t *r, float *restrict audio, size_t frames)
{
    float xa0 = r->xa[0], xa1 = r->xa[1], xa2 = r->xa[2], xa3 = r->xa[3];
    float xs0 = r->xs[0], xs2 = r->xs[2], xs3 = r->xs[3];
    float tg[4], bg[4], tm[4], bm[4], lfo[4], tf_y[4], tf_s[4];
    float tg_step[4], bg_step[4], tm_step[4], bm_step[4], lfo_step[4];
    float wet = r->wet;
    const float wet_step = r->wet_step;
    uint32_t write = r->write;
    float *const horn_line = r->horn_line;
    float *const drum_line = r->drum_line;

    for (size_t k = 0u; k < 4u; ++k) {
        tg[k] = r->tg[k];
        bg[k] = r->bg[k];
        tm[k] = r->tm[k];
        bm[k] = r->bm[k];
        lfo[k] = r->lfo[k];
        tf_y[k] = r->tf_y[k];
        tf_s[k] = r->tf_s[k];
        tg_step[k] = r->tg_step[k];
        bg_step[k] = r->bg_step[k];
        tm_step[k] = r->tm_step[k];
        bm_step[k] = r->bm_step[k];
        lfo_step[k] = r->lfo_step[k];
    }
    for (size_t f = 0u; f < frames; ++f) {
        const float in_l = audio[2u * f];
        const float in_r = audio[2u * f + 1u];
        /* Half the sum: with both inputs added a guitar came out 5 dB louder than it went in. */
        const float in = (in_l + in_r) * 0.5f;
        float horn[4], drum[4];
        uint32_t newest;

        /* Crossover: horn gets the top, drum the bottom. */
        {
            const float a0 = xa0, a1 = xa1;
            const float hp = (in - xs0) * xg[0] - a0;
            const float s0 = hp * xh[0] + xs0;
            const float s2 = ((a1 - xs2) * xg[2] - xa2) * xh[2] + xs2;
            const float s3 = ((a0 - xs3) * xg[3] - xa3) * xh[3] + xs3;

            xs0 = s0;
            xs2 = s2;
            xs3 = s3;
            xa0 = s0 * xh[0] + a0;
            xa2 = s2 * xh[2] + xa2;
            xa3 = s3 * xh[3] + xa3;
            xa1 = hp;
            horn_line[write] = s2 * 3.46700001f + a1;
            drum_line[write] = s3 * 6.07999992f + a0;
        }
        wet += wet_step;
        for (size_t k = 0u; k < 4u; ++k) {
            tg[k] += tg_step[k];
            bg[k] += bg_step[k];
            tm[k] += tm_step[k];
            bm[k] += bm_step[k];
            lfo[k] += lfo_step[k];
        }
        newest = write + MASK;
        write = (write + 1u) & MASK;
        for (size_t k = 0u; k < 4u; ++k) {
            const float raw = lfo[k < 2u ? 0u : 1u];
            const float delay = (raw * 0.439999998f * lane_sign[k] + horn_ms[k]) * SAMPLES_PER_MS;
            const float v = read_line(horn_line, newest, delay) * (tg[k] - raw * tm[k]);
            const float c = hf_base[k] - hf_lfo[k] * raw;
            const float y = (v - (tf_y[k] * 0.560000002f + tf_s[k])) * c + tf_y[k];

            tf_y[k] = y;
            tf_s[k] = c * y + tf_s[k];
            horn[k] = tf_s[k];
        }
        for (size_t k = 0u; k < 4u; ++k) {
            const float raw = lfo[k < 2u ? 2u : 3u];
            const float delay = (raw * 0.400000006f * lane_sign[k] + drum_ms[k]) * SAMPLES_PER_MS;
            drum[k] = read_line(drum_line, newest, delay) * (bg[k] - raw * bm[k]);
        }
        {
            const float common = drum[1] + horn[3] + drum[3] + horn[1];

            audio[2u * f] = (common + horn[0] + drum[0] - in_l) * wet + in_l;
            audio[2u * f + 1u] = (common + horn[2] + drum[2] - in_r) * wet + in_r;
        }
    }
    r->xa[0] = xa0;
    r->xa[1] = xa1;
    r->xa[2] = xa2;
    r->xa[3] = xa3;
    r->xs[0] = xs0;
    r->xs[2] = xs2;
    r->xs[3] = xs3;
    for (size_t k = 0u; k < 4u; ++k) {
        r->tg[k] = tg[k];
        r->bg[k] = bg[k];
        r->tm[k] = tm[k];
        r->bm[k] = bm[k];
        r->lfo[k] = lfo[k];
        r->tf_y[k] = tf_y[k];
        r->tf_s[k] = tf_s[k];
    }
    r->wet = wet;
    r->write = write;
}

void gp100_rotary_process(gp100_rotary_t *r, const gp100_rotary_params_t *p,
                          float *restrict audio, size_t frames, bool enabled)
{
    size_t f = 0u;

    if (!enabled) {
        return;
    }
    apply(r, p, false);
    while (f < frames) {
        size_t run;

        if (r->frame_in_block == 0u) {
            control_tick(r);
        }
        run = GP100_ROTARY_CONTROL_FRAMES - r->frame_in_block;
        if (run > frames - f) {
            run = frames - f;
        }
        r->frame_in_block = (r->frame_in_block + (unsigned)run) % GP100_ROTARY_CONTROL_FRAMES;
        process_run(r, audio + 2u * f, run);
        f += run;
    }
}
