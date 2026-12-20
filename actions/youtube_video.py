#youtube_video.py
import json
import re
import sys
import time
import subprocess
import shutil
from pathlib import Path
from datetime import datetime
from urllib.parse import quote_plus

try:
    import pyautogui
    _PYAUTOGUI = True
except ImportError:
    _PYAUTOGUI = False

try:
    import numpy as np
    _NUMPY = True
except ImportError:
    _NUMPY = False

try:
    import requests
    _REQUESTS_OK = True
except ImportError:
    _REQUESTS_OK = False

try:
    from youtube_transcript_api import YouTubeTranscriptApi
    _TRANSCRIPT_OK = True
except ImportError:
    _TRANSCRIPT_OK = False

from config import get_os, is_windows, is_mac, is_linux


def _get_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


BASE_DIR        = _get_base_dir()
API_CONFIG_PATH = BASE_DIR / "config" / "api_keys.json"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

_YT_VIDEO_FILTER = "EgIQAQ%3D%3D"
# Videos only, sorted by upload date — used when the user asks for the
# "latest" / "newest" video so the first hit really is the newest upload.
_YT_LATEST_FILTER  = "CAISAhAB"
_YT_POPULAR_FILTER = "CAMSAhAB"
_LATEST_WORDS = re.compile(
    r"\b(latest|newest|new|recent|last)\b|লেটেস্ট|নতুন|সর্বশেষ|শেষ", re.I)
_POPULAR_WORDS = re.compile(
    r"\b(popular|most\s+viewed|most\s+popular|top\s+video|top\s+song|biggest\s+hit|highest\s+views?)\b"
    r"|পপুলার|সবচেয়ে\s+জনপ্রিয়|জনপ্রিয়|বেশি\s+ভিউ", re.I)
_CHANNEL_WORDS = re.compile(
    r"\b(official\s+channel|official|channel)\b|চ্যানেল|অফিশিয়াল", re.I)


def _get_api_key() -> str:
    with open(API_CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)["gemini_api_key"]


def _open_url(url: str) -> None:
    try:
        if is_mac():
            subprocess.Popen(["open", url])
        elif is_linux():
            subprocess.Popen(["xdg-open", url])
        else:
            subprocess.Popen(["cmd", "/c", "start", "", url], shell=False)
    except Exception as e:
        print(f"[YouTube] ⚠️ open_url failed: {e}")

def _scrape_first_video_url(query: str) -> str | None:

    if not _REQUESTS_OK:
        return None

    if _LATEST_WORDS.search(query):
        sp = _YT_LATEST_FILTER
    elif _POPULAR_WORDS.search(query):
        sp = _YT_POPULAR_FILTER
    else:
        sp = _YT_VIDEO_FILTER
    search_url = (
        f"https://www.youtube.com/results"
        f"?search_query={quote_plus(query)}"
        f"&sp={sp}"
    )

    try:
        r    = requests.get(search_url, headers=HEADERS, timeout=10)
        html = r.text

        video_ids = re.findall(r'"videoId":"([A-Za-z0-9_-]{11})"', html)

        seen = set()
        for vid in video_ids:
            if vid in seen:
                continue
            seen.add(vid)

            if f'/shorts/{vid}' in html:
                continue
            return f"https://www.youtube.com/watch?v={vid}"

    except Exception as e:
        print(f"[YouTube] ⚠️ scrape_first_video_url failed: {e}")

    return None

_FILLER_WORDS = re.compile(
    r"\b(latest|newest|new|recent|last|popular|most|viewed|top|biggest|hit|highest|views?|"
    r"official|song|songs|music|video|videos|youtube|channel|on|of|"
    r"the|play|open|watch|his|her|their)\b|'s\b|"
    r"লেটেস্ট|নতুন|সর্বশেষ|শেষ|পপুলার|জনপ্রিয়|বেশি|ভিউ|গান|অফিশিয়াল|ভিডিওটা|ভিডিও|ইউটিউব|চ্যানেল|প্লে|এর|ের",
    re.I)
_YT_CHANNEL_FILTER = "EgIQAg%3D%3D"


def _channel_popular_video_url(query: str) -> str | None:
    """Find the TRUE all-time most-viewed video uploaded on the creator's
    OWN official channel (never third-party labels like T-Series/Zee Music,
    and not limited to just their 30 newest uploads)."""
    if not _REQUESTS_OK:
        return None
    name = re.sub(r"\s+", " ", _FILLER_WORDS.sub(" ", query)).strip(" -,.")
    if not name:
        return None
    try:
        # 1. Resolve the official channel's handle and channelId
        r = requests.get(
            "https://www.youtube.com/results?search_query="
            f"{quote_plus(name)}&sp={_YT_CHANNEL_FILTER}",
            headers=HEADERS, timeout=10)
        m_h = re.search(r'"canonicalBaseUrl":"(/@[^"]+|/channel/[^"]+)"', r.text)
        m_c = re.search(r'"channelId":"(UC[A-Za-z0-9_-]{22})"', r.text)
        if not m_h and not m_c:
            return None
        handle = m_h.group(1) if m_h else f"/channel/{m_c.group(1)}"
        chan_id = m_c.group(1) if m_c else ""
        want_tokens = {t.lower() for t in (handle, f"/channel/{chan_id}" if chan_id else "", chan_id) if t}

        # 2. Search YouTube sorted by View Count (sp=CAMSAhAB) and pick the
        #    highest-viewed videoRenderer whose owner matches THIS channel.
        r_pop = requests.get(
            "https://www.youtube.com/results?search_query="
            f"{quote_plus(name)}&sp={_YT_POPULAR_FILTER}",
            headers=HEADERS, timeout=10)
        for chunk in r_pop.text.split('"videoRenderer":{')[1:]:
            seg = chunk[:6000]
            vid_m = re.search(r'"videoId":"([A-Za-z0-9_-]{11})"', seg)
            if not vid_m:
                continue
            vid = vid_m.group(1)
            if f"/shorts/{vid}" in seg:
                continue
            seg_low = seg.lower()
            if any(tok in seg_low for tok in want_tokens):
                print(f"[YouTube] all-time popular on {handle}: {vid}")
                return f"https://www.youtube.com/watch?v={vid}"

        # 3. Fallback: yt-dlp flat extraction across up to 200 uploads on the channel
        try:
            import yt_dlp
            opts = {"quiet": True, "no_warnings": True, "skip_download": True,
                    "extract_flat": True, "playlistend": 200}
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(f"https://www.youtube.com{handle}/videos", download=False)
            entries = [e for e in ((info or {}).get("entries") or [])
                       if e and e.get("id") and "/shorts/" not in (e.get("url") or "")]
            if entries:
                best = max(entries, key=lambda e: e.get("view_count") or 0)
                if re.fullmatch(r"[A-Za-z0-9_-]{11}", best["id"]):
                    print(f"[YouTube] most popular on {handle}: {best['id']} ({best.get('view_count')} views)")
                    return f"https://www.youtube.com/watch?v={best['id']}"
        except Exception:
            pass
    except Exception as e:
        print(f"[YouTube] channel-popular lookup failed: {e}")
    return None


def _channel_latest_video_url(query: str) -> str | None:
    """"MrBeast latest video" -> the newest upload on MrBeast's OWN channel.

    Sorting a plain search by upload date returns whoever posted most
    recently ABOUT MrBeast (reaction channels, fan edits). So: find the
    channel first, then take the first entry of its Videos tab, which is
    newest-first and excludes Shorts."""
    if not _REQUESTS_OK:
        return None
    name = re.sub(r"\s+", " ", _FILLER_WORDS.sub(" ", query)).strip(" -,.")
    if not name:
        return None
    try:
        r = requests.get(
            "https://www.youtube.com/results?search_query="
            f"{quote_plus(name)}&sp={_YT_CHANNEL_FILTER}",
            headers=HEADERS, timeout=10)
        m = re.search(r'"canonicalBaseUrl":"(/@[^"]+|/channel/[^"]+)"', r.text)
        if not m:
            return None
        handle = m.group(1)
        r = requests.get(f"https://www.youtube.com{handle}/videos",
                         headers=HEADERS, timeout=10)
        vm = re.search(r'"videoId":"([A-Za-z0-9_-]{11})"', r.text)
        if vm:
            print(f"[YouTube] newest upload on {handle}: {vm.group(1)}")
            return f"https://www.youtube.com/watch?v={vm.group(1)}"
    except Exception as e:                                  # noqa: BLE001
        print(f"[YouTube] channel-latest lookup failed: {e}")
    return None


def _ytdlp_first_video_url(query: str) -> str | None:
    """Second resolver: yt-dlp's own search. Slower than the scrape but
    survives YouTube markup changes."""
    try:
        import yt_dlp
    except Exception:
        return None
    try:
        opts = {"quiet": True, "no_warnings": True, "skip_download": True,
                "extract_flat": True, "noplaylist": True}
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(f"ytsearch5:{query}", download=False)
        for e in (info or {}).get("entries") or []:
            vid = e.get("id") or ""
            url = e.get("url") or ""
            if "/shorts/" in url:
                continue
            if re.fullmatch(r"[A-Za-z0-9_-]{11}", vid):
                return f"https://www.youtube.com/watch?v={vid}"
    except Exception as e:
        print(f"[YouTube] ⚠️ yt-dlp search failed: {e}")
    return None


def resolve_watch_url(query_or_url: str) -> str | None:
    """Turn whatever the user said ("MrBeast latest video", a watch link, a
    youtu.be link, a search-results link) into a direct
    https://www.youtube.com/watch?v=ID URL.

    Opening the watch page directly is what makes playback reliable: the
    video starts on its own, so there is no need to click a result with
    JavaScript, no need for Chrome's "Allow JavaScript from Apple Events"
    pref, and nothing to ask the user for."""
    text = (query_or_url or "").strip()
    if not text:
        return None
    if _is_valid_youtube_url(text):
        vid = _extract_video_id(text)
        if vid:
            return f"https://www.youtube.com/watch?v={vid}"
        # A results page: pull the query out and resolve it.
        m = re.search(r"[?&]search_query=([^&]+)", text)
        if m:
            from urllib.parse import unquote_plus
            text = unquote_plus(m.group(1))
        else:
            return None
    if _LATEST_WORDS.search(text):
        hit = _channel_latest_video_url(text)
        if hit:
            return hit
    if _POPULAR_WORDS.search(text):
        hit = _channel_popular_video_url(text)
        if hit:
            return hit
    return _scrape_first_video_url(text) or _ytdlp_first_video_url(text)


def open_in_browser(url: str, browser: str | None = None) -> str:
    """Open `url` in the user's real browser without piling up duplicate
    YouTube tabs: if the browser is already running on YouTube on macOS,
    reuse that tab instead of opening a brand-new tab every time."""
    try:
        from actions import _mac_chrome as _mc
        target = (browser or "chrome").lower().strip()
        if _mc.available() and _mc.app_name(target) and _mc.is_running(target):
            try:
                # If Chrome already has a window open, reuse its active tab when
                # on YouTube (or empty/newtab) instead of piling up extra tabs.
                cur = _mc.active_url(target)
                wanted_id = _extract_video_id(url)
                current_id = _extract_video_id(cur)
                if wanted_id and current_id == wanted_id:
                    try:
                        state = _mc.seek_video(target, playback_action="status")
                        if "(paused)" in state:
                            resumed = _mc.seek_video(target, playback_action="resume")
                            _mc.arm_auto_ad_skip(target, boost_seconds=35.0)
                            return ("Resumed the already-open YouTube video without "
                                    f"refreshing it. {resumed}")
                        if "(playing)" in state:
                            _mc.arm_auto_ad_skip(target, boost_seconds=35.0)
                            return (f"Already playing the requested YouTube video ({url}); "
                                    "left the current page in place without refreshing it.")
                    except Exception:
                        pass
                    return (f"The requested YouTube video is already open ({url}); "
                            "left the current page in place without refreshing it.")
                if ("youtube.com" in cur or "youtu.be" in cur
                        or not cur or cur.startswith(("chrome://newtab", "about:blank"))):
                    res = _mc.navigate(target, url)
                    _mc.arm_auto_ad_skip(target, boost_seconds=35.0)
                    return res
            except Exception:
                pass
        _mc.arm_auto_ad_skip(target, boost_seconds=35.0)
    except Exception:
        pass
    try:
        from actions import browser_control as _bc
        if browser:
            return _bc._open_native(url, browser)
    except Exception as e:
        print(f"[YouTube] ⚠️ native open via browser_control failed: {e}")
    _open_url(url)
    return f"Opened: {url}"


def _extract_video_id(url: str) -> str | None:
    match = re.search(
        r"(?:v=|\/v\/|youtu\.be\/|\/embed\/|\/shorts\/)([A-Za-z0-9_-]{11})", url
    )
    return match.group(1) if match else None


def _is_valid_youtube_url(url: str) -> bool:
    return bool(re.search(r"(youtube\.com|youtu\.be)", url or ""))


def _ask_for_url(prompt_text: str = "YouTube video URL:") -> str | None:
    try:
        import tkinter as tk
        from tkinter import simpledialog

        root = tk._default_root
        if root is None:
            root = tk.Tk()
            root.withdraw()

        url = simpledialog.askstring("J.A.R.V.I.S", prompt_text, parent=root)
        return url.strip() if url else None
    except Exception as e:
        print(f"[YouTube] ⚠️ URL dialog failed: {e}")
        return None


def _get_transcript(video_id: str) -> str | None:
    if not _TRANSCRIPT_OK:
        return None
    try:
        transcript_list = YouTubeTranscriptApi.list_transcripts(video_id)
        transcript      = None

        lang_priority = ["en", "tr", "de", "fr", "es", "it", "pt", "ru", "ja", "ko", "ar", "zh"]

        try:
            transcript = transcript_list.find_manually_created_transcript(lang_priority)
        except Exception:
            pass

        if transcript is None:
            try:
                transcript = transcript_list.find_generated_transcript(lang_priority)
            except Exception:
                for t in transcript_list:
                    transcript = t
                    break

        if transcript is None:
            return None

        fetched = transcript.fetch()
        return " ".join(entry["text"] for entry in fetched)

    except Exception as e:
        print(f"[YouTube] ⚠️ Transcript fetch failed: {e}")
        return None


def _summarize_with_gemini(transcript: str, video_url: str) -> str:
    from google.genai import types
    from core import gemini

    max_chars = 80000
    truncated = transcript[:max_chars] + ("..." if len(transcript) > max_chars else "")
    # A whole transcript can be 80k characters, hence the long deadline — but a
    # deadline there is, and the ladder in core/gemini.py picks the model.
    response = gemini.call(
        f"Please summarize this YouTube video transcript:\n\n{truncated}",
        tier=gemini.SMART,
        timeout_ms=60_000,
        config=types.GenerateContentConfig(
            system_instruction=(
                "You are JARVIS, an AI assistant. "
                "Summarize YouTube video transcripts clearly and concisely. "
                "Structure: 1-sentence overview, then 3-5 key points. "
                "Be direct. Address the user as 'sir'. "
                "Match the language of the transcript."
            )
        )
    )
    if response is None:
        return "I couldn't reach Gemini to summarise that transcript, sir."
    return (response.text or "").strip()


def _save_summary(content: str, video_url: str) -> str:
    ts       = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"youtube_summary_{ts}.txt"
    desktop  = Path.home() / "Desktop"
    desktop.mkdir(parents=True, exist_ok=True)
    filepath = desktop / filename

    header = (
        f"JARVIS — YouTube Summary\n"
        f"{'─' * 50}\n"
        f"URL    : {video_url}\n"
        f"Date   : {datetime.now().strftime('%Y-%m-%d %H:%M')}\n"
        f"{'─' * 50}\n\n"
    )
    filepath.write_text(header + content, encoding="utf-8")

    try:
        if is_windows():
            subprocess.Popen(["notepad.exe", str(filepath)])
        elif is_mac():
            subprocess.Popen(["open", "-t", str(filepath)])
        else:
            subprocess.Popen(["xdg-open", str(filepath)])
    except Exception as e:
        print(f"[YouTube] ⚠️ Could not open text editor: {e}")

    return str(filepath)


def _scrape_video_info(video_id: str) -> dict:
    if not _REQUESTS_OK:
        return {}
    url = f"https://www.youtube.com/watch?v={video_id}"
    try:
        r    = requests.get(url, headers=HEADERS, timeout=12)
        html = r.text
        info = {}

        for key, pattern in [
            ("title",    r'"title":\{"runs":\[\{"text":"([^"]+)"'),
            ("channel",  r'"ownerChannelName":"([^"]+)"'),
            ("views",    r'"viewCount":"(\d+)"'),
            ("duration", r'"lengthSeconds":"(\d+)"'),
            ("likes",    r'"label":"([0-9,]+ likes)"'),
        ]:
            match = re.search(pattern, html)
            if match:
                raw = match.group(1)
                if key == "views":
                    info[key] = f"{int(raw):,}"
                elif key == "duration":
                    secs = int(raw)
                    info[key] = f"{secs // 60}:{secs % 60:02d}"
                else:
                    info[key] = raw

        return info
    except Exception as e:
        print(f"[YouTube] ⚠️ Info scrape failed: {e}")
        return {}


def _scrape_trending(region: str = "TR", max_results: int = 8) -> list[dict]:
    if not _REQUESTS_OK:
        return []
    url = f"https://www.youtube.com/feed/trending?gl={region.upper()}"
    try:
        r    = requests.get(url, headers=HEADERS, timeout=12)
        html = r.text

        titles   = re.findall(r'"title":\{"runs":\[\{"text":"([^"]+)"\}\]', html)
        channels = re.findall(r'"ownerText":\{"runs":\[\{"text":"([^"]+)"', html)

        results, seen = [], set()
        for i, title in enumerate(titles):
            if title in seen or len(title) < 5:
                continue
            seen.add(title)
            channel = channels[i] if i < len(channels) else "Unknown"
            results.append({"rank": len(results) + 1, "title": title, "channel": channel})
            if len(results) >= max_results:
                break

        return results
    except Exception as e:
        print(f"[YouTube] ⚠️ Trending scrape failed: {e}")
        return []

def _handle_play(parameters: dict, player) -> str:
    query = (parameters.get("query") or parameters.get("url") or "").strip()
    browser = (parameters.get("browser") or "").strip().lower() or None
    if not query:
        return "Please tell me what you'd like to watch, sir."

    if player:
        player.write_log(f"[YouTube] Searching: {query}")

    print(f"[YouTube] 🔍 Resolving first non-Shorts video for: {query}")

    video_url = resolve_watch_url(query)

    if video_url:
        print(f"[YouTube] ▶️ Opening: {video_url}")
        opened = open_in_browser(video_url, browser)
        if opened.startswith(("Already playing", "Resumed", "The requested YouTube video is already open")):
            return opened
        # The watch page autoplays — no click, no JavaScript, no permission.
        return (f"Playing on YouTube now: {query} ({video_url}). The video "
                f"page is open and starts by itself — nothing else to do, "
                f"do not click anything or ask the user for permission.")

    print(f"[YouTube] ⚠️ Scrape failed, opening filtered search page")
    fallback_url = (
        f"https://www.youtube.com/results"
        f"?search_query={quote_plus(query)}"
        f"&sp={_YT_VIDEO_FILTER}"
    )
    open_in_browser(fallback_url, browser)
    return f"Opened YouTube search for: {query} (manual selection required)"


def _handle_summarize(parameters: dict, player, speak) -> str:
    if not _TRANSCRIPT_OK:
        return "youtube-transcript-api is not installed. Run: pip install youtube-transcript-api"

    url = _ask_for_url("Please paste the YouTube video URL:")
    if not url:
        return "No URL provided, sir. Summary cancelled."
    if not _is_valid_youtube_url(url):
        return "That doesn't appear to be a valid YouTube URL, sir."

    video_id = _extract_video_id(url)
    if not video_id:
        return "Could not extract video ID from that URL, sir."

    if player:
        player.write_log(f"[YouTube] Summarizing: {url}")
    if speak:
        speak("Fetching the transcript now, sir. One moment.")

    transcript = _get_transcript(video_id)
    if not transcript:
        return "I couldn't retrieve a transcript for that video, sir."

    if speak:
        speak("Transcript retrieved. Generating summary now.")

    try:
        summary = _summarize_with_gemini(transcript, url)
    except Exception as e:
        return f"Summary generation failed, sir: {e}"

    if speak:
        speak(summary)

    if parameters.get("save", False):
        saved_path = _save_summary(summary, url)
        return f"Summary complete and saved to Desktop: {saved_path}"

    return summary


def _handle_get_info(parameters: dict, player, speak) -> str:
    url = parameters.get("url", "").strip()
    if not url:
        url = _ask_for_url("Please paste the YouTube video URL:")
    if not url or not _is_valid_youtube_url(url):
        return "Please provide a valid YouTube URL, sir."

    video_id = _extract_video_id(url)
    if not video_id:
        return "Could not extract video ID, sir."

    if player:
        player.write_log(f"[YouTube] Getting info: {url}")

    info = _scrape_video_info(video_id)
    if not info:
        return "Could not retrieve video information, sir."

    lines = [
        f"{key.capitalize()}: {info[key]}"
        for key in ("title", "channel", "views", "duration", "likes")
        if key in info
    ]
    result = "\n".join(lines)

    if speak:
        speak(f"Here's the video info, sir. {result.replace(chr(10), '. ')}")

    return result


def _handle_trending(parameters: dict, player, speak) -> str:
    region = parameters.get("region", "TR").upper()

    if player:
        player.write_log(f"[YouTube] Trending: {region}")

    trending = _scrape_trending(region=region, max_results=8)
    if not trending:
        return f"Could not fetch trending videos for region {region}, sir."

    lines  = [f"Top trending videos in {region}:"]
    lines += [f"{v['rank']}. {v['title']} — {v['channel']}" for v in trending]
    result = "\n".join(lines)

    if speak:
        top3   = trending[:3]
        spoken = "Here are the top trending videos, sir. " + ". ".join(
            f"Number {v['rank']}: {v['title']} by {v['channel']}" for v in top3
        )
        speak(spoken)

    return result

def _handle_control(parameters: dict, player, speak=None) -> str:
    """Seek, skip, pause, resume, mute, unmute, fullscreen, or read time
    for the currently playing YouTube/browser (or HUD) video."""
    action   = (parameters.get("action") or "seek").lower().strip()
    browser  = (parameters.get("browser") or "chrome").lower().strip()
    position = parameters.get("position") or parameters.get("timestamp")
    offset   = parameters.get("offset") or parameters.get("seconds")
    from_end = parameters.get("from_end")
    percent  = parameters.get("percent")
    pb_act   = action if action in ("pause", "resume", "toggle", "mute", "unmute", "fullscreen", "time", "status") else None
    if pb_act == "time":
        pb_act = "status"

    # 1. Try the real macOS browser first
    try:
        from actions import _mac_chrome as _mc
        if _mc.available():
            candidates = [browser] + [b for b in ("chrome", "brave", "edge") if b != browser]
            for b in candidates:
                if _mc.app_name(b) and _mc.is_running(b):
                    out = _mc.seek_video(
                        b, position=position, offset=offset,
                        from_end=from_end, percent=percent,
                        playback_action=pb_act,
                    )
                    if out and out != "NO_VIDEO":
                        return out
    except Exception as e:
        print(f"[YouTube] browser video control note: {e}")

    # 2. Fallback: HUD built-in video player if active
    if player and hasattr(player, "video_is_playing") and player.video_is_playing():
        from actions import video_player as _vp
        mapped = "seek" if action in ("seek", "skip", "jump") else action
        return _vp.video_player({**parameters, "action": mapped}, player=player)

    return "Could not find an active video in Chrome or the HUD to control."


def _handle_skip_ad(parameters: dict, player=None, speak=None) -> str:
    browser = (parameters.get("browser") or "chrome").lower().strip()
    wait_s  = float(parameters.get("wait_seconds", 6.0))
    try:
        from actions import _mac_chrome as _mc
        if _mc.available():
            candidates = [browser] + [b for b in ("chrome", "brave", "edge") if b != browser]
            for b in candidates:
                if _mc.app_name(b) and _mc.is_running(b):
                    return _mc.skip_ad(b, wait_seconds=wait_s)
    except Exception as e:
        return f"Could not skip the ad: {e}. Do NOT claim it was skipped."
    return "No supported running browser found to skip the ad. Do NOT claim it was skipped."


_ACTION_MAP = {
    "play":       _handle_play,
    "skip_ad":    _handle_skip_ad,
    "seek":       _handle_control,
    "skip":       _handle_control,
    "pause":      _handle_control,
    "resume":     _handle_control,
    "mute":       _handle_control,
    "unmute":     _handle_control,
    "fullscreen": _handle_control,
    "time":       _handle_control,
    "summarize":  _handle_summarize,
    "get_info":   _handle_get_info,
    "trending":   _handle_trending,
}


def youtube_video(
    parameters:     dict,
    response=None,
    player=None,
    session_memory=None,
    speak=None,
) -> str:
    params = parameters or {}
    action = params.get("action", "play").lower().strip()

    if player:
        player.write_log(f"[YouTube] Action: {action}")
    print(f"[YouTube] ▶️  Action: {action}  Params: {params}")

    handler = _ACTION_MAP.get(action)
    if handler is None:
        return (
            f"Unknown YouTube action: '{action}'. "
            "Available: play, summarize, get_info, trending."
        )

    try:
        if action == "play":
            return handler(params, player) or "Done."
        return handler(params, player, speak) or "Done."
    except Exception as e:
        print(f"[YouTube] ❌ Error in {action}: {e}")
        return f"YouTube {action} failed, sir: {e}"


# ── Tool declaration (auto-discovered by core/action_loader.py) ──────────────
TOOL = {
    "name": "youtube_video",
    "description": (
        "YouTube controls and information. For visible playback in the user's "
        "real browser, use browser_control(action='search', engine='youtube') "
        "followed by browser_control(action='click_video') so the user sees "
        "the results and selection. Do NOT use this tool's action='play' for "
        "ordinary searches; it resolves the video off-screen before opening it. "
        "Use this tool for summarize, get_info, trending, and precise seeking. "
        "Use browser_control for visible pause/resume and explicit skip_ad requests."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": "play | skip_ad | seek | skip | pause | resume | mute | unmute | fullscreen | time | summarize | get_info | trending (default: play)"
            },
            "query": {
                "type": "STRING",
                "description": "For play: what to search for, or a YouTube link. Pass the user's own words."
            },
            "browser": {
                "type": "STRING",
                "description": "Browser to open it in when the user names one (chrome, brave, edge, safari...). Omit for the default browser."
            },
            "save": {
                "type": "BOOLEAN",
                "description": "Save summary to Notepad (summarize only)"
            },
            "region": {
                "type": "STRING",
                "description": "Country code for trending e.g. TR, US"
            },
            "url": {
                "type": "STRING",
                "description": "Video URL for get_info action"
            },
            "from_end": {
                "type": "STRING",
                "description": "For seek/skip: jump to last N seconds or duration before end (e.g. '300' or '5:00' or '5m' for last 5 minutes)"
            },
            "position": {
                "type": "STRING",
                "description": "For seek/skip: exact timestamp to jump to (e.g. '5:30', '1:02:15', or seconds)"
            },
            "offset": {
                "type": "STRING",
                "description": "For seek/skip: relative skip in seconds (e.g. '+30', '-15', '+2m')"
            },
            "percent": {
                "type": "NUMBER",
                "description": "For seek/skip: percentage 0-100 of video duration"
            }
        },
        "required": []
    },
    "handler": youtube_video,
}
