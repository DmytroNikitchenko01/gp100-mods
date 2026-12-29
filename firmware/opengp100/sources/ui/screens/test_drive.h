#ifndef GP100_TEST_DRIVE_H
#define GP100_TEST_DRIVE_H

#include "ui/render/display_text.h"

#include <stdbool.h>
#include <stdint.h>

/* EXP Setting > Test drive: learn the expression pedal with a car. Pressing the toe hard turns the
 * key, moving the pedal revs, pressing hard again turns it off: just like a wah on the toe switch. */
#define GP100_TEST_DRIVE_FRAME_MS 50u

void gp100_test_drive_open(void);
void gp100_test_drive_close(void);
/* The toe switch was pressed. */
void gp100_test_drive_press(void);
/* One step of the animation; `position` is the pedal, 0 (heel) to 255 (toe). */
void gp100_test_drive_tick(uint16_t position);
bool gp100_test_drive_render(gp100_display_canvas_t *canvas, const gp100_bitmap_font_t *font,
                             const gp100_bitmap_font_t *small_font);

#endif
