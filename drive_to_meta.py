import os
import re
import html
import json
import time
import subprocess
from pathlib import Path
import requests

STATE_PATH = Path(os.environ.get("POSTED_STATE", "episodes/posted_drive_ids.json"))
DOWNLOAD_DIR = Path("build")
DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)

FOLDER_ID = os.environ.get("GDRIVE_FOLDER_ID", "").strip()
DRIVE_API_KEY = os.environ.get("GDRIVE_API_KEY", "").strip()

IG_USER_ID = os.environ.get("IG_USER_ID", "").strip()
IG_ACCESS_TOKEN = os.environ.get("IG_ACCESS_TOKEN", "").strip()
FB_PAGE_ID = os.environ.get("FB_PAGE_ID", "").strip()
FB_PAGE_ACCESS_TOKEN = os.environ.get("FB_PAGE_ACCESS_TOKEN", "").strip()
ENABLE_IG = os.environ.get("ENABLE_IG", "true").strip().lower() == "true"
ENABLE_FB = os.environ.get("ENABLE_FB", "true").strip().lower() == "true"
GH_TOKEN = os.environ.get("GH_TOKEN", "").strip()
GH_REPO = os.environ.get("GITHUB_REPOSITORY", "ak47-me/neo-kosala-automation").strip()
TG_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
TG_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
GRAPH_BASE = "https://graph.facebook.com/v21.0"
WORKFLOW_URL = f"https://github.com/{GH_REPO}/actions/workflows/neo_kosala.yml"
DRIVE_URL = f"https://drive.google.com/drive/folders/{FOLDER_ID}" if FOLDER_ID else ""


def send_telegram(text, buttons=None):
    """Send Hindi status alert with optional inline buttons. Silently skips if secrets not set."""
    if not TG_BOT_TOKEN or not TG_CHAT_ID:
        return
    payload = {
        "chat_id": TG_CHAT_ID,
        "text": text[:3900],
        "disable_web_page_preview": True,
    }
    if buttons:
        payload["reply_markup"] = json.dumps({"inline_keyboard": buttons})
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage",
            data=payload,
            timeout=20,
        )
        print(f"Telegram alert HTTP {r.status_code}")
    except Exception as exc:
        print(f"Note: Telegram alert failed ({exc})")


def load_posted():
    if STATE_PATH.exists():
        try:
            data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
            if isinstance(data, list):
                return {fid: {"facebook": True, "instagram": True} for fid in data}
        except Exception:
            pass
    return {}


def save_posted(posted_map):
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps(posted_map, ensure_ascii=False, indent=2), encoding="utf-8")


PART_RE = re.compile(r"(?:part|ep|episode)\s*[-_]?\s*(\d+)", re.I)


def extract_part_number(name):
    """Return integer Part/Ep/Episode number if present, otherwise None."""
    m = PART_RE.search(name or "")
    return int(m.group(1)) if m else None


def video_sort_key(item):
    """Sort strictly by lowest Part N first, then oldest createdTime, then filename."""
    name = item.get("name", "")
    part_num = extract_part_number(name)
    created = item.get("createdTime") or "9999-12-31T23:59:59Z"
    return (
        0 if part_num is not None else 1,
        part_num if part_num is not None else 999999,
        created,
        name.lower(),
    )


def list_drive_mp4s_via_api(folder_id, api_key):
    url = "https://www.googleapis.com/drive/v3/files"
    files = []
    seen = set()
    page_token = None
    while True:
        params = {
            "q": f"'{folder_id}' in parents and trashed = false and mimeType = 'video/mp4'",
            "fields": "nextPageToken,files(id,name,createdTime,size)",
            "orderBy": "createdTime asc",
            "key": api_key,
            "pageSize": 100,
        }
        if page_token:
            params["pageToken"] = page_token
        r = requests.get(url, params=params, timeout=30)
        r.raise_for_status()
        data = r.json()
        for f in data.get("files", []):
            fid = f.get("id")
            name = (f.get("name") or "").strip()
            if not fid or fid in seen:
                continue
            if name.lower().endswith(".mp4") and "[old" not in name.lower():
                seen.add(fid)
                files.append(f)
        page_token = data.get("nextPageToken")
        if not page_token:
            break
    files.sort(key=video_sort_key)
    return files


def list_drive_mp4s_via_public_page(folder_id):
    """Fallback listing for a public Drive folder without needing a Drive API key."""
    url = f"https://drive.google.com/embeddedfolderview?id={folder_id}#list"
    last_err = None
    r = None
    for attempt in range(1, 4):
        try:
            r = requests.get(url, timeout=30, headers={"User-Agent": "Mozilla/5.0"})
            r.raise_for_status()
            break
        except Exception as exc:
            last_err = exc
            print(f"Drive list attempt {attempt}/3 failed ({exc}), retrying...")
            time.sleep(3 * attempt)
    if r is None:
        raise last_err
    files = []
    seen = set()
    # Match embeddedfolderview entry blocks
    for m in re.finditer(r'id="entry-([a-zA-Z0-9_-]+)".*?<div class="flip-entry-title">([^<]+)</div>', r.text, re.S):
        fid, name = m.group(1), html.unescape(m.group(2)).strip()
        if fid in seen:
            continue
        if name.lower().endswith(".mp4") and "[old" not in name.lower():
            seen.add(fid)
            files.append({"id": fid, "name": name})
    files.sort(key=video_sort_key)
    return files


def download_drive_file(file_id, dst_path):
    url = f"https://drive.usercontent.google.com/download?id={file_id}&export=download&confirm=t"
    last_err = None
    for attempt in range(1, 4):
        try:
            with requests.get(url, stream=True, timeout=180, allow_redirects=True) as r:
                r.raise_for_status()
                ct = r.headers.get("Content-Type", "")
                if "text/html" in ct.lower():
                    raise RuntimeError(
                        f"Google Drive returned HTML instead of MP4 for file {file_id}. "
                        "Make sure the folder and files are shared as 'Anyone with the link: Viewer'."
                    )
                with open(dst_path, "wb") as f:
                    for chunk in r.iter_content(chunk_size=1024 * 256):
                        if chunk:
                            f.write(chunk)
            return dst_path
        except Exception as exc:
            last_err = exc
            print(f"Drive download attempt {attempt}/3 failed for {file_id} ({exc}), retrying...")
            time.sleep(4 * attempt)
    raise last_err


def find_matching_cover(folder_id, video_name, api_key):
    """Optional: look for a Cover PNG/JPG in the same Drive folder matching the Part number.

    Returns (cover_jpg_path, cover_meta_dict) where cover_meta_dict contains
    {"id": ..., "name": ...}, or (None, None) when no matching cover is used.
    """
    part_num = extract_part_number(video_name)
    if part_num is None:
        return None, None
    entries = []
    if api_key:
        r = requests.get(
            "https://www.googleapis.com/drive/v3/files",
            params={
                "q": f"'{folder_id}' in parents and trashed = false and (mimeType = 'image/png' or mimeType = 'image/jpeg')",
                "fields": "files(id,name,createdTime)",
                "orderBy": "createdTime asc",
                "key": api_key,
                "pageSize": 100,
            },
            timeout=30,
        )
        if r.status_code == 200:
            entries = r.json().get("files", [])
    else:
        r = requests.get(f"https://drive.google.com/embeddedfolderview?id={folder_id}#list", timeout=30)
        if r.status_code == 200:
            for mm in re.finditer(r'id="entry-([a-zA-Z0-9_-]+)".*?<div class="flip-entry-title">([^<]+)</div>', r.text, re.S):
                entries.append({"id": mm.group(1), "name": html.unescape(mm.group(2)).strip()})
    pat = re.compile(rf"(?:part|ep|episode)\s*[-_]?\s*0*{part_num}(?!\d)", re.I)
    candidates = [
        e for e in entries
        if (e.get("name") or "").lower().endswith((".png", ".jpg", ".jpeg"))
        and "[old" not in (e.get("name") or "").lower()
        and pat.search(e.get("name") or "")
    ]
    candidates.sort(
        key=lambda e: (
            0 if "cover_final" in e["name"].lower() else 1,
            0 if e["name"].lower().endswith(".png") else 1,
            e.get("createdTime") or "9999-12-31T23:59:59Z",
            e["name"].lower(),
        )
    )
    for e in candidates:
        nm = e["name"].lower()
        raw = DOWNLOAD_DIR / f"cover_raw_{e['id']}{Path(nm).suffix}"
        jpg = DOWNLOAD_DIR / "cover.jpg"
        try:
            download_drive_file(e["id"], raw)
            subprocess.run(
                ["ffmpeg", "-y", "-i", str(raw), "-vf", "scale=1080:-2", "-q:v", "3", str(jpg)],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return jpg, {"id": e["id"], "name": e["name"]}
        except Exception as exc:
            print(f"Note: matching cover skipped ({exc})")
    return None, None


def make_caption(filename):
    base = Path(filename).stem
    base = base.replace("#Shorts", "").replace("#Reels", "").strip(" -_|")
    return (
        f"{base} #Reels\n\n"
        "Neo-Kosala — साल 2099 की cyberpunk रामायण! अगला भाग जल्द आ रहा है!\n\n"
        "#NeoKosala #RochakTales #HindiAnime #CyberpunkIndia #ReelsIndia"
    )[:2200]


def upload_to_release(files_to_upload, tag="latest-drive-reel"):
    if not GH_TOKEN:
        raise RuntimeError("Missing GH_TOKEN for GitHub Release hosting.")
    hdrs = {"Authorization": f"Bearer {GH_TOKEN}", "Accept": "application/vnd.github+json"}
    r = requests.get(f"https://api.github.com/repos/{GH_REPO}/releases/tags/{tag}", headers=hdrs, timeout=30)
    if r.status_code == 200:
        rel = r.json()
    else:
        cr = requests.post(
            f"https://api.github.com/repos/{GH_REPO}/releases",
            headers=hdrs,
            json={"tag_name": tag, "name": "Latest Drive Reel", "body": "Rolling public Drive sync media for Instagram Reels."},
            timeout=30,
        )
        cr.raise_for_status()
        rel = cr.json()

    urls = {}
    upload_url = rel["upload_url"].split("{", 1)[0]
    for asset_name, path, ctype in files_to_upload:
        for a in rel.get("assets", []):
            if a["name"] == asset_name:
                requests.delete(f"https://api.github.com/repos/{GH_REPO}/releases/assets/{a['id']}", headers=hdrs, timeout=30)
        with open(path, "rb") as f:
            up = requests.post(upload_url, params={"name": asset_name}, headers={**hdrs, "Content-Type": ctype}, data=f, timeout=180)
        up.raise_for_status()
        urls[asset_name] = up.json()["browser_download_url"]
    return urls


def publish_facebook(video_path, cover_jpg, caption):
    if not FB_PAGE_ID or not FB_PAGE_ACCESS_TOKEN:
        print("Skipping Facebook: FB_PAGE_ID or FB_PAGE_ACCESS_TOKEN not set.")
        return False
    fsize = video_path.stat().st_size
    s = requests.post(f"{GRAPH_BASE}/{FB_PAGE_ID}/video_reels", data={"upload_phase": "start", "access_token": FB_PAGE_ACCESS_TOKEN}, timeout=60)
    if s.status_code != 200:
        raise RuntimeError(f"FB start failed ({s.status_code}): {s.text}")
    sd = s.json()
    vid, up_url = sd["video_id"], sd["upload_url"]
    with open(video_path, "rb") as vf:
        u = requests.post(up_url, headers={"Authorization": f"OAuth {FB_PAGE_ACCESS_TOKEN}", "offset": "0", "file_size": str(fsize)}, data=vf, timeout=180)
    if u.status_code != 200:
        raise RuntimeError(f"FB upload failed ({u.status_code}): {u.text}")
    fin = requests.post(
        f"{GRAPH_BASE}/{FB_PAGE_ID}/video_reels",
        data={"access_token": FB_PAGE_ACCESS_TOKEN, "video_id": vid, "upload_phase": "finish", "video_state": "PUBLISHED", "description": caption},
        timeout=60,
    )
    if fin.status_code != 200:
        raise RuntimeError(f"FB publish failed ({fin.status_code}): {fin.text}")
    print(f"SUCCESS FB REEL! video_id={vid}")
    if cover_jpg and cover_jpg.exists():
        time.sleep(5)
        with open(cover_jpg, "rb") as cf:
            tr = requests.post(
                f"{GRAPH_BASE}/{vid}/thumbnails",
                data={"access_token": FB_PAGE_ACCESS_TOKEN, "is_preferred": "true"},
                files={"source": ("cover.jpg", cf, "image/jpeg")},
                timeout=60,
            )
        print(f"FB cover resp ({tr.status_code}): {tr.text}")
    return vid


def publish_instagram(video_url, cover_url, caption):
    if not IG_USER_ID or not IG_ACCESS_TOKEN:
        print("Skipping Instagram: IG_USER_ID or IG_ACCESS_TOKEN not set.")
        return False
    payload = {
        "media_type": "REELS",
        "video_url": video_url,
        "caption": caption,
        "share_to_feed": "true",
        "access_token": IG_ACCESS_TOKEN,
    }
    if cover_url:
        payload["cover_url"] = cover_url
    c = requests.post(f"{GRAPH_BASE}/{IG_USER_ID}/media", data=payload, timeout=60)
    if c.status_code != 200:
        raise RuntimeError(f"IG create failed ({c.status_code}): {c.text}")
    cid = c.json()["id"]
    print(f"IG container created: {cid}")
    for i in range(1, 31):
        time.sleep(10)
        st = requests.get(f"{GRAPH_BASE}/{cid}", params={"fields": "status_code,status", "access_token": IG_ACCESS_TOKEN}, timeout=30)
        d = st.json() if st.status_code == 200 else {}
        code = d.get("status_code")
        print(f"[IG Poll {i}/30] {code} ({d.get('status')})")
        if code == "FINISHED":
            break
        if code in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"IG rejected video ({code}): {d}")
    pub = requests.post(f"{GRAPH_BASE}/{IG_USER_ID}/media_publish", data={"creation_id": cid, "access_token": IG_ACCESS_TOKEN}, timeout=60)
    if pub.status_code != 200:
        raise RuntimeError(f"IG publish failed ({pub.status_code}): {pub.text}")
    mid = pub.json()["id"]
    print(f"SUCCESS IG REEL! media_id={mid}")
    return mid


def is_fully_done(record):
    if ENABLE_IG and IG_USER_ID and IG_ACCESS_TOKEN and not record.get("instagram"):
        return False
    if ENABLE_FB and FB_PAGE_ID and FB_PAGE_ACCESS_TOKEN and not record.get("facebook"):
        return False
    return bool(record.get("instagram") or record.get("facebook"))


def main():
    if not FOLDER_ID:
        print("SKIP: GDRIVE_FOLDER_ID secret not set yet. Share 'Rochak Tale Auto' as 'Anyone with link: Viewer' and add GDRIVE_FOLDER_ID.")
        return

    print(f"Scanning Google Drive folder {FOLDER_ID} ...")
    files = list_drive_mp4s_via_api(FOLDER_ID, DRIVE_API_KEY) if DRIVE_API_KEY else list_drive_mp4s_via_public_page(FOLDER_ID)
    print(f"Found {len(files)} MP4 file(s) in Drive folder.")
    posted = load_posted()
    pending = [f for f in files if not is_fully_done(posted.get(f["id"], {}))]
    if not pending:
        print("No new unposted MP4 videos in Drive right now.")
        btns = [[{"text": "🚀 अभी दोबारा चेक / POST करें", "callback_data": "run:neo"}], [{"text": "📊 स्टेटस", "callback_data": "status:all"}]]
        if DRIVE_URL:
            btns.append([{"text": "📂 Rochak Tale Auto Drive", "url": DRIVE_URL}])
        send_telegram(
            "⚠️ Neo-Kosala: अभी Google Drive फ़ोल्डर में कोई नया पार्ट MP4 नहीं मिला।\n"
            "नया पार्ट आते ही नीचे बटन दबाते ही यहीं से POST शुरू हो जाएगा।",
            btns,
        )
        return

    target = pending[0]
    fid = target["id"]
    rec = posted.get(fid, {"name": target["name"], "instagram": False, "facebook": False})
    print(f"Next unposted Drive video: {target['name']} (id={fid}) status={rec}")
    mp4_path = DOWNLOAD_DIR / "drive_reel.mp4"
    download_drive_file(fid, mp4_path)
    cover_jpg, cover_meta = find_matching_cover(FOLDER_ID, target["name"], DRIVE_API_KEY)
    if cover_meta:
        print(f"Matched cover: {cover_meta['name']} (id={cover_meta['id']})")
        rec["cover_file_id"] = cover_meta["id"]
        rec["cover_name"] = cover_meta["name"]
    caption = make_caption(target["name"])

    errors = []
    # Instagram — use direct public Google Drive URL (proven reliable, no GitHub Release timeout!)
    if ENABLE_IG and IG_USER_ID and IG_ACCESS_TOKEN and not rec.get("instagram"):
        try:
            direct_drive_url = f"https://drive.usercontent.google.com/download?id={fid}&export=download&confirm=t"
            cover_url = ""
            if cover_jpg and cover_jpg.exists() and GH_TOKEN:
                try:
                    cover_url = upload_to_release([("cover.jpg", cover_jpg, "image/jpeg")]).get("cover.jpg", "")
                except Exception as cexc:
                    print(f"Note: cover upload skipped ({cexc})")
            ig_mid = publish_instagram(direct_drive_url, cover_url, caption)
            rec["instagram"] = ig_mid if ig_mid else True
        except Exception as exc:
            print(f"INSTAGRAM ERROR: {exc}")
            errors.append(f"Instagram: {exc}")

    # Facebook
    if ENABLE_FB and FB_PAGE_ID and FB_PAGE_ACCESS_TOKEN and not rec.get("facebook"):
        try:
            fb_vid = publish_facebook(mp4_path, cover_jpg, caption)
            rec["facebook"] = fb_vid if fb_vid else True
        except Exception as exc:
            print(f"FACEBOOK ERROR: {exc}")
            errors.append(f"Facebook: {exc}")

    posted[fid] = rec
    save_posted(posted)
    print(f"Saved state in {STATE_PATH}: {rec}")
    if errors:
        err_short = "\n".join(f"• {e[:220]}" for e in errors)
        btns = [
            [{"text": "🚀 दोनों Retry करें", "callback_data": "run:neo:all"}],
            [
                {"text": "📘 सिर्फ़ FB", "callback_data": "run:neo:fb"},
                {"text": "📸 सिर्फ़ IG", "callback_data": "run:neo:ig"},
            ],
        ]
        if DRIVE_URL:
            btns.append([{"text": "📂 Drive फ़ोल्डर खोलें", "url": DRIVE_URL}])
        send_telegram(
            f"❌ Neo-Kosala पोस्ट अधूरा / फेल!\n"
            f"फ़ाइल: {target['name']}\n\n"
            f"IG: {'✅' if rec.get('instagram') else '❌'} | "
            f"FB: {'✅' if rec.get('facebook') else '❌'}\n\n"
            f"कारण:\n{err_short}",
            btns,
        )
        raise RuntimeError(" | ".join(errors))
    else:
        row = []
        if isinstance(rec.get("facebook"), str) and rec.get("facebook"):
            row.append({"text": "📘 Facebook", "url": f"https://www.facebook.com/reel/{rec['facebook']}/"})
        row.append({"text": "📸 Instagram (@rochak.tales)", "url": "https://www.instagram.com/rochak.tales/"})
        send_telegram(
            f"✅ Neo-Kosala नया पार्ट LIVE हो गया!\n"
            f"फ़ाइल: {target['name']}\n"
            f"IG: {'✅' if rec.get('instagram') else '⏭️'} | "
            f"FB: {'✅' if rec.get('facebook') else '⏭️'}",
            [row],
        )


if __name__ == "__main__":
    main()
