<h1 align="center">📊 Quiz Queue Google Sheet Setup (Optional)</h1>

<p align="center">
  <a href="../README.md">🏠 Overview</a> &nbsp;&bull;&nbsp;
  <a href="LAPTOP.md">💻 Laptop Setup</a> &nbsp;&bull;&nbsp;
  <a href="PHONE.md">📱 Phone Setup</a> &nbsp;&bull;&nbsp;
  <b>📊 Quiz Queue Sheet</b>
</p>

---

Stay on track with your learning goals while scrolling. For my personal use, I have a Google Sheet connected to a Claude repeated task that generates quiz questions on the articles/blogs I've read. When I type my answer, it uploads the same sheet that Claude reads and generates from. The Claude task is set to run on an Anki-like retrieval schedule!

Connect your own Google Sheet so Instagram Gate asks **1 unanswered question** from your `Quiz Queue` tab alongside the 100-word statement, and writes your answer directly into **Column E (`YOUR ANSWER`)** before unlocking.

Your **laptop and phone** can share the exact same sheet and webhook — answering `Q001` on your phone immediately advances your laptop to `Q002`.

---

## Step 1: Create Your Blank Quiz Queue Sheet

1. Open [Google Sheets](https://sheets.google.com) and create a new blank spreadsheet.
2. Click **File → Import → Upload** and upload [`templates/quiz_queue_template.csv`](../templates/quiz_queue_template.csv) *(choose **Replace spreadsheet**)*.
3. Rename the bottom sheet tab to **`Quiz Queue`**.
4. Replace the 3 placeholder rows (`Q001`–`Q003`) with your own study or reflection questions.
   - Keep the column layout intact:
     - **Column A (`ID`)**: Unique ID per question (e.g. `Q001`, `Q002`, …)
     - **Column B (`Source`)**: Book, paper, lecture, or topic
     - **Column C (`Concept`)**: Short concept title
     - **Column D (`Question`)**: The prompt shown on the gate
     - **Column E (`YOUR ANSWER`)**: Left blank — Instagram Gate writes your typed answer here!
     - **Columns F–L (`Box`, `Next due`, `Last asked`, `Last result`, `Times right`, `Times wrong`, `Status`)**: Leitner spaced-repetition priority fields (due `Learning` → `Review` → `New`, lowest box first, earliest due date first).

---

## Step 2: Deploy the Private Apps Script Webhook (~60 seconds)

### Option A: Automated Helper (macOS / Windows / Linux)

```bash
cd ~/anti-instagate
./ig-gate setup-quiz
# On Windows: python setup_quiz.py setup
```

The helper asks for your Google Sheet URL, generates a unique random secret, writes `InstagramGate.ready.gs` (auto-copied to clipboard on macOS), and walks you through pasting & deploying it in Google Apps Script.

### Option B: Manual Setup (Phone-Only or Any Device)

1. In your Google Sheet, click **Extensions → Apps Script**.
2. Click **`+`** next to **Files → Script**, name the file **`InstagramGate`** *(keeps any existing scripts untouched)*, delete the empty placeholder function, and paste [`apps_script/InstagramGate.gs`](../apps_script/InstagramGate.gs).
3. On line 8, replace `"PASTE_YOUR_SECRET_HERE"` with any long random secret string (at least 16 characters), and press **`Cmd+S` / `Ctrl+S`**.
4. Click **Deploy → New deployment → gear icon → Web app**:
   - **Execute as:** `Me`
   - **Who has access:** `Anyone` *(protected by your secret token in the POST body)*
5. Click **Deploy → Authorize** and copy the Web App URL (ends in `/exec`).

> **Important:** Whenever you edit code in Google Apps Script later, click **Deploy → Manage deployments → pencil icon → Version: New version → Deploy** so the live `/exec` URL picks up your changes.

---

## Step 3: Connect Your Devices

- **Laptop:** Already connected if you ran `./ig-gate setup-quiz` — verify anytime with `./ig-gate test-quiz` (or pass `--url` and `--secret` directly).
- **Phone:** Open `https://www.instagram.com` in your mobile browser → tap **Sheet Setup** in the top-right corner of the gate → paste your Web App URL and Secret token → tap **Save & Load Question**.

---

## How Priority & Conflict Handling Work

- Picks the highest-priority **unanswered** row (blank Column E): due today/overdue first → `Learning` before `Review` before `New` → lowest `Box` → earliest `Next due` → top row.
- Writes **only** into Column E of the matched Question ID (never overwrites your Leitner columns).
- If a question gets answered directly in Google Sheets while the gate is open, Instagram Gate detects the conflict, keeps your already-typed 100-word statement intact, and swaps in the next unanswered question.
- Once every row in `Quiz Queue` has an answer in Column E, the gate lets you unlock with the 100-word statement alone until new unanswered questions are added.
