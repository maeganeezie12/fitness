/* Guided workout / timer engine.
 * A "step" is { kind: 'prep'|'work'|'rest', name, sub, target, secs (null = tap Done), say }.
 * Timed steps count down; in the last 3 seconds there is a beep each second and the NEXT step is announced
 * out loud. Rep-based steps wait for a tap on Done. */
(function () {
  'use strict';
  const $ = (id) => document.getElementById(id);
  const S = { voice: true, beep: true, rest: 15 };
  try { Object.assign(S, JSON.parse(localStorage.getItem('guide') || '{}')); } catch (_) { /* no storage */ }
  const persist = () => { try { localStorage.setItem('guide', JSON.stringify(S)); } catch (_) { /* ignore */ } };

  let ac = null, wl = null, timer = null, active = false;
  let steps = [], opts = {}, i = 0, endAt = 0, remMs = 0, paused = false, pausedAt = 0, pausedTotal = 0, t0 = 0;
  let lastRem = null, nextAnnounced = false, announcedIdx = -1;

  // ---------- text helpers ----------
  const pad = (n) => String(n).padStart(2, '0');
  const clock = (s) => Math.floor(s / 60) + ':' + pad(s % 60);
  function spokenSecs(s) {
    const m = Math.floor(s / 60), r = s % 60, p = [];
    if (m) p.push(m + (m === 1 ? ' minute' : ' minutes'));
    if (r || !m) p.push(r + (r === 1 ? ' second' : ' seconds'));
    return p.join(' ');
  }

  // ---------- sound ----------
  function say(text) {
    if (!S.voice || !text) return;
    try {
      const synth = window.speechSynthesis;
      synth.cancel();
      const u = new SpeechSynthesisUtterance(text);
      u.lang = 'en-US'; u.rate = 1;
      synth.speak(u);
    } catch (_) { /* speech unsupported */ }
  }
  function beep(freq, ms) {
    if (!S.beep || !ac) return;
    try {
      const o = ac.createOscillator(), g = ac.createGain(), t = ac.currentTime;
      o.frequency.value = freq;
      o.connect(g); g.connect(ac.destination);
      g.gain.setValueAtTime(0.0001, t);
      g.gain.exponentialRampToValueAtTime(0.4, t + 0.01);
      g.gain.exponentialRampToValueAtTime(0.0001, t + ms / 1000);
      o.start(t); o.stop(t + ms / 1000 + 0.02);
    } catch (_) { /* audio unsupported */ }
  }
  function unlockAudio() {
    try {
      ac = ac || new (window.AudioContext || window.webkitAudioContext)();
      if (ac.resume) ac.resume();
    } catch (_) { /* ignore */ }
  }
  async function lock() {
    try { if ('wakeLock' in navigator) wl = await navigator.wakeLock.request('screen'); } catch (_) { /* denied */ }
  }
  function unlock() { try { if (wl) wl.release(); } catch (_) { /* ignore */ } wl = null; }
  document.addEventListener('visibilitychange', () => {
    if (active && document.visibilityState === 'visible') lock();
  });

  // ---------- step builders ----------
  function buildWorkout(exs, rest, title) {
    const flat = [];
    exs.forEach((e) => { const n = Math.max(1, e.sets || 1); for (let s = 1; s <= n; s++) flat.push({ e, s, n }); });
    const out = [{ kind: 'prep', name: 'Get ready', sub: title || '', target: '', secs: 5, say: 'Get ready' }];
    flat.forEach((f, k) => {
      const e = f.e;
      const target = e.secs ? clock(e.secs) : (e.reps ? e.reps + ' reps' : '');
      const spoken = e.secs ? spokenSecs(e.secs) : (e.reps ? e.reps + ' reps' : '');
      out.push({
        kind: 'work', name: e.name, sub: f.n > 1 ? 'Set ' + f.s + ' of ' + f.n : '', target,
        secs: e.secs || null,
        say: e.name + (f.n > 1 ? ', set ' + f.s + ' of ' + f.n : '') + (spoken ? ', ' + spoken : ''),
      });
      if (k < flat.length - 1 && rest > 0) out.push({ kind: 'rest', name: 'Rest', sub: '', target: '', secs: rest, say: 'Rest' });
    });
    return out;
  }
  function buildIntervals(work, rest, rounds) {
    const out = [{ kind: 'prep', name: 'Get ready', sub: rounds + ' rounds', target: '', secs: 5, say: 'Get ready' }];
    for (let r = 1; r <= rounds; r++) {
      out.push({ kind: 'work', name: 'Work', sub: 'Round ' + r + ' of ' + rounds, target: clock(work), secs: work,
                 say: 'Work. Round ' + r + ' of ' + rounds });
      if (r < rounds && rest > 0) out.push({ kind: 'rest', name: 'Rest', sub: '', target: '', secs: rest, say: 'Rest' });
    }
    return out;
  }
  function buildCountdown(secs) {
    return [{ kind: 'work', name: 'Timer', sub: '', target: clock(secs), secs, say: 'Go' }];
  }

  // ---------- rendering ----------
  function nextWork() {
    for (let j = i + 1; j < steps.length; j++) if (steps[j].kind === 'work') return steps[j];
    return null;
  }
  function paintClock() {
    const s = steps[i];
    if (!s) return;
    if (s.secs) {
      const ms = paused ? remMs : endAt - Date.now();
      $('g-clock').textContent = clock(Math.max(0, Math.ceil(ms / 1000)));
    } else {
      $('g-clock').textContent = s.target || '✓';
    }
  }
  function render() {
    const s = steps[i];
    $('stage').className = 'stage ' + s.kind;
    $('g-step').textContent = 'Step ' + (i + 1) + ' of ' + steps.length;
    $('g-kind').textContent = s.kind === 'rest' ? 'Rest' : s.kind === 'prep' ? 'Get ready' : 'Go';
    $('g-title').textContent = s.name;
    $('g-sub').textContent = s.sub || '';
    const nx = nextWork();
    $('g-next').textContent = nx ? 'Next: ' + nx.name + (nx.sub ? ' · ' + nx.sub : '') + (nx.target ? ' · ' + nx.target : '') : 'Last one!';
    $('g-hint').textContent = s.secs ? '' : 'Tap Done when you finish';
    $('g-done').hidden = !!s.secs;
    $('g-bar').style.width = Math.round((i / steps.length) * 100) + '%';
    paintClock();
  }

  // ---------- flow ----------
  function announceNext() {
    nextAnnounced = true;
    const n = steps[i + 1];
    if (!n || n.kind === 'rest') return;      // "Rest" is spoken when the rest begins
    announcedIdx = i + 1;
    say('Next: ' + n.say);
  }
  function go(idx) {
    i = idx;
    const s = steps[i];
    lastRem = null; nextAnnounced = false;
    if (s.secs) endAt = Date.now() + s.secs * 1000;
    render();
    if (i > 0) beep(1320, 300);
    if (announcedIdx !== i) say(s.say);       // not already announced during the last 3 seconds before
    if (announcedIdx === i) announcedIdx = -1;
  }
  function advance() {
    if (i + 1 >= steps.length) finish(); else go(i + 1);
  }
  function tick() {
    if (!active || paused) return;
    const s = steps[i];
    if (!s || !s.secs) return;
    const now = Date.now();
    const rem = Math.max(0, Math.ceil((endAt - now) / 1000));
    if (rem !== lastRem) {
      lastRem = rem;
      if (rem >= 1 && rem <= 3) {
        beep(880, 120);
        if (!nextAnnounced) announceNext();
      }
      paintClock();
    }
    if (now >= endAt) advance();
  }
  function finish() {
    clearInterval(timer); active = false; unlock();
    const total = Date.now() - t0 - pausedTotal;
    beep(1320, 200); setTimeout(() => beep(1760, 450), 250);
    say(opts.finishSay || 'Workout complete. Nice work!');
    $('g-bar').style.width = '100%';
    $('g-total').textContent = clock(Math.round(total / 1000));
    $('g-finish').hidden = false;
    if (opts.onFinish) opts.onFinish(Math.round(total / 6000) / 10, $('g-finish-extra'));
  }
  function togglePause() {
    if (!active) return;
    const now = Date.now();
    if (!paused) {
      paused = true; pausedAt = now; remMs = Math.max(0, endAt - now);
      try { window.speechSynthesis.cancel(); } catch (_) { /* ignore */ }
      $('g-pause').textContent = '▶';
    } else {
      paused = false; pausedTotal += now - pausedAt; endAt = now + remMs;
      $('g-pause').textContent = '⏸';
    }
    paintClock();
  }
  function back() {
    let t = Math.max(0, i - 1);
    if (steps[t].kind === 'rest' && t > 0) t--;
    announcedIdx = -1;
    go(t);
  }
  function close() {
    clearInterval(timer); active = false; unlock();
    try { window.speechSynthesis.cancel(); } catch (_) { /* ignore */ }
    $('stage').hidden = true;
    document.body.classList.remove('staged');
    if (opts.onClose) opts.onClose();
  }

  function start(st, o) {
    steps = st; opts = o || {};
    paused = false; pausedTotal = 0; announcedIdx = -1; t0 = Date.now();
    unlockAudio(); lock(); active = true;
    $('stage').hidden = false; $('g-finish').hidden = true; $('g-finish-extra').textContent = '';
    $('g-pause').textContent = '⏸';
    document.body.classList.add('staged');
    $('g-pause').onclick = togglePause;
    $('g-skip').onclick = () => { if (active) advance(); };
    $('g-done').onclick = () => { if (active) advance(); };
    $('g-back').onclick = () => { if (active) back(); };
    $('g-end').onclick = () => { if (!active || confirm('End this session?')) close(); };
    $('g-close').onclick = close;
    clearInterval(timer);
    timer = setInterval(tick, 100);
    go(0);
  }

  // ---------- settings UI (checkboxes on the page before starting) ----------
  function bindOpts() {
    const v = $('opt-voice'), b = $('opt-beep'), r = $('opt-rest'), t = $('opt-test');
    if (v) { v.checked = S.voice; v.onchange = () => { S.voice = v.checked; persist(); }; }
    if (b) { b.checked = S.beep; b.onchange = () => { S.beep = b.checked; persist(); }; }
    if (r) { r.value = S.rest; r.onchange = () => { S.rest = Math.max(0, Math.min(300, parseInt(r.value, 10) || 0)); r.value = S.rest; persist(); }; }
    if (t) t.onclick = () => { unlockAudio(); beep(880, 150); say('Next: Plank, 45 seconds'); };
  }
  if (typeof document !== 'undefined' && document.addEventListener) {
    document.addEventListener('DOMContentLoaded', bindOpts);
  }

  window.Guide = { start, buildWorkout, buildIntervals, buildCountdown, settings: S, bindOpts, _tick: tick };
})();
