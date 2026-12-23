#include "nam_rate.h"

#include <string.h>

#if defined(__ARM_ARCH_7EM__)
#define FAST_DATA __attribute__((section(".data.nam_rate_taps"), aligned(8)))
#else
#define FAST_DATA
#endif

/* From tools/design_nam_rate_filter.py: one low-pass at 529.2 kHz for both ways, its sum is 12. Within 0.06 dB up to 16 kHz, -0.2 dB
 * at 18 kHz; from 24.1 kHz -49 dB, from 32 kHz -86 dB, from 38 kHz (the images of all below 6 kHz) -106 dB.
 * In .data on purpose (not const): that is DTCM. The filters read all of it twice in a block, and the network in between
 * empties the cache. */
static float s_taps[GP100_NAM_RATE_TAPS] FAST_DATA = {
    -1.570423491e-05f, -3.263302951e-05f, -5.553667665e-05f, -8.331719611e-05f, -1.133824899e-04f, -1.413977509e-04f,
    -1.611855938e-04f, -1.648278027e-04f, -1.430089931e-04f, -8.562261702e-05f, 1.736626026e-05f, 1.748371095e-04f,
    3.932762103e-04f, 6.754818405e-04f, 1.019333393e-03f, 1.416760926e-03f, 1.853055588e-03f, 2.306651842e-03f,
    2.749488496e-03f, 3.148017967e-03f, 3.464883671e-03f, 3.661227426e-03f, 3.699526536e-03f, 3.546799166e-03f,
    3.177962202e-03f, 2.579083751e-03f, 1.750247544e-03f, 7.077428289e-04f, -5.146868097e-04f, -1.865758184e-03f,
    -3.277882299e-03f, -4.669786168e-03f, -5.950490644e-03f, -7.024503542e-03f, -7.797978828e-03f, -8.185492691e-03f,
    -8.117004448e-03f, -7.544512212e-03f, -6.447886545e-03f, -4.839374689e-03f, -2.766315612e-03f, -3.116917951e-04f,
    2.407735801e-03f, 5.245813703e-03f, 8.033837052e-03f, 1.058960042e-02f, 1.272823539e-02f, 1.427424967e-02f,
    1.507404798e-02f, 1.500811999e-02f, 1.400203490e-02f, 1.203539261e-02f, 9.147951669e-03f, 5.442283532e-03f,
    1.082486830e-03f, -3.711274869e-03f, -8.672384843e-03f, -1.350122659e-02f, -1.788189000e-02f, -2.150127993e-02f,
    -2.406955359e-02f, -2.534064567e-02f, -2.513154363e-02f, -2.333896079e-02f, -1.995212854e-02f, -1.506059152e-02f,
    -8.856135978e-03f, -1.628301834e-03f, 6.246694822e-03f, 1.432338882e-02f, 2.211017833e-02f, 2.909704871e-02f,
    3.478646646e-02f, 3.872570284e-02f, 4.053863838e-02f, 3.995500223e-02f, 3.683502516e-02f, 3.118763933e-02f,
    2.318063947e-02f, 1.314161838e-02f, 1.548987971e-03f, -1.098703051e-02f, -2.375294756e-02f, -3.596895483e-02f,
    -4.683256680e-02f, -5.556671466e-02f, -6.146963375e-02f, -6.396360520e-02f, -6.263949397e-02f, -5.729408731e-02f,
    -4.795748535e-02f, -3.490822460e-02f, -1.867441006e-02f, -1.986513274e-05f, 2.008485739e-02f, 4.050586833e-02f,
    6.000210823e-02f, 7.729180738e-02f, 9.112601382e-02f, 1.003653678e-01f, 1.040558999e-01f, 1.014994532e-01f,
    9.231440506e-02f, 7.648268584e-02f, 5.437966637e-02f, 2.678427860e-02f, -5.132287527e-03f, -3.983985275e-02f,
    -7.550383326e-02f, -1.100592894e-01f, -1.413014402e-01f, -1.669886242e-01f, -1.849528497e-01f, -1.932124804e-01f,
    -1.900812830e-01f, -1.742680483e-01f, -1.449612977e-01f, -1.018941897e-01f, -4.538562847e-02f, 2.364530759e-02f,
    1.036931894e-01f, 1.927084740e-01f, 2.881668569e-01f, 3.871630235e-01f, 4.865247862e-01f, 5.829424782e-01f,
    6.731076128e-01f, 7.538542598e-01f, 8.222963597e-01f, 8.759543204e-01f, 9.128647122e-01f, 9.316676671e-01f,
    9.316676671e-01f, 9.128647122e-01f, 8.759543204e-01f, 8.222963597e-01f, 7.538542598e-01f, 6.731076128e-01f,
    5.829424782e-01f, 4.865247862e-01f, 3.871630235e-01f, 2.881668569e-01f, 1.927084740e-01f, 1.036931894e-01f,
    2.364530759e-02f, -4.538562847e-02f, -1.018941897e-01f, -1.449612977e-01f, -1.742680483e-01f, -1.900812830e-01f,
    -1.932124804e-01f, -1.849528497e-01f, -1.669886242e-01f, -1.413014402e-01f, -1.100592894e-01f, -7.550383326e-02f,
    -3.983985275e-02f, -5.132287527e-03f, 2.678427860e-02f, 5.437966637e-02f, 7.648268584e-02f, 9.231440506e-02f,
    1.014994532e-01f, 1.040558999e-01f, 1.003653678e-01f, 9.112601382e-02f, 7.729180738e-02f, 6.000210823e-02f,
    4.050586833e-02f, 2.008485739e-02f, -1.986513274e-05f, -1.867441006e-02f, -3.490822460e-02f, -4.795748535e-02f,
    -5.729408731e-02f, -6.263949397e-02f, -6.396360520e-02f, -6.146963375e-02f, -5.556671466e-02f, -4.683256680e-02f,
    -3.596895483e-02f, -2.375294756e-02f, -1.098703051e-02f, 1.548987971e-03f, 1.314161838e-02f, 2.318063947e-02f,
    3.118763933e-02f, 3.683502516e-02f, 3.995500223e-02f, 4.053863838e-02f, 3.872570284e-02f, 3.478646646e-02f,
    2.909704871e-02f, 2.211017833e-02f, 1.432338882e-02f, 6.246694822e-03f, -1.628301834e-03f, -8.856135978e-03f,
    -1.506059152e-02f, -1.995212854e-02f, -2.333896079e-02f, -2.513154363e-02f, -2.534064567e-02f, -2.406955359e-02f,
    -2.150127993e-02f, -1.788189000e-02f, -1.350122659e-02f, -8.672384843e-03f, -3.711274869e-03f, 1.082486830e-03f,
    5.442283532e-03f, 9.147951669e-03f, 1.203539261e-02f, 1.400203490e-02f, 1.500811999e-02f, 1.507404798e-02f,
    1.427424967e-02f, 1.272823539e-02f, 1.058960042e-02f, 8.033837052e-03f, 5.245813703e-03f, 2.407735801e-03f,
    -3.116917951e-04f, -2.766315612e-03f, -4.839374689e-03f, -6.447886545e-03f, -7.544512212e-03f, -8.117004448e-03f,
    -8.185492691e-03f, -7.797978828e-03f, -7.024503542e-03f, -5.950490644e-03f, -4.669786168e-03f, -3.277882299e-03f,
    -1.865758184e-03f, -5.146868097e-04f, 7.077428289e-04f, 1.750247544e-03f, 2.579083751e-03f, 3.177962202e-03f,
    3.546799166e-03f, 3.699526536e-03f, 3.661227426e-03f, 3.464883671e-03f, 3.148017967e-03f, 2.749488496e-03f,
    2.306651842e-03f, 1.853055588e-03f, 1.416760926e-03f, 1.019333393e-03f, 6.754818405e-04f, 3.932762103e-04f,
    1.748371095e-04f, 1.736626026e-05f, -8.562261702e-05f, -1.430089931e-04f, -1.648278027e-04f, -1.611855938e-04f,
    -1.413977509e-04f, -1.133824899e-04f, -8.331719611e-05f, -5.553667665e-05f, -3.263302951e-05f, -1.570423491e-05f,
};

_Static_assert(GP100_NAM_RATE_TAPS % GP100_NAM_RATE_PEDAL_TICKS == 0u && GP100_NAM_RATE_TAPS % GP100_NAM_RATE_NET_TICKS == 0u,
               "whole filter phases at both rates");

/* Sum of every `step`-th tap from `taps` on with the samples from `newest` back. Four partial sums, so that a multiply-add does
 * not wait for the one before. */
static inline __attribute__((always_inline)) float filter(const float *taps, size_t step, const float *newest, size_t count)
{
    float s0 = 0.0f;
    float s1 = 0.0f;
    float s2 = 0.0f;
    float s3 = 0.0f;
    size_t k = 0u;

#pragma GCC unroll 8
    for (; k + 4u <= count; k += 4u) {
        s0 += taps[k * step] * newest[-(ptrdiff_t)k];
        s1 += taps[(k + 1u) * step] * newest[-(ptrdiff_t)k - 1];
        s2 += taps[(k + 2u) * step] * newest[-(ptrdiff_t)k - 2];
        s3 += taps[(k + 3u) * step] * newest[-(ptrdiff_t)k - 3];
    }
#pragma GCC unroll 4
    for (; k < count; ++k) {
        s0 += taps[k * step] * newest[-(ptrdiff_t)k];
    }
    return (s0 + s1) + (s2 + s3);
}

void gp100_nam_rate_reset(gp100_nam_rate_t *rate)
{
    memset(rate, 0, sizeof(*rate));
}

size_t gp100_nam_rate_up(gp100_nam_rate_t *rate, const float in[GP100_NAM_RATE_FRAMES], float out[GP100_NAM_RATE_MAX_FRAMES])
{
    const uint32_t block = GP100_NAM_RATE_FRAMES * GP100_NAM_RATE_PEDAL_TICKS;
    /* the network's next sample, in ticks from the oldest one kept */
    uint32_t at = GP100_NAM_RATE_PEDAL_PAST * GP100_NAM_RATE_PEDAL_TICKS - (uint32_t)rate->lead;
    const float *newest = rate->pedal + at / GP100_NAM_RATE_PEDAL_TICKS;
    uint32_t phase = at % GP100_NAM_RATE_PEDAL_TICKS;
    /* those that lie before the end of this block, in whole tiles */
    size_t count = ((size_t)rate->lead + block - 1u) / GP100_NAM_RATE_NET_TICKS + 1u;

    count -= count % GP100_NAM_RATE_TILE;
    memcpy(rate->pedal + GP100_NAM_RATE_PEDAL_PAST, in, GP100_NAM_RATE_FRAMES * sizeof(float));
    for (size_t i = 0u; i < count; ++i) {
        out[i] = filter(s_taps + phase, GP100_NAM_RATE_PEDAL_TICKS, newest, GP100_NAM_RATE_TAPS / GP100_NAM_RATE_PEDAL_TICKS);
        phase += GP100_NAM_RATE_NET_TICKS;
        if (phase >= GP100_NAM_RATE_PEDAL_TICKS) {
            phase -= GP100_NAM_RATE_PEDAL_TICKS;
            ++newest;
        }
    }
    memcpy(rate->pedal, rate->pedal + GP100_NAM_RATE_FRAMES, GP100_NAM_RATE_PEDAL_PAST * sizeof(float));   /* apart: 26 < 64 */
    return count;
}

void gp100_nam_rate_down(gp100_nam_rate_t *rate, const float *in, size_t count, float out[GP100_NAM_RATE_FRAMES])
{
    /* the pedal's next sample, in ticks from the network's oldest one kept */
    const uint32_t at = (uint32_t)((int32_t)(GP100_NAM_RATE_NET_PAST * GP100_NAM_RATE_NET_TICKS - GP100_NAM_RATE_WAIT) + rate->lead);
    const float *newest = rate->net + at / GP100_NAM_RATE_NET_TICKS;
    uint32_t phase = at % GP100_NAM_RATE_NET_TICKS;
    /* the taps add up to 12, for the way up; here they have to add up to 11 */
    const float gain = (float)GP100_NAM_RATE_NET_TICKS / (float)GP100_NAM_RATE_PEDAL_TICKS;

    memcpy(rate->net + GP100_NAM_RATE_NET_PAST, in, count * sizeof(float));
    for (size_t i = 0u; i < GP100_NAM_RATE_FRAMES; ++i) {
        out[i] = gain * filter(s_taps + phase, GP100_NAM_RATE_NET_TICKS, newest, GP100_NAM_RATE_TAPS / GP100_NAM_RATE_NET_TICKS);
        phase += GP100_NAM_RATE_PEDAL_TICKS - GP100_NAM_RATE_NET_TICKS;
        ++newest;
        if (phase >= GP100_NAM_RATE_NET_TICKS) {
            phase -= GP100_NAM_RATE_NET_TICKS;
            ++newest;
        }
    }
    memcpy(rate->net, rate->net + count, GP100_NAM_RATE_NET_PAST * sizeof(float));   /* apart: 28 < 66 */
    rate->lead += (int32_t)(GP100_NAM_RATE_FRAMES * GP100_NAM_RATE_PEDAL_TICKS) - (int32_t)(count * GP100_NAM_RATE_NET_TICKS);
}
