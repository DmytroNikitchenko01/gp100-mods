#include "protocol/midi/sysex/change_notice.h"

#undef NDEBUG
#include <assert.h>

int main(void)
{
    gp100_change_notice_t notice = {0};
    uint32_t now = UINT32_MAX - 2000u;                      /* the clock turns over meanwhile */

    gp100_change_notice_changed(&notice);
    assert(!gp100_change_notice_take(&notice, now));        /* nobody asked for it */
    gp100_change_notice_watch(&notice, now);
    assert(!gp100_change_notice_take(&notice, now));        /* nor for what was before */
    gp100_change_notice_changed(&notice);
    assert(gp100_change_notice_take(&notice, now));
    assert(!gp100_change_notice_take(&notice, now));        /* once */

    gp100_change_notice_changed(&notice);                   /* a knob is turned: not faster than the app can read, the last one is not lost */
    assert(!gp100_change_notice_take(&notice, now + 29u));
    gp100_change_notice_changed(&notice);
    assert(gp100_change_notice_take(&notice, now + 30u));
    assert(!gp100_change_notice_take(&notice, now + 60u));

    gp100_change_notice_watch(&notice, now + 4000u);        /* asked again: goes on */
    gp100_change_notice_changed(&notice);
    assert(gp100_change_notice_take(&notice, now + 8999u));
    gp100_change_notice_changed(&notice);
    assert(!gp100_change_notice_take(&notice, now + 9000u)); /* the app is gone */
    gp100_change_notice_watch(&notice, now + 9100u);
    assert(!gp100_change_notice_take(&notice, now + 9100u));
    return 0;
}
