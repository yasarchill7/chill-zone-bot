"""Find the *real* song name before looking for the audio.

People type "alaka thaamara", "aeroplane song", "kodana kodii song tamil". This asks a music
catalogue what that song really is (exact title, singers, album/film, length), so JioSaavn and
SoundCloud can then be searched with the right words.

Catalogue used:
  * Spotify, if SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET are set in Railway Variables
    (free keys from developer.spotify.com). Best for Tamil songs.
  * otherwise Apple Music's public search (no keys needed).
Spotify itself can't be *played* by any bot (its audio is DRM-locked); it's used to find the
song, and the audio then comes from JioSaavn / SoundCloud.
"""
import base64
import os
import re
import time

import requests

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                         "Chrome/124.0 Safari/537.36"}
_token = {"value": None, "until": 0.0}
_cache = {}
FILLER = r"\b(song|songs|tamil|full|video|audio|lyrics?|lyrical|official|hd|4k|mp3|new|status|whatsapp)\b"


def _spotify_token():
    cid, secret = os.environ.get("SPOTIFY_CLIENT_ID", "").strip(), os.environ.get("SPOTIFY_CLIENT_SECRET", "").strip()
    if not cid or not secret:
        return None
    if _token["value"] and time.time() < _token["until"]:
        return _token["value"]
    auth = base64.b64encode(f"{cid}:{secret}".encode()).decode()
    r = requests.post("https://accounts.spotify.com/api/token", data={"grant_type": "client_credentials"},
                      headers={"Authorization": f"Basic {auth}"}, timeout=8)
    r.raise_for_status()
    data = r.json()
    _token.update(value=data["access_token"], until=time.time() + int(data.get("expires_in", 3600)) - 60)
    return _token["value"]


def source():
    return "Spotify" if os.environ.get("SPOTIFY_CLIENT_ID") and os.environ.get("SPOTIFY_CLIENT_SECRET") else "Apple Music"


def _spotify(q):
    tok = _spotify_token()
    if not tok:
        return None
    r = requests.get("https://api.spotify.com/v1/search", params={"q": q, "type": "track", "limit": 5, "market": "IN"},
                     headers={"Authorization": f"Bearer {tok}"}, timeout=8)
    r.raise_for_status()
    out = []
    for t in r.json().get("tracks", {}).get("items", []):
        out.append({"title": t.get("name", ""), "artist": ", ".join(a["name"] for a in t.get("artists", [])),
                    "album": (t.get("album") or {}).get("name", ""), "duration": int(t.get("duration_ms", 0) / 1000),
                    "popularity": t.get("popularity", 0)})
    return out


def _apple(q):
    r = requests.get("https://itunes.apple.com/search", params={"term": q, "entity": "song", "country": "IN",
                                                                "limit": 5}, headers=HEADERS, timeout=8)
    r.raise_for_status()
    out = []
    for t in r.json().get("results", []):
        out.append({"title": t.get("trackName", ""), "artist": t.get("artistName", ""),
                    "album": t.get("collectionName", ""), "duration": int(t.get("trackTimeMillis", 0) / 1000),
                    "popularity": 0})
    return out


def find(text):
    """Best catalogue match for what the person typed, or None. Cached for an hour."""
    q = re.sub(FILLER, " ", (text or "").lower())
    q = re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", q)).strip()
    if not q:
        return None
    hit = _cache.get(q)
    if hit and time.time() - hit[0] < 3600:
        return hit[1]
    best = None
    for name, fn in (("Spotify", _spotify), ("Apple Music", _apple)):
        try:
            items = fn(q)
        except Exception as exc:
            print(f"[songmeta] {name} error: {type(exc).__name__}: {exc}")
            items = None
        if items:
            best = dict(items[0], source=name)
            break
    _cache[q] = (time.time(), best)
    if best:
        print(f"[songmeta] '{text[:40]}' is '{best['title']}' · {best['artist'][:40]} ({best['source']})")
    return best
