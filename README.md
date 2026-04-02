# EML-Bulk-File-Importer-for-FastMail
A python script to bulk upload .EML files to FastMail via IMAP.  

# FastMail .EML Bulk Importer

A Python script to bulk import thousands of `.eml` files into a [FastMail](https://www.fastmail.com) account via IMAP. Zero external dependencies — runs on Python 3.7+ standard library only.  This script is unapologetically created by Claude Code and contains no human code.  While the script has been tested and successfully uplaoded 84K .eml files - there is no warranty.

## Features

- **Resume support** — Checkpoint file tracks progress so interrupted imports pick up where they left off
- **Auto-reconnect** — Automatically reconnects (up to 3 attempts per file) if the IMAP connection drops
- **Date preservation** — Parses each EML's `Date:` header and sets it as the IMAP internal date, so messages sort correctly in FastMail
- **Throttling** — Pauses briefly every 50 uploads to avoid server rate-limiting
- **Dry run mode** — Preview what would be imported without touching the server
- **Recursive scanning** — Finds `.eml` files in subdirectories automatically
- **Dual logging** — Live progress in the terminal plus a detailed `fastmail_import.log` for troubleshooting
- **Abort safety** — Stops after 20 consecutive failures to prevent runaway error loops

## Prerequisites

- Python 3.7+
- A FastMail account with an **App Password** configured for IMAP access

### Creating an App Password

1. Log in to FastMail and go to **Settings → Privacy & Security → App Passwords**
   ([direct link](https://app.fastmail.com/settings/security/devicekeys))
2. Click **New App Password**
3. Select **IMAP** access and generate the password
4. Copy the generated password — you'll use this instead of your login password

> **Important:** FastMail blocks regular login passwords over IMAP. You must use an App Password.

## Installation

No installation required. Just download the script:

```bash
git clone https://github.com/YOUR_USERNAME/fastmail-eml-import.git
cd fastmail-eml-import
```

## Usage

### Basic

```bash
python fastmail_eml_import.py /path/to/eml/folder
```

You'll be prompted for your FastMail email address and app password.

### With Environment Variables

```bash
export FASTMAIL_USER="you@fastmail.com"
export FASTMAIL_PASS="xxxx-xxxx-xxxx-xxxx"
python fastmail_eml_import.py /path/to/eml/folder
```

### Import into a Specific Folder

```bash
python fastmail_eml_import.py /path/to/eml/folder -m "Imported"
```

This creates an "Imported" folder in FastMail and uploads all messages there. Nested folders work too:

```bash
python fastmail_eml_import.py /path/to/eml/folder -m "Archive/2024"
```

### Dry Run

Preview which files would be imported without uploading anything:

```bash
python fastmail_eml_import.py /path/to/eml/folder --dry-run
```

## Options

| Flag | Description | Default |
|---|---|---|
| `eml_dir` | Directory containing `.eml` files (required) | — |
| `-u`, `--user` | FastMail email address | `$FASTMAIL_USER` or interactive prompt |
| `-m`, `--mailbox` | Target IMAP folder | `INBOX` |
| `-f`, `--flags` | IMAP flags to set on messages | `\Seen` |
| `--no-recursive` | Only scan top-level directory | Off (recurse by default) |
| `--no-resume` | Ignore checkpoint, re-import everything | Off (resume by default) |
| `--dry-run` | List files without uploading | Off |
| `-v`, `--verbose` | Show debug output in terminal | Off |

## How Resume Works

The script saves a `.fastmail_import_progress.json` checkpoint file in the EML source directory every 100 successful uploads. Each file is identified by its filename, size, and a partial content hash.

If the script is interrupted (Ctrl+C, network failure, etc.), simply re-run the same command. It will skip already-imported files and continue from where it stopped.

To force a full re-import, use `--no-resume`.

## Message Flags

By default, imported messages are marked as read (`\Seen`). To import them as unread:

```bash
python fastmail_eml_import.py /path/to/eml/folder -f ""
```

To mark them as flagged/starred:

```bash
python fastmail_eml_import.py /path/to/eml/folder -f "\\Seen \\Flagged"
```

## Logging

Every run produces a `fastmail_import.log` file in the working directory with full debug-level output. The terminal shows a live progress line with upload count, rate, and ETA:

```
2026-04-02 14:30:12 [INFO   ] [  847/5230] OK  invoice-march.eml  (847 done, 4.2/s, ~17m left)
```

## Tuning

These constants at the top of the script can be adjusted for your situation:

| Constant | Default | Description |
|---|---|---|
| `MAX_CONSECUTIVE_FAILURES` | `20` | Abort after this many failures in a row |
| `RECONNECT_DELAY` | `5` | Seconds to wait before reconnecting |
| `MAX_RECONNECTS` | `3` | Reconnection attempts per file |
| `THROTTLE_EVERY_N` | `50` | Pause after every N uploads |
| `THROTTLE_SECONDS` | `1.0` | Duration of each throttle pause |

## License

MIT
