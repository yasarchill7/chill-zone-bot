"""CHILL ZONE voice diagnostics: find exactly where audio stops on a host.

Owner / admins type `vtest` in a server text channel while sitting in a voice channel.
1. UDP / NAT test with STUN (no Discord): does outbound UDP work, does a reply come back,
   is the NAT mapping stable (same public port for two servers = not symmetric)?
2. Pipeline test: a 440 Hz sine wave from FFmpeg (no YouTube, no yt-dlp) is played for 12 s while
   every stage is counted: PCM frames read, Opus frames encoded, packets handed to the UDP socket,
   bytes, socket errors, DAVE state, the IP Discord's IP discovery saw vs the IP STUN saw.
Nothing secret is logged (no token, no keys, no cookies).
"""
import asyncio
import os
import socket
import struct
import time

import discord

_bot = None
FFMPEG = "ffmpeg"
STUN_SERVERS = [("stun.l.google.com", 19302), ("stun.cloudflare.com", 3478)]


# ------------------------------------------------------------------ STUN -----
def _stun_query(sock, host, port, timeout=3.0):
    """One STUN Binding request on an existing UDP socket -> (public_ip, public_port) or an error string."""
    tid = os.urandom(12)
    req = struct.pack("!HHI", 0x0001, 0, 0x2112A442) + tid
    try:
        addr = socket.gethostbyname(host)
        sock.settimeout(timeout)
        sock.sendto(req, (addr, port))
        data, _ = sock.recvfrom(2048)
    except socket.timeout:
        return f"timeout (no UDP reply from {host})"
    except OSError as exc:
        return f"{type(exc).__name__}: {exc}"
    if len(data) < 20 or data[8:20] != tid:
        return "bad reply"
    i = 20
    while i + 4 <= len(data):
        atype, alen = struct.unpack("!HH", data[i:i + 4])
        val = data[i + 4:i + 4 + alen]
        if atype in (0x0020, 0x0001) and len(val) >= 8:             # XOR-MAPPED / MAPPED-ADDRESS
            port_ = struct.unpack("!H", val[2:4])[0]
            ip = val[4:8]
            if atype == 0x0020:
                port_ ^= 0x2112
                ip = bytes(b ^ m for b, m in zip(ip, struct.pack("!I", 0x2112A442)))
            return socket.inet_ntoa(ip), port_
        i += 4 + alen + ((4 - alen % 4) % 4)
    return "no address in reply"


def stun_test():
    out = {"local_port": None, "results": []}
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.bind(("0.0.0.0", 0))
        out["local_port"] = s.getsockname()[1]
        for host, port in STUN_SERVERS:
            out["results"].append((host, _stun_query(s, host, port)))
        s.close()
    except OSError as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out


# ------------------------------------------------------------- counting -----
class CountingSource(discord.AudioSource):
    def __init__(self, inner, stats):
        self.inner, self.stats = inner, stats

    def read(self):
        data = self.inner.read()
        if data:
            self.stats["pcm_frames"] += 1
            self.stats["pcm_bytes_last"] = len(data)
            if not any(data[:64]):
                self.stats["pcm_silent_frames"] += 1
        else:
            self.stats["pcm_empty_reads"] += 1
        return data

    def is_opus(self):
        return self.inner.is_opus()

    def cleanup(self):
        self.inner.cleanup()


def instrument(vc, stats):
    """Wrap the voice client's send path (instance attributes only, nothing global)."""
    orig_send = vc.send_audio_packet

    def send_audio_packet(data, *, encode=True):
        stats["send_calls"] += 1
        enc = getattr(vc, "encoder", None)
        if enc is not None and not getattr(enc, "_cz_wrapped", False):
            orig_encode = enc.encode

            def encode_(pcm, frame_size):
                try:
                    res = orig_encode(pcm, frame_size)
                    stats["opus_ok"] += 1
                    stats["opus_bytes_last"] = len(res)
                    return res
                except Exception as exc:
                    stats["opus_err"] += 1
                    stats["last_error"] = f"opus: {type(exc).__name__}: {exc}"
                    raise
            try:
                enc.encode = encode_
                enc._cz_wrapped = True
            except Exception:
                pass
        try:
            return orig_send(data, encode=encode)
        except Exception as exc:
            stats["send_err"] += 1
            stats["last_error"] = f"send: {type(exc).__name__}: {exc}"
            raise

    vc.send_audio_packet = send_audio_packet
    conn = getattr(vc, "_connection", None)
    if conn is not None and hasattr(conn, "send_packet"):
        orig_packet = conn.send_packet

        def send_packet(packet):
            stats["udp_packets"] += 1
            stats["udp_bytes"] += len(packet)
            try:
                return orig_packet(packet)
            except OSError as exc:
                stats["udp_err"] += 1
                stats["last_error"] = f"udp: {type(exc).__name__}: {exc}"
                raise
        try:
            conn.send_packet = send_packet
            stats["udp_hooked"] = True
        except Exception as exc:
            stats["udp_hooked"] = f"no ({exc})"


def voice_state_info(vc):
    conn = getattr(vc, "_connection", None)
    info = {}
    if conn is None:
        return info
    for name in ("ip", "port", "mode", "endpoint", "endpoint_ip", "voice_port", "ssrc", "dave_protocol_version"):
        if hasattr(conn, name):
            val = getattr(conn, name)
            info[name] = val if isinstance(val, (int, str, type(None))) else type(val).__name__
    sock = getattr(conn, "socket", None)
    if sock is not None:
        try:
            info["udp_local"] = "%s:%s" % sock.getsockname()
        except OSError:
            pass
    dave = [n for n in dir(conn) if "dave" in n.lower() and not n.startswith("__")]
    info["dave_attrs"] = ", ".join(dave[:8]) or "none"
    sess = getattr(conn, "dave_session", None)
    info["dave_session"] = type(sess).__name__ if sess is not None else "none"
    for name in ("can_encrypt", "ready", "status"):
        if sess is not None and hasattr(sess, name):
            try:
                v = getattr(sess, name)
                info[f"dave.{name}"] = v() if callable(v) else v
            except Exception:
                pass
    return info


# ---------------------------------------------------------------- command -----
async def run_vtest(message):
    author, guild = message.author, message.guild
    if not author.voice or not author.voice.channel:
        return await message.reply("Join a voice channel first, then type `vtest`.", mention_author=False)
    status = await message.reply("🔧 Voice test running (about 20 s)… please listen for a **beep**.",
                                 mention_author=False)
    loop = asyncio.get_running_loop()
    stun = await loop.run_in_executor(None, stun_test)

    vc = guild.voice_client
    if vc and vc.is_connected():
        if vc.channel != author.voice.channel:
            await vc.move_to(author.voice.channel)
        if vc.is_playing() or vc.is_paused():
            vc.stop()
    else:
        vc = await author.voice.channel.connect()
    await asyncio.sleep(1)

    stats = {k: 0 for k in ("pcm_frames", "pcm_silent_frames", "pcm_empty_reads", "pcm_bytes_last", "send_calls",
                            "send_err", "opus_ok", "opus_err", "opus_bytes_last", "udp_packets", "udp_bytes",
                            "udp_err")}
    stats["last_error"] = ""
    stats["udp_hooked"] = False
    instrument(vc, stats)
    src = discord.FFmpegPCMAudio("sine=frequency=440:sample_rate=48000:duration=12", before_options="-f lavfi",
                                 executable=FFMPEG)
    done = asyncio.Event()
    after_err = []

    def after(err):
        if err:
            after_err.append(repr(err))
        loop.call_soon_threadsafe(done.set)

    t0 = time.monotonic()
    vc.play(CountingSource(discord.PCMVolumeTransformer(src, volume=0.6), stats), after=after)
    try:
        await asyncio.wait_for(done.wait(), 20)
    except asyncio.TimeoutError:
        vc.stop()
    secs = time.monotonic() - t0
    info = voice_state_info(vc)

    # ---- verdict
    stun_ok = [r for _, r in stun["results"] if isinstance(r, tuple)]
    if stats["pcm_frames"] == 0:
        stage = "FFmpeg produced no audio frames"
    elif stats["opus_ok"] == 0 and stats["send_calls"] > 0:
        stage = "Opus encoding produced nothing"
    elif stats["udp_packets"] == 0:
        stage = "no packets reached the UDP socket (encryption / send path)"
    elif stats["udp_err"] > 0 and stats["udp_err"] >= stats["udp_packets"] * 0.5:
        stage = "the UDP socket refuses to send (host network)"
    elif not stun_ok:
        stage = "packets are sent, but this host gets NO UDP replies from the internet (outbound UDP blocked/filtered)"
    else:
        stage = ("packets leave the bot normally; if you heard nothing, they are lost between this host and "
                 "Discord (network path), or Discord cannot decrypt them (DAVE)")
    nat = ""
    if len(stun_ok) == 2:
        nat = "stable (same public port for both servers)" if stun_ok[0][1] == stun_ok[1][1] else \
              "SYMMETRIC (public port changes per destination)"
    lines = [
        "**🔧 Voice test report**",
        f"**UDP/STUN** local :{stun.get('local_port')} → " + " · ".join(
            f"{h}: {r[0]}:{r[1]}" if isinstance(r, tuple) else f"{h}: {r}" for h, r in stun["results"]),
        f"**NAT**: {nat or 'unknown'}",
        f"**IP discovery** (what Discord saw): {info.get('ip')}:{info.get('port')}  ·  local {info.get('udp_local')}"
        f"  ·  mode `{info.get('mode')}`",
        f"**PCM frames** {stats['pcm_frames']} (silent {stats['pcm_silent_frames']}, empty reads "
        f"{stats['pcm_empty_reads']}, {stats['pcm_bytes_last']} B each) in {secs:.1f}s",
        f"**Opus** encoded {stats['opus_ok']} (errors {stats['opus_err']}, last {stats['opus_bytes_last']} B)",
        f"**Send** calls {stats['send_calls']} (errors {stats['send_err']})  ·  **UDP** packets "
        f"{stats['udp_packets']}, {stats['udp_bytes'] // 1024} KB, errors {stats['udp_err']}  ·  hooked "
        f"{stats['udp_hooked']}",
        f"**DAVE** version {info.get('dave_protocol_version')} · session {info.get('dave_session')}"
        + "".join(f" · {k} {v}" for k, v in info.items() if k.startswith("dave.")),
        f"**Last error**: {stats['last_error'] or (after_err[0] if after_err else 'none')}",
        "",
        f"**➡️ Where it stops:** {stage}",
        "",
        "Did you hear a 12-second **beep**? Did the bot's avatar get a **green speaking ring**?",
    ]
    report = "\n".join(lines)
    print("[vtest]\n" + report)
    try:
        await status.edit(content=report[:1990])
    except discord.HTTPException:
        await message.channel.send(report[:1990])


async def on_message(message):
    if message.guild is None or message.author.bot or message.content.strip().lower() != "vtest":
        return
    m = message.author
    if not (m.id == message.guild.owner_id or m.guild_permissions.administrator):
        return
    try:
        await run_vtest(message)
    except Exception as exc:
        await message.channel.send(f"Voice test failed: `{type(exc).__name__}: {exc}`"[:1900])
        raise


def setup_voicetest(bot, ffmpeg_path):
    global _bot, FFMPEG
    if getattr(bot, "_chill_voicetest", False):
        return
    bot._chill_voicetest = True
    _bot, FFMPEG = bot, ffmpeg_path or "ffmpeg"
    bot.add_listener(on_message, "on_message")
    print("🔧 Voice test ready (owner/admin: type `vtest` while in a voice channel).")
