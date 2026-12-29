#ifndef GP100_CODEC_STARTUP_H
#define GP100_CODEC_STARTUP_H

#include <stdbool.h>
#include <stdint.h>

/* Configure the audio clock source of this board (board/hardware_version.h) over GPIO I2C. */
bool GP100_CodecStartup(void);

/* The last write of the last start: the address it went to, the registers written there before it, and the two lines as they
 * were when a write failed (bit 0 clock, bit 1 data; both high = the chip did not answer). For DIAGNOSTICS. */
typedef struct
{
    uint8_t address;
    uint8_t written;
    uint8_t lines;
} gp100_codec_report_t;
gp100_codec_report_t GP100_CodecReport(void);

#endif
