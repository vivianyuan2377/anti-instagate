(() => {
  "use strict";

  const params = new URLSearchParams(window.location.search);
  const nextUrl = params.get("next") || "https://www.instagram.com/";

  // Shared DOM
  const lockedView = document.getElementById("lockedView");
  const unlockedView = document.getElementById("unlockedView");
  const statusPill = document.getElementById("statusPill");
  const statusLabel = document.getElementById("statusLabel");
  const sessionsBadge = document.getElementById("sessionsBadge");
  const durationLabel = document.getElementById("durationLabel");
  const modeBadge = document.getElementById("modeBadge");

  // Step 1: 100-word statement DOM
  const step1Pill = document.getElementById("step1Pill");
  const typingStage = document.getElementById("typingStage");
  const focusOverlay = document.getElementById("focusOverlay");
  const statementDisplay = document.getElementById("statementDisplay");
  const typingInput = document.getElementById("typingInput");
  const wordProgress = document.getElementById("wordProgress");
  const accuracyValue = document.getElementById("accuracyValue");
  const wpmValue = document.getElementById("wpmValue");
  const elapsedValue = document.getElementById("elapsedValue");
  const typingProgressBar = document.getElementById("typingProgressBar");
  const typingFeedback = document.getElementById("typingFeedback");
  const restartBtn = document.getElementById("restartBtn");

  // Step 2: Quiz Queue DOM
  const quizSection = document.getElementById("quizSection");
  const step2Pill = document.getElementById("step2Pill");
  const sheetLink = document.getElementById("sheetLink");
  const quizSetupNotice = document.getElementById("quizSetupNotice");
  const quizLoadErrorBox = document.getElementById("quizLoadErrorBox");
  const quizLoadErrorText = document.getElementById("quizLoadErrorText");
  const retryQuizBtn = document.getElementById("retryQuizBtn");
  const quizEmptyBox = document.getElementById("quizEmptyBox");
  const quizQuestionBox = document.getElementById("quizQuestionBox");
  const quizIdBadge = document.getElementById("quizIdBadge");
  const quizStatusBadge = document.getElementById("quizStatusBadge");
  const quizBoxBadge = document.getElementById("quizBoxBadge");
  const quizDueBadge = document.getElementById("quizDueBadge");
  const quizQueueCountBadge = document.getElementById("quizQueueCountBadge");
  const quizSourceLine = document.getElementById("quizSourceLine");
  const quizQuestionText = document.getElementById("quizQuestionText");
  const quizAnswerInput = document.getElementById("quizAnswerInput");
  const answerProgressText = document.getElementById("answerProgressText");
  const answerTargetCell = document.getElementById("answerTargetCell");
  const quizFeedback = document.getElementById("quizFeedback");

  const submitReadinessHint = document.getElementById("submitReadinessHint");
  const unlockBtn = document.getElementById("unlockBtn");

  // Unlocked View DOM
  const countdownClock = document.getElementById("countdownClock");
  const countdownBar = document.getElementById("countdownBar");
  const lastWriteBanner = document.getElementById("lastWriteBanner");
  const openInstagramBtn = document.getElementById("openInstagramBtn");
  const lockNowBtn = document.getElementById("lockNowBtn");
  const statementEditor = document.getElementById("statementEditor");
  const editorWordCount = document.getElementById("editorWordCount");
  const editorFeedback = document.getElementById("editorFeedback");
  const saveStatementBtn = document.getElementById("saveStatementBtn");
  const resetStatementBtn = document.getElementById("resetStatementBtn");

  // Runtime state
  let currentMode = null; // "locked" | "unlocked"
  let statement = "";
  let totalWords = 100;
  let challengeId = "";
  let challengeIssuedAt = 0;
  let unlockDurationSeconds = 180;
  let unlockedUntilMs = 0;

  // Step 1 telemetry
  let lastValidValue = "";
  let typingStartedAt = 0;
  let keystrokeCount = 0;
  let totalTypedChars = 0;
  let totalErrorChars = 0;
  let maxChunkSize = 1;
  let charSpans = [];
  let statementJustCompleted = false;

  // Step 2 Quiz state & telemetry
  let quizEnabled = true;
  let quizRequired = false;
  let quizQuestion = null;
  let quizUnansweredCount = 0;
  let quizQueueEmpty = false;
  let quizLoadError = "";
  let quizWriteConfigured = false;
  let minAnswerWords = 10;
  let minAnswerChars = 40;
  let lastValidAnswer = "";
  let answerKeystrokeCount = 0;
  let answerMaxChunkSize = 1;

  let submittingUnlock = false;
  let editorDirty = false;
  let feedbackTimers = new Map();

  function formatMMSS(totalSeconds) {
    const secs = Math.max(0, Math.ceil(totalSeconds));
    const m = Math.floor(secs / 60);
    const s = secs % 60;
    return `${m}:${String(s).padStart(2, "0")}`;
  }

  function formatDurationWords(seconds) {
    const mins = seconds / 60;
    if (Number.isInteger(mins)) {
      return mins === 1 ? "1 minute" : `${mins} minutes`;
    }
    return `${Math.round(seconds)} seconds`;
  }

  function countWords(text) {
    const trimmed = (text || "").trim();
    return trimmed ? trimmed.split(/\s+/).length : 0;
  }

  function countNonSpaceChars(text) {
    return (text || "").replace(/\s+/g, "").length;
  }

  function showFeedback(el, message, kind = "warn", autoHideMs = 0) {
    el.textContent = message;
    el.className = `feedback ${kind}`;
    const existing = feedbackTimers.get(el);
    if (existing) {
      clearTimeout(existing);
      feedbackTimers.delete(el);
    }
    if (autoHideMs > 0) {
      const timer = setTimeout(() => {
        el.classList.add("hidden");
        feedbackTimers.delete(el);
      }, autoHideMs);
      feedbackTimers.set(el, timer);
    }
  }

  function hideFeedback(el) {
    el.classList.add("hidden");
  }

  function shakeEl(el) {
    el.classList.remove("shake");
    void el.offsetWidth;
    el.classList.add("shake");
  }

  function focusTypingInput() {
    if (currentMode !== "locked") return;
    typingInput.focus({ preventScroll: true });
    const end = typingInput.value.length;
    typingInput.setSelectionRange(end, end);
    typingStage.classList.add("focused");
    focusOverlay.classList.add("hidden");
  }

  function renderStatementSpans(text) {
    statementDisplay.textContent = "";
    charSpans = [];
    const frag = document.createDocumentFragment();
    for (let i = 0; i < text.length; i += 1) {
      const span = document.createElement("span");
      span.className = "ch";
      span.textContent = text[i];
      frag.appendChild(span);
      charSpans.push(span);
    }
    statementDisplay.appendChild(frag);
    updateTypingDisplay();
  }

  function resetTypingProgress() {
    lastValidValue = "";
    typingInput.value = "";
    typingStartedAt = 0;
    keystrokeCount = 0;
    totalTypedChars = 0;
    totalErrorChars = 0;
    maxChunkSize = 1;
    statementJustCompleted = false;
    submittingUnlock = false;
    hideFeedback(typingFeedback);
    updateTypingDisplay();
    focusTypingInput();
  }

  function resetQuizAnswer() {
    lastValidAnswer = "";
    quizAnswerInput.value = "";
    answerKeystrokeCount = 0;
    answerMaxChunkSize = 1;
    hideFeedback(quizFeedback);
    updateQuizReadiness();
  }

  function countCorrectWords(typed, target) {
    if (!typed) return 0;
    const targetWords = target.split(" ");
    let idx = 0;
    let completed = 0;
    for (let w = 0; w < targetWords.length; w += 1) {
      const word = targetWords[w];
      const end = idx + word.length;
      const needsTrailingSpace = w < targetWords.length - 1;
      const requiredEnd = needsTrailingSpace ? end + 1 : end;
      if (typed.length < requiredEnd) break;
      const expectedSlice = needsTrailingSpace ? `${word} ` : word;
      if (typed.slice(idx, requiredEnd) === expectedSlice) {
        completed += 1;
      }
      idx = requiredEnd;
    }
    return completed;
  }

  function isStatementComplete() {
    return statement.length > 0 && typingInput.value === statement;
  }

  function isQuizReady() {
    if (!quizRequired) return true;
    if (quizLoadError || !quizQuestion) return false;
    const ans = quizAnswerInput.value.trim();
    return countWords(ans) >= minAnswerWords && countNonSpaceChars(ans) >= minAnswerChars;
  }

  function updateSubmitReadiness() {
    const stmtDone = isStatementComplete();
    const quizDone = isQuizReady();
    const durStr = formatMMSS(unlockDurationSeconds);

    if (submittingUnlock) {
      unlockBtn.disabled = true;
      return;
    }

    if (quizRequired) {
      unlockBtn.textContent = `Save Answer & Unlock for ${durStr}`;
    } else {
      unlockBtn.textContent = `Unlock for ${durStr}`;
    }

    unlockBtn.disabled = !(stmtDone && quizDone);

    if (stmtDone && quizDone) {
      submitReadinessHint.textContent = quizRequired
        ? `Ready! Click to save your ${quizQuestion.id} answer to Column E and unlock for ${durStr}.`
        : `Ready! Click to unlock Instagram for ${durStr}.`;
    } else if (!stmtDone && quizRequired && quizDone) {
      submitReadinessHint.textContent = "Step 2 ready — finish typing your 100-word statement in Step 1.";
    } else if (stmtDone && quizRequired && !quizDone) {
      submitReadinessHint.textContent = quizLoadError
        ? "Step 1 complete — retry loading your Quiz Queue question in Step 2."
        : "Step 1 complete — now type your Quiz Queue answer in Step 2.";
    } else if (quizRequired) {
      submitReadinessHint.textContent = "Complete Step 1 (100-word statement) and Step 2 (Quiz Queue answer).";
    } else {
      submitReadinessHint.textContent = "Finish typing your 100-word statement to unlock.";
    }
  }

  function updateQuizReadiness() {
    if (!quizEnabled) {
      quizSection.classList.add("hidden");
      updateSubmitReadiness();
      return;
    }
    quizSection.classList.remove("hidden");
    quizSetupNotice.classList.toggle("hidden", !quizRequired || quizWriteConfigured);

    if (quizLoadError) {
      quizLoadErrorBox.classList.remove("hidden");
      quizLoadErrorText.textContent = `Could not load Quiz Queue: ${quizLoadError}`;
      quizEmptyBox.classList.add("hidden");
      quizQuestionBox.classList.add("hidden");
      step2Pill.className = "pill pill-locked";
      step2Pill.textContent = "Load failed";
      updateSubmitReadiness();
      return;
    }

    quizLoadErrorBox.classList.add("hidden");

    if (quizQueueEmpty || !quizQuestion) {
      quizEmptyBox.classList.remove("hidden");
      quizQuestionBox.classList.add("hidden");
      step2Pill.className = "pill pill-ok";
      step2Pill.textContent = "Queue cleared";
      updateSubmitReadiness();
      return;
    }

    quizEmptyBox.classList.add("hidden");
    quizQuestionBox.classList.remove("hidden");

    const words = countWords(quizAnswerInput.value);
    const chars = countNonSpaceChars(quizAnswerInput.value);
    const ready = words >= minAnswerWords && chars >= minAnswerChars;

    answerProgressText.textContent = `${words} / ${minAnswerWords}+ words · ${chars} / ${minAnswerChars}+ chars`;
    quizAnswerInput.classList.toggle("ready", ready);

    if (ready) {
      step2Pill.className = "pill pill-ok";
      step2Pill.textContent = `✓ Ready (${words} words)`;
    } else {
      step2Pill.className = "pill pill-muted";
      step2Pill.textContent = `${words} / ${minAnswerWords}+ words`;
    }

    updateSubmitReadiness();
  }

  function renderQuizQuestion(question, unansweredCount) {
    quizQuestion = question;
    quizUnansweredCount = unansweredCount || 0;
    if (!question) {
      updateQuizReadiness();
      return;
    }

    quizIdBadge.textContent = question.id || "Q";
    quizStatusBadge.textContent = question.status || "Queued";
    quizBoxBadge.textContent = `Box ${question.box ?? 0}`;
    quizDueBadge.textContent = question.next_due ? `Due ${question.next_due}` : "No due date";
    quizQueueCountBadge.textContent = `${quizUnansweredCount} unanswered in queue`;

    const parts = [];
    if (question.source) parts.push(question.source);
    if (question.concept) parts.push(question.concept);
    quizSourceLine.textContent = parts.join(" · ");
    quizQuestionText.textContent = question.question || "";
    answerTargetCell.textContent = question.row_number
      ? `Will save to Quiz Queue → cell E${question.row_number} (${question.id})`
      : `Will save to Quiz Queue → Column E (${question.id})`;

    updateQuizReadiness();
  }

  function updateTypingDisplay() {
    const typed = typingInput.value;
    let wrongCount = 0;

    for (let i = 0; i < charSpans.length; i += 1) {
      const span = charSpans[i];
      if (i < typed.length) {
        if (typed[i] === statement[i]) {
          span.className = "ch correct";
        } else {
          span.className = "ch wrong";
          wrongCount += 1;
        }
      } else if (i === typed.length) {
        span.className = "ch current";
      } else {
        span.className = "ch";
      }
    }

    const exactMatch = isStatementComplete();
    typingStage.classList.toggle("has-error", wrongCount > 0);
    typingStage.classList.toggle("complete", exactMatch);

    const doneWords = countCorrectWords(typed, statement);
    wordProgress.textContent = `${doneWords} / ${totalWords}`;

    if (exactMatch) {
      step1Pill.className = "pill pill-ok";
      step1Pill.textContent = "✓ Statement complete";
    } else {
      step1Pill.className = "pill pill-muted";
      step1Pill.textContent = `${doneWords} / ${totalWords} words`;
    }

    const pct = statement.length > 0 ? Math.min(100, (typed.length / statement.length) * 100) : 0;
    typingProgressBar.style.width = `${pct.toFixed(1)}%`;

    if (totalTypedChars > 0) {
      const acc = Math.max(0, Math.round(((totalTypedChars - totalErrorChars) / totalTypedChars) * 100));
      accuracyValue.textContent = `${acc}%`;
    } else {
      accuracyValue.textContent = "100%";
    }

    updateClockMetrics();

    if (typed.length >= statement.length && wrongCount > 0) {
      const noun = wrongCount === 1 ? "typo" : "typos";
      showFeedback(
        typingFeedback,
        `Almost there — fix the ${wrongCount} highlighted ${noun} above to complete Step 1.`,
        "error"
      );
    } else if (wrongCount === 0 && typingFeedback.classList.contains("error")) {
      hideFeedback(typingFeedback);
    }

    if (exactMatch && !statementJustCompleted) {
      statementJustCompleted = true;
      if (quizRequired && !isQuizReady() && quizQuestion) {
        showFeedback(
          typingFeedback,
          "✓ Step 1 complete! Now type your answer to the Quiz Queue question below.",
          "success"
        );
        setTimeout(() => {
          quizAnswerInput.focus();
          quizQuestionBox.scrollIntoView({ behavior: "smooth", block: "nearest" });
        }, 120);
      } else if (!quizRequired && !submittingUnlock) {
        submitUnlock();
      }
    } else if (!exactMatch) {
      statementJustCompleted = false;
    }

    updateSubmitReadiness();
  }

  function updateClockMetrics() {
    if (!typingStartedAt || currentMode !== "locked") {
      elapsedValue.textContent = "0:00";
      wpmValue.textContent = "—";
      return;
    }
    const elapsedSec = Math.max(0, (Date.now() - typingStartedAt) / 1000);
    elapsedValue.textContent = formatMMSS(Math.floor(elapsedSec));
    const typedLen = typingInput.value.length;
    if (elapsedSec >= 2 && typedLen >= 5) {
      const wpm = Math.round((typedLen / 5) / (elapsedSec / 60));
      wpmValue.textContent = `${wpm} WPM`;
    } else {
      wpmValue.textContent = "—";
    }
  }

  async function fetchFreshChallenge(preserveStatement = false) {
    step2Pill.className = "pill pill-muted";
    step2Pill.textContent = "Loading…";
    const res = await fetch("/api/challenge", { cache: "no-store" });
    if (!res.ok) throw new Error("Failed to load challenge.");
    const data = await res.json();

    challengeId = data.challenge_id;
    challengeIssuedAt = Date.now();
    statement = data.statement;
    totalWords = data.word_count;

    quizEnabled = Boolean(data.quiz_enabled);
    quizRequired = Boolean(data.quiz_required);
    quizQueueEmpty = Boolean(data.quiz_queue_empty);
    quizLoadError = data.quiz_load_error || "";
    quizWriteConfigured = Boolean(data.quiz_write_configured);
    minAnswerWords = data.quiz_min_answer_words || 10;
    minAnswerChars = data.quiz_min_answer_chars || 40;
    if (data.quiz_sheet_url) {
      sheetLink.href = data.quiz_sheet_url;
      sheetLink.classList.remove("hidden");
    } else {
      sheetLink.classList.add("hidden");
    }

    if (!preserveStatement) {
      renderStatementSpans(statement);
      resetTypingProgress();
    } else {
      updateTypingDisplay();
    }

    resetQuizAnswer();
    renderQuizQuestion(data.quiz_question || null, data.quiz_unanswered_count || 0);
  }

  async function submitUnlock() {
    if (submittingUnlock) return;
    if (!isStatementComplete()) {
      showFeedback(typingFeedback, "Finish typing the 100-word statement accurately first.", "error");
      shakeEl(typingStage);
      return;
    }
    if (quizRequired && !isQuizReady()) {
      showFeedback(
        quizFeedback,
        `Please type at least ${minAnswerWords} words (${minAnswerChars}+ chars) for ${quizQuestion.id}.`,
        "error"
      );
      shakeEl(quizAnswerInput);
      quizAnswerInput.focus();
      return;
    }

    submittingUnlock = true;
    unlockBtn.disabled = true;
    unlockBtn.textContent = quizRequired ? "Saving answer to Sheet..." : "Unlocking...";
    hideFeedback(quizFeedback);

    try {
      const res = await fetch("/api/unlock", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          challenge_id: challengeId,
          typed_text: typingInput.value,
          keystroke_count: keystrokeCount,
          max_chunk_size: maxChunkSize,
          quiz_answer: quizAnswerInput.value,
          answer_keystroke_count: answerKeystrokeCount,
          answer_max_chunk_size: answerMaxChunkSize,
          next: nextUrl,
        }),
      });
      const data = await res.json();

      // If someone already answered this row directly on Google Sheets, swap in the next question
      // while preserving their completed 100-word statement!
      if (res.status === 409 && data.already_answered) {
        submittingUnlock = false;
        quizRequired = Boolean(data.quiz_required);
        quizQueueEmpty = Boolean(data.quiz_queue_empty);
        resetQuizAnswer();
        renderQuizQuestion(data.quiz_question || null, data.quiz_unanswered_count || 0);
        showFeedback(quizFeedback, data.error, "warn");
        updateSubmitReadiness();
        return;
      }

      if (!res.ok || !data.ok) {
        submittingUnlock = false;
        if (data.quiz_error) {
          quizWriteConfigured = Boolean(data.write_configured);
          updateQuizReadiness();
          showFeedback(quizFeedback, data.error || "Could not write answer to Google Sheet.", "error");
          shakeEl(quizAnswerInput);
        } else {
          showFeedback(typingFeedback, data.error || "Could not unlock yet.", "error");
          shakeEl(typingStage);
        }
        updateSubmitReadiness();
        return;
      }

      unlockedUntilMs = data.unlocked_until_ms || Date.now() + unlockDurationSeconds * 1000;
      const target = data.next || "https://www.instagram.com/";
      const savedMsg = data.sheet_write
        ? `Saved ${data.sheet_write.question_id} to ${data.sheet_write.cell} & unlocked for ${formatDurationWords(unlockDurationSeconds)}!`
        : `Unlocked for ${formatDurationWords(unlockDurationSeconds)}!`;
      showFeedback(quizRequired ? quizFeedback : typingFeedback, savedMsg, "success");

      if (params.has("next")) {
        setTimeout(() => {
          window.location.replace(target);
        }, 550);
      } else {
        await syncStatus();
      }
    } catch (_) {
      submittingUnlock = false;
      showFeedback(typingFeedback, "Local gate server unreachable. Is Instagram Gate running?", "error");
      updateSubmitReadiness();
    }
  }

  function enterLockedMode(statusData) {
    const switching = currentMode !== "locked";
    currentMode = "locked";
    lockedView.classList.remove("hidden");
    unlockedView.classList.add("hidden");

    statusPill.className = "pill pill-locked";
    statusLabel.textContent = "Locked";
    durationLabel.textContent = formatDurationWords(statusData.unlock_duration_seconds);

    if (statusData.quiz) {
      quizWriteConfigured = Boolean(statusData.quiz.write_configured);
      if (statusData.quiz.sheet_url) {
        sheetLink.href = statusData.quiz.sheet_url;
        sheetLink.classList.remove("hidden");
      } else {
        sheetLink.classList.add("hidden");
      }
      quizSetupNotice.classList.toggle("hidden", !quizRequired || quizWriteConfigured);
    }

    if (switching || !challengeId || statement !== statusData.statement) {
      fetchFreshChallenge(false).catch(() => {
        showFeedback(typingFeedback, "Could not load challenge from local server.", "error");
      });
    }
  }

  function enterUnlockedMode(statusData) {
    const switching = currentMode !== "unlocked";
    currentMode = "unlocked";
    lockedView.classList.add("hidden");
    unlockedView.classList.remove("hidden");

    unlockedUntilMs = statusData.unlocked_until_ms || Date.now() + statusData.remaining_seconds * 1000;
    openInstagramBtn.href = nextUrl.startsWith("https://") ? nextUrl : "https://www.instagram.com/";

    const lastWrite = statusData.quiz && statusData.quiz.last_write;
    if (lastWrite && lastWrite.question_id) {
      lastWriteBanner.textContent = `✓ Saved your answer for ${lastWrite.question_id} to Quiz Queue (${lastWrite.cell || "Column E"})`;
      lastWriteBanner.classList.remove("hidden");
    } else {
      lastWriteBanner.classList.add("hidden");
    }

    if (switching || !editorDirty) {
      statementEditor.value = statusData.statement;
      updateEditorWordBadge();
    }
    updateUnlockedCountdown();
  }

  function updateUnlockedCountdown() {
    if (currentMode !== "unlocked") return;
    const remainingSec = Math.max(0, (unlockedUntilMs - Date.now()) / 1000);
    const formatted = formatMMSS(remainingSec);
    countdownClock.textContent = formatted;
    statusPill.className = "pill pill-unlocked";
    statusLabel.textContent = `Unlocked · ${formatted}`;
    document.title = `${formatted} — Instagram Gate`;

    const pct = Math.max(0, Math.min(100, (remainingSec / unlockDurationSeconds) * 100));
    countdownBar.style.width = `${pct.toFixed(1)}%`;
    countdownBar.classList.toggle("low", remainingSec <= 30);

    if (remainingSec <= 0) {
      document.title = "Locked — Instagram Gate";
      syncStatus();
    }
  }

  async function syncStatus() {
    try {
      const res = await fetch("/api/status", { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      unlockDurationSeconds = data.unlock_duration_seconds || 180;

      const sCount = data.sessions_today || 0;
      sessionsBadge.textContent = sCount === 1 ? "1 session today" : `${sCount} sessions today`;
      modeBadge.textContent = data.ca_enabled
        ? "In-tab redirect active (Chrome, Safari, Incognito & Private)"
        : "System proxy active (fallback popup mode)";

      if (data.locked) {
        document.title = "Locked — Instagram Gate";
        enterLockedMode(data);
      } else {
        enterUnlockedMode(data);
      }
    } catch (_) {
      modeBadge.textContent = "Disconnected from local server (127.0.0.1:8765)";
    }
  }

  // --- Anti-paste guards for Step 1 (100-word statement) ---

  function rejectStatementCheat(reason) {
    showFeedback(typingFeedback, reason, "warn", 3200);
    shakeEl(typingStage);
  }

  statementDisplay.addEventListener("copy", (e) => {
    e.preventDefault();
    rejectStatementCheat("Copying the statement is disabled — manual typing only.");
  });

  typingInput.addEventListener("paste", (e) => {
    e.preventDefault();
    rejectStatementCheat("Paste is disabled — please type the 100-word statement manually.");
  });

  typingInput.addEventListener("drop", (e) => {
    e.preventDefault();
    rejectStatementCheat("Drag-and-drop is disabled — manual typing only.");
  });

  typingInput.addEventListener("cut", (e) => {
    e.preventDefault();
  });

  typingInput.addEventListener("beforeinput", (e) => {
    const blockedTypes = new Set([
      "insertFromPaste",
      "insertFromPasteAsQuotation",
      "insertFromDrop",
      "insertFromYank",
      "insertReplacementText",
    ]);
    if (blockedTypes.has(e.inputType)) {
      e.preventDefault();
      rejectStatementCheat("Manual typing only — paste, autofill, and text replacement are disabled.");
      return;
    }
    if (typeof e.data === "string" && e.data.length > 2) {
      e.preventDefault();
      rejectStatementCheat("Bulk insertion blocked — please type one character at a time.");
    }
  });

  typingInput.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      e.preventDefault();
      resetTypingProgress();
      return;
    }
    if (e.key === "Tab") {
      e.preventDefault();
      if (quizRequired && quizQuestion) {
        quizAnswerInput.focus();
      }
      return;
    }
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "v") {
      e.preventDefault();
      rejectStatementCheat("Paste is disabled — please type manually.");
      return;
    }
    if (e.key === "Enter") {
      e.preventDefault();
      if (isStatementComplete() && isQuizReady() && !submittingUnlock) {
        submitUnlock();
      } else if (isStatementComplete() && quizRequired && quizQuestion) {
        quizAnswerInput.focus();
      }
      return;
    }
    if (["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End"].includes(e.key)) {
      e.preventDefault();
      const end = typingInput.value.length;
      typingInput.setSelectionRange(end, end);
    }
  });

  typingInput.addEventListener("input", () => {
    let nextVal = typingInput.value.replace(/[\r\n]+/g, " ");
    if (nextVal !== typingInput.value) {
      typingInput.value = nextVal;
    }

    const delta = nextVal.length - lastValidValue.length;
    if (delta > 2) {
      typingInput.value = lastValidValue;
      const end = lastValidValue.length;
      typingInput.setSelectionRange(end, end);
      rejectStatementCheat("Bulk text insertion detected and reverted — please type manually.");
      return;
    }

    if (nextVal.length > statement.length) {
      nextVal = nextVal.slice(0, statement.length);
      typingInput.value = nextVal;
    }

    if (!typingStartedAt && lastValidValue.length === 0 && nextVal.length > 0) {
      typingStartedAt = Date.now();
    }

    if (delta > 0) {
      keystrokeCount += delta;
      maxChunkSize = Math.max(maxChunkSize, delta);
      totalTypedChars += delta;
      for (let i = lastValidValue.length; i < nextVal.length; i += 1) {
        if (nextVal[i] !== statement[i]) {
          totalErrorChars += 1;
        }
      }
    }

    lastValidValue = nextVal;
    updateTypingDisplay();
  });

  typingStage.addEventListener("click", focusTypingInput);
  typingStage.addEventListener("focus", focusTypingInput);

  typingInput.addEventListener("focus", () => {
    typingStage.classList.add("focused");
    focusOverlay.classList.add("hidden");
  });

  typingInput.addEventListener("blur", () => {
    typingStage.classList.remove("focused");
    if (currentMode === "locked" && !isStatementComplete()) {
      focusOverlay.classList.remove("hidden");
    }
  });

  // --- Anti-paste guards for Step 2 (Quiz Queue answer box) ---

  function rejectAnswerCheat(reason) {
    showFeedback(quizFeedback, reason, "warn", 3200);
    shakeEl(quizAnswerInput);
  }

  quizAnswerInput.addEventListener("paste", (e) => {
    e.preventDefault();
    rejectAnswerCheat("Paste is disabled — please type your quiz answer in your own words.");
  });

  quizAnswerInput.addEventListener("drop", (e) => {
    e.preventDefault();
    rejectAnswerCheat("Drag-and-drop is disabled — please type your quiz answer manually.");
  });

  quizAnswerInput.addEventListener("beforeinput", (e) => {
    const blockedTypes = new Set([
      "insertFromPaste",
      "insertFromPasteAsQuotation",
      "insertFromDrop",
      "insertFromYank",
    ]);
    if (blockedTypes.has(e.inputType)) {
      e.preventDefault();
      rejectAnswerCheat("Paste is disabled — please type your quiz answer manually.");
      return;
    }
    if (e.inputType !== "insertReplacementText" && typeof e.data === "string" && e.data.length > 2) {
      e.preventDefault();
      rejectAnswerCheat("Bulk insertion blocked — please type your answer manually.");
    }
  });

  quizAnswerInput.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "v") {
      e.preventDefault();
      rejectAnswerCheat("Paste is disabled — please type your answer manually.");
    }
    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
      if (isStatementComplete() && isQuizReady() && !submittingUnlock) {
        e.preventDefault();
        submitUnlock();
      }
    }
  });

  quizAnswerInput.addEventListener("input", () => {
    const nextVal = quizAnswerInput.value;
    const delta = nextVal.length - lastValidAnswer.length;

    if (delta > 2) {
      quizAnswerInput.value = lastValidAnswer;
      rejectAnswerCheat("Bulk insertion detected and reverted — please type your answer manually.");
      return;
    }

    if (delta > 0) {
      answerKeystrokeCount += delta;
      answerMaxChunkSize = Math.max(answerMaxChunkSize, delta);
    }

    lastValidAnswer = nextVal;
    hideFeedback(quizFeedback);
    updateQuizReadiness();
  });

  // Auto-focus Step 1 ONLY if the user starts typing outside any form control
  document.addEventListener("keydown", (e) => {
    if (currentMode !== "locked") return;
    if (isStatementComplete()) return;
    const active = document.activeElement;
    if (active && ["TEXTAREA", "INPUT", "BUTTON", "A"].includes(active.tagName)) return;
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key.length === 1 || e.key === "Backspace") {
      focusTypingInput();
    }
  });

  restartBtn.addEventListener("click", resetTypingProgress);
  retryQuizBtn.addEventListener("click", () => {
    fetchFreshChallenge(isStatementComplete()).catch(() => {
      showFeedback(quizFeedback, "Still unable to reach local gate server.", "error");
    });
  });
  unlockBtn.addEventListener("click", submitUnlock);

  // --- Unlocked mode controls & statement customizer ---

  lockNowBtn.addEventListener("click", async () => {
    lockNowBtn.disabled = true;
    try {
      await fetch("/api/lock", { method: "POST" });
      editorDirty = false;
      await syncStatus();
    } finally {
      lockNowBtn.disabled = false;
    }
  });

  function updateEditorWordBadge() {
    const words = countWords(statementEditor.value);
    editorWordCount.textContent = `${words} / 100+ words`;
    editorWordCount.className = words >= 100 ? "pill pill-ok" : "pill pill-warn";
  }

  statementEditor.addEventListener("input", () => {
    editorDirty = true;
    updateEditorWordBadge();
    hideFeedback(editorFeedback);
  });

  saveStatementBtn.addEventListener("click", async () => {
    saveStatementBtn.disabled = true;
    try {
      const res = await fetch("/api/statement", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ statement: statementEditor.value }),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) {
        showFeedback(editorFeedback, data.error || "Could not save statement.", "error");
        return;
      }
      statementEditor.value = data.statement;
      editorDirty = false;
      updateEditorWordBadge();
      showFeedback(
        editorFeedback,
        `Saved! Your updated ${data.word_count}-word statement will apply next time Instagram locks.`,
        "success"
      );
    } catch (_) {
      showFeedback(editorFeedback, "Could not reach local gate server.", "error");
    } finally {
      saveStatementBtn.disabled = false;
    }
  });

  resetStatementBtn.addEventListener("click", async () => {
    resetStatementBtn.disabled = true;
    try {
      const res = await fetch("/api/statement/reset", { method: "POST" });
      const data = await res.json();
      if (!res.ok || !data.ok) {
        showFeedback(editorFeedback, data.error || "Could not reset statement.", "error");
        return;
      }
      statementEditor.value = data.statement;
      editorDirty = false;
      updateEditorWordBadge();
      showFeedback(editorFeedback, "Restored default 100-word statement.", "success");
    } catch (_) {
      showFeedback(editorFeedback, "Could not reach local gate server.", "error");
    } finally {
      resetStatementBtn.disabled = false;
    }
  });

  // Smooth timers + periodic server sync
  setInterval(() => {
    if (currentMode === "locked") {
      updateClockMetrics();
    } else if (currentMode === "unlocked") {
      updateUnlockedCountdown();
    }
  }, 250);

  setInterval(() => {
    if (
      currentMode === "locked" &&
      lastValidValue.length === 0 &&
      lastValidAnswer.length === 0 &&
      challengeIssuedAt > 0 &&
      Date.now() - challengeIssuedAt > 18 * 60 * 1000
    ) {
      fetchFreshChallenge(false).catch(() => {});
    }
    syncStatus();
  }, 2500);

  syncStatus();
})();
