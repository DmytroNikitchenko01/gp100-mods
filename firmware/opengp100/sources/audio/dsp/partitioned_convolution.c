#include "partitioned_convolution.h"

#include <math.h>
#include <stdint.h>
#include <string.h>

#define GP100_TWO_PI 6.2831853071795864769f

/* Index k of a 128-point sequence goes to bitrev7(k) before the in-place butterflies. Writing the inputs there
 * directly does the permutation the FFT used to do with swaps; the values in each position are the same. */
static const uint8_t s_bit_reverse[GP100_PARTITIONED_CONVOLUTION_FFT_SAMPLES] = {
    0,64,32,96,16,80,48,112,8,72,40,104,24,88,56,120,4,68,36,100,20,84,52,116,12,76,44,108,28,92,60,124,
    2,66,34,98,18,82,50,114,10,74,42,106,26,90,58,122,6,70,38,102,22,86,54,118,14,78,46,110,30,94,62,126,
    1,65,33,97,17,81,49,113,9,73,41,105,25,89,57,121,5,69,37,101,21,85,53,117,13,77,45,109,29,93,61,125,
    3,67,35,99,19,83,51,115,11,75,43,107,27,91,59,123,7,71,39,103,23,87,55,119,15,79,47,111,31,95,63,127,
};

/* Radix-2 butterflies on input already in bit-reversed order (no scaling), from stage first_length on. */
static void fft_butterflies(
    const gp100_partitioned_convolution_t *state,
    gp100_complex_t values[GP100_PARTITIONED_CONVOLUTION_FFT_SAMPLES],
    bool inverse, size_t first_length)
{
    const size_t count = GP100_PARTITIONED_CONVOLUTION_FFT_SAMPLES;
    size_t index;
    size_t length;

    for (length = first_length; length <= count; length <<= 1u) {
        size_t half = length >> 1u;
        size_t twiddle_step = count / length;
        size_t offset;

        /* Butterflies at the same offset share a twiddle across the stage. */
        for (offset = 0u; offset < half; ++offset) {
            const gp100_complex_t twiddle =
                state->twiddle[offset * twiddle_step];
            const float twiddle_real = twiddle.real;
            const float twiddle_imaginary = inverse
                ? -twiddle.imaginary : twiddle.imaginary;

            for (index = offset; index < count; index += length) {
                const gp100_complex_t even = values[index];
                const gp100_complex_t odd = values[index + half];
                gp100_complex_t rotated;

                rotated.real = odd.real * twiddle_real -
                    odd.imaginary * twiddle_imaginary;
                rotated.imaginary = odd.real * twiddle_imaginary +
                    odd.imaginary * twiddle_real;
                values[index].real = even.real + rotated.real;
                values[index].imaginary = even.imaginary + rotated.imaginary;
                values[index + half].real = even.real - rotated.real;
                values[index + half].imaginary =
                    even.imaginary - rotated.imaginary;
            }
        }
    }
}

/* Forward FFT of 64 real samples zero-padded to 128 (written straight into bit-reversed order). */
static void fft_real_block(const gp100_partitioned_convolution_t *state,
                           const float *block,
                           gp100_complex_t values[GP100_PARTITIONED_CONVOLUTION_FFT_SAMPLES])
{
    size_t index;

    /* The samples land on the even positions, the zero padding on the odd ones, so the first stage's butterflies
     * (twiddle 1, odd input 0) give the sample twice: x + 0 above (which turns -0 into +0, as the butterfly did)
     * and x - 0 = x below; the imaginary parts stay +0. */
    for (index = 0u; index < GP100_PARTITIONED_CONVOLUTION_FFT_SAMPLES; index += 2u) {
        const float sample = block[s_bit_reverse[index]];
        values[index].real = sample + 0.0f;
        values[index].imaginary = 0.0f;
        values[index + 1u].real = sample;
        values[index + 1u].imaginary = 0.0f;
    }
    fft_butterflies(state, values, false, 4u);
}

/* The spectra of the impulse's partitions. Returns the partitions up to the last one with a nonzero tap, at least 1. */
static size_t transform_impulse(gp100_partitioned_convolution_t *state, const float *impulse,
                                gp100_complex_t *impulse_spectra)
{
    const size_t block = GP100_PARTITIONED_CONVOLUTION_BLOCK_SAMPLES;
    const size_t fft_count = GP100_PARTITIONED_CONVOLUTION_FFT_SAMPLES;
    const size_t real_bins = fft_count / 2u + 1u;
    size_t index;
    size_t partition;

    for (partition = 0u; partition < state->partition_count; ++partition) {
        gp100_complex_t *spectrum =
            &impulse_spectra[partition * real_bins];

        fft_real_block(state, &impulse[partition * block], state->fft_work);
        /* The inverse FFT's 1/128 is folded in here: scaling by a power of two is exact, so every later product,
         * sum and butterfly gives the scaled value of the old one, and the output is the same bit for bit. */
        for (index = 0u; index < real_bins; ++index) {
            spectrum[index].real = state->fft_work[index].real * (1.0f / (float)fft_count);
            spectrum[index].imaginary = state->fft_work[index].imaginary * (1.0f / (float)fft_count);
        }
    }
    for (index = state->partition_count * block; index > 0u; --index) {
        if (impulse[index - 1u] != 0.0f) {
            return (index - 1u) / block + 1u;
        }
    }
    return 1u;
}

bool gp100_partitioned_convolution_initialize(
    gp100_partitioned_convolution_t *state,
    const float *impulse,
    size_t tap_count,
    gp100_complex_t *impulse_spectra,
    size_t impulse_spectra_capacity,
    gp100_complex_t *input_spectra,
    size_t input_spectra_capacity)
{
    const size_t block = GP100_PARTITIONED_CONVOLUTION_BLOCK_SAMPLES;
    const size_t fft_count =
        GP100_PARTITIONED_CONVOLUTION_FFT_SAMPLES;
    const size_t real_bins = fft_count / 2u + 1u;
    size_t required_spectra;
    size_t partition_count;
    size_t index;

    if (state == NULL || impulse == NULL || impulse_spectra == NULL ||
        input_spectra == NULL || tap_count == 0u || tap_count % block != 0u) {
        return false;
    }
    partition_count = tap_count / block;
    if (partition_count > SIZE_MAX / fft_count) {
        return false;
    }
    required_spectra = partition_count * real_bins;
    if (impulse_spectra_capacity < required_spectra ||
        input_spectra_capacity < required_spectra) {
        return false;
    }
    for (index = 0u; index < tap_count; ++index) {
        if (!isfinite(impulse[index])) {
            return false;
        }
    }

    memset(state, 0, sizeof(*state));
    state->impulse_spectra = impulse_spectra;
    state->input_spectra = input_spectra;
    state->partition_count = partition_count;
    for (index = 0u; index < fft_count / 2u; ++index) {
        float angle = -GP100_TWO_PI * (float)index / (float)fft_count;

        state->twiddle[index].real = cosf(angle);
        state->twiddle[index].imaginary = sinf(angle);
    }
    state->active_partitions = transform_impulse(state, impulse, impulse_spectra);
    /* Last: the caller may have built the impulse in this array. */
    memset(input_spectra, 0,
           required_spectra * sizeof(input_spectra[0]));
    state->configured = true;
    return true;
}

size_t gp100_partitioned_convolution_transform(
    gp100_partitioned_convolution_t *state,
    const float *impulse,
    gp100_complex_t *spectra)
{
    for (size_t index = 0u; index < state->partition_count * GP100_PARTITIONED_CONVOLUTION_BLOCK_SAMPLES; ++index) {
        if (!isfinite(impulse[index])) {
            return 0u;
        }
    }
    return transform_impulse(state, impulse, spectra);
}

void gp100_partitioned_convolution_clear_history(
    gp100_partitioned_convolution_t *state)
{
    const size_t real_bins = GP100_PARTITIONED_CONVOLUTION_FFT_SAMPLES / 2u + 1u;

    if (state == NULL || !state->configured) {
        return;
    }
    memset(state->input_spectra, 0,
           state->partition_count * real_bins * sizeof(state->input_spectra[0]));
    memset(state->overlap, 0, sizeof(state->overlap));
    state->spectrum_position = 0u;
}

bool gp100_partitioned_convolution_process(
    gp100_partitioned_convolution_t *state,
    float *samples,
    size_t sample_count)
{
    const size_t block = GP100_PARTITIONED_CONVOLUTION_BLOCK_SAMPLES;
    const size_t fft_count =
        GP100_PARTITIONED_CONVOLUTION_FFT_SAMPLES;
    const size_t real_bins = fft_count / 2u + 1u;
    size_t sample_offset;

    if (state == NULL || !state->configured ||
        sample_count % block != 0u ||
        (sample_count != 0u && samples == NULL)) {
        return false;
    }

    for (sample_offset = 0u; sample_offset < sample_count;
         sample_offset += block) {
        const size_t partitions = state->partition_count;
        const size_t active = state->active_partitions;
        const size_t position = state->spectrum_position;
        const size_t first_end = position < active ? position + 1u : active;
        gp100_complex_t *const input_spectrum =
            &state->input_spectra[position * real_bins];
        gp100_complex_t *const spectrum = state->fft_work;
        gp100_complex_t *const output = state->fft_accumulator;
        size_t bin;

        fft_real_block(state, &samples[sample_offset], spectrum);

        /* Real signals have conjugate-symmetric spectra. Accumulate only DC through Nyquist, one bin at a time over
         * all partitions (in registers, in the same order as before: partition 0 first), and write each bin and its
         * mirror straight into the inverse FFT's bit-reversed order. */
        for (bin = 0u; bin < real_bins; ++bin) {
            const gp100_complex_t *impulse_spectrum = &state->impulse_spectra[bin];
            const gp100_complex_t *history_spectrum;
            const gp100_complex_t current = spectrum[bin];
            float real = 0.0f;
            float imaginary = 0.0f;
            size_t partition;

            input_spectrum[bin] = current;
            real += impulse_spectrum->real * current.real -
                impulse_spectrum->imaginary * current.imaginary;
            imaginary += impulse_spectrum->real * current.imaginary +
                impulse_spectrum->imaginary * current.real;
            /* partitions 1..position: history slots position-1 .. 0 */
            history_spectrum = input_spectrum + bin;
            for (partition = 1u; partition < first_end; ++partition) {
                impulse_spectrum += real_bins;
                history_spectrum -= real_bins;
                real += impulse_spectrum->real * history_spectrum->real -
                    impulse_spectrum->imaginary * history_spectrum->imaginary;
                imaginary += impulse_spectrum->real * history_spectrum->imaginary +
                    impulse_spectrum->imaginary * history_spectrum->real;
            }
            /* partitions position+1 .. partitions-1: history slots partitions-1 .. position+1 */
            history_spectrum = &state->input_spectra[partitions * real_bins + bin];
            for (; partition < active; ++partition) {
                impulse_spectrum += real_bins;
                history_spectrum -= real_bins;
                real += impulse_spectrum->real * history_spectrum->real -
                    impulse_spectrum->imaginary * history_spectrum->imaginary;
                imaginary += impulse_spectrum->real * history_spectrum->imaginary +
                    impulse_spectrum->imaginary * history_spectrum->real;
            }
            if (bin == 0u || bin == fft_count / 2u) {
                output[s_bit_reverse[bin]].real = real;
                output[s_bit_reverse[bin]].imaginary = 0.0f;
            } else {
                output[s_bit_reverse[bin]].real = real;
                output[s_bit_reverse[bin]].imaginary = imaginary;
                output[s_bit_reverse[fft_count - bin]].real = real;
                output[s_bit_reverse[fft_count - bin]].imaginary = -imaginary;
            }
        }
        fft_butterflies(state, output, true, 2u);
        for (bin = 0u; bin < block; ++bin) {
            samples[sample_offset + bin] =
                output[bin].real + state->overlap[bin];
            state->overlap[bin] = output[bin + block].real;
        }
        state->spectrum_position = position + 1u == partitions ? 0u : position + 1u;
    }
    return true;
}

void gp100_partitioned_convolution_process_pair(
    gp100_partitioned_convolution_t *state,
    const gp100_complex_t *second_spectra,
    size_t second_active,
    float *second_overlap,
    float *samples,
    float *second)
{
    const size_t block = GP100_PARTITIONED_CONVOLUTION_BLOCK_SAMPLES;
    const size_t fft_count = GP100_PARTITIONED_CONVOLUTION_FFT_SAMPLES;
    const size_t real_bins = fft_count / 2u + 1u;
    const size_t partitions = state->partition_count;
    const size_t active = state->active_partitions > second_active ? state->active_partitions : second_active;
    const size_t position = state->spectrum_position;
    const size_t first_end = position < active ? position + 1u : active;
    gp100_complex_t *const input_spectrum = &state->input_spectra[position * real_bins];
    gp100_complex_t *const output = state->fft_accumulator;

    fft_real_block(state, samples, state->fft_work);
    for (size_t bin = 0u; bin < real_bins; ++bin) {
        const gp100_complex_t *first_spectrum = &state->impulse_spectra[bin];
        const gp100_complex_t *other_spectrum = &second_spectra[bin];
        const gp100_complex_t *history = input_spectrum + bin;
        float first_real = 0.0f;
        float first_imaginary = 0.0f;
        float other_real = 0.0f;
        float other_imaginary = 0.0f;

        input_spectrum[bin] = state->fft_work[bin];
        for (size_t partition = 0u; partition < active; ++partition) {
            if (partition == first_end) {
                history += partitions * real_bins;      /* round the ring */
            }
            const float real = history->real;
            const float imaginary = history->imaginary;
            first_real += first_spectrum->real * real - first_spectrum->imaginary * imaginary;
            first_imaginary += first_spectrum->real * imaginary + first_spectrum->imaginary * real;
            other_real += other_spectrum->real * real - other_spectrum->imaginary * imaginary;
            other_imaginary += other_spectrum->real * imaginary + other_spectrum->imaginary * real;
            first_spectrum += real_bins;
            other_spectrum += real_bins;
            history -= real_bins;
        }
        /* first + i * other: both outputs are real, so the inverse transform gives them apart. */
        output[s_bit_reverse[bin]].real = first_real - other_imaginary;
        output[s_bit_reverse[bin]].imaginary = first_imaginary + other_real;
        if (bin == 0u || bin == fft_count / 2u) {
            output[s_bit_reverse[bin]].real = first_real;
            output[s_bit_reverse[bin]].imaginary = other_real;
        } else {
            output[s_bit_reverse[fft_count - bin]].real = first_real + other_imaginary;
            output[s_bit_reverse[fft_count - bin]].imaginary = other_real - first_imaginary;
        }
    }
    fft_butterflies(state, output, true, 2u);
    for (size_t index = 0u; index < block; ++index) {
        samples[index] = output[index].real + state->overlap[index];
        state->overlap[index] = output[index + block].real;
        second[index] = output[index].imaginary + second_overlap[index];
        second_overlap[index] = output[index + block].imaginary;
    }
    state->spectrum_position = position + 1u == partitions ? 0u : position + 1u;
}
