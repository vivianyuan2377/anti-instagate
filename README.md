<h1 align="center">Instagram Gate</h1>

<h3 align="center">To more intentional, productive screentime!</h3>
<p align="center">
  A 100% local, privacy-preserving mindful friction gate for <code>instagram.com</code> — for <b>laptops</b> and <b>phones</b>, including <b>Incognito / Private browsing</b>.
</p>

<p align="center">
  <b>🏠 Overview</b> &nbsp;&bull;&nbsp;
  <a href="docs/LAPTOP.md">💻 Laptop Setup</a> &nbsp;&bull;&nbsp;
  <a href="docs/PHONE.md">📱 Phone Setup</a> &nbsp;&bull;&nbsp;
  <a href="docs/QUIZ_QUEUE.md">📊 Quiz Queue Sheet</a>
</p>

---

Before Instagram unlocks, you must:

1. **Manually type a 100-word statement** accurately by hand *(copy, paste, drag-and-drop, autofill, and bulk text expansion are blocked)*.
2. *(Optional)* **Answer 1 unanswered question** from your own **Quiz Queue** Google Sheet — your answer is automatically written into **Column E (`YOUR ANSWER`)** of that question's row.

Once unlocked, you get **3 minutes** of Instagram access. At `0:00` (or whenever you click **Lock Now**), active Instagram connections are immediately cut off and the gate locks again.

---

## Choose Your Setup Guide

| Device | Method | Works in Incognito / Private? | Guide |
| --- | --- | --- | --- |
| **💻 Laptop** *(macOS, Windows, Linux)* | Local system-wide PAC proxy (`127.0.0.1`) | Yes — automatically across all browsers | **[Open Laptop Setup →](docs/LAPTOP.md)** |
| **📱 Phone** *(iPhone Safari & Android)* | Standalone mobile userscript (Wi-Fi & 5G/LTE) | Yes — enable Private Browsing on the extension | **[Open Phone Setup →](docs/PHONE.md)** |
| **📊 Google Sheet** *(Optional, shared across devices)* | Blank template + private Apps Script webhook | Syncs answers from both laptop & phone | **[Open Quiz Queue Guide →](docs/QUIZ_QUEUE.md)** |

---

## Key Features

- **Zero dependencies:** Pure Python 3.9+ standard library on laptops; vanilla JavaScript userscript on mobile.
- **Zero impact on other websites:** Laptop PAC proxy routes **only** Instagram domains (`instagram.com`, `*.instagram.com`, `*.cdninstagram.com`, `ig.me`, `instagram.*.fbcdn.net`) through `127.0.0.1:8766`. Everything else goes `DIRECT`.
- **Zero TLS inspection while unlocked:** During your 3-minute unlocked window on laptops, encrypted traffic tunnels raw TCP straight to Instagram.
- **Strict manual typing enforcement:** Blocks paste, drag-drop, autofill, bulk insertion, and instant API replays; enforces a dual-clock (monotonic + wall-clock) 3-minute timer.
- **Unlock-only customization:** You can edit your 100-word statement only during an active unlocked session.

---

## Security & Privacy Model

- **100% local laptop daemon:** Strictly binds to `127.0.0.1` (loopback only) with Host/Origin CSRF checks.
- **No cloud accounts or OAuth expiration:** Optional Google Sheets sync uses a private Apps Script Web App bound strictly to your single spreadsheet, protected by a per-user secret stored locally (`chmod 600`).
- **No CA private key left on disk (macOS):** `install.sh` generates an X.509 `nameConstraints` CA restricted strictly to `instagram.com` and `ig.me`, signs one 365-day leaf cert, and immediately deletes `ca.key`.

---

## Running Tests

```bash
git clone https://github.com/vivianyuan2377/anti-instagate.git
cd anti-instagate
python3 -m unittest discover -s tests -v
```
