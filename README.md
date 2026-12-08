# CommandPilot

[![Latest release](https://img.shields.io/github/v/release/yusaku-umemoto/CommandPilot?label=release)](https://github.com/yusaku-umemoto/CommandPilot/releases/latest)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)
![Windows | macOS](https://img.shields.io/badge/platform-Windows%20%7C%20macOS-lightgrey)
![Python 3.14](https://img.shields.io/badge/python-3.14-blue)

**An SSH, Telnet and serial terminal where an AI investigates your network devices and servers with read-only commands — and stops for your approval before anything else.**

[日本語](README.ja.md) · [Download](#download) · [How approval works](#what-is-sent-without-approval)

![The investigation screen: device list on the left, terminal in the middle, AI pane on the right. The AI ran du, find and ls on web01 and answered that debug.log is filling /var/log](guide/images/investigation.webp)

<sub>The screenshots show a real investigation by Claude Haiku on a practice container, with example IP addresses.</sub>

Connect to a device and type as you always do. When you want help, write what you want to find out in the AI pane: the AI works out read-only commands, runs them on the connected device, and reports its conclusion with the evidence. **There is no feature that changes device configuration** — this version only investigates.

> The screen is in Japanese only for now. Labels are shown below as 「Japanese」 with an English translation.

## Why CommandPilot

- **Troubleshooting is slow.** The AI helps with choosing commands, reading output and writing it up. Every command and its output stays visible in your terminal.
- **Letting an AI touch a device is scary.** By default, anything other than a read-only command stops before it is sent and waits for you.
- **Pasting output into a chatbot leaks secrets.** Passwords, keys, SNMP communities and tokens are masked before sending, and you can see the exact text that was sent. (Exception: a device list you hand over for bulk registration is sent unmasked after you confirm the full text — see below.)
- **It works without AI.** Out of the box, nothing is sent to any AI. You can use it as a plain terminal.

## Features

- **Terminal:** SSH (up to 5 jump hosts), Telnet and serial. Confirmation for multi-line paste, terminal logs with a timestamp on each line.
- **Device list:** Organize devices in folders and import them from CSV, TSV or Excel. 「機器一覧を取り込む…」 (Import device list…) opens from the **＋** button in the list header, from a right-click on an empty part of the list, or from a folder's right-click menu. In the import screen, 「ひな形を保存…」 (Save template…) writes a table that already holds your current devices (Excel or CSV), so you can add rows in the same form and import it (`commandpilot-cli devices template <file>` does the same). Save credentials for automatic login, and register the commands you use often.
- **AI investigation:** Linux, and Cisco IOS / IOS-XE. The report shows the conclusion, whether each completion criterion was met, and the commands behind it.
- **Attachments:** Add PDF, Word, Excel, PowerPoint, Visio, text or image files to a request. You confirm what will actually be sent.
- **Moving to another device:** The AI can go one step further, to another device in your device list, with your approval.
- **App operations by asking:** In the AI pane, ask things like "connect to the core switch" or "switch the log": switch tabs, filter the device list, connect to registered devices, reconnect, and pause / resume / switch / open the terminal log. When several devices could match, you pick them in a checklist before anything connects. It also works in a tab that is not connected yet (investigating a device needs a connection first).
- **Bulk-register devices from a list:** Attach or paste your own device list (CSV, Excel, PDF, plain text, or one image…) and ask to "register" it. For a table, you choose which columns are sent before anything leaves your computer. The AI only decides how to read the list; CommandPilot copies the values from the original and shows a table to confirm. The device list is not touched until you press the register button, and the last registration can be undone once. A list that already uses the template headers is registered without calling the AI.
- **Change devices and folders by asking:** In the AI pane, ask things like "change the host of sw1 to 192.0.2.21", "duplicate web01 as web02", "move all Osaka devices to the lab folder", "delete the old-site folder" or "rename the Tokyo folder": edit, duplicate, move and delete devices, and add, rename, move and delete folders. A table shows what will change (current → new), and only when you press the run button does it run, through the same code as the screen buttons (the device list is not touched before that). New values are used only if you wrote them in your request. The AI cannot change passwords or keys. A folder that still has contents can be deleted together with them after the table lists everything that will disappear. The last change can be undone once (not after the app exits). The names of folders that allow the profile in use are added to what is sent to the LLM.
- **Change settings, open the right screen, and ask how to use it:** In the AI pane you can ask for a registered command ("make a registered command that sends show run"), the display ("font size 16", "light theme"), connection defaults ("Enter as CRLF") and terminal-log defaults ("name logs date_device", "save logs in a folder I name"). A table shows current → new, and nothing is saved until you press the run button; it saves through the same code as the settings screen. The body of a registered command is **exactly the text you wrote in your request** (the AI never writes the text sent to a device). Setting changes cannot be undone with the undo button (the table shows the current value, so you can ask again). Requests the AI must not carry out (API keys, device passwords, approval mode, folder LLM permissions, host keys, export/import, update, disconnect, the legacy-SSH default) only open the right screen and say where to press. Questions such as "where are logs saved?" are answered from the bundled guide (`guide/ja/`): only your question and the chosen guide sections are sent to the LLM, and if the guide does not say, the answer is "not written".
- **Saved logs:** Ask the AI about a saved terminal log without connecting to a device.
- **Records:** Terminal logs, AI task records and an audit log.
- **Voice input (optional):** Dictate requests if you have PartsPilot.

![The detailed report: conclusion, checked items with the steps behind them, open questions and recommended next actions](guide/images/report.webp)

## Download

Download the file for your OS from [Releases](https://github.com/yusaku-umemoto/CommandPilot/releases/latest). Python is not needed.

| OS | File | How to open it |
|---|---|---|
| Windows (64-bit) | `CommandPilot-0.1.1-windows-x64.zip` | Extract it and open `CommandPilot\CommandPilot.exe` |
| macOS (Apple silicon) | `CommandPilot-0.1.1-macos-arm64.dmg` | Open it and move `CommandPilot.app` to Applications |

The apps are not signed with a certificate your OS trusts, nor notarized, so your OS warns you the first time. Each download contains `LICENSE`, `NOTICE` and `THIRD_PARTY_LICENSES.txt`. SHA-256 checksums are in `SHA256SUMS.txt` in the same release.

### Windows

1. **Before extracting**, right-click the zip → **Properties** → check **Unblock** → **OK**. If there is no such check box, just extract it.
   - If you skip this, Windows blocks the app's components and **it does not start**. Delete the extracted folder, unblock the zip and extract it again. If you were already using CommandPilot there, first move the `settings` and `data` folders elsewhere, then put them back next to the new `CommandPilot.exe`.
2. Extract the zip and open `CommandPilot.exe`. If SmartScreen says "Windows protected your PC", choose **More info** → **Run anyway**.
3. The **WebView2 Runtime** is required. Windows 11 includes it; otherwise, get it from Microsoft.

### macOS

1. Open the dmg and move `CommandPilot.app` to **`/Applications`** (or `~/Applications`) before opening it. Inside the dmg, App Translocation can keep it from finding other Pilot series apps.
2. The first time you open it, macOS blocks it, because CommandPilot is not notarized by Apple. Choose **Done** (not **Move to Trash**), then open System Settings → **Privacy & Security**, scroll down, and choose **Open Anyway** next to CommandPilot.
   - On macOS 14 or earlier, you can also right-click the app → **Open**. This no longer works on macOS 15 and later.
3. When the Keychain asks, choose **Always Allow** so it does not ask again (device passwords and API keys are stored there). The microphone is requested only for voice input.

The bundle identifier is `io.github.yusaku-umemoto.commandpilot`.

### Where settings are stored

| | Settings | Data (logs and records) |
|---|---|---|
| Windows | `settings\` next to `CommandPilot.exe` | `data\` next to it |
| macOS | `~/Library/Application Support/CommandPilot/` | `data/` inside it |

Device passwords and API keys are stored in Windows Credential Manager or the macOS Keychain. You can also run CommandPilot without leaving settings on the computer (「保存モード」, storage mode; [details in Japanese](guide/ja/settings.md)).

## Set up the AI

1. Open 「設定」 (Settings) → 「AI」 and add a profile: API format, model, endpoint and API key. OpenAI-compatible APIs (Chat Completions and Responses), Anthropic Messages, custom HTTP (JSON), and the Claude Code and Codex CLIs are supported. A local OpenAI-compatible server works too.
2. Right-click a folder in the device list → 「フォルダの設定（AI・承認）」 (Folder settings) and choose **which profiles may be used** for its devices. Initially, no folder may use AI.
3. Connect to a device, open the pane with 「AI」 at the top right, and write what you want to find out.

Profiles can be exported to a file and imported on another computer (same format as DriftPilot). API keys are never included. Import a file **only if you recognize its endpoints**: the API key you enter and your device output will be sent there.

## What is sent without approval

**Commands sent to the device** depend on the approval mode, which you can switch in the AI pane.

| Approval mode | Sent to the device without approval |
|---|---|
| 「手動」 Manual | Nothing. Even read-only commands need approval |
| 「半自動」 Semi-automatic (default) | Read-only commands, such as `show running-config` or `df -h` |
| 「自動」 Automatic | Read-only commands **and commands classified as changes** |

- **In automatic mode, commands that change the device are sent without approval.** The AI is told to propose only read-only commands, but that is an instruction, not a barrier. We recommend staying in semi-automatic mode.
- **An investigation starts by sending a few commands that identify the device,** even if your request limits which commands to use. In manual mode they need approval too.
  - Linux: `hostname`, `uname -a`, `cat /etc/os-release`
  - Cisco: `terminal length 0`, `show version`. `terminal length 0` is not saved in the device configuration, but output no longer pauses at `--More--` for the rest of that connection, even after the AI finishes. To restore it, enter `terminal length 24` (or your usual value) or reconnect.
- Commands that are unclassified, dangerous, send data outside, may cut the connection, or move to another device need approval in every mode, unless you turn that off for a folder.
- Only a person can approve. There is no way to approve from the AI, a CLI argument or a file.
- Loosening a safety setting shows the before and after with a warning, and takes effect only when you confirm it.

![The approval request: the AI proposed a curl command that contacts an outside host, so it stopped before sending and shows the command and the reason, waiting for approve or reject](guide/images/approval.webp)

**Text sent to the LLM**

- It goes only to the profiles allowed for the device's folder.
- For app operations, only your request, the device names and log state of open tabs, and the name, folder, platform and host of devices are sent — **only for devices in folders that allow the profile** (other devices are not sent, not even their names). User names, credentials, ports and jump hosts are never sent. In a tab that is not connected, it goes to the profile you chose in the pane, and its name and endpoint are shown before you send.
- When you hand over a device list to register, **nothing from the list is sent until you press Send**. The confirmation shows the destination and the exact text that will be sent. **What you chose is sent as it is — nothing is dropped and nothing is masked**; if the text has words that look like passwords or user names, the confirmation shows a warning. For a table (CSV, TSV, Excel, a pasted table) the confirmation lists every column with its header and an example value, all checked at first; columns that look like passwords, user names, keys or communities are marked. Uncheck a column and its header and values are **not sent and not used for the registration**; the text shown is rebuilt every time you change the checks, and you must confirm again. You cannot send with every column unchecked. Other forms (pasted text, PDF, Word, plain text) are sent as they are. A list that already uses the template headers is not sent at all.
- **An image of a list works too** (one image per request; PNG, JPEG or WebP). It is rebuilt without metadata (EXIF, comments) and shrunk before sending, and the confirmation shows the image itself and the destination. **Masking cannot work on an image — whatever is in the picture is sent as it is.** Rows the AI reads from the image are shown beside the image in the confirmation table so you can compare names and hosts by eye (the text-matching check used for pasted text cannot be done for an image). A connection format that cannot send images (the CLI formats and custom-http-json) is refused before anything is sent. The task record and audit log keep only the image's name, size and SHA-256, and the names of the columns you removed (never the values).
- Passwords, keys, SNMP communities, tokens and similar values are masked first. **IP addresses, hostnames and paths are not masked.** (The one exception is a device list for bulk registration, which is sent as it is after you confirm its full text.)
- Output of commands that read secret files (`/etc/shadow`, private keys, `.env` and so on) and the screen while a password is being typed are never passed to the LLM.
- Masking replaces values that match a table of rules, so it cannot be guaranteed to find every secret. For data that must not leave your site, use a local LLM or leave the AI off.

**Network connections** are made only to the devices you connect to and the LLM endpoints you registered. If you use the update check, CommandPilot also contacts GitHub and sends only its version number.

## Updates

「更新を確認」 (Check for updates) on the 「更新」 (Update) tab of the settings looks for a newer release. 「更新する」 (Update) downloads it, verifies its signature and replaces the app. It stops if the signature does not match, and restores the previous version if the replacement fails. The check at startup is off by default.

## Status and limits

| | |
|---|---|
| Screen language | Japanese only |
| Devices the AI can investigate | Linux, Cisco IOS and IOS-XE. Other devices can be used as a plain terminal |
| Windows | Checked on Windows 11. Serial connection with a physical COM port has not been checked |
| macOS | Checked on Apple silicon. There is no build for Intel Macs |

Versions are `0.x.y`; x goes up when compatibility breaks. The screen and file formats may still change. Bug reports are welcome in [Issues](https://github.com/yusaku-umemoto/CommandPilot/issues) — please **replace real addresses, hostnames and passwords with example values first**.

## From source

Requires Python 3.14.

```bash
git clone https://github.com/yusaku-umemoto/CommandPilot.git
cd CommandPilot
python3.14 -m venv .venv
.venv/bin/pip install -e ".[test]"
.venv/bin/python -m commandpilot.gui      # app window
.venv/bin/commandpilot-cli --help         # command line
.venv/bin/python -m pytest                # tests
```

On Windows, use `.venv\Scripts\python`. Tests of the screen's JavaScript need Node.js and are skipped without it. `pytest -m ui` runs the tests that use a real window. More in Japanese: [command line](guide/ja/cli.md), [settings and storage modes](guide/ja/settings.md), [building the apps](packaging/README.md).

## License

[Apache License 2.0](LICENSE). Notices for parts copied from other Pilot series apps and for the libraries used (pyte is LGPL-3.0, paramiko is LGPL-2.1, and so on) are in [NOTICE](NOTICE) and in `THIRD_PARTY_LICENSES.txt` inside each download.
