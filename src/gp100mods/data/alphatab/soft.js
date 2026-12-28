/* Takes the clicks out of alphaTab's player. It is put before alphaTab.min.js (app/tab_view.py), which the page and its audio worklet both load.
   Pause, stop and a jump to another place throw away what waited to be played, in the middle of the sound; so does a computer that is late. Here the sound
   does not jump at such places: it goes on from where it was, and the difference dies away within DOWN samples. No sample comes earlier or later. */
(() => {
    'use strict';
    const DOWN = 256, LET_OUT_MS = 100;
    if (typeof AudioWorkletGlobalScope !== 'undefined' && globalThis instanceof AudioWorkletGlobalScope) {
        const register = globalThis.registerProcessor;
        const down = Float32Array.from({ length: DOWN }, (_, i) => (1 + Math.cos(Math.PI * i / DOWN)) / 2);
        const soft = Player => class extends Player {
            constructor(...a) {
                super(...a);
                this.waits = 0; this.sounds = false; this.ended = false;            // frames that wait; was the last one of the sound; stopped
                this.sides = [0, 1].map(() => ({ last: 0, before: 0, jump: 0, at: DOWN }));
                this.port.addEventListener('message', e => {
                    const m = e.data;
                    if (m.cmd === 'alphaSynth.output.addSamples') this.waits += m.samples.length / 2;
                    else if (m.cmd === 'alphaSynth.output.resetSamples') { this.waits = 0; this.cut = true; }
                    else if (m.cmd === 'alphaSynth.output.stop') this.ended = true;
                });
            }
            process(inputs, outputs, parameters) {
                const more = super.process(inputs, outputs, parameters), out = outputs[0], n = out && out[0] ? out[0].length : 0;
                if (!n) return more;
                const there = this.ended ? 0 : Math.min(n, this.waits);
                this.waits -= Math.min(n, this.waits);
                const cuts = [];                                                    // where the sound does not go on
                if (this.sounds !== there > 0 || this.sounds && this.cut) cuts.push(0);
                if (there > 0 && there < n) cuts.push(there);
                this.cut = false;
                this.sounds = there === n;
                for (let s = 0; s < out.length && s < 2; s++) {
                    const x = out[s], side = this.sides[s];
                    if (this.ended) x.fill(0);
                    for (let i = 0; i < n; i++) {
                        if (cuts.includes(i)) { side.jump = 2 * side.last - side.before - x[i]; side.at = 0; }
                        if (side.at < DOWN) x[i] += side.jump * down[side.at++];
                        side.before = side.last; side.last = x[i];
                    }
                }
                return more || this.sides.some(side => side.at < DOWN);
            }
        };
        globalThis.registerProcessor = (name, Player) => register.call(globalThis, name, name === 'alphatab' ? soft(Player) : Player);
    } else if (typeof AudioWorkletNode !== 'undefined') {
        /* a node that is taken away at once cannot let the sound die away */
        const own = AudioNode.prototype.disconnect;
        AudioWorkletNode.prototype.disconnect = function (...a) { setTimeout(() => { try { own.apply(this, a); } catch (e) { /* gone already */ } }, LET_OUT_MS); };
    }
})();
