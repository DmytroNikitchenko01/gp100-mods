# Playing through a computer

The pedal is a USB sound card: 44.1 kHz, two channels in, two out, 24 bit. An amp program can take the guitar from it and play back
through it, so you hear the program in the pedal's headphones.

## Only listening: the pedal on the computer's headphones

On Linux and Windows the app can do this by itself: click the sound button at the right end of the bar and choose **On this computer**; **Delay and
buffers** is there too. It plays what the pedal records over USB, with the effects, on the output you choose there, together with everything else that
plays on it. Is the pedal plugged into another interface instead? Choose **Through another interface**: then the app plays only drums and tabs. The numbers and the buffers
below are those of Linux; [Windows](#windows) has its own. Both recording sides must be
**Effect** (Global > USB Audio, the default); with one side **Dry** the app plays the other one in both ears. The volume there and in the system's mixer change only the computer's side.

The window shows the delay the computer adds: about 12 ms on the PC we tried,
6 to 10 with **Shortest delay**, depending on the system's own smallest buffer, which a busy
computer can make crackle. If another program (a music player) was already playing on the same output it is about 20 ms: the system opened
the headphones with a larger buffer then. After a gap in the sound it keeps a little more in reserve, and gives that back when the computer is calm
again. A wireless headset adds its own delay on top, which no program can see. Without the app: `python -m gp100mods.listen`.

The app's own exercises, tuner and tabs listen at the same time. Otherwise the pedal's sound card can be used by one program at a time, so close an amp program or recorder first. On Windows several programs can listen
at once.

### The buffers

The window shows them as a bar, every part as long as the time it takes: the pieces that come from the pedal, the app's **reserve**, the
**system buffer** (PipeWire's *quantum*, asked every 3 seconds), and what the sound system and the output add. **Buffers** chooses:

Below the bar every part says what it is, how long it is now and what a smaller or larger one does.

* **Automatic:** the app asks for 128 and keeps 128 in reserve, more after a gap, and goes back by itself. If the system or another program wants
  a smaller system buffer, that one holds.
* **Shortest delay:** 32 and 48.
* **By hand:** what you choose stays, also after gaps. The system buffer then holds for all programs while the guitar plays here, and goes back
  to what it was when you switch the sound off.

The system buffer and the reserve add up. The first is shared by all programs, the second is only the app's.

The system buffer is shared, so a small one can break up the sound of others. Chrome playing a tone, three at once for 11 seconds (2026-12-23,
PipeWire 1.0.5): 4 to 9 breaks each at 32, 0 to 2 at 64, none at 128.

### While other music plays

PipeWire opens the headphones with periods of 512 frames when a music player starts first, and keeps one more in reserve. With WirePlumber 0.4 the app
notices that: *Sound on this computer* then shows **Shorten…**, which writes the rule below for your headphones and restarts WirePlumber, and **Undo…** takes
it away again. By hand: save this as `~/.config/wireplumber/main.lua.d/52-headphones.lua`, with the name of your output (`pactl get-default-sink`; `*` stands for any text):

```lua
table.insert(alsa_monitor.rules, {
  matches = { { { "node.name", "matches", "alsa_output.usb-YOUR_HEADPHONES*" } } },
  apply_properties = { ["api.alsa.period-size"] = 64 },
})
```

Then `systemctl --user restart wireplumber` (all sound stops for a moment). Measured with a USB headset and a player running: 8.6 ms instead of 19.9.
To undo it, delete the file and restart WirePlumber again.

## Settings for the shortest delay

1. **Record the dry guitar.** In the app: **Pedal settings > The dry guitar** (needs the firmware that comes with this version), or on the
   pedal: Global > USB Audio, set both recording sides to **Dry**. The guitar then leaves before the
   pedal's own effects run, about 2 ms sooner. (With one side on Effect the pedal sends both when the effects are done.)
2. **44.1 kHz in the program.** Any other rate makes the computer convert, which costs time.
3. **The smallest buffer that does not crackle.** This is most of the delay: a program at 128 frames x 2 holds 5.8 ms by itself.
4. **Talk to the pedal directly:** ASIO on Windows, Core Audio on macOS, ALSA on Linux (device `hw:OpenGP100`).

## What to expect

Measured on Linux with firmware 0.8.0, from the program's output through the pedal back to its input, the program's own buffer
included, recording the dry guitar:

| Way | Delay |
|---|---|
| ALSA directly, 128 frames x 2 | 9-12 ms |
| PipeWire as it comes, 64 or 128 frames | 15-21 ms, and it drifts |
| PipeWire with the settings below, 64 frames | 8-14 ms |
| PipeWire with the settings below, 128 frames | 10-15 ms |

The analog input and output of the pedal add about 3 ms (computed, not measured), the program's own processing comes on top.
In the first seconds the delay can grow by 1 to 3 ms: when the computer is late with its data the pedal plays on with a little more in
reserve, so that it does not happen again. macOS was not measured.

## Windows

**Use a firmware newer than 0.5.5.** With an older one the pedal could stop answering the app the moment the computer played
something to it, until the USB cable was unplugged; Windows' own MIDI service then hung for every program. The cause is a fault of the pedal's processor (NXP's
erratum ERR050101): while the pedal took sound, a request to a USB hub, mouse or keyboard on the same controller could switch off its MIDI input. The
sound uses endpoint numbers since then that such devices do not have. A headset or another sound card can have them, so firmware newer than 0.6.0 also turns its
inputs on again by itself, 100 times a second, whatever else is plugged in.

**Delay and buffers…** offers two ways. The computer's side of the delay, as the app shows it (Windows 11, 2026-12-25, a USB headset and a monitor):

| Way | Delay |
|---|---|
| **Fast** | about 16 ms (monitor); 14 (headset) without *Other programs may record the pedal* |
| **Usual** (from the start), through Windows' mixer | about 30 ms |

What the radio of a wireless headset adds comes on top. Smaller buffers do not help the usual way: Windows hands over the pedal's sound every 7 ms and takes the
output's every 10 ms. Shortest delay and By hand are therefore only there on Linux.

### Fast

It goes around Windows' mixer. The app then has the headphones for itself, so it plays the sound of Discord, the browser and everything else too, some
20 ms later than usual. No driver is needed.

* If the headphones are Windows' default output, the pedal takes their place while the sound is on, and the app puts the old choice back when it is switched off.
  After a crash it does that at its next start. The computer's sound then comes out of the pedal's own jacks as well (*Computer sound in the pedal*).
  A virtual mixer as the default (SteelSeries Sonar) stays, but its own effects and its other channels are not heard. With its spatial sound on, music was 13 dB
  louder through Sonar than without it: move **Other programs** below the buffers to the right.
* A program in which you chose the headphones by name is silent meanwhile: set it to the default output.
* Windows' volume keys change the other programs. The guitar has its slider in the app.
* Effects that Windows or other programs add to the headphones are not heard. The balance and volume of Equalizer APO and Peace (`Preamp`) are taken over, also when
  you change them meanwhile; their filters are not.
* **Other programs may record the pedal** is on from the start: a voice message in Telegram or a call in Discord can use the pedal as its microphone. Switched
  off, the app has the pedal's recording for itself, which saves some ms, and Windows refuses it to every other program. One that recorded before keeps it.
* Headphones that do not allow it (*Advanced > Allow applications to take exclusive control*) play the usual way, and the window says so.

For an amp program use its own ASIO or exclusive mode. If the app hears nothing, look at Settings > Privacy & security > Microphone: desktop apps must be allowed, the pedal counts as one.

## Linux: PipeWire

PipeWire asks for a very large buffer, treats the pedal's two directions as two different clocks, and resamples to match them. Both
run on the pedal's clock, so none of that is needed. For WirePlumber 0.4 (`wireplumber --version`; Ubuntu 24.04 has it) save this
as `~/.config/wireplumber/main.lua.d/51-opengp100.lua`:

```lua
table.insert(alsa_monitor.rules, {
  matches = { { { "node.name", "matches", "alsa_*OpenGP100*" } } },
  apply_properties = {
    ["clock.name"] = "opengp100",           -- one clock for both directions: no resampling
    ["api.alsa.period-size"] = 32,
    ["api.alsa.period-num"] = 8,            -- a small ring: the kernel queues less
    ["api.alsa.headroom"] = 0,
    ["api.alsa.disable-batch"] = true,
  },
})
```

Then `systemctl --user restart wireplumber` (this interrupts sound for a moment). PipeWire runs at 48 kHz by default; start the
program with `PIPEWIRE_LATENCY=64/44100 pw-jack <program>` and allow the pedal's rate in
`~/.config/pipewire/pipewire.conf.d/rates.conf`:

```
context.properties = { default.clock.allowed-rates = [ 44100 48000 ] }
```

The pedal does not show up in the sound settings? PipeWire does not take a card while a program records from it, and this app does that
(the guitar *On this computer*, practice, *Remember my playing*). Switch those off for a moment; if that is not enough, plug the USB cable again or restart
WirePlumber as above. The riff and *Equal loudness* do not need it: they play straight into the pedal then.

WirePlumber 0.5 and newer reads another format (`wireplumber.conf.d/*.conf`, `monitor.alsa.rules`); the same properties apply, but we
have not tried it.
