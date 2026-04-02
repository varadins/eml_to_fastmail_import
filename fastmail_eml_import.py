#!/usr/bin/env python3
"""
FastMail .EML Bulk Importer
============================
Imports thousands of .EML files into a FastMail account via IMAP.

Usage:
    python fastmail_eml_import.py /path/to/eml/folder

Requirements:
    - Python 3.7+
    - No external dependencies (uses only stdlib)

FastMail IMAP credentials:
    - Server:   imap.fastmail.com
    - Port:     993 (SSL)
    - Username: your full email address (e.g. you@fastmail.com)
    - Password: an App Password generated at https://app.fastmail.com/settings/security/devicekeys
                (Do NOT use your main login password)

Set credentials via environment variables or enter them at the interactive prompt:
    export FASTMAIL_USER="you@fastmail.com"
    export FASTMAIL_PASS="your-app-password"
"""

import imaplib
import os
import sys
import email
import email.utils
import time
import json
import logging
import argparse
import getpass
import hashlib
from pathlib import Path
from datetime import datetime
from typing import Optional

# ─── Configuration ──────────────────────────────────────────────────────────────

IMAP_HOST = "imap.fastmail.com"
IMAP_PORT = 993

# How many consecutive failures before aborting
MAX_CONSECUTIVE_FAILURES = 20

# Seconds to wait before reconnecting after a dropped connection
RECONNECT_DELAY = 5

# Maximum reconnection attempts per file
MAX_RECONNECTS = 3

# Seconds to pause every N uploads (avoids hammering the server)
THROTTLE_EVERY_N = 50
THROTTLE_SECONDS = 1.0

# Progress checkpoint file (allows resuming interrupted imports)
CHECKPOINT_FILE = ".fastmail_import_progress.json"

# ─── Logging ─────────────────────────────────────────────────────────────────────

LOG_FILE = "fastmail_import.log"


def setup_logging(verbose: bool = False):
    """Configure dual logging: file (DEBUG) + console (INFO or DEBUG)."""
    fmt = "%(asctime)s [%(levelname)-7s] %(message)s"
    datefmt = "%Y-%m-%d %H:%M:%S"

    file_handler = logging.FileHandler(LOG_FILE, encoding="utf-8")
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(logging.Formatter(fmt, datefmt))

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(logging.DEBUG if verbose else logging.INFO)
    console_handler.setFormatter(logging.Formatter(fmt, datefmt))

    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    root.addHandler(file_handler)
    root.addHandler(console_handler)


log = logging.getLogger(__name__)

# ─── Checkpoint / Resume ─────────────────────────────────────────────────────────


def load_checkpoint(eml_dir: str) -> set:
    """Load set of already-imported file hashes so we can resume."""
    cp_path = os.path.join(eml_dir, CHECKPOINT_FILE)
    if os.path.exists(cp_path):
        try:
            with open(cp_path, "r") as f:
                data = json.load(f)
            log.info(f"Loaded checkpoint: {len(data['imported'])} files already imported")
            return set(data["imported"])
        except (json.JSONDecodeError, KeyError):
            log.warning("Corrupt checkpoint file — starting fresh")
    return set()


def save_checkpoint(eml_dir: str, imported: set):
    """Persist the set of imported file identifiers."""
    cp_path = os.path.join(eml_dir, CHECKPOINT_FILE)
    with open(cp_path, "w") as f:
        json.dump({"imported": list(imported), "updated": datetime.now().isoformat()}, f)


def file_id(filepath: str) -> str:
    """Stable identifier for a file: filename + size + content hash prefix."""
    size = os.path.getsize(filepath)
    with open(filepath, "rb") as f:
        h = hashlib.md5(f.read(8192)).hexdigest()[:12]
    return f"{os.path.basename(filepath)}|{size}|{h}"


# ─── IMAP Helpers ────────────────────────────────────────────────────────────────


def connect_imap(username: str, password: str) -> imaplib.IMAP4_SSL:
    """Establish an authenticated IMAP connection to FastMail."""
    log.debug(f"Connecting to {IMAP_HOST}:{IMAP_PORT}...")
    conn = imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT)
    conn.login(username, password)
    log.debug("IMAP login successful")
    return conn


def ensure_mailbox(conn: imaplib.IMAP4_SSL, mailbox: str):
    """Create the target mailbox if it doesn't exist, then select it."""
    status, _ = conn.select(f'"{mailbox}"')
    if status != "OK":
        log.info(f"Creating mailbox: {mailbox}")
        conn.create(f'"{mailbox}"')
        conn.subscribe(f'"{mailbox}"')
        status, _ = conn.select(f'"{mailbox}"')
        if status != "OK":
            raise RuntimeError(f"Cannot select or create mailbox '{mailbox}'")


def parse_eml_date(filepath: str) -> Optional[str]:
    """
    Extract the Date header from an .eml file and convert it to
    IMAP internal date format. Falls back to file modification time.
    """
    try:
        with open(filepath, "rb") as f:
            msg = email.message_from_binary_file(f)
        date_str = msg.get("Date")
        if date_str:
            parsed = email.utils.parsedate_to_datetime(date_str)
            return imaplib.Time2Internaldate(parsed.timestamp())
    except Exception as e:
        log.debug(f"Could not parse Date header from {filepath}: {e}")

    # Fallback: file modification time
    mtime = os.path.getmtime(filepath)
    return imaplib.Time2Internaldate(mtime)


def upload_eml(conn: imaplib.IMAP4_SSL, filepath: str, mailbox: str, flags: str = "") -> bool:
    """
    Upload a single .EML file to the specified IMAP mailbox.
    Preserves the original Date as the IMAP internal date.
    Returns True on success.
    """
    with open(filepath, "rb") as f:
        raw = f.read()

    internal_date = parse_eml_date(filepath)
    imap_flags = f"({flags})" if flags else "()"

    status, response = conn.append(
        f'"{mailbox}"',
        imap_flags,
        internal_date,
        raw,
    )

    if status == "OK":
        return True
    else:
        log.error(f"APPEND failed for {filepath}: {response}")
        return False


# ─── Folder Discovery ────────────────────────────────────────────────────────────


def discover_eml_files(root_dir: str, recursive: bool = True) -> list:
    """Find all .eml files under the given directory (case-insensitive)."""
    root = Path(root_dir)
    glob_fn = root.rglob if recursive else root.glob

    seen = set()
    eml_files = []
    for pattern in ("*.eml", "*.EML", "*.Eml"):
        for p in sorted(glob_fn(pattern)):
            s = str(p)
            if s not in seen:
                seen.add(s)
                eml_files.append(s)

    eml_files.sort()
    return eml_files


# ─── Main Import Logic ───────────────────────────────────────────────────────────


def run_import(
    eml_dir: str,
    username: str,
    password: str,
    mailbox: str = "INBOX",
    flags: str = "\\Seen",
    recursive: bool = True,
    dry_run: bool = False,
    resume: bool = True,
):
    """Main import loop with reconnection, throttling, progress, and resume."""
    # Discover files
    eml_files = discover_eml_files(eml_dir, recursive)
    total = len(eml_files)
    if total == 0:
        log.warning(f"No .eml files found in {eml_dir}")
        return

    log.info(f"Found {total:,} .eml files to import")

    # Resume support
    imported = load_checkpoint(eml_dir) if resume else set()
    skipped_resume = 0

    if dry_run:
        log.info("DRY RUN — no files will be uploaded")
        for f in eml_files[:20]:
            log.info(f"  Would import: {f}")
        if total > 20:
            log.info(f"  ... and {total - 20:,} more")
        return

    # Connect
    conn = connect_imap(username, password)
    ensure_mailbox(conn, mailbox)

    success_count = 0
    fail_count = 0
    consecutive_failures = 0
    start_time = time.time()

    for idx, filepath in enumerate(eml_files, 1):
        fid = file_id(filepath)

        # Skip already-imported files
        if fid in imported:
            skipped_resume += 1
            continue

        # Throttle every N uploads
        if success_count > 0 and success_count % THROTTLE_EVERY_N == 0:
            log.debug(f"Throttle pause ({THROTTLE_SECONDS}s)...")
            time.sleep(THROTTLE_SECONDS)

        # Attempt upload with reconnection logic
        uploaded = False
        for attempt in range(1, MAX_RECONNECTS + 1):
            try:
                if upload_eml(conn, filepath, mailbox, flags):
                    uploaded = True
                    break
                else:
                    break  # APPEND returned non-OK but connection is alive
            except (imaplib.IMAP4.abort, imaplib.IMAP4.error, OSError, BrokenPipeError) as e:
                log.warning(f"Connection error on attempt {attempt}/{MAX_RECONNECTS}: {e}")
                if attempt < MAX_RECONNECTS:
                    time.sleep(RECONNECT_DELAY)
                    try:
                        conn = connect_imap(username, password)
                        ensure_mailbox(conn, mailbox)
                    except Exception as re_err:
                        log.error(f"Reconnect failed: {re_err}")

        if uploaded:
            success_count += 1
            consecutive_failures = 0
            imported.add(fid)

            # Periodic checkpoint save
            if success_count % 100 == 0:
                save_checkpoint(eml_dir, imported)

            # Progress display
            elapsed = time.time() - start_time
            rate = success_count / elapsed if elapsed > 0 else 0
            remaining = (total - idx) / rate if rate > 0 else 0
            log.info(
                f"[{idx:>{len(str(total))}}/{total}] OK  {os.path.basename(filepath)}"
                f"  ({success_count:,} done, {rate:.1f}/s, ~{remaining/60:.0f}m left)"
            )
        else:
            fail_count += 1
            consecutive_failures += 1
            log.error(f"[{idx}/{total}] FAIL  {filepath}")

            if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                log.critical(
                    f"Aborting: {MAX_CONSECUTIVE_FAILURES} consecutive failures. "
                    f"Check credentials, network, and server status."
                )
                break

    # Final checkpoint
    save_checkpoint(eml_dir, imported)

    # Close connection
    try:
        conn.close()
        conn.logout()
    except Exception:
        pass

    # Summary
    elapsed = time.time() - start_time
    log.info("=" * 60)
    log.info("Import complete!")
    log.info(f"  Total files found:   {total:,}")
    log.info(f"  Skipped (resumed):   {skipped_resume:,}")
    log.info(f"  Uploaded:            {success_count:,}")
    log.info(f"  Failed:              {fail_count:,}")
    log.info(f"  Time elapsed:        {elapsed/60:.1f} minutes")
    if success_count > 0:
        log.info(f"  Average rate:        {success_count/elapsed:.1f} files/sec")
    log.info(f"  Log file:            {LOG_FILE}")
    log.info("=" * 60)


# ─── CLI ─────────────────────────────────────────────────────────────────────────


def main():
    parser = argparse.ArgumentParser(
        description="Bulk import .EML files into FastMail via IMAP",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Import into INBOX (interactive credential prompt)
  python fastmail_eml_import.py /path/to/emails

  # Import into a specific folder, mark as read
  python fastmail_eml_import.py /path/to/emails -m "Imported/Archive" -f "\\\\Seen"

  # Dry run to see what would be imported
  python fastmail_eml_import.py /path/to/emails --dry-run

  # Use environment variables for credentials
  export FASTMAIL_USER="you@fastmail.com"
  export FASTMAIL_PASS="xxxx-xxxx-xxxx-xxxx"
  python fastmail_eml_import.py /path/to/emails

  # Non-recursive scan (top-level .eml files only)
  python fastmail_eml_import.py /path/to/emails --no-recursive

Credential setup:
  1. Go to https://app.fastmail.com/settings/security/devicekeys
  2. Click "New App Password"
  3. Select "IMAP" access and generate
  4. Use the generated password (NOT your login password)
        """,
    )

    parser.add_argument(
        "eml_dir",
        help="Directory containing .eml files",
    )
    parser.add_argument(
        "-u", "--user",
        default=os.environ.get("FASTMAIL_USER", ""),
        help="FastMail email address (or set FASTMAIL_USER env var)",
    )
    parser.add_argument(
        "-m", "--mailbox",
        default="INBOX",
        help='Target IMAP mailbox/folder (default: INBOX). Examples: "Imported", "Archive/2024"',
    )
    parser.add_argument(
        "-f", "--flags",
        default="\\Seen",
        help='IMAP flags for imported messages (default: "\\Seen"). Use "" for none.',
    )
    parser.add_argument(
        "--no-recursive",
        action="store_true",
        help="Only scan the top-level directory (skip subdirectories)",
    )
    parser.add_argument(
        "--no-resume",
        action="store_true",
        help="Ignore previous checkpoint and re-import everything",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="List files that would be imported without uploading anything",
    )
    parser.add_argument(
        "-v", "--verbose",
        action="store_true",
        help="Enable debug-level console output",
    )

    args = parser.parse_args()
    setup_logging(args.verbose)

    # Validate directory
    if not os.path.isdir(args.eml_dir):
        log.error(f"Directory not found: {args.eml_dir}")
        sys.exit(1)

    # Get credentials
    username = args.user
    if not username:
        username = input("FastMail email address: ").strip()

    password = os.environ.get("FASTMAIL_PASS", "")
    if not password:
        password = getpass.getpass("FastMail app password: ")

    if not username or not password:
        log.error("Username and password are required")
        sys.exit(1)

    # Run
    run_import(
        eml_dir=args.eml_dir,
        username=username,
        password=password,
        mailbox=args.mailbox,
        flags=args.flags,
        recursive=not args.no_recursive,
        dry_run=args.dry_run,
        resume=not args.no_resume,
    )


if __name__ == "__main__":
    main()
