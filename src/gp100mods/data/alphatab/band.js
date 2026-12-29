/* Makes alphaTab's synthesizer sound like a metal band when a song has distorted guitars. It is appended to alphaTab.min.js (app/tab_view.py)
   and works in the synthesizer's worker. The strokes come from band.sf3 (tools/band_font.py): clean guitars and bass, and drums that are mixed.
   A sound font distorts every note by itself; a real amplifier distorts the whole guitar, which is what makes a power chord growl. So every
   guitar track is played twice, by two guitars left and right, each through an amplifier; the bass is split into a clean low end and a driven
   middle; cabinets, drums and a limiter follow. Without distorted guitars, or without band.sf3, everything stays as alphaTab does it.
   Only public names of alphaTab are used, but for the voices, which are recognised by what they can do. */
(() => {
    'use strict';
    const tab = globalThis.alphaTab || (typeof module === 'object' && module.exports);
    if (!tab || !tab.synth || !tab.synth.AlphaSynth) return;
    const OVER = 29, DIST = 30, GUITAR = [1, 30], BASS = [1, 34], DRUMS = [128, 119], MOST = 4096;
    const STEP = 21, SHORT = 80;                            // band.sf3: 21 velocities for each stroke; a muted note lasts 80 ticks at most
    const KEYS = new Set([35, 36, 37, 38, 39, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53, 55, 56, 57, 59]);      // the drums it has
    const USUAL = .43;                                      // a track's usual volume (96 of 127, cubed)
    const RAMP = 512;                                       // samples from silent to full volume
    const LOUD = .63;                                       // as loud as songs without the band
    /* 4x12 cabinet "Anvil", SM57 and U87. IR: Darwin's Cat, darwinscat.com, CC BY 4.0; 48 kHz, shortened to 704 samples */
    const CABINET = '0QBVBTQKDBV7MLNLZma7fpx+a1g3FgTTl6e2npizRNfd+AEN9hB6Cbn+ovcx9z38fAOnCfYMBg26Ci8HYwPC/+v88PoG+SX4QPgZ+LX3EfcU9wv56/vs/Qf+//sN+GT0q/LO8pj0E/jB+yL+WP66/Bz6/vbt9Mr0BPbh96X5yvrQ+qf5qvfA9RL0VvOw80v0TfSC82TywvFQ8jL0z/Yc+TX6xvlb+L72yfWH9sD4oPs6/gcAugBXACD/lP0//I77sPt+/C79Yf2D/Pr55vXg8M7r9uf25e/l4Ofb65LxKvhV/twCwwReBJUCcQDX/k7+y/7Q/7cACgGZAIT/H/7E/Kf78frR+m378Pw9/9QBTgTcBe4FewQvAu//ev4s/vb+VAAbAtID5wQTBW4EOQPTAYcAj/8I/9X+/v6t/8YAJQKLA98EtwXBBRkF8AO0AgYCWQLCA90F3QfuCJ8IBgeuBFACqgAVAIkArAENA0QEEAVMBe0EDwT/AigCzgEDAqECZQMnBOAEnAVRBugGRAdEB9UGKAa7BQUGKwcHCRILqAxSDcoMIwu/CBsGrAPoARMBKQHnAdQCiAO9A4QDBQN8Ai8CGgIcAgYCsAElAaAAXgCGAP8AhQHXAb4BQQGAAMD/Wf9z//7/1wCuAT8CUQLmASwBgQAhADMArgBpARECZgI7AqoB6wBRABAASADyAOABxgJeA3MD9wIJAuAAzP8i/wT/d/9MAEcBBAJWAjkCxgEqAbEAeQCCALcA7wATARIB5ACgAFEADgDj/7//ef/+/lP+qf1Q/Yr9UP5o/4QAUQGkAaMBhgFqAWEBfwHGAQoCBwKZAdkAAgBJ/7H+K/6k/QT9d/xF/JP8Xv2E/rn/pAAIAdsALABT/5r+O/5Q/r3+UP/F/w0AJQAgABEA/P/y/+j/8/8PADcAUQA2ANf/Mv9e/ov91fxb/EP8svye/eT+UACQAWICpwJjAqsBpgCW/67+Kv4U/k3+sv4k/2j/U//L/u39//xF/Pf7PfwR/TL+Ov/4/10AcQBRAC0AHQAlAEAAXwCFAL8AEgGKASQC1wJ/A/0DNQQUBKgDHAOkAmgCWAJFAv0BWQFTAAP/ov2I/O/73vs0/NP8hv0c/oj+zv7w/u7+wf5//j/+D/4B/gT+9/3R/Zn9bv15/dX9Z/4N/5j/9v8uAFYAiwDHAAYBNwFSAVgBRwE8AUYBVQFCAQIBpABOAAMAvf9r/wT/iv4N/qv9ev1i/Tv99vx9/N/7Rfvr+un6Pvvk+8785f39/u//pgAbAUoBRwEuARIB6QCtAFwA+/+q/3//f/+L/43/ff87/9L+av4l/jL+nf5T/yEAwgAAAdAAPABu/5z+Bf7H/dr9G/5a/oX+lf6d/sL+Ff+D/+v/MwBMAEEAMgBAAG8AsQD3ACgBMAEJAdAArgDEACkB0AGHAhcDYQNYAwMDjwIvAvIB1AHNAcIBlwFJAeYAfAAkANL/hv9G/xT/+P73/hL/N/9c/4//y/8eAIYA8QA9AV0BYAFcAV8BawFyAWoBRQEEAbAAUQD5/7D/e/9U/zL/D//d/pb+Rf78/dH91/0g/qb+TP/z/4YA9gA9AWABZAFQASsB9wCuAFUA8/+U/0j/Ef/w/uT+4v7l/vL+Cv8u/1v/lv/d/yMAYACUALoAzgDYANkA1QDRAM4AxwC9AK4AmAB5AFYAMAALAOb/w/+i/4f/c/9m/17/W/9d/2n/gf+j/8v/9v8fAEAAWQBrAHQAcwBqAFkAQgApABEAAAD3//f//P8FAA0AEgATAA4ABgD9//T/7v/r/+v/7P/v//L/9f/4//r/+//8//7/AAACAAMABAAEAAQAAwACAAIAAQABAAAAAAAAAAAAAAAAAA==';

    const bandAt = RATE => {                                // the browser chooses the rate: 48000 in the app, whatever the sound card runs at
    /* RBJ filters, one sample at a time */
    class Filter {
        constructor(kind, freq, q = .707, db = 0, rate = RATE) {
            const w = 2 * Math.PI * Math.min(freq, rate * .45) / rate, c = Math.cos(w), al = Math.sin(w) / (2 * q), A = Math.pow(10, db / 40);
            let b, a;
            if (kind === 'high') { b = [(1 + c) / 2, -1 - c, (1 + c) / 2]; a = [1 + al, -2 * c, 1 - al]; }
            else if (kind === 'low') { b = [(1 - c) / 2, 1 - c, (1 - c) / 2]; a = [1 + al, -2 * c, 1 - al]; }
            else if (kind === 'shelf') {
                const s = 2 * Math.sqrt(A) * al;
                b = [A * (A + 1 + (A - 1) * c + s), -2 * A * (A - 1 + (A + 1) * c), A * (A + 1 + (A - 1) * c - s)];
                a = [A + 1 - (A - 1) * c + s, 2 * (A - 1 - (A + 1) * c), A + 1 - (A - 1) * c - s];
            } else { b = [1 + al * A, -2 * c, 1 - al * A]; a = [1 + al / A, -2 * c, 1 - al / A]; }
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

    /* a high-gain amplifier: a tight front, three stages at four times the rate, the tone controls. The cabinet comes after the sum. */
    class GuitarAmp {
        constructor(drive, side) {
            const F = RATE * 4, up = f => f * (1 + side * .05);                  // no two amplifiers are the same
            this.drive = drive;
            this.before = [new Filter('high', 95), new Filter('peak', up(780), .55, 7), new Filter('low', 7000)];
            this.up = [new Filter('low', 15000, .54, 0, F), new Filter('low', 15000, 1.31, 0, F)];
            this.one = [new Filter('high', 120, .6, 0, F), new Filter('low', 9000, .6, 0, F)];
            this.two = [new Filter('high', 60, .6, 0, F), new Filter('low', 9500, .6, 0, F)];
            this.down = [new Filter('low', 15000, .54, 0, F), new Filter('low', 15000, 1.31, 0, F)];
            this.after = [new Filter('high', 75), new Filter('peak', 100, 1, 3), new Filter('peak', 215, .9, -7), new Filter('peak', up(480), .8, -2),
                          new Filter('shelf', up(4200), .7, 8)];
            this.quiet = RATE; this.level = 0;
        }
        run(buffer, n) {
            let loud = 0;
            for (let i = 0; i < n; i++) loud = Math.max(loud, Math.abs(buffer[i]));
            this.quiet = loud > 1e-5 ? 0 : this.quiet + n;
            if (this.quiet > RATE) return false;
            for (let i = 0; i < n; i++) {
                /* a gate, as every metal player has one: no hiss and no mud between the strokes */
                this.level = Math.max(Math.abs(buffer[i]), this.level * GATE);
                const open = Math.min(1, this.level * this.level * 9e4), x = chain(this.before, buffer[i]) * this.drive * open;
                let out = 0;
                for (let k = 0; k < 4; k++) {
                    let y = chain(this.up, k ? 0 : x * 4);
                    y = Math.tanh(y + .2) - .19738;                                // not symmetric: even harmonics
                    y = Math.tanh(chain(this.one, y) * 4 - .15) + .14889;
                    y = Math.tanh(chain(this.two, y) * 1.6);
                    out = chain(this.down, y);
                }
                buffer[i] = chain(this.after, out) * open;
            }
            return true;
        }
    }
    const GATE = Math.exp(-1 / (.012 * RATE));

    /* A slapped bass is clean: a round low end that begins with a thump, a hole in the middle, and the click of the string on the frets, which
       dies away. Through the driven middle of the other basses its low notes buzz like an organ, as loud at the end as at the beginning. */
    class BassAmp {
        constructor(slap) {
            this.low = [new Filter('high', slap ? 30 : 36), new Filter('low', slap ? 170 : 190, .6), new Filter('peak', 70, .9, 3)];
            this.front = slap ? [new Filter('high', 500), new Filter('shelf', 2000, .7, 16)] : [new Filter('high', 250), new Filter('shelf', 1200, .7, 16)];
            this.speaker = slap ? [new Filter('high', 500), new Filter('low', 7500, .6), new Filter('peak', 3000, .8, 8)] :
                [new Filter('high', 260), new Filter('low', 6500, .6), new Filter('peak', 2200, .7, 7)];
            this.level = .1; this.attack = slap ? .0006 : .004;
            this.drive = slap ? 5 : 30; this.click = slap ? 1.4 : .5; this.deep = slap ? .46 : .62;
        }
        run(buffer, n) {
            for (let i = 0; i < n; i++) {
                const x = buffer[i], a = Math.abs(x);
                this.level += (a - this.level) * (a > this.level ? this.attack : .0002);          // the low end stands still, as in every metal mix
                buffer[i] = Math.tanh(chain(this.low, x) * .5 / (this.level + .05)) * this.deep + chain(this.speaker, Math.tanh(chain(this.front, x) * this.drive)) * this.click;
            }
        }
    }

    /* both cabinets at once */
    const ir = (() => {
        const bytes = Uint8Array.from(atob(CABINET), c => c.charCodeAt(0)), pcm = new Int16Array(bytes.buffer), n = Math.floor(pcm.length * RATE / 48000);
        const out = new Float32Array(n);
        for (let i = 0; i < n; i++) { const t = i * 48000 / RATE, k = Math.floor(t), f = t - k; out[n - 1 - i] = (pcm[k] * (1 - f) + (pcm[k + 1] || 0) * f) / 32768 * 48000 / RATE; }
        return out;
    })();
    class Cabinet {
        constructor() { this.past = new Float32Array(ir.length + MOST); }
        run(x, n) {
            const p = this.past, m = ir.length;
            p.set(x.subarray(0, n), m);
            for (let i = 0; i < n; i++) {
                let y = 0;
                for (let k = 0, j = i + 1; k < m; k++, j++) y += ir[k] * p[j];
                x[i] = y;
            }
            p.copyWithin(0, n, n + m);
        }
    }

    class Late {
        constructor(ms) { this.line = new Float32Array(Math.max(1, Math.round(ms * RATE / 1000))); this.at = 0; }
        run(b, n) { for (let i = 0; i < n; i++) { const x = this.line[this.at]; this.line[this.at] = b[i]; b[i] = x; this.at = (this.at + 1) % this.line.length; } }
    }

    class Band {
        constructor(synth) {
            this.synth = synth; this.parts = new Map(); this.patched = false; this.metal = false; this.gain = 1;
            this.left = new Float32Array(MOST); this.right = new Float32Array(MOST); this.one = new Float32Array(MOST); this.both = new Float32Array(2 * MOST);
            this.cabinets = [new Cabinet(), new Cabinet()];
            this.air = [0, 1].map(() => [new Filter('high', 28)]);
            const { channelSetPresetNumber, channelNoteOn, channelNoteOff, synthesize, loadPresets, channelSetVolume } = synth;
            this.levels = new Map(); this.ownVolume = (channel, gain) => channelSetVolume.call(synth, channel, gain);
            /* volumes belong behind the amplifiers, else they change the distortion and not the loudness */
            this.volume = synth.masterVolume; synth.masterVolume = 1;
            Object.defineProperty(synth, 'masterVolume', { get: () => this.volume, set: v => { this.volume = v; } });
            synth.channelSetVolume = (channel, gain) => {
                this.levels.set(channel, gain);
                this.ownVolume(channel, this.parts.has(channel) ? 1 : gain);
            };
            /* alphaTab loads only the samples of the instruments the song names */
            synth.loadPresets = (font, programs, ...rest) => {
                this.metal = programs.has(OVER) || programs.has(DIST);
                return loadPresets.call(synth, font, this.metal ? new Set([...programs, GUITAR[1], BASS[1]]) : programs, ...rest);
            };
            synth.channelSetPresetNumber = (channel, program, drums) => {
                const kind = !this.metal ? '' : drums ? 'drums' : program === OVER || program === DIST ? 'guitar' : program >= 32 && program <= 39 ? 'bass' : '';
                if (this.parts.has(channel)) synth.channelSetBank(channel, 0);
                const done = channelSetPresetNumber.call(synth, channel, program, drums), place = { guitar: GUITAR, bass: BASS, drums: DRUMS }[kind];
                const ours = place && channel !== synth.metronomeChannel && synth.channelSetBankPreset(channel, ...place);
                this.setPart(channel, ours ? kind : '', program);
                if (kind === 'drums' && ours) this.parts.get(channel).usual = () => { synth.channelSetBank(channel, 0); channelSetPresetNumber.call(synth, channel, program, true); };
                return done;
            };
            synth.channelNoteOn = (channel, key, velocity) => {
                const p = this.parts.get(channel);
                if (!p || velocity <= 0 || p.kind === 'drums' && !KEYS.has(key)) {
                    if (p && p.kind === 'drums') p.usual();
                    channelNoteOn.call(synth, channel, key, velocity);
                    if (p && p.kind === 'drums') synth.channelSetBankPreset(channel, ...DRUMS);
                } else {
                    const v = Math.round(velocity * 127), muted = p.kind !== 'drums' && v % 2 === 1;
                    const slot = p.kind === 'drums' ? p.next++ % 6 : (p.next++ >> 1) % 3 + (muted ? 3 : 0);
                    p.force.set(key, Math.pow(v / 95, p.kind === 'drums' ? 1.2 : .6));
                    if (muted || p.muted.size) this.choke(channel);
                    if (muted) p.muted.add(key); else p.muted.delete(key);
                    channelNoteOn.call(synth, channel, key, (slot * STEP + 11) / 127);
                }
                if (!this.patched) this.patch();
            };
            /* the hand stays on the strings: a muted note ends by itself, not after its 80 ticks; a cymbal is not stopped */
            synth.channelNoteOff = (channel, key) => {
                const p = this.parts.get(channel);
                if (!p || !(p.kind === 'drums' ? KEYS.has(key) : p.muted.has(key))) channelNoteOff.call(synth, channel, key);
            };
            synth.synthesize = (buffer, at, n) => {
                for (const p of this.parts.values()) for (const d of p.dry) d.fill(0, 0, n);
                const events = synthesize.call(synth, buffer, at, n);
                if (!this.broken) try { this.mix(buffer, at, n); } catch (e) { this.broken = true; }
                return events;
            };
        }
        voices() {
            for (const list of Object.values(this.synth)) if (Array.isArray(list) && list.length && list[0] && 'playingChannel' in list[0] && list[0].render) return list;
            return [];
        }
        /* strokes of a moment ago end when the next one comes; those of this very moment are one chord */
        choke(channel) {
            for (const v of this.voices()) if (v.playingPreset !== -1 && v.playingChannel === channel && v.region.loVel > 3 * STEP && v.age > RATE * .03) v.endQuick(RATE);
        }
        setPart(channel, kind, program) {
            const old = this.parts.get(channel);
            if (!kind) {
                if (old) { this.parts.delete(channel); this.ownVolume(channel, this.levels.has(channel) ? this.levels.get(channel) : 1); }
                return;
            }
            this.ownVolume(channel, 1);
            if (old && old.program === program && old.kind === kind) return;
            const second = (channel >> 1) % 2, drive = program === OVER ? 16 : 46;          // alphaTab gives every track two channels in a row
            this.parts.set(channel, { channel, kind, program, mix: 1, next: second * 2 + (channel & 1), force: new Map(), muted: new Set(),
                dry: [new Float32Array(MOST), new Float32Array(MOST)],
                amps: kind === 'guitar' ? [new GuitarAmp(drive, second ? .6 : -1), new GuitarAmp(drive, second ? -.4 : 1)] : kind === 'bass' ? [new BassAmp(program === 36 || program === 37)] : [],
                late: kind === 'guitar' ? [new Late(second ? 5 : 0), new Late(second ? 13 : 9)] : [] });
        }
        patch() {
            const [first] = this.voices();
            if (!first) return;
            const voice = Object.getPrototypeOf(first), render = voice.render;
            this.patched = true;
            if (voice.ownRender) return;
            voice.ownRender = render;
            voice.render = function (synth, buffer, at, n, mute) {
                const band = synth.band, mine = band && !band.broken && band.parts.get(this.playingChannel);
                const part = mine && (mine.kind !== 'drums' || KEYS.has(this.playingKey)) ? mine : null, fresh = this.born !== this.playIndex;
                if (fresh) { this.born = this.playIndex; this.age = 0; }
                this.age += n;
                if (!band || band.broken || !part && synth.outputMode !== 0) return render.call(this, synth, buffer, at, n, mute);
                /* alphaTab changes the loudness of a string every 64 samples, in a step: a note that is cut off, a track that is muted or turned down
                   clicks. Here it is played with the loudness of its envelope only, and both that and the volume of the track go up and down evenly. */
                const wanted = mute ? 0 : part ? 1 : this.mixVolume, shareWas = fresh ? wanted : this.share;
                this.share = shareWas + Math.max(-1, Math.min(1, (wanted - shareWas) * 8)) / 8;
                const smooth = (x, sides) => {
                    const now = this.ampEnv.level * Math.pow(10, .05 * this.noteGainDb), was = fresh ? now : this.was;
                    this.was = now;
                    for (let i = 0; i < n; i++) {
                        const k = (i + 1) / n, g = (now > 1e-9 ? (was + (now - was) * k) / now : 0) * (shareWas + (this.share - shareWas) * k);
                        for (let s = 0; s < sides; s++) x[i * sides + s] *= g;
                    }
                };
                if (!part) {
                    const both = band.both, mix = this.mixVolume;
                    both.fill(0, 0, 2 * n);
                    this.mixVolume = 1;
                    render.call(this, synth, both, 0, n, false);
                    this.mixVolume = mix;
                    smooth(both, 2);
                    for (let i = 0; i < 2 * n; i++) buffer[at + i] += both[i];
                    return;
                }
                /* one channel, and the volume of the track only behind the amplifier */
                const mode = synth.outputMode, mix = this.mixVolume, one = band.one, loVel = this.region.loVel, pan = this.region.pan;
                part.mix = mix;
                one.fill(0, 0, n);
                synth.outputMode = 2; this.mixVolume = 1;
                render.call(this, synth, one, 0, n, false);
                synth.outputMode = mode; this.mixVolume = mix;
                smooth(one, 1);
                const dry = part.dry[pan > .1 ? 1 : 0], g = 127 / (loVel + 10) * (part.force.get(this.playingKey) || 1);
                for (let i = 0; i < n; i++) dry[i] += one[i] * g;
            };
        }
        mix(buffer, at, n) {
            /* a new volume is a ramp, not a step: that would click */
            const wanted = this.volume, from = this.heard === undefined ? wanted : this.heard, way = Math.sign(wanted - from) / RAMP;
            const volumeAt = i => Math.abs(wanted - from) <= i / RAMP ? wanted : from + way * i;
            this.heard = volumeAt(n);
            if (!this.parts.size) {
                for (let i = at; i < at + 2 * n; i++) { const x = buffer[i] * volumeAt((i - at >> 1) + 1); buffer[i] = Math.abs(x) > .7 ? Math.sign(x) * (.7 + .3 * Math.tanh((Math.abs(x) - .7) / .3)) : x; }
                return;
            }
            const { left, right } = this;
            /* the volume of a track, times `k`, for every sample: it takes 8 blocks from silent to full */
            const level = (p, k) => {
                const wanted = p.mix * (this.levels.has(p.channel) ? this.levels.get(p.channel) / USUAL : 1), was = p.now === undefined ? wanted : p.now;
                p.now = Math.abs(wanted - was) < .125 ? wanted : was + Math.sign(wanted - was) / 8;
                const now = p.now;
                return i => (was + (now - was) * (i + 1) / n) * k;
            };
            left.fill(0, 0, n); right.fill(0, 0, n);
            const parts = [...this.parts.values()], tracks = new Set(parts.filter(p => p.kind === 'guitar').map(p => p.channel >> 1)).size;
            for (const p of parts) if (p.kind === 'guitar') {
                const g = level(p, .07 / Math.sqrt(Math.max(1, tracks)));
                p.dry.forEach((d, side) => {
                    if (!p.amps[side].run(d, n)) return;
                    p.late[side].run(d, n);
                    const near = side ? right : left, far = side ? left : right;
                    for (let i = 0; i < n; i++) { const x = d[i] * g(i); near[i] += x; far[i] += x * .12; }
                });
            }
            this.cabinets[0].run(left, n); this.cabinets[1].run(right, n);
            for (const p of parts) if (p.kind === 'bass') {
                const d = p.dry[0], g = level(p, 1.1);
                p.amps[0].run(d, n);
                for (let i = 0; i < n; i++) { const x = d[i] * g(i); left[i] += x; right[i] += x; }
            } else if (p.kind === 'drums') {
                const [l, r] = p.dry, g = level(p, 1.15);
                for (let i = 0; i < n; i++) { left[i] += Math.tanh(l[i] * 1.2) * g(i); right[i] += Math.tanh(r[i] * 1.2) * g(i); }
            }
            for (let i = 0; i < n; i++) {
                let l = chain(this.air[0], left[i] + buffer[at + 2 * i]), r = chain(this.air[1], right[i] + buffer[at + 2 * i + 1]);
                const peak = Math.max(Math.abs(l), Math.abs(r)) * this.gain;
                if (peak > .85) this.gain *= 1 - (1 - .85 / peak) * .25; else this.gain += (1 - this.gain) * 1.2e-4;
                const volume = volumeAt(i + 1);
                l = Math.tanh(l * this.gain * 1.05) * LOUD * volume; r = Math.tanh(r * this.gain * 1.05) * LOUD * volume;
                buffer[at + 2 * i] = l; buffer[at + 2 * i + 1] = r;
            }
        }
    }
    return Band;
    };

    const load = tab.synth.AlphaSynth.prototype.loadMidiFile;
    if (!load) return;
    /* The synthesizer is told nothing about muted strings but that the note is very short. That goes into the last bit of the velocity. */
    const markMuted = midi => {
        for (const track of midi.tracks || []) {
            const open = new Map();
            for (const e of track.events) {
                if (e.noteKey === undefined || e.noteVelocity === undefined || e.channel === 9) continue;
                const id = e.channel * 128 + e.noteKey;
                if (e.type === 128 && e.noteVelocity > 0) { e.noteVelocity = Math.max(2, e.noteVelocity & 126); open.set(id, e); }
                else if (open.has(id)) { const on = open.get(id); if (e.tick - on.tick <= SHORT) on.noteVelocity |= 1; open.delete(id); }
            }
        }
    };
    /* Unpacking the samples takes a second: when the file comes, not when a song is opened. A stand-in takes the presets, the font keeps the samples. */
    const loadFont = tab.synth.AlphaSynth.prototype.loadSoundFont;
    tab.synth.AlphaSynth.prototype.loadSoundFont = function (data, append) {
        loadFont.call(this, data, append);
        const synth = this.synthesizer, font = (this.loadedSoundFonts || []).slice(-1)[0];
        if (!append || !synth || !font || !synth.loadPresets || synth.band) return;
        const standIn = Object.create(synth);
        standIn.presets = [];
        try { Object.getPrototypeOf(synth).loadPresets.call(standIn, font, new Set([GUITAR[1], BASS[1]]), KEYS, false); } catch (e) { /* later then */ }
    };
    tab.synth.AlphaSynth.prototype.loadMidiFile = function (midi) {
        const synth = this.synthesizer;
        if (synth && !synth.band && synth.channelNoteOn) synth.band = new (bandAt(synth.outSampleRate))(synth);
        else if (synth && synth.band) synth.band.parts.clear();
        try { markMuted(midi); } catch (e) { /* then every note is an open one */ }
        return load.call(this, midi);
    };
})();
