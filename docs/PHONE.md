<h1 align="center">📱 Phone Setup</h1>

<p align="center">
  <a href="../README.md">🏠 Overview</a> &nbsp;&bull;&nbsp;
  <a href="LAPTOP.md">💻 Laptop Setup</a> &nbsp;&bull;&nbsp;
  <b>📱 Phone Setup</b> &nbsp;&bull;&nbsp;
  <a href="QUIZ_QUEUE.md">📊 Quiz Queue Sheet</a>
</p>

---

The standalone mobile userscript ([`mobile/instagram-gate.user.js`](../mobile/instagram-gate.user.js)) runs directly inside your phone's browser — **no laptop, server, or proxy required**, and it works on **both Wi-Fi and 5G/LTE cellular** (normal and Private / Incognito browsing).

- Hides `instagram.com` at `document-start` before the feed renders
- Blocks copy, paste, drag-drop, and QuickType bulk autofill (while automatically normalizing iPhone smart apostrophes & dashes)
- Pauses playing Reels/videos and snaps locked again at `0:00`
- Includes a built-in **Sheet Setup** drawer so you can optionally connect your Google Sheet Quiz Queue right on your phone

> **Recommended:** Uninstall the native Instagram app so you only open Instagram through your browser.

---

## iPhone / iPad (iOS Safari + Free "Userscripts" App)

1. **Uninstall the native Instagram app** on your iPhone.
2. Install the free, open-source **[Userscripts](https://apps.apple.com/app/userscripts/id1463298887)** app from the iOS App Store.
3. **Enable the Safari extension (including Private Browsing):**
   - Open iOS **Settings → Apps → Safari → Extensions → Userscripts**.
   - Turn **Allow Extension** → **ON**.
   - Turn **Allow in Private Browsing** → **ON**.
   - Under Permissions, set **`instagram.com`** (or **All Websites**) to **Allow**.
4. **Choose a scripts folder:**
   - Open the **Userscripts** app and tap **Set Userscripts Directory**.
   - Select or create a folder in Files (e.g., `iCloud Drive/Userscripts` or `On My iPhone/Userscripts`).
5. **Save `instagram-gate.user.js` into that folder:**
   - **Directly on iPhone:** Open the raw script link below in Safari → tap **Share → Save to Files** → save inside your chosen Userscripts folder *(confirm the filename ends in `.user.js`, not `.txt`)*:
     ```
     https://raw.githubusercontent.com/vivianyuan2377/anti-instagate/main/mobile/instagram-gate.user.js
     ```
   - **Or from your Mac:** AirDrop [`mobile/instagram-gate.user.js`](../mobile/instagram-gate.user.js) (or drop it into `iCloud Drive/Userscripts`).
6. **Test it:** Open Safari (normal or Private tab) and navigate to `https://www.instagram.com`. The 100-word typing gate will immediately cover the page before Instagram loads.
7. *(Optional)* **Connect your Quiz Queue Google Sheet:** Tap **Sheet Setup** in the top-right corner of the gate on your phone, paste your Apps Script Web App URL + Secret token from the [Quiz Queue Guide](QUIZ_QUEUE.md), and tap **Save & Load Question**.

---

## Android (Firefox / Edge / Kiwi + Violentmonkey or Tampermonkey)

1. **Uninstall the native Instagram app.**
2. Install **Firefox for Android** (or Microsoft Edge / Kiwi Browser).
3. Install the **Violentmonkey** or **Tampermonkey** browser extension, and turn ON **Run in Private Browsing** in the extension settings.
4. Open the raw script URL in your browser — your userscript manager will prompt you to install it:
   ```
   https://raw.githubusercontent.com/vivianyuan2377/anti-instagate/main/mobile/instagram-gate.user.js
   ```
5. Open `https://www.instagram.com` in normal or Private mode.
6. *(Optional)* Tap **Sheet Setup** in the top-right corner of the gate to link your [Quiz Queue Google Sheet](QUIZ_QUEUE.md).

---

## Editing Your 100-Word Statement on Mobile

While unlocked, a small floating countdown pill (`2:47 · Edit · Lock`) sits in the bottom-right corner:
- Tap **Edit** during an active 3-minute session to customize your 100-word statement (or reset to default).
- Tap **Lock** anytime to immediately re-lock Instagram.
