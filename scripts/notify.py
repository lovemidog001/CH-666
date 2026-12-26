import argparse
import json
import os
import sys
import time
from ftplib import FTP, error_perm
from io import BytesIO
from pathlib import Path
import requests


def _load_stories(story_codes: str, content_dir: str) -> list[tuple[str, dict]]:
    stories_dir = Path(content_dir) / 'stories'
    codes = [c.strip() for c in story_codes.split(',') if c.strip()]
    if not codes:
        print("No story codes to notify")
        return []

    loaded: list[tuple[str, dict]] = []
    for code in codes:
        path = stories_dir / f"{code}.json"
        if not path.exists():
            print(f"  ⚠️ Missing: {code}")
            continue
        try:
            story = json.loads(path.read_text(encoding='utf-8'))
            loaded.append((code, story))
        except Exception as e:
            print(f"  ⚠️ Failed to read {code}: {e}")
    return loaded


def _ftp_ensure_and_cwd(ftp: FTP, remote_dir: str) -> None:
    """Create nested directory path relative to current working directory and enter it."""
    for part in [p for p in remote_dir.strip('/').split('/') if p]:
        try:
            ftp.cwd(part)
        except error_perm:
            ftp.mkd(part)
            ftp.cwd(part)


def _derive_inbox_from_ftp_path(ftp_path: str) -> str:
    """Derive ../includes/incoming_stories from FTP_PATH (which points to /images)."""
    parts = [p for p in ftp_path.strip().strip('/').split('/') if p]
    if parts and parts[-1].lower() == 'images':
        parent = '/'.join(parts[:-1])
    elif parts:
        parent = '/'.join(parts)
    else:
        parent = ''
    return f"{parent}/includes/incoming_stories" if parent else "includes/incoming_stories"


def upload_stories_ftp(story_codes: str, content_dir: str, inbox_path: str = '') -> bool:
    """Upload story JSON files to includes/incoming_stories/ via FTP for PHP auto-import."""
    required = ['FTP_HOST', 'FTP_USER', 'FTP_PASS', 'FTP_PATH']
    missing = [k for k in required if not os.getenv(k)]
    if missing:
        print(f"  ❌ Missing FTP env vars: {', '.join(missing)}")
        return False

    items = _load_stories(story_codes, content_dir)
    if not items:
        print("No valid stories to upload")
        return True

    target_dir = (inbox_path or os.getenv('FTP_INBOX_PATH', '')).strip()
    if not target_dir:
        target_dir = _derive_inbox_from_ftp_path(os.environ['FTP_PATH'])

    print(f"Uploading {len(items)} stories via FTP to {target_dir}...")
    last_err = None
    for attempt in range(3):
        ftp = None
        try:
            ftp = FTP(os.environ['FTP_HOST'], timeout=45)
            ftp.login(os.environ['FTP_USER'], os.environ['FTP_PASS'])
            _ftp_ensure_and_cwd(ftp, target_dir)

            for code, story in items:
                payload = json.dumps(story, ensure_ascii=False).encode('utf-8')
                final_name = f"{code}.json"
                tmp_name = f"{code}.json.tmp"
                ftp.storbinary(f"STOR {tmp_name}", BytesIO(payload))
                try:
                    ftp.delete(final_name)
                except error_perm:
                    pass
                ftp.rename(tmp_name, final_name)
                print(f"  ✅ Uploaded {final_name} ({len(payload)} bytes)")

            return True
        except Exception as e:
            last_err = e
            print(f"  ⚠️ FTP attempt {attempt + 1}/3 failed: {e}")
            if attempt < 2:
                time.sleep(3 * (attempt + 1))
        finally:
            if ftp is not None:
                try:
                    ftp.quit()
                except Exception:
                    try:
                        ftp.close()
                    except Exception:
                        pass

    print(f"  ❌ FTP notify failed: {last_err}")
    return False


def notify_serv00(url: str, token: str, story_codes: str, content_dir: str) -> bool:
    """POST full stories to serv00 update.php."""
    items = _load_stories(story_codes, content_dir)
    if not items:
        print("No valid stories to send")
        return True

    stories = [story for _, story in items]
    payload = {'stories': stories}
    headers = {'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}

    print(f"Posting {len(stories)} stories to {url}...")
    try:
        resp = requests.post(url, headers=headers, json=payload, timeout=60)
        resp.raise_for_status()
        result = resp.json()
        print(f"  ✅ serv00 response: {result.get('success', result)}")
        return True
    except requests.exceptions.HTTPError as e:
        print(f"  ❌ HTTP {e.response.status_code}: {e.response.text}")
        return False
    except Exception as e:
        print(f"  ❌ Notify failed: {e}")
        return False


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--mode', choices=['ftp', 'http'], default='ftp')
    parser.add_argument('--url', default='')
    parser.add_argument('--token', default='')
    parser.add_argument('--inbox-path', default='')
    parser.add_argument('--stories', required=True)
    parser.add_argument('--content-dir', required=True)
    args = parser.parse_args()

    if args.mode == 'ftp':
        ok = upload_stories_ftp(args.stories, args.content_dir, args.inbox_path)
    else:
        if not args.url or not args.token:
            print("  ❌ --url and --token are required for --mode http")
            sys.exit(1)
        ok = notify_serv00(args.url, args.token, args.stories, args.content_dir)

    sys.exit(0 if ok else 1)