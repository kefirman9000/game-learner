/* Game Learner app. Plain JS, hash routing, no build step. */
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmt = (v) => v == null || !isFinite(v) ? '–' : GLChart.fmtNum(v);
const main = $('#main');

// Thrown when you've moved to another page while a request for the old one was in flight:
// the old page stops right there instead of drawing over the new one.
class PageLeft extends Error { constructor() { super('page left'); this.name = 'PageLeft'; } }
window.addEventListener('unhandledrejection', (e) => { if (e.reason instanceof PageLeft) e.preventDefault(); });
let pageTicket = 0;

const api = {
  async req(method, url, body, isForm) {
    const ticket = pageTicket;
    const opt = { method, headers: {} };
    if (body !== undefined) {
      if (isForm) opt.body = body; else { opt.body = JSON.stringify(body); opt.headers['Content-Type'] = 'application/json'; }
    }
    const r = await fetch(url, opt);
    let data = null;
    try { data = await r.json(); } catch { /* not json */ }
    if (ticket !== pageTicket && method === 'GET') throw new PageLeft();
    if (!r.ok) throw new Error((data && data.error) || `${r.status} ${r.statusText}`);
    return data;
  },
  get: (u) => api.req('GET', u), post: (u, b = {}) => api.req('POST', u, b),
  del: (u) => api.req('DELETE', u), form: (u, f) => api.req('POST', u, f, true),
};

/* ---------------------------------------------------------------- ui helpers */
function toast(html, kind = '', ms = 4500) {
  const t = document.createElement('div');
  t.className = 'toast ' + kind; t.innerHTML = html;
  $('#toasts').appendChild(t);
  if (ms) setTimeout(() => t.remove(), ms);
  return t;
}
const fail = (e) => { if (!(e instanceof PageLeft)) toast(esc(e.message || e), 'bad', 7000); };

function modal({ title, body, actions = [], wide = false, onClose }) {
  const bg = document.createElement('div');
  bg.className = 'modal-bg';
  bg.innerHTML = `<div class="modal ${wide ? 'wide' : ''}"><div class="mh"><h2>${esc(title)}</h2>
    <button class="btn ghost sm" data-x>✕</button></div><div class="mb"></div><div class="mf"></div></div>`;
  const mb = $('.mb', bg); if (typeof body === 'string') mb.innerHTML = body; else mb.appendChild(body);
  const close = () => { bg.remove(); onClose && onClose(); };
  $('[data-x]', bg).onclick = close;
  bg.addEventListener('mousedown', (e) => { if (e.target === bg) close(); });
  const mf = $('.mf', bg);
  if (!actions.length) mf.remove();
  for (const a of actions) {
    const b = document.createElement('button');
    b.className = 'btn ' + (a.kind || ''); b.textContent = a.label;
    b.onclick = async () => { if (a.run) { b.disabled = true; try { if (await a.run(bg) !== false) close(); } catch (e) { fail(e); } b.disabled = false; } else close(); };
    mf.appendChild(b);
  }
  document.body.appendChild(bg);
  return { el: bg, close };
}

function confirmBox(title, text, label = 'Delete') {
  return new Promise(res => modal({ title, body: `<p>${text}</p>`, onClose: () => res(false),
    actions: [{ label: 'Cancel' }, { label, kind: 'primary', run: () => { res(true); } }] }));
}

function seg(name, options, value) {
  return `<div class="seg" data-seg="${name}">${options.map(([v, l]) =>
    `<button type="button" data-v="${v}" class="${String(v) === String(value) ? 'on' : ''}">${l}</button>`).join('')}</div>`;
}
function segVal(root, name) { const b = $(`[data-seg="${name}"] .on`, root); return b ? b.dataset.v : null; }
document.addEventListener('click', (e) => {
  const b = e.target.closest('.seg button'); if (!b) return;
  $$('button', b.parentElement).forEach(x => x.classList.remove('on')); b.classList.add('on');
  b.parentElement.dispatchEvent(new Event('change', { bubbles: true }));
});

const human = (n) => GLChart.fmtNum(n || 0);
function duration(sec) {
  if (sec == null || !isFinite(sec)) return '–';
  sec = Math.max(0, Math.round(sec));
  const h = Math.floor(sec / 3600), m = Math.floor(sec % 3600 / 60);
  return h ? `${h}h ${m}m` : m ? `${m}m` : `${sec}s`;
}
function prettyGame(g) {
  if (!g) return '';
  const base = g.replace(/-v\d+$/, '').replace(/-Custom$/, '');
  return base.replace(/-[^-]+$/, '').replace(/(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])/g, ' ');
}
const SYS = { Snes: 'SNES', GbAdvance: 'GBA', GameBoy: 'Game Boy', GbColor: 'GB Color', Nes: 'NES', Genesis: 'Genesis',
  Sms: 'Master System', GameGear: 'Game Gear', PCEngine: 'PC Engine', Atari2600: 'Atari 2600', N64: 'N64', NintendoDs: 'DS', '32x': '32X' };
const sysOf = (g) => { const b = (g || '').replace(/-v\d+$/, '').replace(/-Custom$/, ''); const s = b.split('-').pop(); return SYS[s] || s; };
function stateBadge(st) {
  const m = { running: ['green', 'Training', true], starting: ['blue', 'Starting', true], solving: ['blue', 'Solving the level', true], studying: ['blue', 'Studying recordings', true], recording: ['violet', 'Recording a milestone', true],
    stopping: ['amber', 'Stopping', true], saving: ['amber', 'Saving', true], finished: ['', 'Finished'], stopped: ['', 'Stopped'],
    crashed: ['red', 'Stopped unexpectedly'], error: ['red', 'Error'], new: ['', 'Not started'] }[st] || ['', st];
  return `<span class="badge ${m[0]}">${m[2] ? '<i class="pulse"></i>' : ''}${m[1]}</span>`;
}
const runLabel = (r) => `${r.config?.label || prettyGame(r.game)} · ${new Date(r.created * 1000).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })} ${new Date(r.created * 1000).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' })}`;
const isActive = (st) => ['running', 'starting', 'solving', 'studying', 'recording', 'stopping', 'saving'].includes(st);

/* ---------------------------------------------------------------- global state */
const G = { system: null, runs: [], games: [], cleanup: [] };

async function refreshRuns() {
  try { G.runs = await api.get('/api/runs'); } catch { return; }
  const active = G.runs.find(r => isActive(r.state));
  const pill = $('#trainPill');
  if (!active) { pill.classList.add('hidden'); return; }
  const pct = active.target ? Math.min(100, active.steps / active.target * 100) : 0;
  pill.classList.remove('hidden');
  pill.innerHTML = `<div class="row">${stateBadge(active.state)}</div>
    <div class="small" style="margin-top:6px;font-weight:600">${esc(prettyGame(active.game))}</div>
    <div class="tiny mono">${human(active.steps)} / ${human(active.target)} steps${active.status?.steps_per_sec ? ` · ${Math.round(active.status.steps_per_sec)}/s` : ''}</div>
    <div class="bar"><i style="width:${pct}%"></i></div>`;
  pill.onclick = () => go(`dashboard/${active.name}`);
}
setInterval(refreshRuns, 4000);

/* ---------------------------------------------------------------- game audio (Watch / Play) */
class PcmPlayer {
  /* Streams raw 48 kHz stereo PCM from the server into the speakers via Web Audio. */
  constructor() { this.ctx = null; this.gain = null; this.abort = null; this.t = 0; this.muted = false; }
  async start() {
    this.stop();
    this.ctx = this.ctx || new (window.AudioContext || window.webkitAudioContext)({ sampleRate: 48000 });
    if (this.ctx.state === 'suspended') await this.ctx.resume();
    this.gain = this.gain || this.ctx.createGain(); this.gain.connect(this.ctx.destination);
    this.gain.gain.value = this.muted ? 0 : 0.9;
    this.abort = new AbortController(); this.t = 0;
    let carry = new Uint8Array(0);
    try {
      const r = await fetch('/api/session/audio?' + Date.now(), { signal: this.abort.signal });
      const reader = r.body.getReader();
      while (true) {
        const { value, done } = await reader.read(); if (done) break;
        const buf = new Uint8Array(carry.length + value.length); buf.set(carry); buf.set(value, carry.length);
        const usable = buf.length - (buf.length % 4); carry = buf.slice(usable);
        if (!usable) continue;
        const pcm = new Int16Array(buf.buffer, 0, usable / 2), n = pcm.length / 2;
        const ab = this.ctx.createBuffer(2, n, 48000), L = ab.getChannelData(0), R = ab.getChannelData(1);
        for (let i = 0; i < n; i++) { L[i] = pcm[2 * i] / 32768; R[i] = pcm[2 * i + 1] / 32768; }
        const src = this.ctx.createBufferSource(); src.buffer = ab; src.connect(this.gain);
        const now = this.ctx.currentTime;
        if (this.t < now + 0.02 || this.t > now + 0.15) this.t = now + 0.05; // ~50 ms of buffer; never lag the picture by more than ~0.15 s
        src.start(this.t); this.t += ab.duration;
      }
    } catch (e) { /* stopped */ }
  }
  setMuted(m) { this.muted = m; if (this.gain) this.gain.gain.value = m ? 0 : 0.9; }
  stop() { if (this.abort) this.abort.abort(); this.abort = null; }
}
const sound = new PcmPlayer();
function soundButton() {
  return `<button class="btn" id="sndBtn" title="Game sound">${sound.muted ? '🔇 Sound off' : '🔊 Sound on'}</button>`;
}
function hookSoundButton() {
  const b = $('#sndBtn'); if (!b) return;
  b.onclick = () => { sound.setMuted(!sound.muted); b.textContent = sound.muted ? '🔇 Sound off' : '🔊 Sound on'; };
}

async function refreshLive() {
  try { const st = await api.get('/api/stream'); $('#liveDot').classList.toggle('hidden', !(st.live && st.to_server)); G.stream = st; } catch { }
}
setInterval(refreshLive, 5000);

/* ---------------------------------------------------------------- router */
const pages = {};
function go(path) { location.hash = '#/' + path; }
async function route() {
  G.cleanup.forEach(f => { try { f(); } catch { } }); G.cleanup = [];
  const ticket = ++pageTicket;
  $$('.modal-bg').forEach(m => m.remove());
  $('#tip').classList.add('hidden');
  const [name, ...rest] = (location.hash.replace(/^#\/?/, '') || 'library').split('/');
  const [arg, query] = (rest.join('/') || '').split('?');
  $$('.nav').forEach(n => n.classList.toggle('on', n.dataset.page === name));
  main.innerHTML = '';
  main.scrollTop = 0;
  const fn = pages[name] || pages.library;
  try { await fn(decodeURIComponent(arg || ''), new URLSearchParams(query || location.hash.split('?')[1] || '')); }
  catch (e) { if (ticket === pageTicket) fail(e); }
}
window.addEventListener('hashchange', route);
$$('.nav').forEach(n => n.addEventListener('click', () => go(n.dataset.page)));

function every(ms, fn) {
  const ticket = pageTicket;
  const id = setInterval(() => { if (ticket !== pageTicket) clearInterval(id); else fn(); }, ms);
  G.cleanup.push(() => clearInterval(id));
}
// Live video (MJPEG) holds a connection open; browsers allow only ~6 per site, so every
// stream must be closed when its page goes away or the app stops loading.
function stream(img, url) {
  if (!img || !img.isConnected) return;
  img.src = url;
  const stop = () => { img.src = 'data:,'; img.removeAttribute('src'); };
  G.cleanup.push(stop);
  const ticket = pageTicket;
  const watch = setInterval(() => { if (ticket !== pageTicket || !img.isConnected) { stop(); clearInterval(watch); } }, 1000);
  G.cleanup.push(() => clearInterval(watch));
}

/* ================================================================ LIBRARY */
const ROM_EXT = '.zip,.sfc,.smc,.gba,.gb,.gbc,.nes,.md,.gen,.smd,.sms,.gg,.pce,.a26,.32x,.n64,.z64,.v64,.nds';

pages.library = async () => {
  G.games = await api.get('/api/games');
  const systems = [...new Set(G.games.map(g => sysOf(g.game)))].sort();
  main.innerHTML = `<div class="page">
    <div class="page-head"><div class="grow"><h1>Your games</h1>
      <p>Add ROMs of games you own. Supported games learn from the real score; everything else learns by exploring.</p></div>
      <button class="btn" id="importPath">Import a folder…</button>
      <label class="btn primary"><input type="file" id="pick" multiple accept="${ROM_EXT}" hidden>＋ Add ROMs</label></div>
    <div class="drop" id="drop"><b>Drop ROM files or .zip files here</b>
      <span class="muted small">SNES, GBA, Game Boy, NES, Genesis, Master System, Game Gear, PC Engine, Atari 2600…</span></div>
    ${G.games.length ? `<div class="row wrap" style="margin:22px 0 14px">
      <div class="chips" id="chips"><button class="chip on" data-s="">All (${G.games.length})</button>
      ${systems.map(s => `<button class="chip" data-s="${esc(s)}">${esc(s)}</button>`).join('')}</div>
      <div class="spacer"></div><input type="text" id="search" placeholder="Search games" style="width:220px"></div>
      <div class="games" id="grid"></div>` : `<div class="callout" style="margin-top:18px">No games yet. Drop some ROMs above to get started.</div>`}
  </div>`;
  const drawGrid = () => {
    const sys = $('#chips .on')?.dataset.s || '', q = ($('#search')?.value || '').toLowerCase();
    const list = G.games.filter(g => (!sys || sysOf(g.game) === sys) && (!q || g.title.toLowerCase().includes(q) || g.game.toLowerCase().includes(q)));
    $('#grid').innerHTML = list.map(g => {
      const states = g.builtin_states.length + g.user_states.length;
      return `<div class="game">
        <div class="art">${g.thumb ? `<img src="${g.thumb}" alt="">` : `<div class="placeholder"><big>🎮</big>${esc(sysOf(g.game))}</div>`}
          <span class="sys badge">${esc(sysOf(g.game))}</span></div>
        <div class="body">
          <div class="title">${esc(g.title)}</div>
          <div class="chips">${g.learns_from === 'score' ? '<span class="badge green">Learns from score</span>' : '<span class="badge amber">Learns by exploring</span>'}
            <span class="badge">${states ? states + ' start point' + (states > 1 ? 's' : '') : 'Starts at power-on'}</span>
            ${g.runs.length ? `<span class="badge blue">${g.runs.length} run${g.runs.length > 1 ? 's' : ''}</span>` : ''}</div>
          <div class="actions">
            <button class="btn primary sm" data-train="${esc(g.game)}">Train AI</button>
            <button class="btn sm" data-play="${esc(g.game)}">Play</button>
            ${g.custom ? `<button class="btn sm ghost danger" data-rm="${esc(g.game)}" title="Remove">Remove</button>` : ''}
          </div></div></div>`;
    }).join('') || '<div class="muted">No matches.</div>';
  };
  if (G.games.length) {
    drawGrid();
    $('#chips').onclick = (e) => { const c = e.target.closest('.chip'); if (!c) return; $$('#chips .chip').forEach(x => x.classList.remove('on')); c.classList.add('on'); drawGrid(); };
    $('#search').oninput = drawGrid;
    $('#grid').onclick = async (e) => {
      const t = e.target.closest('button'); if (!t) return;
      if (t.dataset.train) go(`train/${t.dataset.train}`);
      if (t.dataset.play) go(`play/${t.dataset.play}`);
      if (t.dataset.rm && await confirmBox('Remove game?', `Remove <b>${esc(prettyGame(t.dataset.rm))}</b> from the library? Training runs are kept.`, 'Remove')) {
        await api.del(`/api/games/${t.dataset.rm}`).catch(fail); route();
      }
    };
  }
  const upload = async (files) => {
    if (!files.length) return;
    const fd = new FormData(); [...files].forEach(f => fd.append('files', f));
    const t = toast(`Adding ${files.length} file${files.length > 1 ? 's' : ''}…`, '', 0);
    try { showAdded(await api.form('/api/games/upload', fd)); } catch (e) { fail(e); }
    t.remove(); route();
  };
  $('#pick').onchange = (e) => upload(e.target.files);
  const drop = $('#drop');
  ['dragenter', 'dragover'].forEach(ev => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add('over'); }));
  ['dragleave', 'drop'].forEach(ev => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove('over'); }));
  drop.addEventListener('drop', (e) => upload(e.dataTransfer.files));
  $('#importPath').onclick = () => modal({
    title: 'Import a folder', body: `<label class="field">Folder or file path
      <input type="text" id="ipath" placeholder="C:\\Users\\you\\Downloads\\roms" style="width:100%"></label>
      <p class="tiny">Every ROM and .zip inside (including subfolders) is added. Paste the path from File Explorer's address bar.</p>`,
    actions: [{ label: 'Cancel' }, { label: 'Import', kind: 'primary', run: async (m) => {
      showAdded(await api.post('/api/games/import_path', { path: $('#ipath', m).value })); route(); } }],
  });
};

function showAdded(res) {
  const n = res.added.length;
  modal({ title: n ? `Added ${n} game${n > 1 ? 's' : ''}` : 'No games added', body:
    `<ul class="exports">${res.log.map(l => `<li class="small">${esc(l.trim())}</li>`).join('')}</ul>
     ${n ? '<p class="tiny">"Supported" games learn from the real in-game score. "Custom" games learn by exploring new screens.</p>' : ''}`,
    actions: n ? [{ label: 'Close' }, { label: 'Train the first one', kind: 'primary', run: () => go(`train/${res.added[0]}`) }] : [{ label: 'Close' }] });
}

/* ================================================================ NEW TRAINING */
const PRESETS = [
  [1_000_000, 'Quick look', 'See it start to get the idea'],
  [5_000_000, 'Standard', 'Clear improvement on most games'],
  [20_000_000, 'Long', 'Gets genuinely good at simpler games'],
  [50_000_000, 'Marathon', 'Leave it running for days'],
];

pages.train = async (gameArg) => {
  const [gl, sys] = await Promise.all([api.get('/api/games'), api.get('/api/system')]);
  G.system = sys;
  if (!gl.length) { main.innerHTML = `<div class="page"><h1>New training</h1><div class="callout" style="margin-top:16px">Add a game first on the <a href="#/library">Games</a> page.</div></div>`; return; }
  const sel = gl.find(g => g.game === gameArg) || gl[0];
  const envs = sys.suggested_envs || 6;
  main.innerHTML = `<div class="page" style="max-width:1000px">
    <div class="page-head"><div class="grow"><h1>Teach the AI a game</h1><p>Pick a game, choose what it should aim for, and decide what to record.</p></div></div>
    ${sys.training ? `<div class="callout warn" style="margin-bottom:14px">Another training run is in progress. Only one can run at a time; stop it on the Dashboard first.</div>` : ''}
    <div class="card">
      <div class="form-sec"><div class="lbl"><b><span class="step-num">1</span>Game</b><p>Which game to learn.</p></div>
        <div class="stack"><select id="game">${gl.map(g => `<option value="${esc(g.game)}" ${g === sel ? 'selected' : ''}>${esc(g.title)} (${esc(sysOf(g.game))})</option>`).join('')}</select>
        <div id="gameInfo" class="small muted"></div></div></div>
      <div class="form-sec"><div class="lbl"><b><span class="step-num">2</span>Starting point</b><p>Where every attempt begins.</p></div>
        <div class="stack"><select id="state"></select><div id="stateHint" class="small muted"></div>
          <label class="check" id="demoRow"><input type="checkbox" id="useDemos"><div><b>Copy my play first</b><span id="demoInfo"></span></div></label>
          <label class="field" style="margin-top:6px">AI brain <select id="brain">
            <option value="standard">Standard: fast, good for one game or level</option>
            <option value="large">Large: much better at many levels (whole game), needs a GPU to be quick</option></select></label>
          <label class="field" style="margin-top:6px">AI eyes <select id="vision">
            <option value="color112">Sharp: colour, more detail; small enemies stand out (best with a GPU)</option>
            <option value="gray84">Standard: small black-and-white picture, fastest</option></select></label>
          <label class="check" id="radarRow"><input type="checkbox" id="radar" checked><div><b>Enemy radar</b><span>Reads where every enemy and item is from the game's memory and marks them in what the AI sees (enemies as bright red blocks), so it knows where the danger is from the start. Viewers still see the normal game; Watch's "AI's view" shows the markers.</span></div></label>
          <label class="check" id="ghostRow"><input type="checkbox" id="ghost" checked><div><b>Race its own best</b><span>Points for being as fast as its fastest time so far at each point of the level or track, and a penalty for being slower. Pushes it to get quicker, not just finish.</span></div></label>
          <label class="check" id="forwardRow"><input type="checkbox" id="forward" checked><div><b>Keep moving forward</b><span>Once it clears a level it moves on to the next one and keeps retrying that one after every death, instead of going back to earlier levels. It only returns to the first level after going through all of them.</span></div></label>
          <label class="check" id="solverRow"><input type="checkbox" id="solver" checked><div><b>Solve it first</b><span>Before practice, spends <select id="solverMin" style="height:26px"><option value="5">5</option><option value="10" selected>10</option><option value="20">20</option><option value="40">40</option></select> minutes searching for a way through the level by trial and error with save states (the game plays out exactly the same every time, so this works far faster than learning). The route it finds gives practice save points all along the level, past where the AI would keep dying, and a recording it studies first. Routes are kept and reused by later runs.</span></div></label>
          <label class="check" id="hardRow"><input type="checkbox" id="practice" checked><div><b>Practise the hard parts</b><span>Some attempts start from the furthest point it has reached so far, so it gets practice where it actually fails instead of replaying the easy start.</span></div></label></div></div>
      <div class="form-sec"><div class="lbl"><b><span class="step-num">3</span>Goal</b><p>What counts as doing well.</p></div>
        <div class="choice-grid" id="goal">
          <div class="choice on" data-v="auto"><b>Automatic</b><span>Score if the game has one, otherwise exploring.</span></div>
          <div class="choice" data-v="game"><b>High score</b><span>Get the in-game number as high as possible.</span></div>
          <div class="choice" data-v="explore"><b>Explore</b><span>Reach screens and places it hasn't seen yet.</span></div>
          <div class="choice" data-v="both"><b>Score + curiosity</b><span>Score, plus a small bonus for new places. Good when points are rare.</span></div>
        </div></div>
      <div class="form-sec"><div class="lbl"><b><span class="step-num">4</span>How long</b><p>You can stop early or continue later; nothing is lost.</p></div>
        <div class="stack"><div class="choice-grid" id="len">${PRESETS.map(([v, n, d], i) =>
          `<div class="choice ${i === 1 ? 'on' : ''}" data-v="${v}"><b>${n} · ${human(v)}</b><span>${d}</span></div>`).join('')}</div>
          <div class="row wrap"><label class="field" style="flex:1">Game copies played at once: <b id="envsV">${envs}</b>
            <input type="range" id="envs" min="1" max="${Math.max(16, sys.cpus)}" value="${envs}"></label>
            <label class="field">Longest attempt
              <select id="maxSteps"><option value="2250">2.5 min</option><option value="4500" selected>5 min</option><option value="9000">10 min</option><option value="18000">20 min</option></select></label></div>
          <div id="eta" class="small muted"></div></div></div>
      <div class="form-sec"><div class="lbl"><b><span class="step-num">5</span>Recording</b><p>What to capture while it learns. Everything can be re-exported later in other sizes and formats.</p></div>
        <div class="stack">
          <label class="check"><input type="checkbox" id="rMile" checked><div><b>Milestone videos</b><span>Every <select id="rEvery" style="height:26px">
            <option value="100000">100K</option><option value="250000" selected>250K</option><option value="500000">500K</option><option value="1000000">1M</option></select>
            steps, record one full attempt (up to <select id="rLen" style="height:26px"><option>30</option><option selected>60</option><option>120</option><option>300</option></select> seconds).</span></div></label>
          <label class="check"><input type="checkbox" id="rBest" checked><div><b>Best-moment catches</b><span>Save game copy #1's new personal-best attempts as they happen.</span></div></label>
          <label class="check"><input type="checkbox" id="rTl" checked><div><b>Training timelapse</b><span>Keep a frame every <select id="rTlEvery" style="height:26px"><option value="50">50</option><option value="100" selected>100</option><option value="250">250</option></select> decisions, for a sped-up video of the whole learning process.</span></div></label>
          <label class="check"><input type="checkbox" id="rLive" checked><div><b>Live view</b><span>Show what it is doing right now on the Dashboard.</span></div></label>
          <div><h3 style="margin-top:8px">Preview overlay</h3><div class="row wrap small">
            <label class="check"><input type="checkbox" data-ov="score" checked><div>Score</div></label>
            <label class="check"><input type="checkbox" data-ov="buttons" checked><div>Buttons pressed</div></label>
            <label class="check"><input type="checkbox" data-ov="steps" checked><div>Training progress</div></label>
            <label class="check"><input type="checkbox" data-ov="brain" checked><div>"AI is thinking" panel</div></label>
            <label class="check"><input type="checkbox" data-ov="vision"><div>AI's-eye view</div></label></div></div>
        </div></div>
      <div class="form-sec"><div class="lbl"><b><span class="step-num">6</span>Name</b><p>Optional.</p></div>
        <input type="text" id="label" placeholder="e.g. First try"></div>
      <div class="row" style="padding-top:18px"><div class="spacer"></div><button class="btn primary big" id="go" ${sys.training ? 'disabled' : ''}>Start training</button></div>
    </div></div>`;

  const pick = (id) => $(`#${id}`).onclick = (e) => { const c = e.target.closest('.choice'); if (!c) return; $$(`#${id} .choice`).forEach(x => x.classList.remove('on')); c.classList.add('on'); updateEta(); };
  pick('goal'); pick('len');
  const updateGame = () => {
    const g = gl.find(x => x.game === $('#game').value);
    $('#gameInfo').innerHTML = g.learns_from === 'score'
      ? '✔ This game is supported: the AI can see the in-game score.'
      : 'This game has no score hooked up, so the AI will learn by exploring. Use "Play it yourself" to skip the title screens first.';
    const opts = (g.whole_game_levels ? [['__campaign__', `Whole game: all ${g.whole_game_levels} ${/Kart/.test(g.game) ? 'tracks' : 'levels'}, unlocking each as it beats the last`]] : [])
      .concat([['', g.builtin_states.length ? 'Game default' : 'Power-on (title screen)']])
      .concat(g.user_states.map(s => [s, `${s} (yours)`])).concat(g.builtin_states.map(s => [s, s]));
    $('#state').innerHTML = opts.map(([v, l]) => `<option value="${esc(v)}">${esc(l)}</option>`).join('');
    $('#stateHint').innerHTML = `<a href="#/play/${encodeURIComponent(g.game)}">Play it yourself</a> to save your own starting point (e.g. the first level).`;
    $('#hardRow').classList.toggle('hidden', !g.has_recipe);
    $('#solverRow').classList.toggle('hidden', !g.solvable);
    $('#forwardRow').classList.toggle('hidden', $('#state').value !== '__campaign__');
    $('#ghostRow').classList.toggle('hidden', !g.races_ghost);
    $('#radarRow').classList.toggle('hidden', !g.has_radar);
    const secs = g.demo_seconds || 0;
    $('#useDemos').disabled = !secs; $('#useDemos').checked = secs >= 60;
    $('#demoInfo').innerHTML = secs
      ? `Before practising, it studies your ${duration(secs)} of recorded play for this game and starts out copying you. 15–30 minutes of play works best.`
      : `Record yourself on <a href="#/play/${encodeURIComponent(g.game)}">Play it yourself</a> (turn on <b>Record for the AI</b>) and it can start by copying you instead of mashing buttons.`;
  };
  const updateEta = () => {
    const steps = +$('#len .on').dataset.v, n = +$('#envs').value;
    $('#envsV').textContent = n;
    const lo = n * (sys.gpu ? 120 : 45), hi = n * (sys.gpu ? 260 : 110);
    $('#eta').textContent = `Rough time on this PC: ${duration(steps / hi)} – ${duration(steps / lo)}${sys.gpu ? ' (GPU: ' + sys.gpu + ')' : ' (no GPU found, CPU only)'}. Uses about ${n} CPU cores.`;
  };
  const pickBrain = () => { $('#brain').value = ($('#state').value === '__campaign__' || sys.gpu) ? 'large' : 'standard'; $('#vision').value = sys.gpu ? 'color112' : 'gray84'; };
  $('#game').onchange = () => { updateGame(); pickBrain(); }; $('#envs').oninput = updateEta;
  $('#state').addEventListener('change', pickBrain);
  $('#state').addEventListener('change', () => $('#forwardRow').classList.toggle('hidden', $('#state').value !== '__campaign__')); setTimeout(pickBrain);
  updateGame(); updateEta();
  $('#go').onclick = async () => {
    const ov = {}; $$('[data-ov]').forEach(c => ov[c.dataset.ov] = c.checked);
    const body = {
      game: $('#game').value, state: $('#state').value || null, reward: $('#goal .on').dataset.v,
      steps: +$('#len .on').dataset.v, n_envs: +$('#envs').value, max_steps: +$('#maxSteps').value,
      name: null, learn_from_demos: $('#useDemos').checked, practice_hard_parts: $('#practice').checked, race_ghost: $('#ghost').checked, radar: $('#radar').checked && !$('#radarRow').classList.contains('hidden'), brain: $('#brain').value, vision: $('#vision').value,
      solver: $('#solver').checked && !$('#solverRow').classList.contains('hidden'), solver_minutes: +$('#solverMin').value,
      campaign_forward: $('#forward').checked,
      rec: { milestones: $('#rMile').checked, every: +$('#rEvery').value, clip_seconds: +$('#rLen').value,
        best_catches: $('#rBest').checked, timelapse: $('#rTl').checked, timelapse_every: +$('#rTlEvery').value,
        live_view: $('#rLive').checked, overlay: ov },
    };
    $('#go').disabled = true;
    try {
      const run = await api.post('/api/train', body);
      const label = $('#label').value.trim();
      if (label) await api.post(`/api/runs/${run.name}/rename`, { label });
      toast('Training started. The first results appear within a minute or two.');
      refreshRuns(); go(`dashboard/${run.name}`);
    } catch (e) { fail(e); $('#go').disabled = false; }
  };
};

/* ================================================================ DASHBOARD */
function runPicker(runs, current, page, filter = () => true) {
  const list = runs.filter(filter);
  return `<select id="runPick" style="min-width:280px">${list.map(r =>
    `<option value="${esc(r.name)}" ${r.name === current ? 'selected' : ''}>${esc(runLabel(r))}${isActive(r.state) ? ' (training now)' : ''}${r.human ? ' (your recordings)' : ''}</option>`).join('')}</select>`;
}
function hookPicker(page) { const p = $('#runPick'); if (p) p.onchange = () => go(`${page}/${p.value}`); }

function chartCard(id, title, legend, short = false, info = '') {
  return `<div class="card chart-card"><div class="chart-head"><h2>${title}</h2>${info ? `<span class="tiny" title="${esc(info)}" style="cursor:help">ⓘ</span>` : ''}
    <div class="legend">${legend || ''}</div><button class="btn ghost sm" data-chart-export="${id}" title="Save this chart as an image">⤓</button></div>
    <canvas class="chart ${short ? 'short' : ''}" id="ch_${id}"></canvas></div>`;
}

pages.dashboard = async (runName) => {
  await refreshRuns();
  const runs = G.runs.filter(r => !r.human);
  if (!runs.length) {
    main.innerHTML = `<div class="page"><h1>Dashboard</h1><div class="callout" style="margin-top:16px">No training yet. <a href="#/train">Start one</a> and watch it learn here.</div></div>`; return;
  }
  const active = runs.find(r => isActive(r.state));
  runName = runName || (active || runs[0]).name;
  main.innerHTML = `<div class="page">
    <div class="page-head"><div class="grow"><div class="row" id="dHead"></div><p id="dSub"></p></div>${runPicker(runs, runName, 'dashboard')}</div>
    <div id="dAlert"></div><div id="dLevels"></div>
    <div class="card" style="padding:14px 18px;margin-bottom:16px"><div class="row"><div class="spacer" style="flex:1">
      <div class="row small"><b id="pText"></b><span class="spacer"></span><span class="muted mono" id="pEta"></span></div>
      <div class="bar" style="margin-top:8px;height:8px"><i id="pBar" style="width:0"></i></div></div>
      <div class="row" id="dActions" style="margin-left:16px"></div></div></div>
    <div class="tiles" id="tiles"></div>
    <div class="grid" style="grid-template-columns:minmax(0,1.25fr) minmax(0,1fr);margin-top:16px">
      <div class="card"><div class="chart-head"><h2>Live: game copy #1</h2><div class="legend" id="liveHud"></div></div>
        <div class="screen" id="liveBox"><div class="empty">Live view appears once training is running.</div></div></div>
      <div class="card"><h2>Journal</h2><ul class="journal" id="journal"></ul></div>
    </div>
    <div class="section-title">Progress</div>
    <div class="grid" id="mainCharts"></div>
    <div class="section-title">Under the hood</div>
    <div class="grid g2" id="hoodCharts">
      ${chartCard('entropy', 'Exploration', '', true, 'Policy entropy. High = trying lots of different buttons; it falls as the AI becomes more decisive.')}
      ${chartCard('ev', 'Prediction quality', '', true, 'Explained variance: how well the AI predicts its own future score. Closer to 1 is better.')}
      ${chartCard('vloss', 'Value loss', '', true, 'How wrong its score predictions are. Spikes are normal when it discovers something new.')}
      ${chartCard('speed', 'Training speed', '', true, 'Decisions per second across all game copies.')}
    </div></div>`;
  hookPicker('dashboard');
  const charts = {};
  G.cleanup.push(() => Object.values(charts).forEach(c => c.destroy()));
  let sum = null, liveOn = false;

  const drawStatic = (s) => {
    const explore = s.reward !== 'game';
    $('#mainCharts').innerHTML = `${chartCard('score', explore && s.reward === 'explore' ? 'Score per attempt' : 'Score per attempt',
        '<span><i class="dot"></i>each attempt</span><span><i></i>average</span>')}
      ${explore ? chartCard('screens', 'New screens discovered per attempt', '<span><i class="dot"></i>each attempt</span><span><i></i>average</span>') : ''}
      ${chartCard('length', 'How long each attempt lasted', '<span><i class="dot"></i>each attempt</span><span><i></i>average</span>', true, 'In decisions (4 frames each). Longer usually means surviving longer.')}`;
    for (const id of ['score', 'screens', 'length', 'entropy', 'ev', 'vloss', 'speed']) {
      const c = $(`#ch_${id}`); if (!c) continue;
      charts[id] = new GLChart.Chart(c, { tipTitle: 'Step', zero: !['entropy', 'ev'].includes(id) });
    }
  };

  const loadCharts = async () => {
    const [ep, st] = await Promise.all([api.get(`/api/runs/${runName}/episodes`), api.get(`/api/runs/${runName}/stats`)]);
    const win = Math.max(5, Math.floor(ep.steps.length / 25));
    const pair = (y) => [{ x: ep.steps, y, type: 'scatter', name: 'This attempt', color: '--dot' },
                         { x: ep.steps, y: GLChart.rolling(y, win), type: 'line', name: `Average (last ${win})` }];
    charts.score?.set(pair(ep.score));
    charts.screens?.set(pair(ep.screens));
    charts.length?.set(pair(ep.length));
    const line = (y, name) => [{ x: st.steps, y, type: 'line', name }];
    charts.entropy?.set(line(st.entropy_loss.map(v => v == null ? null : -v), 'Entropy'));
    charts.ev?.set(line(st.explained_variance, 'Explained variance'));
    charts.vloss?.set(line(st.value_loss, 'Value loss'));
    charts.speed?.set(line(st.steps_per_sec, 'Steps / sec'));
  };

  const loadSummary = async () => {
    const s = await api.get(`/api/runs/${runName}`);
    const first = !sum; sum = s;
    if (first) drawStatic(s);
    const st = s.status || {};
    $('#dHead').innerHTML = `<h1>${esc(s.config?.label || prettyGame(s.game))}</h1>${stateBadge(s.state)}<span class="badge">${esc(sysOf(s.game))}</span>
      <span class="badge ${s.reward === 'game' ? 'green' : 'amber'}">${s.reward === 'game' ? 'Goal: high score' : s.reward === 'explore' ? 'Goal: explore' : 'Goal: score + curiosity'}</span>`;
    $('#dSub').textContent = `${s.n_envs} game copies · ${st.device === 'cuda' ? 'GPU' : 'CPU'}${s.config?.state ? ' · starts at ' + s.config.state : ''}`;
    const pct = s.target ? Math.min(100, s.steps / s.target * 100) : 0;
    $('#pBar').style.width = pct + '%';
    $('#pText').textContent = `${human(s.steps)} of ${human(s.target)} steps (${pct.toFixed(pct < 10 ? 1 : 0)}%)`;
    $('#pEta').textContent = isActive(s.state) ? `${st.elapsed_sec ? duration(st.elapsed_sec) + ' elapsed · ' : ''}${st.eta_sec ? 'about ' + duration(st.eta_sec) + ' left' : ''}` : '';
    const tiles = [
      ['Steps', human(s.steps), 'decisions made'], ['Attempts', fmt(s.episodes), 'episodes played'],
      ['Best milestone', fmt(s.best), 'score in a recorded attempt'], ['Recent average', fmt(s.avg50), 'last 50 attempts'],
      ['Speed', st.steps_per_sec ? Math.round(st.steps_per_sec) + '/s' : '–', 'steps per second'],
      ['Clips', fmt(s.clips), 'recorded so far'],
    ];
    $('#tiles').innerHTML = tiles.map(([k, v, d]) => `<div class="tile"><div class="k">${k}</div><div class="v">${v}</div><div class="s">${d}</div></div>`).join('');
    const A = [];
    if (isActive(s.state)) A.push(`<button class="btn danger" id="aStop" ${s.state === 'stopping' ? 'disabled' : ''}>■ Stop &amp; save</button>`);
    else A.push(`<button class="btn primary" id="aResume">▶ Continue training</button>`);
    A.push(`<button class="btn" onclick="go('watch/${s.name}')">Watch</button><button class="btn" onclick="go('recordings/${s.name}')">Recordings</button><button class="btn" id="aReport">Progress report</button>`);
    $('#dActions').innerHTML = A.join('');
    $('#aReport') && ($('#aReport').onclick = () => runExport(runName, { type: 'report' }));
    $('#aStop') && ($('#aStop').onclick = async () => { await api.post(`/api/runs/${runName}/stop`); toast('Stopping after the current step. It will save, record a final clip and build the highlight reel.'); loadSummary(); });
    $('#aResume') && ($('#aResume').onclick = () => resumeDialog(runName, loadSummary));
    const wg = s.whole_game;
    $('#dLevels').innerHTML = wg ? `<div class="card" style="margin-bottom:14px"><div class="chart-head"><h2>Whole game</h2>
      <div class="legend"><span>${wg.unlocked} of ${wg.levels.length} levels unlocked · a level unlocks the next after 3 clears</span></div></div>
      <div class="row wrap">${wg.levels.map((l, i) => { const t = wg.tallies[l] || {}; const open = i < wg.unlocked;
        return `<span class="badge ${t.clears ? 'green' : open ? 'blue' : ''}" title="${t.tries || 0} tries, ${t.clears || 0} clears">${esc(l)}${t.clears ? ' ✓' + t.clears : open ? '' : ' 🔒'}</span>`; }).join('')}</div></div>` : '';
    $('#dAlert').innerHTML = ['crashed', 'error'].includes(s.state) ? `<div class="callout bad" style="margin-bottom:14px"><b>Training stopped unexpectedly.</b>
      ${esc(st.error || '')} Your progress up to the last milestone is saved; press Continue to pick up from there.
      ${s.log_tail ? `<details style="margin-top:8px"><summary>Technical details</summary><pre class="log">${esc(s.log_tail)}</pre></details>` : ''}</div>` : '';
    $('#journal').innerHTML = s.journal.slice().reverse().map(l => {
      const m = l.match(/^- (\S+ \S+) - (.*)$/); const when = m ? m[1] : '', text = m ? m[2] : l;
      return `<li class="${text.includes('new best') ? 'best' : ''}"><span class="when">${esc(when)}</span>${esc(text).replace(/\*\*(.+?)\*\*/g, '<b>$1</b>').replace(/`.*?`/g, '')}</li>`;
    }).join('') || '<li class="muted">Entries appear at each milestone.</li>';
    const wantLive = isActive(s.state) && s.config?.rec?.live_view !== false;
    if (wantLive && !liveOn) {
      liveOn = true; $('#liveBox').innerHTML = '<img id="liveImg" alt="live">';
      stream($('#liveImg'), `/api/runs/${runName}/live.mjpg`);
    } else if (!wantLive && !liveOn && s.has_live) {
      $('#liveBox').innerHTML = `<img src="/api/runs/${runName}/file/live.jpg?t=${Date.now()}" alt=""><div class="hud">Last frame (training ${s.state})</div>`;
    }
  };
  const loadLive = async () => {
    if (!liveOn) return;
    const l = await api.get(`/api/runs/${runName}/live.json`).catch(() => ({}));
    if (l.t && l.note) $('#liveHud').innerHTML = `<span><b>${esc(l.note)}</b></span><span>pressing <b>${esc(l.action)}</b></span>`;
    else if (l.t) $('#liveHud').innerHTML = `<span>score <b>${fmt(l.score)}</b></span><span>pressing <b>${esc(l.action)}</b></span>${l.screens ? `<span>new screens <b>${l.screens}</b></span>` : ''}`;
  };
  await loadSummary(); await loadCharts();
  every(3000, () => loadSummary().catch(() => {}));
  every(1000, loadLive);
  every(10000, () => loadCharts().catch(() => {}));
  $('.page').addEventListener('click', (e) => {
    const b = e.target.closest('[data-chart-export]'); if (!b) return;
    const map = { score: 'score', screens: 'screens', length: 'length', entropy: 'entropy', ev: 'explained_variance', vloss: 'value_loss', speed: 'speed' };
    runExport(runName, { type: 'chart', chart: map[b.dataset.chartExport], format: 'png', dark: document.documentElement.dataset.theme === 'dark' });
  });
};

function resumeDialog(runName, after) {
  modal({ title: 'Continue training', body: `<p class="muted">Picks up exactly where it stopped.</p><div class="choice-grid" id="more">
    ${[[1_000_000, '+1M'], [2_000_000, '+2M'], [5_000_000, '+5M'], [10_000_000, '+10M']].map(([v, l], i) =>
      `<div class="choice ${i === 1 ? 'on' : ''}" data-v="${v}"><b>${l} steps</b></div>`).join('')}</div>`,
    actions: [{ label: 'Cancel' }, { label: 'Continue', kind: 'primary', run: async (m) => {
      await api.post(`/api/runs/${runName}/resume`, { steps: +$('#more .on', m).dataset.v });
      toast('Training resumed.'); refreshRuns(); after && after(); } }] });
  setTimeout(() => { const g = $('#more'); g && (g.onclick = (e) => { const c = e.target.closest('.choice'); if (!c) return; $$('#more .choice').forEach(x => x.classList.remove('on')); c.classList.add('on'); }); });
}

/* ================================================================ EXPORT JOBS */
async function runExport(runName, body) {
  const t = toast('Exporting… this can take a moment for long videos.', '', 0);
  try {
    let j = await api.post(`/api/runs/${runName}/export`, body);
    while (j.state === 'working') { await new Promise(r => setTimeout(r, 800)); j = await api.get(`/api/jobs/${j.id}`); }
    t.remove();
    if (j.state === 'error') throw new Error(j.error);
    toast(`Exported <b>${esc(j.file)}</b>. <a href="${j.url}?download=1">Download</a>${j.copied_to ? `<br><span class="small">Also saved to ${esc(j.copied_to)}</span>` : ''}`, '', 12000);
    G.onExport && G.onExport();
    return j;
  } catch (e) { t.remove(); fail(e); }
}

/* ================================================================ RECORDINGS */
const KIND = { milestone: ['blue', 'Milestone'], catch: ['green', 'Best moment'], watch: ['violet', 'Watch recording'], human: ['amber', 'You playing'] };

pages.recordings = async (runName) => {
  await refreshRuns();
  if (!G.runs.length) { main.innerHTML = `<div class="page"><h1>Recordings &amp; export</h1><div class="callout" style="margin-top:16px">Nothing recorded yet. Start a training run and clips appear here at each milestone.</div></div>`; return; }
  runName = runName || (G.runs.find(r => isActive(r.state)) || G.runs.find(r => r.clips) || G.runs[0]).name;
  const run = G.runs.find(r => r.name === runName) || G.runs[0];
  runName = run.name;
  const [clips, exportsList, models] = await Promise.all([api.get(`/api/runs/${runName}/clips`), api.get(`/api/runs/${runName}/exports`), api.get(`/api/runs/${runName}/models`)]);
  const kinds = [...new Set(clips.map(c => c.kind))];
  main.innerHTML = `<div class="page">
    <div class="page-head"><div class="grow"><h1>Recordings &amp; export</h1><p>${esc(run.config?.label || prettyGame(run.game))}: ${clips.length} clip${clips.length === 1 ? '' : 's'}</p></div>
      ${runPicker(G.runs, runName, 'recordings')}<button class="btn" id="openFolder">Open exports folder</button></div>
    <div class="grid" style="grid-template-columns:minmax(0,1.3fr) minmax(0,1fr)">
      <div class="card"><div class="chart-head"><h2>Highlight reel</h2><span class="tiny">every milestone, back to back</span></div>
        ${run.has_reel ? `<video controls preload="metadata" style="width:100%;border-radius:8px;background:#000" src="/api/runs/${runName}/file/highlights.mp4"></video>`
          : `<div class="screen"><div class="empty">The reel is built automatically when training finishes,<br>or make one now with the button below.</div></div>`}
        <div class="row" style="margin-top:12px"><button class="btn primary" data-x="reel">Make highlight reel…</button>
          ${run.has_reel ? `<a class="btn" href="/api/runs/${runName}/file/highlights.mp4?download=1">Download</a>` : ''}</div></div>
      <div class="card"><h2>Export</h2><div class="stack">
        ${[['report', 'Progress report', 'How it is doing, what stands out, charts and logs. Share it to get help'],
           ['reel', 'Highlight reel', 'Milestones stitched together with title cards'],
           ['timelapse', 'Training timelapse', 'The whole learning process, sped up'],
           ['chart', 'Charts', 'Score and training graphs as images'],
           ['data', 'Data (CSV)', 'Every attempt and training stat, for Excel or Sheets'],
           ['model', 'AI brain', 'The trained model file, at any milestone'],
           ['run', 'Full backup', 'The whole run in one .zip, to move to another PC']].map(([k, t, d]) =>
          `<div class="row"><div style="flex:1"><b>${t}</b><div class="tiny">${d}</div></div><button class="btn sm" data-x="${k}">Export…</button></div>`).join('')}
      </div></div></div>
    <div class="section-title">Clips</div>
    ${clips.length ? `<div class="chips" id="kinds" style="margin-bottom:12px"><button class="chip on" data-k="">All (${clips.length})</button>
      ${kinds.map(k => `<button class="chip" data-k="${k}">${(KIND[k] || ['', k])[1]}</button>`).join('')}</div><div class="clips" id="clips"></div>`
      : '<div class="callout">No clips in this run yet.</div>'}
    <div class="section-title">Exported files</div>
    <div class="card" id="exportsBox"></div></div>`;
  hookPicker('recordings');
  const drawClips = () => {
    const k = $('#kinds .on')?.dataset.k || '';
    $('#clips').innerHTML = clips.filter(c => !k || c.kind === k).map(c => {
      const [col, lab] = KIND[c.kind] || ['', c.kind];
      return `<div class="clip"><video controls preload="metadata" src="/api/runs/${runName}/file/${c.preview}"></video>
        <div class="body"><div class="meta"><span class="badge ${col}">${lab}</span>
          ${c.kind === 'milestone' || c.kind === 'catch' ? `<span class="badge">${human(c.steps)} steps</span>` : ''}
          <span class="badge">score ${fmt(c.score)}</span><span class="tiny">${c.seconds}s${c.audio ? ' · 🔊' : ''}</span></div>
          <div class="small" style="margin-bottom:8px">${esc(c.title || '')}</div>
          <div class="row"><button class="btn sm primary" data-clip="${esc(c.name)}">Export…</button>
          <a class="btn sm" href="/api/runs/${runName}/file/${c.preview}?download=1">Download</a><span class="spacer"></span>
          <button class="btn sm ghost danger" data-del="${esc(c.name)}">Delete</button></div></div></div>`;
    }).join('');
  };
  const drawExports = async () => {
    const list = await api.get(`/api/runs/${runName}/exports`);
    $('#exportsBox').innerHTML = list.length ? `<ul class="exports">${list.map(f => `<li><span style="flex:1">${esc(f.name)}</span>
      <span class="tiny">${(f.size / 1048576).toFixed(1)} MB</span><a class="btn sm" href="/api/runs/${runName}/file/exports/${encodeURIComponent(f.name)}?download=1">Download</a>
      ${/\.(mp4|webm)$/.test(f.name) ? `<a class="btn sm" target="_blank" href="/api/runs/${runName}/file/exports/${encodeURIComponent(f.name)}">Play</a>` : ''}
      ${/\.(png|svg|gif)$/.test(f.name) ? `<a class="btn sm" target="_blank" href="/api/runs/${runName}/file/exports/${encodeURIComponent(f.name)}">View</a>` : ''}</li>`).join('')}</ul>`
      : '<div class="muted small">Nothing exported yet. Exports also get copied to your exports folder (see Settings).</div>';
  };
  G.onExport = drawExports; G.cleanup.push(() => G.onExport = null);
  if (clips.length) {
    drawClips();
    $('#kinds').onclick = (e) => { const c = e.target.closest('.chip'); if (!c) return; $$('#kinds .chip').forEach(x => x.classList.remove('on')); c.classList.add('on'); drawClips(); };
    $('#clips').onclick = async (e) => {
      const b = e.target.closest('button'); if (!b) return;
      if (b.dataset.clip) clipExportDialog(runName, clips.find(c => c.name === b.dataset.clip));
      if (b.dataset.del && await confirmBox('Delete clip?', 'This removes the clip and its master copy.')) {
        await api.del(`/api/runs/${runName}/clips/${b.dataset.del}`); route();
      }
    };
  }
  drawExports();
  $('#openFolder').onclick = () => api.post('/api/open', { exports: true }).catch(fail);
  $('.page').addEventListener('click', (e) => {
    const b = e.target.closest('[data-x]'); if (!b) return;
    exportDialog(b.dataset.x, runName, run, models);
  });
};

const OVERLAY_OPTS = [['score', 'Score'], ['buttons', 'Buttons pressed'], ['steps', 'Label / progress'], ['brain', '"AI is thinking" panel'], ['vision', "AI's-eye view"]];
function overlayBoxes(defaults = { score: true, buttons: true, steps: true, brain: false, vision: false }) {
  return `<div class="row wrap small">${OVERLAY_OPTS.map(([k, l]) => `<label class="check"><input type="checkbox" data-ov="${k}" ${defaults[k] ? 'checked' : ''}><div>${l}</div></label>`).join('')}</div>`;
}
const readOverlay = (m) => { const o = {}; $$('[data-ov]', m).forEach(c => o[c.dataset.ov] = c.checked); return o; };
const FORMAT_SEG = (v = 'mp4') => seg('format', [['mp4', 'MP4'], ['webm', 'WebM'], ['gif', 'GIF']], v);
const SCALE_SEG = (v = 3) => seg('scale', [[1, '1×'], [2, '2×'], [3, '3×'], [4, '4×']], v);

function clipExportDialog(runName, clip) {
  modal({ title: `Export clip`, wide: true, body: `<div class="grid g2">
    <div><video controls src="/api/runs/${runName}/file/${clip.preview}" style="width:100%;border-radius:8px;background:#000"></video>
      <p class="tiny">${esc(clip.title || '')} · ${clip.seconds}s · score ${fmt(clip.score)}</p></div>
    <div class="stack">
      <label class="field">Format ${FORMAT_SEG()}</label>
      <label class="field">Size (× original pixels) ${SCALE_SEG(3)}</label>
      <label class="field">Speed ${seg('speed', [['slow', '½× slow-mo'], [1, '1×'], [2, '2×'], [4, '4×'], [8, '8×']], 1)}</label>
      <div class="row"><label class="field" style="flex:1">Start at (sec)<input type="number" id="tStart" min="0" step="0.5" value="0"></label>
        <label class="field" style="flex:1">End at (sec)<input type="number" id="tEnd" min="0" step="0.5" placeholder="${clip.seconds}"></label></div>
      <div><h3>Overlay</h3>${overlayBoxes()}</div>
      <label class="check"><input type="checkbox" id="xAudio" ${clip.audio ? 'checked' : 'disabled'}><div><b>Include game audio</b>
        <span>${clip.audio ? 'Follows the speed and trim. Not available for GIF.' : 'This clip has no audio.'}</span></div></label>
      <p class="tiny">GIFs are capped at 15 fps to keep the file size sensible.</p></div></div>`,
    actions: [{ label: 'Cancel' }, { label: 'Export', kind: 'primary', run: (m) => {
      const sp = segVal(m, 'speed');
      runExport(runName, { type: 'clip', clip: clip.name, format: segVal(m, 'format'), scale: +segVal(m, 'scale'),
        speed: sp === 'slow' ? 1 : +sp, slowmo: sp === 'slow', start: +$('#tStart', m).value || 0,
        end: $('#tEnd', m).value || null, overlay: readOverlay(m), audio: $('#xAudio', m).checked });
    } }] });
}

function exportDialog(kind, runName, run, models) {
  const D = {
    reel: ['Highlight reel', `<div class="stack"><label class="field">Format ${FORMAT_SEG()}</label>
      <label class="field">Size ${SCALE_SEG(2)}</label>
      <label class="field">Seconds from each milestone ${seg('secs', [[5, '5'], [10, '10'], [15, '15'], [30, '30'], [60, '60']], 15)}</label>
      <label class="check"><input type="checkbox" id="xCatch"><div><b>Include best-moment catches</b></div></label>
      <label class="check"><input type="checkbox" id="xTitles" checked><div><b>Title cards</b><span>"After 500K steps" between clips</span></div></label>
      <label class="check"><input type="checkbox" id="xAudio" checked><div><b>Include game audio</b><span>Silence plays under title cards</span></div></label>
      <div><h3>Overlay</h3>${overlayBoxes()}</div></div>`,
      (m) => ({ type: 'reel', format: segVal(m, 'format'), scale: +segVal(m, 'scale'), seconds: +segVal(m, 'secs'),
        catches: $('#xCatch', m).checked, titles: $('#xTitles', m).checked, overlay: readOverlay(m), audio: $('#xAudio', m).checked })],
    timelapse: ['Training timelapse', `<div class="stack"><label class="field">Format ${FORMAT_SEG()}</label>
      <label class="field">Size ${SCALE_SEG(2)}</label>
      <label class="field">Playback speed (frames per second) ${seg('fps', [[15, '15'], [30, '30'], [60, '60']], 30)}</label>
      <label class="check"><input type="checkbox" id="xLabel" checked><div><b>Show the training step</b></div></label>
      ${run.config?.rec?.timelapse === false ? '<div class="callout warn">Timelapse recording was off for this run.</div>' : ''}</div>`,
      (m) => ({ type: 'timelapse', format: segVal(m, 'format'), scale: +segVal(m, 'scale'), fps: +segVal(m, 'fps'), label: $('#xLabel', m).checked })],
    chart: ['Chart image', `<div class="stack"><label class="field">Chart <select id="xChart">
        <option value="score">Score per attempt</option><option value="screens">New screens per attempt</option><option value="length">Attempt length</option>
        <option value="entropy">Exploration (entropy)</option><option value="explained_variance">Prediction quality</option>
        <option value="value_loss">Value loss</option><option value="speed">Training speed</option></select></label>
      <label class="field">Format ${seg('format', [['png', 'PNG'], ['svg', 'SVG'], ['pdf', 'PDF']], 'png')}</label>
      <label class="field">Background ${seg('bg', [['light', 'Light'], ['dark', 'Dark']], document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light')}</label></div>`,
      (m) => ({ type: 'chart', chart: $('#xChart', m).value, format: segVal(m, 'format'), dark: segVal(m, 'bg') === 'dark' })],
    report: ['Progress report', `<p>A <b>report.html</b> you can open in any browser: whether it's improving, how attempts end, what stands out (with suggestions), charts and the journal. Plus <b>summary.json</b> and the raw logs, all zipped. Send the zip to someone (or Claude) to get help with a run.</p>`,
      () => ({ type: 'report' })],
    data: ['Data (CSV)', `<p>Exports <b>attempts.csv</b> (every attempt: score, length, screens), <b>training_stats.csv</b>, the journal and settings, zipped.</p>`,
      () => ({ type: 'data' })],
    model: ['AI brain', `<label class="field">Which version <select id="xModel">${models.map(m =>
        `<option value="${m}">${m.startsWith('step_') ? 'After ' + human(+m.slice(5)) + ' steps' : m[0].toUpperCase() + m.slice(1)}</option>`).join('')}</select></label>
      <p class="tiny">A Stable-Baselines3 PPO model (.zip). Load it with PPO.load() or drop it into another Game Learner's run folder.</p>`,
      (m) => ({ type: 'model', model: $('#xModel', m).value })],
    run: ['Full backup', `<label class="check"><input type="checkbox" id="xModels" checked><div><b>Include AI brains</b><span>Needed to keep training or watching on another PC</span></div></label>
      <label class="check"><input type="checkbox" id="xTl"><div><b>Include timelapse frames</b><span>Can be large</span></div></label>`,
      (m) => ({ type: 'run', models: $('#xModels', m).checked, timelapse: $('#xTl', m).checked })],
  }[kind];
  modal({ title: `Export: ${D[0]}`, body: D[1], actions: [{ label: 'Cancel' }, { label: 'Export', kind: 'primary', run: (m) => { runExport(runName, D[2](m)); } }] });
}

/* ================================================================ SAVED AIs */
pages.manage = async () => {
  const runs = await api.get('/api/manage');
  const mb = (b) => b >= 1e9 ? (b / 1e9).toFixed(1) + ' GB' : (b / 1e6).toFixed(b >= 1e8 ? 0 : 1) + ' MB';
  const when = (t) => new Date(t * 1000).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
  const brainName = (m) => m.startsWith('step_') ? `After ${human(+m.slice(5))} steps` : ({ best: 'Best-scoring moment', latest: 'Newest', final: 'When training stopped' }[m] || m);
  const total = runs.reduce((a, r) => a + r.size, 0);
  main.innerHTML = `<div class="page">
    <div class="page-head"><div class="grow"><h1>Saved AIs</h1><p>Every training run and the brains it saved. Rename, open, or select and delete to free up space. ${runs.length} runs · ${mb(total)} in total.</p></div></div>
    ${runs.length ? `<div class="card">
      <div class="row" style="margin-bottom:10px"><label class="check"><input type="checkbox" id="mAll"><div>Select all</div></label><span class="spacer"></span>
        <span class="small muted" id="mSel"></span><button class="btn danger" id="mDel" disabled>Delete selected</button></div>
      <div class="stack" id="mList">${runs.map(r => `
        <div class="card" style="padding:10px 12px" data-run="${esc(r.name)}">
          <div class="row wrap">
            <input type="checkbox" class="mPick" value="${esc(r.name)}" ${isActive(r.state) ? 'disabled title="Stop training first"' : ''}>
            <div style="flex:1;min-width:220px"><b class="mName" title="Click to rename" style="cursor:pointer">${esc(r.label || prettyGame(r.game))}</b>
              ${stateBadge(r.state)}${r.whole_game ? ' <span class="badge blue">whole game</span>' : ''}${r.human ? ' <span class="badge">your recordings</span>' : ''}
              <div class="tiny muted">${esc(prettyGame(r.game))} · started ${when(r.created)} · ${human(r.steps || 0)} steps${r.best != null ? ` · best ${fmt(r.best)}` : ''} · ${r.clips} clips · <b>${mb(r.size)}</b></div></div>
            ${r.human ? '' : `<a class="btn sm" href="#/dashboard/${encodeURIComponent(r.name)}">Dashboard</a><a class="btn sm" href="#/watch/${encodeURIComponent(r.name)}">Watch</a>`}
            ${r.models.length ? `<button class="btn sm mBrains">Brains (${r.models.length}) ▾</button>` : ''}
          </div>
          <div class="mBrainList hidden" style="margin:10px 0 0 26px">
            ${r.models.map(m => `<label class="check"><input type="checkbox" class="mBrain" value="${esc(m.name)}" ${isActive(r.state) && m.name === 'latest' ? 'disabled title="In use by training"' : ''}>
              <div>${esc(brainName(m.name))} <span class="tiny muted">${mb(m.size)} · saved ${when(m.modified)}</span></div></label>`).join('')}
            <div class="row" style="margin-top:6px"><button class="btn sm danger mBrainDel">Delete selected brains</button>
              <span class="tiny muted">Watch and streaming need at least one brain; milestone brains are only for looking back.</span></div>
          </div>
        </div>`).join('')}</div></div>`
      : '<div class="callout">No training runs yet.</div>'}</div>`;
  if (!runs.length) return;
  const picks = () => $$('.mPick:checked').map(i => i.value);
  const upd = () => {
    const p = picks(), size = runs.filter(r => p.includes(r.name)).reduce((a, r) => a + r.size, 0);
    $('#mDel').disabled = !p.length; $('#mSel').textContent = p.length ? `${p.length} selected · ${mb(size)}` : '';
  };
  $('#mList').addEventListener('change', (e) => { if (e.target.classList.contains('mPick')) upd(); });
  $('#mAll').onchange = () => { $$('.mPick:not(:disabled)').forEach(i => i.checked = $('#mAll').checked); upd(); };
  $('#mDel').onclick = async () => {
    const p = picks(); if (!p.length) return;
    if (!confirm(`Delete ${p.length} run${p.length > 1 ? 's' : ''}? This removes their brains, clips and stats for good. Exported files in Videos\\Game Learner are kept.`)) return;
    const r = await api.post('/api/runs/delete', { names: p }).catch(fail);
    if (r) toast(`Deleted ${r.deleted.length}.${r.skipped.length ? ` ${r.skipped.length} still training (stop them first).` : ''}`);
    refreshRuns(); route();
  };
  $$('.mBrains').forEach(b => b.onclick = () => b.closest('[data-run]').querySelector('.mBrainList').classList.toggle('hidden'));
  $$('.mBrainDel').forEach(b => b.onclick = async () => {
    const box = b.closest('[data-run]'), name = box.dataset.run;
    const sel = [...box.querySelectorAll('.mBrain:checked')].map(i => i.value);
    if (!sel.length) return toast('Tick the brains to delete first.');
    const left = box.querySelectorAll('.mBrain').length - sel.length;
    if (!confirm(`Delete ${sel.length} saved brain${sel.length > 1 ? 's' : ''}?${left ? '' : ' That leaves this run with none: you could not watch or stream it until it trains again.'}`)) return;
    await api.post(`/api/runs/${encodeURIComponent(name)}/models/delete`, { models: sel }).catch(fail);
    toast('Deleted.'); route();
  });
  $$('.mName').forEach(n => n.onclick = async () => {
    const name = n.closest('[data-run]').dataset.run;
    const label = prompt('Name for this run:', n.textContent); if (label == null) return;
    await api.post(`/api/runs/${encodeURIComponent(name)}/rename`, { label: label.trim() }).catch(fail);
    n.textContent = label.trim() || n.textContent; refreshRuns();
  });
};

/* ================================================================ WATCH */
pages.watch = async (runName) => {
  await refreshRuns();
  const runs = G.runs.filter(r => !r.human);
  if (!runs.length) { main.innerHTML = `<div class="page"><h1>Watch the AI</h1><div class="callout" style="margin-top:16px">Train a game first.</div></div>`; return; }
  runName = runName || (runs.find(r => isActive(r.state)) || runs.find(r => r.clips) || runs[0]).name;
  const [models, st0] = await Promise.all([api.get(`/api/runs/${runName}/models`).catch(() => []), api.get('/api/stream').catch(() => null)]);
  // what to play with: [value, label, how it plays]
  const steps = models.filter(m => m.startsWith('step_')).reverse();
  const choices = [];
  if (models.includes('latest') || models.includes('final')) choices.push(['smartest', 'Its best right now', 'The newest brain, playing to win. Keeps updating while it trains.']);
  if (models.includes('best')) choices.push(['best', 'Its best-scoring moment', 'The version that scored highest at a milestone, playing to win.']);
  if (models.includes('latest') || models.includes('final')) choices.push(['training', 'As it plays in training', 'The newest brain, including the random experimenting it does while learning.']);
  const back = steps.map(m => [m, `After ${human(+m.slice(5))} steps`, 'How it played back then, playing to win. Compare to see how far it has come.']);
  const all = choices.concat(back);
  const opt = ([v, l]) => `<option value="${v}">${esc(l)}</option>`;
  const platName = st0 ? (st0.platforms[st0.settings.platform]?.name || 'stream') : 'stream';
  main.innerHTML = `<div class="page">
    <div class="page-head"><div class="grow"><h1>Watch the AI play</h1><p>Watch it live, record clips, or put it on stream.</p></div>${runPicker(runs, runName, 'watch')}</div>
    ${all.length ? '' : '<div class="callout warn" style="margin-bottom:14px">No saved brain yet. One is saved as soon as training starts.</div>'}
    <div class="card" style="margin-bottom:16px"><div class="row wrap" style="align-items:flex-end">
      <label class="field" style="min-width:260px">Play with <select id="wModel">${choices.map(opt).join('')}${back.length ? `<optgroup label="Go back in time">${back.map(opt).join('')}</optgroup>` : ''}</select></label>
      <label class="field">Speed ${seg('speed', [[0.5, '½×'], [1, '1×'], [2, '2×'], [4, '4×']], 1)}</label>
      <span class="spacer"></span>
      <button class="btn primary big" id="wStart" ${all.length ? '' : 'disabled'}>▶ Watch</button>
      <button class="btn big hidden" id="wStop">■ Stop</button></div>
      <div class="tiny muted" id="wHow" style="margin-top:6px"></div></div>
    <div class="stage"><div class="screen" id="wScreen"><div class="empty">Press Watch to start.</div></div>
      <div class="stack"><div class="card"><h2>Now</h2><div class="keys" id="wNow"><span class="muted">–</span></div></div>
        <div class="card"><h2>AI is thinking</h2><div class="think" id="wThink"><span class="muted small">Its top choices and how sure it is.</span></div></div>
        <div class="card"><div class="row wrap"><button class="btn" id="wRec" disabled><i class="rec-dot"></i>Record a clip</button>${soundButton()}</div>
          <p class="tiny">Clips (with game audio) go to this run's Recordings page. Sound plays at 1× speed only.</p></div>
        <div class="card"><h2>Stream this</h2>
          <div class="small" id="wLiveState" style="margin:-4px 0 10px"></div>
          <button class="btn primary big" id="wGoLive" style="width:100%;background:var(--bad);border-color:var(--bad)">● Go live on ${esc(platName)}</button>
          <button class="btn big hidden" id="wEndLive" style="width:100%">■ End stream</button>
          <div class="tiny" style="margin-top:8px"><a href="#/live">Stream settings, overlay, take turns…</a></div></div></div></div></div>`;
  hookSoundButton();
  hookPicker('watch');
  const how = () => { const c = all.find(c => c[0] === $('#wModel').value); $('#wHow').textContent = c ? c[2] : ''; };
  if ($('#wModel')) { $('#wModel').onchange = () => { how(); if (live) start(); }; how(); }
  let live = false;
  const body = () => {
    const v = $('#wModel').value;
    return v === 'training' ? { model: 'latest', deterministic: false }
      : v === 'smartest' ? { model: 'smartest' } : { model: v, deterministic: 'mostly' };
  };
  const label = (m) => m === 'smartest' ? 'Its best right now' : m === 'best' ? 'Best-scoring moment' : m && m.startsWith('step_') ? `After ${human(+m.slice(5))} steps` : m === 'latest' ? 'As in training' : (m || '');
  const poll = async () => {
    const s = await api.get('/api/session').catch(() => null);
    if (!s || s.kind !== 'watch') return;
    if (s.error) { fail(s.error); stop(); return; }
    const i = s.info || {};
    $('#wNow').innerHTML = `${i.level ? `<span>Level</span><b>${esc(i.level)}</b>` : ''}<span>Attempt</span><b>${i.attempt ?? '–'}</b><span>Score</span><b class="mono">${fmt(i.score)}</b>
      ${i.screens != null ? `<span>New screens</span><b>${i.screens}</b>` : ''}<span>Pressing</span><b>${esc(i.action || i.status || '–')}</b><span>Playing with</span><b>${esc(label(i.model))}</b>`;
    if (i.probs) $('#wThink').innerHTML = i.probs.map(([n, p]) => `<div class="r"><span>${esc(n)}</span><div class="bar"><i style="width:${(p * 100).toFixed(1)}%"></i></div><span class="mono tiny">${Math.round(p * 100)}%</span></div>`).join('');
    $('#wRec').classList.toggle('recording', s.recording);
    $('#wRec').innerHTML = s.recording ? `<i class="rec-dot"></i>Stop recording (${s.recorded_seconds}s)` : '<i class="rec-dot"></i>Record a clip';
  };
  const stop = async () => {
    const r = await api.post('/api/session/stop').catch(() => ({}));
    if (r.saved) toast(`Clip saved. <a href="#/recordings/${r.run}">Open recordings</a>`);
    live = false; sound.stop(); $('#wScreen').innerHTML = '<div class="empty">Stopped.</div>';
    $('#wStart').classList.remove('hidden'); $('#wStop').classList.add('hidden'); $('#wRec').disabled = true;
  };
  const start = async () => {
    try {
      await api.post('/api/session/watch', { run: runName, ...body(), speed: +segVal(main, 'speed') });
      if (!live) { $('#wScreen').innerHTML = '<img id="wImg" alt="">'; stream($('#wImg'), '/api/session/stream.mjpg?' + Date.now()); sound.start(); }
      live = true;
      $('#wStart').classList.add('hidden'); $('#wStop').classList.remove('hidden'); $('#wRec').disabled = false;
    } catch (e) { fail(e); }
  };
  $('#wStart').onclick = start;
  $('#wStop').onclick = stop;
  $('[data-seg="speed"]').addEventListener('change', () => live && api.post('/api/session/control', { speed: +segVal(main, 'speed') }));
  $('#wRec').onclick = async () => {
    const s = await api.get('/api/session');
    const r = await api.post('/api/session/control', { record: !s.recording }).catch(fail);
    if (r && r.saved) toast(`Clip saved. <a href="#/recordings/${r.run}">Open recordings</a>`);
  };

  // ---- streaming, right here: uses the saved stream settings (Go live page) and follows this screen
  const streamState = async () => {
    const t = await api.get('/api/stream').catch(() => null); if (!t) return;
    G.stream = t;
    const onAir = t.live && t.to_server;
    $('#liveDot').classList.toggle('hidden', !onAir);
    $('#wGoLive').classList.toggle('hidden', onAir); $('#wEndLive').classList.toggle('hidden', !onAir);
    const ready = t.settings.has_key || t.settings.platform === 'custom';
    $('#wGoLive').textContent = ready ? `● Go live on ${t.platforms[t.settings.platform]?.name || 'stream'}` : 'Set up streaming…';
    $('#wLiveState').innerHTML = onAir ? (t.source === 'session' ? `<span class="badge red"><i class="pulse"></i>LIVE · ${duration(t.seconds)}</span> Viewers see this screen. Change what it plays with and the stream follows.`
        : `<span class="badge red"><i class="pulse"></i>LIVE</span> You're streaming the AI learning. <a href="#" id="wSwitch">Show this screen instead</a>`)
      : t.error ? `<span style="color:var(--bad)">${esc(t.error)}</span>` : 'Puts what you see here on stream, with the stats overlay and game sound.';
    $('#wSwitch') && ($('#wSwitch').onclick = async (e) => { e.preventDefault(); if (!live) await start(); await api.post('/api/stream/source', { source: 'session' }).catch(fail); streamState(); });
  };
  $('#wGoLive').onclick = async () => {
    const t = await api.get('/api/stream').catch(() => null);
    if (t && !(t.settings.has_key || t.settings.platform === 'custom')) return go('live');
    if (!live) await start();
    if (!live) return;
    try {
      await api.post('/api/stream/start', { mode: 'server', source: 'session' });
      toast('Connecting… your stream usually appears within 10–30 seconds.', '', 8000);
    } catch (e) { fail(e); }
    streamState();
  };
  $('#wEndLive').onclick = async () => { await api.post('/api/stream/stop').catch(fail); toast('Stream ended.'); streamState(); };
  every(500, () => live && poll());
  every(2000, streamState); streamState();
  G.cleanup.push(() => { sound.stop(); if (live && !keepSession()) api.post('/api/session/stop'); });
};

/* ================================================================ PLAY */
const KEYMAP = { ArrowUp: 'UP', ArrowDown: 'DOWN', ArrowLeft: 'LEFT', ArrowRight: 'RIGHT', KeyX: 'A', KeyZ: 'B', KeyS: 'X', KeyA: 'Y',
  KeyQ: 'L', KeyW: 'R', Enter: 'START', Backspace: 'SELECT', ShiftRight: 'SELECT', KeyC: 'C' };
const PADMAP = { 0: 'B', 1: 'A', 2: 'Y', 3: 'X', 4: 'L', 5: 'R', 8: 'SELECT', 9: 'START', 12: 'UP', 13: 'DOWN', 14: 'LEFT', 15: 'RIGHT' };

pages.play = async (gameArg) => {
  const gl = await api.get('/api/games');
  if (!gl.length) { main.innerHTML = `<div class="page"><h1>Play it yourself</h1><div class="callout" style="margin-top:16px">Add a game first.</div></div>`; return; }
  const sel = gl.find(g => g.game === gameArg) || gl[0];
  main.innerHTML = `<div class="page">
    <div class="page-head"><div class="grow"><h1>Play it yourself</h1><p>Get past menus, save a starting point for the AI, or record your own run.</p></div></div>
    <div class="card" style="margin-bottom:16px"><div class="row wrap">
      <label class="field">Game <select id="pGame">${gl.map(g => `<option value="${esc(g.game)}" ${g === sel ? 'selected' : ''}>${esc(g.title)} (${esc(sysOf(g.game))})</option>`).join('')}</select></label>
      <label class="field">Start from <select id="pState"></select></label>
      <span class="spacer"></span><button class="btn primary big" id="pStart">▶ Start</button><button class="btn big hidden" id="pStop">■ Stop</button></div></div>
    <div class="stage"><div class="screen" id="pScreen" tabindex="0"><div class="empty">Press Start, then click the game to use the keyboard.<br>Gamepads work too.</div></div>
      <div class="stack">
        <div class="card"><h2>Teach the AI</h2><p class="small muted" style="margin-top:-6px">While this is on, the AI's view and your buttons are saved so a new training run can start by copying you.</p>
          <div class="row"><button class="btn" id="pDemo" disabled><i class="rec-dot"></i>Record for the AI</button><span class="small muted" id="pDemoInfo"></span></div>
          <div class="tiny" style="margin-top:6px"><a href="#" id="pDemoDel">Delete my recordings for this game</a></div></div>
        <div class="card"><h2>Save a starting point</h2><p class="small muted" style="margin-top:-6px">The AI will begin every attempt from this exact moment.</p>
          <div class="row"><input type="text" id="pName" value="start" style="flex:1"><button class="btn primary" id="pSave" disabled>Save here</button></div></div>
        <div class="card"><div class="row wrap"><button class="btn" id="pRec" disabled><i class="rec-dot"></i>Record</button>
          <button class="btn" id="pReset" disabled>↺ Restart</button><button class="btn" id="pThumb" disabled title="Use the current screen as this game's picture in the library">Set as cover</button>
          ${soundButton()}<a class="btn" href="#/live">Go live…</a></div>
          <div class="row" style="margin-top:10px"><span class="small muted">Speed</span>${seg('pspeed', [[0.5, '½×'], [1, '1×'], [2, '2×']], 1)}</div></div>
        <div class="card"><h2>Controls</h2><div class="keys">
          <span><kbd>↑</kbd><kbd>↓</kbd><kbd>←</kbd><kbd>→</kbd></span><span>D-pad</span>
          <span><kbd>X</kbd> <kbd>Z</kbd></span><span>A · B</span><span><kbd>S</kbd> <kbd>A</kbd></span><span>X · Y</span>
          <span><kbd>Q</kbd> <kbd>W</kbd></span><span>L · R</span><span><kbd>Enter</kbd></span><span>Start</span><span><kbd>Backspace</kbd></span><span>Select</span></div>
          <div class="tiny" style="margin-top:8px">Holding:</div><div class="pad-held" id="pHeld"></div><div class="tiny" id="pPad"></div></div>
      </div></div></div>`;
  const fillStates = () => {
    const g = gl.find(x => x.game === $('#pGame').value);
    $('#pState').innerHTML = [['', g.builtin_states.length ? 'Game default' : 'Power-on']]
      .concat(g.user_states.map(s => [s, s + ' (yours)'])).concat(g.builtin_states.map(s => [s, s]))
      .map(([v, l]) => `<option value="${esc(v)}">${esc(l)}</option>`).join('');
  };
  $('#pGame').onchange = fillStates; fillStates();
  let live = false; const held = new Set(); let padHeld = new Set(); let lastSent = '';
  const send = () => {
    const all = [...new Set([...held, ...padHeld])].sort(); const key = all.join(',');
    $('#pHeld').innerHTML = all.map(b => `<span class="badge blue">${b}</span>`).join('');
    if (key === lastSent || !live) return; lastSent = key;
    api.post('/api/session/input', { held: all }).catch(() => {});
  };
  const typing = () => ['INPUT', 'SELECT', 'TEXTAREA'].includes(document.activeElement?.tagName);
  const kd = (e) => { if (!live || typing() || !KEYMAP[e.code]) return; e.preventDefault(); held.add(KEYMAP[e.code]); send(); };
  const ku = (e) => { if (!KEYMAP[e.code]) return; held.delete(KEYMAP[e.code]); send(); };
  window.addEventListener('keydown', kd); window.addEventListener('keyup', ku);
  let raf;
  const padLoop = () => {
    const pads = navigator.getGamepads ? [...navigator.getGamepads()].filter(Boolean) : [];
    const now = new Set();
    if (pads[0]) {
      const p = pads[0];
      p.buttons.forEach((b, i) => { if (b.pressed && PADMAP[i]) now.add(PADMAP[i]); });
      if (p.axes[0] < -0.5) now.add('LEFT'); if (p.axes[0] > 0.5) now.add('RIGHT');
      if (p.axes[1] < -0.5) now.add('UP'); if (p.axes[1] > 0.5) now.add('DOWN');
      $('#pPad').textContent = 'Gamepad: ' + p.id.slice(0, 40);
    }
    if ([...now].join() !== [...padHeld].join()) { padHeld = now; send(); }
    raf = requestAnimationFrame(padLoop);
  };
  padLoop();
  G.cleanup.push(() => { window.removeEventListener('keydown', kd); window.removeEventListener('keyup', ku); cancelAnimationFrame(raf); sound.stop();
    if (live && !keepSession()) api.post('/api/session/stop'); });
  const setLive = (on) => {
    live = on; ['pSave', 'pRec', 'pReset', 'pThumb', 'pDemo'].forEach(id => $('#' + id).disabled = !on);
    $('#pStart').classList.toggle('hidden', on); $('#pStop').classList.toggle('hidden', !on);
  };
  $('#pStart').onclick = async () => {
    try {
      await api.post('/api/session/play', { game: $('#pGame').value, state: $('#pState').value || null });
      $('#pScreen').innerHTML = '<img id="pImg" alt="">'; stream($('#pImg'), '/api/session/stream.mjpg?' + Date.now());
      sound.start(); setLive(true); $('#pScreen').focus();
    } catch (e) { fail(e); }
  };
  $('#pStop').onclick = async () => {
    const r = await api.post('/api/session/stop').catch(() => ({}));
    if (r.saved) toast(`Recording saved. <a href="#/recordings/${r.run}">Open recordings</a>`);
    setLive(false); sound.stop(); $('#pScreen').innerHTML = '<div class="empty">Stopped.</div>';
  };
  $('#pScreen').onclick = () => $('#pScreen').focus();
  $('#pSave').onclick = async () => {
    const name = ($('#pName').value.trim() || 'start').replace(/[^\w.-]+/g, '_');
    await api.post('/api/session/control', { save_state: name });
    toast(`Saved starting point <b>${esc(name)}</b>. <a href="#/train/${encodeURIComponent($('#pGame').value)}">Train from here</a>`, '', 8000);
    $('#pScreen').focus();
  };
  $('#pRec').onclick = async () => {
    const s = await api.get('/api/session');
    const r = await api.post('/api/session/control', { record: !s.recording });
    $('#pRec').classList.toggle('recording', !s.recording);
    $('#pRec').innerHTML = !s.recording ? '<i class="rec-dot"></i>Stop recording' : '<i class="rec-dot"></i>Record';
    if (r.saved) toast(`Recording saved. <a href="#/recordings/${r.run}">Open recordings</a>`);
    $('#pScreen').focus();
  };
  $('#pReset').onclick = () => { api.post('/api/session/control', { reset: true }); $('#pScreen').focus(); };
  $('#pThumb').onclick = async () => { await api.post('/api/session/control', { thumbnail: true }); toast('Cover image updated.'); $('#pScreen').focus(); };
  hookSoundButton();
  $('[data-seg="pspeed"]').addEventListener('change', () => live && api.post('/api/session/control', { speed: +segVal(main, 'pspeed') }));
  const showDemo = (s) => {
    const on = !!(s && s.demo);
    $('#pDemo').classList.toggle('recording', on);
    $('#pDemo').innerHTML = on ? '<i class="rec-dot"></i>Stop recording for the AI' : '<i class="rec-dot"></i>Record for the AI';
    $('#pDemoInfo').textContent = s && s.kind === 'play' ? `${duration(s.demo_total_seconds || 0)} recorded for this game` : '';
  };
  $('#pDemo').onclick = async () => {
    const s = await api.get('/api/session');
    const r = await api.post('/api/session/control', { demo: !s.demo }).catch(fail);
    showDemo(r); $('#pScreen').focus();
    if (r && r.demo) toast('Recording for the AI. Play the way you want it to play: it copies your habits, good and bad.');
  };
  $('#pDemoDel').onclick = async (e) => {
    e.preventDefault();
    if (!confirm('Delete all your recordings for this game? Runs that already learned from them keep what they learned.')) return;
    await api.del(`/api/games/${encodeURIComponent($('#pGame').value)}/demos`).catch(fail);
    toast('Recordings deleted.');
  };
  every(1000, async () => {
    if (!live) return;
    const s = await api.get('/api/session').catch(() => null);
    if (s && s.error) { fail(s.error); setLive(false); }
    if (s) showDemo(s);
  });
};

/* ================================================================ GO LIVE */
// Leaving Watch / Play keeps the game running if it's on stream, or if you're heading to Go live to stream it.
const keepSession = () => location.hash.startsWith('#/live') || !!(G.stream && G.stream.live && G.stream.source === 'session');

const KEY_HELP = {
  youtube: 'YouTube Studio → Create → Go live → Stream. Copy the <b>Stream key</b>. (First time? YouTube can take up to 24 h to enable live streaming.)',
  twitch: 'Twitch Creator Dashboard → Settings → Stream. Copy the <b>Primary Stream key</b>.',
  kick: 'Kick Dashboard → Settings → Stream URL &amp; Key. Paste <b>both</b> the Stream URL and the Stream key.',
  facebook: 'Facebook Live Producer → choose "Streaming software". Copy the <b>Stream key</b>.',
  custom: 'Any RTMP / RTMPS server (Restream, your own server…). Put the full address in Server URL; the key is optional.',
};

pages.live = async () => {
  const st = await api.get('/api/stream'); G.stream = st;
  const S = st.settings;
  const platName = (k) => st.platforms[k]?.name || 'stream';
  // what's on stream: "training" (AI learning), "watch" (one AI / you on the Play screen), "turns" (rotation)
  let mode = st.rotation?.running ? 'turns'
    : st.live ? (st.source === 'training' ? 'training' : 'watch')
    : ['watch', 'play'].includes(st.session) ? 'watch' : st.active_training ? 'training' : 'watch';
  const runs = st.rotatable || [];
  const runOpts = (sel) => runs.map(r => `<option value="${esc(r.name)}" ${r.name === sel ? 'selected' : ''}>${esc(r.label)}</option>`).join('');
  main.innerHTML = `<div class="page">
    <div class="page-head"><div class="grow"><h1>Go live</h1>
      <p>Stream to YouTube, Twitch and others. The preview below is only on this PC until you press Go live.</p></div>
      <span id="liveState"></span></div>
    <div class="grid" style="grid-template-columns:minmax(0,1.35fr) minmax(0,1fr);align-items:start">
      <div class="stack">
        <div class="card"><div class="chart-head"><h2>What viewers will see</h2><div class="legend" id="liveStats"></div></div>
          <div class="screen" id="lvScreen" style="aspect-ratio:16/9"><div class="empty">Choose what to show on the right.</div></div>
          <div class="small" id="lvStatus" style="margin-top:10px"></div></div>
        <details class="card"><summary><b>Using OBS instead?</b></summary>
          <p class="small muted">Add a <b>Browser Source</b> in OBS with this address (1280 × 720), then press <b>Send to OBS</b>. It keeps running after you leave this page. Game audio isn't included this way; capture the app's sound with OBS's desktop audio.</p>
          <div class="row"><input type="text" readonly value="http://127.0.0.1:8765/broadcast" style="flex:1" id="obsUrl"><button class="btn" id="copyObs">Copy</button><button class="btn" id="lvObs">Send to OBS</button></div></details>
        <details class="card"><summary class="small muted">Stream log (for troubleshooting)</summary><pre class="log" id="lvLog"></pre></details>
      </div>
      <div class="card"><div class="stack">
        <h2>1 · What to show</h2>
        <div class="stack" id="lvModes">
          <div class="choice" data-mode="watch"><b>An AI playing (or you)</b><span>Real time, with game sound.</span>
            <div class="mode-body"><div class="row"><select id="lvRun" style="flex:1">${runOpts(st.rotation?.now)}</select><button class="btn primary" id="lvShow">Show</button></div>
              <div class="tiny" id="lvWatchNote"></div></div></div>
          <div class="choice" data-mode="training"><b>The AI learning right now</b><span>Sped up, with the learning curve. No game sound (it plays faster than real time).</span>
            <div class="mode-body tiny" id="lvTrainNote"></div></div>
          <div class="choice" data-mode="turns"><b>Take turns</b><span>Several AIs, each plays for a few minutes, then the next. The stream never drops.</span>
            <div class="mode-body"><div class="stack" id="rotList" style="max-height:150px;overflow:auto">${runs.map(r =>
              `<label class="check"><input type="checkbox" value="${esc(r.name)}" ${(st.rotation?.runs || []).includes(r.name) ? 'checked' : ''}><div>${esc(r.label)}</div></label>`).join('') || '<div class="small muted">No trained AIs yet.</div>'}</div>
              <div class="row wrap" style="margin-top:8px"><label class="field">Each plays <select id="rotMin">${[3, 5, 10, 15, 30, 60].map(m =>
                `<option value="${m}" ${m === (st.rotation?.minutes || 10) ? 'selected' : ''}>${m} min</option>`).join('')}</select></label>
                <span class="spacer"></span><button class="btn hidden" id="rotSkip">Next ⏭</button><button class="btn primary" id="rotStart">Start</button></div>
              <div class="tiny" id="rotState"></div></div></div>
        </div>
        <h2 style="margin-top:8px">2 · Where</h2>
        <div id="whereShort" class="row ${S.has_key ? '' : 'hidden'}"><span><b>${esc(platName(S.platform))}</b> · stream key saved ✓</span><span class="spacer"></span><a href="#" id="whereEdit">Change</a></div>
        <div id="whereFull" class="stack ${S.has_key ? 'hidden' : ''}">
          ${seg('platform', Object.entries(st.platforms).map(([k, v]) => [k, v.name]), S.platform)}
          <div class="small muted" id="keyHelp"></div>
          <label class="field">Stream key<input type="password" id="lvKey" placeholder="${S.has_key ? 'Saved (' + esc(S.key) + '). Paste a new one to replace it.' : 'Paste your stream key'}" autocomplete="off"></label>
          <details><summary class="tiny">Server address (only change for Kick or a custom server)</summary><label class="field"><input type="text" id="lvUrl" value="${esc(S.url)}"></label></details>
          <div class="tiny">The key is saved on this PC only and never shown in full.${S.has_key ? ' <a href="#" id="forgetKey">Forget saved key</a>' : ''}</div></div>
        <details><summary><b>3 · Look</b> <span class="tiny muted">(changes show up right away)</span></summary><div class="stack" style="margin-top:8px">
          <label class="field">Title on stream<input type="text" id="lvTitle" value="${esc(S.title)}" placeholder="Defaults to the game's name"></label>
          <label class="field">Subtitle<input type="text" id="lvSub" value="${esc(S.subtitle)}" placeholder="An AI teaching itself to play"></label>
          <div class="row wrap small">
            <label class="check"><input type="checkbox" id="oPanel" ${S.panel ? 'checked' : ''}><div>Stats panel</div></label>
            <label class="check"><input type="checkbox" id="oChart" ${S.chart ? 'checked' : ''}><div>Learning curve</div></label>
            <label class="check"><input type="checkbox" id="oThink" ${S.thinking ? 'checked' : ''}><div>"AI is thinking"</div></label>
            <label class="check"><input type="checkbox" id="oBadge" ${S.badge ? 'checked' : ''}><div>LIVE badge</div></label></div>
          <div class="row wrap"><label class="field">Quality ${seg('quality', [['480p', '480p'], ['720p', '720p'], ['1080p', '1080p']], S.quality)}</label>
            <label class="field">Frame rate ${seg('fps', [[30, '30'], [60, '60']], S.fps)}</label></div>
          <div class="tiny">Quality and frame rate apply the next time you go live.</div></div></details>
        <div id="lvErr"></div>
        <button class="btn primary big" id="lvGo" style="width:100%;background:var(--bad);border-color:var(--bad)">● Go live</button>
        <button class="btn big hidden" id="lvStop" style="width:100%">■ End stream</button>
      </div></div></div></div>`;

  // ---------- small helpers
  const plat = () => segVal(main, 'platform') || S.platform;
  const showHelp = () => { $('#keyHelp').innerHTML = KEY_HELP[plat()] || ''; };
  showHelp();
  $('[data-seg="platform"]').addEventListener('change', () => { $('#lvUrl').value = st.platforms[plat()].url; showHelp(); render(); });
  $('#whereEdit').onclick = (e) => { e.preventDefault(); $('#whereShort').classList.add('hidden'); $('#whereFull').classList.remove('hidden'); };
  $('#copyObs').onclick = () => { navigator.clipboard?.writeText($('#obsUrl').value); toast('Copied.'); };
  $('#forgetKey') && ($('#forgetKey').onclick = async (e) => { e.preventDefault(); await api.post('/api/stream/forget_key'); toast('Stream key forgotten.'); route(); });
  const look = () => ({ title: $('#lvTitle').value, subtitle: $('#lvSub').value, panel: $('#oPanel').checked,
    chart: $('#oChart').checked, thinking: $('#oThink').checked, badge: $('#oBadge').checked });
  ['lvTitle', 'lvSub', 'oPanel', 'oChart', 'oThink', 'oBadge'].forEach(id => $('#' + id).addEventListener('change', () => api.post('/api/stream/look', look()).catch(() => {})));
  const source = () => mode === 'training' ? 'training' : 'session';
  const body = (m) => ({ mode: m, source: source(), platform: plat(), url: $('#lvUrl').value.trim(), key: $('#lvKey').value.trim(),
    quality: segVal(main, 'quality'), fps: +segVal(main, 'fps'), ...look() });
  let s = st, showing = false, busy = false, obs = false, ended = false;
  const ready = () => mode === 'training' ? !!s.active_training : ['watch', 'play'].includes(s.session);
  const showPreview = () => { if (showing) return; showing = true; $('#lvScreen').innerHTML = '<img id="lvImg" alt="">'; stream($('#lvImg'), '/api/stream/preview.mjpg?' + Date.now()); };
  const blank = (text) => { showing = false; $('#lvScreen').innerHTML = `<div class="empty">${text}</div>`; };

  // ---------- keep the stream/preview pointed at the chosen thing
  const sync = async () => {
    if (busy || ended) return;  // after End stream, wait until you choose something again
    if (!ready()) { if (!s.live) blank(mode === 'training' ? 'Nothing is training right now.' : 'Pick an AI above and press <b>Show</b>.'); return; }
    busy = true;
    try {
      if (!s.live) await api.post('/api/stream/start', body('obs'));        // a local preview
      else if (s.source !== source()) await api.post('/api/stream/source', { source: source() });  // live: switch, no reconnect
      showing = false; showPreview();
    } catch (e) { fail(e); } finally { busy = false; }
  };
  const setMode = async (m) => { mode = m; ended = false; render(); await sync(); await poll(); };
  $('#lvModes').addEventListener('click', (e) => {
    const c = e.target.closest('.choice'); if (!c || e.target.closest('button, select, input, label, a')) return;
    if (c.dataset.mode !== mode) setMode(c.dataset.mode);
  });
  $('#lvShow').onclick = async () => {
    if (!$('#lvRun').value) return;
    try { await api.post('/api/session/watch', { run: $('#lvRun').value, model: 'smartest' }); mode = 'watch'; ended = false; s = await api.get('/api/stream'); render(); await sync(); }
    catch (e) { fail(e); }
  };
  $('#rotStart').onclick = async () => {
    try { await api.post('/api/stream/rotation', { runs: $$('#rotList input:checked').map(i => i.value), minutes: +$('#rotMin').value }); mode = 'turns'; ended = false; toast('Taking turns. The first game is loading.'); setTimeout(async () => { await poll(); await sync(); }, 2500); }
    catch (e) { fail(e); }
  };
  $('#rotSkip').onclick = async () => { await api.post('/api/stream/rotation', { skip: true }); setTimeout(poll, 2000); };
  $('#lvObs').onclick = async () => { if (!ready()) return toast('Choose what to show first.'); obs = true; ended = false; await api.post('/api/stream/start', body('obs')).catch(fail); showPreview(); toast('Sending to OBS. It keeps running after you leave this page; press End stream to stop.'); poll(); };
  $('#lvGo').onclick = async () => {
    if (!ready()) return toast(mode === 'training' ? 'Nothing is training right now.' : 'Pick an AI and press Show first.');
    busy = true; ended = false;
    try {
      await api.post('/api/stream/start', body('server')); $('#lvKey').value = '';
      showing = false; showPreview();
      toast('Connecting… your stream usually appears on ' + platName(plat()) + ' within 10–30 seconds.', '', 8000);
    } catch (e) { fail(e); } finally { busy = false; }
    poll();
  };
  $('#lvStop').onclick = async () => {
    ended = true; $('#lvStop').disabled = true; $('#lvStop').textContent = 'Ending…';
    try {
      await api.post('/api/stream/stop');
      if ((s.rotation || {}).running) await api.post('/api/stream/rotation', { stop: true });
    } catch (e) { fail(e); }
    obs = false; $('#lvStop').disabled = false; $('#lvStop').textContent = '■ End stream';
    blank('Stream ended. Choose something above to see the preview again.'); toast('Stream ended.'); poll();
  };

  // ---------- draw the current state
  const render = () => {
    const onAir = s.live && s.to_server;
    $$('#lvModes .choice').forEach(c => c.classList.toggle('on', c.dataset.mode === mode));
    const rot = s.rotation || {};
    const lbl = (n) => runs.find(r => r.name === n)?.label || n || '';
    $('#lvWatchNote').innerHTML = s.session === 'play' ? 'You are playing on the <a href="#/play">Play</a> screen; that\'s what will be shown.'
      : s.session === 'watch' && !rot.running ? 'Showing the AI from the Watch screen. Pick another and press Show to switch, even while live.'
      : runs.length ? 'Or <a href="#/play">play yourself</a> and come back here.' : 'Train an AI first, or <a href="#/play">play yourself</a>.';
    $('#lvTrainNote').innerHTML = s.active_training ? `Training: <b>${esc(s.active_training)}</b>` : 'Nothing is training right now. <a href="#/train">Start training</a>.';
    $('#rotStart').textContent = rot.running ? 'Restart' : 'Start';
    $('#rotSkip').classList.toggle('hidden', !rot.running);
    $('#rotState').innerHTML = rot.running ? `Now: <b>${esc(lbl(rot.now))}</b> · next: ${esc(lbl(rot.next))} in ${duration(rot.next_in)}${rot.error ? ` · <span style="color:var(--bad)">${esc(rot.error)}</span>` : ''}` : '';
    $('#liveState').innerHTML = onAir ? `<span class="badge red"><i class="pulse"></i>LIVE · ${duration(s.seconds)}</span>`
      : s.live ? `<span class="badge">${obs ? 'Sending to OBS' : 'Preview'} · not live</span>` : '';
    $('#lvGo').classList.toggle('hidden', onAir);
    $('#lvGo').textContent = '● Go live on ' + platName(plat());
    $('#lvGo').disabled = busy;
    $('#lvStop').classList.toggle('hidden', !(onAir || obs || (s.rotation || {}).running));
    $('#lvStatus').innerHTML = onAir ? `<b style="color:var(--bad)">You're live on ${esc(platName(s.platform || plat()))}.</b> Viewers see the picture above. Switching what to show keeps the stream going.`
      : !ready() ? '' : `<span class="muted">Preview only. Nothing is being sent yet.</span>`;
    $('#liveStats').innerHTML = s.live ? `<span>${s.quality} · ${s.frames.toLocaleString()} frames</span>` : '';
    $('#lvErr').innerHTML = s.error ? `<div class="callout bad">${esc(s.error)}</div>` : '';
    $('#lvLog').textContent = (s.log || []).join('\n') || 'Nothing yet.';
  };
  const poll = async () => {
    const n = await api.get('/api/stream').catch(() => null); if (!n) return;
    s = n; G.stream = n;
    $('#liveDot').classList.toggle('hidden', !(n.live && n.to_server));  // only when actually on air
    if (n.rotation?.running && mode !== 'turns') mode = 'turns';
    render();
    if (n.live) showPreview();
    if (!busy && !ended && (!n.live || n.source !== source())) sync();
  };
  // leaving: a preview that isn't on air, going to OBS or taking turns is stopped (and so is a game started only for it)
  G.cleanup.push(() => {
    const c = G.stream || {};
    if (c.live && !c.to_server && !obs && !(c.rotation && c.rotation.running)) {
      api.post('/api/stream/stop');
      if (c.source === 'session' && !location.hash.match(/^#\/(watch|play)/)) api.post('/api/session/stop');
    }
  });
  render(); await sync(); await poll();
  every(2000, poll);
};

/* ================================================================ UPDATES */
async function checkUpdates(force = false) {
  try {
    const u = await api.get('/api/update' + (force ? '?force=1' : ''));
    G.update = u;
    $('#updNav').classList.toggle('hidden', !u.available);
    return u;
  } catch (e) { return { error: e.message }; }
}
function updateCard(u) {
  const short = (s) => s ? s.slice(0, 7) : '';
  const when = (d) => d ? new Date(d).toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' }) : '';
  if (!u) return '<span class="muted small">Checking…</span>';
  if (u.error) return `<div class="callout warn">${esc(u.error)}</div>`;
  const cur = u.current ? `${short(u.current)} · ${when(u.current_date)}` : 'Installed from a download (version unknown)';
  return `<div class="keys small"><span class="muted">Installed</span><span>${esc(cur)}</span>
      <span class="muted">Newest on GitHub</span><span>${esc(short(u.latest))} · ${esc(when(u.latest_date))} · ${esc(u.latest_message || '')}</span></div>
    ${u.available ? `<div class="callout" style="margin-top:10px"><b>An update is available${u.behind ? ` (${u.behind} change${u.behind > 1 ? 's' : ''})` : ''}.</b>
      ${u.changes?.length ? `<ul style="margin:6px 0 0;padding-left:18px">${u.changes.map(c => `<li>${esc(c)}</li>`).join('')}</ul>` : ''}</div>`
      : '<div class="small" style="margin-top:10px;color:var(--good)">✔ You have the latest version.</div>'}`;
}
async function runUpdate() {
  const box = modal({ title: 'Updating Game Learner', body: `<p class="muted small">Your games, training runs, recordings and settings are kept.
    Training that's running right now keeps going.</p><pre class="log" id="updLog">Starting…</pre>` });
  try {
    let j = await api.post('/api/update');
    while (j.state === 'working') {
      await new Promise(r => setTimeout(r, 700)); j = await api.get(`/api/jobs/${j.id}`);
      $('#updLog') && ($('#updLog').textContent = (j.log || []).join('\n'));
    }
    if (j.state === 'error') throw new Error(j.error);
    $('#updLog').textContent = (j.log || []).join('\n') + '\nWaiting for the app to come back…';
    await new Promise(r => setTimeout(r, 2500));
    for (let i = 0; i < 60; i++) {
      try { await api.get('/api/system'); location.reload(); return; } catch { await new Promise(r => setTimeout(r, 1000)); }
    }
    throw new Error("The app didn't come back after updating. Close the window and open Game Learner again.");
  } catch (e) { box.close(); fail(e); }
}

/* ================================================================ SETTINGS */
pages.settings = async () => {
  const sys = await api.get('/api/system'); const s = sys.settings;
  main.innerHTML = `<div class="page" style="max-width:860px">
    <div class="page-head"><div class="grow"><h1>Settings</h1></div></div>
    <div class="card"><div class="form-sec"><div class="lbl"><b>Exports folder</b><p>Where exported videos, charts and data are copied.</p></div>
      <div class="stack"><div class="row"><input type="text" id="sDir" value="${esc(s.exports_dir)}" style="flex:1">
        <button class="btn" id="sOpen">Open</button></div>
        <label class="check"><input type="checkbox" id="sCopy" ${s.copy_exports ? 'checked' : ''}><div><b>Copy every export there automatically</b>
          <span>Exports are always available to download in the app too.</span></div></label></div></div>
      <div class="form-sec"><div class="lbl"><b>Updates</b><p>From github.com/kefirman9000/game-learner</p></div>
        <div class="stack"><div id="updBox">${updateCard(G.update)}</div>
          <div class="row"><button class="btn" id="updCheck">Check for updates</button>
          <button class="btn primary" id="updGo">Update now</button></div></div></div>
      <div class="form-sec"><div class="lbl"><b>Appearance</b></div>${seg('theme', [['system', 'Match Windows'], ['light', 'Light'], ['dark', 'Dark']], s.theme)}</div>
      <div class="form-sec"><div class="lbl"><b>This PC</b></div><div class="keys small">
        <span class="muted">Processor cores</span><span>${sys.cpus}</span>
        <span class="muted">Graphics card</span><span>${sys.gpu ? esc(sys.gpu) + ' ✔ used for training' : 'No NVIDIA GPU found: training uses the CPU'}</span>
        <span class="muted">Engine</span><span>${sys.wsl ? 'Linux engine (WSL) on Windows' : 'Native'} · Python ${esc(sys.python)} · v${esc(sys.version)}</span>
        <span class="muted">Status</span><span>${sys.missing?.length ? `<span class="badge red">Missing: ${esc(sys.missing.join(', '))}</span> Run the installer again.` : '<span class="badge green">Everything installed</span>'}</span></div></div>
      <div class="row" style="padding-top:16px"><span class="spacer"></span><button class="btn primary" id="sSave">Save settings</button></div></div></div>`;
  $('#sOpen').onclick = () => api.post('/api/open', { path: $('#sDir').value }).catch(fail);
  const drawUpd = (u) => { $('#updBox').innerHTML = updateCard(u); $('#updGo').classList.toggle('hidden', !(u && (u.available || !u.current) && !u.error)); };
  drawUpd(G.update); checkUpdates(true).then(drawUpd);
  $('#updCheck').onclick = async () => { $('#updBox').innerHTML = updateCard(null); drawUpd(await checkUpdates(true)); };
  $('#updGo').onclick = runUpdate;
  $('[data-seg="theme"]').addEventListener('change', () => applyTheme(segVal(main, 'theme')));
  $('#sSave').onclick = async () => {
    await api.post('/api/settings', { exports_dir: $('#sDir').value, copy_exports: $('#sCopy').checked, theme: segVal(main, 'theme') }).catch(fail);
    toast('Settings saved.');
  };
};

/* ---------------------------------------------------------------- theme & boot */
function applyTheme(t) {
  const dark = t === 'dark' || (t === 'system' && matchMedia('(prefers-color-scheme: dark)').matches);
  document.documentElement.dataset.theme = dark ? 'dark' : 'light';
  localStorage && (() => { try { localStorage.setItem('gl-theme', t); } catch { } })();
}
(async () => {
  let t = 'system'; try { t = localStorage.getItem('gl-theme') || 'system'; } catch { }
  applyTheme(t);
  matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => applyTheme((() => { try { return localStorage.getItem('gl-theme') || 'system'; } catch { return 'system'; } })()));
  api.get('/api/system').then(s => { G.system = s; applyTheme(s.settings.theme); if (s.missing?.length) toast(`Some parts are missing (${esc(s.missing.join(', '))}). Run the installer again.`, 'bad', 0); }).catch(() => {});
  await refreshRuns();
  route();
  checkUpdates().then(u => { if (u && u.available && !u.error) toast(`A new version of Game Learner is available. <a href="#/settings">Update</a>`, '', 10000); });
})();
