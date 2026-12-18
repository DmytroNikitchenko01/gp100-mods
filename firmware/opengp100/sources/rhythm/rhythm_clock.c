#include "rhythm_clock.h"

#include "board/board.h"

/* The drums used to tick from QTMR4 (CPU crystal) while the looper plays in
 * audio frames (codec clock, SAI slave). The two drift apart over minutes, so
 * the drums now count audio frames too. QTMR4 is still set up by
 * GP100_InitTimers like the factory firmware, but its interrupt stays off. */
static gp100_rhythm_frame_clock_t s_frameClock;

void GP100_RhythmClockInit(void)
{
    g_gp100_board_state.initialized |= kGP100_InitRhythmClock;
}

void GP100_RhythmClockGetPlayerClock(gp100_rhythm_clock_t *clock)
{
    gp100_rhythm_frame_clock_bind(&s_frameClock, clock);
}
