"""MediaMTX path management: per-source WebRTC paths, the codec probe + cached
transcode decision (WebRTC can't carry H.265 / H.264-with-B-frames), and the
ffmpeg re-encode command. The BFF keeps one MediaMTX path per camera-registry source so the
console can play each stream over WHEP. All tunables come from `config`."""

from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import time
import urllib.error
import urllib.request

from core.config import (
    CODEC_CACHE_PATH,
    FFMPEG,
    FFPROBE,
    MEDIAMTX_API,
    MTX_RTSP,
    PROBE_TIMEOUT_S,
    RTSP_OPEN_TIMEOUT_US,
    RUN_ON_DEMAND_START_TIMEOUT,
    SCALE_BITRATE,
    SCALE_HEIGHT,
    USE_HW_ENCODER,
)

log = logging.getLogger("mediamtx")

# Codec decisions are cached (probing RTSP is slow) and persisted so a BFF
# restart doesn't re-probe every source.
_codec_cache: dict = {}


def load_codec_cache() -> None:
    try:
        with open(CODEC_CACHE_PATH) as f:
            _codec_cache.update(json.load(f))
    except FileNotFoundError:
        pass  # first run — no cache yet
    except Exception as ex:
        log.warning("codec cache load failed: %r", ex)


def _save_codec_cache() -> None:
    try:
        with open(CODEC_CACHE_PATH, "w") as f:
            json.dump(_codec_cache, f)
    except Exception as ex:
        log.warning("codec cache save failed: %r", ex)


def _probe_codec(uri: str) -> dict:
    """ffprobe a source: WebRTC can't carry H.264-with-B-frames or H.265, so
    those need transcoding; everything else stays passthrough. Unreachable →
    passthrough (don't block; it just won't play until reachable)."""
    try:
        r = subprocess.run(
            [FFPROBE, "-v", "error", "-rtsp_transport", "tcp",
             # -timeout: RTSP socket I/O timeout (µs). Slow VPN links need a
             # generous value or the probe times out before the stream opens.
             "-timeout", str(RTSP_OPEN_TIMEOUT_US),
             "-select_streams", "v:0", "-show_entries", "stream=codec_name,has_b_frames",
             "-of", "default=nw=1", uri],
            capture_output=True, text=True, timeout=PROBE_TIMEOUT_S,
        )
        codec, bframes = "", 0
        for line in r.stdout.splitlines():
            if line.startswith("codec_name="):
                codec = line.split("=", 1)[1].strip()
            elif line.startswith("has_b_frames="):
                bframes = int(line.split("=", 1)[1].strip() or 0)
        transcode = codec in ("hevc", "h265") or (codec == "h264" and bframes > 0)
        return {"codec": codec, "bframes": bframes, "transcode": transcode, "probed": bool(codec)}
    except Exception:
        return {"codec": "", "bframes": 0, "transcode": False, "probed": False}


async def decide_transcode(uri: str) -> bool:
    """Cached transcode decision for a source URI."""
    c = _codec_cache.get(uri)
    if c and c.get("probed"):
        return bool(c.get("transcode"))
    info = await asyncio.to_thread(_probe_codec, uri)
    if info["probed"]:  # only cache successful probes
        _codec_cache[uri] = info
        _save_codec_cache()
    return bool(info["transcode"])


def path_name(source_id: str) -> str:
    """Deterministic MediaMTX path name for a source id (alphanumeric only)."""
    return "s" + (source_id or "").replace("-", "")


def _call(method: str, path: str, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        f"{MEDIAMTX_API}{path}", data=data, method=method,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=4) as r:  # noqa: S310 (trusted local URL)
        return r.status, r.read()


def _transcode_cmd(uri: str, name: str) -> str:
    """ffmpeg command that re-encodes <uri> without B-frames (WebRTC needs that)
    and republishes to the internal RTSP path. Optionally downscales to
    SCALE_HEIGHT (fps unchanged). Prefers the hardware encoder so the extra
    encode is cheap. Drops audio."""
    vf = f"-vf scale=-2:{SCALE_HEIGHT} " if SCALE_HEIGHT > 0 else ""
    if USE_HW_ENCODER:
        # VideoToolbox HW encoder; -bf 0 keeps it WebRTC-compatible (no B-frames).
        enc = f"-c:v h264_videotoolbox -realtime 1 -profile:v high -b:v {SCALE_BITRATE} -g 30 -bf 0"
    else:
        enc = "-c:v libx264 -bf 0 -preset ultrafast -tune zerolatency -g 30 -pix_fmt yuv420p"
    return (
        f"{FFMPEG} -nostdin -rtsp_transport tcp -timeout {RTSP_OPEN_TIMEOUT_US} -i {uri} "
        f"-an {vf}{enc} "
        f"-f rtsp -rtsp_transport tcp rtsp://{MTX_RTSP}/{name}"
    )


async def ensure_path(name: str, uri: str) -> None:
    """Create a MediaMTX path <name> for <uri> (on-demand). Passthrough for
    WebRTC-friendly sources; transcode (-bf 0) for H.264-with-B-frames / H.265.
    When SCALE_HEIGHT>0, transcode+downscale everything. Idempotent."""
    transcode = SCALE_HEIGHT > 0 or await decide_transcode(uri)
    if transcode:
        body = {
            "runOnDemand": _transcode_cmd(uri, name),
            # NOT restart-on-exit: a dead/unreachable upstream makes the ffmpeg
            # command exit, and restart=true would relaunch it in a tight loop
            # (hammering the dead source) until MediaMTX itself wedges. With
            # restart=false the command runs once per viewer demand; when the
            # viewer reconnects (page refresh) MediaMTX issues a fresh attempt.
            "runOnDemandRestart": False,
            "runOnDemandStartTimeout": RUN_ON_DEMAND_START_TIMEOUT,
            "runOnDemandCloseAfter": "10s",
        }
    else:
        body = {"source": uri, "sourceOnDemand": True}

    def work():
        try:
            _call("POST", f"/v3/config/paths/add/{name}", body)
        except urllib.error.HTTPError as e:
            if e.code in (400, 409):  # already exists — fine
                return
            raise
    await asyncio.to_thread(work)


async def remove_path(name: str) -> None:
    def work():
        try:
            _call("DELETE", f"/v3/config/paths/delete/{name}")
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return
            raise
    await asyncio.to_thread(work)


# ── Runtime liveness ─────────────────────────────────────────────────────────
# A source can fail two ways that both leave the path "configured": a hard RTSP
# disconnect (MediaMTX marks the path ready=False) or a soft freeze where the
# upstream holds the connection but stops sending frames (ready stays True but
# bytesReceived stops advancing). So live = ready AND bytesReceived moving since
# the previous sample. Verified on the live deployment: dead paths read ready=False /
# bytes=0 while live ones advance ~1.5–5 MB per 3 s.
#
# Sampled at most once per _LIVE_MIN_INTERVAL so the verdict is independent of how
# often — or how many browsers — hit /api/sources (each caller shares one sample).
_live_state: dict[str, dict] = {}  # name -> {"bytes": int, "live": bool}
_live_lock = asyncio.Lock()
_last_sample_ts = 0.0
_LIVE_MIN_INTERVAL = 2.0


async def liveness() -> dict[str, bool]:
    """Best-effort {path_name: is_live} from MediaMTX's runtime path list.
    Resampled at most every _LIVE_MIN_INTERVAL s (cached between). Fail-open:
    returns {} on any error so the caller shows every tile rather than blanking
    the wall when MediaMTX is briefly unreachable."""
    global _last_sample_ts
    async with _live_lock:
        now = time.monotonic()
        if _last_sample_ts and now - _last_sample_ts < _LIVE_MIN_INTERVAL:
            return {n: st["live"] for n, st in _live_state.items()}

        def work():
            _, body = _call("GET", "/v3/paths/list?itemsPerPage=1000")
            return json.loads(body).get("items", [])

        try:
            items = await asyncio.to_thread(work)
        except Exception:
            return {}
        result: dict[str, bool] = {}
        for it in items:
            name = it.get("name")
            if not name:
                continue
            ready = bool(it.get("ready"))
            b = int(it.get("bytesReceived") or 0)
            prev = _live_state.get(name)
            if not ready:
                live = False
            elif prev is None:
                live = True  # first sight & ready — assume live until we can measure a delta
            else:
                live = b > prev["bytes"]  # bytes advancing since the last sample
            _live_state[name] = {"bytes": b, "live": live}
            result[name] = live
        _last_sample_ts = now
        return result


async def existing_paths() -> dict[str, str]:
    """Configured MediaMTX paths as {name: source}, where `source` is the direct
    RTSP source URI for passthrough paths or "publisher" for transcode paths (whose
    upstream URI lives in runOnDemand). Lets the caller detect a path whose direct
    source URI drifted from the camera registry (e.g. a source moved to another host) and repoint it.
    Best-effort; empty on any failure."""
    def work():
        try:
            _, body = _call("GET", "/v3/config/paths/list?itemsPerPage=1000")
            return {it.get("name"): (it.get("source") or "") for it in json.loads(body).get("items", [])}
        except Exception:
            return {}
    return await asyncio.to_thread(work)
