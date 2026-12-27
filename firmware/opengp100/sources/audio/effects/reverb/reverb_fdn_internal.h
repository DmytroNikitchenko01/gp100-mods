#ifndef GP100_REVERB_FDN_INTERNAL_H
#define GP100_REVERB_FDN_INTERNAL_H

#include "room_reverb.h"

typedef struct gp100_reverb_fdn_profile {
    uint16_t delay_samples[GP100_REVERB_LINES];
    float decay_scale;
    float decay_offset;
    float shelf_a_exponent;
    float shelf_b_exponent;
    float low_warp_angle;
    float high_warp_angle;
    float output_angle;
    float left_output_gain;
    float predelay_mod_depth;
    float predelay_mod_rate;
    bool dynamic_damping;
    bool dynamic_tone;
    bool full_matrix;
    bool filter_output_sum;
    bool dynamic_shelf_filter;
    bool shimmer_input;
    bool skip_output_filter;
    /* The all-pass that follows each line, and how far the lines move (samples to either side) and how fast (Hz). */
    uint16_t line_diffuser_samples[GP100_REVERB_LINES];
    float line_mod_depth;
    float line_mod_rate;
    /* The diffused input straight to the output: the sound answers at once instead of after the shortest line. */
    float early_gain;
    /* The reverb has the knob Pre Delay: all of the sound enters that much later. The others keep a second, fixed copy
     * behind the direct one, which thickens their start. */
    bool predelay_knob;
} gp100_reverb_fdn_profile_t;

bool gp100_reverb_fdn_reset(
    gp100_room_reverb_t *reverb,
    const gp100_reverb_fdn_profile_t *profile,
    uint8_t mix,
    uint8_t predelay,
    uint8_t decay,
    uint8_t damping,
    int8_t lo_end,
    int8_t hi_end,
    bool trail);

bool gp100_reverb_fdn_process(
    gp100_room_reverb_t *reverb,
    const gp100_reverb_fdn_profile_t *profile,
    uint8_t mix,
    uint8_t predelay,
    uint8_t decay,
    uint8_t damping,
    int8_t lo_end,
    int8_t hi_end,
    bool trail,
    float *interleaved_stereo,
    size_t frame_count,
    bool enabled);

#endif
