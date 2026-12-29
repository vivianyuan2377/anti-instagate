// ==UserScript==
// @name         Instagram Gate (100-Word Statement + Quiz Queue)
// @namespace    https://github.com/instagram-gate
// @version      1.0.0
// @description  Requires manually typing a 100-word statement (and optionally answering 1 Google Sheet Quiz Queue question) before unlocking instagram.com for 3 minutes. Works in iOS Safari Userscripts (Normal & Private) and Android browsers.
// @match        *://instagram.com/*
// @match        *://*.instagram.com/*
// @match        *://ig.me/*
// @match        *://*.ig.me/*
// @run-at       document-start
// @grant        GM_getValue
// @grant        GM_setValue
// @grant        GM.getValue
// @grant        GM.setValue
// @grant        GM_xmlhttpRequest
// @grant        GM.xmlHttpRequest
// @connect      script.google.com
// @connect      script.googleusercontent.com
// ==/UserScript==

(function () {
  "use strict";

  // Only run in top-level window, never inside iframes
  if (window.top !== window.self) return;

  const UNLOCK_DURATION_MS = 3 * 60 * 1000; // 3 minutes
  const MIN_STATEMENT_WORDS = 100;
  const MIN_ANSWER_WORDS = 10;
  const MIN_ANSWER_CHARS = 40;
  const MIN_TYPING_SECONDS = 15;

  const DEFAULT_STATEMENT =
    "I am choosing to open Instagram right now with full awareness of my time and attention. " +
    "Social feeds are designed to pull me into endless scrolling, so I am pausing first to " +
    "decide why I am here and when I will leave. For the next three minutes, I will look at " +
    "only what I came for, stay present, and notice the urge to keep refreshing. My focus " +
    "belongs to the work, people, and goals that matter most in my real life. When this short " +
    "timer ends, I will close the tab calmly and return to what I was doing before.";

  const STORAGE_KEYS = {
    unlockedUntil: "ig_gate_unlocked_until_v1",
    statement: "ig_gate_statement_v1",
    webhookUrl: "ig_gate_webhook_url_v1",
    webhookSecret: "ig_gate_webhook_secret_v1",
    sessionsDay: "ig_gate_sessions_day_v1",
    sessionsCount: "ig_gate_sessions_count_v1",
  };

  // --- Cross-manager storage wrapper (iOS Userscripts / Tampermonkey / Violentmonkey / fallback) ---

  async function storeGet(key, fallback = "") {
    try {
      if (typeof GM !== "undefined" && typeof GM.getValue === "function") {
        const v = await GM.getValue(key, fallback);
        return v === undefined || v === null ? fallback : v;
      }
      if (typeof GM_getValue === "function") {
        const v = GM_getValue(key, fallback);
        return v === undefined || v === null ? fallback : v;
      }
    } catch (_) {}
    try {
      const raw = window.localStorage.getItem(key);
      return raw === null ? fallback : JSON.parse(raw);
    } catch (_) {
      return fallback;
    }
  }

  async function storeSet(key, value) {
    try {
      if (typeof GM !== "undefined" && typeof GM.setValue === "function") {
        await GM.setValue(key, value);
        return;
      }
      if (typeof GM_setValue === "function") {
        GM_setValue(key, value);
        return;
      }
    } catch (_) {}
    try {
      window.localStorage.setItem(key, JSON.stringify(value));
    } catch (_) {}
  }

  // --- Cross-origin POST via Userscript manager (bypasses Instagram CSP) ---

  function postAppsScript(webhookUrl, webhookSecret, payload) {
    return new Promise((resolve, reject) => {
      const reqFn =
        typeof GM_xmlhttpRequest === "function"
          ? GM_xmlhttpRequest
          : typeof GM !== "undefined" && typeof GM.xmlHttpRequest === "function"
            ? GM.xmlHttpRequest.bind(GM)
            : null;

      const bodyStr = JSON.stringify(Object.assign({}, payload, { secret: webhookSecret }));

      if (!reqFn) {
        reject(new Error("GM_xmlhttpRequest is unavailable in this userscript manager."));
        return;
      }

      reqFn({
        method: "POST",
        url: webhookUrl,
        // text/plain avoids CORS preflight while Apps Script still receives exact JSON in e.postData.contents
        headers: { "Content-Type": "text/plain;charset=utf-8" },
        data: bodyStr,
        timeout: 15000,
        onload(resp) {
          try {
            const parsed = JSON.parse(resp.responseText || "{}");
            resolve(parsed);
          } catch (_) {
            reject(
              new Error(
                "Apps Script did not return valid JSON. Check that your URL ends in /exec and access is set to Anyone."
              )
            );
          }
        },
        onerror() {
          reject(new Error("Network error reaching Google Apps Script."));
        },
        ontimeout() {
          reject(new Error("Timed out connecting to Google Apps Script."));
        },
      });
    });
  }

  // --- Text normalization & validation ---

  function normalizeSmartPunctuation(str) {
    return (str || "")
      .replace(/[\u2018\u2019\u201a]/g, "'")
      .replace(/[\u201c\u201d\u201e]/g, '"')
      .replace(/[\u2013\u2014\u2212]/g, "-")
      .replace(/\u2026/g, "...")
      .replace(/\u00a0/g, " ")
      .replace(/\u200b/g, "");
  }

  function normalizeStatement(str) {
    return normalizeSmartPunctuation(str).replace(/\s+/g, " ").trim();
  }

  function countWords(str) {
    const t = (str || "").trim();
    return t ? t.split(/\s+/).length : 0;
  }

  function countNonSpace(str) {
    return (str || "").replace(/\s+/g, "").length;
  }

  function formatMMSS(totalSeconds) {
    const s = Math.max(0, Math.ceil(totalSeconds));
    const m = Math.floor(s / 60);
    const rem = s % 60;
    return `${m}:${String(rem).padStart(2, "0")}`;
  }

  function todayYYYYMMDD() {
    const d = new Date();
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    return `${y}-${m}-${day}`;
  }

  function statusPriority(status) {
    const s = String(status || "").trim().toLowerCase();
    if (s === "learning") return 0;
    if (s === "review") return 1;
    if (s === "new") return 2;
    return 3;
  }

  function pickNextQuestion(rows, excludedIds) {
    const today = todayYYYYMMDD();
    const skip = excludedIds || new Set();
    const candidates = (rows || []).filter(
      (r) => r && r.id && String(r.question || "").trim() && !String(r.answer || "").trim() && !skip.has(r.id)
    );
    if (!candidates.length) return { next: null, unansweredCount: 0 };

    candidates.sort((a, b) => {
      const dueA = a.next_due && a.next_due <= today ? 0 : 1;
      const dueB = b.next_due && b.next_due <= today ? 0 : 1;
      if (dueA !== dueB) return dueA - dueB;

      const stA = statusPriority(a.status);
      const stB = statusPriority(b.status);
      if (stA !== stB) return stA - stB;

      const boxA = Number(a.box || 0);
      const boxB = Number(b.box || 0);
      if (boxA !== boxB) return boxA - boxB;

      const dA = a.next_due || "9999-99-99";
      const dB = b.next_due || "9999-99-99";
      if (dA !== dB) return dA < dB ? -1 : 1;

      return Number(a.row_number || 0) - Number(b.row_number || 0);
    });

    return { next: candidates[0], unansweredCount: candidates.length };
  }

  function validateCustomStatement(raw) {
    const norm = normalizeStatement(raw);
    const words = norm.split(" ").filter(Boolean);
    if (words.length < MIN_STATEMENT_WORDS) {
      throw new Error(`Must be at least ${MIN_STATEMENT_WORDS} words (currently ${words.length}).`);
    }
    if (words.length > 500) {
      throw new Error(`Too long (${words.length} words; max 500).`);
    }
    if (countNonSpace(norm) < 350) {
      throw new Error("Please write full sentences instead of tiny filler tokens.");
    }
    const uniq = new Set(words.map((w) => w.toLowerCase().replace(/^[^a-z0-9]+|[^a-z0-9]+$/g, "")).filter(Boolean));
    if (uniq.size < 25) {
      throw new Error("Statement needs at least 25 unique words.");
    }
    for (let i = 0; i < norm.length; i += 1) {
      const code = norm.charCodeAt(i);
      if (code < 32 || code > 126) {
        throw new Error("Please use standard keyboard ASCII characters only.");
      }
    }
    return norm;
  }

  // --- Pre-render blocker (prevents feed flash before DOM loads) ---

  let preHideStyle = null;
  function setPageHidden(hidden) {
    if (hidden) {
      if (!preHideStyle) {
        preHideStyle = document.createElement("style");
        preHideStyle.id = "ig-gate-prehide";
        preHideStyle.textContent =
          "html, body { overflow: hidden !important; } " +
          "body > *:not(#ig-gate-root) { visibility: hidden !important; }";
      }
      if (!preHideStyle.parentNode && document.documentElement) {
        document.documentElement.appendChild(preHideStyle);
      }
    } else if (preHideStyle && preHideStyle.parentNode) {
      preHideStyle.parentNode.removeChild(preHideStyle);
    }
  }

  function pauseAllMedia() {
    try {
      document.querySelectorAll("video, audio").forEach((el) => {
        if (!el.paused) el.pause();
      });
    } catch (_) {}
  }

  // Immediately hide page on script start until we check unlock timestamp
  setPageHidden(true);

  // --- Runtime State ---

  const state = {
    unlockedUntil: 0,
    statement: DEFAULT_STATEMENT,
    webhookUrl: "",
    webhookSecret: "",
    sessionsToday: 0,
    mode: "locked", // "locked" | "unlocked"
    // Typing state
    lastValidStmt: "",
    stmtStartedAt: 0,
    stmtKeystrokes: 0,
    stmtMaxChunk: 1,
    // Quiz state
    quizQuestion: null,
    quizUnansweredCount: 0,
    quizLoading: false,
    quizLoadError: "",
    quizQueueEmpty: false,
    excludedIds: new Set(),
    lastValidAns: "",
    ansKeystrokes: 0,
    ansMaxChunk: 1,
    submitting: false,
    lastSavedBanner: "",
  };

  let hostEl = null;
  let shadow = null;
  let els = {};
  let charSpans = [];

  const STYLES = `
    :host {
      all: initial;
      font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI", sans-serif;
    }
    * { box-sizing: border-box; }
    .hidden { display: none !important; }

    /* Full-screen lock backdrop */
    .overlay {
      position: fixed;
      inset: 0;
      z-index: 2147483647;
      background: #0b0e14;
      color: #edf2f7;
      overflow-y: auto;
      touch-action: pan-y;
      -webkit-overflow-scrolling: touch;
      padding: max(18px, env(safe-area-inset-top)) 14px max(28px, env(safe-area-inset-bottom));
    }

    .card {
      max-width: 720px;
      margin: 0 auto;
      background: #121722;
      border: 1px solid #252f45;
      border-radius: 16px;
      padding: 20px 16px;
      box-shadow: 0 20px 50px rgba(0, 0, 0, 0.55);
    }

    .top {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      flex-wrap: wrap;
      margin-bottom: 14px;
    }

    .title-group { display: flex; align-items: center; gap: 10px; }
    .badge-ig {
      width: 34px; height: 34px; border-radius: 10px;
      display: grid; place-items: center;
      font-weight: 800; font-size: 13px; color: #0b0e14;
      background: linear-gradient(135deg, #38bdf8, #818cf8);
    }
    h1 { margin: 0; font-size: 17px; font-weight: 700; color: #f8fafc; }
    .sub { margin: 2px 0 0; font-size: 12px; color: #8b97ae; }

    .pill {
      display: inline-flex; align-items: center; gap: 6px;
      padding: 4px 10px; border-radius: 999px;
      font-size: 12px; font-weight: 600;
      background: #181f2e; border: 1px solid #252f45; color: #cbd5e1;
    }
    .pill-ok { background: rgba(52, 211, 153, 0.14); border-color: rgba(52, 211, 153, 0.4); color: #6ee7b7; }
    .pill-warn { background: rgba(251, 191, 36, 0.14); border-color: rgba(251, 191, 36, 0.4); color: #fde68a; }
    .pill-err { background: rgba(248, 113, 113, 0.15); border-color: rgba(248, 113, 113, 0.4); color: #fca5a5; }

    .section {
      margin-top: 16px;
      padding-top: 16px;
      border-top: 1px solid rgba(255,255,255,0.08);
    }
    .sec-head {
      display: flex; align-items: center; justify-content: space-between;
      gap: 8px; flex-wrap: wrap; margin-bottom: 10px;
    }
    .sec-title { display: flex; align-items: center; gap: 8px; font-size: 14px; font-weight: 700; color: #f8fafc; }
    .step-tag {
      font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.05em;
      padding: 2px 7px; border-radius: 6px;
      background: rgba(56, 189, 248, 0.15); color: #7dd3fc;
    }

    .progress-bar {
      height: 5px; border-radius: 999px; background: #1d2536; overflow: hidden; margin-bottom: 10px;
    }
    .progress-fill {
      height: 100%; width: 0%;
      background: linear-gradient(90deg, #38bdf8, #34d399);
      transition: width 120ms ease-out;
    }

    .passage {
      background: #0d111a;
      border: 1px solid #252f45;
      border-radius: 12px;
      padding: 14px;
      font-family: ui-monospace, "SF Mono", Menlo, monospace;
      font-size: 13.5px;
      line-height: 1.75;
      color: #647087;
      white-space: pre-wrap;
      word-break: break-word;
      user-select: none;
      -webkit-user-select: none;
      -webkit-touch-callout: none;
      margin-bottom: 10px;
    }
    .ch.ok { color: #f1f5f9; }
    .ch.bad { color: #fecaca; background: rgba(239, 68, 68, 0.35); border-radius: 2px; text-decoration: underline; }
    .ch.cur { border-left: 2px solid #38bdf8; margin-left: -1px; }

    /* 16px prevents iOS Safari auto-zoom on input focus */
    textarea, input[type="text"], input[type="url"], input[type="password"] {
      width: 100%;
      font-family: inherit;
      font-size: 16px;
      line-height: 1.5;
      color: #edf2f7;
      background: #0d111a;
      border: 1.5px solid #252f45;
      border-radius: 12px;
      padding: 12px 13px;
      outline: none;
      -webkit-appearance: none;
    }
    textarea:focus, input:focus { border-color: #38bdf8; }
    textarea.done { border-color: rgba(52, 211, 153, 0.6); }

    .quiz-meta { display: flex; gap: 6px; flex-wrap: wrap; margin-bottom: 8px; }
    .chip {
      font-size: 11px; font-weight: 600; padding: 2px 8px; border-radius: 999px;
      background: #181f2e; border: 1px solid #252f45; color: #cbd5e1;
    }
    .chip-id { color: #7dd3fc; border-color: rgba(56, 189, 248, 0.35); }
    .quiz-src { font-size: 12px; color: #8b97ae; margin-bottom: 8px; line-height: 1.4; }
    .quiz-q {
      font-size: 15px; line-height: 1.55; color: #f8fafc; font-weight: 500;
      background: rgba(255,255,255,0.03); border-left: 3px solid #38bdf8;
      padding: 10px 12px; border-radius: 0 10px 10px 0; margin-bottom: 10px;
    }

    .msg {
      margin-top: 8px; padding: 9px 12px; border-radius: 10px;
      font-size: 13px; line-height: 1.45;
    }
    .msg.warn { background: rgba(251, 191, 36, 0.14); color: #fde68a; border: 1px solid rgba(251, 191, 36, 0.35); }
    .msg.err { background: rgba(248, 113, 113, 0.16); color: #fecaca; border: 1px solid rgba(248, 113, 113, 0.4); }
    .msg.ok { background: rgba(52, 211, 153, 0.14); color: #a7f3d0; border: 1px solid rgba(52, 211, 153, 0.4); }

    .row {
      display: flex; align-items: center; justify-content: space-between;
      gap: 8px; flex-wrap: wrap; margin-top: 10px;
    }
    .hint { font-size: 12px; color: #8b97ae; }

    button {
      font-family: inherit; font-size: 14px; font-weight: 600;
      padding: 10px 16px; border-radius: 10px; border: 1px solid transparent;
      cursor: pointer; touch-action: manipulation;
    }
    button:disabled { opacity: 0.42; cursor: not-allowed; }
    .btn-primary { background: linear-gradient(135deg, #38bdf8, #0ea5e9); color: #06131f; width: 100%; margin-top: 14px; padding: 13px 16px; font-size: 15px; }
    .btn-ghost { background: #181f2e; border-color: #252f45; color: #edf2f7; padding: 7px 12px; font-size: 12.5px; }
    .btn-danger { background: rgba(248, 113, 113, 0.16); border-color: rgba(248, 113, 113, 0.4); color: #fca5a5; padding: 6px 10px; font-size: 12px; }

    .drawer {
      margin-top: 12px; padding: 14px; border-radius: 12px;
      background: #161c29; border: 1px solid #252f45;
      display: flex; flex-direction: column; gap: 10px;
    }
    .drawer label { font-size: 12px; font-weight: 600; color: #cbd5e1; display: block; margin-bottom: 4px; }

    /* Floating unlocked countdown pill */
    .floating-pill {
      position: fixed;
      right: 12px;
      bottom: max(16px, env(safe-area-inset-bottom));
      z-index: 2147483647;
      display: flex;
      align-items: center;
      gap: 8px;
      padding: 7px 10px 7px 12px;
      border-radius: 999px;
      background: rgba(15, 20, 30, 0.94);
      border: 1px solid rgba(52, 211, 153, 0.45);
      color: #edf2f7;
      box-shadow: 0 10px 30px rgba(0,0,0,0.45);
      backdrop-filter: blur(8px);
      -webkit-backdrop-filter: blur(8px);
    }
    .floating-pill.low { border-color: rgba(248, 113, 113, 0.7); }
    .pill-time { font-family: ui-monospace, "SF Mono", monospace; font-weight: 700; font-size: 14px; color: #6ee7b7; }
    .floating-pill.low .pill-time { color: #fca5a5; }

    /* Modal for unlocked settings (customize 100-word statement + sheet config) */
    .modal-bg {
      position: fixed; inset: 0; z-index: 2147483647;
      background: rgba(7, 10, 16, 0.85);
      padding: max(20px, env(safe-area-inset-top)) 14px max(24px, env(safe-area-inset-bottom));
      overflow-y: auto;
    }
  `;

  function buildUI() {
    if (hostEl && hostEl.isConnected) return;
    hostEl = document.createElement("div");
    hostEl.id = "ig-gate-root";
    shadow = hostEl.attachShadow({ mode: "open" });

    shadow.innerHTML = `
      <style>${STYLES}</style>

      <!-- LOCKED FULL-SCREEN GATE -->
      <div id="overlay" class="overlay hidden">
        <div class="card">
          <div class="top">
            <div class="title-group">
              <div class="badge-ig">IG</div>
              <div>
                <h1>Instagram Gate</h1>
                <p class="sub">3-minute unlock · Manual typing only</p>
              </div>
            </div>
            <div style="display:flex;gap:6px;align-items:center;">
              <span id="sessionsPill" class="pill">0 today</span>
              <button id="toggleSheetSetupBtn" type="button" class="btn-ghost">Sheet Setup</button>
            </div>
          </div>

          <div id="sheetSetupDrawer" class="drawer hidden">
            <div style="font-size:13px;font-weight:700;color:#f8fafc;">Connect Google Sheet Quiz Queue (Optional)</div>
            <div class="hint">Paste the Apps Script Web App URL and Secret from your Quiz Queue sheet so answers save directly to Column E.</div>
            <div>
              <label for="cfgUrl">Apps Script Web App URL (ends in /exec)</label>
              <input id="cfgUrl" type="url" placeholder="https://script.google.com/macros/s/.../exec" autocomplete="off">
            </div>
            <div>
              <label for="cfgSecret">Secret Token (IG_GATE_SECRET)</label>
              <input id="cfgSecret" type="password" placeholder="Your secret token" autocomplete="off">
            </div>
            <div class="row" style="margin-top:2px;">
              <button id="clearSheetBtn" type="button" class="btn-danger">Disconnect</button>
              <button id="saveSheetBtn" type="button" class="btn-ghost" style="border-color:#38bdf8;color:#7dd3fc;">Save &amp; Load Question</button>
            </div>
            <div id="cfgMsg" class="msg hidden"></div>
          </div>

          <!-- STEP 1: 100-Word Statement -->
          <div class="section" style="margin-top:10px;padding-top:12px;">
            <div class="sec-head">
              <div class="sec-title"><span class="step-tag">Step 1</span><span>Type 100-word statement</span></div>
              <span id="step1Pill" class="pill">0 / 100 words</span>
            </div>
            <div class="progress-bar"><div id="stmtBar" class="progress-fill"></div></div>
            <div id="passage" class="passage" aria-hidden="true"></div>
            <textarea
              id="stmtInput"
              rows="4"
              placeholder="Tap here and type the 100-word statement manually (paste disabled)..."
              autocomplete="off"
              autocorrect="off"
              autocapitalize="off"
              spellcheck="false"
            ></textarea>
            <div id="stmtMsg" class="msg hidden"></div>
            <div class="row">
              <span id="stmtStats" class="hint">0:00 · Paste disabled</span>
              <button id="resetStmtTypingBtn" type="button" class="btn-ghost">Restart</button>
            </div>
          </div>

          <!-- STEP 2: Optional Quiz Queue Question -->
          <div id="quizSection" class="section hidden">
            <div class="sec-head">
              <div class="sec-title"><span class="step-tag">Step 2</span><span>Quiz Queue question</span></div>
              <span id="step2Pill" class="pill">Loading…</span>
            </div>

            <div id="quizErrBox" class="msg err hidden"></div>
            <div id="quizEmptyBox" class="msg ok hidden">
              All Quiz Queue questions already have answers awaiting morning grading! Finish Step 1 to unlock.
            </div>

            <div id="quizBody" class="hidden">
              <div class="quiz-meta">
                <span id="qId" class="chip chip-id">Q001</span>
                <span id="qStatus" class="chip">Learning</span>
                <span id="qBox" class="chip">Box 0</span>
                <span id="qDue" class="chip">Due —</span>
                <span id="qLeft" class="chip">— left</span>
              </div>
              <div id="qSource" class="quiz-src"></div>
              <div id="qText" class="quiz-q"></div>
              <textarea
                id="ansInput"
                rows="4"
                placeholder="Type your answer manually (at least 10 words). Saves to Column E on unlock..."
                autocomplete="off"
                autocorrect="off"
                spellcheck="true"
              ></textarea>
              <div class="row">
                <span id="ansStats" class="hint">0 / 10+ words · 0 / 40+ chars</span>
                <span id="ansCell" class="hint">Column E</span>
              </div>
            </div>

            <div class="row" id="quizRetryRow" style="display:none;">
              <button id="retryQuizBtn" type="button" class="btn-ghost">Retry Loading Question</button>
            </div>
            <div id="quizMsg" class="msg hidden"></div>
          </div>

          <button id="unlockBtn" type="button" class="btn-primary" disabled>
            Unlock Instagram for 3:00
          </button>
          <div id="unlockMsg" class="msg hidden"></div>
        </div>
      </div>

      <!-- FLOATING COUNTDOWN PILL WHILE UNLOCKED -->
      <div id="floatingPill" class="floating-pill hidden">
        <span id="pillTime" class="pill-time">3:00</span>
        <button id="openSettingsBtn" type="button" class="btn-ghost" style="padding:4px 8px;font-size:12px;">Edit</button>
        <button id="lockNowBtn" type="button" class="btn-danger">Lock</button>
      </div>

      <!-- UNLOCKED-ONLY STATEMENT CUSTOMIZER MODAL -->
      <div id="settingsModal" class="modal-bg hidden">
        <div class="card">
          <div class="top">
            <h1>Customize 100-Word Statement</h1>
            <button id="closeSettingsBtn" type="button" class="btn-ghost">Close</button>
          </div>
          <p class="hint" style="margin:0 0 10px;">
            Editable only while unlocked. Must be at least 100 words using standard keyboard characters.
          </p>
          <textarea id="customStmtInput" rows="6"></textarea>
          <div class="row">
            <span id="customWordCount" class="pill">100 / 100+ words</span>
            <div style="display:flex;gap:8px;">
              <button id="resetDefaultStmtBtn" type="button" class="btn-ghost">Default</button>
              <button id="saveCustomStmtBtn" type="button" class="btn-ghost" style="border-color:#38bdf8;color:#7dd3fc;">Save</button>
            </div>
          </div>
          <div id="customStmtMsg" class="msg hidden"></div>
        </div>
      </div>
    `;

    const q = (id) => shadow.getElementById(id);
    els = {
      overlay: q("overlay"),
      sessionsPill: q("sessionsPill"),
      toggleSheetSetupBtn: q("toggleSheetSetupBtn"),
      sheetSetupDrawer: q("sheetSetupDrawer"),
      cfgUrl: q("cfgUrl"),
      cfgSecret: q("cfgSecret"),
      saveSheetBtn: q("saveSheetBtn"),
      clearSheetBtn: q("clearSheetBtn"),
      cfgMsg: q("cfgMsg"),
      step1Pill: q("step1Pill"),
      stmtBar: q("stmtBar"),
      passage: q("passage"),
      stmtInput: q("stmtInput"),
      stmtMsg: q("stmtMsg"),
      stmtStats: q("stmtStats"),
      resetStmtTypingBtn: q("resetStmtTypingBtn"),
      quizSection: q("quizSection"),
      step2Pill: q("step2Pill"),
      quizErrBox: q("quizErrBox"),
      quizEmptyBox: q("quizEmptyBox"),
      quizBody: q("quizBody"),
      qId: q("qId"),
      qStatus: q("qStatus"),
      qBox: q("qBox"),
      qDue: q("qDue"),
      qLeft: q("qLeft"),
      qSource: q("qSource"),
      qText: q("qText"),
      ansInput: q("ansInput"),
      ansStats: q("ansStats"),
      ansCell: q("ansCell"),
      quizRetryRow: q("quizRetryRow"),
      retryQuizBtn: q("retryQuizBtn"),
      quizMsg: q("quizMsg"),
      unlockBtn: q("unlockBtn"),
      unlockMsg: q("unlockMsg"),
      floatingPill: q("floatingPill"),
      pillTime: q("pillTime"),
      openSettingsBtn: q("openSettingsBtn"),
      lockNowBtn: q("lockNowBtn"),
      settingsModal: q("settingsModal"),
      closeSettingsBtn: q("closeSettingsBtn"),
      customStmtInput: q("customStmtInput"),
      customWordCount: q("customWordCount"),
      resetDefaultStmtBtn: q("resetDefaultStmtBtn"),
      saveCustomStmtBtn: q("saveCustomStmtBtn"),
      customStmtMsg: q("customStmtMsg"),
    };

    wireEvents();
    (document.body || document.documentElement).appendChild(hostEl);
  }

  function showMsg(el, text, kind = "warn") {
    el.textContent = text;
    el.className = `msg ${kind}`;
  }

  function hideMsg(el) {
    el.className = "msg hidden";
  }

  function renderPassage() {
    els.passage.textContent = "";
    charSpans = [];
    const frag = document.createDocumentFragment();
    for (let i = 0; i < state.statement.length; i += 1) {
      const s = document.createElement("span");
      s.className = "ch";
      s.textContent = state.statement[i];
      frag.appendChild(s);
      charSpans.push(s);
    }
    els.passage.appendChild(frag);
    updateStatementView();
  }

  function isQuizConfigured() {
    return Boolean(state.webhookUrl && state.webhookSecret);
  }

  function isQuizRequired() {
    return isQuizConfigured() && (Boolean(state.quizQuestion) || Boolean(state.quizLoadError) || state.quizLoading);
  }

  function isStatementDone() {
    return state.statement.length > 0 && state.lastValidStmt === state.statement;
  }

  function isAnswerDone() {
    if (!isQuizRequired()) return true;
    if (state.quizLoading || state.quizLoadError || !state.quizQuestion) return false;
    const ans = state.lastValidAns.trim();
    return countWords(ans) >= MIN_ANSWER_WORDS && countNonSpace(ans) >= MIN_ANSWER_CHARS;
  }

  function updateUnlockButton() {
    if (state.submitting) {
      els.unlockBtn.disabled = true;
      return;
    }
    const ready = isStatementDone() && isAnswerDone();
    els.unlockBtn.disabled = !ready;
    els.unlockBtn.textContent = isQuizRequired()
      ? "Save Answer to Sheet & Unlock for 3:00"
      : "Unlock Instagram for 3:00";
  }

  function updateStatementView() {
    const typed = state.lastValidStmt;
    let wrong = 0;
    for (let i = 0; i < charSpans.length; i += 1) {
      const sp = charSpans[i];
      if (i < typed.length) {
        if (typed[i] === state.statement[i]) {
          sp.className = "ch ok";
        } else {
          sp.className = "ch bad";
          wrong += 1;
        }
      } else if (i === typed.length) {
        sp.className = "ch cur";
      } else {
        sp.className = "ch";
      }
    }

    const totalWords = countWords(state.statement);
    const doneWords = countWords(typed.slice(0, typed.length)) > totalWords ? totalWords : countWords(typed);
    const pct = state.statement.length ? Math.min(100, (typed.length / state.statement.length) * 100) : 0;
    els.stmtBar.style.width = `${pct.toFixed(1)}%`;

    const done = isStatementDone();
    els.stmtInput.classList.toggle("done", done);
    if (done) {
      els.step1Pill.className = "pill pill-ok";
      els.step1Pill.textContent = "✓ Complete";
      hideMsg(els.stmtMsg);
    } else if (wrong > 0) {
      els.step1Pill.className = "pill pill-err";
      els.step1Pill.textContent = `${wrong} typo${wrong === 1 ? "" : "s"}`;
    } else {
      els.step1Pill.className = "pill";
      els.step1Pill.textContent = `${doneWords} / ${totalWords} words`;
    }

    const elapsed = state.stmtStartedAt ? Math.floor((Date.now() - state.stmtStartedAt) / 1000) : 0;
    els.stmtStats.textContent = `${formatMMSS(elapsed)} · Paste disabled`;
    updateUnlockButton();
  }

  function updateQuizView() {
    if (!isQuizConfigured()) {
      els.quizSection.classList.add("hidden");
      updateUnlockButton();
      return;
    }

    els.quizSection.classList.remove("hidden");
    els.quizRetryRow.style.display = state.quizLoadError ? "flex" : "none";

    if (state.quizLoading) {
      els.step2Pill.className = "pill";
      els.step2Pill.textContent = "Loading…";
      els.quizBody.classList.add("hidden");
      els.quizEmptyBox.classList.add("hidden");
      els.quizErrBox.classList.add("hidden");
      updateUnlockButton();
      return;
    }

    if (state.quizLoadError) {
      els.step2Pill.className = "pill pill-err";
      els.step2Pill.textContent = "Load failed";
      els.quizBody.classList.add("hidden");
      els.quizEmptyBox.classList.add("hidden");
      showMsg(els.quizErrBox, `Could not load Quiz Queue: ${state.quizLoadError}`, "err");
      updateUnlockButton();
      return;
    }

    els.quizErrBox.classList.add("hidden");

    if (state.quizQueueEmpty || !state.quizQuestion) {
      els.step2Pill.className = "pill pill-ok";
      els.step2Pill.textContent = "Queue cleared";
      els.quizBody.classList.add("hidden");
      els.quizEmptyBox.classList.remove("hidden");
      updateUnlockButton();
      return;
    }

    els.quizEmptyBox.classList.add("hidden");
    els.quizBody.classList.remove("hidden");

    const q = state.quizQuestion;
    els.qId.textContent = q.id || "Q";
    els.qStatus.textContent = q.status || "Queued";
    els.qBox.textContent = `Box ${q.box ?? 0}`;
    els.qDue.textContent = q.next_due ? `Due ${q.next_due}` : "No due date";
    els.qLeft.textContent = `${state.quizUnansweredCount} left`;
    els.qSource.textContent = [q.source, q.concept].filter(Boolean).join(" · ");
    els.qText.textContent = q.question || "";
    els.ansCell.textContent = q.row_number ? `Saves to cell E${q.row_number}` : "Saves to Column E";

    const w = countWords(state.lastValidAns);
    const c = countNonSpace(state.lastValidAns);
    const ready = w >= MIN_ANSWER_WORDS && c >= MIN_ANSWER_CHARS;
    els.ansStats.textContent = `${w} / ${MIN_ANSWER_WORDS}+ words · ${c} / ${MIN_ANSWER_CHARS}+ chars`;
    els.ansInput.classList.toggle("done", ready);
    els.step2Pill.className = ready ? "pill pill-ok" : "pill";
    els.step2Pill.textContent = ready ? `✓ Ready (${w}w)` : `${w} / ${MIN_ANSWER_WORDS}+ words`;
    updateUnlockButton();
  }

  async function loadQuizQuestion() {
    if (!isQuizConfigured()) {
      state.quizQuestion = null;
      state.quizLoadError = "";
      state.quizQueueEmpty = false;
      updateQuizView();
      return;
    }
    state.quizLoading = true;
    state.quizLoadError = "";
    updateQuizView();

    try {
      const resp = await postAppsScript(state.webhookUrl, state.webhookSecret, { action: "list" });
      if (!resp || !resp.ok) {
        throw new Error((resp && resp.error) || "Apps Script returned an error.");
      }
      const picked = pickNextQuestion(resp.rows || [], state.excludedIds);
      state.quizQuestion = picked.next;
      state.quizUnansweredCount = picked.unansweredCount;
      state.quizQueueEmpty = !picked.next;
      state.quizLoadError = "";
    } catch (err) {
      state.quizQuestion = null;
      state.quizLoadError = err.message || String(err);
    } finally {
      state.quizLoading = false;
      updateQuizView();
    }
  }

  function resetTypingFields() {
    state.lastValidStmt = "";
    state.stmtStartedAt = 0;
    state.stmtKeystrokes = 0;
    state.stmtMaxChunk = 1;
    els.stmtInput.value = "";
    hideMsg(els.stmtMsg);
    hideMsg(els.unlockMsg);
    updateStatementView();
  }

  function resetAnswerField() {
    state.lastValidAns = "";
    state.ansKeystrokes = 0;
    state.ansMaxChunk = 1;
    els.ansInput.value = "";
    hideMsg(els.quizMsg);
    updateQuizView();
  }

  async function enterLocked() {
    state.mode = "locked";
    setPageHidden(true);
    pauseAllMedia();
    els.settingsModal.classList.add("hidden");
    els.floatingPill.classList.add("hidden");
    els.overlay.classList.remove("hidden");
    els.sessionsPill.textContent = `${state.sessionsToday} today`;
    els.cfgUrl.value = state.webhookUrl;
    els.cfgSecret.value = state.webhookSecret;
    renderPassage();
    resetTypingFields();
    resetAnswerField();
    await loadQuizQuestion();
  }

  function enterUnlocked() {
    state.mode = "unlocked";
    setPageHidden(false);
    els.overlay.classList.add("hidden");
    els.floatingPill.classList.remove("hidden");
    updateUnlockedPill();
  }

  function updateUnlockedPill() {
    if (state.mode !== "unlocked") return;
    const remSec = Math.max(0, (state.unlockedUntil - Date.now()) / 1000);
    els.pillTime.textContent = formatMMSS(remSec);
    els.floatingPill.classList.toggle("low", remSec <= 30);
    if (remSec <= 0) {
      lockNow();
    }
  }

  async function lockNow() {
    state.unlockedUntil = 0;
    await storeSet(STORAGE_KEYS.unlockedUntil, 0);
    await enterLocked();
  }

  async function handleUnlockSubmit() {
    if (state.submitting) return;
    hideMsg(els.unlockMsg);

    if (!isStatementDone()) {
      showMsg(els.stmtMsg, "Finish typing the 100-word statement accurately first.", "err");
      return;
    }

    const elapsedSec = state.stmtStartedAt ? (Date.now() - state.stmtStartedAt) / 1000 : 0;
    if (elapsedSec < MIN_TYPING_SECONDS) {
      showMsg(
        els.stmtMsg,
        `Completed too quickly (${elapsedSec.toFixed(1)}s). Please type manually (at least ${MIN_TYPING_SECONDS}s).`,
        "err"
      );
      return;
    }
    if (state.stmtMaxChunk > 2 || state.stmtKeystrokes < Math.floor(state.statement.length * 0.85)) {
      showMsg(els.stmtMsg, "Manual typing required — please restart and type without pasting.", "err");
      return;
    }

    if (isQuizRequired()) {
      if (!isAnswerDone()) {
        showMsg(els.quizMsg, `Please type at least ${MIN_ANSWER_WORDS} words (${MIN_ANSWER_CHARS}+ chars).`, "err");
        return;
      }
      if (state.ansMaxChunk > 2 || state.ansKeystrokes < Math.floor(state.lastValidAns.trim().length * 0.7)) {
        showMsg(els.quizMsg, "Please type your quiz answer manually without pasting.", "err");
        return;
      }
    }

    state.submitting = true;
    els.unlockBtn.disabled = true;
    els.unlockBtn.textContent = isQuizRequired() ? "Saving answer to Sheet..." : "Unlocking...";

    try {
      if (isQuizRequired() && state.quizQuestion) {
        const qid = state.quizQuestion.id;
        const resp = await postAppsScript(state.webhookUrl, state.webhookSecret, {
          action: "submit_answer",
          question_id: qid,
          answer: state.lastValidAns.trim(),
        });

        if (resp && resp.already_answered) {
          state.excludedIds.add(qid);
          state.submitting = false;
          resetAnswerField();
          await loadQuizQuestion();
          showMsg(
            els.quizMsg,
            `${qid} already had an answer on the sheet — loaded the next question (your 100-word statement is preserved!).`,
            "warn"
          );
          updateUnlockButton();
          return;
        }

        if (!resp || !resp.ok) {
          throw new Error((resp && resp.error) || "Could not write answer to Google Sheet.");
        }

        state.excludedIds.add(qid);
        state.lastSavedBanner = `Saved ${qid} to ${resp.cell || "Column E"}`;
      }

      const today = todayYYYYMMDD();
      const savedDay = await storeGet(STORAGE_KEYS.sessionsDay, "");
      let count = savedDay === today ? Number(await storeGet(STORAGE_KEYS.sessionsCount, 0)) : 0;
      count += 1;
      state.sessionsToday = count;
      state.unlockedUntil = Date.now() + UNLOCK_DURATION_MS;

      await storeSet(STORAGE_KEYS.sessionsDay, today);
      await storeSet(STORAGE_KEYS.sessionsCount, count);
      await storeSet(STORAGE_KEYS.unlockedUntil, state.unlockedUntil);

      state.submitting = false;
      enterUnlocked();
    } catch (err) {
      state.submitting = false;
      showMsg(els.unlockMsg, err.message || "Could not save answer to Google Sheet.", "err");
      updateUnlockButton();
    }
  }

  function wireEvents() {
    // Anti-paste guards on Step 1
    els.passage.addEventListener("copy", (e) => {
      e.preventDefault();
      showMsg(els.stmtMsg, "Copying the statement is disabled — manual typing only.", "warn");
    });

    ["paste", "drop", "cut"].forEach((ev) => {
      els.stmtInput.addEventListener(ev, (e) => {
        e.preventDefault();
        showMsg(els.stmtMsg, "Paste & drag-drop are disabled — please type manually.", "warn");
      });
    });

    els.stmtInput.addEventListener("beforeinput", (e) => {
      const blocked = new Set([
        "insertFromPaste",
        "insertFromPasteAsQuotation",
        "insertFromDrop",
        "insertFromYank",
        "insertReplacementText",
      ]);
      if (blocked.has(e.inputType) || (typeof e.data === "string" && e.data.length > 2)) {
        e.preventDefault();
        showMsg(els.stmtMsg, "Manual typing only — paste and QuickType autofill are disabled.", "warn");
      }
    });

    els.stmtInput.addEventListener("input", () => {
      let nextVal = normalizeSmartPunctuation(els.stmtInput.value).replace(/[\r\n]+/g, " ");
      const delta = nextVal.length - state.lastValidStmt.length;
      if (delta > 2) {
        els.stmtInput.value = state.lastValidStmt;
        showMsg(els.stmtMsg, "Bulk insert blocked — please type manually.", "warn");
        return;
      }
      if (nextVal.length > state.statement.length) {
        nextVal = nextVal.slice(0, state.statement.length);
      }
      if (els.stmtInput.value !== nextVal) {
        els.stmtInput.value = nextVal;
      }
      if (!state.stmtStartedAt && state.lastValidStmt.length === 0 && nextVal.length > 0) {
        state.stmtStartedAt = Date.now();
      }
      if (delta > 0) {
        state.stmtKeystrokes += delta;
        state.stmtMaxChunk = Math.max(state.stmtMaxChunk, delta);
      }
      state.lastValidStmt = nextVal;
      updateStatementView();
    });

    els.resetStmtTypingBtn.addEventListener("click", resetTypingFields);

    // Anti-paste guards on Step 2 (Quiz answer)
    ["paste", "drop"].forEach((ev) => {
      els.ansInput.addEventListener(ev, (e) => {
        e.preventDefault();
        showMsg(els.quizMsg, "Paste is disabled — please type your quiz answer manually.", "warn");
      });
    });

    els.ansInput.addEventListener("beforeinput", (e) => {
      const blocked = new Set(["insertFromPaste", "insertFromPasteAsQuotation", "insertFromDrop", "insertFromYank"]);
      if (blocked.has(e.inputType) || (e.inputType !== "insertReplacementText" && typeof e.data === "string" && e.data.length > 2)) {
        e.preventDefault();
        showMsg(els.quizMsg, "Paste & bulk insertion are disabled — type your answer manually.", "warn");
      }
    });

    els.ansInput.addEventListener("input", () => {
      const nextVal = els.ansInput.value;
      const delta = nextVal.length - state.lastValidAns.length;
      if (delta > 2) {
        els.ansInput.value = state.lastValidAns;
        showMsg(els.quizMsg, "Bulk insertion blocked — type your answer manually.", "warn");
        return;
      }
      if (delta > 0) {
        state.ansKeystrokes += delta;
        state.ansMaxChunk = Math.max(state.ansMaxChunk, delta);
      }
      state.lastValidAns = nextVal;
      hideMsg(els.quizMsg);
      updateQuizView();
    });

    els.retryQuizBtn.addEventListener("click", loadQuizQuestion);
    els.unlockBtn.addEventListener("click", handleUnlockSubmit);

    // Sheet Setup Drawer
    els.toggleSheetSetupBtn.addEventListener("click", () => {
      els.sheetSetupDrawer.classList.toggle("hidden");
      hideMsg(els.cfgMsg);
    });

    els.saveSheetBtn.addEventListener("click", async () => {
      const url = els.cfgUrl.value.trim();
      const sec = els.cfgSecret.value.trim();
      if (!url.startsWith("https://") || !sec) {
        showMsg(els.cfgMsg, "Enter both a valid https:// Apps Script Web App URL and secret token.", "err");
        return;
      }
      state.webhookUrl = url;
      state.webhookSecret = sec;
      await storeSet(STORAGE_KEYS.webhookUrl, url);
      await storeSet(STORAGE_KEYS.webhookSecret, sec);
      showMsg(els.cfgMsg, "Saved! Loading Quiz Queue...", "ok");
      await loadQuizQuestion();
      if (!state.quizLoadError) {
        setTimeout(() => els.sheetSetupDrawer.classList.add("hidden"), 700);
      }
    });

    els.clearSheetBtn.addEventListener("click", async () => {
      state.webhookUrl = "";
      state.webhookSecret = "";
      els.cfgUrl.value = "";
      els.cfgSecret.value = "";
      await storeSet(STORAGE_KEYS.webhookUrl, "");
      await storeSet(STORAGE_KEYS.webhookSecret, "");
      showMsg(els.cfgMsg, "Disconnected Google Sheet — running 100-word statement only.", "warn");
      await loadQuizQuestion();
    });

    // Unlocked controls & unlock-only statement editor
    els.lockNowBtn.addEventListener("click", lockNow);

    els.openSettingsBtn.addEventListener("click", () => {
      if (state.mode !== "unlocked") return;
      els.customStmtInput.value = state.statement;
      const w = countWords(state.statement);
      els.customWordCount.textContent = `${w} / 100+ words`;
      els.customWordCount.className = w >= 100 ? "pill pill-ok" : "pill pill-warn";
      hideMsg(els.customStmtMsg);
      els.settingsModal.classList.remove("hidden");
    });

    els.closeSettingsBtn.addEventListener("click", () => {
      els.settingsModal.classList.add("hidden");
    });

    els.customStmtInput.addEventListener("input", () => {
      const w = countWords(els.customStmtInput.value);
      els.customWordCount.textContent = `${w} / 100+ words`;
      els.customWordCount.className = w >= 100 ? "pill pill-ok" : "pill pill-warn";
    });

    els.saveCustomStmtBtn.addEventListener("click", async () => {
      if (state.mode !== "unlocked") return;
      try {
        const validated = validateCustomStatement(els.customStmtInput.value);
        state.statement = validated;
        await storeSet(STORAGE_KEYS.statement, validated);
        els.customStmtInput.value = validated;
        showMsg(els.customStmtMsg, `Saved ${countWords(validated)}-word statement for next lock!`, "ok");
      } catch (err) {
        showMsg(els.customStmtMsg, err.message || "Invalid statement.", "err");
      }
    });

    els.resetDefaultStmtBtn.addEventListener("click", async () => {
      if (state.mode !== "unlocked") return;
      state.statement = DEFAULT_STATEMENT;
      await storeSet(STORAGE_KEYS.statement, DEFAULT_STATEMENT);
      els.customStmtInput.value = DEFAULT_STATEMENT;
      els.customWordCount.textContent = "100 / 100+ words";
      els.customWordCount.className = "pill pill-ok";
      showMsg(els.customStmtMsg, "Restored default 100-word statement.", "ok");
    });
  }

  async function init() {
    const [savedUntil, savedStmt, savedUrl, savedSec, savedDay, savedCount] = await Promise.all([
      storeGet(STORAGE_KEYS.unlockedUntil, 0),
      storeGet(STORAGE_KEYS.statement, DEFAULT_STATEMENT),
      storeGet(STORAGE_KEYS.webhookUrl, ""),
      storeGet(STORAGE_KEYS.webhookSecret, ""),
      storeGet(STORAGE_KEYS.sessionsDay, ""),
      storeGet(STORAGE_KEYS.sessionsCount, 0),
    ]);

    state.unlockedUntil = Number(savedUntil || 0);
    state.statement = typeof savedStmt === "string" && countWords(savedStmt) >= 100 ? savedStmt : DEFAULT_STATEMENT;
    state.webhookUrl = String(savedUrl || "");
    state.webhookSecret = String(savedSec || "");
    state.sessionsToday = savedDay === todayYYYYMMDD() ? Number(savedCount || 0) : 0;

    const mount = async () => {
      buildUI();
      if (Date.now() < state.unlockedUntil) {
        enterUnlocked();
      } else {
        await enterLocked();
      }
    };

    if (document.body) {
      await mount();
    } else {
      document.addEventListener("DOMContentLoaded", () => {
        mount();
      }, { once: true });
    }

    // Watchdog: keep timer accurate, sync across tabs, re-attach if SPA replaces body, pause media when locked
    setInterval(async () => {
      if (hostEl && !hostEl.isConnected && document.body) {
        document.body.appendChild(hostEl);
      }
      const latestUntil = Number(await storeGet(STORAGE_KEYS.unlockedUntil, 0));
      state.unlockedUntil = latestUntil;

      if (state.mode === "unlocked") {
        updateUnlockedPill();
      } else {
        pauseAllMedia();
        updateStatementView();
        // If unlocked in another tab, honor it automatically
        if (Date.now() < state.unlockedUntil) {
          enterUnlocked();
        }
      }
    }, 500);
  }

  init();
})();
