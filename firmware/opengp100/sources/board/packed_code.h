#ifndef GP100_PACKED_CODE_H
#define GP100_PACKED_CODE_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/* The code that runs from SDRAM and ITCM lies compressed in the flash (tools/pack_code.py writes it behind this header, the linker
 * script leaves the header with the two sizes). The stream is raw LZMA1 with lc=0 lp=1 pb=1 over [SDRAM code][ITCM code], after
 * the ARM Thumb branch filter of xz. The numbers here and in tools/pack_code.py belong together. */
#define GP100_PACKED_CODE_MAGIC 0x4b50474fu /* "OGPK" */

typedef struct {
    uint32_t magic;
    uint32_t sdram_size;    /* bytes of SDRAM code: the first part of the output */
    uint32_t itcm_size;     /* bytes of ITCM code: the rest of the output */
    uint32_t packed_size;   /* bytes of the stream behind the header */
    uint32_t crc32;         /* CRC-32 of the whole output */
} gp100_packed_code_header_t;

/* Work memory of the decoder: about 7 KB, nothing in it is kept. */
typedef struct {
    uint16_t probability[3400];
    uint32_t crc_table[256];
} gp100_packed_code_work_t;

/* The decoder reads at most this many bytes behind a damaged stream, never more. */
#define GP100_PACKED_CODE_OVERREAD 32u

/* Everything below runs from flash and calls nothing: it has to work before any other code is in its place. */

/* Unpack and check the CRC. `output` is 4-byte aligned. False: header, stream or CRC wrong; the output is then garbage. Never
 * writes outside output[0..capacity). */
bool gp100_packed_code_unpack(const gp100_packed_code_header_t *header, uint8_t *output, size_t capacity,
                              gp100_packed_code_work_t *work);
uint32_t gp100_packed_code_crc32(const uint8_t *data, size_t size, uint32_t table[256]);
/* Whole words, for the ITCM: memcpy itself lives there. */
void gp100_packed_code_copy(uint32_t *destination, const uint32_t *source, size_t bytes);

#endif
