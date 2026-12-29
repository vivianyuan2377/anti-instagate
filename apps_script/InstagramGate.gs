// InstagramGate.gs
// Add this as a NEW script file in your Google Sheet:
//   Extensions -> Apps Script -> "+" next to Files -> Script -> name it "InstagramGate"
//   Paste this code (use `./ig-gate setup-quiz` to auto-fill your secret token),
//   then: Deploy -> New deployment -> Web app -> Execute as: Me -> Who has access: Anyone.

const IG_GATE_SHEET_NAME = "Quiz Queue";
const IG_GATE_SECRET = "PASTE_YOUR_SECRET_HERE";

function _igGateJson(obj) {
  return ContentService
    .createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}

function _igGateFormatDate(val) {
  if (!val) return "";
  if (val instanceof Date) {
    return Utilities.formatDate(val, Session.getScriptTimeZone(), "yyyy-MM-dd");
  }
  return String(val).trim();
}

function _igGateFindSheet() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  let sheet = ss.getSheetByName(IG_GATE_SHEET_NAME);
  if (!sheet) {
    const target = IG_GATE_SHEET_NAME.toLowerCase();
    sheet = ss.getSheets().find(function (s) {
      return s.getName().toLowerCase() === target;
    }) || null;
  }
  return sheet;
}

function _igGateSafeEquals(a, b) {
  if (typeof a !== "string" || typeof b !== "string") return false;
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) {
    diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  }
  return diff === 0;
}

function doPost(e) {
  try {
    const raw = (e && e.postData && e.postData.contents) ? e.postData.contents : "{}";
    const payload = JSON.parse(raw);

    if (
      !IG_GATE_SECRET ||
      IG_GATE_SECRET.indexOf("PASTE_YOUR") === 0 ||
      !_igGateSafeEquals(String(payload.secret || ""), IG_GATE_SECRET)
    ) {
      return _igGateJson({ ok: false, error: "Unauthorized: invalid secret token." });
    }

    const sheet = _igGateFindSheet();
    if (!sheet) {
      return _igGateJson({ ok: false, error: 'Tab "' + IG_GATE_SHEET_NAME + '" not found.' });
    }

    const action = String(payload.action || "").trim();

    if (action === "list") {
      const lastRow = sheet.getLastRow();
      const lastCol = Math.max(sheet.getLastColumn(), 12);
      const values = lastRow >= 2 ? sheet.getRange(2, 1, lastRow - 1, lastCol).getValues() : [];
      const rows = [];
      for (let i = 0; i < values.length; i++) {
        const r = values[i];
        const id = String(r[0] || "").trim();
        const question = String(r[3] || "").trim();
        if (!id || !question) continue;
        rows.push({
          row_number: i + 2,
          id: id,
          source: String(r[1] || "").trim(),
          concept: String(r[2] || "").trim(),
          question: question,
          answer: String(r[4] || "").trim(),
          box: r[5] === "" || r[5] === null ? 0 : Number(r[5]),
          next_due: _igGateFormatDate(r[6]),
          last_asked: _igGateFormatDate(r[7]),
          last_result: String(r[8] || "").trim(),
          status: String(r[11] || "").trim(),
        });
      }
      return _igGateJson({
        ok: true,
        sheet_name: sheet.getName(),
        rows: rows,
      });
    }

    if (action === "submit_answer") {
      const questionId = String(payload.question_id || "").trim();
      const answer = String(payload.answer || "").trim();
      const overwrite = Boolean(payload.overwrite);

      if (!questionId) return _igGateJson({ ok: false, error: "Missing question_id." });
      if (!answer) return _igGateJson({ ok: false, error: "Answer cannot be empty." });

      const lock = LockService.getDocumentLock();
      lock.waitLock(10000);
      try {
        const curLastRow = sheet.getLastRow();
        if (curLastRow < 2) {
          return _igGateJson({ ok: false, error: "Quiz Queue is empty." });
        }
        const rows = sheet.getRange(2, 1, curLastRow - 1, 5).getValues();
        let matchedRow = -1;
        let existingAnswer = "";
        for (let i = 0; i < rows.length; i++) {
          if (String(rows[i][0] || "").trim() === questionId) {
            matchedRow = i + 2;
            existingAnswer = String(rows[i][4] || "").trim();
            break;
          }
        }
        if (matchedRow === -1) {
          return _igGateJson({ ok: false, error: "Question ID not found: " + questionId });
        }
        if (existingAnswer && !overwrite) {
          return _igGateJson({
            ok: false,
            already_answered: true,
            row_number: matchedRow,
            cell: "E" + matchedRow,
            error: "Question " + questionId + " already has an answer on the sheet.",
          });
        }

        // Write ONLY into Column E ("YOUR ANSWER (type here; graded next morning)")
        sheet.getRange(matchedRow, 5).setValue(answer);
        SpreadsheetApp.flush();

        return _igGateJson({
          ok: true,
          question_id: questionId,
          row_number: matchedRow,
          cell: "E" + matchedRow,
        });
      } finally {
        lock.releaseLock();
      }
    }

    return _igGateJson({ ok: false, error: "Unknown action: " + action });
  } catch (err) {
    return _igGateJson({ ok: false, error: String(err) });
  }
}
