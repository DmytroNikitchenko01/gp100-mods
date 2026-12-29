#include "rhythm/rhythm_player.h"

#include <stdio.h>
#include <string.h>

typedef struct clock_log {
    unsigned start_calls;
    unsigned stop_calls;
    unsigned tempo_calls;
    unsigned drain_calls;
    uint16_t tempo_bpm;
    uint32_t pending;
    bool fail_start;
    bool fail_tempo;
} clock_log_t;

static bool clock_start(void *context)
{
    clock_log_t *log = (clock_log_t *)context;

    ++log->start_calls;
    return !log->fail_start;
}

static void clock_stop(void *context)
{
    clock_log_t *log = (clock_log_t *)context;

    ++log->stop_calls;
}

static bool clock_set_tempo(void *context, uint16_t tempo_bpm)
{
    clock_log_t *log = (clock_log_t *)context;

    ++log->tempo_calls;
    log->tempo_bpm = tempo_bpm;
    return !log->fail_tempo;
}

static uint32_t clock_drain(void *context)
{
    clock_log_t *log = (clock_log_t *)context;
    uint32_t pending = log->pending;

    ++log->drain_calls;
    log->pending = 0u;
    return pending;
}

static void fill_pattern(uint16_t events[GP100_RHYTHM_PATTERN_EVENTS],
                         uint16_t value)
{
    size_t index;

    for (index = 0u; index < GP100_RHYTHM_PATTERN_EVENTS; ++index) {
        events[index] = value;
    }
}

static int test_sequencer_and_voice_pipeline(void)
{
    uint16_t events[GP100_RHYTHM_PATTERN_EVENTS];
    int16_t pcm[GP100_RHYTHM_BLOCK_SAMPLES];
    gp100_rhythm_player_t player;
    clock_log_t log = {0};
    const gp100_rhythm_clock_t clock = {
        clock_start, clock_stop, clock_set_tempo, clock_drain, &log
    };
    gp100_rhythm_pattern_t pattern = {events, sizeof(events) /
                                                    sizeof(events[0])};
    gp100_rhythm_sample_t sample = {pcm, 1u};
    int32_t output[GP100_RHYTHM_BLOCK_SAMPLES];
    size_t index;

    fill_pattern(events, UINT16_C(0xf000));
    events[0] = UINT16_C(0x8002);
    events[1] = 3u;
    events[2] = UINT16_C(0x8004);
    for (index = 0u; index < GP100_RHYTHM_BLOCK_SAMPLES; ++index) {
        pcm[index] = 1;
    }

    if (!gp100_rhythm_player_init(
            &player, &pattern, 1u, &sample, 1u, &clock)) {
        return 1;
    }
    /* Factory ordering observes enable first, then pattern change. Selecting a
     * new pattern therefore starts and immediately stops the timer. */
    if (!gp100_rhythm_player_update(&player, 0u, true, 120u) ||
        log.start_calls != 1u || log.stop_calls != 1u || player.enabled) {
        return 2;
    }
    if (!gp100_rhythm_player_update(&player, 0u, true, 120u) ||
        log.start_calls != 2u || log.tempo_calls != 1u ||
        log.tempo_bpm != 120u || player.delay_ticks != 3u ||
        player.trigger_count != 1u) {
        return 3;
    }

    if (!gp100_rhythm_player_render(
            &player, output, GP100_RHYTHM_BLOCK_SAMPLES) ||
        output[0] != 0 ||
        !gp100_rhythm_player_render(
            &player, output, GP100_RHYTHM_BLOCK_SAMPLES) ||
        output[0] != 2 || output[63] != 2) {
        return 4;
    }

    log.pending = 2u;
    if (!gp100_rhythm_player_update(&player, 0u, true, 120u) ||
        player.delay_ticks != 1u || player.trigger_count != 0u) {
        return 5;
    }
    log.pending = 1u;
    if (!gp100_rhythm_player_update(&player, 0u, true, 120u) ||
        player.delay_ticks != 0u || player.trigger_count != 1u) {
        return 6;
    }
    if (!gp100_rhythm_player_render(
            &player, output, GP100_RHYTHM_BLOCK_SAMPLES) ||
        output[0] != 0 ||
        !gp100_rhythm_player_render(
            &player, output, GP100_RHYTHM_BLOCK_SAMPLES) ||
        output[0] != 4) {
        return 7;
    }
    return 0;
}

static int test_saturation_and_queue_limit(void)
{
    uint16_t events[GP100_RHYTHM_PATTERN_EVENTS];
    int16_t pcm[GP100_RHYTHM_BLOCK_SAMPLES];
    gp100_rhythm_player_t player;
    gp100_rhythm_pattern_t pattern = {events, sizeof(events) /
                                                    sizeof(events[0])};
    gp100_rhythm_sample_t sample = {pcm, 1u};
    int32_t output[GP100_RHYTHM_BLOCK_SAMPLES];
    size_t index;

    fill_pattern(events, UINT16_C(0xf000));
    for (index = 0u; index < GP100_RHYTHM_BLOCK_SAMPLES; ++index) {
        pcm[index] = INT16_MAX;
    }
    if (!gp100_rhythm_player_init(
            &player, &pattern, 1u, &sample, 1u, NULL)) {
        return 1;
    }
    for (index = 0u; index < GP100_RHYTHM_TRIGGER_QUEUE_LENGTH;
         ++index) {
        if (!gp100_rhythm_player_trigger(&player, UINT16_C(0x007f))) {
            return 2;
        }
    }
    if (gp100_rhythm_player_trigger(&player, UINT16_C(0x007f)) ||
        gp100_rhythm_player_dropped_triggers(&player) != 1u) {
        return 3;
    }
    if (!gp100_rhythm_player_render(
            &player, output, GP100_RHYTHM_BLOCK_SAMPLES) ||
        output[0] != 0 ||
        !gp100_rhythm_player_render(
            &player, output, GP100_RHYTHM_BLOCK_SAMPLES) ||
        output[0] != GP100_RHYTHM_MIX_LIMIT) {
        return 4;
    }
    return 0;
}

static int test_validation_and_malformed_pattern(void)
{
    uint16_t events[GP100_RHYTHM_PATTERN_EVENTS];
    int16_t pcm[GP100_RHYTHM_BLOCK_SAMPLES] = {0};
    gp100_rhythm_player_t player;
    gp100_rhythm_pattern_t pattern = {events, sizeof(events) /
                                                    sizeof(events[0])};
    gp100_rhythm_sample_t sample = {pcm, 1u};

    fill_pattern(events, UINT16_C(0xffff));
    if (!gp100_rhythm_player_init(
            &player, &pattern, 1u, &sample, 1u, NULL) ||
        !gp100_rhythm_player_update(&player, 0u, false, 120u) ||
        gp100_rhythm_player_advance(&player, 0u)) {
        return 1;
    }
    pattern.event_count = GP100_RHYTHM_PATTERN_EVENTS - 1u;
    if (gp100_rhythm_player_init(
            &player, &pattern, 1u, &sample, 1u, NULL) ||
        gp100_rhythm_player_init(
            NULL, &pattern, 1u, &sample, 1u, NULL)) {
        return 2;
    }
    return 0;
}

static uint16_t last_trigger(const gp100_rhythm_player_t *player)
{
    return player->trigger_queue[(player->trigger_write + GP100_RHYTHM_TRIGGER_QUEUE_LENGTH - 1u) %
                                 GP100_RHYTHM_TRIGGER_QUEUE_LENGTH];
}

/* Count-in: four clicks (ride bell, then hi-hat) one beat apart, then the
 * pattern starts on the next beat, or the player reports done. Metronome
 * styles get the ride bell as accent. */
static int test_count_in_and_metronome_accent(void)
{
    static uint16_t events[GP100_RHYTHM_PATTERN_EVENTS];
    static gp100_rhythm_pattern_t patterns[91];
    static int16_t pcm[GP100_RHYTHM_BLOCK_SAMPLES];
    static gp100_rhythm_sample_t samples[13];
    gp100_rhythm_player_t player;
    clock_log_t log = {0};
    const gp100_rhythm_clock_t clock = {
        clock_start, clock_stop, clock_set_tempo, clock_drain, &log
    };
    const uint16_t bell = (uint16_t)((11u << 8) | 110u);
    const uint16_t hat = (uint16_t)((6u << 8) | 100u);

    fill_pattern(events, UINT16_C(0xffff));
    events[0] = UINT16_C(0x8000) | (2u << 8) | 70u;   /* factory metronome accent */
    events[1] = 120u;
    events[2] = UINT16_C(0x8000) | (6u << 8) | 100u;
    events[3] = 120u;
    for (size_t i = 0u; i < 91u; ++i) {
        patterns[i].events = events;
        patterns[i].event_count = GP100_RHYTHM_PATTERN_EVENTS;
    }
    for (size_t i = 0u; i < 13u; ++i) {
        samples[i].pcm = pcm;
        samples[i].block_count = 1u;
    }
    if (!gp100_rhythm_player_init(&player, patterns, 91u, samples, 13u, &clock) ||
        !gp100_rhythm_player_update(&player, 0u, false, 120u) ||
        player.pattern_ticks != 240u) {
        return 1;
    }
    gp100_rhythm_player_request_count_in(&player, GP100_RHYTHM_COUNT_IN_THEN_PATTERN);
    if (!gp100_rhythm_player_update(&player, 0u, true, 120u) ||
        !player.pattern_is_count_in || player.count_in_beat != 1u ||
        last_trigger(&player) != bell) {
        return 2;
    }
    for (uint8_t beat = 2u; beat <= 4u; ++beat) {
        log.pending = 120u;
        if (!gp100_rhythm_player_update(&player, 0u, true, 120u) ||
            player.count_in_beat != beat || last_trigger(&player) != hat) {
            return 3;
        }
    }
    log.pending = 120u;
    if (!gp100_rhythm_player_update(&player, 0u, true, 120u) ||
        player.pattern_is_count_in || player.count_in_beat != 0u ||
        last_trigger(&player) != (uint16_t)((2u << 8) | 70u)) {   /* not a metronome style: unchanged */
        return 4;
    }

    /* The loud one: the bell on every beat, with the kick on the first. */
    player.loud_count_in = true;
    player.trigger_count = 0u;
    if (!gp100_rhythm_player_update(&player, 0u, false, 120u)) {
        return 20;
    }
    gp100_rhythm_player_request_count_in(&player, GP100_RHYTHM_COUNT_IN_ONLY);
    if (!gp100_rhythm_player_update(&player, 0u, true, 120u) || player.trigger_count != 2u || last_trigger(&player) != bell) {
        return 21;
    }
    for (uint8_t beat = 2u; beat <= 4u; ++beat) {
        log.pending = 120u;
        if (!gp100_rhythm_player_update(&player, 0u, true, 120u) || player.count_in_beat != beat || last_trigger(&player) != bell) {
            return 22;
        }
    }
    player.loud_count_in = false;

    /* Count-in only (Looper recording with the drums off). */
    player.trigger_count = 0u;
    if (!gp100_rhythm_player_update(&player, 0u, false, 120u)) {
        return 5;
    }
    gp100_rhythm_player_request_count_in(&player, GP100_RHYTHM_COUNT_IN_ONLY);
    if (!gp100_rhythm_player_update(&player, 0u, true, 120u)) {
        return 6;
    }
    for (int i = 0; i < 4; ++i) {
        log.pending = 120u;
        player.trigger_count = 0u;
        if (!gp100_rhythm_player_update(&player, 0u, true, 120u)) {
            return 7;
        }
    }
    if (!player.count_in_done || player.trigger_count != 0u) {
        return 8;
    }
    if (!gp100_rhythm_player_update(&player, 0u, false, 120u) || player.pattern_is_count_in) {
        return 9;
    }

    /* Each change must preserve the remaining clicks and finish on beat 1. */
    const char *cases[] = {"style change", "drums enabled", "drums enabled then disabled"};
    int failures = 0;
    for (unsigned scenario = 0; scenario < 3; ++scenario) {
        bool ok = gp100_rhythm_player_update(&player, 0u, false, 120u);
        gp100_rhythm_player_request_count_in(&player, GP100_RHYTHM_COUNT_IN_ONLY);
        ok &= gp100_rhythm_player_update(&player, 0u, true, 120u);
        for (unsigned beat = 1u; beat <= 4u; ++beat) {
            uint16_t style = scenario == 0 && beat >= 2u ? 90u : 0u;
            if (beat == 2u && scenario != 0) {
                gp100_rhythm_player_request_count_in(&player, GP100_RHYTHM_COUNT_IN_THEN_PATTERN);
            } else if (beat == 3u && scenario == 2) {
                gp100_rhythm_player_request_count_in(&player, GP100_RHYTHM_COUNT_IN_ONLY);
            }
            player.trigger_count = 0u;
            log.pending = 120u;
            ok &= gp100_rhythm_player_update(&player, style, true, 120u);
            if (beat < 4u) {
                ok &= !player.count_in_done && player.count_in_beat == beat + 1u &&
                      player.trigger_count == 1u && last_trigger(&player) == hat;
            }
        }
        if (scenario == 1) {
            ok &= !player.pattern_is_count_in && player.trigger_count == 1u &&
                  last_trigger(&player) == ((2u << 8) | 70u);
        } else {
            ok &= player.trigger_count == 0u && player.current_pattern == (scenario == 0 ? 90u : 0u);
        }
        if (!ok || !player.count_in_done) {
            fprintf(stderr, "recording count-in failed after %s\n", cases[scenario]);
            ++failures;
        }
    }
    if (failures != 0) {
        return 11;
    }

    /* A metronome style: beat 1 plays on the ride bell. */
    if (!gp100_rhythm_player_update(&player, 90u, false, 120u) ||
        !gp100_rhythm_player_update(&player, 90u, true, 120u) ||
        last_trigger(&player) != bell) {
        return 10;
    }
    return 0;
}

/* The count-in is one bar of the selected pattern: 3/4 -> 3 quarters,
 * 6/8 -> 6 eighths, anything without a meter -> 4 quarters. */
static int test_count_in_follows_meter(void)
{
    static uint16_t events[GP100_RHYTHM_PATTERN_EVENTS];
    static gp100_rhythm_pattern_t patterns[100];
    static int16_t pcm[GP100_RHYTHM_BLOCK_SAMPLES];
    static gp100_rhythm_sample_t samples[13];
    static const struct { uint16_t pattern; uint8_t beats; uint32_t step; } cases[] = {
        {92u, 3u, 120u}, {97u, 6u, 60u}, {99u, 9u, 60u}, {93u, 4u, 120u}, {5u, 4u, 120u},
    };
    gp100_rhythm_player_t player;
    clock_log_t log = {0};
    const gp100_rhythm_clock_t clock = {
        clock_start, clock_stop, clock_set_tempo, clock_drain, &log
    };

    fill_pattern(events, UINT16_C(0xffff));
    events[0] = UINT16_C(0x8000) | (6u << 8) | 100u;
    events[1] = 120u;
    for (size_t i = 0u; i < 100u; ++i) {
        patterns[i].events = events;
        patterns[i].event_count = GP100_RHYTHM_PATTERN_EVENTS;
    }
    for (size_t i = 0u; i < 13u; ++i) {
        samples[i].pcm = pcm;
        samples[i].block_count = 1u;
    }
    if (!gp100_rhythm_player_init(&player, patterns, 100u, samples, 13u, &clock)) {
        return 1;
    }
    player.meters = gp100_rhythm_factory_meters;
    gp100_rhythm_player_reset(&player);
    if (player.meters != gp100_rhythm_factory_meters) {
        return 2;
    }
    for (size_t c = 0u; c < sizeof(cases) / sizeof(cases[0]); ++c) {
        if (!gp100_rhythm_player_update(&player, cases[c].pattern, false, 120u)) {
            return 3;
        }
        gp100_rhythm_player_request_count_in(&player, GP100_RHYTHM_COUNT_IN_ONLY);
        log.pending = 0u;
        if (!gp100_rhythm_player_update(&player, cases[c].pattern, true, 120u) ||
            player.count_in_beats != cases[c].beats || player.count_in_beat != 1u) {
            return 4;
        }
        for (uint8_t beat = 2u; beat <= cases[c].beats; ++beat) {
            log.pending = cases[c].step - 1u;   /* one tick short: still on the beat before */
            if (!gp100_rhythm_player_update(&player, cases[c].pattern, true, 120u) ||
                player.count_in_beat != beat - 1u) {
                return 5;
            }
            log.pending = 1u;
            if (!gp100_rhythm_player_update(&player, cases[c].pattern, true, 120u) ||
                player.count_in_beat != beat) {
                return 6;
            }
        }
        log.pending = cases[c].step;
        if (!gp100_rhythm_player_update(&player, cases[c].pattern, true, 120u) ||
            !player.count_in_done) {
            return 7;
        }
        if (!gp100_rhythm_player_update(&player, cases[c].pattern, false, 120u)) {
            return 8;
        }
    }
    return 0;
}

/* Frame clock: ticks follow audio frames exactly, with no drift over a long
 * run, and hand out the previous block's ticks (none right after start). */
static int test_frame_clock(void)
{
    static const uint16_t tempos[] = {120u, 113u, 97u, 250u, 10u};
    gp100_rhythm_frame_clock_t fc;
    gp100_rhythm_clock_t clock;

    gp100_rhythm_frame_clock_bind(&fc, &clock);
    for (size_t t = 0u; t < sizeof(tempos) / sizeof(tempos[0]); ++t) {
        const uint64_t blocks = 41344u * 10u;   /* about ten minutes */
        uint64_t total = 0u;

        if (!clock.set_tempo_bpm(clock.context, tempos[t]) || !clock.start(clock.context) ||
            clock.drain_pending(clock.context) != 0u) {
            return 1;
        }
        for (uint64_t b = 1u; b < blocks; ++b) {
            total += clock.drain_pending(clock.context);
        }
        /* Ticks of the first (blocks - 1) blocks, rounded down, exactly. */
        if (total != (blocks - 1u) * 64u * tempos[t] * 120u / (60u * 44100u)) {
            fprintf(stderr, "frame clock at %u BPM: %llu ticks\n", tempos[t],
                    (unsigned long long)total);
            return 2;
        }
        clock.stop(clock.context);
        if (clock.drain_pending(clock.context) > 1u || clock.drain_pending(clock.context) != 0u) {
            return 3;
        }
    }
    return clock.set_tempo_bpm(clock.context, 9u) ? 4 : 0;
}

/* Count-in sounds and volume from the settings: the usual ones for 0, an empty or silent sound falls back, the volume
 * changes only the clicks, and a change during a count-in does not break it. */
static int test_count_in_settings(void)
{
    static uint16_t events[GP100_RHYTHM_PATTERN_EVENTS];
    static gp100_rhythm_pattern_t patterns[1];
    static int16_t pcm[GP100_RHYTHM_BLOCK_SAMPLES * 4], silence[GP100_RHYTHM_BLOCK_SAMPLES * 4];
    static gp100_rhythm_sample_t samples[13];
    static int32_t mono[GP100_RHYTHM_BLOCK_SAMPLES];
    gp100_rhythm_player_t player;
    clock_log_t log = {0};
    const gp100_rhythm_clock_t clock = {clock_start, clock_stop, clock_set_tempo, clock_drain, &log};

    fill_pattern(events, UINT16_C(0xffff));
    events[0] = UINT16_C(0x8000) | (1u << 8) | 90u;
    events[1] = 480u;
    patterns[0].events = events;
    patterns[0].event_count = GP100_RHYTHM_PATTERN_EVENTS;
    for (size_t i = 0u; i < GP100_RHYTHM_BLOCK_SAMPLES * 4; ++i) pcm[i] = 1000;
    for (size_t i = 0u; i < 13u; ++i) {
        samples[i].pcm = pcm;
        samples[i].block_count = 4u;
    }
    samples[2].block_count = 0u;               /* sound 3 is empty, sound 4 silent */
    samples[3].pcm = silence;
    if (!gp100_rhythm_player_init(&player, patterns, 1u, samples, 13u, &clock) ||
        !gp100_rhythm_player_update(&player, 0u, false, 120u)) {
        return 1;
    }
    const struct { uint8_t first, other; uint16_t one, rest; } cases[] = {
        {0u, 0u, 11u, 6u}, {1u, 13u, 0u, 12u}, {3u, 4u, 11u, 6u}, {14u, 200u, 11u, 6u}};
    for (size_t c = 0u; c < sizeof(cases) / sizeof(cases[0]); ++c) {
        gp100_rhythm_player_set_count_in(&player, cases[c].first, cases[c].other, 0u);
        if (!gp100_rhythm_player_update(&player, 0u, false, 120u)) return 2;
        player.trigger_count = 0u;
        gp100_rhythm_player_request_count_in(&player, GP100_RHYTHM_COUNT_IN_THEN_PATTERN);
        if (!gp100_rhythm_player_update(&player, 0u, true, 120u) ||
            last_trigger(&player) != (uint16_t)((cases[c].one << 8) | 110u)) return 3;
        log.pending = 120u;
        if (!gp100_rhythm_player_update(&player, 0u, true, 120u) ||
            last_trigger(&player) != (uint16_t)((cases[c].rest << 8) | 100u)) return 4;
    }

    /* 200 %: the click is twice as loud, the pattern after it is not */
    gp100_rhythm_player_set_count_in(&player, 0u, 0u, 0u);
    (void)gp100_rhythm_player_update(&player, 0u, false, 120u);
    gp100_rhythm_player_reset(&player);
    (void)gp100_rhythm_player_update(&player, 0u, false, 120u);
    gp100_rhythm_player_set_count_in(&player, 0u, 0u, 200u);
    gp100_rhythm_player_request_count_in(&player, GP100_RHYTHM_COUNT_IN_THEN_PATTERN);
    if (!gp100_rhythm_player_update(&player, 0u, true, 120u) || !gp100_rhythm_player_render(&player, mono, GP100_RHYTHM_BLOCK_SAMPLES) ||
        player.voices[0].gain != 220u || player.silent_samples != ((1u << 2) | (1u << 3))) return 5;
    /* changed while the bar plays: the bar keeps its sounds, the next click has the new volume */
    gp100_rhythm_player_set_count_in(&player, 1u, 1u, 50u);
    log.pending = 120u;
    if (!gp100_rhythm_player_update(&player, 0u, true, 120u) ||
        last_trigger(&player) != (uint16_t)((6u << 8) | 100u)) return 6;
    (void)gp100_rhythm_player_render(&player, mono, GP100_RHYTHM_BLOCK_SAMPLES);
    bool halved = false;
    for (size_t v = 0u; v < GP100_RHYTHM_MAX_VOICES; ++v) halved |= player.voices[v].blocks_remaining != 0u && player.voices[v].gain == 50u;
    if (!halved) return 7;
    for (int beat = 0; beat < 3; ++beat) {
        log.pending = 120u;
        if (!gp100_rhythm_player_update(&player, 0u, true, 120u)) return 8;
    }
    for (int i = 0; i < 12; ++i) (void)gp100_rhythm_player_render(&player, mono, GP100_RHYTHM_BLOCK_SAMPLES);
    if (player.pattern_is_count_in) return 9;
    log.pending = 480u;
    (void)gp100_rhythm_player_update(&player, 0u, true, 120u);
    (void)gp100_rhythm_player_render(&player, mono, GP100_RHYTHM_BLOCK_SAMPLES);
    for (size_t v = 0u; v < GP100_RHYTHM_MAX_VOICES; ++v) {
        if (player.voices[v].blocks_remaining != 0u && player.voices[v].gain != 90u) return 10;
    }
    return 0;
}

int main(void)
{
    int result = test_sequencer_and_voice_pipeline();
    if (result == 0) {
        result = test_count_in_settings();
        if (result != 0) {
            fprintf(stderr, "count-in settings test failed: %d\n", result);
            return 80 + result;
        }
    }

    if (result != 0) {
        fprintf(stderr, "sequencer/voice test failed: %d\n", result);
        return 10 + result;
    }
    result = test_saturation_and_queue_limit();
    if (result != 0) {
        fprintf(stderr, "saturation/queue test failed: %d\n", result);
        return 20 + result;
    }
    result = test_validation_and_malformed_pattern();
    if (result != 0) {
        fprintf(stderr, "validation test failed: %d\n", result);
        return 30 + result;
    }
    result = test_count_in_and_metronome_accent();
    if (result != 0) {
        fprintf(stderr, "count-in test failed: %d\n", result);
        return 40 + result;
    }
    result = test_count_in_follows_meter();
    if (result != 0) {
        fprintf(stderr, "count-in meter test failed: %d\n", result);
        return 60 + result;
    }
    result = test_frame_clock();
    if (result != 0) {
        fprintf(stderr, "frame clock test failed: %d\n", result);
        return 50 + result;
    }
    return 0;
}
