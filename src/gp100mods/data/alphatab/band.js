/* Makes alphaTab's synthesizer sound like a band. It is appended to alphaTab.min.js (app/tab_view.py) and works in the synthesizer's worker.
   A sound font distorts every note by itself; a real amplifier distorts the whole guitar, which is what makes a power chord growl. So
   guitars with overdrive or distortion are played with the clean strings of the sound font, each through an amplifier and a cabinet of its own;
   the bass gets an amplifier too, everything a small room, and the sum a limiter. Only public names of alphaTab are used, but for the
   voices, which are recognised by what they can do. If that ever fails, the plain sound remains. */
(() => {
    'use strict';
    const tab = globalThis.alphaTab || (typeof module === 'object' && module.exports);
    if (!tab || !tab.synth || !tab.synth.AlphaSynth) return;
    const CLEAN = 27, OVER = 29, DIST = 30, HARMONICS = 31, POWER_KIT = 16, MOST = 4096;
    const USUAL = .43;                                      // a track's usual volume (96 of 127, cubed)

    const bandAt = RATE => {                                // the browser chooses the rate: 48000 in the app, whatever the sound card runs at
    const LATE = Math.round(RATE * .011);                   // the second guitar comes 11 ms later, as two takes of one riff differ

    /* RBJ filters, one sample at a time */
    class Filter {
        constructor(kind, freq, q = .707, db = 0, rate = RATE) {
            const w = 2 * Math.PI * freq / rate, c = Math.cos(w), al = Math.sin(w) / (2 * q), A = Math.pow(10, db / 40);
            let b, a;
            if (kind === 'high') { b = [(1 + c) / 2, -1 - c, (1 + c) / 2]; a = [1 + al, -2 * c, 1 - al]; }
            else if (kind === 'low') { b = [(1 - c) / 2, 1 - c, (1 - c) / 2]; a = [1 + al, -2 * c, 1 - al]; }
            else { b = [1 + al * A, -2 * c, 1 - al * A]; a = [1 + al / A, -2 * c, 1 - al / A]; }
            this.b0 = b[0] / a[0]; this.b1 = b[1] / a[0]; this.b2 = b[2] / a[0]; this.a1 = a[1] / a[0]; this.a2 = a[2] / a[0];
            this.z1 = this.z2 = 0;
        }
        run(x) {
            const y = this.b0 * x + this.z1;
            this.z1 = this.b1 * x - this.a1 * y + this.z2 + 1e-20;
            this.z2 = this.b2 * x - this.a2 * y;
            return y;
        }
    }
    const chain = (filters, x) => { for (const f of filters) x = f.run(x); return x; };

    /* two stages of a high-gain amplifier at four times the rate, then a 4x12 cabinet with a microphone */
    class GuitarAmp {
        constructor(drive, turn) {
            const F = RATE * 4, up = f => f * (1 + turn * .04);               // two guitars do not have the same speaker
            this.drive = drive;
            this.before = [new Filter('high', 110), new Filter('peak', 850, .6, 6), new Filter('low', 6500)];
            this.up = [new Filter('low', 15000, .54, 0, F), new Filter('low', 15000, 1.31, 0, F)];
            this.between = [new Filter('high', 90, .707, 0, F), new Filter('low', 9000, .707, 0, F)];
            this.down = [new Filter('low', 15000, .54, 0, F), new Filter('low', 15000, 1.31, 0, F)];
            this.after = [new Filter('high', 78, .9), new Filter('peak', up(120), 1.1, 4), new Filter('peak', up(420), .8, -5), new Filter('peak', up(1500), 1, 2),
                          new Filter('peak', up(2900), 1.2, 7), new Filter('low', up(5600), .54), new Filter('low', up(5600), 1.31)];
            this.quiet = 0;
        }
        run(buffer, n) {
            let loud = 0;
            for (let i = 0; i < n; i++) loud = Math.max(loud, Math.abs(buffer[i]));
            this.quiet = loud > 1e-6 ? 0 : this.quiet + n;
            if (this.quiet > RATE) { buffer.fill(0, 0, n); return; }
            for (let i = 0; i < n; i++) {
                const x = chain(this.before, buffer[i]) * this.drive;
                let out = 0;
                for (let k = 0; k < 4; k++) {
                    let y = chain(this.up, k ? 0 : x * 4);
                    y = Math.tanh(y + .15) - .1489;                             // the first stage is not symmetric: even harmonics
                    y = Math.tanh(chain(this.between, y) * 3.5);
                    out = chain(this.down, y);
                }
                buffer[i] = chain(this.after, out) * .085;
            }
        }
    }

    /* the low end stays clean; a driven copy of the middle makes the line audible on small speakers */
    class BassAmp {
        constructor() {
            this.low = [new Filter('high', 38), new Filter('peak', 90, .8, -2)];
            this.grit = [new Filter('high', 180), new Filter('peak', 900, .7, 5)];
            this.speaker = [new Filter('high', 250), new Filter('low', 3800), new Filter('peak', 1100, .9, 3)];
        }
        run(buffer, n) {
            for (let i = 0; i < n; i++) {
                const x = buffer[i];
                buffer[i] = chain(this.low, x) * .8 + chain(this.speaker, Math.tanh(chain(this.grit, x) * 22)) * .055;
            }
        }
    }

    /* a small room: four delays that feed each other */
    class Room {
        constructor() {
            this.lines = [1117, 1373, 1607, 1949].map(n => new Float32Array(Math.round(n * RATE / 44100)));
            this.at = [0, 0, 0, 0]; this.damp = [0, 0, 0, 0];
            this.cut = new Filter('high', 220);
        }
        run(x) {
            const o = this.lines.map((l, i) => l[this.at[i]]), half = (o[0] + o[1] + o[2] + o[3]) / 2, into = this.cut.run(x) * .5;
            for (let i = 0; i < 4; i++) {
                this.damp[i] += .55 * ((o[i] - half) * .74 - this.damp[i]);
                this.lines[i][this.at[i]] = into + this.damp[i] + 1e-20;
                this.at[i] = (this.at[i] + 1) % this.lines[i].length;
            }
            this.left = o[0] + o[2]; this.right = o[1] + o[3];
        }
    }

    class Band {
        constructor(synth) {
            this.synth = synth; this.parts = new Map(); this.patched = false; this.room = new Room(); this.gain = 1; this.guitars = 0;
            const { channelSetPresetNumber, channelNoteOn, synthesize, loadPresets, channelSetVolume } = synth;
            this.levels = new Map(); this.ownVolume = (channel, gain) => channelSetVolume.call(synth, channel, gain);
            /* volumes belong behind the amplifiers, else they change the distortion and not the loudness */
            this.volume = synth.masterVolume; synth.masterVolume = 1;
            Object.defineProperty(synth, 'masterVolume', { get: () => this.volume, set: v => { this.volume = v; } });
            synth.channelSetVolume = (channel, gain) => {
                this.levels.set(channel, gain);
                this.ownVolume(channel, this.parts.has(channel) ? USUAL : gain);
            };
            /* alphaTab loads only the samples of the instruments the song names */
            synth.loadPresets = (font, programs, ...rest) =>
                loadPresets.call(synth, font, programs.has(OVER) || programs.has(DIST) ? new Set([...programs, CLEAN]) : programs, ...rest);
            synth.channelSetPresetNumber = (channel, program, drums) => {
                const kind = drums ? 'other' : program >= OVER && program <= HARMONICS ? 'guitar' : program >= 32 && program <= 37 ? 'bass' : 'other';
                this.setPart(channel, kind, program);
                const p = drums ? (program === 0 && this.guitars ? POWER_KIT : program) : kind === 'guitar' && program !== HARMONICS ? CLEAN : program;
                return channelSetPresetNumber.call(synth, channel, p, drums);
            };
            synth.channelNoteOn = (...a) => { const r = channelNoteOn.apply(synth, a); if (!this.patched) this.patch(); return r; };
            synth.synthesize = (buffer, at, n) => {
                for (const p of this.parts.values()) { p.used = false; p.dry.fill(0, 0, n); }
                const start = this.at = at, events = synthesize.call(synth, buffer, at, n);
                try { this.mix(buffer, start, n); } catch (e) { this.mix = () => {}; }
                return events;
            };
        }
        setPart(channel, kind, program) {
            const old = this.parts.get(channel);
            if (kind === 'other') {
                if (old) { this.parts.delete(channel); this.ownVolume(channel, this.levels.has(channel) ? this.levels.get(channel) : 1); }
                return;
            }
            this.ownVolume(channel, USUAL);
            if (old && old.program === program) return;
            const turn = (channel >> 1) % 2 ? 1 : -1;                          // alphaTab gives every track two channels in a row
            if (kind === 'guitar') this.guitars++;
            this.parts.set(channel, { channel, kind, program, turn, dry: new Float32Array(MOST), used: false, mix: 1, pan: 0, late: new Float32Array(LATE), at: 0,
                                      amp: kind === 'bass' ? new BassAmp() : new GuitarAmp(program === OVER ? 14 : 70, turn) });
        }
        patch() {
            for (const list of Object.values(this.synth)) if (Array.isArray(list) && list.length && list[0] && 'playingChannel' in list[0] && list[0].render) {
                const voice = Object.getPrototypeOf(list[0]), render = voice.render, band = this;
                this.patched = true;
                if (voice.ownRender) return;
                voice.ownRender = render;
                voice.render = function (synth, buffer, at, n, mute) {
                    const part = synth.band && synth.band.parts.get(this.playingChannel);
                    if (!part) return render.call(this, synth, buffer, at, n, mute);
                    /* one channel, and the volume of the track only behind the amplifier */
                    const mode = synth.outputMode, mix = this.mixVolume;
                    part.used = true; part.mix = mix; part.pan = this.panFactorRight ** 2 - this.panFactorLeft ** 2;
                    const one = band.one || (band.one = new Float32Array(MOST));
                    one.fill(0, 0, n);
                    synth.outputMode = 2; this.mixVolume = 1;
                    render.call(this, synth, one, 0, n, mute);
                    synth.outputMode = mode; this.mixVolume = mix;
                    for (let i = 0; i < n; i++) part.dry[i] += one[i];
                };
                return;
            }
        }
        mix(buffer, at, n) {
            const parts = [...this.parts.values()], room = this.room;
            const alone = new Set([...this.parts].filter(([, p]) => p.kind === 'guitar').map(([c]) => c >> 1)).size < 2;
            for (const p of parts) {
                p.amp.run(p.dry, n);
                if (p.kind !== 'guitar' || p.turn < 0 || alone) continue;
                for (let i = 0; i < n; i++) { const x = p.late[p.at]; p.late[p.at] = p.dry[i]; p.dry[i] = x; p.at = (p.at + 1) % LATE; }
            }
            const levels = parts.map(p => p.mix * (this.levels.has(p.channel) ? this.levels.get(p.channel) / USUAL : 1));
            for (let i = 0; i < n; i++) {
                let l = buffer[at + 2 * i], r = buffer[at + 2 * i + 1], send = (l + r) * .5;
                for (let k = 0; k < parts.length; k++) {
                    const p = parts[k], x = p.dry[i] * levels[k];
                    let pan = p.kind === 'bass' ? 0 : Math.abs(p.pan) > .1 || alone ? p.pan : p.turn * .75;       // two guitars in the middle: left and right
                    l += x * Math.sqrt((1 - pan) / 2) * 1.414; r += x * Math.sqrt((1 + pan) / 2) * 1.414;
                    if (p.kind === 'guitar') send += x * .35;
                }
                room.run(send);
                l += room.left * .16; r += room.right * .16;
                const peak = Math.max(Math.abs(l), Math.abs(r)) * this.gain;
                if (peak > .8) this.gain *= .8 / peak; else this.gain += (1 - this.gain) * 2e-5;
                buffer[at + 2 * i] = l * this.gain * this.volume; buffer[at + 2 * i + 1] = r * this.gain * this.volume;
            }
        }
    }

    return Band;
    };

    const load = tab.synth.AlphaSynth.prototype.loadMidiFile;
    if (!load) return;
    tab.synth.AlphaSynth.prototype.loadMidiFile = function (midi) {
        const synth = this.synthesizer;
        if (synth && !synth.band && synth.channelNoteOn) synth.band = new (bandAt(synth.outSampleRate))(synth);
        else if (synth && synth.band) { synth.band.parts.clear(); synth.band.guitars = 0; }
        return load.call(this, midi);
    };
})();
