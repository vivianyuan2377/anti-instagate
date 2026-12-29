# Instagram Gate

A 100% local, privacy-preserving mindful friction gate for `instagram.com` — for **laptops** and **phones**, including **Incognito / Private browsing**.

Before Instagram unlocks, you must:
1. **Manually type a 100-word statement** accurately by hand (copy, paste, drag-and-drop, autofill, and bulk text expansion are blocked).
2. *(Optional)* **Answer 1 unanswered question** from your own **Quiz Queue** Google Sheet — your answer is automatically written into **Column E (`YOUR ANSWER`)** of that question's row.

Once unlocked, you get **3 minutes** of Instagram access. At `0:00` (or whenever you tap **Lock Now**), active Instagram connections are immediately cut off and the gate locks again.

---

## Features

- **System-wide on laptops:** Works across Chrome, Safari, Arc, Brave, Edge, and Firefox — in **both normal and Incognito / Private windows** — with zero browser extensions needed.
- **Native mobile Safari & Android support:** Includes a standalone userscript ([`mobile/instagram-gate.user.js`](mobile/instagram-gate.user.js)) for the free iOS **Userscripts** Safari app (works on **5G/LTE cellular and Wi-Fi**, normal and Private Browsing) and Android browsers.
- **Zero dependencies:** Pure Python 3.9+ standard library on laptops; vanilla JavaScript on mobile.
- **Zero impact on other sites:** Laptop proxy uses a local PAC script that routes **only** Instagram domains (`instagram.com`, `*.instagram.com`, `*.cdninstagram.com`, `ig.me`, `instagram.*.fbcdn.net`) through `127.0.0.1:8766`. Every other website goes `DIRECT`.
- **Zero TLS inspection while unlocked:** During your 3-minute unlocked window, laptop traffic tunnels raw encrypted TCP straight to Instagram.
- **Unlock-only customization:** You can edit your 100-word statement only during an active 3-minute unlocked session.

---

## 1. Download the Repo

```bash
git clone https://github.com/vivianyuan2377/anti-instagate.git
cd anti-instagate
```

*(Or click **Code → Download ZIP** on GitHub and unzip it anywhere, e.g. `~/anti-instagate`.)*

---

## 2. Laptop Setup

### macOS (Recommended — 1-Command Automated Setup)

Requires macOS and Python 3.9+ (`python3 --version`).

```bash
cd ~/anti-instagate
./ig-gate install
```

What `./ig-gate install` does:
1. Generates a unique machine-local **name-constrained certificate** restricted strictly to `instagram.com` and `ig.me` (and **immediately deletes the CA private key** so no certificate can ever be signed for any other website), enabling seamless in-tab redirects across Chrome, Safari, Arc, Brave, Edge, and Incognito/Private tabs.
2. Installs a background LaunchAgent (`~/Library/LaunchAgents/com.local.instagram-gate.plist`) that starts automatically on login.
3. Configures macOS System Auto Proxy (`http://127.0.0.1:8765/proxy.pac`) for Instagram domains only.

> **Prefer not to add any local certificate to macOS Keychain?**
> Run `./ig-gate install --no-ca` instead. Blocked `instagram.com` connections will be refused and macOS will automatically open `http://127.0.0.1:8765/`.

> **Firefox on macOS:** Firefox respects macOS system PAC by default (`Use system proxy settings`). For seamless in-tab redirects, open `about:config` and set `security.enterprise_roots.enabled` to `true`.

#### macOS Management Commands

```bash
./ig-gate status             # Show daemon, Quiz Queue & countdown status
./ig-gate open               # Open the gate UI (http://127.0.0.1:8765/)
./ig-gate lock               # Immediately re-lock Instagram & cut active connections
./ig-gate stop               # Temporarily stop daemon & disable PAC
./ig-gate start              # Re-enable PAC & start daemon
./ig-gate setup-quiz         # Connect your Google Sheet Quiz Queue
./ig-gate test-quiz          # Test reading Quiz Queue & preview next question
./ig-gate renew-cert         # Renew the 365-day Instagram-only certificate
./ig-gate logs               # Tail daemon logs
./ig-gate uninstall          # Cleanly remove LaunchAgent, PAC & Keychain cert
./ig-gate uninstall --purge  # Also delete saved custom statement & config
```

---

### Windows (10 / 11)

Requires Python 3.9+ from [python.org](https://www.python.org/downloads/).

1. **Start the local gate server** (in PowerShell / Terminal inside the `anti-instagate` folder):
   ```powershell
   python gate_server.py
   ```
2. **Enable Windows Auto Proxy (PAC):**
   - Open **Settings → Network & internet → Proxy**.
   - Under **Automatic proxy setup**, click **Set up** next to **Use setup script**.
   - Turn it **On** and set Script address to:
     ```
     http://127.0.0.1:8765/proxy.pac
     ```
   - Click **Save**.
3. **Visit `https://www.instagram.com`** in Chrome, Edge, Brave, Firefox, or Incognito/InPrivate:
   - Instagram is blocked while locked; open **`http://127.0.0.1:8765/`** (bookmark it!) to type your 100-word statement and unlock for 3 minutes.
4. *(Optional)* **Auto-start at login:** Press `Win+R`, run `shell:startup`, and add a shortcut running `pythonw.exe C:\path\to\anti-instagate\gate_server.py`.

---

### Linux (Ubuntu / Fedora / Arch / etc.)

Requires Python 3.9+.

1. **Start the local gate server:**
   ```bash
   python3 ~/anti-instagate/gate_server.py
   ```
2. **Enable System Auto Proxy (PAC):**
   - **GNOME / Ubuntu:** Settings → Network → Network Proxy → **Automatic** → Configuration URL: `http://127.0.0.1:8765/proxy.pac`.
   - **KDE:** System Settings → Network → Proxy → **Use proxy auto configuration URL** → `http://127.0.0.1:8765/proxy.pac`.
3. **Visit `http://127.0.0.1:8765/`** whenever Instagram is locked to unlock for 3 minutes across all browsers & Incognito windows.
4. *(Optional)* Create a `systemd --user` service to run `python3 /path/to/anti-instagate/gate_server.py` automatically at login.

---

## 3. Phone Setup (Works on Both Wi-Fi & 5G/LTE!)

The repo includes a standalone mobile userscript at [`mobile/instagram-gate.user.js`](mobile/instagram-gate.user.js). It runs directly in your phone's mobile browser (no laptop needed), hides Instagram before the feed renders, blocks copy/paste, enforces the 100-word statement + optional Google Sheet Quiz Queue question, pauses videos when your 3 minutes expire, and works in **Private / Incognito** browsing too.

> **Tip:** Uninstall the native Instagram app so you only access Instagram through your phone's browser.

### iPhone / iPad (iOS Safari + Free "Userscripts" App)

1. **Uninstall the native Instagram app** on your iPhone.
2. Install the free, open-source **[Userscripts](https://apps.apple.com/app/userscripts/id1463298887)** app from the iOS App Store.
3. **Enable the Safari extension (including Private Browsing):**
   - Open iOS **Settings → Apps → Safari → Extensions → Userscripts**.
   - Turn **Allow Extension** → **ON**.
   - Turn **Allow in Private Browsing** → **ON**.
   - Under Permissions, set **`instagram.com`** (or **All Websites**) to **Allow**.
4. **Pick a scripts folder:**
   - Open the **Userscripts** app and tap **Set Userscripts Directory**.
   - Create or select a folder in the Files app (e.g., `iCloud Drive/Userscripts` or `On My iPhone/Userscripts`).
5. **Add `instagram-gate.user.js` to that folder:**
   - **Option A (from Mac):** AirDrop [`mobile/instagram-gate.user.js`](mobile/instagram-gate.user.js) to your iPhone (or drop it into `iCloud Drive/Userscripts`), and save it inside your chosen Userscripts folder.
   - **Option B (directly on iPhone):** Open `mobile/instagram-gate.user.js` on GitHub → tap **Raw** → Share → **Save to Files** → save into your Userscripts folder (ensure the filename ends in `.user.js`, not `.txt`).
6. **Test it:** Open Safari (normal or Private tab) and go to `https://www.instagram.com`. The 100-word typing gate will immediately cover the page before Instagram loads!
7. *(Optional)* **Connect your Quiz Queue Google Sheet:** Tap **Sheet Setup** in the top-right corner of the gate on your phone, paste your Apps Script Web App URL + Secret token from Section 4 below, and tap **Save & Load Question**.

### Android (Firefox / Edge / Kiwi + Violentmonkey or Tampermonkey)

1. **Uninstall the native Instagram app.**
2. Install **Firefox for Android** (or Microsoft Edge / Kiwi Browser).
3. Install the **Violentmonkey** or **Tampermonkey** browser extension, and enable **Run in Private Browsing** in the extension's settings.
4. Open the **Raw** link to [`mobile/instagram-gate.user.js`](mobile/instagram-gate.user.js) on GitHub — your userscript manager will prompt you to install it.
5. Open `https://www.instagram.com` in normal or Private mode! *(Optional: tap **Sheet Setup** to link your Google Sheet Quiz Queue.)*

---

## 4. Optional: Set Up Your Own Blank Quiz Queue Google Sheet

Want Instagram Gate to also quiz you on **1 spaced-repetition / study question** from Google Sheets and write your answer back into the sheet? Your laptop and phone can share the **exact same sheet**.

### Step A: Create Your Blank Sheet from the Template

1. Open [Google Sheets](https://sheets.google.com) and create a new blank spreadsheet.
2. Click **File → Import → Upload** and select [`templates/quiz_queue_template.csv`](templates/quiz_queue_template.csv) from this repo (choose **Replace spreadsheet**).
3. Rename the bottom sheet tab to **`Quiz Queue`**.
4. Replace the 3 example rows with your own questions (keep the column headers intact — Column A is `ID`, Column D is `Question`, Column E is `YOUR ANSWER`).

### Step B: Connect Apps Script Write-Back (~60 seconds)

#### On macOS / Linux / Windows (Automated Helper):
```bash
cd ~/anti-instagate
./ig-gate setup-quiz
# (On Windows: python setup_quiz.py setup)
```

The helper asks for your Google Sheet URL, generates a unique random secret, prepares `InstagramGate.ready.gs` (auto-copied to clipboard on macOS), and walks you through pasting it into **Extensions → Apps Script** and deploying as a Web App (**Execute as: Me**, **Who has access: Anyone**).

#### Or Manually (Phone-Only Users):
1. In your Google Sheet, open **Extensions → Apps Script**.
2. Click **`+`** next to **Files → Script**, name it **`InstagramGate`**, delete the placeholder function, and paste [`apps_script/InstagramGate.gs`](apps_script/InstagramGate.gs).
3. On line 8, replace `"PASTE_YOUR_SECRET_HERE"` with any long random password/token you pick (at least 16 characters), and press **`Cmd+S` / `Ctrl+S`**.
4. Click **Deploy → New deployment → gear icon → Web app**:
   - **Execute as:** `Me`
   - **Who has access:** `Anyone`
5. Click **Deploy → Authorize** and copy the Web App URL (ends in `/exec`).
6. Enter that Web App URL and secret in **Sheet Setup** on your phone (and/or `./ig-gate setup-quiz --url "<URL>" --secret "<SECRET>"` on your laptop).

> **Note:** Whenever you edit code in Google Apps Script later, click **Deploy → Manage deployments → pencil icon → Version: New version → Deploy** so the live `/exec` URL updates.

---

## Security & Privacy Model

- **100% local laptop daemon:** Strictly binds to `127.0.0.1` (loopback only) with Host/Origin CSRF checks.
- **No cloud accounts or OAuth expiration:** Google Sheets sync uses a private Apps Script Web App bound strictly to your single spreadsheet, authenticated by a per-user secret token stored locally with `chmod 600`.
- **No CA private key left on disk (macOS):** `install.sh` generates a name-constrained CA (`permitted;DNS:instagram.com, permitted;DNS:ig.me`), signs one 365-day leaf certificate, and immediately deletes `ca.key`.
- **Dual-clock 3-minute timer:** Uses both monotonic and wall clocks so setting your clock backwards or sleeping your laptop cannot extend an unlock session.

---

## Running Tests

```bash
cd ~/anti-instagate
python3 -m unittest discover -s tests -v
```
