/* Stands in for board/board.h in a test that runs audio_binding.c on the computer. */
#ifndef GP100_TEST_BOARD_H
#define GP100_TEST_BOARD_H

#include "fsl_common.h"

#define BOARD_FLASH_SIZE 0x00800000u
#define GP100_SDRAM_BSS_SECTION_ALIGN(var, alignment) var __attribute__((aligned(alignment)))

#endif
