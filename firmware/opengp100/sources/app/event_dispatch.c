#include "event_dispatch.h"

#include <stddef.h>

bool gp100_event_hooks_are_valid(const gp100_event_hooks_t *hooks)
{
    return hooks != NULL &&
           hooks->pop_event != NULL &&
           hooks->read_expression_value != NULL &&
           hooks->resolve_event_handler != NULL &&
           hooks->resolve_tick_handler != NULL;
}

static bool dispatch_event(gp100_event_router_t *router,
                           const gp100_event_hooks_t *hooks,
                           const gp100_event_t *event)
{
    gp100_event_handler_t handler;

    handler = hooks->resolve_event_handler(hooks->context,
                                           router->current_mode);
    if (handler == NULL) {
        return false;
    }

    handler(hooks->context, event, 0u);
    return true;
}

gp100_expression_route_result_t
gp100_event_router_sample_expression(
    gp100_event_router_t *router,
    uint16_t expression_value,
    uint32_t now_ms,
    gp100_event_t *event)
{
    if (router == NULL || event == NULL ||
        router->expression_toe >= router->expression_activation_threshold) {
        return GP100_EXPRESSION_ROUTE_INVALID;
    }
    const uint16_t rearm = router->expression_toe > GP100_EXPRESSION_REARM_MARGIN
        ? (uint16_t)(router->expression_toe - GP100_EXPRESSION_REARM_MARGIN)
        : 0u;
    const uint16_t threshold = router->expression_activation_threshold;
    const uint16_t press = (uint16_t)(threshold - router->expression_toe);
    const uint16_t step = press < 3u ? press : press / 2u > 3u ? press / 2u : 3u;     /* a clear rise or fall */

    if (router->expression_activation_latched) {
        if (expression_value > router->expression_peak) {
            router->expression_peak = expression_value;
        }
        if (expression_value >= threshold && expression_value + step > router->expression_peak) {
            router->expression_released = false;
        } else if (!router->expression_released) {
            router->expression_released = true;
            router->expression_released_ms = now_ms;
        }
        if (expression_value <= rearm ||
            (router->expression_released && now_ms - router->expression_released_ms >= GP100_EXPRESSION_RELEASE_MS)) {
            router->expression_activation_latched = false;
            router->expression_released = false;
            router->expression_valley = expression_value;
        }
    } else if (expression_value < router->expression_valley) {
        router->expression_valley = expression_value;
    }
    if (expression_value < threshold || expression_value < router->expression_valley + step) {
        router->expression_activation_pending = false;
    } else if (!router->expression_activation_latched &&
               (router->expression_activation_event_count == 0u ||
                now_ms - router->expression_activation_fired_ms >=
                    GP100_EXPRESSION_REARM_MIN_MS)) {
        if (!router->expression_activation_pending) {
            router->expression_activation_pending = true;
            router->expression_activation_started_ms = now_ms;
        } else if (now_ms - router->expression_activation_started_ms >=
                   GP100_EXPRESSION_ACTIVATION_HOLD_MS) {
            router->expression_activation_pending = false;
            router->expression_activation_latched = true;
            router->expression_released = false;
            router->expression_peak = expression_value;
            router->expression_activation_fired_ms = now_ms;
            router->previous_expression_value = expression_value;
            event->value = 1u;
            event->code = GP100_EXPRESSION_ACTIVATE_EVENT_PREFIX | expression_value;
            ++router->expression_activation_event_count;
            return GP100_EXPRESSION_ROUTE_ACTIVATION;
        }
    }

    if (expression_value == router->previous_expression_value) {
        return GP100_EXPRESSION_ROUTE_UNCHANGED;
    }
    router->previous_expression_value = expression_value;
    event->value = 0u;
    event->code = GP100_EXPRESSION_POSITION_EVENT_PREFIX | expression_value;
    ++router->expression_position_event_count;
    return GP100_EXPRESSION_ROUTE_POSITION;
}

size_t gp100_dispatch_pending_events(
    gp100_event_router_t *router,
    uint32_t now_ms,
    const gp100_event_hooks_t *hooks)
{
    gp100_event_t event;
    gp100_expression_route_result_t route_result;
    uint32_t expression_value;
    size_t dispatch_count = 0u;

    if (router == NULL || !gp100_event_hooks_are_valid(hooks)) {
        return 0u;
    }

    while (hooks->pop_event(hooks->context, &event)) {
        if (dispatch_event(router, hooks, &event)) {
            ++dispatch_count;
        }
    }

    expression_value = hooks->read_expression_value(
        hooks->context, GP100_EXPRESSION_PEDAL_CHANNEL);
    route_result = gp100_event_router_sample_expression(
        router, (uint16_t)expression_value, now_ms, &event);

    if (route_result > GP100_EXPRESSION_ROUTE_UNCHANGED &&
        dispatch_event(router, hooks, &event)) {
        ++dispatch_count;
    }
    return dispatch_count;
}

bool gp100_dispatch_mode_tick(
    gp100_event_router_t *router,
    uint32_t event_tick,
    const gp100_event_hooks_t *hooks)
{
    gp100_tick_handler_t handler;

    if (router == NULL || !gp100_event_hooks_are_valid(hooks)) {
        return false;
    }
    if (event_tick == router->last_dispatched_tick) {
        return false;
    }

    router->last_dispatched_tick = event_tick;
    handler = hooks->resolve_tick_handler(hooks->context,
                                          router->current_mode);
    if (handler == NULL) {
        return false;
    }

    handler(hooks->context);
    return true;
}
