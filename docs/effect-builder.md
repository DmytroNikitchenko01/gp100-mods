# Effect builder

The app's **Effect builder** page lets you make your own effects without writing code. You wire small blocks into an effect,
hear it right away, and send it to the pedal.

Open it from the menu on the left, or with **Make your own effect…** when you add an effect.

<p>
  <img src="img/app-effect-builder.png" width="100%" alt="The Effect builder page with a reverb effect made of four blocks">
</p>

## Blocks

Effects are built from blocks: filters, LFOs, envelopes, delays and multitap delays, a reverb tank, allpass and diffusion,
oscillators, ring modulation, sample & hold, step sequencer, slew, math, compressor, gate, bit crusher, shaper, gain, mix,
split and pan, pitch shifter, beat repeat (stutter) and drawn curves. The app shows how much of the pedal's processing power and memory the effect needs, and stops you before it gets too big.

## Making an effect

* **File** starts a new effect: empty, from an example, or with **Ask an AI…** (describe the sound, paste the chatbot's answer back, and the app loads it).
* Drag blocks onto the canvas and drag between their dots to connect them. Orange cables carry sound, purple ones carry a control signal.
* Right-click a block setting to put it on a pedal knob, with the name you choose.
* Click the picture in a **Drawn curve** or **Shaper** (curve "drawn") block to draw it: use it as an LFO, a volume shape for every note, or your own distortion.
* **Play riff** plays a built-in guitar riff (or your own WAV file) through the effect while you edit.
* Effects are saved as `.ogfx` files under **My effects**. **Save** replaces the effect you opened from there; **Save as new…** keeps it and makes another one.

## Switches

A pedal control can be a **Switch** with 2 to 8 named options (up to 7 letters each), for example Clean / Crunch / Lead: click **⋯** on a knob and
choose **Switch**. Pick an option, then set the values it gives on the blocks or in the list under it. The pedal and the Editor show the names.
The **Drive Trem** example has two. Switches need the OpenGP100 firmware that came with this app or a newer one.

## On the pedal

Send an effect to one of 16 user slots. It then shows in the **User** group like any other effect.
Presets only remember the slot: replacing the effect in a slot changes every preset that uses it (the app tells you which).

A firmware update or factory reset keeps your effects. The app's backup does not include them, so **Save** each one in the app too.

Needs OpenGP100 firmware with effect builder support; older firmware does not show the user slots.
