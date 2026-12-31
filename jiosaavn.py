"""JioSaavn backup source: original Tamil / Indian songs when YouTube blocks the server.

search(text) -> best matching songs from JioSaavn's own search
lookup(text) -> a yt-dlp info dict for the best match (yt-dlp has a JioSaavn extractor), or None

Matching tries hard to pick the *right* song: the words of the request must be in the song
title (album and singers count too), the original wins over remix / lofi / 8D versions unless
the request asks for one, and "song", "dj", "tamil", "lyrics", "from …" filler is ignored.
"""
import difflib
import html
import re
import threading
import time

import requests

API = "https://www.jiosaavn.com/api.php"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                         "Chrome/124.0 Safari/537.36", "Accept": "application/json"}
FILLER = {"song", "songs", "tamil", "full", "video", "audio", "lyrics", "lyric", "lyrical", "official", "hd", "4k",
          "hq", "mp3", "new", "the", "from", "movie", "film", "track", "status", "whatsapp", "ft", "feat", "dj"}
VERSIONS = {"remix", "lofi", "lo-fi", "8d", "slowed", "reverb", "reprise", "unplugged", "karaoke", "instrumental",
            "bgm", "cover", "mashup", "dj", "gana", "phonk", "sped"}
status = {"ok": None, "checked": 0.0, "note": "not tested yet"}


def _words(text):
    return [w for w in re.findall(r"[a-z0-9]+", (text or "").lower())]


def _norm(w):
    """Tamil spellings in English vary a lot: kanne / kanney / kannae, thalaivaa / thalaiva, azhagu / alagu."""
    w = w.lower()
    for a, b in (("zh", "l"), ("th", "t"), ("dh", "d"), ("sh", "s"), ("ph", "f"), ("bh", "b"), ("w", "v"),
                 ("aa", "a"), ("ee", "i"), ("oo", "u"), ("ae", "e"), ("ay", "ai")):
        w = w.replace(a, b)
    w = re.sub(r"(.)\1+", r"\1", w)          # nn -> n
    if len(w) > 3 and w[-1] in "y":
        w = w[:-1]
    if len(w) > 3 and w[-1] in "eaiu" and w[-2] in "eaiu":
        w = w[:-1]
    return w


def _same(a, b):
    if a == b:
        return True
    na, nb = _norm(a), _norm(b)
    if na == nb:
        return True
    return len(na) >= 4 and len(nb) >= 4 and difflib.SequenceMatcher(None, na, nb).ratio() >= 0.8


def _has(word, words):
    return any(_same(word, w) for w in words)


def clean(text):
    """'Kannaana Kanne Video Song | Viswasam | Ajith' -> 'kannaana kanne viswasam ajith'"""
    text = html.unescape(text or "")
    text = re.sub(r"[\(\[].*?(official|video|lyric|audio|hd|4k).*?[\)\]]", " ", text, flags=re.I)
    text = text.replace("|", " ").replace("-", " ")
    return " ".join(w for w in _words(text) if w not in FILLER)


def _autocomplete(q):
    """JioSaavn's second search (the one its search box uses). Used when the main one comes back empty."""
    r = requests.get(API, params={"__call": "autocomplete.get", "_format": "json", "_marker": "0",
                                  "ctx": "web6dot0", "query": q}, headers=HEADERS, timeout=8)
    r.raise_for_status()
    out = []
    for s in ((r.json() or {}).get("songs") or {}).get("data") or []:
        info = s.get("more_info") or {}
        if not s.get("url"):
            continue
        out.append({"title": html.unescape(s.get("title") or ""), "album": html.unescape(info.get("album") or s.get("album") or ""),
                    "artists": html.unescape(info.get("primary_artists") or info.get("singers") or s.get("description") or ""),
                    "url": s["url"], "duration": 0, "language": info.get("language") or ""})
    return out


def _search_api(q, n=10):
    r = requests.get(API, params={"__call": "search.getResults", "_format": "json", "_marker": "0",
                                  "api_version": "4", "ctx": "web6dot0", "n": str(n), "p": "1", "q": q},
                     headers=HEADERS, timeout=8)
    r.raise_for_status()
    body = r.json() if r.content else {}
    if not (body or {}).get("results"):
        print(f"[jiosaavn] main search empty for '{q[:40]}' (HTTP {r.status_code}, {len(r.content)} bytes) → autocomplete")
        try:
            return _autocomplete(q)
        except Exception as exc:
            print(f"[jiosaavn] autocomplete error: {type(exc).__name__}: {exc}")
            return []
    out = []
    for s in (body or {}).get("results") or []:
        if s.get("type") not in (None, "song") or not s.get("perma_url"):
            continue
        info = s.get("more_info") or {}
        artists = ", ".join(a.get("name", "") for a in ((info.get("artistMap") or {}).get("primary_artists") or []))
        out.append({"title": html.unescape(s.get("title") or ""), "album": html.unescape(info.get("album") or ""),
                    "artists": html.unescape(artists or s.get("subtitle") or ""), "url": s["perma_url"],
                    "duration": int(info.get("duration") or 0), "language": info.get("language") or ""})
    return out


def _score(song, want, raw_words):
    title = set(_words(song["title"]))
    extra = set(_words(song["album"] + " " + song["artists"]))
    if not want:
        return 0
    in_title = sum(1 for w in want if _has(w, title))
    in_rest = sum(1 for w in want if not _has(w, title) and _has(w, extra))
    missing = len(want) - in_title - in_rest
    score = in_title * 3 + in_rest * 1.5 - missing * 2.5
    # the title should be mostly the words that were asked for
    score -= 0.6 * len([w for w in title if not _has(w, want) and w not in FILLER])
    asked_version = VERSIONS & set(raw_words)
    has_version = VERSIONS & (title | set(_words(song["album"])))
    if has_version and not asked_version:
        score -= 6                                   # original first
    if asked_version and asked_version & has_version:
        score += 3
    if song["language"] == "tamil":
        score += 0.5
    if song["duration"] and song["duration"] < 60:
        score -= 5                                   # previews / jingles
    return score


def search(text, n=10, meta=None):
    """meta = the real song (title / artist / album / duration) from Spotify or Apple Music, if found."""
    raw_words = _words(text)
    if meta:
        want = [w for w in _words(clean(meta["title"])) if w not in VERSIONS] or _words(meta["title"])
        queries = [clean(f"{meta['title']} {meta['album']}"), clean(meta["title"]), clean(f"{meta['title']} {meta['artist']}")]
    else:
        want = [w for w in _words(clean(text)) if w not in VERSIONS] or _words(clean(text))
        queries = []
    queries += [clean(text), " ".join(want)]                          # what they typed, then without "remix" etc.
    results = []
    for q in dict.fromkeys(q for q in queries if q):
        try:
            results = _search_api(q, n)
        except Exception as exc:
            print(f"[jiosaavn] search error: {type(exc).__name__}: {exc}")
            continue
        if results:
            break

    def score(song):
        sc = _score(song, want, raw_words)
        if meta and meta.get("duration") and song.get("duration"):
            gap = abs(meta["duration"] - song["duration"])
            sc += 3 if gap <= 5 else (1 if gap <= 15 else -2)        # same length = same recording
        if meta and _has(_words(meta["album"])[0] if _words(meta["album"]) else "", _words(song["album"])):
            sc += 1.5
        return sc
    ranked = sorted(results, key=score, reverse=True)
    return [(s, score(s)) for s in ranked], want


def lookup(text, ydl_options, yt_dlp, meta=None):
    """Best JioSaavn match as a yt-dlp info dict, or None when nothing matches well enough."""
    found, want = search(text, meta=meta)
    if not found:
        print(f"[jiosaavn] nothing found for: {text[:60]}")
        return None
    best, score = found[0]
    if score < max(2.0, len(want) * 1.2):            # not a real match: don't play a random song
        print(f"[jiosaavn] no close match for '{text[:50]}' (best: {best['title']} · {score:.1f})")
        return None
    opts = {k: v for k, v in ydl_options.items() if k not in ("default_search", "cookiefile", "extractor_args")}
    opts["noplaylist"] = True
    opts["format"] = "bestaudio/best"
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(best["url"], download=False)
    except Exception as exc:
        print(f"[jiosaavn] couldn't open {best['url']}: {type(exc).__name__}: {exc}")
        return None
    if not info or not info.get("url"):
        return None
    info.setdefault("title", best["title"])
    if best["artists"]:
        info["uploader"] = best["artists"]
    print(f"[jiosaavn] playing '{best['title']}' ({best['album']}) for: {text[:50]}")
    return info


def self_test(ydl_options, yt_dlp):
    """On start: can this server search JioSaavn AND reach the audio? Result goes to the log and botstatus."""
    def run():
        try:
            info = lookup("Kannaana Kanne Viswasam", ydl_options, yt_dlp)
            for probe in ("aeroplane", "makayala"):          # quick check that common searches return songs
                try:
                    print(f"[jiosaavn] self-test search '{probe}': {len(_search_api(probe))} songs")
                except Exception as exc:
                    print(f"[jiosaavn] self-test search '{probe}' failed: {exc!r}")
            if not info:
                status.update(ok=False, note="search or song page failed")
            else:
                r = requests.get(info["url"], headers={**HEADERS, "Range": "bytes=0-2047",
                                                       **(info.get("http_headers") or {})}, timeout=10, stream=True)
                ok = r.status_code in (200, 206)
                status.update(ok=ok, note=f"audio HTTP {r.status_code}")
                r.close()
        except Exception as exc:
            status.update(ok=False, note=f"{type(exc).__name__}: {exc}"[:120])
        status["checked"] = time.time()
        print(f"[jiosaavn] self-test: {'OK' if status['ok'] else 'FAILED'} ({status['note']})")
    threading.Thread(target=run, daemon=True).start()
