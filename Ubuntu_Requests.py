#!/usr/bin/env python3
"""
Ubuntu-Inspired Image Fetcher

- Use: paste one or more image URLs (comma/space/newline separated).
- Saves images to ./Fetched_Images/
- Prevents duplicate downloads via SHA-256 hashes stored at Fetched_Images/hashes.json
- Validates Content-Type and optionally Content-Length before/while downloading
"""

import requests
import os
import re
import json
import hashlib
import tempfile
import shutil
import time
import mimetypes
from urllib.parse import urlparse, unquote
from typing import Tuple

# Configuration
OUT_DIR = "Fetched_Images"
HASH_DB_PATH = os.path.join(OUT_DIR, "hashes.json")
MAX_BYTES = 10 * 1024 * 1024  # 10 MB max default (adjust as needed)
USER_AGENT = "UbuntuImageFetcher/1.0 (+https://example.org/)"

# Utility functions ---------------------------------------------------------

def ensure_out_dir():
    os.makedirs(OUT_DIR, exist_ok=True)

def load_hashes() -> dict:
    """Load saved hashes (sha256 -> filepath)."""
    if not os.path.exists(HASH_DB_PATH):
        return {}
    try:
        with open(HASH_DB_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        # If file corrupted, start fresh (but do not crash)
        return {}

def save_hashes(hashes: dict):
    with open(HASH_DB_PATH, "w", encoding="utf-8") as f:
        json.dump(hashes, f, indent=2, ensure_ascii=False)

def sanitize_filename(name: str) -> str:
    """Make filename filesystem-safe and not too long."""
    name = unquote(name)
    name = os.path.basename(name)
    if not name:
        return name
    # Allow letters, numbers, dot, dash, underscore; replace others with underscore
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", name)
    if len(safe) > 200:
        base, ext = os.path.splitext(safe)
        safe = base[:190] + ext
    return safe

def filename_from_content_disposition(cd: str):
    """Parse Content-Disposition header for filename, if present."""
    if not cd:
        return None
    # Try RFC5987 first (filename*=UTF-8''...)
    m = re.search(r"filename\*\s*=\s*([^;]+)", cd, flags=re.IGNORECASE)
    if m:
        value = m.group(1).strip()
        # value might be UTF-8''encoded
        # e.g. filename*=UTF-8''ubuntu-wallpaper.jpg
        parts = value.split("''", 1)
        if len(parts) == 2:
            return unquote(parts[1].strip().strip('"'))
        return unquote(value.strip().strip('"'))
    # Fallback: filename="..."
    m2 = re.search(r'filename\s*=\s*"?(?P<f>[^"]+)"?', cd, flags=re.IGNORECASE)
    if m2:
        return unquote(m2.group("f"))
    return None

# Core fetcher --------------------------------------------------------------

def fetch_image(url: str, max_bytes: int = MAX_BYTES, verbose: bool = True) -> Tuple[str, str]:
    """
    Fetch a single image.
    Returns tuple (status, message) where status is one of:
      - "saved" (message = saved filepath)
      - "duplicate" (message = existing filepath)
      - "skipped" (message = reason)
      - "error" (message = error text)
    """
    headers = {"User-Agent": USER_AGENT}
    try:
        # Make a HEAD-ish decision by doing a GET with stream=True and small timeout.
        # We stream and check headers while downloading, to avoid loading whole file in memory.
        with requests.get(url, stream=True, timeout=10, headers=headers) as r:
            try:
                r.raise_for_status()
            except requests.exceptions.HTTPError as e:
                return "error", f"HTTP error: {e} (status code {r.status_code})"

            content_type = r.headers.get("Content-Type", "").split(";")[0].strip()
            if not content_type.startswith("image/"):
                return "skipped", f"Content-Type {content_type!r} not an image"

            # Content-Length pre-check (if provided)
            content_length = r.headers.get("Content-Length")
            if content_length:
                try:
                    cl = int(content_length)
                    if cl > max_bytes:
                        return "skipped", f"Content-Length {cl} bytes exceeds max {max_bytes} bytes"
                except ValueError:
                    # ignore malformed Content-Length
                    pass

            # Prepare to stream to a temp file while hashing
            hasher = hashlib.sha256()
            tmpf = tempfile.NamedTemporaryFile(delete=False)
            total = 0
            try:
                for chunk in r.iter_content(chunk_size=8192):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > max_bytes:
                        tmpf.close()
                        os.unlink(tmpf.name)
                        return "skipped", f"Download exceeded max size ({max_bytes} bytes)"
                    tmpf.write(chunk)
                    hasher.update(chunk)
                tmpf.flush()
                tmpf.close()
            except Exception as e:
                # Clean up temporary file in case of partial download
                try:
                    tmpf.close()
                    os.unlink(tmpf.name)
                except Exception:
                    pass
                return "error", f"Download error: {e}"

            sha = hasher.hexdigest()
            hashes = load_hashes()
            if sha in hashes:
                # duplicate
                os.unlink(tmpf.name)
                return "duplicate", hashes[sha]

            # Determine filename: prefer Content-Disposition, then URL path, then generated
            fname = filename_from_content_disposition(r.headers.get("Content-Disposition"))
            if not fname:
                parsed = urlparse(url)
                fname = os.path.basename(parsed.path)
            if not fname:
                # Try to guess extension from content type
                ext = mimetypes.guess_extension(content_type) or ".img"
                fname = f"image_{int(time.time())}{ext}"

            fname = sanitize_filename(fname)
            final_path = os.path.join(OUT_DIR, fname)

            # Avoid overwriting an existing file: if name exists, append increment
            base, ext = os.path.splitext(fname)
            i = 1
            while os.path.exists(final_path):
                final_path = os.path.join(OUT_DIR, f"{base}_{i}{ext}")
                i += 1

            # Move the temp file into place
            shutil.move(tmpf.name, final_path)

            # Save hash database
            hashes[sha] = final_path
            save_hashes(hashes)

            return "saved", final_path

    except requests.exceptions.RequestException as e:
        return "error", f"Connection error: {e}"
    except Exception as e:
        return "error", f"Unexpected error: {e}"

# Input parsing --------------------------------------------------------------

def parse_urls(raw: str):
    """Accept comma, whitespace, or newline separated URLs."""
    # Split on commas and whitespace, keep non-empty
    parts = re.split(r"[,\s]+", raw.strip())
    return [p for p in parts if p]

# Main program ---------------------------------------------------------------

def main():
    print("Welcome to the Ubuntu Image Fetcher")
    print("A tool for mindfully collecting images from the web\n")
    print("Enter one or more image URLs (comma, space or newline separated).")
    raw = input("\nPlease enter the image URL(s):\n").strip()
    if not raw:
        print("✗ No URL(s) provided. Exiting.")
        return

    urls = parse_urls(raw)
    if not urls:
        print("✗ No valid URLs parsed. Exiting.")
        return

    ensure_out_dir()
    attempted = 0
    saved = 0
    duplicates = 0
    skipped = 0
    errors = 0

    for url in urls:
        attempted += 1
        print(f"\nFetching: {url}")
        status, msg = fetch_image(url)
        if status == "saved":
            saved += 1
            print(f"✓ Successfully fetched: {os.path.basename(msg)}")
            print(f"✓ Image saved to {msg}")
        elif status == "duplicate":
            duplicates += 1
            print(f"⚑ Duplicate detected. Already have: {msg}")
        elif status == "skipped":
            skipped += 1
            print(f"✗ Skipped: {msg}")
        else:  # error
            errors += 1
            print(f"✗ Error: {msg}")

    # Summary
    print("\nSummary:")
    print(f"  Attempted: {attempted}")
    print(f"  Saved:     {saved}")
    print(f"  Duplicates:{duplicates}")
    print(f"  Skipped:   {skipped}")
    print(f"  Errors:    {errors}")
    print("\nConnection strengthened. Community enriched.")

if __name__ == "__main__":
    main()
