#ifndef GP100_RHYTHM_CLOCK_H
#define GP100_RHYTHM_CLOCK_H

#include "rhythm_player.h"

/* Drum sequencer clock: counts audio frames (see rhythm_clock.c). */
void GP100_RhythmClockInit(void);

/* Fill the callback table used by gp100_rhythm_player_init(). */
void GP100_RhythmClockGetPlayerClock(gp100_rhythm_clock_t *clock);

#endif
