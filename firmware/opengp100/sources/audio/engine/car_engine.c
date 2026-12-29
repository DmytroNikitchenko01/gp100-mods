#include "audio/engine/car_engine.h"

#include <math.h>

/* A V12 by its parts. A starter motor turns it over, then the same cylinders fire, first unevenly. Every cylinder gives
 * one pulse per cycle into one of two exhaust pipes: delay lines with an echo. */
#define SAMPLE_RATE 44100.0f
#define PER_SAMPLE(x) ((x) * (48000.0f / SAMPLE_RATE))      /* filter steps as they were tuned at 48 kHz */
#define TAU 6.2831853f
#define CYLINDERS 12
#define PIPE_MASK 511u
#define CRANK_SECONDS 0.40f
#define RISE_SECONDS 0.24f           /* from the first firing to the top of the jump */
#define SETTLE_SECONDS 1.2f          /* the foot still stands on the switch: it does not rev before this, or before it lifts */
#define CRANK_RPM 215.0f
#define JUMP_RPM 2150.0f
#define MOTOR_HZ 94.0f
#define UNEVEN 0.75f
#define LEVEL 0.15f

/* All of it in the SDRAM: the DTCM is nearly full, and this is little work. */
#define SDRAM __attribute__((section(".sdram_bss"), aligned(4)))

static volatile bool s_on SDRAM;
static volatile bool s_audible SDRAM;
static volatile bool s_mute SDRAM;
static volatile float s_muted SDRAM;   /* 0: the guitar is as loud as ever, 1: silent */
static volatile float s_pedal SDRAM;
static volatile float s_rpm SDRAM;
static volatile float s_age SDRAM;     /* seconds since the switch went on */

/* Audio callback only. */
static struct {
    bool on, lifted;
    int last;
    unsigned at;
    uint32_t random;
    float phase, gain, load, tone1, tone2, body1, body2, dc_in, dc_out;
    float back[2], fire[CYLINDERS], late[CYLINDERS];
    float turn, motor_speed, motor_phase, whine, wander, tooth, hiss, m1, m2, m3;
    float pipe[2][PIPE_MASK + 1u];
} s SDRAM;

/* No two cylinders are alike: that is the growl under the firing note. */
static const float s_strength[CYLINDERS] = {
    1.00f, 0.90f, 0.97f, 0.88f, 1.00f, 0.92f, 0.96f, 0.86f, 1.00f, 0.90f, 0.95f, 0.89f
};

void gp100_car_engine_mute_guitar(bool mute)
{
    s_mute = mute;
}

void gp100_car_engine_switch(bool on)
{
    s_on = on;
    if (on) {
        s_age = 0.0f;
        s_audible = true;
    }
}

void gp100_car_engine_set_pedal(float position)
{
    s_pedal = position < 0.0f ? 0.0f : position > 1.0f ? 1.0f : position;
}

float gp100_car_engine_rpm(void)
{
    return s_audible ? s_rpm : 0.0f;
}

bool gp100_car_engine_cranking(void)
{
    return s_on && s_age < CRANK_SECONDS + RISE_SECONDS;
}

bool gp100_car_engine_active(void)
{
    return s_audible || s_mute || s_muted > 0.0f;
}

static float noise(void)
{
    s.random = s.random * 1664525u + 1013904223u;
    return (float)(int32_t)s.random * (1.0f / 2147483648.0f);
}

static float smooth(float x)
{
    return x <= 0.0f ? 0.0f : x >= 1.0f ? 1.0f : x * x * (3.0f - 2.0f * x);
}

static void start(void)
{
    s.lifted = false;
    s.last = -1;
    s.random = 21u;
    s.phase = s.gain = s.tone1 = s.tone2 = s.body1 = s.body2 = s.dc_in = s.dc_out = 0.0f;
    s.load = 0.5f;
    s.turn = s.motor_phase = s.whine = s.wander = s.hiss = s.m1 = s.m2 = s.m3 = 0.0f;
    s.motor_speed = 0.3f;
    s.tooth = 1.0f;
    for (unsigned i = 0u; i < CYLINDERS; ++i) {
        s.fire[i] = s.late[i] = 0.0f;
    }
    for (unsigned i = 0u; i <= PIPE_MASK; ++i) {
        s.pipe[0][i] = s.pipe[1][i] = 0.0f;
    }
    s.back[0] = s.back[1] = 0.0f;
    s_rpm = 0.0f;
}

void gp100_car_engine_add(float *interleaved, size_t frames)
{
    static const float length[2] = {0.0056f * SAMPLE_RATE, 0.0063f * SAMPLE_RATE};

    if (interleaved == NULL || frames == 0u) {
        return;
    }
    if (s_mute || s_muted > 0.0f) {
        const float fade = (s_mute ? 1.0f : -1.0f) / (0.03f * SAMPLE_RATE);
        float muted = s_muted;
        for (size_t i = 0u; i < frames; ++i) {
            muted += fade;
            muted = muted < 0.0f ? 0.0f : muted > 1.0f ? 1.0f : muted;
            interleaved[2u * i] *= 1.0f - muted;
            interleaved[2u * i + 1u] *= 1.0f - muted;
        }
        s_muted = muted;
    }
    if (!s_audible) {
        return;
    }
    const float block = (float)frames / SAMPLE_RATE;
    const bool on = s_on;
    if (on && !s.on) {
        start();
    }
    s.on = on;
    const float age = s_age;
    const float run = age - CRANK_SECONDS;                 /* seconds since the first firing */
    const bool cranking = run < 0.0f;
    const float cold = cranking ? 1.0f : expf(-2.0f * run);
    const float warm = cranking ? 0.0f : run < RISE_SECONDS ? run / RISE_SECONDS : 1.0f;

    /* The motor feels every compression: slower and deeper, and stronger. */
    s.turn += 7.2f * (age < 0.12f ? 0.5f + 4.0f * age : 1.0f) * block;
    if (s.turn >= 1.0f) {
        s.turn -= 1.0f;
    }
    const float squeeze = cranking ? 0.5f - 0.5f * cosf(TAU * s.turn) : 0.0f;
    const float motor_on = !on ? 0.0f : cranking ? (age < 0.06f ? age / 0.06f : 1.0f) : expf(-11.0f * run);
    const float motor_target = cranking ? 1.03f - 0.10f * squeeze : 1.12f;
    const float motor_level = 0.70f * motor_on * (0.62f + 0.38f * squeeze);
    const bool motor = motor_level > 0.0005f;

    float pedal = s_pedal;
    if (pedal < 0.5f || run > SETTLE_SECONDS) {
        s.lifted = true;
    }
    if (!s.lifted || run < RISE_SECONDS) {
        pedal = 0.0f;
    }
    float rpm = s_rpm;
    if (!on) {
        rpm -= rpm * 5.0f * block;
    } else if (cranking) {
        rpm = CRANK_RPM * (1.08f - 0.10f * squeeze) * (age < 0.1f ? age * 10.0f : 1.0f);
    } else if (run < RISE_SECONDS) {
        rpm = CRANK_RPM + (JUMP_RPM - CRANK_RPM) * smooth(run / RISE_SECONDS) + noise() * 25.0f * cold;
        s.load += (1.0f - s.load) * 0.1f;
    } else {
        const float target = GP100_CAR_ENGINE_IDLE_RPM +
            pedal * (GP100_CAR_ENGINE_MAX_RPM - GP100_CAR_ENGINE_IDLE_RPM);
        rpm += (target - rpm) * (target > rpm ? 5.0f : 2.2f) * block + noise() * (5.0f + 14.0f * cold);
        const float load = target > rpm + 100.0f ? 1.0f : rpm - target > 300.0f ? 0.4f + 0.2f * cold : 0.35f + 0.5f * pedal;
        s.load += (load - s.load) * 0.03f;
    }
    s_rpm = rpm;
    if (on) {
        s_age = age + block;
    }
    const float share = rpm / GP100_CAR_ENGINE_MAX_RPM;
    const float step = rpm / (120.0f * SAMPLE_RATE);       /* one cycle is two turns */
    const float width = 0.13f * (0.30f + 0.70f * smooth(run / 0.8f));
    const float strength = 0.45f + 0.55f * s.load;
    const float bright = TAU * (500.0f + 1800.0f * share) / SAMPLE_RATE * (0.7f + 0.3f * s.load) * (1.0f + 1.3f * cold);
    const float loud = !on ? 0.0f : cranking ? 0.5f : 0.5f + 0.5f * share + 0.30f * cold;

    for (size_t i = 0u; i < frames; ++i) {
        const float white = noise();
        float m = 0.0f;

        if (motor) {
            if ((s.at & 63u) == 0u) {
                s.wander = 0.97f * s.wander + 0.18f * noise();
            }
            s.motor_speed += (motor_target - s.motor_speed) * PER_SAMPLE(0.0011f);
            const float hz = MOTOR_HZ * s.motor_speed / SAMPLE_RATE;
            s.motor_phase += hz * (1.0f + 0.05f * s.wander);
            if (s.motor_phase >= 1.0f) {
                s.motor_phase -= 1.0f;
                s.tooth = 1.0f + 0.30f * noise();
            }
            s.whine += 4.75f * hz;
            if (s.whine >= 1.0f) {
                s.whine -= 1.0f;
            }
            const float saw = s.motor_phase < 0.12f ? s.motor_phase / 0.12f : (1.0f - s.motor_phase) / 0.88f;
            const float sine = sinf(TAU * s.whine);
            s.hiss += PER_SAMPLE(0.12f) * (white - s.hiss);
            m = (saw - 0.5f) * s.tooth + 0.06f * sine + 0.8f * s.hiss * saw;
            s.m1 += PER_SAMPLE(0.24f) * (m - s.m1);
            s.m2 += PER_SAMPLE(0.28f) * (s.m1 - s.m2);
            s.m3 += PER_SAMPLE(0.012f) * (s.m2 - s.m3);
            m = motor_level * (s.m2 - 0.75f * s.m3);
        }

        s.phase += step;
        if (s.phase >= 1.0f) {
            s.phase -= 1.0f;
        }
        const int now = (int)(s.phase * (float)CYLINDERS);
        if (now != s.last) {
            const int next = (now + 1) % CYLINDERS;
            const float luck = noise();
            s.last = now;
            s.late[next] = 0.06f * UNEVEN * cold * noise();
            s.fire[next] = cranking ? 0.35f * (1.0f + 0.3f * luck)
                : (0.45f + 0.55f * warm) * (1.0f + 0.90f * cold * warm) * (1.0f + UNEVEN * cold * luck);
        }
        float bank[2] = {0.0f, 0.0f};
        for (int k = now - 2; k <= now + 1; ++k) {         /* no other one can be open now */
            const int c = k < 0 ? k + CYLINDERS : k >= CYLINDERS ? k - CYLINDERS : k;
            float since = s.phase - (float)c * (1.0f / (float)CYLINDERS) - s.late[c];
            since += since < 0.0f ? 1.0f : since >= 1.0f ? -1.0f : 0.0f;
            if (since < width) {
                const float u = since / width;
                bank[c & 1] += s.fire[c] * s_strength[c] * u * (1.0f - u) * (1.0f - u) * 6.75f * (1.0f + 0.2f * white);
            }
        }
        float x = 0.0f;
        for (unsigned b = 0u; b < 2u; ++b) {
            const unsigned whole = (unsigned)length[b];
            const float part = length[b] - (float)whole;
            const float echo = s.pipe[b][(s.at - whole) & PIPE_MASK] * (1.0f - part) +
                               s.pipe[b][(s.at - whole - 1u) & PIPE_MASK] * part;
            s.back[b] += PER_SAMPLE(0.42f) * (echo - s.back[b]);
            const float y = bank[b] * strength - 0.62f * s.back[b];
            s.pipe[b][s.at & PIPE_MASK] = y;
            x += y;
        }
        ++s.at;
        x -= s.dc_in;
        s.dc_in += PER_SAMPLE(0.0008f) * x;
        s.tone1 += bright * (x - s.tone1);
        s.tone2 += bright * (s.tone1 - s.tone2);
        s.body1 += PER_SAMPLE(0.0125f) * s.body2;                      /* 95 Hz */
        s.body2 += PER_SAMPLE(0.0125f) * (x - s.body1 - 0.7f * s.body2);
        float y = (0.75f * s.tone2 + 0.25f * s.tone1 + 0.8f * s.body2) * 1.6f;
        y /= sqrtf(1.0f + y * y);
        s.dc_out += PER_SAMPLE(0.001f) * (y - s.dc_out);
        s.gain += PER_SAMPLE(0.0006f) * (loud - s.gain);
        y = (s.gain * (y - s.dc_out) + m) * LEVEL;
        interleaved[2u * i] += y;
        interleaved[2u * i + 1u] += y;
    }
    if (!on && s.gain < 0.0005f) {
        s.gain = 0.0f;
        s_rpm = 0.0f;
        s_audible = false;
    }
}
