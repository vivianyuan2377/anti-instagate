<h1 align="center">💻 Laptop Setup</h1>

<p align="center">
  <a href="../README.md">🏠 Overview</a> &nbsp;&bull;&nbsp;
  <b>💻 Laptop Setup</b> &nbsp;&bull;&nbsp;
  <a href="PHONE.md">📱 Phone Setup</a> &nbsp;&bull;&nbsp;
  <a href="QUIZ_QUEUE.md">📊 Quiz Queue Sheet</a>
</p>

---

Works **system-wide across Chrome, Safari, Arc, Brave, Edge, and Firefox** — in **both normal and Incognito / Private windows** — with zero browser extensions required. Every non-Instagram website goes `DIRECT`.

## 1. Download the Repo

```bash
git clone https://github.com/vivianyuan2377/anti-instagate.git
cd anti-instagate
```

*(Or click **Code → Download ZIP** on GitHub and unzip it anywhere, e.g. `~/anti-instagate`.)*

---

## 2. Install for Your OS

### macOS (1-Command Automated Setup)

Requires macOS and Python 3.9+ (`python3 --version`).

```bash
cd ~/anti-instagate
./ig-gate install
```

What `./ig-gate install` does:
1. Generates a unique machine-local **name-constrained certificate** restricted strictly to `instagram.com` and `ig.me` (and **immediately deletes the CA private key** so no certificate can ever be signed for any other site), enabling seamless in-tab redirects across Chrome, Safari, Arc, Brave, Edge, and Incognito/Private tabs.
2. Installs a background LaunchAgent (`~/Library/LaunchAgents/com.local.instagram-gate.plist`) that starts automatically on login.
3. Configures macOS System Auto Proxy (`http://127.0.0.1:8765/proxy.pac`) for Instagram domains only.

> **Prefer not to add any certificate to macOS Keychain?**
> Run `./ig-gate install --no-ca` instead. Blocked `instagram.com` connections will be refused and macOS will automatically open `http://127.0.0.1:8765/`.

> **Firefox on macOS:** Firefox respects macOS system PAC by default (`Use system proxy settings`). For seamless in-tab redirects, open `about:config` and set `security.enterprise_roots.enabled` to `true`.

#### macOS CLI Commands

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

1. **Start the local gate server** (in PowerShell / Terminal inside `anti-instagate`):
   ```powershell
   python gate_server.py
   ```
2. **Enable Windows Auto Proxy (PAC):**
   - Open **Settings → Network & internet → Proxy**.
   - Under **Automatic proxy setup**, click **Set up** next to **Use setup script**.
   - Turn it **On** and enter:
     ```
     http://127.0.0.1:8765/proxy.pac
     ```
   - Click **Save**.
3. **Visit `https://www.instagram.com`** in Chrome, Edge, Brave, Firefox, or Incognito/InPrivate:
   - Instagram is blocked while locked; open **`http://127.0.0.1:8765/`** (bookmark it!) to type your 100-word statement and unlock for 3 minutes.
4. *(Optional)* **Auto-start at login:** Press `Win+R`, run `shell:startup`, and create a shortcut to:
   ```
   pythonw.exe C:\path\to\anti-instagate\gate_server.py
   ```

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

## Next Step (Optional)

Want Instagram Gate to also ask 1 question from your own study sheet and write your answer back?
**[Continue to 📊 Quiz Queue Sheet Setup →](QUIZ_QUEUE.md)**
