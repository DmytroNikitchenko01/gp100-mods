#include "change_notice.h"

void gp100_change_notice_watch(gp100_change_notice_t *notice, uint32_t now_ms)
{
    if (!notice->watched) {
        notice->changed = false;      /* from before: the app reads everything when it starts */
        notice->sent = false;
    }
    notice->watched = true;
    notice->watched_ms = now_ms;
}

void gp100_change_notice_changed(gp100_change_notice_t *notice)
{
    notice->changed = true;
}

bool gp100_change_notice_take(gp100_change_notice_t *notice, uint32_t now_ms)
{
    if (notice->watched && now_ms - notice->watched_ms >= GP100_CHANGE_NOTICE_LEASE_MS) {
        notice->watched = false;
    }
    if (!notice->watched || !notice->changed ||
        (notice->sent && now_ms - notice->sent_ms < GP100_CHANGE_NOTICE_LEAST_MS)) {
        return false;
    }
    notice->changed = false;
    notice->sent = true;
    notice->sent_ms = now_ms;
    return true;
}
