# Your own cabinet IRs

The pedal has 20 user cab slots, **User 01** to **User 20**, in every Cabinet effect's list. Load your own impulse responses
(`.wav`) into them from the app. A slot without an IR is called User NN.

## Load an IR

1. Connect the pedal (it must run OpenGP100), open the app's **Effects** page and press **Cab IRs...** at the bottom.
2. Pick a slot, press **Upload .wav file...**, choose the file and name it (up to 16 letters). Pick a slot first to choose where it
   goes; an occupied slot asks before it is replaced. **Rename** changes the name only, **Remove** empties the slot.
3. In a preset, add a **Cab** effect and choose your IR by its name, in the app and on the pedal. If the slot is the one playing, the sound changes at once.

Any sample rate and mono or stereo files work (16, 24 and 32-bit, integer or float). The pedal uses the first 23 ms of the IR and
makes it as loud as the built-in cabs; one with a very sharp peak can stay a little quieter. Cabinets that are on the pedal already keep their level.

Every cabinet, built in or your own, also has **Low Cut**, **Hi Cut**, **Mic** (from the speaker's edge to its middle), **Distance** and
**Room**, and can be one of a pair: **Cab 2** adds a second one, **Blend** mixes the two, **Spread** moves them apart in stereo. With all of
them at 0 you hear the cabinet alone.

An empty slot is silent. A factory reset erases your IRs. Backups (`.ogpbackup`) keep them.

## Ready-made cabinets

**Cab IRs... → Ready-made...** has 13 famous cabinets the 40 built-in ones lack: 10 for guitar (Vox AC30, Fender Tweed Deluxe, Deluxe Reverb and Vibroverb, Marshall with
G12H-30 and G12-65, Mesa Rectifier and Thiele, Supro, Silvertone), 3 for bass (Ampeg B-15, Eden 4x10, Mesa 2x15). Tick the ones you want; they go into empty slots,
and each takes one of the 20. They are computed from the curves the makers of the speakers publish, not recorded: about as far from the real
cabinet as a second recording of it with another microphone (3 dB in thirds of an octave). For the exact sound of one cabinet load a recording of it.

Two pairs of the built-in ones sound the same in Valeton's firmware already: Mesa Rectifier 4x12 and Bogner Uber Open 4x12, Mesa '80s 1x12 and Bad Cat Hot Cat 1x12.
The app offers the first of each pair only; the pedal's own list still has both, and presets with the other one keep it.

## Command line

```sh
python -m gp100mods edit cabs                          # list the 20 slots
python -m gp100mods edit cab-add 1 my-cab.wav --name "My cab"
python -m gp100mods edit cab-rename 1 "Better name"
```
