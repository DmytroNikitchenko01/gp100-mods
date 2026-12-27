#include "effect_catalog.h"

#include "audio/effects/builder/fx_slots.h"

#include "audio/effects/cab/cabinet.h"
#include "audio/effects/dynamics/studio_comp.h"
#include "audio/effects/nam/nam.h"
#include "gp100_effect_profile.h"

#include <stdio.h>
#include <string.h>

static int copy_result(const char *text, char *output, size_t output_size)
{
    size_t length;

    if (text == NULL || (output == NULL && output_size != 0u)) {
        return -1;
    }
    length = strlen(text);
    if (output_size != 0u) {
        size_t copied = length < output_size - 1u ? length : output_size - 1u;
        memcpy(output, text, copied);
        output[copied] = '\0';
    }
    return (int)length;
}

static long round_half_away_from_zero(float value)
{
    return (long)(value < 0.0f ? value - 0.5f : value + 0.5f);
}

static const char *indexed_label(const char *const *labels,
                                 size_t label_count,
                                 float value)
{
    long index = (long)value;
    return index < 0 || (size_t)index >= label_count ? "Error" : labels[index];
}

static bool uses_tempo_divisions(
    gp100_effect_family_t family,
    size_t algorithm_index,
    size_t parameter_index,
    const float stored_parameters[GP100_PARAMETERS_PER_FAMILY])
{
    gp100_parameter_rule_t baseline;
    gp100_parameter_rule_t selected;

    return stored_parameters != NULL &&
           gp100_effect_parameter_rule(family, algorithm_index,
                                            parameter_index, NULL,
                                            &baseline) &&
           gp100_effect_parameter_rule(family, algorithm_index,
                                            parameter_index,
                                            stored_parameters, &selected) &&
           selected.minimum == 0.0f && selected.maximum == 10.0f &&
           selected.default_value == 4.0f &&
           (baseline.minimum != selected.minimum ||
            baseline.maximum != selected.maximum ||
            baseline.default_value != selected.default_value);
}

#if GP100_PROFILE_PRE_FX & (UINT64_C(1) << GP100_PRE_FX_NAM)
static int format_nam(size_t parameter, float value, char *output, size_t output_size)
{
    char text[24];
    if (parameter == GP100_NAM_CAPTURE) {
        const char *label = gp100_nam_capture_label((uint16_t)round_half_away_from_zero(value));
        return copy_result(label != NULL ? label : "None", output, output_size);
    }
    const long rounded = round_half_away_from_zero(value);
    (void)snprintf(text, sizeof(text), rounded > 0 ? "+%lddB" : "%lddB", rounded);
    return copy_result(text, output, output_size);
}
#endif

#if GP100_PROFILE_PRE_FX & (UINT64_C(1) << GP100_PRE_FX_STUDIO_COMP)
static int format_studio_comp(size_t parameter, float value,
                              char *output, size_t output_size)
{
    char text[24];
    if ((parameter == GP100_STUDIO_COMP_WET || parameter == GP100_STUDIO_COMP_DRY) &&
        value <= GP100_STUDIO_COMP_MUTE_DB) {
        return copy_result("-inf", output, output_size);
    }
    if (parameter == GP100_STUDIO_COMP_RATIO && value >= GP100_STUDIO_COMP_INFINITE_RATIO) {
        return copy_result("Inf:1", output, output_size);
    }
    const long rounded = round_half_away_from_zero(value);
    switch (parameter) {
    case GP100_STUDIO_COMP_WET:
    case GP100_STUDIO_COMP_DRY:
    case GP100_STUDIO_COMP_THRESHOLD:
        (void)snprintf(text, sizeof(text), rounded > 0 ? "+%lddB" : "%lddB", rounded);
        break;
    case GP100_STUDIO_COMP_ATTACK:
    case GP100_STUDIO_COMP_RELEASE:
        (void)snprintf(text, sizeof(text), "%ldms", rounded);
        break;
    case GP100_STUDIO_COMP_RATIO:
        if (value >= GP100_STUDIO_COMP_MAX_RATIO) {
            (void)snprintf(text, sizeof(text), "%ld:1", (long)GP100_STUDIO_COMP_MAX_RATIO);
        } else if (value == (float)rounded) {
            (void)snprintf(text, sizeof(text), "%ld:1", rounded);
        } else {
            (void)snprintf(text, sizeof(text), "%.1f:1", (double)value);
        }
        break;
    default: /* Knee */
        (void)snprintf(text, sizeof(text), "%lddB", rounded);
        break;
    }
    return copy_result(text, output, output_size);
}
#endif

static int format_cabinet(size_t parameter, float value, char *output, size_t output_size)
{
    char text[24];
    const long rounded = round_half_away_from_zero(value);
    if (parameter == GP100_CABINET_SECOND) {
        const unsigned choice = gp100_cabinet_second_choice(value);
        const char *name = choice != 0u ? gp100_effect_algorithm_name(GP100_EFFECT_CABINET, choice - 1u) : "Off";
        if (name != NULL) {
            return copy_result(name, output, output_size);
        }
        (void)snprintf(text, sizeof(text), "User %02u", choice - GP100_CABINET_FACTORY_COUNT);
    } else if (parameter == GP100_CABINET_LOW_CUT || parameter == GP100_CABINET_HIGH_CUT) {
        const bool high = parameter == GP100_CABINET_HIGH_CUT;
        const float hz = high ? gp100_cabinet_high_cut_hz(value) : gp100_cabinet_low_cut_hz(value);
        if (hz == 0.0f) {
            return copy_result("Off", output, output_size);
        }
        if (high) {
            (void)snprintf(text, sizeof(text), "%.1fkHz", (double)(hz * 0.001f));
        } else {
            (void)snprintf(text, sizeof(text), "%ldHz", round_half_away_from_zero(hz));
        }
    } else if (parameter == GP100_CABINET_MIC || parameter == GP100_CABINET_BLEND) {
        (void)snprintf(text, sizeof(text), rounded > 0 ? "+%ld" : "%ld", rounded);
    } else {
        (void)snprintf(text, sizeof(text), "%ld", rounded);
    }
    return copy_result(text, output, output_size);
}

static int format_extra(const gp100_extra_parameter_t *knob, float value, char *output, size_t output_size)
{
    char text[24];
    const long rounded = round_half_away_from_zero(value);
    switch (knob->unit) {
    case GP100_EXTRA_LIST:
        if (knob->labels != NULL) {
            return copy_result(indexed_label(knob->labels, (size_t)knob->maximum + 1u, (float)rounded),
                               output, output_size);
        }
        return copy_result(rounded != 0 ? "On" : "Off", output, output_size);
    case GP100_EXTRA_HZ:
        if (value < 20.0f) {
            (void)snprintf(text, sizeof(text), "%.2fHz", (double)value);
        } else {
            (void)snprintf(text, sizeof(text), "%ldHz", rounded);
        }
        break;
    case GP100_EXTRA_MS:
        (void)snprintf(text, sizeof(text), "%ldms", rounded);
        break;
    case GP100_EXTRA_DB:
        (void)snprintf(text, sizeof(text), rounded > 0 ? "+%lddB" : "%lddB", rounded);
        break;
    case GP100_EXTRA_SIGNED:
        (void)snprintf(text, sizeof(text), rounded > 0 ? "+%ld" : "%ld", rounded);
        break;
    default:
        (void)snprintf(text, sizeof(text), "%ld", rounded);
        break;
    }
    return copy_result(text, output, output_size);
}

int gp100_effect_format_parameter_value(
    gp100_effect_family_t family,
    size_t algorithm_index,
    size_t parameter_index,
    float value,
    const float stored_parameters[GP100_PARAMETERS_PER_FAMILY],
    char *output,
    size_t output_size)
{
    static const char *const tempo_divisions[] = {
        "1/1", "1/2", "1/2D", "1/2T", "1/4", "1/4D",
        "1/4T", "1/8", "1/8D", "1/8T", "1/16"
    };
    static const char *const acoustic_modes[] = {
        "STD", "Jumbo", "ENH", "Piezo"
    };
    static const char *const instrument_modes[] = {"Guitar", "Bass"};
    static const char *const octb_ranges[] = {"Low", "Mid", "High"};
    static const char *const pitch_ranges[] = {
        "-2 Oct", "-1 Oct", "+1 Oct", "+2 Oct", "+/-1 Oct", "+/-2 Oct"
    };
    static const char *const distortion_modes[] = {
        "Normal", "Scoop", "Edge"
    };
    static const char *const temperature_modes[] = {"Cool", "Hot"};
    static const char *const psyche_stereo[] = {"Off", "Rev", "Det", "Both"};
    static const char *const rotary_speeds[] = {"Slow", "Fast"};
    static const char *const mid_ranges[] = {
        "220Hz", "450Hz", "800Hz", "1.6kHz", "3kHz"
    };
    gp100_parameter_rule_t rule;
    const char *name;
    const char *label = NULL;
    char numeric[32];
    long rounded;

    if ((output == NULL && output_size != 0u) ||
        !gp100_effect_parameter_rule(family, algorithm_index,
                                         parameter_index,
                                         stored_parameters, &rule)) {
        return -1;
    }

    {
        unsigned user_slot;
        if (family == GP100_EFFECT_MODULATION && gp100_fx_slot_for_algorithm(algorithm_index, &user_slot)) {
            return gp100_fx_slot_format_value(user_slot, parameter_index, value, output, output_size);
        }
    }
#if GP100_PROFILE_PRE_FX & (UINT64_C(1) << GP100_PRE_FX_NAM)
    if (family == GP100_EFFECT_PRE_FX && algorithm_index == GP100_PRE_FX_NAM) {
        return format_nam(parameter_index, value, output, output_size);
    }
#endif
#if GP100_PROFILE_PRE_FX & (UINT64_C(1) << GP100_PRE_FX_STUDIO_COMP)
    if (family == GP100_EFFECT_PRE_FX && algorithm_index == GP100_PRE_FX_STUDIO_COMP) {
        return format_studio_comp(parameter_index, value, output, output_size);
    }
#endif
    if (family == GP100_EFFECT_CABINET) {
        return format_cabinet(parameter_index, value, output, output_size);
    }
    if (family == GP100_EFFECT_PRE_FX && algorithm_index == GP100_PRE_FX_LIMITTER) {
        rounded = round_half_away_from_zero(value);
        const char *format = parameter_index == 2u ? "%lddB/s"
                             : rounded > 0 ? "+%lddB" : "%lddB";
        (void)snprintf(numeric, sizeof(numeric), format, rounded);
        return copy_result(numeric, output, output_size);
    }

    if (uses_tempo_divisions(family, algorithm_index, parameter_index,
                             stored_parameters)) {
        label = indexed_label(tempo_divisions,
                              sizeof(tempo_divisions) /
                                  sizeof(tempo_divisions[0]),
                              value);
    } else if (gp100_extra_effect(family, algorithm_index) != NULL) {
        return format_extra(&gp100_extra_effect(family, algorithm_index)->parameters[parameter_index], value,
                            output, output_size);
    } else if (family == GP100_EFFECT_PRE_FX && algorithm_index == 4u &&
               parameter_index == 3u) {
        label = indexed_label(acoustic_modes,
                              sizeof(acoustic_modes) /
                                  sizeof(acoustic_modes[0]),
                              value);
    } else if (family == GP100_EFFECT_PRE_FX && algorithm_index == 5u &&
               parameter_index == 4u) {
        label = indexed_label(instrument_modes,
                              sizeof(instrument_modes) /
                                  sizeof(instrument_modes[0]),
                              value);
    } else if (family == GP100_EFFECT_PRE_FX &&
               algorithm_index == 12u && parameter_index == 0u) {
        label = indexed_label(pitch_ranges,
                              sizeof(pitch_ranges) / sizeof(pitch_ranges[0]),
                              value);
    } else if (family == GP100_EFFECT_PRE_FX &&
               algorithm_index == GP100_PRE_FX_OCTB && parameter_index == 3u) {
        label = indexed_label(octb_ranges,
                              sizeof(octb_ranges) / sizeof(octb_ranges[0]),
                              (float)round_half_away_from_zero(value));
    } else if (family == GP100_EFFECT_DISTORTION &&
               algorithm_index == 13u && parameter_index == 3u) {
        label = indexed_label(distortion_modes,
                              sizeof(distortion_modes) /
                                  sizeof(distortion_modes[0]),
                              value);
    } else if (family == GP100_EFFECT_AMPLIFIER &&
               algorithm_index == 18u && parameter_index == 5u) {
        label = indexed_label(temperature_modes,
                              sizeof(temperature_modes) /
                                  sizeof(temperature_modes[0]),
                              value);
    } else if (family == GP100_EFFECT_DELAY &&
               algorithm_index == 12u && parameter_index == 8u) {
        label = indexed_label(psyche_stereo,
                              sizeof(psyche_stereo) / sizeof(psyche_stereo[0]),
                              value);
    } else if (family == GP100_EFFECT_MODULATION &&
               algorithm_index == GP100_MODULATION_ROTARY && parameter_index == 0u) {
        label = indexed_label(rotary_speeds, 2u, value);
    } else if (family == GP100_EFFECT_AMPLIFIER &&
               algorithm_index == 40u && parameter_index == 3u) {
        label = indexed_label(mid_ranges,
                              sizeof(mid_ranges) / sizeof(mid_ranges[0]),
                              value);
    }
    if (label != NULL) {
        return copy_result(label, output, output_size);
    }

    if (rule.minimum == 0.0f && rule.maximum == 1.0f) {
        static const char *const switches[] = {"Off", "On"};
        return copy_result(indexed_label(switches, 2u, value), output,
                           output_size);
    }

    name = gp100_effect_parameter_name(family, algorithm_index,
                                            parameter_index);
    if (name == NULL) {
        return -1;
    }
    if (strcmp(name, "Rate") == 0) {
        (void)snprintf(numeric, sizeof(numeric), "%.2fHz", (double)value);
    } else if ((family == GP100_EFFECT_DELAY &&
                (strcmp(name, "Time") == 0 ||
                 strcmp(name, "Time A") == 0 ||
                 strcmp(name, "Time B") == 0)) ||
               (family == GP100_EFFECT_REVERB &&
                strcmp(name, "Pre Delay") == 0)) {
        rounded = round_half_away_from_zero(value);
        (void)snprintf(numeric, sizeof(numeric), "%ldms", rounded);
    } else {
        rounded = round_half_away_from_zero(value);
        if (rounded == 0 && value < 0.0f) {
            (void)snprintf(numeric, sizeof(numeric), "-0");
        } else {
            (void)snprintf(numeric, sizeof(numeric), "%ld", rounded);
        }
    }
    return copy_result(numeric, output, output_size);
}
