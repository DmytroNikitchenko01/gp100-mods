#ifndef GP100_POWER_ENVELOPE_INTERNAL_H
#define GP100_POWER_ENVELOPE_INTERNAL_H

/* Exact second-order envelope coefficients stored by the amplifier
 * initializers for their 441- and 2205-sample rise settings. */
#define GP100_ENVELOPE_10_MS_B0 0x1.9e679ep-16f
#define GP100_ENVELOPE_10_MS_A1 (-0x1.fd7494p+0f)
#define GP100_ENVELOPE_10_MS_A2 0x1.faec64p-1f

#define GP100_ENVELOPE_50_MS_B0 0x1.0a49f2p-20f
#define GP100_ENVELOPE_50_MS_A1 (-0x1.ff7d74p+0f)
#define GP100_ENVELOPE_50_MS_A2 0x1.fefb0ap-1f

/* The 10 ms envelope is quick enough to follow the beats of a chord (30 to
 * 60 times a second between its notes), and as it sets the drive of the
 * power stage, those beats came back as tones that nobody played. This holds
 * its mean over 45 ms, as a power supply would, and lets it through at once
 * only when a note starts (the level at least doubles). */
static inline float gp100_power_sag(float held, float level)
{
    const float rate = level > held * 2.0f ? 1.0f / 200.0f : 1.0f / 2000.0f;
    return held + (level - held) * rate;
}

#endif
