# Cabinets

A cabinet shapes a guitar sound more than any other effect. Every cabinet, the built-in ones and [your own](user-irs.md), has these knobs
since 0.20.0. All of them are off in older presets, which sound exactly as before.

| Knob | Off at | What it does |
| --- | --- | --- |
| **VOL** | | loudness |
| **Low Cut** | 0 | takes away the bass below 21 to 500 Hz. 70 to 100 Hz clears up a high-gain sound and leaves room for the bass guitar |
| **Hi Cut** | 0 | takes away the treble above 19 to 1 kHz. 6 to 9 kHz removes fizz |
| **Mic** | 0 | where the microphone looks: at the edge of the speaker (-50, darker), as recorded (0), at its middle (+50, brighter) |
| **Distance** | 0 | moves the microphone away: the extra bass of a close microphone goes |
| **Cab 2** | Off | a second cabinet that plays together with the first |
| **Blend** | | how much of each: -50 the first alone, 0 both alike, +50 the second alone |
| **Spread** | 0 | moves the two apart in stereo, the first to the left, the second to the right |
| **Room** | 0 | a small studio room around them, in stereo |

In the Editor the two cuts show hertz: double-click one and type 80 or 6000. **Frequencies** draws a line there. A cut is soft: at the line the sound
is 3 dB down, an octave further 12 dB.

## Two cabinets

Two recordings of speakers never begin at the same moment, and added as they are they cancel parts of each other. The pedal lines them up when it
loads the second one, turns it over if it is out of phase, and makes it as loud as the first. So you can pair any two. Pairs that differ
are the most useful: a tight one with a full one, a closed 4x12 with a small open 1x12.

Blend and Spread do nothing without a second cabinet. Spread needs both outputs, or headphones; on one speaker the sound stays whole.

## What it costs

Filters 1 %, the second cabinet 1 %, the room 4 % of the pedal's power, only while they are in use. When a preset has no power left for a knob, the pedal
refuses it and the knob goes back. The expression pedal can move every knob but Cab 2.

## Good to know

* **Mic**, **Distance** and **Room** are filters and echoes that imitate a microphone and a room. They are not recordings made at other places. For a
  real one, load it as [your own cabinet](user-irs.md); two of them in one block are two microphones.
* A cabinet is up to 23 ms long, so a recording with a room in it loses the room. That is what **Room** is for.
