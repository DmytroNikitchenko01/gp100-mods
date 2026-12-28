#ifndef GP100_USB_AUDIO_LEVEL_H
#define GP100_USB_AUDIO_LEVEL_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define GP100_USB_AUDIO_GAIN_MIN_DB (-20)
#define GP100_USB_AUDIO_GAIN_MAX_DB 20

bool gp100_usb_audio_gain_for_db(int16_t gain_db, float *gain);

/* The factory's gain walks 0.01 a sample, 1 dB in 12 samples: a tick at every step of the knob. What is heard follows
 * it, 1/128 of the way per sample, and lands on it. */
static inline float gp100_usb_audio_gain_follow(float heard, float gain)
{
    const float rest = gain - heard;

    return rest <= 0.0005f * gain && rest >= -0.0005f * gain ? gain : heard + rest * (1.0f / 128.0f);
}

#ifdef __cplusplus
}
#endif

#endif
