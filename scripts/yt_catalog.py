#!/usr/bin/env python3
"""
קטלוג היוטיוב של אופק: רץ פעם ביום ב-GitHub Actions ומפיק את catalog/yt.json.

מה הוא עושה:
  1. גילוי: מחפש ב-YouTube Data API סדרות חדשות לכל קטגוריה (type=video, videoEmbeddable=true, regionCode=IL),
     ובקטגוריות ה-VOD גם רשימות השמעה שמארגנות פרקים לפי סדרה. סדרה חדשה נכנסת כמועמדת לאישור.
  2. סנכרון: לכל סדרה (מ-follow.json ומהגילויים הקודמים) אוסף את 25 הפרקים האחרונים עם צפיות, משך,
     תאריך ותמונות, ובודק: ציבורי, embeddable, זמין בישראל, לא שידור חי, לא קדימון/Shorts, ארוך מספיק.
  3. כותב קובץ JSON אחד שאופק מושך פעם ביום, בלי שום מפתח במכשיר.

בלי מפתח (YT_API_KEY ריק) הוא עובד במצב מצומצם: רק סנכרון מפידי ה-Atom הרשמיים, בלי גילוי.
רק ספריית התקן של פייתון, בלי התקנות.
"""
import datetime as dt
import json
import os
import re
import sys
import urllib.parse
import urllib.error
from zoneinfo import ZoneInfo
import urllib.request
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FOLLOW = os.path.join(ROOT, "catalog", "follow.json")
OUT = os.path.join(ROOT, "catalog", "yt.json")
KEY = os.environ.get("YT_API_KEY", "").strip()
API = "https://www.googleapis.com/youtube/v3/"

# אותן קטגוריות כמו באפליקציה (YtLibrary.SECTIONS)
SECTIONS = [
    {"id": "pod.talk", "q": ["פודקאסט ראיון מלא", "פודקאסט שיחה עומק"], "min": 15 * 60, "podcast": True},
    {"id": "pod.money", "q": ["פודקאסט כלכלה", "פודקאסט השקעות ועסקים"], "min": 15 * 60, "podcast": True},
    {"id": "pod.sport", "q": ["פודקאסט ספורט", "פודקאסט כדורגל"], "min": 15 * 60, "podcast": True},
    {"id": "pod.culture", "q": ["פודקאסט היסטוריה", "פודקאסט תרבות ומדע"], "min": 15 * 60, "podcast": True},
    {"id": "pod.kan", "q": [], "min": 10 * 60, "podcast": True},
    {"id": "vod.travel", "q": ["ולוג טיול תרמילאים", "טיול תרמילאים פרק", "backpacking travel documentary", "travel vlog full episode"], "min": 4 * 60, "podcast": False},
    {"id": "vod.nature", "q": ["חיים בכפר בישול בטבע", "rural life cooking countryside", "off grid cabin build", "traditional craft village life"], "min": 3 * 60, "podcast": False},
    {"id": "vod.exclusive", "q": ["סדרת רשת פרק מלא", "youtube original series full episode", "web series episode 1"], "min": 5 * 60, "podcast": False},
]
SEC = {s["id"]: s for s in SECTIONS}
JUNK = re.compile(r"(?i)(#shorts?\b|\btrailer\b|\bteaser\b|\bpromo\b|טריילר|קדימון|טיזר|\bshorts?\b|תקציר הפרק הבא|coming soon|\bclip\b|\bhighlights?\b|קטע מפרק|קטע מתוך|תקציר)")
NEW_PER_SECTION = 5
EPISODES = 25
units = 0
search_calls = 0
api_stopped = False
search_stopped = False
UNIT_LIMIT = min(2500, max(0, int(os.environ.get("VOD_QUOTA_LIMIT", "2500"))))
SEARCH_LIMIT = min(12, max(0, int(os.environ.get("VOD_SEARCH_LIMIT", "12"))))


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def get(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": "OfekCatalog/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8")


class QuotaError(Exception):
    pass


class SearchQuotaError(QuotaError):
    pass


def api(path, cost=1):
    global units, search_calls, api_stopped, search_stopped
    is_search = path.startswith("search?")
    if api_stopped or units + cost > UNIT_LIMIT:
        raise QuotaError("local API budget exhausted")
    if is_search and (search_stopped or search_calls >= SEARCH_LIMIT):
        raise SearchQuotaError("local search budget exhausted")
    units += cost
    if is_search:
        search_calls += 1
    try:
        return json.loads(get(API + path + "&key=" + urllib.parse.quote(KEY)))
    except urllib.error.HTTPError as e:
        try:
            data = json.loads(e.read(65536))
            errors = data.get("error", {}).get("errors", [])
            reasons = {x.get("reason", "") for x in errors if isinstance(x, dict)}
        except Exception:
            reasons = set()
        quota = bool(reasons & {"quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded", "userRateLimitExceeded"}) or e.code == 429
        if quota and is_search:
            search_stopped = True
            raise SearchQuotaError("YouTube search quota exhausted") from None
        if quota or e.code in (401, 403):
            api_stopped = True
            raise QuotaError(f"YouTube API stopped: HTTP {e.code}") from None
        raise RuntimeError(f"YouTube API HTTP {e.code}") from None
    except OSError:
        raise RuntimeError("YouTube API network failure") from None


def iso_sec(d):
    m = re.match(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", d or "")
    if not m:
        return 0
    dd, h, mm, s = (int(x or 0) for x in m.groups())
    return dd * 86400 + h * 3600 + mm * 60 + s


def thumbs_for(vid):
    return [f"https://i.ytimg.com/vi/{vid}/{n}.jpg" for n in ("maxresdefault", "sddefault", "hqdefault", "mqdefault")]


def is_playlist(sid):
    return sid.startswith(("PL", "OL"))


def uploads_of(sid):
    return sid if is_playlist(sid) else "UU" + sid[2:]


# ------------------------------------------------------------ פרטי פרקים (עם מפתח)
def details(ids, min_sec):
    out = []
    for i in range(0, len(ids), 50):
        chunk = ids[i:i + 50]
        r = api("videos?part=snippet,contentDetails,statistics,status&id=" + ",".join(chunk))
        for o in r.get("items", []):
            sn, cd, st = o.get("snippet", {}), o.get("contentDetails", {}), o.get("status", {})
            title = sn.get("title", "")
            dur = iso_sec(cd.get("duration"))
            reg = cd.get("regionRestriction") or {}
            allowed = "allowed" not in reg or "IL" in reg["allowed"]
            blocked = "IL" in reg.get("blocked", [])
            reasons = []
            if st.get("privacyStatus") != "public": reasons.append("private")
            if not st.get("embeddable", False): reasons.append("not-embeddable")
            if not allowed or blocked: reasons.append("blocked-in-IL")
            if sn.get("liveBroadcastContent", "none") != "none": reasons.append("live")
            if dur < min_sec: reasons.append("short")
            if JUNK.search(title): reasons.append("trailer/clip")
            th = sn.get("thumbnails") or {}
            thumbs = [th[k]["url"] for k in ("maxres", "standard", "high", "medium", "default") if k in th and th[k].get("url")]
            out.append({
                "id": o["id"], "title": title, "published": sn.get("publishedAt", ""),
                "views": int(o.get("statistics", {}).get("viewCount", 0) or 0), "durationSec": dur,
                "thumbs": thumbs, "ok": not reasons and bool(thumbs), "why": reasons,
            })
    return out


def latest_ids(playlist_id, n=EPISODES):
    r = api(f"playlistItems?part=contentDetails&maxResults={n}&playlistId={urllib.parse.quote(playlist_id)}")
    return [i["contentDetails"]["videoId"] for i in r.get("items", []) if i.get("contentDetails", {}).get("videoId")]


# ------------------------------------------------------------ בלי מפתח: פיד ה-Atom הרשמי
NS = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015", "m": "http://search.yahoo.com/mrss/"}


def atom(sid):
    qs = [f"playlist_id={sid}"] if is_playlist(sid) else [f"playlist_id=UULF{sid[2:]}", f"channel_id={sid}"]
    for q in qs:
        try:
            root = ET.fromstring(get("https://www.youtube.com/feeds/videos.xml?" + q))
        except Exception as e:
            log("  atom fail", q, e)
            continue
        out = []
        for e in root.findall("a:entry", NS):
            vid = e.findtext("yt:videoId", "", NS)
            link = (e.find("a:link", NS).get("href") if e.find("a:link", NS) is not None else "")
            title = e.findtext("a:title", "", NS)
            if not vid or "/shorts/" in link:
                continue
            st = e.find("m:group/m:community/m:statistics", NS)
            out.append({"id": vid, "title": title, "published": e.findtext("a:published", "", NS),
                        "views": int(st.get("views", 0)) if st is not None else 0, "durationSec": 0,
                        "thumbs": thumbs_for(vid), "ok": not JUNK.search(title), "why": [] if not JUNK.search(title) else ["trailer/clip"]})
        if out:
            return out
    return []


def episodes_of(sid, min_sec):
    if KEY:
        return details(latest_ids(uploads_of(sid)), min_sec)
    return atom(sid)


def info_of(sid):
    """שם רשמי ותיאור מהעמוד הרשמי (בסיס לבדיקת בלעדיות במסך האישור)."""
    if is_playlist(sid):
        it = (api(f"playlists?part=snippet&id={sid}").get("items") or [{}])[0].get("snippet", {})
        return it.get("title", ""), it.get("channelId", ""), it.get("channelTitle", ""), it.get("description", "")[:400]
    it = (api(f"channels?part=snippet&id={sid}").get("items") or [{}])[0].get("snippet", {})
    return it.get("title", ""), sid, it.get("title", ""), it.get("description", "")[:400]


# ------------------------------------------------------------ גילוי
def discover(known):
    found = []
    for sec in SECTIONS:
        if not sec["q"]:
            continue
        hits = {}
        for q in sec["q"]:
            dur = "long" if sec["min"] >= 15 * 60 else "medium"
            r = api("search?part=snippet&type=video&videoEmbeddable=true&regionCode=IL&relevanceLanguage=he&maxResults=25"
                    f"&videoDuration={dur}&q={urllib.parse.quote(q)}", cost=100)
            for it in r.get("items", []):
                ch = it.get("snippet", {}).get("channelId")
                if ch:
                    hits.setdefault(ch, 0)
                    hits[ch] += 1
            if not sec["podcast"]:
                r = api(f"search?part=snippet&type=playlist&regionCode=IL&relevanceLanguage=he&maxResults=10&q={urllib.parse.quote(q)}", cost=100)
                for it in r.get("items", []):
                    pid = it.get("id", {}).get("playlistId")
                    if pid:
                        hits.setdefault(pid, 0)
                        hits[pid] += 2
        new = [k for k, _ in sorted(hits.items(), key=lambda x: -x[1]) if k not in known][:NEW_PER_SECTION * 2]
        added = 0
        for sid in new:
            if added >= NEW_PER_SECTION:
                break
            try:
                title, ch, ch_title, basis = info_of(sid)
                eps = details(latest_ids(uploads_of(sid), 12), sec["min"])
            except QuotaError:
                raise
            except Exception as e:
                log("  candidate fail", sid, e)
                continue
            if sum(1 for e in eps if e["ok"]) < 2:
                continue
            found.append({"id": sid, "title": title or sid, "channelId": ch or sid, "channelTitle": ch_title or title,
                          "section": sec["id"], "status": "pending", "basis": basis,
                          "discovered": dt.date.today().isoformat(), "episodes": eps})
            known.add(sid)
            added += 1
        log(f"{sec['id']}: {len(hits)} hits, {added} new")
    return found


def main():
    follow = json.load(open(FOLLOW, encoding="utf-8"))["series"]
    prev = {}
    if os.path.exists(OUT):
        try:
            prev = {s["id"]: s for s in json.load(open(OUT, encoding="utf-8")).get("series", [])}
        except Exception:
            prev = {}
    # follow.json גובר על מה שהיה (שם, קטגוריה, סטטוס שנקבעו ידנית)
    series = dict(prev)
    for f in follow:
        s = series.get(f["id"], {})
        s.update({"id": f["id"], "title": s.get("title") or f["title"], "channelId": s.get("channelId") or f["id"],
                  "channelTitle": s.get("channelTitle") or f["title"], "section": f["section"], "status": f.get("status", "approved")})
        series[f["id"]] = s

    discovered = 0
    refreshed = 0
    if not KEY:
        sys.exit('Missing YT_API_KEY GitHub Secret; previous VOD catalog unchanged.')

    for sid, s in series.items():
        if s.get("status") == "rejected":
            s["episodes"] = []
            continue
        sec = SEC.get(s.get("section"), {"min": 0})
        try:
            eps = episodes_of(sid, sec["min"])
        except QuotaError as e:
            log("quota reached during sync:", e)
            break
        except Exception as e:
            log("  sync fail", sid, e)
            continue
        if eps:
            # כפילות: אותו שם פרק פעמיים באותה סדרה
            seen = set()
            for e in eps:
                k = re.sub(r"\W+", "", e["title"].lower())
                if k in seen and e["ok"]:
                    e["ok"] = False
                    e["why"] = e["why"] + ["duplicate"]
                seen.add(k)
            s["episodes"] = eps
            s["synced"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            refreshed += 1

    # Discovery is deliberately opt-in, after refreshing approved sources.
    if os.environ.get("VOD_DISCOVER", "false").lower() == "true" and not api_stopped:
        try:
            for s in discover(set(series) | {s.get("channelId") for s in series.values()}):
                series[s["id"]] = s
                discovered += 1
        except QuotaError as e:
            log("discovery stopped:", e)
    if not refreshed and not discovered:
        sys.exit("No verified VOD refresh; previous publication unchanged.")

    out = {
        "version": 1,
        "generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "mode": "api" if KEY else "atom",
        "apiUnits": units,
        "searchCalls": search_calls,
        "series": sorted(series.values(), key=lambda s: (s.get("section", ""), s.get("status", ""), s.get("title", ""))),
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    ok = sum(1 for s in series.values() for e in s.get("episodes", []) if e["ok"])
    log(f"done: {len(series)} series, {discovered} new, {ok} playable episodes, ~{units} API units")


if __name__ == "__main__":
    main()
