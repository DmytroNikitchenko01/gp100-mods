#ifndef GP100_CHANGE_NOTICE_H
#define GP100_CHANGE_NOTICE_H

/* "Something changed on the pedal": the app gets a short message at once and reads what it was, so it need not ask all the time.
 * Only a program that asked for the notices gets them, and only as long as it asks again (GP100_OG_EDIT_WATCH). No I/O here. */

#include <stdbool.h>
#include <stdint.h>

#define GP100_CHANGE_NOTICE_LEASE_MS 5000u
#define GP100_CHANGE_NOTICE_LEAST_MS 30u    /* between two of them, while a knob is turned */

typedef struct gp100_change_notice {
    uint32_t watched_ms;
    uint32_t sent_ms;
    bool watched;
    bool sent;
    bool changed;
} gp100_change_notice_t;

void gp100_change_notice_watch(gp100_change_notice_t *notice, uint32_t now_ms);
/* Something the app shows was changed by a hand, a foot or another MIDI device; not by the app itself. */
void gp100_change_notice_changed(gp100_change_notice_t *notice);
/* True = send one now. */
bool gp100_change_notice_take(gp100_change_notice_t *notice, uint32_t now_ms);

#endif
