#ifndef GP100_TEST_DRIVE_ART_H
#define GP100_TEST_DRIVE_ART_H

#include <stdint.h>

/* Pictures of the Test Drive screen as runs of colours, row after row: a byte below 128 is one pixel of that colour, else
 * (colour | 128) is followed by the length of the run, which may go on in the next row. Colour 0 is transparent. */
typedef struct gp100_test_drive_picture {
    uint8_t x, y, width, height;
    const uint8_t *runs;
} gp100_test_drive_picture_t;

extern const uint16_t gp100_test_drive_palette[];
extern const gp100_test_drive_picture_t gp100_test_drive_scene;     /* empty where the car always covers it */
extern const gp100_test_drive_picture_t gp100_test_drive_car;
extern const gp100_test_drive_picture_t gp100_test_drive_lights;    /* over the car: lights on, hot tailpipes */

#endif
