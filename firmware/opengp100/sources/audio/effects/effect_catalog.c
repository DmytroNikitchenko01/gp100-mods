#include "effect_catalog.h"

#include "audio/effects/builder/fx_slots.h"
#include "audio/effects/dynamics/studio_comp.h"
#include "audio/effects/nam/nam.h"
#include "gp100_effect_profile.h"

typedef struct algorithm_name {
    const char *name;       /* what it models: up to 23 characters fit the edit screen */
    const char *short_name; /* under its picture in the chain: up to 5 characters */
} algorithm_name_t;

typedef struct family_descriptor {
    const char *name;
    const uint32_t *algorithm_ids;
    const algorithm_name_t *algorithm_names;
    const uint8_t *parameter_counts;
    size_t algorithm_count;
} family_descriptor_t;

#if GP100_PROFILE_FULL
static const uint32_t pre_fx_algorithms[] = {
    UINT32_C(0x00000000), UINT32_C(0x00000001),
    UINT32_C(0x0000001a), UINT32_C(0x0000000e),
    UINT32_C(0x01000001), UINT32_C(0x0100000f),
    UINT32_C(0x01000015), UINT32_C(0x05000001),
    UINT32_C(0x05000008), UINT32_C(0x01000021),
    UINT32_C(0x01000023), UINT32_C(0x01000024),
    UINT32_C(0x01000049), UINT32_C(0x01000033),
    UINT32_C(0x01000019), UINT32_C(0x0100002f),
    [GP100_PRE_FX_LIMITTER] = UINT32_C(0x4f470001),
    [GP100_PRE_FX_OCTB] = UINT32_C(0x4f470002),
    [GP100_PRE_FX_BALLS] = UINT32_C(0x4f470004),
    [GP100_PRE_FX_ENVELOPE] = UINT32_C(0x4f470005),
    [GP100_PRE_FX_STUDIO_COMP] = UINT32_C(0x4f470006),
    [GP100_PRE_FX_NAM] = UINT32_C(0x4f470007),
    [GP100_PRE_FX_C_WAH2] = UINT32_C(0x4f470008)
};

static const uint32_t distortion_algorithms[] = {
    UINT32_C(0x03000014), UINT32_C(0x03000008),
    UINT32_C(0x0300000b), UINT32_C(0x03000010),
    UINT32_C(0x03000029), UINT32_C(0x0300002d),
    UINT32_C(0x03000000), UINT32_C(0x03000002),
    UINT32_C(0x03000006), UINT32_C(0x03000009),
    UINT32_C(0x03000022), UINT32_C(0x03000024),
    UINT32_C(0x0300002b), UINT32_C(0x0300003f),
    UINT32_C(0x0300002a), UINT32_C(0x03000030),
    UINT32_C(0x03000040), UINT32_C(0x0000001a),
    UINT32_C(0x0000000e), [GP100_DISTORTION_MUFF] = UINT32_C(0x4f470003)
};

static const uint32_t amplifier_algorithms[] = {
    UINT32_C(0x07000001), UINT32_C(0x07000003),
    UINT32_C(0x07000004), UINT32_C(0x07000019),
    UINT32_C(0x07000011), UINT32_C(0x0700001a),
    UINT32_C(0x07000014), UINT32_C(0x07000015),
    UINT32_C(0x0700001b), UINT32_C(0x0700001f),
    UINT32_C(0x07000022), UINT32_C(0x0700002a),
    UINT32_C(0x0700002f), UINT32_C(0x07000035),
    UINT32_C(0x07000040), UINT32_C(0x07000049),
    UINT32_C(0x0700003d), UINT32_C(0x07000024),
    UINT32_C(0x07000027), UINT32_C(0x07000028),
    UINT32_C(0x07000048), UINT32_C(0x07000047),
    UINT32_C(0x0700004a), UINT32_C(0x0700004b),
    UINT32_C(0x07000039), UINT32_C(0x0700003a),
    UINT32_C(0x0700007c), UINT32_C(0x07000065),
    UINT32_C(0x0700005f), UINT32_C(0x0700005a),
    UINT32_C(0x07000059), UINT32_C(0x07000055),
    UINT32_C(0x07000068), UINT32_C(0x07000063),
    UINT32_C(0x0700005d), UINT32_C(0x07000053),
    UINT32_C(0x07000069), UINT32_C(0x0700006d),
    UINT32_C(0x0700006e), UINT32_C(0x0700004e),
    UINT32_C(0x07000073), UINT32_C(0x08000076),
    UINT32_C(0x08000075), UINT32_C(0x07000075),
    UINT32_C(0x07000077), UINT32_C(0x0800007a),
    UINT32_C(0x0f000000), UINT32_C(0x0f000001),
    UINT32_C(0x0f000002), UINT32_C(0x0f000003),
    UINT32_C(0x0f000004)
};

static const uint32_t noise_reduction_algorithms[] = {
    UINT32_C(0x0000001b), UINT32_C(0x0000001d)
};

static const uint32_t cabinet_algorithms[] = {
    UINT32_C(0x0a00001b), UINT32_C(0x0a000012),
    UINT32_C(0x0a000019), UINT32_C(0x0a00001c),
    UINT32_C(0x0a000011), UINT32_C(0x0a000013),
    UINT32_C(0x0a00001a), UINT32_C(0x0a000030),
    UINT32_C(0x0a000022), UINT32_C(0x0a00001f),
    UINT32_C(0x0a00002b), UINT32_C(0x0a000021),
    UINT32_C(0x0a000027), UINT32_C(0x0a00002e),
    UINT32_C(0x0a000026), UINT32_C(0x0a000020),
    UINT32_C(0x0a000028), UINT32_C(0x0a000031),
    UINT32_C(0x0a000024), UINT32_C(0x0a00002c),
    UINT32_C(0x0a000029), UINT32_C(0x0a00002a),
    UINT32_C(0x0a000006), UINT32_C(0x0a000004),
    UINT32_C(0x0a00000d), UINT32_C(0x0a000007),
    UINT32_C(0x0a000008), UINT32_C(0x0a00000c),
    UINT32_C(0x0a000000), UINT32_C(0x0a000001),
    UINT32_C(0x0a000002), UINT32_C(0x0a00001e),
    UINT32_C(0x0a000035), UINT32_C(0x0a000039),
    UINT32_C(0x0a000038), UINT32_C(0x0a00003b),
    UINT32_C(0x0a00003c), UINT32_C(0x0a00003e),
    UINT32_C(0x0a00003f), UINT32_C(0x0a000041),
    UINT32_C(0x0a100000), UINT32_C(0x0a100001),
    UINT32_C(0x0a100002), UINT32_C(0x0a100003),
    UINT32_C(0x0a100004), UINT32_C(0x0a100005),
    UINT32_C(0x0a100006), UINT32_C(0x0a100007),
    UINT32_C(0x0a100008), UINT32_C(0x0a100009),
    UINT32_C(0x0a10000a), UINT32_C(0x0a10000b),
    UINT32_C(0x0a10000c), UINT32_C(0x0a10000d),
    UINT32_C(0x0a10000e), UINT32_C(0x0a10000f),
    UINT32_C(0x0a100010), UINT32_C(0x0a100011),
    UINT32_C(0x0a100012), UINT32_C(0x0a100013)
};

static const uint32_t equalizer_algorithms[] = {
    UINT32_C(0x01000035), UINT32_C(0x0100003a),
    UINT32_C(0x0100003c)
};

static const uint32_t modulation_algorithms[] = {
    UINT32_C(0x04000000), UINT32_C(0x04000001),
    UINT32_C(0x04000008), UINT32_C(0x01000029),
    UINT32_C(0x04000011), UINT32_C(0x04000015),
    UINT32_C(0x04000019), UINT32_C(0x0400001f),
    UINT32_C(0x04000021), UINT32_C(0x04000026),
    UINT32_C(0x04000027), UINT32_C(0x04000028),
    UINT32_C(0x4f470009), UINT32_C(0x4f470100),
    UINT32_C(0x4f470101),
    UINT32_C(0x4f470102), UINT32_C(0x4f470103),
    UINT32_C(0x4f470104), UINT32_C(0x4f470105),
    UINT32_C(0x4f470106), UINT32_C(0x4f470107),
    UINT32_C(0x4f470108), UINT32_C(0x4f470109),
    UINT32_C(0x4f47010a), UINT32_C(0x4f47010b),
    UINT32_C(0x4f47010c), UINT32_C(0x4f47010d),
    UINT32_C(0x4f47010e), UINT32_C(0x4f47010f)
};

static const uint32_t delay_algorithms[] = {
    UINT32_C(0x0b00000d), UINT32_C(0x0b000000),
    UINT32_C(0x0b000002), UINT32_C(0x0b00000b),
    UINT32_C(0x0b000012), UINT32_C(0x0b000013),
    UINT32_C(0x0b000005), UINT32_C(0x0b000014),
    UINT32_C(0x0b000006), UINT32_C(0x0b000004),
    UINT32_C(0x0b00000c), UINT32_C(0x0b000003),
    UINT32_C(0x0b000015)
};

static const uint32_t reverb_algorithms[] = {
    UINT32_C(0x0c000000), UINT32_C(0x0c000001),
    UINT32_C(0x0c000002), UINT32_C(0x0c000003),
    UINT32_C(0x0c000004), UINT32_C(0x0c000006),
    UINT32_C(0x0c000007), UINT32_C(0x0c000008),
    UINT32_C(0x0c000005), UINT32_C(0x0c000009)
};

/* The names of the real devices that Valeton's manual (or, for the extras, their author) gives as the model, else what the
 * effect does. The factory's (or the author's) own name follows as a comment; tools/build_effect_profile.py reads it too.
 * The order is that of the algorithm ids. */
static const algorithm_name_t pre_fx_names[] = {
    {"Ross Compressor", "Ross"}, /* COMP */
    {"Keeley C4 Compressor", "C4"}, /* COMP4 */
    {"Xotic EP Booster", "EPBst"}, /* Boost */
    {"Fortin Grind", "Grind"}, /* 14 Boost */
    {"Acoustic Sim", "AcSim"}, /* AC Sim */
    {"Touch Wah", "T-Wah"}, /* T-Wah */
    {"Auto Wah", "A-Wah"}, /* A-WAH */
    {"Vox V846 Wah", "V846"}, /* V-Wah */
    {"Dunlop Cry Baby", "CryBb"}, /* C-Wah */
    {"Poly Octaver", "OCTA"}, /* OCTA */
    {"Pitch Shifter", "Pitch"}, /* Pitch */
    {"Pitch Bend", "P-Bnd"}, /* P-Bend */
    {"DigiTech Whammy", "Whamy"}, /* Hammy */
    {"Tape Saturation", "TapeS"}, /* Saturate */
    {"Step Filter", "StepF"},
    {"Ring Mod", "RingM"},
    [GP100_PRE_FX_LIMITTER] = {"Limiter", "Limit"}, /* Limitter */
    [GP100_PRE_FX_OCTB] = {"Analog Octaver", "OCTB"}, /* OCTB */
    [GP100_PRE_FX_BALLS] = {"EHX Bassballs", "Balls"}, /* Balls */
    [GP100_PRE_FX_ENVELOPE] = {"MXR M82 Envelope", "M82"}, /* Envelope */
    [GP100_PRE_FX_STUDIO_COMP] = {"Studio Comp", "StudC"},
    [GP100_PRE_FX_NAM] = {"NAM", "NAM"},
    [GP100_PRE_FX_C_WAH2] = {"Vocal Wah", "VoWah"} /* C-Wah2 */
};

static const algorithm_name_t distortion_names[] = {
    {"Klon Centaur", "Klon"}, /* Penesas */
    {"Tube Screamer", "TScrm"}, /* Scream OD */
    {"Butler Tube Driver", "TubeD"}, /* Tube Clipper */
    {"Hermida Zendrive", "Zen"}, /* TaiChi OD */
    {"MXR Distortion+", "Dist+"}, /* Plustortion */
    {"Marshall Guv'nor", "Guvnr"}, /* Chief */
    {"Ibanez TS-808", "TS808"}, /* Green OD */
    {"Boss OD-1", "OD-1"}, /* Yellow OD */
    {"Boss SD-1", "SD-1"}, /* Super OD */
    {"Boss BD-2", "BD-2"}, /* Blues OD */
    {"EHX Big Muff Pi", "BMuff"}, /* Lazaro */
    {"Arbiter Fuzz Face", "FuzzF"}, /* Red Haze */
    {"ProCo RAT", "RAT"}, /* Darktale */
    {"Flex OD", "Flex"},
    {"Boss DS-1", "DS-1"}, /* SM Dist */
    {"MI Audio Crunch Box", "CrBox"}, /* La Charger */
    {"Boss ODB-3", "ODB-3"}, /* Bass Dist */
    {"Xotic EP Booster", "EPBst"}, /* Boost */
    {"Fortin Grind", "Grind"}, /* 14 Boost */
    [GP100_DISTORTION_MUFF] = {"EHX Big Muff '74", "Muf74"} /* Muff */
};

static const algorithm_name_t amplifier_names[] = {
    {"Fender Tweed Deluxe", "TwdDx"}, /* Tweedy */
    {"Fender '59 Bassman N", "BmanN"}, /* Bellman 59N */
    {"Fender '65 Twin Reverb", "Twin"}, /* Dark Twin */
    {"Mesa Lone Star CL", "LonCL"}, /* L-Star CL */
    {"Vox AC30 Normal", "AC30N"}, /* Foxy 30N */
    {"Bogner Shiva CL", "ShvCL"}, /* BogSV CL */
    {"Roland JC-120", "JC120"}, /* J-120 CL */
    {"Matchless Chieftain CL", "ChfCL"}, /* Match CL */
    {"Dr. Z Maz 38 CL", "MazCL"}, /* Z38 CL */
    {"Grindrod Pendragon CL", "PenCL"}, /* Knights CL */
    {"Bad Cat Hot Cat CL", "CatCL"}, /* Bad-KT CL */
    {"Marshall JTM45", "JTM45"}, /* UK 45 */
    {"Marshall JMP50 Jumped", "JMP50"}, /* UK 50JP */
    {"Marshall JCM800", "M-800"}, /* UK 800 */
    {"Friedman BE-100", "BE100"}, /* Flagman */
    {"Dr. Z Maz 38 OD", "MazOD"}, /* Z38 OD */
    {"Bogner Shiva OD", "ShvOD"}, /* BogSV OD */
    {"Fender '59 Bassman B", "BmanB"}, /* Bellman 59B */
    {"Vox AC30 Top Boost", "AC30T"}, /* Foxy 30TB */
    {"Supro Dual-Tone", "Supro"}, /* SUPDual OD */
    {"Matchless Chieftain OD", "ChfOD"}, /* Match OD */
    {"Soldano SLO-100 Crunch", "SLO-C"}, /* Solo100 OD */
    {"Mesa Lone Star OD", "LonOD"}, /* L-Star OD */
    {"Bad Cat Hot Cat OD", "CatOD"}, /* Bad-KT OD */
    {"Mesa Mark IIC+ 1", "IIC+1"}, /* Mess2C+ 1 */
    {"Mesa Mark IIC+ 2", "IIC+2"}, /* Mess2C+ 2 */
    {"Grindrod Pendragon OD", "PenOD"}, /* Knights OD */
    {"Diezel VH4", "VH4"}, /* Dizz VH */
    {"ENGL Savage 120", "Savge"}, /* Eagle 120 */
    {"Peavey 5150", "5150"}, /* EV 51 */
    {"Soldano SLO-100 Lead", "SLO-L"}, /* Solo100 LD */
    {"Mesa Mark IV Lead", "MkIV"}, /* Mess4 LD */
    {"Mesa Dual Rectifier V", "RectV"}, /* Mess DualV */
    {"ENGL Powerball II", "PBall"}, /* Power LD */
    {"Friedman BE-100+", "BE+"}, /* Flagman+ */
    {"Orange Rockerverb 100", "RV100"}, /* Juice R100 */
    {"Mesa Dual Rectifier M", "RectM"}, /* Mess DualM */
    {"Bogner Ecstasy Blue", "XTC-B"}, /* Bog BlueV */
    {"Bogner Ecstasy Red", "XTC-R"}, /* Bog RedM */
    {"Marshall JCM900", "M-900"}, /* UK 900 */
    {"Ampeg SVT", "SVT"}, /* Classic Bass */
    {"Alembic F-2B", "F-2B"}, /* Bass Pre */
    {"Ampeg B-15", "B-15"}, /* Mini Bass */
    {"Vox AC-100 Bass", "AC100"}, /* Foxy Bass */
    {"Mesa Bass 400", "Ms400"}, /* Mess Bass */
    {"AER Colourizer 2", "AER"}, /* AC Pre */
    {NULL, NULL}, {NULL, NULL}, {NULL, NULL}, {NULL, NULL}, {NULL, NULL}
};

static const algorithm_name_t noise_reduction_names[] = {
    {"ISP Decimator", "Decim"}, /* Gate 1 */
    {"Noise Gate", "Gate"} /* Gate 2 */
};

static const algorithm_name_t cabinet_names[] = {
    {"Fender Custom 2x12", "Fen12"}, /* TWD 2x12 */
    {"Fender '65 Twin 2x12", "Twn12"}, /* DarkTW 2x12 */
    {"Mesa Lone Star 2x12", "Lon12"}, /* L-Star 2x12 */
    {"Two-Rock 2x12", "2Rk12"}, /* 2Rick 2x12 */
    {"Roland JC-120 2x12", "JC-12"}, /* J-120 2x12 */
    {"Marshall 2550 2x12", "M2550"}, /* UK-GN 2x12 */
    {"Fryette Deliver. 2x12", "Fry12"}, /* Free 2x12 */
    {"Marshall G12T-75 4x12", "G1275"}, /* UK-75 4x12 */
    {"Marshall Greenback 4x12", "Green"}, /* UK-GN 4x12 */
    {"Marshall 1960AV 4x12", "1960V"}, /* UK-LD 4x12 */
    {"Marshall '68 4x12", "Msh68"}, /* UK-DK 4x12 */
    {"Marshall Custom 4x12", "MshCu"}, /* UK-MD 4x12 */
    {"Bogner Uber Open 4x12", "UberO"}, /* Pogner 4x12 */
    {"Diezel 4x12", "Dzl12"}, /* Dizz 4x12 */
    {"ENGL 4x12", "Eng12"}, /* Eagle 4x12 */
    {"Peavey 6505 4x12", "6505"}, /* EV51 4x12 */
    {"Soldano 4x12", "Sol12"}, /* Solo 4x12 */
    {"Mesa Road King 4x12", "RdKng"}, /* US 4x12 */
    {"Mesa Rectifier 4x12", "Rec12"}, /* Mess-D 4x12 */
    {"Bogner Uber Closed 4x12", "UberC"}, /* U-ban 4x12 */
    {"Orange PPC412 4x12", "PPC12"}, /* Juice 4x12 */
    {"Hiwatt SE4123 4x12", "Hiwat"}, /* H-Way 4x12 */
    {"Bogner Shiva 1x12", "Shv12"}, /* BogSV 1x12 */
    {"Fender Vibrolux 1x12", "Vibro"}, /* Dark 1x12 */
    {"Morgan AC-20 1x12", "Morgn"}, /* Regular 1x12 */
    {"Bad Cat Hot Cat 1x12", "Cat12"}, /* Bad-KT 1x12 */
    {"Vox AC15 1x12", "AC15"}, /* Foxy 1x12 */
    {"Mesa '80s 1x12", "Mes12"}, /* Studio 1x12 */
    {"Supro 1x6", "Supr6"}, /* SUP 1x6 */
    {"Fender Champ 1x8", "Champ"}, /* TWD 1x8 */
    {"Fender Princeton 1x10", "Princ"}, /* TWD-P 1x10 */
    {"Fender '59 Bassman 4x10", "Bmn10"}, /* Bellman 4x10 */
    {"Mesa Bass 2x10", "MsB10"}, /* MessBass 2x10 */
    {"SWR Workingman's 4x10", "SWR10"}, /* Max 4x10 */
    {"Ampeg SVT-410HE 4x10", "SVT-4"}, /* Ameg 4x10 */
    {"Ampeg SVT-810E 8x10", "SVT-8"}, /* Ameg 8x10 */
    {"Acoustic Dreadnought", "Dread"}, /* D */
    {"Acoustic OM", "OM"}, /* OM */
    {"Acoustic Jumbo", "Jumbo"}, /* Jumbo */
    {"Acoustic GA", "GA"}, /* GA */
    {NULL, NULL}, {NULL, NULL}, {NULL, NULL}, {NULL, NULL}, {NULL, NULL},
    {NULL, NULL}, {NULL, NULL}, {NULL, NULL}, {NULL, NULL}, {NULL, NULL},
    {NULL, NULL}, {NULL, NULL}, {NULL, NULL}, {NULL, NULL}, {NULL, NULL},
    {NULL, NULL}, {NULL, NULL}, {NULL, NULL}, {NULL, NULL}, {NULL, NULL}
};

static const algorithm_name_t equalizer_names[] = {
    {"Guitar EQ 1", "EQ 1"}, /* EQ 1 */
    {"Guitar EQ 2", "EQ 2"}, /* EQ 2 */
    {"Mesa 5-Band EQ", "MesEQ"} /* Mess EQ */
};

static const algorithm_name_t modulation_names[] = {
    {"Arion SCH-1 Chorus", "SCH-1"}, /* A-Chorus */
    {"Boss CE-1 Chorus", "CE-1"}, /* G-Chorus */
    {"Bass Chorus", "BasCh"}, /* B-Chorus */
    {"Detune", "Detun"},
    {"Flanger", "Flang"},
    {"Boss VB-2 Vibrato", "VB-2"}, /* Vibrato */
    {"MXR Phase 90", "Ph 90"}, /* Phaser */
    {"Voodoo Lab Micro Vibe", "MVibe"}, /* Vibe */
    {"Demeter Tremulator", "Tremu"}, /* Opto Trem */
    {"Sine Trem", "SinTr"},
    {"Triangle Trem", "TriTr"},
    {"Bias Trem", "BiaTr"},
    [GP100_MODULATION_ROTARY] = {"Rotary Speaker", "Rotar"}, /* Rotary */
    /* the user effect slots: a stored effect shows its own name */
    {"User FX 1", "FX 1"}, {"User FX 2", "FX 2"}, {"User FX 3", "FX 3"}, {"User FX 4", "FX 4"},
    {"User FX 5", "FX 5"}, {"User FX 6", "FX 6"}, {"User FX 7", "FX 7"}, {"User FX 8", "FX 8"},
    {"User FX 9", "FX 9"}, {"User FX 10", "FX 10"}, {"User FX 11", "FX 11"}, {"User FX 12", "FX 12"},
    {"User FX 13", "FX 13"}, {"User FX 14", "FX 14"}, {"User FX 15", "FX 15"}, {"User FX 16", "FX 16"}
};

static const algorithm_name_t delay_names[] = {
    {"Boss DM-2 Delay", "DM-2"}, /* Sweet */
    {"Digital Delay", "Digit"}, /* P-Echo */
    {"Solid-State Tape Echo", "SSTap"}, /* M-Echo */
    {"Tube Tape Echo", "TbTap"}, /* T-Echo */
    {"Maxon AD900 Delay", "AD900"}, /* 999 Echo */
    {"Reverse Echo", "RevEc"}, /* Rev Echo */
    {"Slapback Echo", "Slap"}, /* Slapbk */
    {"80s Rack Delay", "Rack"}, /* Vin-Rack */
    {"Sweep Echo", "Sweep"}, /* Swp Echo */
    {"Ping Pong", "PPong"},
    {"Multi-Tap Echo", "M-Tap"}, /* M-Echo2 */
    {"Dual Echo", "Dual"},
    [GP100_DELAY_PSYCHE] = {"Psyche", "Psych"}
};

static const algorithm_name_t reverb_names[] = {
    {"Room", "Room"},
    {"Hall", "Hall"},
    {"Church", "Churc"},
    {"Plate", "Plate"},
    {"Spring", "Sprng"},
    {"N-Star", "NStar"},
    {"Deep Sea", "DpSea"},
    {"Mod Verb", "ModVb"},
    {"Clear Sky", "ClSky"},
    {"Shimmer", "Shimr"}
};
#else
#include "gp100_effect_catalog_profile.inc"
#endif

static const uint8_t pre_fx_parameter_counts[] = {
    2u, 4u, 2u, 1u, 4u, 5u, 7u, 3u,
    3u, 3u, 5u, 5u, 4u, 4u, 6u, 4u, [GP100_PRE_FX_LIMITTER] = 3u,
    [GP100_PRE_FX_OCTB] = 4u, [GP100_PRE_FX_BALLS] = 1u,
    [GP100_PRE_FX_ENVELOPE] = 5u,
    [GP100_PRE_FX_STUDIO_COMP] = GP100_STUDIO_COMP_CONTROL_COUNT,
    [GP100_PRE_FX_NAM] = GP100_NAM_CONTROL_COUNT,
    [GP100_PRE_FX_C_WAH2] = 2u
};

static const uint8_t distortion_parameter_counts[] = {
    3u, 5u, 4u, 4u, 2u, 5u, 3u, 2u, 3u, 3u,
    3u, 2u, 3u, 5u, 3u, 3u, 5u, 2u, 1u, [GP100_DISTORTION_MUFF] = 3u
};

static const uint8_t amplifier_parameter_counts[] = {
    3u, 6u, 6u, 6u, 4u, 6u, 5u, 6u, 6u, 5u,
    3u, 6u, 7u, 6u, 6u, 6u, 6u, 6u, 6u, 5u,
    6u, 6u, 6u, 6u, 6u, 6u, 5u, 6u, 6u, 6u,
    6u, 6u, 6u, 6u, 6u, 5u, 6u, 6u, 6u, 6u,
    6u, 5u, 3u, 3u, 5u, 6u, 5u, 5u, 5u, 5u,
    5u
};

static const uint8_t noise_reduction_parameter_counts[] = {1u, 3u};

static const uint8_t cabinet_parameter_counts[] = {
    9u, 9u, 9u, 9u, 9u, 9u, 9u, 9u, 9u, 9u,
    9u, 9u, 9u, 9u, 9u, 9u, 9u, 9u, 9u, 9u,
    9u, 9u, 9u, 9u, 9u, 9u, 9u, 9u, 9u, 9u,
    9u, 9u, 9u, 9u, 9u, 9u, 9u, 9u, 9u, 9u,
    9u, 9u, 9u, 9u, 9u, 9u, 9u, 9u, 9u, 9u,
    9u, 9u, 9u, 9u, 9u, 9u, 9u, 9u, 9u, 9u
};

static const uint8_t equalizer_parameter_counts[] = {6u, 6u, 5u};

static const uint8_t modulation_parameter_counts[] = {
    4u, 4u, 4u, 3u, 5u, 3u, 2u, 3u, 3u, 4u, 4u, 5u, 10u,
    /* the 16 user effect slots: 10 stored parameters each; the real count comes from the recipe (fx_slot_store) */
    10u, 10u, 10u, 10u, 10u, 10u, 10u, 10u, 10u, 10u, 10u, 10u, 10u, 10u, 10u, 10u
};

static const uint8_t delay_parameter_counts[] = {
    5u, 5u, 5u, 5u, 5u, 5u, 4u, 7u, 8u, 5u, 6u, 9u, 10u
};

static const uint8_t reverb_parameter_counts[] = {
    4u, 4u, 4u, 4u, 4u, 3u, 3u, 6u, 3u, 6u
};

#define ARRAY_COUNT(values) (sizeof(values) / sizeof((values)[0]))

_Static_assert(ARRAY_COUNT(pre_fx_algorithms) ==
               ARRAY_COUNT(pre_fx_parameter_counts),
               "Pre FX catalog arrays must match");
_Static_assert(ARRAY_COUNT(pre_fx_algorithms) == ARRAY_COUNT(pre_fx_names),
               "Pre FX name array must match");
_Static_assert(ARRAY_COUNT(distortion_algorithms) ==
               ARRAY_COUNT(distortion_parameter_counts),
               "distortion catalog arrays must match");
_Static_assert(ARRAY_COUNT(distortion_algorithms) ==
               ARRAY_COUNT(distortion_names),
               "distortion name array must match");
_Static_assert(ARRAY_COUNT(amplifier_algorithms) ==
               ARRAY_COUNT(amplifier_parameter_counts),
               "amplifier catalog arrays must match");
_Static_assert(ARRAY_COUNT(amplifier_algorithms) ==
               ARRAY_COUNT(amplifier_names),
               "amplifier name array must match");
_Static_assert(ARRAY_COUNT(noise_reduction_algorithms) ==
               ARRAY_COUNT(noise_reduction_parameter_counts),
               "noise-reduction catalog arrays must match");
_Static_assert(ARRAY_COUNT(noise_reduction_algorithms) ==
               ARRAY_COUNT(noise_reduction_names),
               "noise-reduction name array must match");
_Static_assert(ARRAY_COUNT(cabinet_algorithms) ==
               ARRAY_COUNT(cabinet_parameter_counts),
               "cabinet catalog arrays must match");
_Static_assert(ARRAY_COUNT(cabinet_algorithms) == ARRAY_COUNT(cabinet_names),
               "cabinet name array must match");
_Static_assert(ARRAY_COUNT(equalizer_algorithms) ==
               ARRAY_COUNT(equalizer_parameter_counts),
               "equalizer catalog arrays must match");
_Static_assert(ARRAY_COUNT(equalizer_algorithms) ==
               ARRAY_COUNT(equalizer_names),
               "equalizer name array must match");
_Static_assert(ARRAY_COUNT(modulation_algorithms) ==
               ARRAY_COUNT(modulation_parameter_counts),
               "modulation catalog arrays must match");
_Static_assert(ARRAY_COUNT(modulation_algorithms) ==
               ARRAY_COUNT(modulation_names),
               "modulation name array must match");
_Static_assert(ARRAY_COUNT(delay_algorithms) ==
               ARRAY_COUNT(delay_parameter_counts),
               "delay catalog arrays must match");
_Static_assert(ARRAY_COUNT(delay_algorithms) == ARRAY_COUNT(delay_names),
               "delay name array must match");
_Static_assert(ARRAY_COUNT(reverb_algorithms) ==
               ARRAY_COUNT(reverb_parameter_counts),
               "reverb catalog arrays must match");
_Static_assert(ARRAY_COUNT(reverb_algorithms) == ARRAY_COUNT(reverb_names),
               "reverb name array must match");

/* Our own effects are numbered on from here (extra_effects.h). */
const uint8_t gp100_extra_first[GP100_EFFECT_FAMILY_COUNT] = {
    [GP100_EFFECT_PRE_FX] = ARRAY_COUNT(pre_fx_algorithms),
    [GP100_EFFECT_DISTORTION] = ARRAY_COUNT(distortion_algorithms),
    [GP100_EFFECT_AMPLIFIER] = ARRAY_COUNT(amplifier_algorithms),
    [GP100_EFFECT_NOISE_REDUCTION] = ARRAY_COUNT(noise_reduction_algorithms),
    [GP100_EFFECT_CABINET] = ARRAY_COUNT(cabinet_algorithms),
    [GP100_EFFECT_EQUALIZER] = ARRAY_COUNT(equalizer_algorithms),
    [GP100_EFFECT_MODULATION] = ARRAY_COUNT(modulation_algorithms),
    [GP100_EFFECT_DELAY] = ARRAY_COUNT(delay_algorithms),
    [GP100_EFFECT_REVERB] = ARRAY_COUNT(reverb_algorithms)
};

static const family_descriptor_t families[] = {
    {"Pre FX", pre_fx_algorithms, pre_fx_names, pre_fx_parameter_counts,
     ARRAY_COUNT(pre_fx_algorithms)},
    {"Distortion", distortion_algorithms, distortion_names,
     distortion_parameter_counts,
     ARRAY_COUNT(distortion_algorithms)},
    {"Amplifier", amplifier_algorithms, amplifier_names,
     amplifier_parameter_counts,
     ARRAY_COUNT(amplifier_algorithms)},
    {"Noise reduction", noise_reduction_algorithms,
     noise_reduction_names, noise_reduction_parameter_counts,
     ARRAY_COUNT(noise_reduction_algorithms)},
    {"Cabinet", cabinet_algorithms, cabinet_names, cabinet_parameter_counts,
     ARRAY_COUNT(cabinet_algorithms)},
    {"Equalizer", equalizer_algorithms, equalizer_names,
     equalizer_parameter_counts,
     ARRAY_COUNT(equalizer_algorithms)},
    {"Modulation", modulation_algorithms, modulation_names,
     modulation_parameter_counts,
     ARRAY_COUNT(modulation_algorithms)},
    {"Delay", delay_algorithms, delay_names, delay_parameter_counts,
     ARRAY_COUNT(delay_algorithms)},
    {"Reverb", reverb_algorithms, reverb_names, reverb_parameter_counts,
     ARRAY_COUNT(reverb_algorithms)}
};

/* The names until 0.5.5 (Valeton's for Valeton's effects): the app can build a firmware that shows these instead. They have no
 * short names: the chain then makes its labels from the name, as it did then. */
static const char *const classic_pre_fx_names[] = {
    "COMP", "COMP4", "Boost", "14 Boost", "AC Sim", "T-Wah", "A-WAH",
    "V-Wah", "C-Wah", "OCTA", "Pitch", "P-Bend", "Hammy", "Saturate",
    "Step Filter", "Ring Mod", [GP100_PRE_FX_LIMITTER] = "Limitter",
    [GP100_PRE_FX_OCTB] = "OCTB", [GP100_PRE_FX_BALLS] = "Balls",
    [GP100_PRE_FX_ENVELOPE] = "Envelope",
    [GP100_PRE_FX_STUDIO_COMP] = "Studio Comp",
    [GP100_PRE_FX_NAM] = "NAM",
    [GP100_PRE_FX_C_WAH2] = "C-Wah2"
};
static const char *const classic_distortion_names[] = {
    "Penesas", "Scream OD", "Tube Clipper", "TaiChi OD", "Plustortion",
    "Chief", "Green OD", "Yellow OD", "Super OD", "Blues OD", "Lazaro",
    "Red Haze", "Darktale", "Flex OD", "SM Dist", "La Charger",
    "Bass Dist", "Boost", "14 Boost", [GP100_DISTORTION_MUFF] = "Muff"
};
static const char *const classic_amplifier_names[] = {
    "Tweedy", "Bellman 59N", "Dark Twin", "L-Star CL", "Foxy 30N",
    "BogSV CL", "J-120 CL", "Match CL", "Z38 CL", "Knights CL",
    "Bad-KT CL", "UK 45", "UK 50JP", "UK 800", "Flagman", "Z38 OD",
    "BogSV OD", "Bellman 59B", "Foxy 30TB", "SUPDual OD", "Match OD",
    "Solo100 OD", "L-Star OD", "Bad-KT OD", "Mess2C+ 1", "Mess2C+ 2",
    "Knights OD", "Dizz VH", "Eagle 120", "EV 51", "Solo100 LD",
    "Mess4 LD", "Mess DualV", "Power LD", "Flagman+", "Juice R100",
    "Mess DualM", "Bog BlueV", "Bog RedM", "UK 900", "Classic Bass",
    "Bass Pre", "Mini Bass", "Foxy Bass", "Mess Bass", "AC Pre",
    NULL, NULL, NULL, NULL, NULL
};
static const char *const classic_noise_reduction_names[] = {"Gate 1", "Gate 2"};
static const char *const classic_cabinet_names[] = {
    "TWD 2x12", "DarkTW 2x12", "L-Star 2x12", "2Rick 2x12", "J-120 2x12",
    "UK-GN 2x12", "Free 2x12", "UK-75 4x12", "UK-GN 4x12", "UK-LD 4x12",
    "UK-DK 4x12", "UK-MD 4x12", "Pogner 4x12", "Dizz 4x12", "Eagle 4x12",
    "EV51 4x12", "Solo 4x12", "US 4x12", "Mess-D 4x12", "U-ban 4x12",
    "Juice 4x12", "H-Way 4x12", "BogSV 1x12", "Dark 1x12", "Regular 1x12",
    "Bad-KT 1x12", "Foxy 1x12", "Studio 1x12", "SUP 1x6", "TWD 1x8",
    "TWD-P 1x10", "Bellman 4x10", "MessBass 2x10", "Max 4x10", "Ameg 4x10",
    "Ameg 8x10", "D", "OM", "Jumbo", "GA",
    NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL,
    NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL
};
static const char *const classic_equalizer_names[] = {"EQ 1", "EQ 2", "Mess EQ"};
static const char *const classic_modulation_names[] = {
    "A-Chorus", "G-Chorus", "B-Chorus", "Detune", "Flanger", "Vibrato",
    "Phaser", "Vibe", "Opto Trem", "Sine Trem", "Triangle Trem", "Bias Trem",
    "Rotary",
    "User FX 1", "User FX 2", "User FX 3", "User FX 4", "User FX 5", "User FX 6", "User FX 7", "User FX 8",
    "User FX 9", "User FX 10", "User FX 11", "User FX 12", "User FX 13", "User FX 14", "User FX 15", "User FX 16"
};
static const char *const classic_delay_names[] = {
    "Sweet", "P-Echo", "M-Echo", "T-Echo", "999 Echo", "Rev Echo",
    "Slapbk", "Vin-Rack", "Swp Echo", "Ping Pong", "M-Echo2", "Dual Echo", "Psyche"
};
static const char *const classic_reverb_names[] = {
    "Room", "Hall", "Church", "Plate", "Spring", "N-Star", "Deep Sea",
    "Mod Verb", "Clear Sky", "Shimmer"
};

typedef struct { const char *const *names; size_t count; } classic_names_t;
static const classic_names_t classic_families[] = {
    {classic_pre_fx_names, ARRAY_COUNT(classic_pre_fx_names)},
    {classic_distortion_names, ARRAY_COUNT(classic_distortion_names)},
    {classic_amplifier_names, ARRAY_COUNT(classic_amplifier_names)},
    {classic_noise_reduction_names, ARRAY_COUNT(classic_noise_reduction_names)},
    {classic_cabinet_names, ARRAY_COUNT(classic_cabinet_names)},
    {classic_equalizer_names, ARRAY_COUNT(classic_equalizer_names)},
    {classic_modulation_names, ARRAY_COUNT(classic_modulation_names)},
    {classic_delay_names, ARRAY_COUNT(classic_delay_names)},
    {classic_reverb_names, ARRAY_COUNT(classic_reverb_names)},
};
static bool s_classic_names;

void gp100_effect_names_set_classic(bool classic) { s_classic_names = classic; }
bool gp100_effect_names_classic(void) { return s_classic_names; }

static const char *classic_name(gp100_effect_family_t family, size_t index)
{
    return s_classic_names && index < classic_families[family].count ? classic_families[family].names[index] : NULL;
}

static const family_descriptor_t *family_descriptor(
    gp100_effect_family_t family)
{
    if ((unsigned)family >= ARRAY_COUNT(families)) {
        return NULL;
    }
    return &families[(unsigned)family];
}

const char *gp100_effect_family_name(
    gp100_effect_family_t family)
{
    const family_descriptor_t *descriptor = family_descriptor(family);
    return descriptor == NULL ? NULL : descriptor->name;
}

size_t gp100_effect_algorithm_count(
    gp100_effect_family_t family)
{
    const family_descriptor_t *descriptor = family_descriptor(family);
    return descriptor == NULL ? 0u : descriptor->algorithm_count + gp100_extra_count(family);
}

_Static_assert(GP100_EFFECT_FAMILY_COUNT == 9u, "gp100_effect_installed has a word for every family");
const uint64_t gp100_effect_installed[9] = {
    UINT64_MAX, UINT64_MAX, UINT64_MAX, UINT64_MAX, UINT64_MAX, UINT64_MAX, UINT64_MAX, UINT64_MAX, UINT64_MAX
};

/* One of the family's own effects (not one of ours) that the build's profile has. */
static bool in_profile(gp100_effect_family_t family, size_t algorithm_index)
{
#if GP100_PROFILE_FULL
    return algorithm_index < families[family].algorithm_count;
#else
    static const uint64_t masks[GP100_EFFECT_FAMILY_COUNT] = {
        [GP100_EFFECT_PRE_FX] = GP100_PROFILE_PRE_FX,
        [GP100_EFFECT_DISTORTION] = GP100_PROFILE_DISTORTION,
        [GP100_EFFECT_AMPLIFIER] = GP100_PROFILE_AMPLIFIER,
        [GP100_EFFECT_NOISE_REDUCTION] = GP100_PROFILE_NOISE_REDUCTION,
        [GP100_EFFECT_CABINET] = GP100_PROFILE_CABINET,
        [GP100_EFFECT_EQUALIZER] = GP100_PROFILE_EQUALIZER,
        [GP100_EFFECT_MODULATION] = GP100_PROFILE_MODULATION,
        [GP100_EFFECT_DELAY] = GP100_PROFILE_DELAY,
        [GP100_EFFECT_REVERB] = GP100_PROFILE_REVERB
    };
    return algorithm_index < families[family].algorithm_count &&
           (masks[family] & (UINT64_C(1) << algorithm_index)) != 0u;
#endif
}

bool gp100_effect_available(gp100_effect_family_t family, size_t algorithm_index)
{
    if ((unsigned)family >= GP100_EFFECT_FAMILY_COUNT || algorithm_index >= 64u) {
        return false;
    }
    /* The compiler must not use the values in the source: the app changes them in the finished firmware. */
    const uint32_t installed = ((const volatile uint32_t *)&gp100_effect_installed[family])[algorithm_index / 32u];
    return ((installed >> (algorithm_index % 32u)) & 1u) != 0u &&
           (in_profile(family, algorithm_index) ||
            algorithm_index - families[family].algorithm_count < gp100_extra_count(family));
}

bool gp100_effect_algorithm_id(
    gp100_effect_family_t family,
    size_t algorithm_index,
    uint32_t *algorithm_id)
{
    const family_descriptor_t *descriptor = family_descriptor(family);

    if (descriptor == NULL || algorithm_id == NULL ||
        !gp100_effect_available(family, algorithm_index)) {
        return false;
    }
    const gp100_extra_effect_t *extra = gp100_extra_effect(family, algorithm_index);
    *algorithm_id = extra != NULL ? extra->id : descriptor->algorithm_ids[algorithm_index];
    return true;
}

const char *gp100_effect_algorithm_name(
    gp100_effect_family_t family,
    size_t algorithm_index)
{
    const family_descriptor_t *descriptor = family_descriptor(family);

    unsigned slot;

    if (descriptor == NULL || !gp100_effect_available(family, algorithm_index)) {
        return NULL;
    }
    if (family == GP100_EFFECT_MODULATION && gp100_fx_slot_for_algorithm(algorithm_index, &slot)) {
        return gp100_fx_slot_display_name(slot);
    }
    const gp100_extra_effect_t *extra = gp100_extra_effect(family, algorithm_index);
    if (extra != NULL) {
        return extra->name;
    }
    const char *classic = classic_name(family, algorithm_index);
    return classic != NULL ? classic : descriptor->algorithm_names[algorithm_index].name;
}

const char *gp100_effect_algorithm_short_name(
    gp100_effect_family_t family,
    size_t algorithm_index)
{
    const family_descriptor_t *descriptor = family_descriptor(family);

    if (descriptor == NULL || !gp100_effect_available(family, algorithm_index)) {
        return NULL;
    }
    if (family == GP100_EFFECT_MODULATION && gp100_fx_slot_for_algorithm(algorithm_index, NULL)) {
        return NULL; /* the card shows the stored effect's own name */
    }
    const gp100_extra_effect_t *extra = gp100_extra_effect(family, algorithm_index);
    if (extra != NULL) {
        return extra->short_name;
    }
    if (classic_name(family, algorithm_index) != NULL) {
        return NULL;
    }
    return descriptor->algorithm_names[algorithm_index].short_name;
}

bool gp100_effect_algorithm_is_user_slot(
    gp100_effect_family_t family,
    size_t algorithm_index)
{
    const family_descriptor_t *descriptor = family_descriptor(family);

    return descriptor != NULL && gp100_effect_available(family, algorithm_index) &&
           algorithm_index < descriptor->algorithm_count &&
           descriptor->algorithm_names[algorithm_index].name == NULL;
}

int gp100_effect_algorithm_index(
    gp100_effect_family_t family,
    uint32_t algorithm_id)
{
    const family_descriptor_t *descriptor = family_descriptor(family);
    size_t index;

    if (descriptor == NULL) {
        return -1;
    }
    for (index = 0u; index < descriptor->algorithm_count; ++index) {
        if (gp100_effect_available(family, index) && descriptor->algorithm_ids[index] == algorithm_id) {
            return (int)index;
        }
    }
    for (; index < gp100_effect_algorithm_count(family); ++index) {
        const gp100_extra_effect_t *extra = gp100_extra_effect(family, index);
        if (extra != NULL && extra->id == algorithm_id) {
            return (int)index;
        }
    }
    return -1;
}

uint32_t gp100_effect_default_algorithm_id(
    gp100_effect_family_t family)
{
    const family_descriptor_t *descriptor = family_descriptor(family);
    if (descriptor != NULL) {
        for (size_t i = 0u; i < descriptor->algorithm_count; ++i) {
            if (gp100_effect_available(family, i)) return descriptor->algorithm_ids[i];
        }
        for (size_t i = descriptor->algorithm_count; i < gp100_effect_algorithm_count(family); ++i) {
            const gp100_extra_effect_t *extra = gp100_extra_effect(family, i);
            if (extra != NULL) return extra->id;
        }
    }
    return 0u;
}

size_t gp100_effect_parameter_count(
    gp100_effect_family_t family,
    size_t algorithm_index)
{
    const family_descriptor_t *descriptor = family_descriptor(family);

    unsigned slot;

    if (descriptor == NULL) {
        return 0u;
    }
    if (family == GP100_EFFECT_MODULATION && gp100_fx_slot_for_algorithm(algorithm_index, &slot)) {
        return gp100_fx_slot_parameter_count(slot);
    }
    /* Asked for every knob of every block. An effect the player left out keeps its knobs: the table is not part of what goes. */
    if (in_profile(family, algorithm_index)) {
        return descriptor->parameter_counts[algorithm_index];
    }
    const gp100_extra_effect_t *extra = gp100_extra_effect(family, algorithm_index);
    return extra != NULL ? extra->parameter_count : 0u;
}

size_t gp100_effect_parameter_offset(gp100_effect_family_t family, size_t algorithm_index)
{
    const family_descriptor_t *descriptor = family_descriptor(family);
    size_t offset = 0u;
    if (family == GP100_EFFECT_CABINET) {
        return 0u;      /* they all have the same knobs, listed once */
    }
    for (size_t i = 0u; i < algorithm_index; ++i) {
        offset += descriptor->parameter_counts[i];
    }
    return offset;
}

size_t gp100_effect_parameter_count_for_id(
    gp100_effect_family_t family,
    uint32_t algorithm_id)
{
    int algorithm_index = gp100_effect_algorithm_index(family,
                                                            algorithm_id);
    return algorithm_index < 0 ? 0u :
           gp100_effect_parameter_count(family, (size_t)algorithm_index);
}

bool gp100_effect_parameter_storage_slot(
    gp100_effect_family_t family,
    size_t algorithm_index,
    size_t parameter_index,
    uint8_t *storage_slot)
{
    size_t parameter_count = gp100_effect_parameter_count(
        family, algorithm_index);
    size_t slot = parameter_index;

    if (storage_slot == NULL || parameter_index >= parameter_count) {
        return false;
    }

    if (family == GP100_EFFECT_CABINET) {
        slot = parameter_index + 1u;     /* VOL has always been in the second place */
    } else if ((family == GP100_EFFECT_PRE_FX &&
                algorithm_index == 2u && parameter_index == 1u) ||
               (family == GP100_EFFECT_DISTORTION &&
                algorithm_index == 17u && parameter_index == 1u)) {
        slot = 2u;
    } else if (family == GP100_EFFECT_AMPLIFIER &&
               algorithm_index == 22u) {
        slot = parameter_index + 1u;
    } else if (family == GP100_EFFECT_AMPLIFIER &&
               algorithm_index == 29u && parameter_index == 5u) {
        slot = 6u;
    } else if (family == GP100_EFFECT_DELAY &&
               algorithm_index == 6u && parameter_index == 3u) {
        slot = 4u;
    } else if (family == GP100_EFFECT_DELAY &&
               algorithm_index == 10u && parameter_index >= 4u) {
        slot = parameter_index + 1u;
    }

    *storage_slot = (uint8_t)slot;
    return true;
}

int gp100_effect_parameter_index_for_storage_slot(
    gp100_effect_family_t family,
    size_t algorithm_index,
    uint8_t storage_slot)
{
    size_t parameter_count = gp100_effect_parameter_count(
        family, algorithm_index);
    size_t parameter_index;

    if (storage_slot >= GP100_PARAMETERS_PER_FAMILY) {
        return -1;
    }
    for (parameter_index = 0u; parameter_index < parameter_count;
         ++parameter_index) {
        uint8_t candidate;
        if (gp100_effect_parameter_storage_slot(
                family, algorithm_index, parameter_index, &candidate) &&
            candidate == storage_slot) {
            return (int)parameter_index;
        }
    }
    return -1;
}

static bool catalog_algorithm_is_valid(void *context,
                                       gp100_effect_family_t family,
                                       uint32_t algorithm_id)
{
    (void)context;
    return gp100_effect_algorithm_index(family, algorithm_id) >= 0;
}

static uint32_t catalog_default_algorithm(void *context,
                                          gp100_effect_family_t family)
{
    (void)context;
    return gp100_effect_default_algorithm_id(family);
}

static size_t catalog_parameter_count(void *context,
                                      gp100_effect_family_t family,
                                      uint32_t algorithm_id)
{
    (void)context;
    return gp100_effect_parameter_count_for_id(family, algorithm_id);
}

static bool catalog_parameter_rule(
    void *context,
    gp100_effect_family_t family,
    uint32_t algorithm_id,
    size_t parameter_index,
    const float stored_parameters[GP100_PARAMETERS_PER_FAMILY],
    gp100_parameter_rule_t *rule)
{
    int algorithm_index;

    (void)context;
    algorithm_index = gp100_effect_algorithm_index(family, algorithm_id);
    return algorithm_index >= 0 &&
           gp100_effect_parameter_rule(family, (size_t)algorithm_index,
                                            parameter_index,
                                            stored_parameters, rule);
}

gp100_effect_catalog_t gp100_effect_catalog_core(void)
{
    gp100_effect_catalog_t catalog;

    catalog.context = NULL;
    catalog.algorithm_is_valid = catalog_algorithm_is_valid;
    catalog.default_algorithm = catalog_default_algorithm;
    catalog.parameter_count = catalog_parameter_count;
    catalog.parameter_rule = catalog_parameter_rule;
    return catalog;
}
