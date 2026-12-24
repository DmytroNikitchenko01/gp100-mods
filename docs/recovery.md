# Recovery

Installing OpenGP100 with this project never touches Valeton's bootloader (flash `0x2000`) or the updater image (slot A,
flash `0x20000`). That is what makes recovery possible.

**If the pedal shows nothing, hangs, or you want stock firmware back:**

1. Unplug the power adapter. Keep the USB cable connected.
2. Open the official GP-100 app on the PC.
3. Hold **both footswitches and the PARA knob** pressed.
4. Plug the power back in while holding. The app lets you pick a firmware file; flash the official V2.1.

Why it works: the bootloader reads three buttons at power-on (GPIO1 pins for footswitch -, footswitch + and PARA). If all
three read pressed it boots the updater image regardless of what is in the main firmware slot. See
[boot-chain.md](boot-chain.md).

Installing firmware with the official GP-100 app can erase the user presets: back them up first. It also writes Valeton's factory
presets, which are part of every update file, over the slots P101 to P198. **Update pedal** in this app does not.

**Firmware > Update pedal** in the app can also install an OpenGP100 file on a pedal in recovery mode. It installs OpenGP100 files only;
to get Valeton's firmware back from recovery, use the official app as above.

## The device record

Valeton's bootloader (which stays on the pedal with OpenGP100) only starts the main firmware if a 136-byte **device record** at
the end of the pedal's memory is valid. It is made from the memory chip's ID. Every update erases it and writes it back, so an
interrupted update leaves the pedal in recovery mode instead of starting half-written firmware. The official GP-100 app rebuilds
the record from the chip ID on every update. **Firmware > Update pedal** writes back the record it read from the pedal; if it has none
(a pedal already in recovery mode that this computer never updated), it rebuilds it the same way and says so in its log.

## How the data is sent

Recovery programs differ between pedals, so **Firmware > Update pedal** sends the firmware the way the official GP-100 app does (an
extra start command, 90-byte packets, the app's restart message). It sends the two parts OpenGP100 needs, the application and
the cabinet bank. Valeton's factory presets stay out: the player's presets P101 to P198 are stored in their place. Only the way back to
Valeton's firmware writes them.

## How the app gets the pedal into recovery

* **Bootloader and recovery program that OpenGP100 recognises:** it jumps into recovery without writing anything. Cycling the
  power returns to OpenGP100.
* **Any other (pedals differ):** it does what Valeton's own firmware does when the official app updates it: it erases the device
  record and restarts, and the bootloader starts recovery. The app has saved the record first. The pedal stays in recovery until
  a firmware is installed, which writes the record back. If something goes wrong, run the install again from **Firmware > Update
  pedal**, or install a firmware with the official GP-100 app.

If a transfer from **Firmware > Update pedal** is interrupted, keep the pedal powered and run the same install again.

## Upgrading OpenGP100 to a newer version

You do **not** have to go back to the stock V2.1 first.

**From 0.3.3 or newer:** generate the new file and click **Install on pedal** on **Firmware > Update pedal**. The pedal enters recovery by
itself and keeps your presets.

**Back to an older version:** it shows the presets P01 to P99. The others stay on the pedal and are there again with a newer version. If you
had moved presets across P99, the older version shows its own last order.

**From 0.3.2 or older** (once):

1. Generate the new OpenGP100 firmware with the app.
2. Unplug the power adapter, keep USB connected, and close the official GP-100 app.
3. Hold **both footswitches and the PARA knob**, plug the power in while holding.
4. On **Firmware > Update pedal**, choose the file and click **Install on pedal**. Or use the official GP-100 app,
   which can erase the presets.

Going through V2.1 is only needed the first time, when the pedal still runs a Valeton version other than V2.1 and you install
with the official app.
