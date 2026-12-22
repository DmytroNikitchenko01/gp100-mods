# NAM block

The block plays up to 10 captures of your own, loaded from the app. There is no built-in capture: until you load one, a NAM block passes the audio through.

NAM (Neural Amp Modeler) copies a real amp or pedal with a small neural network. Someone records the real device, a network is
trained until it answers the same way, and the result is a file of a few thousand numbers. This pedal plays the **A2-Lite** kind of
capture. A capture is one amp at one knob setting: there is no gain knob to turn, you choose the sound by choosing the capture and
by driving it harder or softer with **Input**.

## Use it

1. Signal Chain: add an effect, open the **OG100** group (the app calls it **OpenGP100**), choose **NAM**.
2. Add a **Cab** block after it. A capture of an amp alone sounds thin and buzzy without a speaker.
3. Controls:

| Control | Range | What it does |
| --- | --- | --- |
| Capture | 1 to 10 | Which of your captures plays. A slot with no capture is called "Empty n" and passes the audio through. |
| Input | -12 to +12 dB | Drives the capture harder (more breakup) or softer. |
| Output | -24 to +12 dB | Output level. |

The block listens to the left input and plays the result on both outputs (like the cabinet).

## Load your own captures

1. Connect the pedal (it must run this firmware), open the app's **Editor** tab and press **Captures...** at the bottom.
2. **Add .nam file...**, pick a capture, name it (up to 24 letters) and wait: the app converts it (a few seconds) and sends it.
   Pick a slot first to choose where it goes; an occupied slot asks before it is replaced. **Remove** empties a slot.
3. In a preset, the NAM effect's **Capture** control now lists your captures by name (slots 1 to 10).

The same from a terminal: `python -m gp100mods edit captures | capture-add SLOT FILE [--name NAME] | capture-delete SLOT`.
Only **A2** captures work (the small A2-Lite part is what the pedal plays); other files are refused with a message.
The captures live in their own flash area that a factory reset does not touch. Removing a capture that a preset uses makes that
preset's NAM block silent (it passes the audio through) until you pick another.

## Things to know

* **CPU:** one NAM block uses about 45 % of the processor on its own (a cabinet is about 20 %, a high-gain amp 15 to 40 %). It is
  charged 39 of the preset's 76 processing units (an estimate until it is measured on the pedal), so NAM + cabinet fits with room for
  a few light effects (a gate, an EQ or a compressor); the pedal refuses an effect that does not fit. While your computer plays audio through the pedal (USB audio) the limit
  is a little lower (65): NAM + cabinet and a light effect or two still fit. In Auto mode the pedal switches off what no longer fits (the
  screen says "USB -1") and switches it back on when USB audio stops.
* **One NAM block per preset.** Its ring buffers (116 KB) take most of the processor's fast on-chip memory, and two networks would need
  more than the whole processing budget. The pedal refuses a second NAM block.
* **Safety net:** if NAM is running and the audio uses all of its time for six blocks in a row, NAM switches itself off (the
  audio passes through) until you change the chain or switch the block off and on.
* The Editor's **Pedal power** strip shows how busy the pedal really is while you play.
* **Tone:** captures are trained at 48 kHz and the pedal runs at 44.1 kHz. Since 0.12.0 the pedal converts the audio to 48.1 kHz for the
  network and back, so a capture sounds as it was made (before, everything in it sat about 8 % too low). It adds 0.58 ms of delay, is
  flat within 0.1 dB up to 16 kHz and rolls off above 18 kHz. Captures already on the pedal need no new conversion; presets with NAM sound a
  little different, and one that was full before may need a lighter effect because NAM is charged 4 units more.
* Only A2 captures work (the older A1 kind does not), and only their A2-Lite part.

## Credits

The network code is [tone3000/embedded](https://github.com/tone-3000/embedded) (MIT); the converter is adapted from [OpenGP5/NAM-Loader](https://github.com/OpenGP5/NAM-Loader)'s tools (MIT). The licence texts are in
`firmware/opengp100/sources/audio/effects/nam/NOTICE-NAM.md`.
