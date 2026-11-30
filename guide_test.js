// Engine test with a fake clock, fake DOM, fake speech and fake audio.  Run: node guide_test.js
const assert = require('assert');

let now = 1_000_000;
Date.now = () => now;
const spoken = [], beeps = [];
const els = {};
const mk = () => ({ textContent: '', hidden: false, className: '', style: {}, onclick: null,
                    addEventListener() {}, classList: { add() {}, remove() {} } });
global.window = global;
Object.defineProperty(global, 'navigator', { value: {}, configurable: true });
global.document = { getElementById: (id) => (els[id] ??= mk()), addEventListener() {}, visibilityState: 'visible',
                    body: { classList: { add() {}, remove() {} } } };
global.localStorage = { getItem: () => null, setItem() {} };
global.SpeechSynthesisUtterance = function (t) { this.text = t; };
global.speechSynthesis = { cancel() {}, speak: (u) => spoken.push(u.text) };
global.AudioContext = function () {
  this.currentTime = 0; this.destination = {}; this.resume = () => {};
  this.createGain = () => ({ gain: { setValueAtTime() {}, exponentialRampToValueAtTime() {} }, connect() {} });
  this.createOscillator = () => { const o = { frequency: { value: 0 }, connect() {}, stop() {}, start() { beeps.push(o.frequency.value); } }; return o; };
};
let tickFn = null;
global.setInterval = (fn) => { tickFn = fn; return 1; };
global.clearInterval = () => { tickFn = null; };
global.confirm = () => true;
const run = (ms) => { for (let t = 0; t < ms; t += 100) { now += 100; if (tickFn) tickFn(); } };
const clearLog = () => { spoken.length = 0; beeps.length = 0; };

require('./static/guide.js');
const G = window.Guide;

// ---- step building
const steps = G.buildWorkout([{ name: 'Crunches', sets: 2, reps: 20 }, { name: 'Plank', sets: 1, secs: 10 }], 5, 'Core');
assert.deepStrictEqual(steps.map((s) => s.kind), ['prep', 'work', 'rest', 'work', 'rest', 'work']);
assert.strictEqual(steps[1].say, 'Crunches, set 1 of 2, 20 reps');
assert.strictEqual(steps[5].say, 'Plank, 10 seconds');
assert.strictEqual(steps[1].secs, null);   // rep based: waits for Done
assert.strictEqual(steps[5].secs, 10);
assert.strictEqual(G.buildIntervals(30, 15, 3).filter((s) => s.kind === 'work').length, 3);
assert.strictEqual(G.buildIntervals(30, 15, 3).filter((s) => s.kind === 'rest').length, 2);  // none after the last round
assert.strictEqual(G.buildCountdown(90)[0].secs, 90);

// ---- run a session
let finished = null;
G.start(steps, { onFinish: (mins) => { finished = mins; } });
assert.deepStrictEqual(spoken, ['Get ready']);

run(1900);                                           // 5s prep: nothing yet (3.1s left)
assert.deepStrictEqual(spoken, ['Get ready']);
run(200);                                            // 2.9s left -> 3 second mark
assert.strictEqual(spoken.at(-1), 'Next: Crunches, set 1 of 2, 20 reps');
run(3000);                                           // into the rep step
assert.strictEqual(els['g-title'].textContent, 'Crunches');
assert.strictEqual(els['g-done'].hidden, false);     // Done button for rep steps
assert.ok(beeps.filter((f) => f === 880).length === 3, 'three countdown beeps');
assert.ok(beeps.includes(1320), 'start tone');
assert.strictEqual(spoken.filter((s) => s === 'Crunches, set 1 of 2, 20 reps').length, 0, 'not announced twice');

clearLog();
els['g-done'].onclick();                             // finish the reps -> rest
assert.strictEqual(els['g-title'].textContent, 'Rest');
assert.deepStrictEqual(spoken, ['Rest']);
run(2100);                                           // rest is 5s: 3 seconds left
assert.strictEqual(spoken.at(-1), 'Next: Crunches, set 2 of 2, 20 reps');
run(3000);
assert.strictEqual(els['g-title'].textContent, 'Crunches');
els['g-done'].onclick();                             // -> rest
run(2100);
assert.strictEqual(spoken.at(-1), 'Next: Plank, 10 seconds');
run(3000);                                           // plank starts (timed, 10s)
assert.strictEqual(els['g-title'].textContent, 'Plank');
assert.strictEqual(els['g-done'].hidden, true);

// pause freezes the clock
run(3000);
assert.strictEqual(els['g-clock'].textContent, '0:07');
els['g-pause'].onclick();
run(20000);
assert.strictEqual(els['g-clock'].textContent, '0:07');
els['g-pause'].onclick();
clearLog();
run(4100);                                           // 7s - 4.1s = 2.9s left: countdown beeps start
assert.ok(beeps.includes(880));
assert.strictEqual(spoken.filter((s) => s.startsWith('Next')).length, 0, 'nothing follows the last step');
run(3000);
assert.strictEqual(spoken.at(-1), 'Workout complete. Nice work!');
assert.strictEqual(els['g-finish'].hidden, false);
assert.ok(finished > 0, 'reports elapsed minutes (pause time excluded)');
assert.ok(finished < 1, 'about 40 active seconds, not the 20s pause on top of it: ' + finished);

// ---- steps shorter than the 3s window still announce the next one
clearLog();
G.start([{ kind: 'prep', name: 'Get ready', secs: 2, say: 'Get ready' },
         { kind: 'work', name: 'Squats', secs: 5, say: 'Squats, 5 seconds', target: '0:05', sub: '' }], {});
run(100);
assert.ok(spoken.includes('Next: Squats, 5 seconds'));
console.log('GUIDE OK');
