# JARVIS

A local-first voice assistant for Arch Linux + Hyprland. It talks to **Ollama** and
**LM Studio** on localhost, hears you through **faster-whisper**, speaks through
**Piper**, and can actually operate your desktop through a guarded tool layer.

Audio, transcripts, model calls, and tool execution stay on this machine. When you
ask for web research, Jarvis sends the search query to a search engine and fetches the
sources you asked it to read; everything else remains local.

The company logo is bundled with the app: the web UI uses the transparent white mark on
its dark background (with a faint watermark behind the chat) and the transparent black
mark as the favicon for light browser themes; the desktop popup uses the white mark. The
assets live in `ui/public/` and `overlay/` so a fresh clone is branded out of the box.

```
┌──────────────────────────── Hyprland desktop ────────────────────────────┐
│  React UI (browser)  ◄── WebSocket ──►  FastAPI backend                   │
│  chat · orb · approvals                ├─ LLM router (Ollama / LM Studio) │
│                                        ├─ faster-whisper STT              │
│                                        ├─ Piper TTS (EN + TA)             │
│                                        └─ tool registry + approvals       │
└──────────────────────────────────────────────────────────────────────────┘
```

## Features

- **Two providers, one chat** — switch between Ollama and LM Studio from the header;
  models are listed live from `:11434` and `:1234`.
- **Push-to-talk voice** — hold the mic button, `Space`, or the Copilot key;
  release to send. English and Tamil are recognised automatically (best match among
  `stt.languages`).
- **Continuous conversation** — toggle hands-free mode in the header or with
  **Copilot + Right Shift** in either order. Jarvis listens again after every reply
  until you toggle it off (the shortcut is handled by the backend, because Hyprland
  cannot tell the two Shift keys apart).
- **Server start/stop** — press **Copilot + Right Alt + Right Shift** to start the
  backend and overlay when they are not running, and add **Left Alt** to stop them.
  A small systemd user service owns both chords from outside the backend, so they
  work while Jarvis is stopped. The backend and overlay are separate user services,
  so restarting the hotkey listener never interrupts a running Jarvis. If the backend
  is already healthy the start chord only repairs a missing overlay; it does not
  restart a working server. The stop chord leaves the hotkey listener running so the
  start chord can bring Jarvis back.
- **On-screen presence** — a small, click-through overlay appears at the bottom of the
  focused monitor while Jarvis is listening, thinking, speaking, waiting for approval,
  running a task, or playing media. The active object stays visible until the job
  finishes, then a short completion toast shows for about three seconds.
- **Spoken replies** — Piper sends sentence-by-sentence audio while the model is still
  streaming. Press the stop button, hit `Esc`, or start a new push-to-talk turn to
  interrupt.
- **Desktop control** — open apps, browse, search the web, read/write files, manage
  volume/media/brightness, take screenshots, type text, send notifications, lock the
  screen, run shell commands, and remember facts.
- **YouTube and media** — ask for a song or video and Jarvis resolves it with `yt-dlp`
  and plays it in `mpv` over a private IPC socket. `mpv-mpris` publishes the track to
  the desktop, so the `ii` top-bar media widget shows the title, artist, and progress.
  Music requests use an audio-only player; movie, trailer, and video requests open a
  visible mpv window, and Jarvis restarts the player when switching between the two.
  “Pause”, “resume”, “next”, “previous”, and “stop” work even when the player is
  unfocused, with `playerctl` and browser shortcuts as fallbacks.
- **Live document writing** — ask for a document, report, letter, notes, essay, or
  resume in Markdown, text, HTML, DOCX, PDF, ODT, or RTF. The text streams into the
  built-in editor as it is written, is saved in `~/Documents/Jarvis` (or the active
  project), and binary formats are exported with LibreOffice.
- **Source-backed research** — ask for research, an R&D analysis, a literature review,
  due diligence, or a market comparison. Jarvis searches the web, reads the pages,
  writes a cited report with references, streams it into the editor, and saves the
  requested format. It refuses to treat a local CSV or database as a web topic.
- **Playlists** — create, extend, list, play, and delete local playlists. A track can be
  a song search, a YouTube URL, or a local media path. Playback uses the same `mpv` +
  `mpv-mpris` path as a single song, so the `ii` media bar stays in sync.
- **Local data analysis** — read CSV, TSV, JSON, JSONL, TOML, YAML, PDF, DOCX,
  spreadsheets, and SQLite. A deterministic profiler supplies authoritative totals and
  grouped sums; structured-data reports are written from that profile instead of model
  arithmetic and save next to the source as `<stem>-analysis.<format>`.
- **Specialist agents** — delegate a self-contained job to the `research`, `document`,
  `media`, `app`, or `data` agent. Each agent has a restricted tool subset and cannot
  delegate again; jobs run one at a time so the overlay and approvals stay coherent.
- **Desktop-app automation** — open or focus an app, then type, press keys, click,
  scroll, or run a multi-step `app_task`. A whole GUI sequence is approved once in the
  popup; individual clicks and keystrokes still require approval.
- **Task-aware popup** — the overlay shows a compact capsule with the current object,
  a kind badge (`MEDIA`, `DOCUMENT`, `COMMAND`, `FILE`, …), live media progress, and a
  completion state. The in-window banner mirrors the job and clears shortly after it
  finishes.
- **Delegated file access** — grant a folder or file at runtime by saying
  “I give you access to /absolute/path”. The grant persists, appears in the UI, and
  unlocks read/write tools for that path. File changes stream to the UI with a diff.
- **Safety by default** — risky actions ask for approval in the desktop popup; the web
  UI is optional and never gates a tool. Explicit grants bypass only the per-write
  prompt (never shell approval); secrets folders and critical system paths are
  protected; dangerous shell patterns are blocked; every action is audited in SQLite.
- **Local memory** — conversations and remembered facts persist in `data/jarvis.db`.

## Requirements

Tested on Arch Linux / Hyprland (Wayland) with an RTX 4060 8 GB.

System packages:

```bash
sudo pacman -S --needed \
  python uv nodejs pnpm ffmpeg portaudio \
  pipewire pipewire-pulse \
  grim slurp wtype ydotool wl-clipboard \
  hyprland hyprlock playerctl brightnessctl libnotify xdg-utils \
  yt-dlp mpv libreoffice-fresh
```

`yt-dlp` and `mpv` enable YouTube playback. LibreOffice (`soffice`) is only needed for
DOCX/PDF/ODT/RTF export; without it Jarvis keeps the editable Markdown source. Web
research also needs outbound HTTPS to the search engine and the source pages; local chat,
playback, data analysis, and GUI automation do not.

For the media title to appear in the Quickshell `ii` bar, mpv needs the
**mpv-mpris** plugin. Install it system-wide (`mpv-mpris` from the AUR) or place
`mpris.so` at `~/.local/lib/jarvis/mpv-mpris/mpris.so`; Jarvis loads that local copy
explicitly when it launches mpv. Verify with `playerctl -l` while something plays — an
`mpv.instance-*` entry should appear.

- **Ollama** running (`systemctl --user status ollama` or `ollama serve`).
- **LM Studio** is optional: open it and start *Developer → Local Server* on port 1234.
- A model with tool-calling support. Good picks: `llama3.1:8b`, Qwen 3.x, or a
  Qwen2.5-Coder/Instruct model.
- **Quickshell** for the desktop overlay (`qs`). It is already installed if you use the
  Illogical Impulse desktop; the overlay runs as a separate config and does not touch it.

## Setup

```bash
cd ~/jarvis
bash scripts/setup.sh          # venv + deps + Piper voices (en + ta)
```

If the voices are already downloaded this is instant. The Whisper model is downloaded
on first launch into `models/whisper/`.

Start it:

```bash
# Development (hot reload, UI on :5173)
bash scripts/dev.sh

# Production-ish (built UI served by the backend on :8765)
bash scripts/run.sh
```

Open <http://127.0.0.1:8765> (or :5173 in dev mode).

`run.sh` also starts the desktop overlay and stops it when the backend exits. If you
start the backend another way, control the overlay separately:

```bash
bash scripts/overlay.sh start     # also: stop, restart, status
```

The start/stop shortcuts use independent systemd user services instead of `run.sh`;
see [Server start/stop shortcut](#server-startstop-shortcut). `run.sh` remains the
simple manual/development launcher.

### Desktop overlay

A separate Quickshell config in `overlay/` draws a WhisperFlow-style capsule at the
bottom centre of the focused monitor. It appears while Jarvis is active or working:

- **Listening** — a live microphone-level meter and "Speak now — release to send".
- **Thinking** — the recognised transcript while the model works.
- **Speaking** — the answer as it streams from the model.
- **Working** — the current object stays in the capsule for documents, shell commands,
  file operations, and other tools, with a small kind badge.
- **Media** — “Now playing”, the track title, and a progress bar; the job remains until
  playback stops.
- **Approval** — a card above the capsule shows the tool, risk level, and command
  preview, with **Approve**, **Deny**, and **Always approve** buttons. The request
  stays on screen until you decide or the approval timeout denies it. **Enter**
  approves and **Esc** denies while a decision is pending.
- **Done / Stopped / Failed** — a short completion toast (about three seconds) after
  Jarvis finishes speaking, then the capsule fades out.

**Always approve** remembers the exact tool call, including its arguments. Repeating
that same request runs without another prompt; a different command or a different
argument still asks first. For `run_command`, an omitted working directory, `~`, and
the home path are treated as the same call so the model cannot force a new prompt by
adding a redundant `cwd`. Remembered entries are stored in SQLite alongside the
other Jarvis data and can be inspected or cleared:

```bash
curl -s http://127.0.0.1:8765/api/approvals/remembered
curl -s -X DELETE http://127.0.0.1:8765/api/approvals/remembered
curl -s -X DELETE 'http://127.0.0.1:8765/api/approvals/remembered?key=...'
```

The backend publishes the state to `$XDG_RUNTIME_DIR/jarvis-overlay.json`; the QML
watches that file, so the overlay needs no WebSocket client of its own. The window uses
the Wayland overlay layer. The capsule itself is click-through, and only the approval
card takes pointer input. While a decision is pending the overlay temporarily holds
keyboard focus so Enter and Esc act immediately; normal focus returns when the approval
is resolved. It follows the focused monitor and leaves the existing `ii` Quickshell
configuration alone.

Approvals are handled in the popup: the buttons post to
`POST /api/approvals/{call_id}` from a short-lived `curl` process. The browser UI shows
the job and transcript but intentionally has no approval buttons, so a tool prompt
never waits on a browser tab. The endpoint remains available as a fallback for scripts.

### Copilot-key hotkey

Jarvis reads the keyboard events directly from `/dev/input/event*` (the user must be in
the `input` group). That is the only reliable way to tell **Right Shift** apart from
Left Shift on Hyprland, which treats both as the same modifier:

- **Copilot alone** — push-to-talk (press starts, release stops).
- **Copilot + Right Shift** — toggle continuous conversation. Press the two keys in
  either order; if the Copilot press already started a PTT capture, it is cancelled
  without transcribing before the mode flips.
- **Copilot + Right Alt + Right Shift** — start the Jarvis server (see below).
  Right Alt is reserved for this chord, so it does not toggle continuous mode and
  cancels a PTT capture started by the Copilot key. The chord is armed by Right Alt
  while Copilot is held, so releasing Right Alt before Right Shift still activates
  instead of accidentally toggling continuous mode.
- **Copilot + Right Alt + Right Shift + Left Alt** — stop the Jarvis backend and
  overlay. The stop chord is a superset of the start chord, so the listener waits
  briefly before starting; adding Left Alt during that window cancels the start and
  stops Jarvis instead. The hotkey listener stays running so the start chord can
  bring Jarvis back.

The listener is enabled by `[hotkeys] enabled = true` in `config.toml`. Check
`/api/health`; it reports `"hotkeys": true` when the listener opened the devices. If
not, add yourself to the `input` group (`sudo usermod -aG input "$USER"`, then log out
and back in) or set `[hotkeys] enabled = false` and use the Hyprland fallback below.

Do **not** keep the old Hyprland push-to-talk binds when the backend listener is
active, or the Copilot key will trigger both. The helper script now removes the managed
block by default:

```bash
bash scripts/hypr-binds.sh            # remove Hyprland fallback binds
bash scripts/hypr-binds.sh --install  # install Hyprland-only push-to-talk fallback
bash scripts/hypr-binds.sh --remove   # remove the managed block
```

`--install` writes a marked block to `~/.config/hypr/custom/keybinds.lua` and reloads
Hyprland. The Copilot key is `Super+Shift+F23`; current xkeyboard-config maps it to the
`XF86Assistant` keysym, which is unreliable to bind, so the fallback uses the keycode
(XKB keycode 201). That fallback only supports push-to-talk; it cannot detect Right
Shift, so continuous mode must be toggled from the header or the API in that setup.
`Super+J` is deliberately left alone (it is already bound to your bar toggle). Holding
the Copilot key first stops any speech/response in progress, so it doubles as barge-in.
If the key does nothing, run `wev`, press the key, and use its reported keycode (XKB
keycode, not the evdev code) in place of `201`.

### Server start/stop shortcut

The backend listener cannot start or stop a backend that is not running, so a
separate systemd user service owns **Copilot + Right Alt + Right Shift** (start) and
**Copilot + Right Alt + Right Shift + Left Alt** (stop). It reads the same
`/dev/input/event*` devices, launches `scripts/start-server.sh` or
`scripts/stop-server.sh`, and waits for `/api/health` to become ready when starting.
Because the service is outside the backend, the shortcuts work even after the server
has been stopped. The stop script leaves `jarvis-hotkey.service` running so the start
chord still works.

Jarvis is split into three user services:

| Unit | Purpose |
| --- | --- |
| `jarvis-hotkey.service` | Reads the start/stop chords; enabled at login. |
| `jarvis-backend.service` | Runs uvicorn directly from `backend/`. Started on demand. |
| `jarvis-overlay.service` | Runs the Quickshell overlay with `QT_QPA_PLATFORM=wayland`. Started on demand. |

Install the units from this repository once:

```bash
mkdir -p "$HOME/.config/systemd/user"
for unit in jarvis-hotkey jarvis-backend jarvis-overlay; do
  ln -sf "$HOME/jarvis/scripts/$unit.service" \
    "$HOME/.config/systemd/user/$unit.service"
done
systemctl --user daemon-reload
systemctl --user enable --now jarvis-hotkey.service
systemctl --user status jarvis-hotkey.service
```

Only the hotkey listener is enabled at login. The backend and overlay are started by
the start chord, so a stopped Jarvis stays stopped until you ask for it. Do not
enable `jarvis-backend.service` or `jarvis-overlay.service` unless you want Jarvis
running permanently.

`scripts/start-server.sh` starts the backend and overlay if needed, restarts a
backend service that is active but not healthy, and repairs a missing overlay when
the backend is already up. `scripts/stop-server.sh` stops the overlay and backend
(and reaps a manually started backend or Jarvis media player), but never stops the
hotkey listener. Both are safe to run by hand:

```bash
bash scripts/start-server.sh
bash scripts/stop-server.sh
systemctl --user status jarvis-backend.service jarvis-overlay.service
```

Restarting `jarvis-hotkey.service` only restarts the key listener; the backend and
overlay keep running in their own cgroups. Logs are written to
`$XDG_RUNTIME_DIR/jarvis-server.log` and `$XDG_RUNTIME_DIR/jarvis-overlay.log`.
Check the listener with `journalctl --user -u jarvis-hotkey.service -f`.

The overlay unit sets `QT_QPA_PLATFORM=wayland` because a systemd service does not
inherit the interactive shell's Qt environment. Without it, Qt can fall back to xcb,
try a stale `DISPLAY`, and exit with `could not connect to display`. `overlay.sh`
applies the same default when you start the overlay manually.

## Configuration

Edit `config.toml`, then restart the backend.

| Key | Default | Notes |
| --- | --- | --- |
| `llm.provider` | `ollama` | `ollama` or `lmstudio` |
| `llm.model` | `llama3.1:8b` | Overridden live by the header picker |
| `llm.temperature` | `0.6` | Sampling temperature |
| `llm.max_tool_rounds` | `6` | Maximum model/tool rounds per turn |
| `llm.num_ctx` | `8192` | Ollama context window; 4096 truncates the system prompt plus 40 tool schemas |
| `llm.max_output_tokens` | `2048` | Per-request output cap (`num_predict` for Ollama, `max_tokens` for LM Studio) |
| `llm.document_max_output_tokens` | `4096` | Larger cap for documents and research reports |
| `llm.turn_timeout_seconds` | `240` | Abort a hung turn and return to idle; `0` disables |
| `stt.model` | `medium` | Better English/Tamil accuracy than `small` |
| `stt.device` | `auto` | Falls back to CPU if CUDA libs are unavailable |
| `stt.cpu_threads` | `12` | Encoder/decoder threads when Whisper runs on CPU |
| `stt.language` | `auto` | Force `en` or `ta` if detection is noisy |
| `stt.languages` | `["en", "ta"]` | In `auto` mode, the best match among these wins |
| `stt.beam_size` | `5` | Higher is more accurate; `1` is fastest |
| `tts.en_voice` / `tts.ta_voice` | see file | Piper voices in `voices/` |
| `tools.allowed_roots` | `["~"]` | Always-available roots; writes still ask for approval |
| `tools.approval_timeout_seconds` | `120` | Timeout = deny |
| `hotkeys.enabled` | `true` | Read `/dev/input` for Copilot / Copilot+Right Shift; Right Alt is reserved for the server start/stop chords |

`medium` is the default because it handles Tamil names and quiet speech better than
`small`; on a CPU it takes roughly 2-3 seconds for a short push-to-talk clip with
`stt.cpu_threads = 12`. `large-v3-turbo` is similar in accuracy but slower on CPU. If
the LLM and Whisper together exceed 8 GB VRAM, set `stt.device = "cpu"` — your CPU
keeps latency reasonable and leaves the GPU entirely to the LLM.

The full system prompt plus the 40-tool schema is about 4900 tokens. Ollama's old
4096 context truncated that, which made small models print raw JSON, pick the wrong
tool, or invent actions. `llm.num_ctx = 8192` leaves room for the instructions, tools,
and recent conversation. The backend also keeps only the last 12 messages in context
and removes raw tool-call JSON left by earlier turns. Tool schemas are attached only
when a turn looks like an action, a live-data request, or a reply to Jarvis's own
question; greetings, thanks, and ordinary questions are answered without tools.
`llm.turn_timeout_seconds` is a last-resort guard against a hung model or tool, not a
normal latency target.

## Voice pipeline

1. Backend records 16 kHz mono from the default PipeWire input. The input is kept at
   a conservative analog gain to avoid clipping the codec; quiet speech is boosted in
   software before transcription.
2. Silence is trimmed, then faster-whisper transcribes with `stt.beam_size`. `auto`
   mode picks the most likely language among `stt.languages` (this stops Tamil being
   misread as Malayalam).
3. The transcript is sent to the active provider. Tool schemas are included only for
   action-like, live-data, delegation, or follow-up turns; conversational turns are
   asked to answer directly so a small model does not call `notify` for a greeting.
4. Text streams to the UI; complete sentences are synthesized by Piper and played
   through the default sink. Playback is a supervised `pw-play`/`paplay` subprocess
   (sound-device fallback), so a suspended sink or EasyEffects restart can't freeze
   the speech worker; stopping or a new push-to-talk request terminates it.
5. If the model requests a tool, the UI shows the call; `confirm`-risk tools wait for
   **Approve/Deny** before executing. File writes inside an explicit grant are the one
   exception, so the edit loop stays real-time. Some local models print the call as
   JSON text instead of using the native tool-call field; the backend recovers valid
   and common malformed JSON instead of speaking it, and strips any leftover raw JSON
   from the conversation history.
6. The tool result goes back to the model for a short spoken summary; file edits are
   also broadcast to the sidebar with a diff. A turn that hangs is aborted after
   `llm.turn_timeout_seconds` and the overlay returns to idle instead of staying on
   "thinking" forever.

### Continuous conversation

Toggle it with the **continuous** button in the header or **Copilot + Right Shift**
(either order; Right Alt is reserved for the separate server start/stop chords). The
backend keeps a single flag, exposes it over `/api/continuous` and
the WebSocket, and broadcasts changes to every connected UI. Turning it on starts
listening immediately; turning it off cancels the current capture without sending
silence to Whisper. After a reply, Jarvis waits for Piper to finish speaking and then
re-arms the microphone. Typing a message in the UI cancels the active capture for that
turn so the microphone does not record Jarvis's own speech.

## Tools

| Tool | Risk | What it does |
| --- | --- | --- |
| `open_app`, `open_url` | safe | Launch applications / open URLs in Brave |
| `play_youtube` | safe | Resolve a song/video with `yt-dlp` and play it in `mpv` |
| `research_report` | safe | Search, fetch sources, write a cited report, and export it |
| `create_playlist`, `add_to_playlist`, `list_playlists`, `play_playlist` | safe | Local playlist management and playback |
| `delete_playlist` | **confirm** | Remove a local playlist |
| `web_search` | safe | Brave search top results (fetched with `curl`) |
| `read_data`, `query_sqlite` | safe | Structured-file preview + deterministic profile, read-only SQL |
| `list_windows`, `focus_window` | safe | Hyprland window control |
| `search_files`, `read_file`, `list_dir` | safe | File browsing within allowed roots + grants |
| `clipboard`, `notify`, `system_info` | safe | Clipboard, notifications, time/battery/volume |
| `set_volume`, `media_control`, `brightness` | safe | mpv IPC / playerctl / brightnessctl |
| `screenshot` | safe | `grim` full-screen capture |
| `write_file` | **confirm\*** | Create/overwrite a file |
| `edit_file` | **confirm\*** | Replace an exact string in a file and emit a diff |
| `type_text`, `press_keys` | **confirm** | `wtype` into the focused window |
| `mouse_click`, `scroll` | **confirm** | `ydotool` mouse control in logical screen coordinates |
| `app_task` | **confirm** | One-approval multi-step GUI sequence (open/focus, type, key, click, scroll, wait) |
| `delegate_task` | safe | Run a self-contained job in a specialist agent |
| `open_path` | safe | Open a document or folder in its default app |
| `lock_screen` | **confirm** | `hyprlock` |
| `run_command` | **confirm** | Shell with denylist and 90 s timeout |
| `remember`, `recall` | safe | SQLite-backed long-term facts |

Blocked outright: `sudo`, `su`, `mkfs`, `dd if=`, raw disk writes, `rm -rf /`,
`chmod -R 777 /`, piping `curl`/`wget` into a shell, shutdown/reboot.

\* `write_file` and `edit_file` normally ask for approval. Inside a folder or file that
you explicitly granted, the approval is skipped so edits happen immediately. Shell
commands still always require approval.

## File access and live edits

Jarvis starts with `tools.allowed_roots` (home by default) available for reading, but
writes there ask for approval. The current account is always used for home paths:
Jarvis is told the real username and home directory and must not substitute a
placeholder such as `/home/user`. To work in another folder, grant it by voice or
from the **File access** card in the right sidebar:

```text
I give you access to ~/projects/myapp
I give you access to ~/Documents/notes.md
I give you read access to /mnt/archive
I revoke access to /mnt/archive
```

Or type an absolute path into the sidebar and press **+**. Grants are stored in
`data/jarvis.db`, survive restarts, and are shown in the sidebar with read/write mode.
Revoke one with the **×** button.

After a write grant, the model can use `read_file`, `edit_file`, and `write_file`
without a per-change approval prompt. Every change is broadcast to the UI in real time
as a **File activity** card, including a unified diff for edits and writes. This is the
Claude Code-style edit loop: inspect, apply a targeted string replacement, and review
the diff.

### Active project

Say (or type) any of these to focus Jarvis on one folder:

```text
use project jarvis
set the active project to ~/projects/myapp
work on the jarvis project
which project am I working on
clear the active project
```

While a project is active, ambiguous names resolve inside it first. For example
`read config.toml` opens `~/jarvis/config.toml` instead of asking. Relative paths like
`src/app.ts` and new files like `notes/today.md` are also created under the active
project. The current project appears in the **Active project** card and can be set or
cleared there directly. Granting a folder that looks like a project (`package.json`,
`pyproject.toml`, `.git`, …) also makes it active automatically, and revoking that grant
clears it.

### Name-based files, disambiguation and undo

You do not need full paths. `open the jarvis folder`, `read config.toml in jarvis`,
and `edit README.md` all work; Jarvis searches the active project, the current folder,
grants, and home. If a name genuinely matches several files, it lists the candidates
instead of guessing. The UI renders each candidate as a button (and offers a **Grant
access** button when a path is outside the allowed folders).

After Jarvis writes or edits a file, say `undo that` (or ask it to undo the last file
change). The previous content is restored, or a newly created file is removed. The last
20 changes in a session can be undone.

### File browser and editor

Click the folder icon in the header (or **Browse files** in the Active project card) to
open the built-in browser. It starts in the active project, or home when none is set, and
only shows locations the current grants allow. Click a folder to enter it, click a text
file to edit it, then **Save**. Saves are user-initiated, record an undo entry, and appear
in **File activity** with a diff. **Undo** restores the last Jarvis or editor change.
File-activity entries also have an **Open in editor** action.

The popup is expandable: use the maximize button, double-click **Files**, or press **E**
while you are not typing in the editor. Drag the bottom-right corner to resize it freely.
**Esc** restores an expanded popup before closing it.

### Live document writing

Ask for a document naturally:

```text
write a document about the history of Tamil cinema
draft a letter to my landlord in docx
create a report on AI safety in pdf
write notes about today's meeting in markdown
write a resume as ~/Documents/resume.pdf
```

Jarvis detects the document request, chooses a title and format, and streams the text
into the built-in editor as the model writes it. Format words (`markdown`, `text`,
`html`, `docx`, `pdf`, `odt`, `rtf`) choose the output; a generic document defaults to
DOCX and notes/summaries default to Markdown. Files go to `~/Documents/Jarvis` unless
an active project is set or you give an explicit path. A quoted path with a supported
extension is used exactly when it is inside an allowed folder.

The editor opens automatically and shows the live text. For binary formats the editor
shows the editable Markdown source and the header displays the exported file path;
LibreOffice performs the DOCX/PDF/ODT/RTF conversion when writing finishes. If
LibreOffice is unavailable, the Markdown source is kept and the UI shows the export
error. The editor is read-only while the document is streaming; after it finishes you
can edit and **Save** the source. Stopping a document leaves the partial text in the
editor as unsaved content rather than silently writing a half-finished file.

Safety boundaries:

- Only you can create grants — the model has no grant tool, so prompt injection from a
  web page or file cannot silently widen its access.
- `/`, `/boot`, `/dev`, `/etc`, `/proc`, `/root`, `/sys`, `/usr`, and `/var/lib` are
  refused, along with `.ssh`, `.gnupg`, `.password-store`, and keyring folders.
- Read-only grants reject writes even if the model asks for one.
- `run_command` remains **confirm** even inside a granted folder.

## Research, playlists, data, and agents

### Research and R&D reports

Ask for a research-shaped job:

```text
do a short R&D analysis on local-first AI assistant architectures
research the current solid-state battery market and save a PDF
write a due-diligence brief on small language models, with sources
```

Jarvis searches the web, fetches the result pages, extracts readable text from HTML
and PDFs, and writes a report with an executive summary, findings, caveats,
recommendations, and a references list. URLs the model forgot are appended under
`## Source links`. Reports default to DOCX; say `pdf`, `md`, `html`, `odt`, `rtf`, or
`txt` to choose another format. They are saved in `~/Documents/Jarvis` with a clean
topic-based filename (or at an explicit path) and stream into the editor while they are
written.

Research uses the network, but it does not hijack local analysis. A request that points
at a CSV, database, spreadsheet, or other local file stays on the local-data path; say
“web research” or “online research” if you really want to search the internet about a
local file's subject. `research_report` also refuses a topic that resolves to a local
dataset and points you back to `read_data` or `query_sqlite`.

### Playlists

Playlists live in the same SQLite database as the conversation history:

```text
create a playlist called Focus with Kun Faya Kun and Tere Bina
add "Inner Engineering" to Focus
list my playlists
play Focus
play Focus shuffled
delete the Focus playlist
```

A track can be a song search (`Kun Faya Kun A R Rahman`), a YouTube URL, or a local
media file path. The model may send tracks as an array, a JSON string, or comma/newline
text; objects with a `name`/`title` and `artist` become searchable track strings.
Placeholder entries such as `other tracks to add`, `remaining songs`, `etc.`, or `...`
are rejected instead of being saved as fake tracks. Creating a playlist with an
existing name replaces its tracks, while `add_to_playlist` creates a missing playlist.
Playback uses the same `mpv`/`mpv-mpris` pipeline as `play_youtube`, so the `ii` media
bar shows the title and progress. `media_control` pauses, resumes, skips, goes back, or
stops the current playlist.

### Local data analysis

`read_data` handles CSV, TSV, JSON, JSONL, TOML, YAML, PDF, DOCX, spreadsheets, and
SQLite. For CSV/TSV/JSON/JSONL/SQLite it starts with a deterministic profile — row and
column counts, numeric sums/means/min/max, categorical counts, and grouped numeric
totals — followed by the raw preview. The profile is authoritative: agents are told to
copy those totals rather than re-add preview rows. `query_sqlite` runs read-only
`SELECT`/`WITH`/schema `PRAGMA` queries for deeper analysis.

Data report requests save next to the source as `<stem>-analysis.<format>`:

```text
analyze ~/Documents/Jarvis/sales.csv and write a short PDF report
analyze ~/Documents/Jarvis/sales-data.db and give me the totals
```

For CSV, TSV, JSON, JSONL, and SQLite, the whole report is generated from the profiler:
the executive summary, findings, highest/lowest comparisons, caveats, recommendations,
and calculations appendix all use the same source-backed figures. No model is asked to
re-add rows or choose a winner, so a low-capability local model cannot contradict the
totals. Unstructured files with no usable profile (for example a PDF or a text document)
fall back to the model, with a profiler appendix only when one is available. Existing
files are not overwritten; Jarvis adds a numeric suffix instead. Web research,
delegation, media, and GUI tools are excluded from local-data turns.

### Specialist agents and app automation

Say “delegate” (or name the agent) to hand a self-contained job to a specialist:

```text
use delegate_task with the data agent to analyze sales.csv and report totals
use the media agent to play my Focus playlist
use the research agent to find a current source on local-first assistants
ask the document agent to write a one-page project brief
use the app agent to open xterm and run echo hello
```

The available roles are `research`, `document`, `media`, `app`, and `data`. Each role
gets only the tools it needs; sub-agents cannot delegate recursively. Delegations run
sequentially so a sub-agent's media job or approval cannot fight with the orchestrator's
overlay card.

For GUI work, `app_task` bundles a sequence — open/focus an app, type text, press keys,
click, scroll, wait, or open a URL — under one popup approval. Individual `mouse_click`
and `scroll` calls still ask separately, and `mouse_click` coordinates are in Hyprland's
logical screen space (the same values reported by `hyprctl cursorpos`). The exact
normalized call is what “Always approve” remembers, so the same GUI sequence can run
again without a prompt while a changed sequence asks again.

## Tests

Run the backend unit tests and a production UI build with:

```bash
./scripts/test.sh
```

The tests cover grant/release command parsing, path and name resolution (including
active-project context), blocked paths, full-access targets, file undo, approval
memory (including exact-call reuse), research intent/topic extraction, deterministic
local-data profiling, report generation and appendix replacement, playlist CRUD and
placeholder filtering, `app_task` argument normalization, Copilot hotkey chord handling
(including early Right Alt release), raw/malformed tool-call recovery, history
sanitization, tool gating for conversational turns, turn timeouts, and specialist-agent
tool restrictions.

## Project layout

```
jarvis/
├─ config.toml
├─ backend/app/
│  ├─ main.py           FastAPI app, REST, WebSocket
│  ├─ agent.py          tool-calling loop + chat serialisation
│  ├─ toolcalls.py      JSON text/malformed tool-call recovery, history cleanup
│  ├─ providers/        ollama.py, lmstudio.py
│  ├─ voice/            stt.py, tts.py, mic.py, audio_utils.py
│  ├─ tools.py          tool registry, safety, approvals
│  ├─ research.py       web research, local-data profiling, report post-processing
│  ├─ documents.py      document plans, format export, save logic
│  ├─ agents.py         specialist roles and sequential delegation
│  ├─ access.py         persistent file grants, command parser, file events
│  ├─ approvals.py      pending-action futures and exact-call memory
│  ├─ overlay.py        desktop-overlay state publisher
│  ├─ db.py             messages, facts, grants, playlists, audit log
│  └─ hub.py            WebSocket broadcast hub
├─ ui/src/              React + Tailwind interface
├─ overlay/shell.qml    desktop voice overlay (Quickshell)
├─ voices/              Piper models (downloaded)
├─ models/whisper/      faster-whisper cache
├─ data/jarvis.db       conversations, memory, audit
└─ scripts/             setup, dev, run, overlay, server start/stop hotkey, voices,
                        mic gain, Hyprland binds, systemd user units
```

## Troubleshooting

**"Speech input: error"** — run the voice test:
`cd backend && ../.venv/bin/python -c "import sounddevice as sd; print(sd.query_devices())"`.
Make sure PipeWire and the default source are set (`pactl info`).

**Words are misheard / the mic clips** — check the hardware gain with
`python scripts/mic-gain.py --status`. The ALC257 input must not run at maximum
`Capture`/`Internal Mic Boost`; `scripts/run.sh` sets a safe `+6.75 dB` capture with
no boost at startup. If you move the PipeWire mic slider, run
`python scripts/mic-gain.py` again. Jarvis high-passes the clip, trims silence with
padding around the first/last word, and normalises quiet speech to a consistent level
before Whisper sees it. The default `medium` model is much better at Tamil names than
`small`. Set `JARVIS_SKIP_MIC_GAIN=1` to skip the gain reset when starting the app.

**Whisper falls back to CPU / CUDA errors** — CTranslate2 needs the CUDA 12 runtime
(`libcublas.so.12`). If only a newer toolkit is installed, Jarvis detects that and
loads Whisper on CPU automatically. Force `stt.device = "cpu"` to skip the probe; both
work, and `int8` with 12 CPU threads takes about 2-3 seconds for a short clip.

**YouTube does not play** — check `yt-dlp --skip-download --print "%(id)s"
"ytsearch1:me at the zoo"` and `mpv --version`. Jarvis plays through
`$XDG_RUNTIME_DIR/jarvis-mpv.sock` and automatically removes a stale socket after an
mpv crash or a video that becomes unavailable. If mpv can't start, it opens the YouTube
URL in Brave; pause/resume then falls back to `playerctl` or YouTube's keyboard
shortcuts.

**A document is written but no DOCX/PDF appears** — install LibreOffice
(`libreoffice-fresh`) so `soffice` is on `PATH`. The editable Markdown source is always
kept; the UI shows the export error and the source path. You can test the converter
with `soffice --headless --convert-to "docx:MS Word 2007 XML" --outdir /tmp file.html`.

**LM Studio is offline** — start *Developer → Local Server* in the LM Studio app (or run
`lms server start`). The header still shows the model name; use the refresh button next
to the model picker after starting the server.

**LM Studio fails to load a model (`kv cache` / out of memory)** — lower the context
length. For example, on an 8 GB GPU: `lms load qwen3.5-4b -c 4096`. The default context
can be too large for the GPU plus the KV cache.

**No TTS** — run `bash scripts/setup_voices.sh` and restart the backend; `voices/`
must contain both `.onnx` and `.onnx.json` files. Speech is played with `pw-play`
(or `paplay`/`aplay` if PipeWire's player is missing); check that one is on `PATH`.
The status should move `speaking → idle` after each reply — if it sticks, restart
the backend and check the log for `speech playback failed`.

**A tool never runs** — models differ in tool-calling quality. `llama3.1:8b` and Qwen
3.x are reliable; tiny models often ignore schemas. The backend only sends tool schemas
on action-like, live-data, delegation, or follow-up turns, so a greeting will not call
a tool by design. Keep `llm.num_ctx` at `8192` or higher: with 4096, the system prompt
and 40 tool schemas are truncated and the model may print raw JSON or invent an action.
The fallback recovers JSON text tool calls; look for `Recovered text tool call` or
`Unsupported action claim replaced` in `$XDG_RUNTIME_DIR/jarvis-server.log`.

**Jarvis stays on “thinking” and never answers** — a turn now times out after
`llm.turn_timeout_seconds` (240 by default) and returns the overlay to idle. If it keeps
happening, check the backend log for a slow provider or tool, then
`systemctl --user restart jarvis-backend.service`. A pending approval does not time out
here; it waits for the popup or `tools.approval_timeout_seconds`.

**A server start/stop chord does nothing** — the listener is separate from the backend:

```bash
systemctl --user status jarvis-hotkey.service
journalctl --user -u jarvis-hotkey.service -n 50
bash scripts/start-server.sh          # same script the start chord runs
bash scripts/stop-server.sh           # same script the stop chord runs
systemctl --user status jarvis-backend.service jarvis-overlay.service
```

Make sure all three unit symlinks exist and `daemon-reload` was run after editing them.
The listener needs read access to `/dev/input/event*` (the `input` group).

**A hotkey does nothing while Jarvis is running** — push-to-talk and continuous mode
are handled by the backend listener, not the external start/stop service. Check
`/api/health` reports `"hotkeys": true`, and check your group membership. If the
backend is stopped, use the start chord first. The Hyprland fallback only supports
push-to-talk and continuous mode must then be toggled by hand.

**Overlay does not appear** — check the overlay service and its log:

```bash
systemctl --user status jarvis-overlay.service
tail -n 50 "$XDG_RUNTIME_DIR/jarvis-overlay.log"
bash scripts/overlay.sh status
```

The overlay needs a running Hyprland/Wayland session, `qs`, and a backend to update
`$XDG_RUNTIME_DIR/jarvis-overlay.json`. The unit sets `QT_QPA_PLATFORM=wayland`; if you
start `qs` yourself, keep that set. A stale `DISPLAY` plus Qt's xcb fallback shows up as
`could not connect to display`. `bash scripts/start-server.sh` starts both services and
repairs a missing overlay. If Quickshell logs `built against Qt 6.12.0 but the system
has updated to Qt 6.12.1`, rebuild the `quickshell-git`/Quickshell package; the version
mismatch can cause random overlay crashes.

## Deliberate non-goals (for now)

- Always-on wake word ("Hey Jarvis") — the mic only opens while you hold PTT.
- Screen vision / OCR — screenshots are saved, not yet described by a vision model.
- Streaming partial transcripts — audio is transcribed once on release, which keeps
  latency and CPU predictable.
- Multi-user / remote access — the backend binds to `127.0.0.1` only.
