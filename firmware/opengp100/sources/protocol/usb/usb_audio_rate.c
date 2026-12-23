#include "usb_audio_rate.h"

#define RATE_SMOOTHING (1.0f / 32.0f)               /* 46 ms at one block per 1.45 ms: evens out the packet size */
#define RATE_PER_FRAME ((float)GP100_USB_RATE_NOMINAL_Q16 / 11025.0f)
#define RATE_LIMIT ((float)GP100_USB_RATE_NOMINAL_Q16 / 200.0f)     /* 0.5 %: a packet stays at 5 or 6 frames */

void gp100_usb_audio_rate_reset(gp100_usb_audio_rate_t *rate)
{
    *rate = (gp100_usb_audio_rate_t){0.0f, GP100_USB_RATE_NOMINAL_Q16, 0u};
}

void gp100_usb_audio_rate_steer(gp100_usb_audio_rate_t *rate, int32_t behind)
{
    float change;

    rate->error += ((float)behind - rate->error) * RATE_SMOOTHING;
    change = rate->error * RATE_PER_FRAME;
    if (change > RATE_LIMIT) {
        change = RATE_LIMIT;
    } else if (change < -RATE_LIMIT) {
        change = -RATE_LIMIT;
    }
    rate->step = (uint32_t)((int32_t)GP100_USB_RATE_NOMINAL_Q16 + (int32_t)change);
}

uint8_t gp100_usb_audio_rate_next_frames(gp100_usb_audio_rate_t *rate)
{
    const uint32_t phase = rate->phase + rate->step;

    rate->phase = phase & UINT32_C(0xffff);
    return (uint8_t)(phase >> 16);
}
