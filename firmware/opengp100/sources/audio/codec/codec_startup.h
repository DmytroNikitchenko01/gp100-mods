#ifndef GP100_CODEC_STARTUP_H
#define GP100_CODEC_STARTUP_H

#include <stdbool.h>

/* Configure the audio clock source of this board (board/hardware_version.h) over GPIO I2C. */
bool GP100_CodecStartup(void);

#endif
