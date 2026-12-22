#ifndef GP100_USB_AUDIO_RATE_H
#define GP100_USB_AUDIO_RATE_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* The pace of a USB audio stream, in frames per 125 us microframe (Q16.16, the format of the feedback endpoint).
 *
 * The pedal's converter is the clock of both streams (asynchronous endpoints): the pedal sends as many frames as it
 * records, and tells the computer over the feedback endpoint how many to send. Nothing is resampled. What keeps the
 * two sides together is the fill of the stream's buffer, taken once per audio block: 1 frame too many or too few
 * changes the pace by 1/11025, so an error dies away in a quarter of a second and two clocks 100 ppm apart settle
 * 1 frame off. */
#define GP100_USB_RATE_NOMINAL_Q16 UINT32_C(361267)     /* 44,100 / 8,000 */

typedef struct gp100_usb_audio_rate {
    float error;        /* smoothed: frames the stream has to catch up with */
    uint32_t step;
    uint32_t phase;
} gp100_usb_audio_rate_t;

void gp100_usb_audio_rate_reset(gp100_usb_audio_rate_t *rate);

/* Once per audio block. behind > 0: the stream must run faster. */
void gp100_usb_audio_rate_steer(gp100_usb_audio_rate_t *rate, int32_t behind);

/* Frames of the next packet: 5 or 6, on average step / 65536. */
uint8_t gp100_usb_audio_rate_next_frames(gp100_usb_audio_rate_t *rate);

#ifdef __cplusplus
}
#endif

#endif
