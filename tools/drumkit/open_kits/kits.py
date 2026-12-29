"""Which recordings go into the 13 sounds of each kit.

A sound is a list of (regex over the repository's file list, mix gain). Of the files a regex matches, the hardest hit is taken:
the highest number in the named group `v`, then the first in name order (the first round robin).

The pedal's patterns use the sounds like this (slots 10-13 are not used by any factory pattern):
  1 electronic kick  2 kick  3 electronic snare  4 high tom  5 mid tom  6 snare  7 closed hat  8 pedal hat  9 open hat
"""
import re

SLOT_NAMES = ["Kick 2", "Kick", "Snare 2", "Tom high", "Tom mid", "Snare", "Hat closed", "Hat pedal", "Hat open",
              "Crash", "Ride", "Ride bell", "Side stick"]


def drumgizmo(kit, instr, mics):
    return [(rf"Samples/{instr}/(?P<v>\d+)-{instr}-{mic}\.flac$", g) for mic, g in mics]


def drs(instr, *close):
    room = [("OHL", .45), ("OHR", .45), ("AmbL", .2), ("AmbR", .2)]
    return drumgizmo("DRSKit", instr, [(m, 1.0) for m in close] + room)


def muld(instr, *close):
    room = [("OHL", .45), ("OHR", .45), ("AmbL", .2), ("AmbR", .2)]
    return drumgizmo("MuldjordKit", instr, [(m, 1.0) for m in close] + room)


def virt(folder, name, kick=False):
    mics = [("oh", .8), ("mid", .8)] + ([("kickmic", 1.0)] if kick else [])
    return [(rf"Samples/{mic}/{folder}/{mic}_{name}_vl(?P<v>\d+)(_rr\d+)?\.flac$", g) for mic, g in mics]


def rusty(path, name, mics):
    return [(rf"Samples/{path}/{mic}/{name}_vl(?P<v>\d+)_rr\d+\.flac$", g) for mic, g in mics]


R_KICK = [("kick", 1.0), ("oh", .7)]
R_SN = [("top", 1.0), ("oh", .8)]
R_TOM = [("cl", 1.0), ("oh", .7)]
R_CYM = [("oh", 1.0), ("cl", .5)]


def swirly(folder, name, suffix=""):
    return [(rf"^Samples/{folder}/{name}_vl(?P<v>\d+)_rr\d+{suffix}\.wav$", 1.0)]


def unruly(path, name, mics):
    return [(rf"Samples/{path}/{mic}/rr1/{name}_vl(?P<v>\d+)_rr1\.flac$", g) for mic, g in mics]


U_KICK = [("in", 1.0), ("out", .7), ("oh", .5)]
U_DRUM = [("top", 1.0), ("ohl", .5), ("ohr", .5)]
U_HAT = [("cl", 1.0), ("ohl", .5), ("ohr", .5)]
U_CYM = [("oh", 1.0), ("cl", .5)]


def hydro(kit, name, ext):
    return [(rf"data/drumkits/{kit}/{re.escape(name)}\.{ext}$", 1.0)]


def t808(name):
    return hydro("TR808EmulationKit", "808_" + name, "flac")


def gm(name):
    return hydro("GMRockKit", name, "wav")


SFZ = "https://github.com/sfzinstruments/"
CCBY = ("CC BY 4.0", "credit")
CC0 = ("CC0", "free")
GPL = ("GPL-3.0", "gpl")

KITS = {
    "drs": dict(
        name="DRSKit", style="Acoustic, natural rock", licence=CCBY, repo=SFZ + "DrumGizmo.DRSKit",
        credit="DRSKit by the DrumGizmo project (drumgizmo.org)",
        slots={1: drs("Kdrum_without_contact", "Kdrum_front"), 2: drs("Kdrum_with_contact", "Kdrum_front", "Kdrum_back"),
               3: drs("Snare_rest", "Snare_top"), 4: drs("Tom1", "Tom1"), 5: drs("Tom2", "Tom2"),
               6: drs("Snare", "Snare_top"), 7: drs("Hihat_closed", "Hihat"), 8: drs("Hihat_foot", "Hihat"),
               9: drs("Hihat_open", "Hihat"), 10: drs("Crash_left_shank"), 11: drs("Ride_tip", "Ride"),
               12: drs("Ride_tip_bell", "Ride"), 13: drs("Snare_rim", "Snare_top")}),
    "muldjord": dict(
        name="MuldjordKit", style="Acoustic, big metal kit", licence=CCBY, repo=SFZ + "DrumGizmo.MuldjordKit",
        credit="MuldjordKit by Lars Muldjord, DrumGizmo project (drumgizmo.org)",
        slots={1: muld("KdrumL", "KdrumL"), 2: muld("KdrumR", "KdrumR"), 3: muld("SnareRest", "Snare_top"),
               4: muld("Tom1", "Tom1"), 5: muld("Tom2", "Tom2"), 6: muld("Snare", "Snare_top", "Snare_bottom"),
               7: muld("HihatClosed", "Hihat"), 8: muld("HihatClosed", "Hihat"), 9: muld("HihatOpen", "Hihat"),
               10: muld("CrashR"), 11: muld("RideR", "RideR"), 12: muld("RideRBell", "RideR"),
               13: muld("SnareRest", "Snare_top")}),
    "virtuosity": dict(
        name="Virtuosity Drums", style="Acoustic, dry jazz kit", licence=CC0, repo=SFZ + "virtuosity_drums",
        credit="Virtuosity Drums by Versilian Studios and Karoryfer Samples",
        slots={1: virt("kick", "kick_snon", True), 2: virt("kick", "kick_snoff", True), 3: virt("snare", "snare_rimshot"),
               4: virt("htom", "htom_center"), 5: virt("ltom", "ltom_center"), 6: virt("snare", "snare_center"),
               7: virt("hh", "hh_closed"), 8: virt("hh", "hh_half"), 9: virt("hh", "hh_open"),
               10: virt("crash", "crash_crash"), 11: virt("ride", "ride_ride"), 12: virt("ride", "ride_bell"),
               13: virt("snare", "snare_crossstick")}),
    "rusty": dict(
        name="Big Rusty Drums", style="Acoustic, loud old kit", licence=CC0, repo=SFZ + "karoryfer.big-rusty-drums",
        credit="Big Rusty Drums by Karoryfer Samples",
        slots={1: rusty("kick_24/kick", "k", [("kick", 1.0)]), 2: rusty("kick_24/kick", "k", R_KICK),
               3: rusty("snare_14/rimshot", "sn_rims", R_SN), 4: rusty("tom_14/center", "t14", R_TOM),
               5: rusty("tom_18/center", "t18", R_TOM), 6: rusty("snare_14/center", "sn_center", R_SN),
               7: rusty("hihat_14/cl", "ht_cl", R_CYM), 8: rusty("hihat_14/chik", "ht_chik", R_CYM),
               9: rusty("hihat_14/open", "ht_open", R_CYM), 10: rusty("crash_17/cr", "cr", R_CYM),
               11: rusty("ride_22/rd", "rd", R_CYM), 12: rusty("ride_22/bl", "rd_bl", R_CYM),
               13: rusty("snare_14/sidestick", "sn_ss", R_SN)}),
    "swirly": dict(
        name="Swirly Drums", style="Acoustic, soft and odd", licence=CC0, repo=SFZ + "karoryfer.swirly-drums",
        credit="Swirly Drums by Karoryfer Samples",
        slots={1: swirly("cajon_kick", "cajon_kick", "_front"), 2: swirly("marching_kick", "marching_kick", "_beater"),
               3: swirly("snare_edge", "snare_edge", "_top"), 4: swirly("tom_mhi", "tom_mhi"),
               5: swirly("tom_mlow", "tom_mlow"), 6: swirly("snare_main", "snare_hit", "_top"),
               7: swirly("hat_closed", "hh_closed"), 8: swirly("hat_foot", "hh_foot"), 9: swirly("hat_open", "hh_open"),
               10: swirly("crash", "crash"), 11: swirly("ride", "ride"), 12: swirly("ride", "ride"),
               13: swirly("snare_dig", "snare_dig", "_top")}),
    "unruly": dict(
        name="Unruly Drums", style="Acoustic, snare wires on every drum", licence=CC0, repo=SFZ + "karoryfer.unruly-drums",
        credit="Unruly Drums by Karoryfer Samples",
        slots={1: unruly("k20", "kick_dirty", U_KICK), 2: unruly("k20", "kick_clean", U_KICK),
               3: unruly("s13", "s13_rimshot", U_DRUM), 4: unruly("s13", "s13_tom_clean", U_DRUM),
               5: unruly("s14", "s14_tom_clean", U_DRUM), 6: unruly("s14", "s14_center", U_DRUM),
               7: unruly("h14", "hh_closed_tip", U_HAT), 8: unruly("h14", "hh_footchik", U_HAT),
               9: unruly("h14", "hh_open_tip", U_HAT), 10: unruly("c16", "cr_edge", U_CYM),
               11: unruly("r20", "ride_bow", U_CYM), 12: unruly("r20", "ride_bell", U_CYM),
               13: unruly("s14", "s14_sstick", U_DRUM)}),
    "gmrock": dict(
        name="GMRockKit", style="Acoustic, Hydrogen's rock kit", licence=GPL,
        repo="https://github.com/hydrogen-music/hydrogen", dir="hydrogen",
        credit="GMRockKit by Glen MacArthur and Sebastian Moors (Hydrogen)",
        slots={i: gm(n + "-Hardest" if n != "HandClap" else n) for i, n in enumerate(
            ["Kick", "Kick", "SnareRimshot", "Tom1", "Tom2", "Snare", "HatClosed", "HatPedal", "HatOpen", "Crash", "Ride",
             "Bell", "SideStick"], 1)}),
    "tr808": dict(
        name="TR-808 emulation", style="Electronic, drum machine", licence=GPL,
        repo="https://github.com/hydrogen-music/hydrogen", dir="hydrogen",
        credit="TR808EmulationKit by ArtemioLabs (Hydrogen)",
        slots={i: t808(n) for i, n in enumerate(
            ["Kick_Long", "Kick_Short", "Clap", "Tom_Hi", "Tom_Mid", "Snare_1", "Hat_Closed", "Hat_Pedal", "Hat_Open",
             "Cymbal", "Cymbal", "Cowbell", "Clave"], 1)}),
}
