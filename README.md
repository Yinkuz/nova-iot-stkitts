# NOVA — AI Coding & Design Agent for IOT St. Kitts

> A Windows/macOS desktop app where you describe what you want built. NOVA plans the work, writes the files, runs commands, opens what it built in a browser to check it, and remembers your team's projects between sessions.

![NOVA workspace](docs/screenshots/01-workspace.png)

[![Watch the 2-minute demo](docs/video/nova-demo-preview.gif)](docs/video/nova-demo.mp4)

**▶ [Watch the 2-minute walkthrough (MP4)](docs/video/nova-demo.mp4)**. This is an unedited capture of a real run: NOVA builds, tests and ships a working web app from a single prompt in about 68 seconds.

## ⚡ Quick install (Windows, about 3 minutes)

```powershell
git clone https://github.com/Yinkuz/nova-iot-stkitts.git
cd nova-iot-stkitts
powershell -ExecutionPolicy Bypass -File scripts\quick-install.ps1
```

The script checks Python 3.8+, installs the bridge packages and Playwright Chromium, then downloads the latest **NOVA Setup** installer from [Releases](https://github.com/Yinkuz/nova-iot-stkitts/releases) (via the GitHub CLI, `gh auth login` first) and runs it. Then:

1. Launch **NOVA** and enter the **team access token** from your admin.
2. Paste an **OpenRouter** key ([openrouter.ai/keys](https://openrouter.ai/keys)), or pick Ollama / ChatGPT.
3. Try it: *"Build a Pomodoro timer as pomodoro.html and test it in the browser"*, or, with a vision model like *Qwen3 VL 235B*, *"Use my computer: open Notepad and write a shopping list."*

No `gh`? Download the `.exe` (Windows) or `.dmg` (macOS) from Releases yourself and run `quick-install.ps1 -SkipApp` (or the `pip` line in [§6](#6-installation--how-to-test-it)). Full details and the run-from-source route are in [§6](#6-installation--how-to-test-it).

---

## Contents

1. [Product overview](#1-product-overview)
2. [Screenshots](#2-screenshots)
3. [Core features](#3-core-features)
4. [Technical architecture](#4-technical-architecture)
5. [My contribution vs. open-source components](#5-my-contribution-vs-open-source-components)
6. [Installation & how to test it](#6-installation--how-to-test-it)
7. [Demo video](#7-demo-video)
8. [Known limitations & roadmap](#8-known-limitations--roadmap)

---

## 1. Product overview

**What NOVA is.** NOVA is an internal AI assistant for the IOT St. Kitts engineering team. It runs on the desktop and does agent-style work: you give it a goal in plain English, such as *"build a landing page"*, *"fix the bugs in stats.py"* or *"write unit tests for the MQTT rate limiter"*. NOVA then works through it with real tools on your machine: it reads and writes files, runs shell commands, uses git, searches the web, and drives a headless browser to check its own output.

**Why I built it.**

- **One assistant for code *and* design.** Most coding agents produce working but plain UI. NOVA ships with a library of 140+ design systems and 70+ design skill templates, and it is told to use them. Its default output is polished, not "Bootstrap-default".
- **A model choice we control.** We didn't want to be locked into one vendor or price point. NOVA sends each task to the right model (a heavy reasoning model, a fast cheap model, or a vision model) through OpenRouter, OpenAI, a ChatGPT Plus login, or fully offline Ollama.
- **Memory that belongs to the team.** Chat assistants forget everything between sessions. NOVA keeps a long-term "brain" of projects, facts and decisions (for example *"pytest with fixtures, coverage > 90%"* or *"Mosquitto 2.0 on port 1883"*) and loads it into every new session.
- **It checks its own work.** NOVA doesn't stop at "here is the code". It opens what it built, clicks through it, screenshots it, and reports back.
- **Private distribution.** It installs like a normal desktop app, and a team access token keeps it inside the company.

### What's new in NOVA 2.0
| Upgrade | What it means |
|---|---|
| 🖥️ **Computer use with any vision model** | NOVA can operate desktop apps (Excel, Notepad, Settings, line-of-business tools) with the mouse and keyboard. It is **not tied to one vendor's "computer use" API**: it works with any OpenRouter model that can call tools, and runs best on open, low-cost vision models such as Qwen3-VL. Every task needs your approval first, a STOP button and the Esc key end it instantly, and NOVA never types passwords or card numbers. |
| 🔌 **MCP connectors** | NOVA is now a Model Context Protocol client. Add servers to `mcp.json` in the standard `mcpServers` format, over stdio or HTTP, and their tools appear to the model next to NOVA's own. |
| 🌐 **Live preview** | The Preview pane now renders local HTML projects (served over `http://127.0.0.1`) and **reloads on every save**. Previously it could not show `file://` pages at all. |
| ⏱️ **Long-task reliability** | Up to 60 agent rounds by default (configurable to 200), a per-task token budget, context compaction into a progress ledger, a loop/error watchdog, goal checkpoints, prompt-cache hints, and a live progress chip showing rounds, tokens and cached tokens. |

---

## 2. Screenshots

All screenshots come from NOVA running on Windows 11 (the installed v1.3 build; the approval card is from the v2.0 build). None are mock-ups.

| | |
|---|---|
| **Team access gate.** The first launch asks for a team token (stored as a SHA-256 hash, re-checked every 30 days). <br>![Access](docs/screenshots/00-team-access.png) | **Workspace.** Animated NOVA face, brain stats, context meter, git branch status, saved sessions, six colour themes, and slash-command chips. <br>![Workspace](docs/screenshots/01-workspace.png) |
| **Live agent run.** Every tool call appears inline: `run_command` → `write_file` → `browser_open` → `browser_click` → `browser_screenshot`. <br>![Tool chain](docs/screenshots/02-agent-tool-chain.png) | **Self-verification.** NOVA tests the app it just wrote in a headless browser: it switches modes, takes screenshots, then closes the browser. <br>![Verification](docs/screenshots/03-self-verification.png) |
| **Brain memory.** Projects, facts and decisions distilled from past sessions. <br>![Memory](docs/screenshots/05-brain-memory.png) | **Model routing.** OpenAI, OpenRouter (300+ models), ChatGPT via Codex OAuth, or local Ollama. Routing is automatic per task, or you pick the model. <br>![Models](docs/screenshots/06-model-routing.png) |
| **Computer use: approval first (v2.0).** Before NOVA touches the mouse or keyboard it shows its goal and step-by-step plan. Nothing happens until you approve. <br>![Computer use approval](docs/screenshots/07-computer-use-approval.png) | |

**What NOVA produced in the demo run.** The prompt asked for a single-file "Island Focus" Pomodoro timer. This is the exact file NOVA wrote ([`docs/demo-output/pomodoro.html`](docs/demo-output/pomodoro.html)), shown running:

![Built app](docs/screenshots/04-built-app-island-focus.png)

---

## 3. Core features

### AI capabilities
| Capability | How it works |
|---|---|
| **Agentic tool loop** | Up to 60 tool-call rounds per request by default (`max_rounds`, up to 200). A *continuation nudge* spots when the model says it will do more work ("now I'll…") but stops without calling a tool. When the step limit or the token budget is reached, NOVA stops cleanly and reports what is done and what is left. |
| **Long-task reliability** | **Context compaction**: old tool outputs are trimmed first; if the task is still too big, the model folds the middle of the run into a *progress ledger*. Tool-call pairs are never split, so the transcript stays valid on every provider. A **watchdog** catches repeated identical calls and error streaks. **Goal checkpoints** every 8 rounds re-anchor the agent on the user's request. A live chip shows `step N/60 · tokens · cached`. |
| **Prompt caching** | Provider-neutral: OpenAI, DeepSeek, Gemini, Grok and Qwen cache the stable prefix automatically (a test run read 27K of 37K prompt tokens from cache), and Anthropic-family models on OpenRouter get an explicit `cache_control` breakpoint. |
| **Computer use** | `computer_begin` → `computer` → `computer_end`. NOVA sends a screenshot plus **numbered marks** for clickable controls (from Windows UI Automation, taskbar included) and a coordinate ruler, so the model clicks by mark number instead of guessing pixels. Text-only models get a description of the screen from a vision helper model. Input uses Win32 `SendInput` with no extra dependencies. **Safety**: approval per task, an 80-action budget, a STOP bar hidden from screen capture, a physical-Esc kill switch (NOVA's own Esc presses are ignored), and guards that block typing into password fields or typing card numbers. |
| **MCP connectors** | A dependency-free MCP client (stdio + Streamable HTTP, JSON-RPC 2.0, session IDs, pagination). `${ENV_VAR}` placeholders keep secrets out of the config. `/mcp` shows server status; `/mcp reload` reconnects. Example: [`docs/mcp.example.json`](docs/mcp.example.json). |
| **Plan first, then act** | For multi-step work NOVA writes a short plan (visible in the chat) before it calls any tools. |
| **Multi-agent** | `spawn_agent`, `agent_status` and `agent_result` start background sub-agents (each on its own thread) for tasks that can run in parallel. |
| **Smart model routing** | *Auto* mode picks a model for each task: a heavy model (e.g. DeepSeek V4 Pro) for complex coding, a fast model (DeepSeek V4 Flash) for quick replies, a vision model for images, and a GUI-capable vision agent (Qwen3-VL by default) for computer-use tasks. *Manual* mode always uses the model you selected. The model catalogue was checked against the live OpenRouter list in Dec 2026. |
| **Resilience** | Retries 3× with backoff (1 s / 3 s / 8 s) on 429/500/503 errors, then falls back to free models. The bridge sends a heartbeat and the UI reconnects automatically. |
| **Persistent brain** | A three-layer memory: the working session, a JSONL archive of every session, and a long-term `brain.json` that the LLM itself distils at the end of each session. |
| **Vision** | Paste or attach images (up to 25 MB). Image content is removed automatically before it reaches a model that can't read images. |

### Coding capabilities
`read_file` · `write_file` · `edit_file` (with an **inline diff view**) · `list_directory` · `search_code` · `run_command` (live-streamed output, can be killed, accepts stdin) · `git_op` · built-in **terminal** pane · per-assignment folder organisation · workspace indexing · session save/export.

### Design capabilities
- **open-design library bundled in**: 140+ `DESIGN.md` design systems and 70+ skill templates (SaaS landing, dashboard, pitch deck, email marketing, finance report…). The agent reads these before it builds UI.
- **Self-review loop**: `browser_open`, `browser_click`, `browser_type`, `browser_screenshot` and `browser_read` (Playwright Chromium). In 2.0 the screenshots go to the model itself (on vision models), so NOVA really looks at what it built.
- **Live preview**: local projects render in the Preview pane through the bridge's file server, with automatic reload on save.
- **Document generation**: `create_document` produces Word (`.docx`), Excel (`.xlsx`) and PDF files.
- **Web research**: `web_search`, `web_fetch` and `web_browse` look up current docs and references.
- **Extensible skills**: drop a Python file into `bridge/skills/` that defines `TOOL_DEFINITION` + `execute()`. `reload_skills` hot-loads it with no restart.

---

## 4. Technical architecture

```
┌──────────────────────── NOVA desktop app (Electron 30) ────────────────────────┐
│  main.js        frameless window · IPC (files, folders, commands, dialogs)      │
│                 spawns + supervises the Python bridge (detached, hot-restart)   │
│  src/app.js     UI: chat, tool-call rendering, diff view, preview, terminal,    │
│                 sessions, themes, setup wizard, slash commands                  │
└──────────────────────────────┬──────────────────────────────────────────────────┘
                               │ HTTP + Server-Sent Events  (127.0.0.1:7823)
┌──────────────────────────────▼──────────────────────────────────────────────────┐
│  bridge/server.py   ThreadingHTTPServer · agent loop (≤60 rounds, compaction,   │
│                     watchdog) · 23 tools + MCP + skills · live-preview server   │
│  bridge/computer_use.py  screenshots · UI-Automation marks · SendInput · gate   │
│  bridge/mcp_client.py    MCP client (stdio + Streamable HTTP)                   │
│  istkc/             brain.py (memory) · models.py (routing, Codex OAuth)        │
│                     auth.py (team token) · chat.py                              │
└───────┬───────────────────┬───────────────────┬───────────────────┬─────────────┘
        │                   │                   │                   │
   OpenRouter /        Local machine       Playwright          open-design
   OpenAI / ChatGPT    files · shell · git  Chromium (headless) design systems
   OAuth / Ollama      desktop apps (GUI)   MCP servers         + skill templates
```

| Layer | Technology |
|---|---|
| Desktop shell | **Electron 30**, custom frameless window, dark glassmorphism UI, `highlight.js` for code |
| Front-end | Vanilla **JavaScript / HTML / CSS** (no framework), about 3,900 lines in `app.js` |
| Agent bridge | **Python 3.8+**, standard-library `ThreadingHTTPServer`, SSE streaming, thread-local context (`threading.local`) so tools and sub-agents share streaming callbacks |
| LLM client | **OpenAI Python SDK** pointed at OpenRouter / OpenAI / Ollama (`base_url` override); ChatGPT Plus via **Codex OAuth** with automatic token refresh |
| Models used | DeepSeek V4 Pro / Flash (default heavy/light), Qwen3-VL 235B (vision and computer use), Gemma 4 (free fallback), plus any OpenRouter model (Gemini, GPT, Qwen, GLM, Kimi, Grok, Mistral, Llama, Claude…) |
| Computer use | Pillow `ImageGrab` screenshots, Windows **UI Automation** (`uiautomation`) for set-of-marks, Win32 `SendInput` via `ctypes`, a `WH_KEYBOARD_LL` hook for the Esc kill switch; `pyautogui` on macOS/Linux |
| Connectors | **Model Context Protocol** 2025-06-18 (stdio + Streamable HTTP), implemented on the standard library |
| Tools | `ddgs` + `beautifulsoup4` (web), `playwright` (browser), `python-docx` / `openpyxl` / `fpdf2` (documents), `rich` / `questionary` (CLI) |
| Packaging | **electron-builder**: NSIS installer (Windows x64), DMG/ZIP (macOS Intel + Apple Silicon). The bridge ships in `extraResources` because Python cannot read files inside `.asar`. |
| CI/CD | **GitHub Actions** builds Windows and macOS installers on every `v*` tag and attaches them to a GitHub Release |
| Security | No secrets in source control. The team token is generated by an admin script, and only its SHA-256 hash is shipped (injected at build time from a GitHub Actions secret). Constant-time comparison, fail-closed when unconfigured, 30-day session expiry, rotation revokes all sessions. API keys stay in each user's local profile. The bridge listens on localhost only. |

### Repository layout
```
launch-nova.bat              one-click dev launcher (checks Python/Node, installs deps, starts app)
publish-to-github.bat        one-click build + release
scripts/set-team-token.py    admin: generate / rotate the team access token
.github/workflows/build.yml  CI: Windows + macOS installers on tag
iot-sk-coder/
  desktop/                   ← the NOVA app
    main.js  preload.js      Electron main process + secure IPC bridge
    src/                     UI (index.html, app.js, styles.css)
    bridge/server.py         Python agent server + tools
    bridge/skills/           drop-in custom tools
  istkc/                     brain, model routing, auth, chat (Python package)
  iot_sk_coder.py            original CLI front-end (NOVA's first generation)
open-design/                 bundled design-system library (third-party, see §5)
docs/                        screenshots, demo video, demo output
```

---

## 5. My contribution vs. open-source components

### Original engineering (written for this project)
| Component | What it is |
|---|---|
| **Electron app**: `main.js`, `preload.js`, `src/app.js`, `index.html`, `styles.css` | The whole desktop UI and process model: setup wizard, chat with streamed tool-call rendering, inline diff view, preview pane, integrated terminal, session browser, theme system, slash commands, attachment handling, bridge supervision with hot-restart and version check. |
| **Agent bridge**: `bridge/server.py` (~3,000 lines) | The HTTP/SSE server, agent loop, all tool definitions and their implementations, the continuation-nudge mechanism, context compaction, watchdog and budgets, retry/backoff and the model fallback chain, multi-agent threads, skills hot-loader, the live-preview file server, and the Playwright browser session manager. |
| **Computer use**: `bridge/computer_use.py` | Model-agnostic desktop control: capture and set-of-marks, Win32 input, the approval gate and action budget, the Esc kill switch, and the sensitive-input guard. |
| **MCP client**: `bridge/mcp_client.py` | Stdio and Streamable-HTTP transports, server lifecycle, tool namespacing to OpenAI function names, and result conversion. |
| **`istkc` package**: `brain.py`, `models.py`, `auth.py`, `chat.py` | Three-layer persistent memory with LLM distillation; multi-provider routing including the Codex OAuth refresh flow; team-token access control. |
| **Brand & UX** | The animated ASCII/SVG NOVA face (idle/blink/think states), app icon, and the colour themes. |
| **Packaging & delivery** | electron-builder config, NSIS installer script, macOS after-pack fix, GitHub Actions release pipeline, `launch-nova.bat`, `publish-to-github.bat`. |
| **Security** | Secret-free repository design: token generation and rotation script, hash-only verification, CI secret injection, fail-closed access gate. |
| **Hardening** | Adversarial stress tests (levels 1–7) that found and fixed the tool-round limit (8 → 25), ASAR path bugs, Windows UTF-8 console issues, and macOS bridge start-up after an OS update. |

Development was AI-assisted: I designed and directed the work and pair-programmed it with Claude Code (see co-authored commits).

### Integrated open-source components (not my work)
| Component | License | How NOVA uses it |
|---|---|---|
| [open-design](https://github.com/nexu-io/open-design) (bundled in `open-design/`) | Apache-2.0 | Design-system and skill-template library that the agent reads before building UI. Included unmodified. |
| [goose](https://github.com/block/goose) by Block | Apache-2.0 | Backend for NOVA's *first-generation CLI* (`iot_sk_coder.py`), rebranded. Excluded from this repo (`.gitignore`) and **not** used by the desktop app. |
| [Electron](https://www.electronjs.org/), [electron-builder](https://www.electron.build/) | MIT | Desktop runtime and packaging |
| [highlight.js](https://highlightjs.org/) (vendored) | BSD-3 | Syntax highlighting in chat |
| [openai-python](https://github.com/openai/openai-python) | Apache-2.0 | LLM client (used against OpenRouter/OpenAI/Ollama) |
| [Playwright](https://playwright.dev/python/) | Apache-2.0 | Headless browser for self-verification |
| ddgs, beautifulsoup4, python-docx, openpyxl, fpdf2, rich, questionary | MIT / BSD / LGPL | Web search, HTML parsing, document generation, CLI UI |
| AI models (DeepSeek, Gemma, etc.) | Provider terms | Accessed as hosted APIs; NOVA does not train or host models |

---

## 6. Installation & how to test it

### Option A: Install the app (recommended for testers)
Fastest route: run `scripts\quick-install.ps1` (see [Quick install](#-quick-install-windows-about-3-minutes)). By hand:

1. Open **[Releases](https://github.com/Yinkuz/nova-iot-stkitts/releases)** and download the latest `NOVA Setup x.y.z.exe` (Windows) or `.dmg` (macOS).
2. Install **Python 3.8+** ([python.org](https://www.python.org/downloads/); on Windows tick *"Add to PATH"*), then the bridge's packages:
   ```powershell
   pip install openai rich questionary ddgs beautifulsoup4 python-docx openpyxl fpdf2 pillow
   pip install uiautomation      # Windows: numbered UI marks for computer use (auto-installed on first use)
   pip install playwright; playwright install chromium   # optional: self-verification tools
   ```
3. Launch **NOVA** and enter the **team access token** (ask the IOT St. Kitts admin).
4. Choose a provider:
   - **OpenRouter**: paste an API key from [openrouter.ai/keys](https://openrouter.ai/keys) (the free models work for a smoke test).
   - **Ollama**: no key needed; install [Ollama](https://ollama.com) and `ollama pull` a model.
   - **ChatGPT Plus**: run `codex auth login` once, then pick *ChatGPT*.

### Option B: Run from source (developers)
Requirements: **Windows 10/11 or macOS**, **Node.js 18+**, **Python 3.8+**, git.

```powershell
git clone https://github.com/Yinkuz/nova-iot-stkitts.git
cd nova-iot-stkitts
.\launch-nova.bat
```
On first setup, an admin configures the team token. This generates a strong random token, saves it to `%USERPROFILE%\.nova-admin\team-token.txt` (owner-only, outside the repo), and writes its hash to a git-ignored file:
```powershell
python scripts\set-team-token.py
```
`launch-nova.bat` checks Python/Node, runs `npm install` and `pip install -r requirements.txt`, clears any stale bridge on port 7823, creates a desktop shortcut, and starts the app.

To do the same by hand (any OS):
```bash
cd iot-sk-coder/desktop
pip install -r bridge/requirements.txt
pip install playwright && playwright install chromium   # optional: enables self-verification tools
npm install
npm start
```

Build an installer: `npm run dist` (Windows), or push a `v*` tag to trigger CI. CI needs the repository secret `NOVA_TEAM_TOKEN_SHA256`, which the script above prints.

### Test script (about 5 minutes)
Follow these steps to check the core claims yourself:

1. **Agent + self-check.** Click **📁** to set the workspace to an empty folder, then send:
   > *Build a single-file HTML Pomodoro focus timer called 'Island Focus' with a dark glass UI, a circular SVG progress ring, Start/Pause/Reset and a session counter. Save it as pomodoro.html, then open it in the browser and test it.*

   Expected: a plan, then the `write_file` → `browser_open` → `browser_click` → `browser_screenshot` tool rows, and a working `pomodoro.html` in your folder.
2. **Editing with diff.** Send *"make the accent colour gold"*. Expected: an `edit_file` row with an inline red/green diff.
3. **Memory.** Click **🧠 /memory** and **Save now**, start a **+ New Session**, and ask *"what did we build last session?"*
4. **Model switch.** Open **⚙ /model**, switch between *Auto* and *Manual* routing or change provider, and confirm the badge next to the session title changes.
5. **Terminal / git.** Open **⌨ /term** and **⎇ /git** in a git repo.
6. **Live preview (2.0).** After step 1, open **🌐 /preview**. The timer renders inside NOVA. Ask NOVA to change a colour and the preview reloads by itself.
7. **Computer use (2.0).** Pick a vision model (e.g. *Qwen3 VL 235B*) and send *"Use my computer: open Notepad and write a three-line shopping list."* Expected: the approval card with NOVA's plan. Approve, then watch NOVA minimise itself, show the STOP bar, and work. Press **Esc** at any time to take back control.
8. **MCP (2.0).** Copy [`docs/mcp.example.json`](docs/mcp.example.json) to `%USERPROFILE%\.iot-st-kitts-code\mcp.json`, edit the paths, run `/mcp reload`, and ask NOVA to use one of the listed tools.

Health check while the app is running: `http://127.0.0.1:7823/health` returns the version, auth state and brain stats.

---

## 7. Demo video

**[docs/video/nova-demo.mp4](docs/video/nova-demo.mp4)** (2 min 04 s, 1440×900, captioned, no audio)

| Time | Segment |
|---|---|
| 0:00 | Title |
| 0:07 | Team access gate |
| 0:15 | Workspace tour |
| 0:25 | **Live, unedited agent run**: prompt → plan → `write_file` → headless browser test → summary (about 68 s of real time, slightly compressed) |
| 1:16 | Inline tool-call transparency |
| 1:26 | The app NOVA built, running |
| 1:37 | Brain memory |
| 1:47 | Model routing |
| 1:57 | How to try it |

---

## 8. Known limitations & roadmap

Fixed in 2.0: the Preview pane can now show local `file://` projects (live reload), and long tasks have a watchdog, goal checkpoints, compaction and budgets (the planned orchestrator/monitor).

- **Computer use** works on the **primary monitor**. Native Windows apps expose rich UI marks; Chromium/Electron apps expose fewer, so NOVA falls back to the coordinate ruler there. Accuracy depends on the model: GUI-trained vision models (Qwen3-VL, GPT-5.4, Gemini 3.5, GLM-5V) do best.
- **macOS computer use** needs `pip install pyautogui` plus Screen Recording and Accessibility permissions. It has had less testing than Windows.
- **MCP**: tools are supported; MCP *prompts*, *resources browsing* and *sampling* are not yet exposed. Servers that need OAuth require a token in `headers`.
- **macOS builds** are produced by CI but have had less real-world testing than Windows.
- **Next generation** (in development, not yet in this repo): a CLI agent with saved *provider profiles* for switching between OpenAI, OpenRouter, Gemini, Codex OAuth, Ollama, DeepSeek and GitHub Models.

---

<sub>© IOT St. Kitts Engineering. All rights reserved. Third-party components remain under their own licenses (see §5).</sub>
