#include "uk900_amplifier.h"

#include <math.h>
#include <string.h>

typedef struct coefficients
{
    float b[4];
    float a[4];
    size_t order;
} coefficients_t;

static const uint16_t drive_curve[100] = {
    0,    0,    59,   99,   159,  199,  258,  298,  358,  398,  458,  517,
    557,  617,  657,  717,  756,  816,  856,  916,  976,  1016, 1075, 1115,
    1175, 1215, 1275, 1315, 1375, 1415, 1475, 1535, 1575, 1635, 1675, 1736,
    1776, 1837, 1877, 1938, 2000, 2041, 2102, 2144, 2206, 2248, 2312, 2354,
    2418, 2462, 2528, 2594, 2639, 2708, 2754, 2824, 2872, 2946, 2995, 3072,
    3150, 3204, 3286, 3343, 3430, 3490, 3583, 3647, 3746, 3815, 3922, 4034,
    4112, 4234, 4318, 4451, 4543, 4688, 4789, 4948, 5117, 5235, 5420, 5550,
    5756, 5900, 6127, 6287, 6539, 6716, 6996, 7294, 7503, 7834, 8066, 8434,
    8692, 9101, 9388, 9842};

static const uint16_t linear_curve[100] = {
    0,    0,    119,  199,  318,  398,  517,  597,  717,  796,  916,  1035,
    1115, 1235, 1314, 1434, 1513, 1633, 1713, 1832, 1952, 2031, 2151, 2231,
    2350, 2430, 2549, 2629, 2749, 2828, 2948, 3067, 3147, 3266, 3346, 3466,
    3545, 3665, 3745, 3864, 3984, 4063, 4183, 4262, 4382, 4462, 4581, 4661,
    4780, 4860, 4980, 5099, 5179, 5298, 5378, 5498, 5577, 5697, 5776, 5896,
    6015, 6095, 6215, 6294, 6414, 6494, 6613, 6693, 6812, 6892, 7011, 7131,
    7211, 7330, 7410, 7529, 7609, 7729, 7808, 7928, 8047, 8127, 8247, 8326,
    8446, 8525, 8645, 8725, 8844, 8924, 9043, 9163, 9243, 9362, 9442, 9561,
    9641, 9760, 9840, 9960};

static const uint16_t presence_curve[100] = {
    10000, 10000, 9262, 8798, 8142, 7731, 7151, 6787, 6274, 5953, 5501, 5082,
    4821,  4453,  4224, 3902, 3701, 3419, 3244, 2998, 2773, 2632, 2436, 2314,
    2144,  2039,  1892, 1801, 1674, 1595, 1486, 1386, 1324, 1238, 1185, 1111,
    1065,  1002,  963,  908,  858,  827,  784,  758,  721,  698,  665,  645,
    617,   599,   574,  551,  537,  516,  503,  484,  472,  455,  444,  428,
    413,   403,   388,  379,  365,  356,  343,  335,  322,  313,  301,  288,
    280,   268,   260,  248,  239,  227,  219,  207,  195,  187,  175,  167,
    155,   147,   135,  127,  116,  108,  96,   84,   76,   64,   56,   44,
    36,    24,    16,   4};

static float curve(const uint16_t *table, uint8_t value)
{
    return (float)table[value] * .0001f;
}

/* The glide of a whole block in one step, for coefficients that are computed once per block. */
static float glide_block(float current, float target, size_t frames)
{
    float next = current + (target - current) * fminf((float)frames * (1.f / 1024.f), 1.f);
    return next == current || fabsf(target - next) < 1e-6f ? target : next;
}

static float filter(gp100_uk900_filter_t *state,
                    coefficients_t coefficients, float input)
{
    float output = coefficients.b[0] * input;
    size_t i;

    for (i = 0; i < coefficients.order; ++i)
        output += coefficients.b[i + 1] * state->x[i] -
                  coefficients.a[i + 1] * state->y[i];
    output /= coefficients.a[0];
    if (coefficients.order > 2u)
    {
        state->x[2] = state->x[1];
        state->y[2] = state->y[1];
    }
    if (coefficients.order > 1u)
    {
        state->x[1] = state->x[0];
        state->y[1] = state->y[0];
    }
    state->x[0] = input;
    state->y[0] = output;
    return output;
}

static gp100_precise_tone_t tone(double bass, double middle, double treble)
{
    double bm = bass * middle;
    double bt = bass * treble;
    double mt = middle * treble;
    double m2 = middle * middle;
    double t2 = treble * treble;
    double bt2 = bass * t2;
    double mt2 = middle * t2;
    double m2t = m2 * treble;
    double m2t2 = m2 * t2;
    double bmt = bm * treble;
    double bmt2 = bm * t2;

    return gp100_precise_tone_unit((gp100_precise_tone_t){
        {treble * .000557462128 - middle * .0215350569 - bass +
             bm * .451506872 + bt * .536659279 + mt * .0118065041 +
             m2 * .00993315118 - .00102240526,
         bass * 2.89431890 + middle * .0632918065 - treble * .000548823750 -
             bm * 1.27438443 - bt * 1.60997784 - mt * .0354195124 -
             m2 * .0280364575 + .000932033127,
         bm * 1.19424825 - middle * .0618975724 - treble * .000557462128 -
             bass * 2.79239224 + bt * 1.60997784 + mt * .0354195124 +
             m2 * .0262734615 + .00102240526,
         bass * .898073339 + middle * .0201408228 + treble * .000548823750 -
             bm * .371370690 - bt * .536659279 - mt * .0118065041 -
             m2 * .00817015518 - .000932033127},
        {bm * .924174183 - middle * .0467213378 - treble * .000412106483 -
             bass * 2.16695511 - bt * .402954370 - mt * .00868521718 +
             bt2 * .422593359 + mt2 * .00912444193 + m2t * .00384158915 +
             m2 * .0203318320 + t2 * .000433551700 - m2t2 * .00368429917 +
             bmt * .174617689 - bmt2 * .167468144 - .00221746300,
         bass * 5.95438443 + middle * .130251871 + treble * .000503180388 -
             bm * 2.56984327 + bt * 1.29137747 + mt * .0281930758 -
             bt2 * 1.25993408 - mt2 * .0275459378 - m2t * .0123154772 -
             m2 * .0565365520 - t2 * .000429508205 + m2t2 * .0110528975 -
             bmt * .559794420 + bmt2 * .502404432 + .00168903166,
         treble * .000412993226 - middle * .120143921 - bass * 5.41783341 +
             bm * 2.36733606 - bt * 1.37220796 - mt * .0303683540 +
             bt2 * 1.25208808 + mt2 * .0277185497 + m2t * .0131061870 +
             m2 * .0520813934 - t2 * .000433551700 - m2t2 * .0110528975 +
             bmt * .595735773 - bmt2 * .502404432 + .00221269877,
         bass * 1.63039602 + middle * .0366133872 - treble * .000502293644 -
             bm * .721666972 + bt * .483784854 + mt * .0108604954 -
             bt2 * .414747360 - mt2 * .00929705391 - m2t * .00463229893 -
             m2 * .0158766734 + t2 * .000429508205 + m2t2 * .00368429917 -
             bmt * .210559042 + bmt2 * .167468144 - .00169379589}});
}

static coefficients_t presence(float value)
{
    return (coefficients_t){{1.035669467f - value * .9993705149f,
                             value * 1.998741030f - 2.063216547f,
                             1.027547079f - value * .9993705149f, 0.f},
                            {value - 1.014829978f,
                             2.020227753f - value * 1.998741030f,
                             value * .9987410298f - 1.005408007f, 0.f},
                            2};
}

static bool valid(uint8_t gain, uint8_t presence_value, uint8_t master,
                  uint8_t bass, uint8_t middle, uint8_t treble)
{
    return gain <= 99 && presence_value <= 99 && master <= 99 && bass <= 99 &&
           middle <= 99 && treble <= 99;
}

static void set_targets(gp100_uk900_amplifier_t *amplifier, uint8_t gain,
                        uint8_t presence_value, uint8_t master, uint8_t bass,
                        uint8_t middle, uint8_t treble)
{
    amplifier->gain_target = curve(drive_curve, gain);
    amplifier->presence_target = 1.f - curve(presence_curve, presence_value);
    amplifier->master_target = curve(drive_curve, master);
    amplifier->bass_target = curve(drive_curve, bass);
    amplifier->middle_target = 1.f - curve(linear_curve, middle);
    amplifier->treble_target = 1.f - curve(linear_curve, treble);
}

bool gp100_uk900_amplifier_reset(gp100_uk900_amplifier_t *amplifier,
                                      uint8_t gain, uint8_t presence_value,
                                      uint8_t master, uint8_t bass,
                                      uint8_t middle, uint8_t treble)
{
    if (!amplifier ||
        !valid(gain, presence_value, master, bass, middle, treble))
        return false;
    memset(amplifier, 0, sizeof(*amplifier));
    set_targets(amplifier, gain, presence_value, master, bass, middle, treble);
    amplifier->gain = amplifier->gain_target;
    amplifier->presence = amplifier->presence_target;
    amplifier->master = amplifier->master_target;
    amplifier->bass = amplifier->bass_target;
    amplifier->middle = amplifier->middle_target;
    amplifier->treble = amplifier->treble_target;
    amplifier->configured = true;
    return true;
}

bool gp100_uk900_amplifier_process(gp100_uk900_amplifier_t *amplifier,
                                        uint8_t gain, uint8_t presence_value,
                                        uint8_t master, uint8_t bass,
                                        uint8_t middle, uint8_t treble,
                                        float *audio, size_t frames,
                                        bool enabled)
{
    static const coefficients_t input = {
        {4.933197021f, -1.513663173f, -3.381581306f, 0.f},
        {1.f, -1.513663173f, .5516155362f, 0.f},
        2};
    /* One of its poles is a 5 Hz one, like those of the tone stack: in float it rumbled 58 dB under the note. */
    static const gp100_precise_tone_t reconstruction = {
        {0x1.6a3998p-1, -0x1.01c5d6p+1, 0x1.e85314p+0, -0x1.33c866p-1, 0.},
        {1., -0x1.635030p+1, 0x1.470158p+1, -0x1.8ec40cp-1, 0.}};
    gp100_precise_tone_t tone_coefficients;
    coefficients_t presence_coefficients;
    float drive, level, drive_step = 0.f, level_step = 0.f;
    size_t frame;

    if (!amplifier || !amplifier->configured ||
        !valid(gain, presence_value, master, bass, middle, treble) ||
        (frames && !audio) || frames > SIZE_MAX / 2)
        return false;

    set_targets(amplifier, gain, presence_value, master, bass, middle, treble);
    drive = amplifier->gain;
    level = amplifier->master;
    amplifier->gain = glide_block(drive, amplifier->gain_target, frames);
    amplifier->master = glide_block(level, amplifier->master_target, frames);
    if (frames)
    {
        /* Straight lines from block to block for the two that set the level. */
        drive_step = (amplifier->gain - drive) / (float)frames;
        level_step = (amplifier->master - level) / (float)frames;
    }
    amplifier->bass =
        glide_block(amplifier->bass, amplifier->bass_target, frames);
    amplifier->middle =
        glide_block(amplifier->middle, amplifier->middle_target, frames);
    amplifier->treble =
        glide_block(amplifier->treble, amplifier->treble_target, frames);
    amplifier->presence =
        glide_block(amplifier->presence, amplifier->presence_target, frames);
    tone_coefficients =
        tone(amplifier->bass, amplifier->middle, amplifier->treble);
    presence_coefficients = presence(amplifier->presence);

    for (frame = 0; frame < frames; ++frame)
    {
        float sample;
        if (!enabled)
            continue;
        drive += drive_step;
        level += level_step;
        sample = audio[frame * 2] * 26.f * drive * drive;
        sample = filter(&amplifier->input_filter, input, sample);
        sample = gp100_smooth_tube_process(&amplifier->tube, 1.f / .1677f, .9403f, .064f, .03f, sample);
        sample = gp100_precise_tone_process(&amplifier->reconstruction_filter, &reconstruction, 3u, sample);
        sample = gp100_precise_tone_process(&amplifier->tone_filter, &tone_coefficients, 3u, sample);
        sample =
            filter(&amplifier->presence_filter, presence_coefficients, sample);
        sample *= 8.f * level;
        audio[frame * 2] = sample;
        audio[frame * 2 + 1] = sample;
    }
    return true;
}
