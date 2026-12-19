import argparse
import os
import re
import time
import requests

BASE_URL = "https://us.i.mi.com"
LIST_ENDPOINT = f"{BASE_URL}/note/full/page"
DELETE_ENDPOINT = f"{BASE_URL}/note/full"


def extract_service_token(cookie_header: str) -> str:
    match = re.search(r"(?:^|;\s*)serviceToken=([^;]+)", cookie_header)
    if not match:
        raise ValueError("Could not find 'serviceToken' inside MI_COOKIE.")
    return match.group(1)


def fetch_all_notes(session: requests.Session) -> list[dict]:
    """Fetch all note summaries using syncTag pagination."""
    notes = []
    sync_tag = ""
    while True:
        params = {"ts": int(time.time() * 1000), "limit": 200}
        if sync_tag:
            params["syncTag"] = sync_tag

        resp = session.get(LIST_ENDPOINT, params=params, timeout=30)
        resp.raise_for_status()
        payload = resp.json()

        if payload.get("code") != 0:
            raise RuntimeError(f"List API error: {payload.get('description', payload)}")

        data = payload.get("data", {})
        entries = data.get("entries", [])
        notes.extend(entries)

        if data.get("lastPage", True):
            break

        sync_tag = data.get("syncTag", "")
        if not sync_tag:
            break
        time.sleep(0.3)

    return notes


def delete_note(
    session: requests.Session,
    note_id: str,
    tag: str,
    service_token: str,
    purge: bool = False,
) -> dict:
    """Move a note to Recently Deleted, or permanently purge it if purge=True."""
    data = {
        "tag": str(tag),
        "purge": "true" if purge else "false",
        "serviceToken": service_token,
    }
    resp = session.post(f"{DELETE_ENDPOINT}/{note_id}/delete", data=data, timeout=30)
    resp.raise_for_status()
    return resp.json()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Delete all Xiaomi Cloud notes and purge them from Recently deleted."
    )
    parser.add_argument(
        "--confirm",
        action="store_true",
        help="Actually delete and permanently purge notes (defaults to dry-run).",
    )
    args = parser.parse_args()

    cookie_header = os.environ.get("MI_COOKIE", "").strip()
    if not cookie_header:
        print("Error: MI_COOKIE environment variable is not set.")
        return

    service_token = extract_service_token(cookie_header)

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
    notes = fetch_all_notes(session)
    print(f"Found {len(notes)} notes.")

    if not args.confirm:
        print("\n[DRY RUN] No notes were deleted.")
        print("Re-run with --confirm to delete and permanently purge all notes:")
        print("  python delete_mi_notes.py --confirm")
        return

    print("\nStarting permanent deletion...")
    for idx, entry in enumerate(notes, start=1):
        note_id = str(entry.get("id"))
        tag = str(entry.get("tag", ""))
        try:
            # Step 1: Move to Recently Deleted (returns updated tag)
            res = delete_note(session, note_id, tag, service_token, purge=False)
            new_tag = str(res.get("data", {}).get("tag", tag))

            # Step 2: Permanently purge from Recently Deleted
            purge_res = delete_note(session, note_id, new_tag, service_token, purge=True)
            if purge_res.get("code") == 0:
                print(f"[{idx}/{len(notes)}] Permanently deleted {note_id}")
            else:
                print(f"[{idx}/{len(notes)}] Purge warning for {note_id}: {purge_res}")
        except Exception as exc:
            print(f"[{idx}/{len(notes)}] Failed on {note_id}: {exc}")
            if "401" in str(exc):
                print("\nSession expired or rate-limited (401). Grab a fresh MI_COOKIE and re-run.")
                break
        time.sleep(1.0)

    print("\nDone.")


if __name__ == "__main__":
    main()
