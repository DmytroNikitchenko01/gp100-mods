"""Plain words for the effect builder: what each block, value and example does. (The "doc" in blocks.json is the exact formula, for the AI prompt.)"""
from __future__ import annotations

from gp100mods import fxbuilder as fx
from gp100mods.i18n import tr

# block: (what it does, something to try, extra words the search finds it by)
BLOCKS = {
    "split": ("Cuts the sound into lows and highs, so you can treat them differently.", "Distort only the highs, then join both with a Mix.", "crossover band bass treble"),
    "mix": ("Joins two sounds into one.", "Clean guitar into one input, an effect into the other.", "blend dry wet join add"),
    "vca": ("Volume. A control signal turns it down: at full signal it is silent.", "Connect an LFO: that is a tremolo.", "volume level tremolo mute"),
    "pan": ("Places the sound left or right.", "Connect an LFO and raise mod: auto-pan.", "stereo left right balance"),
    "lfo": ("A slow wave that moves other blocks for you.", "Connect it to Gain for tremolo, to Filter for a sweep.", "wobble modulation tremolo vibrato sine"),
    "curve": ("Draw a shape; it plays as a movement, in a loop or once per note.", "Draw a rhythm and connect “inverse” to a Gain.", "envelope shape rhythm pattern"),
    "env": ("Follows how hard you play: loud gives a high signal, quiet a low one.", "Connect it to a Filter and raise its mod: auto-wah.", "follower dynamics touch wah duck"),
    "filter": ("Removes or boosts part of the tone: lows, highs or a band.", "Raise q and move freq: a wah.", "eq wah tone low high pass cut"),
    "shaper": ("Distortion, from warm to hard. You can also draw your own curve.", "Raise drive, then lower level to keep the volume.", "distortion overdrive fuzz clip saturation"),
    "delay": ("Echo. Very short times give chorus, flanger or a ringing tone.", "Raise feedback for more repeats, and Mix it with your clean guitar.", "echo repeat chorus flanger slapback"),
    "allpass": ("The heart of a phaser. You hear it only when mixed with the clean guitar.", "Move it with an LFO and add a Mix.", "phaser phase swirl"),
    "diffuse": ("Smears the sound so attacks get soft.", "Use two or three in a row before a Delay.", "smear blur reverb soft"),
    "osc": ("Makes a tone of its own.", "Feed it into a Ring mod together with the guitar.", "synth tone generator sine saw square"),
    "ring": ("Multiplies two sounds: metallic, bell-like, robotic.", "Guitar in one input, an Oscillator in the other.", "ring modulator robot bell metallic"),
    "sh": ("Jumps to a new random value at every tick.", "Connect it to a Filter for random blips.", "random sample hold"),
    "step": ("Plays a pattern of up to eight steps.", "Connect it to a Gain to chop the sound in rhythm.", "sequencer pattern rhythm slicer"),
    "slew": ("Makes a control signal move more slowly.", "Put it after a Step seq to round its jumps.", "smooth glide lag"),
    "math": ("Combines or changes control signals: add, multiply, smaller, larger.", "Set scale_a to -1 and offset to 1 to turn a signal upside down.", "invert add multiply scale offset"),
    "comp": ("Evens out loud and quiet notes.", "Lower threshold for more squeeze, raise makeup to get the volume back.", "compressor sustain squeeze"),
    "gate": ("Silences the noise while you are not playing.", "Raise threshold until the hum is gone but your notes stay.", "noise hum silence"),
    "crush": ("Makes the sound rough and digital, like an old game.", "Lower bits for grit, lower rate for a radio sound.", "bitcrusher lofi lo-fi 8-bit digital"),
    "multitap": ("Up to four echoes, each with its own time and volume.", "Set uneven times for a rhythm.", "echo delay rhythm taps"),
    "tank": ("Reverb, from a small room to endless.", "Raise shimmer for an octave above, or put freeze on a knob.", "reverb room hall shimmer freeze ambient"),
    "pitch": ("Moves the pitch up or down.", "Set semi to 7 and Mix it with the guitar: a harmony.", "octave harmony detune whammy transpose"),
    "stutter": ("Repeats the last moment for as long as hold is on.", "Put hold on a pedal knob.", "glitch repeat loop freeze reverse"),
}

SYNC = "Follows the pedal's tempo as a note length. Off: uses its own rate or time."
MOD = "How far the control cable moves it. At 0 the cable does nothing."
VALUES = {
    "crossover": "Where lows end and highs begin.", "rate": "How fast it runs.", "depth": "How strong the movement is.", "wave": "The shape of the wave.",
    "sync": SYNC, "mod": MOD, "gain": "Volume. 1 leaves it as it is.", "gain_a": "Volume of the first input.", "gain_b": "Volume of the second input.",
    "mode": "What it does; click to choose.", "freq": "The frequency it works at.", "q": "How narrow and sharp it is.",
    "attack": "How fast it reacts to a note.", "release": "How slowly it lets go.", "time": "Time in milliseconds.", "feedback": "How much goes around again.",
    "level": "Volume at the output.", "damp": "Makes the tail darker.", "lowcut": "Takes bass out of the tail, so it stays clear.",
    "spread": "Echoes jump between left and right.", "curve": "The kind of distortion.", "drive": "How hard it is pushed.", "pan": "-1 is left, 1 is right.",
    "stages": "More stages, deeper phasing.", "glide": "Slides to the next value instead of jumping.", "length": "How long one round is.",
    "rise": "Time to go up.", "fall": "Time to go down.", "op": "How the two signals are combined.", "scale_a": "Multiplies the first signal; below 0 flips it.",
    "scale_b": "Multiplies the second signal; below 0 flips it.", "offset": "Added at the end.", "threshold": "The loudness where it starts to work.",
    "ratio": "How strongly loud notes are held back.", "makeup": "Brings the volume back up.", "hold": "Stays open this long after a note.",
    "floor": "How quiet it gets when closed.", "bits": "Fewer bits, more grit.", "taps": "How many echoes.", "size": "Size of the room.",
    "decay": "How long the tail lasts.", "shimmer": "Adds a shifted copy to the tail.", "pitch": "The shimmer's interval; 12 is an octave up.",
    "freeze": "Holds the tail for as long as it is on.", "smooth": "Rounds off the jumps.", "sens": "How loud a note must be to start it.",
    "semi": "Shift in semitones; 12 is an octave.", "cents": "Fine shift; 100 is a semitone.", "reverse": "Plays the piece backwards.",
}
VALUES.update({f"time{i}": "Time of this echo." for i in range(1, 5)}, **{f"level{i}": "Volume of this echo." for i in range(1, 5)},
              **{f"s{i}": "Value of this step." for i in range(1, 9)})
SPECIAL = {                                                 # where a value means something else in this block
    ("filter", "gain"): "Boost or cut; only in peak mode.", ("filter", "mode"): "Low-pass keeps lows, high-pass keeps highs, band-pass the middle, peak boosts or cuts.",
    ("env", "gain"): "How sensitive it is to your playing.", ("diffuse", "gain"): "How strong the smear is.", ("crush", "rate"): "Lower sounds older and duller.",
    ("stutter", "hold"): "On: repeats the last moment.", ("stutter", "length"): "How long the repeated piece is.", ("step", "length"): "How many steps it plays.",
    ("curve", "mode"): "Loop keeps repeating; once plays one time per note.", ("sh", "rate"): "How often it jumps.", ("osc", "freq"): "The pitch of the tone.",
    ("delay", "time"): "Time until the echo.", ("delay", "feedback"): "More feedback, more repeats.", ("multitap", "feedback"): "More feedback, more repeats.",
    ("tank", "mod"): "Slow drift that keeps the tail from sounding metallic. Needs a control cable.",
    ("delay", "mod"): "How far a control cable moves the time: vibrato and chorus.",
}

EFFECTS = {
    "auto_swell": "Every note fades in, like a violin.", "comp": "Evens out loud and quiet notes.", "crusher": "Rough and digital, like an old game.",
    "doubler": "Two slightly late copies, left and right: sounds like several guitars.", "drive_trem": "Overdrive with tremolo; switches choose voice and speed.",
    "ducking_verb": "Reverb that steps back while you play and blooms when you stop.", "fold_fuzz": "A wild fuzz that changes with how hard you play.",
    "freeze_pad": "Holds a chord as an endless pad to play over.", "gate": "Silences the noise between notes.",
    "harm_trem": "Vintage tremolo: lows and highs pulse in turn.", "harmony": "Adds two more voices at the intervals you choose.",
    "long_echo": "One long, dark echo.", "long_trail": "A huge reverb that hardly ever ends.", "multi_echo": "Four echoes that fade away.",
    "note_filter": "Every note opens the filter: a synth-like “wow”.", "note_swell": "Each note plays a volume shape you can draw.",
    "phaser": "Classic slow swirl.", "ping_pong": "Echoes that jump between left and right.", "random_filter": "The tone jumps at random, like a sci-fi computer.",
    "resonator": "Three tuned echoes ring along like extra strings.", "rhythm_chop": "Chops held chords into a rhythm, in tempo.",
    "ring_mod": "Metallic, bell-like, robotic.", "shimmer_verb": "Big reverb with an octave above.", "slicer": "Cuts the sound into an eight-step pattern, in tempo.",
    "smear": "Blurs the attack into a soft cloud.", "stutter": "Repeats the last moment while Hold is on.", "talk_filter": "The guitar says “wah” when you dig in.",
    "tape_echo": "Warm, worn echo with a wobble.", "wide_detune": "A slightly detuned copy: wide and thick.",
}


def _doc(name: str) -> str:
    return next((b["doc"] for b in fx.table()["blocks"] if b["name"] == name), "")


def about(name: str) -> str:
    return tr(BLOCKS[name][0]) if name in BLOCKS else tr(_doc(name))


def hint(name: str) -> str:
    return tr(BLOCKS[name][1]) if name in BLOCKS else ""


def block_tip(name: str) -> str:
    return about(name) + (f"\n{tr('Try:')} {hint(name)}" if hint(name) else "")


def words(name: str) -> str:
    return BLOCKS[name][2] if name in BLOCKS else ""


def value(block: str, name: str) -> str:
    text = SPECIAL.get((block, name)) or VALUES.get(name, "")
    return tr(text) if text else ""


def effect(stem: str) -> str:
    return tr(EFFECTS[stem]) if stem in EFFECTS else ""
