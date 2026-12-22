/* Round trip through the pedal's USB sound card, as an audio program sees it.
 *
 * Needs the bench build with its loopback on (usbloop.py switches it): the pedal then sends back what it is sent. The
 * two ALSA streams are linked, so they start together; a burst written at playback frame n that is read at capture
 * frame m gives m - n: everything between the program's buffers, without the program's own periods.
 * Declares the few libasound functions itself, so the alsa headers are not needed:
 *   gcc -O2 -o usbloop usbloop.c -l:libasound.so.2
 *   ./usbloop hw:4 PERIOD PERIODS SECONDS      prints one JSON line */
#define _GNU_SOURCE
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sched.h>
#include <sys/mman.h>
#include <sys/resource.h>
#include <unistd.h>

typedef struct snd_pcm snd_pcm_t;
typedef struct snd_pcm_hw_params snd_pcm_hw_params_t;
typedef struct snd_pcm_sw_params snd_pcm_sw_params_t;
typedef unsigned long uframes;
int snd_pcm_open(snd_pcm_t **, const char *, int, int);
int snd_pcm_hw_params_malloc(snd_pcm_hw_params_t **);
int snd_pcm_hw_params_any(snd_pcm_t *, snd_pcm_hw_params_t *);
int snd_pcm_hw_params_set_access(snd_pcm_t *, snd_pcm_hw_params_t *, int);
int snd_pcm_hw_params_set_format(snd_pcm_t *, snd_pcm_hw_params_t *, int);
int snd_pcm_hw_params_set_channels(snd_pcm_t *, snd_pcm_hw_params_t *, unsigned);
int snd_pcm_hw_params_set_rate(snd_pcm_t *, snd_pcm_hw_params_t *, unsigned, int);
int snd_pcm_hw_params_set_period_size(snd_pcm_t *, snd_pcm_hw_params_t *, uframes, int);
int snd_pcm_hw_params_set_buffer_size(snd_pcm_t *, snd_pcm_hw_params_t *, uframes);
int snd_pcm_hw_params(snd_pcm_t *, snd_pcm_hw_params_t *);
int snd_pcm_sw_params_malloc(snd_pcm_sw_params_t **);
int snd_pcm_sw_params_current(snd_pcm_t *, snd_pcm_sw_params_t *);
int snd_pcm_sw_params_set_start_threshold(snd_pcm_t *, snd_pcm_sw_params_t *, uframes);
int snd_pcm_sw_params(snd_pcm_t *, snd_pcm_sw_params_t *);
int snd_pcm_link(snd_pcm_t *, snd_pcm_t *);
int snd_pcm_prepare(snd_pcm_t *);
int snd_pcm_start(snd_pcm_t *);
int snd_pcm_close(snd_pcm_t *);
long snd_pcm_readi(snd_pcm_t *, void *, uframes);
long snd_pcm_writei(snd_pcm_t *, const void *, uframes);
const char *snd_strerror(int);

#define CHECK(x) do { const long r_ = (long)(x); if (r_ < 0) { \
    printf("{\"error\": \"%s: %s\"}\n", #x, snd_strerror((int)r_)); return 1; } } while (0)

enum { RATE = 44100, BURST = 48, EVERY = 11025, MAX = 4096 };

static int32_t burst[BURST];

static int setup(snd_pcm_t *pcm, uframes period, unsigned periods)
{
    snd_pcm_hw_params_t *hw;
    snd_pcm_sw_params_t *sw;
    CHECK(snd_pcm_hw_params_malloc(&hw));
    CHECK(snd_pcm_hw_params_any(pcm, hw));
    CHECK(snd_pcm_hw_params_set_access(pcm, hw, 3));            /* RW_INTERLEAVED */
    CHECK(snd_pcm_hw_params_set_format(pcm, hw, 10));           /* S32_LE */
    CHECK(snd_pcm_hw_params_set_channels(pcm, hw, 2u));
    CHECK(snd_pcm_hw_params_set_rate(pcm, hw, RATE, 0));
    CHECK(snd_pcm_hw_params_set_period_size(pcm, hw, period, 0));
    CHECK(snd_pcm_hw_params_set_buffer_size(pcm, hw, period * periods));
    CHECK(snd_pcm_hw_params(pcm, hw));
    CHECK(snd_pcm_sw_params_malloc(&sw));
    CHECK(snd_pcm_sw_params_current(pcm, sw));
    CHECK(snd_pcm_sw_params_set_start_threshold(pcm, sw, 0x7fffffff));
    CHECK(snd_pcm_sw_params(pcm, sw));
    return 0;
}

/* Real-time priority the way audio programs get it on a desktop: from RealtimeKit. Without it the scheduler lets the
 * stream run dry now and then, and the pedal gets the blame. */
static int make_realtime(void)
{
    const struct sched_param high = {.sched_priority = 20};
    const struct rlimit limit = {200000, 200000};
    char command[256];

    if (sched_setscheduler(0, SCHED_FIFO, &high) == 0) return 1;
    (void)setrlimit(RLIMIT_RTTIME, &limit);
    (void)snprintf(command, sizeof(command), "busctl --system call org.freedesktop.RealtimeKit1 /org/freedesktop/RealtimeKit1 "
                   "org.freedesktop.RealtimeKit1 MakeThreadRealtimeWithPID ttu %d %d 20 >/dev/null", (int)getpid(), (int)getpid());
    return system(command) == 0 && (sched_getscheduler(0) & ~SCHED_RESET_ON_FORK) != SCHED_OTHER;
}

int main(int argc, char **argv)
{
    if (argc != 5) return 2;
    const uframes period = (uframes)atoi(argv[2]);
    const unsigned periods = (unsigned)atoi(argv[3]);
    const size_t total = (size_t)(atof(argv[4]) * RATE) / period * period;
    int32_t *in = calloc(total + MAX, sizeof(int32_t)), block[2 * MAX];
    snd_pcm_t *play, *capture;
    uint32_t random = 12345u;
    int xruns = 0;

    if (period > MAX || in == NULL) return 2;
    const int realtime = make_realtime();
    (void)mlockall(MCL_CURRENT | MCL_FUTURE);
    for (int i = 0; i < BURST; ++i) {
        random = random * 1664525u + 1013904223u;
        burst[i] = (int32_t)random >> 2;                        /* noise at -12 dBFS: one sharp correlation peak */
        burst[i] &= ~0xff;
    }
    CHECK(snd_pcm_open(&play, argv[1], 0, 0));
    CHECK(snd_pcm_open(&capture, argv[1], 1, 0));
    if (setup(play, period, periods) || setup(capture, period, periods)) return 1;
    CHECK(snd_pcm_link(play, capture));
    memset(block, 0, sizeof(block));
    for (unsigned i = 0; i < periods; ++i) CHECK(snd_pcm_writei(play, block, period));
    CHECK(snd_pcm_start(play));
    size_t written = periods * period, got = 0;
    while (got < total) {
        const long r = snd_pcm_readi(capture, block, period);
        if (r != (long)period) { ++xruns; break; }
        for (uframes i = 0; i < period; ++i) in[got + i] = block[2 * i];
        got += period;
        for (uframes i = 0; i < period; ++i) {
            const size_t at = (written + i) % EVERY;
            block[2 * i] = block[2 * i + 1] = at < BURST ? burst[at] : 0;
        }
        const long w = snd_pcm_writei(play, block, period);
        if (w != (long)period) { ++xruns; break; }
        written += period;
    }
    /* Correlate around every burst that was heard. */
    int first = -1, low = 1 << 30, high_ = -1, count = 0, exact = 0, missing = 0;
    long sum = 0;
    double gain = 0.0;
    const char *list = getenv("USBLOOP_LIST");
    for (size_t n = EVERY; n + 3000u < got; n += EVERY) {
        if (n < periods * period) continue;
        double best = 0.0;
        int at = -1;
        for (int d = 0; d < 2900; ++d) {
            double c = 0.0;
            for (int i = 0; i < BURST; ++i) c += (double)in[n + (size_t)d + (size_t)i] * burst[i] * 0x1p-60;
            if (c > best) { best = c; at = d; }
        }
        double energy = 0.0;
        for (int i = 0; i < BURST; ++i) energy += (double)burst[i] * burst[i] * 0x1p-60;
        if (list) fprintf(stderr, "%.2fs:%d ", (double)n / RATE, at);
        if (at < 0 || best < 0.2 * energy) { ++missing; continue; }
        gain += best / energy;
        /* exact: what comes back is the burst times one gain, to 1 part in 100,000: nothing was resampled */
        double off = 0.0;
        for (int i = 0; i < BURST; ++i) {
            const double d = in[n + (size_t)at + (size_t)i] - best / energy * burst[i];
            off += d * d * 0x1p-60;
        }
        exact += off < 1e-10 * best;
        if (first < 0) first = at;
        low = at < low ? at : low;
        high_ = at > high_ ? at : high_;
        sum += at;
        ++count;
    }
    if (count == 0) {
        printf("{\"realtime\": %d, \"period\": %lu, \"periods\": %u, \"frames\": %zu, \"xruns\": %d, \"bursts\": 0, \"missing\": %d}\n",
               realtime, period, periods, got, xruns, missing);
        return 1;
    }
    printf("{\"realtime\": %d, \"period\": %lu, \"periods\": %u, \"frames\": %zu, \"xruns\": %d, \"bursts\": %d, \"missing\": %d, \"exact\": %d, "
           "\"first\": %d, \"min\": %d, \"max\": %d, \"mean\": %.1f, \"mean_ms\": %.2f, \"with_buffer_ms\": %.2f, \"gain\": %.3f}\n",
           realtime, period, periods, got, xruns, count, missing, exact, first, low, high_, (double)sum / count,
           1000.0 * sum / count / RATE, 1000.0 * ((double)sum / count + (double)(period * periods)) / RATE, gain / count);
    return xruns != 0;
}
