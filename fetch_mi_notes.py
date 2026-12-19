import io
import json
import os
import re
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import requests

BASE_URL = "https://us.i.mi.com"
LIST_ENDPOINT = f"{BASE_URL}/note/full/page"
DETAIL_ENDPOINT = f"{BASE_URL}/note/note"
OUTPUT_ZIP = Path("xiaomi_notes_backup.zip")


def sanitize_filename(name: str, max_length: int = 80) -> str:
    """Remove characters that are invalid in filenames."""
    name = re.sub(r'[\\/*?:"<>|\r\n]+', "_", name).strip()
    name = re.sub(r"\s+", " ", name)
    return name[:max_length].strip() or "untitled"


def ms_to_iso(timestamp_ms: int | None) -> str:
    if not timestamp_ms:
        return "unknown"
    return datetime.fromtimestamp(timestamp_ms / 1000, tz=timezone.utc).strftime(
        "%Y-%m-%d %H:%M:%S UTC"
    )


def parse_note_content(raw_content: str) -> str:
    """Convert basic Xiaomi Notes XML-like tags into readable Markdown."""
    if not raw_content:
        return ""
    text = raw_content
    # Common Xiaomi Notes formatting tags
    text = re.sub(r"<input[^>]*checked=[\"']true[\"'][^>]*/>", "- [x] ", text)
    text = re.sub(r"<input[^>]*/>", "- [ ] ", text)
    text = re.sub(r"<text indent=\"1\">", "", text)
    text = re.sub(r"</text>", "\n", text)
    text = re.sub(r"<br\s*/?>", "\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    return text.strip()


def extract_title(extra_info_str: str | None, fallback_content: str) -> str:
    if extra_info_str:
        try:
            extra = json.loads(extra_info_str)
            title = extra.get("title", "").strip()
            if title:
                return title
        except json.JSONDecodeError:
            pass
    first_line = fallback_content.splitlines()[0] if fallback_content else ""
    return first_line[:60].strip() or "untitled"


def fetch_all_notes(session: requests.Session) -> list[dict]:
    """Paginate through all notes using syncTag."""
    notes = []
    sync_tag = ""
    page = 1

    while True:
        params = {"ts": int(time.time() * 1000), "limit": 200}
        if sync_tag:
            params["syncTag"] = sync_tag

        resp = session.get(LIST_ENDPOINT, params=params, timeout=30)
        resp.raise_for_status()
        payload = resp.json()

        if payload.get("code") != 0:
            raise RuntimeError(
                f"API error on page {page}: {payload.get('description', payload)}"
            )

        data = payload.get("data", {})
        entries = data.get("entries", [])
        notes.extend(entries)
        print(f"Page {page}: fetched {len(entries)} note summaries (total: {len(notes)})")

        if data.get("lastPage", True):
            break

        sync_tag = data.get("syncTag", "")
        if not sync_tag:
            break

        page += 1
        time.sleep(0.3)

    return notes


def fetch_note_detail(session: requests.Session, note_id: str) -> dict:
    """Fetch the full body of a single note."""
    params = {"ts": int(time.time() * 1000)}
    resp = session.get(f"{DETAIL_ENDPOINT}/{note_id}/", params=params, timeout=30)
    resp.raise_for_status()
    payload = resp.json()

    if payload.get("code") != 0:
        raise RuntimeError(f"Failed to fetch note {note_id}: {payload}")

    return payload.get("data", {}).get("entry", {})


def build_markdown(entry: dict) -> tuple[str, str]:
    """Return (filename, markdown_text) for a note entry."""
    note_id = str(entry.get("id", "unknown"))
    body = parse_note_content(entry.get("content", ""))
    title = extract_title(entry.get("extraInfo"), body)
    escaped_title = title.replace('"', '\\"')
    created = ms_to_iso(entry.get("createDate"))
    modified = ms_to_iso(entry.get("modifyDate"))
    folder_id = entry.get("folderId", "0")

    filename = f"{sanitize_filename(title)}_{note_id}.md"

    frontmatter = (
        "---\n"
        f"id: \"{note_id}\"\n"
        f'title: "{escaped_title}"\n'
        f"folder_id: \"{folder_id}\"\n"
        f"created: \"{created}\"\n"
        f"modified: \"{modified}\"\n"
        "---\n\n"
    )
    markdown = f"{frontmatter}# {title}\n\n{body}\n"
    return filename, markdown


def main() -> None:
    cookie_header = os.environ.get("MI_COOKIE", "").strip()
    if not cookie_header:
        print(
            "Error: Set the MI_COOKIE environment variable with your browser's Cookie header.\n"
            "Example:\n"
            "  export MI_COOKIE='serviceToken=...; userId=...; ...'\n"
            "  python fetch_mi_notes.py"
        )
        return

    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            "Cookie": cookie_header,
            "Referer": f"{BASE_URL}/note/h5",
            "Accept": "application/json, text/plain, */*",
        }
    )

    print("Fetching note list from us.i.mi.com...")
    summaries = fetch_all_notes(session)
    print(f"Found {len(summaries)} notes. Downloading full content...")

    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for idx, summary in enumerate(summaries, start=1):
            note_id = str(summary.get("id"))
            try:
                full_entry = fetch_note_detail(session, note_id)
                filename, md_content = build_markdown(full_entry)
                zf.writestr(filename, md_content.encode("utf-8"))
                print(f"[{idx}/{len(summaries)}] Saved {filename}")
            except Exception as exc:
                print(f"[{idx}/{len(summaries)}] Skipping {note_id}: {exc}")
            time.sleep(0.2)

    OUTPUT_ZIP.write_bytes(zip_buffer.getvalue())
    print(f"\nDone! All notes saved to {OUTPUT_ZIP.resolve()}")


if __name__ == "__main__":
    main()
