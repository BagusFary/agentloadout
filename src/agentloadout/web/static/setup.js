// First-run wizard: 1. Kode, 2. Buat PIN, 3. Token (optional), 4. Selesai (SPEC rework-install v1.1).
// The terminal code, the PIN and the token live only in the input fields and in the one request that sends
// them: never in the address, browser storage, the console or the page text. The page token and the setup session
// are kept in memory only (a reload starts again at step 1).
"use strict";

const H = { "Content-Type": "application/json", "X-Agentloadout": "1" };
const S = { page: null, session: null, port: null, min: 8, max: 32, step: 0, busy: false, ended: false, token: null };
const W = document.getElementById("wz");

const I = {
  logo: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 16V8a2 2 0 0 0-1-1.7l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.7l7 4a2 2 0 0 0 2 0l7-4a2 2 0 0 0 1-1.7z"/><path d="M3.3 7 12 12l8.7-5M12 22V12"/></svg>',
  person: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><path d="M12 8v4M12 16h.01"/></svg>',
  err: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><path d="M12 7v6M12 17h.01"/></svg>',
  ok: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 6 9 17l-5-5"/></svg>',
  todo: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/></svg>',
  lock: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/></svg>',
  globe: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><path d="M2 12h20M12 2a15 15 0 0 1 0 20M12 2a15 15 0 0 0 0 20"/></svg>',
};
const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const $ = sel => W.querySelector(sel);

// ---- pieces -------------------------------------------------------------------------------------------
const brand = `<p class="wz-brand">${I.logo}Agent Loadout · penyiapan pertama</p>`;
function stepper(cur) {
  const s = (i, t) => `<li${i === cur ? ' aria-current="step"' : ""}${i < cur ? ' class="done"' : ""}>${i}. ${t}</li>`;
  return `<ol class="steps" aria-label="Langkah penyiapan">${s(1, "Kode")}${s(2, "Buat PIN")}${s(3, "Token")}${s(4, "Selesai")}</ol>`;
}
const cmd = c => `<div class="cmd"><code>${c}</code><button type="button" data-copy="${c}" aria-label="Salin perintah ${c}">Salin</button></div>`;
const human = t => `<div class="human" role="note">${I.person}<span><b>Hanya untuk Anda, bukan agen AI.</b> ${t}</span></div>`;
const alertBox = (icon, html) => `<div class="alert" role="alert">${icon}<span>${html}</span></div>`;
const A = {
  gone: () => alertBox(I.err, `<b>Kode sudah tidak berlaku.</b> Kode hanya berlaku 30 menit dan sekali pakai. Buat kode baru di terminal komputer ini:${cmd("agentloadout pin-code")}`),
  locked: () => alertBox(I.lock, `<b>Kode dikunci setelah 5 kali salah.</b> Buat kode baru di terminal komputer ini, lalu masukkan kode baru itu:${cmd("agentloadout pin-code")}`),
  session: () => alertBox(I.err, `<b>Sesi penyiapan berakhir.</b> Kode hanya berlaku 30 menit. Jalankan <code>agentloadout pin-code</code>, lalu mulai lagi dari langkah 1.`),
  codeDown: () => alertBox(I.err, `<b>Kode belum diperiksa.</b> Agent Loadout di komputer ini tidak menjawab. Pastikan <code>agentloadout ui</code> masih berjalan, lalu tekan Lanjut lagi.`),
  pinDown: () => alertBox(I.err, `<b>PIN belum tersimpan.</b> Agent Loadout di komputer ini tidak menjawab. Pastikan <code>agentloadout ui</code> masih berjalan, lalu tekan Simpan PIN lagi.`),
  stale: () => alertBox(I.err, `<b>Halaman ini kedaluwarsa.</b> Muat ulang halaman, lalu mulai lagi.`),
  text: msg => alertBox(I.err, esc(msg)),
};

function show(title, html, focus) {
  document.title = `${title} · Agent Loadout`;
  W.innerHTML = html;
  W.querySelectorAll("[data-copy]").forEach(b => b.addEventListener("click", () => copyCmd(b)));
  const el = focus && $(focus);
  if (el) el.focus();
}
function setAlert(html) {
  const box = $("#wz-alert");
  box.innerHTML = html || "";
  box.querySelectorAll("[data-copy]").forEach(b => b.addEventListener("click", () => copyCmd(b)));
}
function setErr(input, msg) {
  clearErr(input);
  const p = document.createElement("p");
  p.className = "err"; p.id = `${input.id}-err`;
  p.innerHTML = `${I.err}<span></span>`;
  p.lastChild.textContent = msg;
  input.insertAdjacentElement("afterend", p);   // above the hint
  input.setAttribute("aria-invalid", "true");
  input.setAttribute("aria-describedby", `${input.dataset.desc} ${p.id}`);
  input.focus();
}
function clearErr(input) {
  const old = document.getElementById(`${input.id}-err`);
  if (old) old.remove();
  input.removeAttribute("aria-invalid");
  input.setAttribute("aria-describedby", input.dataset.desc);
}
function busy(btn, on, label) {
  S.busy = on;
  if (on) {
    btn.dataset.label = btn.textContent;
    btn.classList.add("busy"); btn.setAttribute("aria-busy", "true"); btn.setAttribute("aria-disabled", "true");
    btn.innerHTML = `<span class="spin2" aria-hidden="true"></span>${label}`;
  } else {
    btn.classList.remove("busy"); btn.removeAttribute("aria-busy"); btn.removeAttribute("aria-disabled");
    btn.textContent = btn.dataset.label || btn.textContent;
  }
}

// ---- toast and copy (same behaviour as app.js) ---------------------------------------------------------
function toast(msg) {
  const t = document.getElementById("toast");
  clearTimeout(toast._t); clearTimeout(toast._h);
  t.textContent = "";
  t.classList.remove("out"); t.classList.add("show");
  setTimeout(() => (t.textContent = msg), 30);
  toast._t = setTimeout(() => { t.classList.add("out"); toast._h = setTimeout(() => t.classList.remove("show", "out"), 300); }, 3200);
}
function execCopy(text) {
  const back = document.activeElement;
  const ta = document.createElement("textarea");
  ta.value = text; ta.readOnly = true; ta.setAttribute("aria-hidden", "true"); ta.tabIndex = -1;
  ta.style.cssText = "position:fixed;top:0;left:-9999px;opacity:0";
  document.body.appendChild(ta);
  let ok = false;
  try { ta.select(); ok = document.execCommand("copy") === true; } catch { ok = false; }
  ta.remove();
  if (back && back.isConnected) back.focus({ preventScroll: true });
  return ok;
}
async function copyCmd(btn) {
  const text = btn.dataset.copy;
  let ok = false;
  if (window.isSecureContext && navigator.clipboard && navigator.clipboard.writeText) {
    try { await navigator.clipboard.writeText(text); ok = true; } catch { ok = execCopy(text); }
  } else ok = execCopy(text);
  btn.textContent = ok ? "Tersalin" : "Salin";
  toast(ok ? "Tersalin" : "Browser menolak menyalin. Pilih teks perintah, lalu salin manual.");
  if (ok) setTimeout(() => { if (btn.isConnected) btn.textContent = "Salin"; }, 2000);
}

// ---- server --------------------------------------------------------------------------------------------
async function call(method, path, body) {
  try {
    const r = await fetch(path, { method, headers: H, credentials: "same-origin", cache: "no-store",
                                  body: body === undefined ? undefined : JSON.stringify(body) });
    let data = {};
    try { data = await r.json(); } catch { data = {}; }
    if (data && typeof data.page_token === "string") S.page = data.page_token;
    return { status: r.status, data: data || {} };
  } catch {
    return { status: 0, data: {} };
  }
}
async function loadState() {
  const r = await call("GET", "/api/setup/state");
  if (r.status !== 200) return null;
  if (r.data.port) S.port = r.data.port;
  if (r.data.pin_min) S.min = Number(r.data.pin_min);
  if (r.data.pin_max) S.max = Number(r.data.pin_max);
  return r.data;
}
// A wizard POST with the page token; one quiet retry with a fresh token when the page token ran out.
async function setupPost(path, fields) {
  if (!S.page) await loadState();
  let r = await call("POST", path, { ...fields, page_token: S.page });
  if (r.data.reason === "expired") {
    const st = await loadState();
    if (st && st.available) r = await call("POST", path, { ...fields, page_token: S.page });
  }
  return r;
}
const BLOCKING = ["not_local", "pin_set", "unsupported", "agent"];

// ---- step 1: code --------------------------------------------------------------------------------------
function stepCode() {
  S.step = 1; S.session = null; S.ended = false;
  show("Kode", `${brand}${stepper(1)}
    <h2 id="wz-h" tabindex="-1">Masukkan kode dari terminal</h2>
    <p class="lead">Kode ini memastikan yang membuka halaman ini adalah Anda, di komputer tempat Agent Loadout terpasang.</p>
    ${human("Agen AI tidak boleh mengetik kode ini, membuat PIN, atau menyetujui PIN. Kalau ada agen yang meminta kode atau PIN, jangan berikan.")}
    <div id="wz-alert"></div>
    <form id="wz-form" novalidate>
      <div class="field"><label for="code">Kode dari terminal</label>
        <input id="code" class="code" type="text" inputmode="numeric" autocomplete="one-time-code" spellcheck="false" autocapitalize="off"
          maxlength="9" placeholder="8 angka" data-desc="code-hint" aria-describedby="code-hint">
        <p class="hint" id="code-hint">Lihat terminal tempat Anda memasang, atau jalankan <code>agentloadout pin-code</code></p></div>
      <div class="actions one"><button class="btn primary" type="submit" id="go">Lanjut</button></div>
    </form>
    <p class="foot">Kode berlaku 30 menit dan hanya sekali pakai. Setelah 5 kali salah, kode dikunci dan Anda perlu kode baru.</p>`, "#code");
  $("#wz-form").addEventListener("submit", e => { e.preventDefault(); sendCode(); });
}
async function sendCode() {
  if (S.busy) return;
  const inp = $("#code"), btn = $("#go");
  const code = inp.value.replace(/[\s-]/g, "");
  if (!code) {
    if ($("#wz-alert .alert")) { inp.focus(); return; }  // K6/K7 stay until a new code is typed
    setErr(inp, "Isi kode dulu."); return;
  }
  if (!/^\d{8}$/.test(code)) { setErr(inp, "Kode terdiri dari 8 angka. Spasi boleh."); return; }
  clearErr(inp); setAlert("");
  busy(btn, true, "Memeriksa kode...");
  const r = await setupPost("/api/setup/code", { code });
  busy(btn, false);
  if (S.step !== 1) return;
  const why = r.data.reason;
  if (r.status === 200 && r.data.session) {
    S.session = r.data.session; inp.value = "";
    return stepPin(true);
  }
  if (BLOCKING.includes(why)) return blocked(why);
  if (why === "code_wrong") {
    setErr(inp, `Kode salah. Sisa ${Number(r.data.left) || 0} kali percobaan sebelum kode dikunci.`);
    return inp.select();
  }
  if (why === "code_format") return setErr(inp, "Kode terdiri dari 8 angka. Spasi boleh.");
  if (why === "code_locked") { inp.value = ""; setAlert(A.locked()); return inp.focus(); }
  if (why === "code_gone") { inp.value = ""; setAlert(A.gone()); return inp.focus(); }
  if (why === "expired") { setAlert(A.stale()); return inp.focus(); }
  if (why === "rate" && r.data.error) { setAlert(A.text(r.data.error)); return inp.focus(); }
  setAlert(A.codeDown()); inp.focus();
}

// ---- step 2: PIN ---------------------------------------------------------------------------------------
function stepPin(moved) {
  S.step = 2; S.ended = false;
  const field = (id, label) => `<div class="field"><label for="${id}">${label}</label>
    <input id="${id}" type="password" inputmode="numeric" autocomplete="new-password" maxlength="${S.max}" data-desc="pin-rules" aria-describedby="pin-rules"></div>`;
  show("Buat PIN", `${brand}${stepper(2)}
    <h2 id="wz-h" tabindex="-1">Buat PIN persetujuan</h2>
    <p class="lead">Setiap kali agen ingin memasang atau menghapus sesuatu, Anda menyetujuinya dengan PIN ini.</p>
    ${human("Agen AI tidak boleh membuat atau menyetujui PIN. Kalau ada agen yang meminta PIN ini, jangan berikan.")}
    <div id="wz-alert"></div>
    <form id="wz-form" novalidate>
      ${field("pin1", "PIN baru")}${field("pin2", "Ulangi PIN")}
      <ul class="rules" id="pin-rules" aria-label="Aturan PIN"><li id="r1"></li><li id="r2"></li></ul>
      <div class="actions one"><button class="btn primary" type="submit" id="go">Simpan PIN</button></div>
    </form>
    <p class="foot">Simpan PIN di pengelola sandi atau ingatan Anda. PIN tidak bisa dilihat lagi. Lupa PIN? Reset di terminal komputer ini: <code>agentloadout set-pin --reset</code></p>`,
  moved ? "#wz-h" : "#pin1");
  rules();
  $("#pin1").addEventListener("input", rules);
  $("#pin2").addEventListener("input", rules);
  $("#wz-form").addEventListener("submit", e => { e.preventDefault(); sendPin(); });
}
function rules() {
  const a = $("#pin1").value, b = $("#pin2").value;
  const ok1 = /^\d+$/.test(a) && a.length >= S.min && a.length <= S.max, ok2 = a !== "" && a === b;
  const li = (el, met, t) => {
    el.className = met ? "met" : "";
    el.innerHTML = `${met ? I.ok : I.todo}<span>${t}${met ? '<span class="sr"> (terpenuhi)</span>' : ""}</span>`;
  };
  li($("#r1"), ok1, `${S.min} sampai ${S.max} angka (0-9)`);
  li($("#r2"), ok2, "Kedua isian sama");
}
async function sendPin() {
  if (S.busy) return;
  if (S.ended) return stepCode();   // K8: the button leads back to step 1
  const p1 = $("#pin1"), p2 = $("#pin2"), btn = $("#go");
  const a = p1.value, b = p2.value;
  clearErr(p1); clearErr(p2);
  if (!a) return setErr(p1, "Isi PIN dulu.");
  if (!/^\d+$/.test(a)) return setErr(p1, "PIN hanya boleh berisi angka 0-9.");
  if (a.length < S.min) return setErr(p1, `PIN terlalu pendek. Minimal ${S.min} angka.`);
  if (a !== b) { p2.value = ""; rules(); return setErr(p2, "Tidak sama dengan PIN pertama. Ketik ulang."); }
  setAlert("");
  busy(btn, true, "Menyimpan PIN...");
  const r = await setupPost("/api/setup/pin", { session: S.session, pin: a, confirm: b });
  p1.value = ""; p2.value = ""; rules();   // never kept after sending, success or not
  busy(btn, false);
  if (S.step !== 2) return;
  const why = r.data.reason;
  if (r.status === 201) { S.session = null; return stepToken(); }
  if (BLOCKING.includes(why)) return blocked(why);
  if (why === "session_expired") return sessionEnded(btn);
  if (why === "pin_format" || why === "pin_mismatch") return setErr(p1, r.data.error);
  if (why === "expired") { setAlert(A.stale()); return p1.focus(); }
  if ((why === "rate" || why === "pin_write") && r.data.error) { setAlert(A.text(r.data.error)); return p1.focus(); }
  setAlert(A.pinDown()); p1.focus();
}

function sessionEnded(btn) {   // K8: nothing left to fill in here, the only way on is step 1
  S.session = null; S.ended = true;
  document.querySelectorAll("#wz-form .field, #pin-rules").forEach(el => { el.hidden = true; });
  btn.textContent = "Mulai lagi dari langkah 1";
  setAlert(A.session());
  btn.focus();
}

// ---- step 3: token (optional) --------------------------------------------------------------------------
function stepToken() {
  S.step = 3;
  show("Token", `${brand}${stepper(3)}
    <h2 id="wz-h" tabindex="-1">Token GitHub <span class="opt">(opsional)</span></h2>
    <p class="lead">Katalog sudah lengkap tanpa token, karena datanya diunduh dari salinan harian yang disiapkan untuk Anda. Token hanya membuat penyegaran langsung dari GitHub lebih cepat.</p>
    <ul class="tlist">
      <li>Cukup token <b>baca-saja</b> tanpa izin tambahan. <a href="https://github.com/settings/personal-access-tokens/new" target="_blank" rel="noopener noreferrer">Cara membuat token<span class="sr"> (tab baru)</span></a></li>
      <li>Token disimpan di komputer ini saja dan tidak pernah ditampilkan lagi.</li>
      <li>Jangan pernah menempel token di chat agen.</li></ul>
    <div id="wz-alert"></div>
    <form id="wz-form" novalidate>
      <div class="field"><label for="tok">Token GitHub</label>
        <input id="tok" class="tok" type="password" autocomplete="off" spellcheck="false" autocapitalize="off" placeholder="Tempel token di sini"
          data-desc="tok-hint" aria-describedby="tok-hint">
        <p class="hint" id="tok-hint">Diuji dulu ke GitHub. Token yang ditolak tidak disimpan.</p></div>
      <div class="actions"><button class="btn plain" type="button" id="skip">Lewati</button><button class="btn primary" type="submit" id="go">Simpan token</button></div>
    </form>
    <p class="foot">Bisa diatur nanti di terminal: <code>agentloadout set-token</code></p>`, "#wz-h");
  $("#skip").addEventListener("click", () => { S.busy = false; stepDone(); });   // stays active while testing
  $("#wz-form").addEventListener("submit", e => { e.preventDefault(); sendToken(); });
}
async function sendToken() {
  if (S.busy) return;
  const inp = $("#tok"), btn = $("#go");
  const token = inp.value.trim();
  clearErr(inp);
  if (!token) return setErr(inp, "Tempel token dulu, atau tekan Lewati.");
  busy(btn, true, "Menguji...");
  const r = await call("POST", "/api/settings/token", { token });
  inp.value = "";
  if (r.status === 200) {
    S.token = r.data.ok === true ? "tested" : "saved";
    toast(r.data.warning ? `Token tersimpan. ${r.data.warning}` : "Token tersimpan dan diuji.");
    if (S.step === 3) return stepDone();
    const f = document.getElementById("fact-token");   // Lewati was pressed while testing
    if (f) f.textContent = tokenFact();
    return;
  }
  if (S.step !== 3) return;
  busy(btn, false);
  if (r.status === 400 && r.data.test) return setErr(inp, "GitHub menolak token ini (tidak valid atau sudah kedaluwarsa). Token tidak disimpan. Periksa lagi, atau tekan Lewati.");
  if (r.status && r.data.error) return setErr(inp, r.data.error);
  setErr(inp, "Token belum tersimpan. Agent Loadout di komputer ini tidak menjawab. Pastikan agentloadout ui masih berjalan, atau tekan Lewati.");
}

// ---- step 4: done --------------------------------------------------------------------------------------
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des"];
const tokenFact = () => S.token === "tested" ? "Tersimpan dan diuji" : S.token === "saved" ? "Tersimpan, belum diuji" : "Dilewati (tidak apa-apa)";
function stepDone() {
  S.step = 4;
  show("Selesai", `${brand}${stepper(4)}
    <div class="big-ok" aria-hidden="true">${I.ok}</div>
    <h2 id="wz-h" tabindex="-1">Agent Loadout siap dipakai</h2>
    <p class="lead">Restart aplikasi agen Anda (Claude Code, Codex, OpenBot, dan lainnya), lalu minta agen mencari tool di katalog.</p>
    <ul class="facts">
      <li><span>PIN persetujuan</span><b>Dibuat</b></li>
      <li><span>Token GitHub</span><b id="fact-token">${tokenFact()}</b></li>
      <li><span>Katalog</span><b id="fact-cat">...</b></li>
    </ul>
    <p class="lead small">Saat agen membuat rencana pemasangan, Anda menyetujuinya di halaman ini dengan PIN tadi.</p>
    <div class="actions one"><a class="btn primary" href="/" id="open">Buka katalog</a></div>`, "#wz-h");
  call("GET", "/api/status").then(r => {
    const f = document.getElementById("fact-cat");
    if (!f) return;
    if (r.status !== 200) { f.textContent = "Belum terbaca"; return; }
    const n = Number(r.data.items) || 0;
    const at = r.data.last_run && r.data.last_run.at ? new Date(r.data.last_run.at) : null;
    f.textContent = at && !isNaN(at) ? `${n} item, diperbarui ${at.getDate()} ${MONTHS[at.getMonth()]} ${at.getFullYear()}` : `${n} item`;
  });
}

// ---- not available -------------------------------------------------------------------------------------
function blocked(reason) {
  S.step = 9; S.session = null;
  const port = Number(S.port) || Number(location.port) || 8787;
  if (reason === "not_local") {
    return show("Tidak tersedia", `${brand}
      <div class="big-ok big-lock" aria-hidden="true">${I.globe}</div>
      <h2 id="wz-h" tabindex="-1">Penyiapan hanya dari komputer ini</h2>
      <p class="lead">Halaman ini dibuka lewat jaringan (misalnya Tailscale atau ponsel). Demi keamanan, PIN pertama hanya bisa dibuat di browser pada komputer tempat Agent Loadout terpasang, atau di terminalnya:</p>
      ${cmd("agentloadout set-pin")}
      <p class="foot">Di komputer itu, buka <code>http://127.0.0.1:${port}</code>. Katalog tetap bisa dilihat dari sini, tapi menyetujui rencana menunggu PIN dibuat.</p>`, "#wz-h");
  }
  if (reason === "pin_set") {
    return show("PIN sudah dibuat", `${brand}
      <div class="big-ok big-lock" aria-hidden="true">${I.lock}</div>
      <h2 id="wz-h" tabindex="-1">PIN sudah dibuat</h2>
      <p class="lead">Penyiapan ini hanya untuk pertama kali. Untuk mengganti PIN, atau kalau lupa, jalankan di terminal komputer ini:</p>
      ${cmd("agentloadout set-pin --reset")}
      <p class="foot">Reset membatalkan rencana yang sudah disetujui tapi belum dipasang. Agen tidak boleh menjalankan perintah ini untuk Anda.</p>
      <div class="actions one"><a class="btn plain" href="/">Buka katalog</a></div>`, "#wz-h");
  }
  if (reason === "unsupported") {
    return show("Tidak tersedia", `${brand}
      <div class="big-ok big-lock" aria-hidden="true">${I.lock}</div>
      <h2 id="wz-h" tabindex="-1">Penyiapan tidak tersedia di sini</h2>
      <p class="lead">Penyiapan lewat browser belum tersedia di sistem ini. Buat PIN di terminal komputer ini:</p>
      ${cmd("agentloadout set-pin")}
      <div class="actions one"><a class="btn plain" href="/katalog">Buka katalog</a></div>`, "#wz-h");
  }
  // an agent or unknown requester, and any other reason: fixed text, never the server's message
  show("Tidak tersedia", `${brand}
    <div class="big-ok big-lock" aria-hidden="true">${I.lock}</div>
    <h2 id="wz-h" tabindex="-1">Penyiapan tidak tersedia di sini</h2>
    <p class="lead">Halaman ini dibuka oleh program yang tidak bisa dipastikan sebagai browser Anda, misalnya browser di dalam aplikasi agen AI. Buka alamat ini di browser biasa Anda, atau buat PIN di terminal komputer ini:</p>
    ${cmd("agentloadout set-pin")}
    <p class="foot">Bila layar ini tetap muncul, buka browser dari menu komputer, bukan dari tautan di aplikasi agen. Agen tidak boleh menjalankan perintah ini untuk Anda.</p>
    <div class="actions one"><a class="btn plain" href="/katalog">Buka katalog</a></div>`, "#wz-h");
}

// ---- start ---------------------------------------------------------------------------------------------
(async () => {
  const st = await loadState();
  if (st && !st.available) return blocked(st.reason);
  stepCode();   // no answer yet: step 1 anyway; Lanjut shows K9 while the server stays silent
})();
