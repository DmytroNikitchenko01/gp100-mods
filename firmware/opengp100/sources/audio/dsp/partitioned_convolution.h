#ifndef GP100_PARTITIONED_CONVOLUTION_H
#define GP100_PARTITIONED_CONVOLUTION_H

#include <stdbool.h>
#include <stddef.h>

#ifdef __cplusplus
extern "C" {
#endif

#define GP100_PARTITIONED_CONVOLUTION_BLOCK_SAMPLES 64u
#define GP100_PARTITIONED_CONVOLUTION_FFT_SAMPLES 128u

typedef struct gp100_complex {
    float real;
    float imaginary;
} gp100_complex_t;

typedef struct gp100_partitioned_convolution {
    gp100_complex_t *impulse_spectra;
    gp100_complex_t *input_spectra;
    size_t partition_count;
    size_t active_partitions;   /* partitions up to the last one with a nonzero tap; the rest add nothing */
    size_t spectrum_position;
    float overlap[GP100_PARTITIONED_CONVOLUTION_BLOCK_SAMPLES];
    gp100_complex_t
        fft_work[GP100_PARTITIONED_CONVOLUTION_FFT_SAMPLES];
    gp100_complex_t
        fft_accumulator[GP100_PARTITIONED_CONVOLUTION_FFT_SAMPLES];
    gp100_complex_t
        twiddle[GP100_PARTITIONED_CONVOLUTION_FFT_SAMPLES / 2u];
    bool configured;
} gp100_partitioned_convolution_t;

/*
 * Initializes a 64-sample uniform partitioned convolver. tap_count must be a
 * nonzero multiple of 64. Each caller-owned spectrum array needs
 * (tap_count / 64) * 65 complex elements and must remain alive until the
 * convolver is no longer used. impulse is only read during this call and may
 * lie at the start of input_spectra, which is cleared at the end.
 */
bool gp100_partitioned_convolution_initialize(
    gp100_partitioned_convolution_t *state,
    const float *impulse,
    size_t tap_count,
    gp100_complex_t *impulse_spectra,
    size_t impulse_spectra_capacity,
    gp100_complex_t *input_spectra,
    size_t input_spectra_capacity);

/* The spectra of another impulse of the same length, for gp100_partitioned_convolution_process_pair(). Returns its active
 * partitions (0: a value is not finite). Uses the state's work memory: not while it processes. impulse and spectra are apart. */
size_t gp100_partitioned_convolution_transform(
    gp100_partitioned_convolution_t *state,
    const float *impulse,
    gp100_complex_t *spectra);

/* Forgets the input history: the next block starts from silence, as after
 * initialize. The impulse stays. */
void gp100_partitioned_convolution_clear_history(
    gp100_partitioned_convolution_t *state);

/* Processes samples in place. sample_count must be a multiple of 64. */
bool gp100_partitioned_convolution_process(
    gp100_partitioned_convolution_t *state,
    float *samples,
    size_t sample_count);

/* One block of 64 samples through two impulses at once: `samples` becomes the first one's output, `second` gets the other's. They
 * share the input's transform and history, and one inverse transform gives both (one as its real, one as its imaginary part), so
 * the second costs only its products. second_overlap: 64 samples, zero at the start. */
void gp100_partitioned_convolution_process_pair(
    gp100_partitioned_convolution_t *state,
    const gp100_complex_t *second_spectra,
    size_t second_active,
    float *second_overlap,
    float *samples,
    float *second);

#ifdef __cplusplus
}
#endif

#endif
