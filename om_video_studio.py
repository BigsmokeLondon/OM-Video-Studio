#!/usr/bin/env python3
"""
O.M. Video Studio - point-and-click video, audio and image tools, powered by ffmpeg.

Pick a file (or a folder for batch), press a button, set a few options, run.
Standard library only (tkinter). Needs ffmpeg + ffprobe on PATH.

    python om_video_studio.py             # open the GUI
    python om_video_studio.py --selftest  # build + run every operation on a generated clip
    python om_video_studio.py --list      # list operations
"""
# =============================================================================
#  FILE MAP (read this first)
# =============================================================================
#  This single file is the whole application. Top to bottom it is laid out as:
#
#   1. Constants & paths ........ app name/version, file-type sets, where data lives
#   2. ffmpeg location/install .. find_tool, refresh_tools, download + install_ffmpeg
#   3. Error log ................ write_log -> om_video_studio_log.txt
#   4. Helpers .................. tsec, probe, vcodec, aargs, atempo, Ctx, job
#   5. Operation registry ....... OPS list + O()/register()/@op decorator
#   6. Operations (the features). one function per button, grouped by category:
#         Video, Format & Quality, Audio, Images & Frames, Analysis, Streaming,
#         Video (extra), Combine, Text & Subtitles, Effects & Colour
#   7. Engine ................... default_opts, execute, run_job, convert_opts
#   8. Preview / queue engine ... format_commands, preview_frame, run_queue ...
#   9. Settings & startup sound . load_settings / save_settings
#  10. Languages ................ LANGS/TR (from om_translations.py), tr(), set_lang()
#  11. Completion pings ......... generated WAV tones + play_ping()
#  12. GUI ...................... gui(): the whole tkinter window, built in one function
#  13. Self-test & CLI .......... selftest(), `--selftest`, `--list`, default = GUI
#
#  HOW A BUTTON WORKS (the key idea):
#    Each feature is a *builder function* decorated with @op(...). The builder
#    does NOT run ffmpeg. It receives the user's options `o` and a per-file
#    context `c` (Ctx) and returns a list of "jobs" (dicts holding the ffmpeg
#    argument list, the output path and the expected duration). The engine
#    (execute -> run_job) then runs those jobs, streams progress, and handles
#    cancel / GPU fallback / logging. Because builders are pure "args in, args
#    out", the same code feeds the GUI, the "copy ffmpeg command" button, the
#    queue, the live preview and the headless self-test.
#
#  This file is standard-library only (tkinter + a few optional extras that the
#  GUI imports lazily: sv_ttk, tkinterdnd2, pywinstyles, certifi).
#  Comments in this file are explanatory only - they do not change behaviour.
import hashlib
import json
import math
import os
import queue
import re
import random
import shutil
import atexit
import subprocess
import sys
import tempfile
import threading
import time
import types
from pathlib import Path

# --- 1. CONSTANTS & PATHS --------------------------------------------------
#  APP / VERSION: shown in the title bar. CI reads the `VERSION = "x.y.z"` line
#  with a regex (see .github/workflows/release.yml) and publishes release
#  v<VERSION>, so bumping this line is how a new release is cut.
#  *_EXT sets: decide which files the "kind" checker accepts for each operation
#  and which extensions the file pickers show.
APP = "O.M. Video Studio"
VERSION = "1.24.1"
GITHUB_REPO = "BigsmokeLondon/OM-Video-Studio"  # releases are checked here for updates
# Contact form in the About window: messages are delivered by Formspree (its own form, separate from the Punjab & Kashmir Explorer).
# Put the form's address here, e.g. "https://formspree.io/f/xxxxxxxx". While it is empty, Send explains that and Copy message still works.
CONTACT_URL = "https://formspree.io/f/xeagkqkp"
# Optional donation page (shown as a quiet "Support" button in the About window). Put the full address here, e.g. "https://paypal.me/yourname".
# While it is empty, no donation button is shown.
DONATE_URL = ""  # parked: set to "https://paypal.me/Industries101" to show the Support button
VIDEO_EXT = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".flv", ".wmv", ".m4v", ".ts", ".mpg", ".mpeg", ".3gp"}
AUDIO_EXT = {".mp3", ".wav", ".flac", ".aac", ".m4a", ".ogg", ".opus", ".wma"}
SUB_EXT = {".srt", ".ass", ".vtt"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".gif"}
# STATE is process-wide mutable switches. "gpu" is toggled by the GPU checkbox
#  and read by vcodec(); execute() flips it back to False if the GPU encoder fails.
#  "gpu_enc" is which hardware encoder detect_gpu() found (a key of GPU_ENCODERS).
STATE = {"gpu": False, "gpu_enc": "nvenc"}
# On Windows, stops a black console window flashing for every ffmpeg/ffprobe call.
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# Path logic - two modes:
#    * running from source  : APP_DIR = folder of this .py, DATA_DIR = same folder
#    * frozen (PyInstaller) : APP_DIR = folder of the .exe, RES_DIR = the temp
#      _MEIPASS bundle (read-only Resource/ + app.ico), DATA_DIR = %LOCALAPPDATA%
FROZEN = bool(getattr(sys, "frozen", False))  # True when running as the installed .exe
IS_WIN = os.name == "nt"
IS_MAC = sys.platform == "darwin"  # macOS support is experimental (see docs/PROJECT_OVERVIEW.md)
APP_DIR = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent
RES_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))  # bundled read-only files (Resource/, app.ico)
# Installed copies live in Program Files (read-only), so logs and the downloaded ffmpeg go in the user's data folder.
if FROZEN and IS_MAC:  # inside a .app bundle the folder is read-only/signed, so user data goes in Application Support
    DATA_DIR = Path.home() / "Library" / "Application Support" / "O.M. Video Studio"
elif FROZEN and not IS_WIN:
    DATA_DIR = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "O.M. Video Studio"
else:
    DATA_DIR = (Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "O.M. Video Studio") if FROZEN else APP_DIR
# FFMPEG_HOME: where install_ffmpeg() unpacks a downloaded ffmpeg. SETTINGS_PATH: per-user JSON (theme, language, favourites, last values...).
FFMPEG_HOME = DATA_DIR / "ffmpeg"
SETTINGS_PATH = Path.home() / ".om_video_studio.json"


# One-off upgrade helper for the old product name (FFmpeg Studio 1.0.x). Runs once at import, never raises.
def _migrate_old_data():
    """Versions 1.0.x were called 'O.M. FFmpeg Studio': carry their data folder (incl. the downloaded ffmpeg) and settings across."""
    try:
        old_dir = DATA_DIR.parent / "O.M. FFmpeg Studio"
        if FROZEN and old_dir.is_dir() and not DATA_DIR.exists():
            try:
                old_dir.rename(DATA_DIR)
            except OSError:
                shutil.copytree(old_dir, DATA_DIR)
            old_log = DATA_DIR / "ffmpeg_studio_log.txt"
            if old_log.exists() and not (DATA_DIR / "om_video_studio_log.txt").exists():
                old_log.rename(DATA_DIR / "om_video_studio_log.txt")
        old_settings = Path.home() / ".ffmpeg_studio.json"
        if old_settings.exists() and not SETTINGS_PATH.exists():
            shutil.copy2(old_settings, SETTINGS_PATH)
    except Exception:  # noqa: BLE001  (migration is best-effort)
        pass


_migrate_old_data()


# --- 2. LOCATING / INSTALLING FFMPEG ---------------------------------------------
def find_tool(name):
    """ffmpeg/ffprobe/ffplay: the user's own install on PATH first, then the copy this app downloaded."""
    exe = name + (".exe" if os.name == "nt" else "")
    # Apps started from Finder do not inherit the shell PATH, so also look where Homebrew / MacPorts put ffmpeg.
    extra = "" if IS_WIN else os.pathsep.join(["/opt/homebrew/bin", "/usr/local/bin", "/opt/local/bin", "/usr/bin"])
    return shutil.which(name) or (shutil.which(name, path=extra) if extra else None) or next((str(d / exe) for d in (FFMPEG_HOME / "bin", FFMPEG_HOME) if (d / exe).exists()), None)


# FFMPEG / FFPROBE hold the executable paths used by every subprocess call. They are module globals so refresh_tools() can re-point them after an install.
FFMPEG = find_tool("ffmpeg") or "ffmpeg"
FFPROBE = find_tool("ffprobe") or "ffprobe"


# Re-run the lookup (called after install_ffmpeg succeeds).
def refresh_tools():
    global FFMPEG, FFPROBE
    FFMPEG = find_tool("ffmpeg") or "ffmpeg"
    FFPROBE = find_tool("ffprobe") or "ffprobe"
    return bool(find_tool("ffmpeg") and find_tool("ffprobe"))


# Download sources for the in-app installer, tried in order. The first is a full GPL build (includes libvidstab for Stabilise).
FFMPEG_URLS = [  # first: full GPL build (has libvidstab etc.); fallback: gyan.dev essentials (no stabilise filter)
    "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip",
    "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip",
]


# urlopen with retries and a certifi-backed SSL context, so downloads work on machines with missing/old Windows root certificates.
def urlopen_robust(req, timeout=30):
    """urlopen that survives PCs whose Windows root-certificate store is incomplete (common on fresh installs):
    try the system certificates first, then the bundled certifi list."""
    import ssl
    import urllib.error
    import urllib.request
    ctxs = [ssl.create_default_context()]
    try:
        import certifi
        ctxs.append(ssl.create_default_context(cafile=certifi.where()))
    except Exception:  # noqa: BLE001
        pass
    last = None
    for ctx in ctxs:
        try:
            return urllib.request.urlopen(req, timeout=timeout, context=ctx)
        except (ssl.SSLError, urllib.error.URLError) as e:
            if isinstance(e, ssl.SSLError) or "CERTIFICATE_VERIFY_FAILED" in str(e):
                last = e
                write_log(f"TLS certificate check failed with one trust store ({type(e).__name__}); trying the next")
                continue
            raise
    raise last


# Streams a URL to disk, calling report(text) with percentages so the GUI can show progress.
def download_file(url, dest, report):
    """Download url to dest with progress. Falls back to Windows' own curl.exe (which can fetch missing root certificates)."""
    import urllib.request
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "OM-Video-Studio"})
        with urlopen_robust(req, timeout=30) as r, open(dest, "wb") as out:
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            while True:
                chunk = r.read(256 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                report(0.9 * done / total if total else 0.0, f"Downloading ffmpeg… {done // 1048576} MB" + (f" of {total // 1048576} MB" if total else ""))
        return
    except Exception as e:  # noqa: BLE001
        write_log(f"Python download failed ({type(e).__name__}: {e}); trying curl.exe")
    curl = shutil.which("curl.exe") or shutil.which("curl")
    if not curl:
        raise RuntimeError("download failed and curl.exe is not available")
    report(0.0, "Downloading ffmpeg with Windows curl… (no progress shown, please wait)")
    r = subprocess.run([curl, "-L", "--fail", "--silent", "--show-error", "-o", str(dest), url], capture_output=True, text=True,
                       creationflags=NO_WINDOW, timeout=1800)
    if r.returncode != 0:
        raise RuntimeError("curl: " + (r.stderr or "").strip()[-200:])


# Download the zip, unpack into FFMPEG_HOME, locate bin/ffmpeg.exe, refresh_tools(). Returns (ok, message). Called from the GUI's offer_ffmpeg_install().
def install_ffmpeg(report):
    """Download ffmpeg into DATA_DIR/ffmpeg (no admin needed). report(fraction, text). Returns (ok, message)."""
    import zipfile
    if os.name != "nt":
        return False, "Automatic install is Windows-only. Install ffmpeg with your package manager (e.g. brew install ffmpeg or apt install ffmpeg)."
    last = ""
    for url in FFMPEG_URLS:
        zpath = Path(tempfile.gettempdir()) / "om_ffmpeg_download.zip"
        try:
            report(0.0, "Connecting…")
            download_file(url, zpath, report)
            report(0.92, "Unpacking…")
            dest = FFMPEG_HOME / "bin"
            dest.mkdir(parents=True, exist_ok=True)
            got = set()
            with zipfile.ZipFile(zpath) as z:
                for m in z.namelist():
                    low = m.lower().replace("\\", "/")
                    base = low.rsplit("/", 1)[-1]
                    if "/bin/" in low and base in ("ffmpeg.exe", "ffprobe.exe", "ffplay.exe"):
                        with z.open(m) as src, open(dest / base, "wb") as dst:
                            shutil.copyfileobj(src, dst)
                        got.add(base)
                    elif base in ("license", "license.txt", "readme.txt") and low.count("/") <= 1:
                        with z.open(m) as src, open(FFMPEG_HOME / ("ffmpeg-" + base), "wb") as dst:
                            shutil.copyfileobj(src, dst)
            if not {"ffmpeg.exe", "ffprobe.exe"} <= got:
                last = "The download did not contain ffmpeg.exe / ffprobe.exe."
                continue
            report(0.97, "Checking…")
            if not refresh_tools():
                last = "ffmpeg was unpacked but would not start."
                continue
            t = subprocess.run([FFMPEG, "-version"], capture_output=True, text=True, creationflags=NO_WINDOW, timeout=30)
            if t.returncode != 0:
                last = "ffmpeg was unpacked but would not start."
                continue
            report(1.0, "Done")
            write_log(f"ffmpeg installed to {dest} from {url}")
            return True, "ffmpeg installed."
        except Exception as e:  # noqa: BLE001
            last = f"{type(e).__name__}: {e}"
            write_log(f"ffmpeg download failed from {url}: {last}")
        finally:
            try:
                zpath.unlink()
            except OSError:
                pass
    return False, "Could not download ffmpeg (" + last + "). Check your internet connection, or install it yourself with:  winget install Gyan.FFmpeg"


# --- 3. PROBLEM LOG ---------------------------------------------------------------
def _log_path():
    """Problem log lives next to the program; falls back to the home folder if that is read-only."""
    for d in (DATA_DIR, Path.home()):
        try:
            d.mkdir(parents=True, exist_ok=True)
            f = d / "om_video_studio_log.txt"
            with open(f, "a", encoding="utf-8"):
                pass
            return f
        except OSError:
            continue
    return None


LOG_FILE = _log_path()


# Used for failed ffmpeg runs (full command + output) and uncaught exceptions; ask users to send this file when reporting a bug.
def write_log(text):
    """Append a timestamped entry to om_video_studio_log.txt (trimmed to ~1 MB). Never raises."""
    if not LOG_FILE:
        return
    try:
        import datetime
        if LOG_FILE.exists() and LOG_FILE.stat().st_size > 1_000_000:
            LOG_FILE.write_text(LOG_FILE.read_text(encoding="utf-8", errors="replace")[-400_000:], encoding="utf-8")
        with open(LOG_FILE, "a", encoding="utf-8") as fh:
            fh.write(f"[{datetime.datetime.now():%Y-%m-%d %H:%M:%S}] {text}\n")
    except Exception:  # noqa: BLE001
        pass


# Route any uncaught Python exception into the log before the default handler prints it.
def _excepthook(et, ev, tb):
    import traceback
    write_log("UNCAUGHT ERROR\n" + "".join(traceback.format_exception(et, ev, tb)))
    sys.__excepthook__(et, ev, tb)


sys.excepthook = _excepthook


# --------------------------------------------------------------------------- helpers
# --- 4. HELPERS -------------------------------------------------------------
#  tsec: lenient time parser used by every time box. Accepts plain seconds
#  ("90"), h:m:s ("1:02:03.5") and the app's slider format min:sec:millis
#  ("001:22:400").
def tsec(s):
    """'1:02:03.5' / '90' / '001:22:400' (min:sec:ms) / '' -> seconds."""
    s = str(s).strip()
    if not s:
        return 0.0
    parts = s.split(":")
    if len(parts) == 3 and len(parts[2]) == 3 and parts[2].isdigit() and "." not in s:
        return int(float(parts[0])) * 60 + float(parts[1]) + int(parts[2]) / 1000.0  # minutes:seconds:milliseconds, e.g. 001:22:400
    t = 0.0
    for p in s.split(":"):
        t = t * 60 + float(p)
    return t


# Run ffprobe once and return a flat dict: duration, first real video stream (ignores cover art), first audio stream, width/height/fps, size, bitrate, plus the raw JSON. Failures yield an 'empty' dict rather than raising.
def probe(path):
    try:
        r = subprocess.run([FFPROBE, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
        j = json.loads(r.stdout or "{}")
    except Exception:
        j = {}
    streams = j.get("streams", [])
    fmt = j.get("format", {})
    v = next((s for s in streams if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    try:
        dur = float(fmt.get("duration") or (v or {}).get("duration") or 0)
    except ValueError:
        dur = 0.0
    fps = 0.0
    if v and v.get("r_frame_rate", "0/1") not in ("0/0",):
        try:
            n, d = v["r_frame_rate"].split("/")
            fps = float(n) / float(d)
        except Exception:
            pass
    return dict(raw=j, dur=dur, v=v, a=a, has_v=v is not None, has_a=a is not None,
                w=int((v or {}).get("width", 0)), h=int((v or {}).get("height", 0)), fps=fps,
                size=int(fmt.get("size", 0) or 0), bitrate=int(fmt.get("bit_rate", 0) or 0))


# One-line description of a file for the info strip under the Input box.
def summary(info, path):
    parts = [Path(path).name]
    if info["dur"]:
        m, s = divmod(info["dur"], 60)
        parts.append(f"{int(m)}:{s:04.1f}")
    if info["has_v"]:
        parts.append(f'{info["w"]}x{info["h"]} {info["v"].get("codec_name", "?")} {info["fps"]:.2f}fps')
    if info["has_a"]:
        parts.append(f'audio {info["a"].get("codec_name", "?")} {info["a"].get("sample_rate", "")}Hz')
    if info["size"]:
        parts.append(f'{info["size"] / 1e6:.1f} MB')
    return "  |  ".join(parts)


# Hardware H.264 encoders, in the order detect_gpu() tries them. tag = text that shows up in ffmpeg's error output for that encoder (used to decide a failure was the GPU's fault). args(crf) = quality-based settings matching the CPU CRF as closely as each encoder allows.
GPU_ENCODERS = {
    "nvenc": dict(label="NVIDIA NVENC", codec="h264_nvenc", tag=("nvenc", "nvcuda", "cuda"),
                  args=lambda crf: ["-preset", "p5", "-rc", "vbr", "-cq", str(crf), "-b:v", "0", "-pix_fmt", "yuv420p"]),
    "amf": dict(label="AMD AMF", codec="h264_amf", tag=("amf",),
                args=lambda crf: ["-quality", "balanced", "-rc", "cqp", "-qp_i", str(crf), "-qp_p", str(crf), "-qp_b", str(crf), "-pix_fmt", "yuv420p"]),
    "qsv": dict(label="Intel Quick Sync", codec="h264_qsv", tag=("qsv", "mfx", "libvpl"),
                args=lambda crf: ["-preset", "medium", "-global_quality", str(crf)]),
    "videotoolbox": dict(label="Apple VideoToolbox", codec="h264_videotoolbox", tag=("videotoolbox",),
                         args=lambda crf: ["-q:v", str(max(1, min(100, round(100 - crf * 2.2)))), "-pix_fmt", "yuv420p"]),
}


# H.264 encoder arguments. CPU path = libx264 veryfast + CRF; GPU path = whichever hardware encoder was detected (NVIDIA, AMD, Intel or Apple). yuv420p keeps output playable everywhere.
def vcodec(crf=20):
    if STATE["gpu"]:
        enc = GPU_ENCODERS[STATE["gpu_enc"]]
        return ["-c:v", enc["codec"]] + enc["args"](crf)
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf), "-pix_fmt", "yuv420p"]


# Audio encoder presets. aargs(ext) picks one by output extension (default AAC 192k).
AAC = ["-c:a", "aac", "-b:a", "192k"]
_AMAP = {".mp3": ["-c:a", "libmp3lame", "-q:a", "2"], ".wav": ["-c:a", "pcm_s16le"], ".flac": ["-c:a", "flac"],
         ".m4a": AAC, ".aac": AAC, ".ogg": ["-c:a", "libvorbis", "-q:a", "5"], ".opus": ["-c:a", "libopus", "-b:a", "128k"],
         ".webm": ["-c:a", "libopus", "-b:a", "128k"]}


def aargs(ext):
    return _AMAP.get(ext, AAC)


# ffmpeg's atempo only accepts 0.5-2.0 per stage, so bigger/smaller factors are expressed as a chain (e.g. 4x = atempo=2,atempo=2).
def atempo(f):
    parts = []
    while f > 2.0:
        parts.append(2.0)
        f /= 2.0
    while f < 0.5:
        parts.append(0.5)
        f /= 0.5
    parts.append(f)
    return ",".join(f"atempo={p:.5f}" for p in parts)


# Ctx = everything a builder needs to know about ONE input file: its path,
#  stem, extension, output folder, a scratch folder (tmp), and probe results.
#  Ctx.out(suffix) invents a non-clashing output name next to the source
#  (name_suffix.ext, then name_suffix_2.ext ...) so nothing is ever overwritten.
class Ctx:
    def __init__(self, src, outdir, tmp):
        p = Path(src)
        self.src = str(p)
        self.stem = p.stem
        self.ext = p.suffix.lower() or ".mp4"
        self.outdir = Path(outdir) if outdir else p.parent
        self.tmp = tmp
        self.info = probe(src)
        self.dur = self.info["dur"]
        self.has_v = self.info["has_v"]
        self.has_a = self.info["has_a"]
        self.w = self.info["w"]
        self.h = self.info["h"]

    def out(self, suffix, ext=None, folder=False):
        ext = "" if folder else (ext or self.ext)
        p = self.outdir / (self.stem + suffix + ext)
        n = 1
        while p.exists():
            n += 1
            p = self.outdir / f"{self.stem}{suffix}_{n}{ext}"
        return str(p)

    def aout_ext(self):
        return self.ext if self.ext in _AMAP else ".m4a"


# job(): the unit of work a builder returns. Keys: args (ffmpeg arguments, without
#  the leading ffmpeg and -i handling), out (expected output path), dur (seconds,
#  used for the progress bar). Extra keywords are kept - e.g. func=<callable>
#  for pure-Python jobs (the full-report writer) and tmpout for multi-step jobs.
def job(args, out=None, dur=0.0, **kw):
    d = dict(args=args, out=out, dur=dur)
    d.update(kw)
    return d


# --------------------------------------------------------------------------- registry
# OPS is the master list of operations. Everything else (the button grids, the
#  option dialogs, the queue, the self-test, the translation checks) is driven by
#  iterating this list - to add a feature you only add one @op function.
#  Each entry: cat (category tab), id (stable key, also used by the queue and
#  favourites), label (button text), fn (the builder), opts (option widgets),
#  kind (what input it accepts), tip (hint text), folder_one (see below).
OPS = []


# O(...) describes one option widget. type is one of:
#    text / int / float / bool / choice / file / files
#  `choices` is for 'choice'; `ftype` filters file pickers (audio, image, sub,
#  lut, video, any).
def O(key, label, type="text", default="", choices=None, ftype="any"):
    return dict(key=key, label=label, type=type, default=default, choices=choices or [], ftype=ftype)


# Append an operation to OPS. kind: video | audio | image | sub | any (used by kind_ok to skip incompatible files in a batch). folder_one: operations that take a whole folder as ONE job (e.g. slideshow, join) instead of one job per file.
def register(cat, id, label, fn, opts=(), kind="video", tip="", folder_one=False):
    OPS.append(dict(cat=cat, id=id, label=label, fn=fn, opts=list(opts), kind=kind, tip=tip, folder_one=folder_one))


# Decorator form of register(): @op(category, id, label, [options], kind=...).
def op(cat, id, label, opts=(), kind="video", tip="", folder_one=False):
    def deco(fn):
        register(cat, id, label, fn, opts, kind, tip, folder_one)
        return fn
    return deco


# --- 6. OPERATIONS ----------------------------------------------------------
#  Every function below follows the same contract:
#      def b_xxx(o, c):   # o = dict of option values (already type-converted)
#          ...            # c = Ctx for the current file
#          return [job(args, out, dur)]
#  Output names come from c.out(...) so originals are never touched.
#  ======================= CATEGORY: VIDEO =======================
# =========================================================================== VIDEO
# Trim: -ss + -t. 'Re-encode' gives an exact cut, 'Copy' is instant but snaps to keyframes. Has live start/end frame preview sliders.
# "More sections" lets you keep several ranges of the same video ("10-20; 1:00-1:30"); they are cut out and joined in order.
def parse_ranges(text, dur):
    """'10-20; 1:00-1:30; 2:00-' -> [(10.0, 20.0), (60.0, 90.0), (120.0, dur)]. Raises ValueError on bad input."""
    out = []
    for part in str(text or "").replace("\n", ";").split(";"):
        part = part.strip()
        if not part:
            continue
        if "-" not in part:
            raise ValueError(f"Section '{part}' needs a start and an end, like 10-20.")
        a, b = part.split("-", 1)
        s0 = tsec(a)
        e0 = tsec(b) if b.strip() else dur
        if e0 <= s0:
            raise ValueError(f"Section '{part}' ends before it starts.")
        out.append((s0, e0))
    return out


def merge_ranges(rngs):
    """Sort sections by start time and merge any that overlap or touch, so one clip is never repeated."""
    out = []
    for a, b in sorted(rngs):
        if out and a <= out[-1][1] + 1e-6:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def multi_filter(rngs, has_a, small=False):
    """filter_complex that cuts every (start, end) out of input 0 and joins them in order. small=True scales to 360p (quick preview)."""
    n = len(rngs)
    fc = []
    for i, (a, b) in enumerate(rngs):
        fc.append(f"[0:v]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS[v{i}]")
        if has_a:
            fc.append(f"[0:a]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS[a{i}]")
    if has_a:
        fc.append("".join(f"[v{i}][a{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=1[v][a]")
        maps, au = ["-map", "[v]", "-map", "[a]"], AAC
    else:
        fc.append("".join(f"[v{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=0[v]")
        maps, au = ["-map", "[v]"], []
    if small:
        fc.append("[v]scale=-2:360[vs]")
        maps[1] = "[vs]"
    return ";".join(fc), maps, au


@op("Video", "trim", "Trim / cut by time",
    [O("start", "Start (hh:mm:ss or seconds)", default="0"), O("end", "End (blank = to the end)", default=""),
     O("more", "More sections to keep (start-end; start-end)", default=""),
     O("mode", "Mode", "choice", "Re-encode (exact cut)", ["Re-encode (exact cut)", "Copy (instant, cuts on keyframes)"])],
    tip="Cut out one section of the video, or keep several: put the first in Start/End and add more as 1:00-1:30; 2:00-2:20. Sections are joined in order.")
def b_trim(o, c):
    s = tsec(o["start"])
    e = tsec(o["end"]) if o["end"] else c.dur
    more = parse_ranges(o.get("more", ""), c.dur)
    rngs = merge_ranges([(s, max(e, s + 0.1))] + more) if more else [(s, e)]
    if len(rngs) == 1:
        s, e = rngs[0]
        d = max(0.1, e - s)
        if o["mode"].startswith("Copy"):
            return [job(["-ss", f"{s}", "-i", c.src, "-t", f"{d}", "-c", "copy", "-avoid_negative_ts", "make_zero"], c.out("_trim"), d)]
        return [job(["-ss", f"{s}", "-i", c.src, "-t", f"{d}"] + vcodec() + AAC, c.out("_trim", ".mp4"), d)]
    total = sum(b - a for a, b in rngs)
    fc, maps, au = multi_filter(rngs, c.has_a)
    return [job(["-i", c.src, "-filter_complex", fc] + maps + vcodec() + au, c.out("_trim", ".mp4"), total)]


# Join: concat filter over the selected file plus the extra clips; every clip is scaled/padded to the first clip's size, 30 fps, stereo 48 kHz, then re-encoded.
@op("Video", "join", "Join clips into one",
    [O("files", "Clips to append after the selected file", "files")],
    tip="Easiest: leave the Input box empty and add ALL your clips below, in order (Add… or Add folder…). Or select a first clip and the list is appended after it. Clips are scaled to the first one's size.", folder_one=True)
def b_join(o, c):
    files = [c.src] + list(o["files"])
    n = len(files)
    if n < 2:
        raise ValueError("Add at least one more clip to join.")
    W, H = (c.w or 1920), (c.h or 1080)
    W -= W % 2
    H -= H % 2
    args, fc, total = [], [], c.dur
    for i, f in enumerate(files):
        args += ["-i", f]
        if i:
            total += probe(f)["dur"]
        fc.append(f"[{i}:v]scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30,format=yuv420p[v{i}]")
        fc.append(f"[{i}:a]aresample=48000,aformat=channel_layouts=stereo[a{i}]")
    fc.append("".join(f"[v{i}][a{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=1[v][a]")
    args += ["-filter_complex", ";".join(fc), "-map", "[v]", "-map", "[a]"] + vcodec() + AAC
    return [job(args, c.out("_joined", ".mp4"), total)]


# Split: builds one job per segment (-ss/-t), either re-encoded (exact) or stream-copied (fast); files are named name_part_01, _02 ...
@op("Video", "split", "Split into segments",
    [O("seconds", "Segment length (seconds)", "float", 59), O("mode", "Mode", "choice", "Re-encode (exact)", ["Re-encode (exact)", "Copy (fast)"])],
    tip="Cut a long video into equal parts, e.g. 59 s for Shorts/Reels.")
def b_split(o, c):
    seg = float(o["seconds"])
    n = max(1, math.ceil(c.dur / seg - 1e-6))
    jobs = []
    for i in range(n):
        d = min(seg, c.dur - i * seg)
        if o["mode"].startswith("Copy"):
            a = ["-ss", f"{i * seg}", "-i", c.src, "-t", f"{d}", "-c", "copy", "-avoid_negative_ts", "make_zero"]
            jobs.append(job(a, c.out(f"_part_{i + 1:02d}"), d))
        else:
            a = ["-ss", f"{i * seg}", "-i", c.src, "-t", f"{d}"] + vcodec() + AAC
            jobs.append(job(a, c.out(f"_part_{i + 1:02d}", ".mp4"), d))
    return jobs


# Speed: setpts for video + chained atempo for audio (see atempo()).
@op("Video", "speed", "Change speed (slow-mo / time-lapse)",
    [O("factor", "Speed factor (0.5 = half speed, 4 = 4x faster)", "float", 2.0)])
def b_speed(o, c):
    f = float(o["factor"])
    a = ["-i", c.src, "-vf", f"setpts=PTS/{f}"]
    if c.has_a:
        a += ["-af", atempo(f)]
    return [job(a + vcodec() + AAC, c.out(f"_x{f:g}", ".mp4"), c.dur / f)]


# Reverse: reverse/areverse filters. Needs the whole clip in RAM, hence the tip.
@op("Video", "reverse", "Reverse playback", tip="Loads the whole clip in memory - use on short clips.")
def b_reverse(o, c):
    a = ["-i", c.src, "-vf", "reverse"]
    if c.has_a:
        a += ["-af", "areverse"]
    return [job(a + vcodec() + AAC, c.out("_reversed", ".mp4"), c.dur)]


# Resize presets: label -> target height. RES_CUSTOM is the menu entry that switches to the width/height boxes (-2 = keep aspect, even number).
RES = {"144p": 144, "240p": 240, "320p": 320, "360p": 360, "480p": 480, "540p": 540, "720p (HD)": 720, "1080p (Full HD)": 1080,
       "1440p (2K)": 1440, "2160p (4K)": 2160, "4320p (8K)": 4320}
RES_CUSTOM = "Custom (use the width / height boxes)"


# Resize: presets name the SHORT side (so vertical videos work too); 'never enlarge' leaves smaller sources at their size; Custom uses the width/height boxes (-2 = auto, keeps aspect).
@op("Video", "resize", "Resize",
    [O("preset", "Size", "choice", "720p (HD)", list(RES) + [RES_CUSTOM]),
     O("noup", "Never enlarge (keep the original if it is already smaller)", "bool", True),
     O("width", "Custom width (-2 = auto)", default="1280"), O("height", "Custom height (-2 = auto)", default="-2")],
    tip="Pick a size from the list (from 144p up to 8K). The number is the short side, so it also works for vertical videos. "
        "For an exact size choose Custom and use the boxes.")
def b_resize(o, c):
    if o["preset"] == RES_CUSTOM:
        return [job(["-i", c.src, "-vf", f"scale={o['width']}:{o['height']}"] + vcodec() + AAC, c.out(f"_{o['width']}w", ".mp4"), c.dur)]
    n = RES[o["preset"]]
    tag = "_" + o["preset"].split(" ")[0]
    short = min(c.w, c.h) if c.w and c.h else 0
    if o["noup"] and short and n >= short:
        vf, tag = "scale=trunc(iw/2)*2:trunc(ih/2)*2", "_orig"
    elif c.h > c.w > 0:
        vf = f"scale={n}:-2"
    else:
        vf = f"scale=-2:{n}"
    return [job(["-i", c.src, "-vf", vf] + vcodec() + AAC, c.out(tag, ".mp4"), c.dur)]


# Builds the crop=w:h:x:y filter from the option dict - shared by the Crop op and the live preview so both agree.
def crop_filter(o):
    e = lambda v: v.replace(",", "\\,")  # noqa: E731  commas separate filters, so escape them in expressions
    return f"crop={e(o['w'])}:{e(o['h'])}:{e(o['x'])}:{e(o['y'])}"


# Crop: has the crop-result live preview with draggable x/y/width/height sliders.
@op("Video", "crop", "Crop",
    [O("w", "Width", default="min(iw,ih)"), O("h", "Height", default="min(iw,ih)"),
     O("x", "X offset", default="(iw-ow)/2"), O("y", "Y offset", default="(ih-oh)/2")],
    tip="Drag the box on the picture to place it (drag a square to resize, wheel to grow or shrink), or type numbers. Defaults crop a centred square. Expressions like iw/2 work.")
def b_crop(o, c):
    return [job(["-i", c.src, "-vf", crop_filter(o)] + vcodec() + AAC, c.out("_crop", ".mp4"), c.dur)]


# Rotate: transpose=1 / transpose=2 for 90 degrees either way, hflip+vflip for 180.
@op("Video", "rotate", "Rotate",
    [O("how", "Rotation", "choice", "90 clockwise", ["90 clockwise", "90 counter-clockwise", "180"])])
def b_rotate(o, c):
    vf = {"90 clockwise": "transpose=1", "90 counter-clockwise": "transpose=2", "180": "hflip,vflip"}[o["how"]]
    return [job(["-i", c.src, "-vf", vf] + vcodec() + AAC, c.out("_rot", ".mp4"), c.dur)]


# Flip/mirror: hflip / vflip.
@op("Video", "flip", "Flip / mirror",
    [O("how", "Direction", "choice", "Horizontal (mirror)", ["Horizontal (mirror)", "Vertical", "Both"])])
def b_flip(o, c):
    vf = {"Horizontal (mirror)": "hflip", "Vertical": "vflip", "Both": "hflip,vflip"}[o["how"]]
    return [job(["-i", c.src, "-vf", vf] + vcodec() + AAC, c.out("_flip", ".mp4"), c.dur)]


# Aspect ratio for TikTok/Reels/Shorts etc: choose blurred background, solid colour bars, or crop-to-fill (all via one filter_complex).
@op("Video", "aspect", "Change aspect ratio (TikTok / Reels / Shorts)",
    [O("target", "Target", "choice", "9:16 vertical (1080x1920)", ["9:16 vertical (1080x1920)", "1:1 square (1080x1080)", "4:5 portrait (1080x1350)", "16:9 landscape (1920x1080)"]),
     O("fill", "Fill the bars with", "choice", "Blurred background", ["Blurred background", "Solid colour", "Crop to fill"]),
     O("color", "Colour (for solid)", default="black")],
    tip="Fits the video inside the new frame without stretching.")
def b_aspect(o, c):
    W, H = map(int, re.search(r"\((\d+)x(\d+)\)", o["target"]).groups())
    f = o["fill"]
    if f.startswith("Blurred"):
        fc = (f"[0:v]split[a][b];[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=25:5[bg];"
              f"[b]scale={W}:{H}:force_original_aspect_ratio=decrease[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1[v]")
    elif f.startswith("Solid"):
        fc = f"[0:v]scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:{o['color']},setsar=1[v]"
    else:
        fc = f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1[v]"
    tag = o["target"].split(" ")[0].replace(":", "x")
    return [job(["-i", c.src, "-filter_complex", fc, "-map", "[v]", "-map", "0:a?"] + vcodec() + AAC, c.out(f"_{tag}", ".mp4"), c.dur)]


# Loop: -stream_loop repeats the input N-1 extra times; the result is re-encoded to MP4.
@op("Video", "loop", "Loop the clip", [O("times", "Play it this many times in total", "int", 3)])
def b_loop(o, c):
    t = max(2, int(o["times"]))
    return [job(["-stream_loop", str(t - 1), "-i", c.src] + vcodec() + AAC, c.out(f"_loop{t}", ".mp4"), c.dur * t)]


# Stabilise: two ffmpeg passes (vidstabdetect then vidstabtransform). Needs libvidstab; the self-test skips it if the build lacks it.
@op("Video", "stabilise", "Stabilise shaky footage", [O("shake", "Shakiness 1-10", "int", 5), O("smooth", "Smoothing frames", "int", 15)],
    tip="Two passes with the vidstab filter (needs an ffmpeg build with libvidstab, e.g. the Gyan full build).")
def b_stab(o, c):
    d1 = job(["-i", c.src, "-vf", f"vidstabdetect=shakiness={o['shake']}:result=transforms.trf", "-an", "-f", "null", os.devnull],
             None, c.dur, cwd=c.tmp)
    d2 = job(["-i", c.src, "-vf", f"vidstabtransform=input=transforms.trf:smoothing={o['smooth']},unsharp=5:5:0.8:3:3:0.4"] + vcodec() + AAC,
             c.out("_stable", ".mp4"), c.dur, cwd=c.tmp)
    return [d1, d2]


# ======================= CATEGORY: FORMAT & QUALITY =======================
# =========================================================================== FORMAT & QUALITY
# Convert: re-encode to mp4/mov/mkv (H.264+AAC), webm (VP9+Opus), avi (mpeg4+MP3) or an animated gif (12 fps, 480 px, optimised palette).
@op("Format & Quality", "convert", "Convert video format",
    [O("target", "Convert to", "choice", "mp4", ["mp4", "mov", "mkv", "ts", "webm", "avi", "gif"]), O("crf", "Quality (CRF, lower = better)", "int", 20)],
    tip="Re-encodes. For a lossless container swap use 'Re-wrap'.")
def b_convert(o, c):
    t, crf = o["target"], int(o["crf"])
    if t in ("mp4", "mov", "mkv", "ts"):
        a = ["-i", c.src] + vcodec(crf) + AAC
    elif t == "webm":
        a = ["-i", c.src, "-c:v", "libvpx-vp9", "-crf", str(min(63, crf + 10)), "-b:v", "0", "-c:a", "libopus", "-b:a", "128k"]
    elif t == "avi":
        a = ["-i", c.src, "-c:v", "mpeg4", "-q:v", "4", "-c:a", "libmp3lame", "-q:a", "3"]
    else:
        a = ["-i", c.src, "-vf", "fps=12,scale=480:-1:flags=lanczos,split[s0][s1];[s0]palettegen[p];[s1][p]paletteuse", "-an"]
    return [job(a, c.out("_conv", "." + t), c.dur)]


# Remux: -c copy into a new container (mp4, mkv, mov or ts = MPEG transport stream) - instant, no quality change.
@op("Format & Quality", "remux", "Re-wrap container (no quality loss)",
    [O("target", "New container", "choice", "mp4", ["mp4", "mkv", "mov", "ts (copy, no quality loss)", "ts (re-encode to H.264 + AAC, max compatibility)"])],
    tip="Copies the streams untouched - takes seconds. Works when codecs fit the new container (H.264 + AAC does). For a .ts from VP9, AV1 or Opus sources choose the ts re-encode entry.")
def b_remux(o, c):
    t = o["target"]
    reenc = "re-encode" in t
    t = "ts" if t.startswith("ts") else t
    if reenc:
        a = ["-i", c.src, "-map", "0:v?", "-map", "0:a?"] + vcodec() + AAC
    else:
        a = ["-i", c.src, "-map", "0:v?", "-map", "0:a?", "-c", "copy"]
    if t in ("mp4", "mov"):
        a += ["-movflags", "+faststart"]
    return [job(a, c.out("_remux", "." + t), c.dur)]


# Fast-start: moves the MP4 'moov' atom to the front so web players start immediately (-movflags +faststart, stream copy).
@op("Format & Quality", "faststart", "Prepare for web playback (fast-start MP4)")
def b_faststart(o, c):
    return [job(["-i", c.src, "-c", "copy", "-movflags", "+faststart"], c.out("_web", ".mp4"), c.dur)]


# Social presets: platform name -> (width, height, fps, max-seconds hint).
SOCIAL = {  # name -> (width, height, fps or 0 = keep, max seconds hint)
    "TikTok (9:16 1080x1920)": (1080, 1920, 30, "tiktok"),
    "Instagram Reels (9:16 1080x1920)": (1080, 1920, 30, "reels"),
    "YouTube Shorts (9:16 1080x1920)": (1080, 1920, 30, "shorts"),
    "YouTube (16:9 1080p)": (1920, 1080, 0, "youtube"),
    "X / Twitter (16:9 1280x720)": (1280, 720, 30, "x"),
    "Instagram feed (4:5 1080x1350)": (1080, 1350, 30, "feed"),
}


# Social export: fits the video to the platform's frame size/fps (blurred background, black bars, or crop-to-fill), H.264 high profile + AAC 128k, fast-start.
@op("Format & Quality", "social", "Export for social media (TikTok / Reels / Shorts / YouTube / X)",
    [O("platform", "Platform", "choice", "TikTok (9:16 1080x1920)", list(SOCIAL)),
     O("fill", "If the shape does not match", "choice", "Blurred background", ["Blurred background", "Black bars", "Crop to fill"])],
    tip="One click: right size, H.264 + AAC, 8-bit, fast-start MP4 - accepted by the platform without re-processing trouble.")
def b_social(o, c):
    W, H, fps, tag = SOCIAL[o["platform"]]
    f = o["fill"]
    tail = f",fps={fps}" if fps else ""
    if f.startswith("Blurred"):
        fc = (f"[0:v]split[a][b];[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=25:5[bg];"
              f"[b]scale={W}:{H}:force_original_aspect_ratio=decrease[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1{tail}[v]")
    elif f.startswith("Black"):
        fc = f"[0:v]scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:black,setsar=1{tail}[v]"
    else:
        fc = f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1{tail}[v]"
    a = ["-i", c.src, "-filter_complex", fc, "-map", "[v]", "-map", "0:a?"] + vcodec(21)
    if not STATE["gpu"]:
        a += ["-profile:v", "high"]
    a += ["-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-movflags", "+faststart"]
    return [job(a, c.out(f"_{tag}", ".mp4"), c.dur)]


# Compress to a target size: bitrate = target MB / duration (95% budget, minus audio, capped at the source's own bitrate), then TWO x264 passes - pass 1 analyses to null, pass 2 writes the file.
@op("Format & Quality", "compress", "Compress to a target size",
    [O("preset", "Target", "choice", "Custom (use MB below)",
       ["Custom (use MB below)", "Discord 25 MB", "WhatsApp 16 MB", "Email 10 MB", "Telegram 50 MB"]),
     O("mb", "Custom size (MB)", "float", 25)],
    tip="Two-pass encode that aims for the chosen file size.")
def b_compress(o, c):
    mb = {"Discord 25 MB": 25, "WhatsApp 16 MB": 16, "Email 10 MB": 10, "Telegram 50 MB": 50}.get(o["preset"], float(o["mb"]))
    if c.dur <= 0:
        raise ValueError("Cannot read the duration of this file.")
    kbps = max(100, int(mb * 8192 * 0.95 / c.dur) - 128)
    if c.info["bitrate"]:
        kbps = min(kbps, int(c.info["bitrate"] / 1000))  # no point exceeding the source's own bitrate
    log = os.path.join(c.tmp, "pass")
    p1 = job(["-i", c.src, "-map", "0:v:0", "-fps_mode", "passthrough", "-c:v", "libx264", "-preset", "medium", "-b:v", f"{kbps}k", "-pass", "1", "-passlogfile", log, "-an", "-f", "null", os.devnull], None, c.dur)
    p2 = job(["-i", c.src, "-map", "0:v:0", "-map", "0:a?", "-fps_mode", "passthrough", "-c:v", "libx264", "-preset", "medium", "-b:v", f"{kbps}k", "-pass", "2", "-passlogfile", log,
              "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart"], c.out(f"_{int(mb)}MB", ".mp4"), c.dur)
    return [p1, p2]


# Recode: pick codec (H.264 / H.265 / VP9), CRF quality, frame rate, height and audio bitrate independently; the scale/fps filters are only added when non-zero.
@op("Format & Quality", "recode", "Change codec / frame rate / resolution",
    [O("codec", "Video codec", "choice", "H.264", ["H.264", "H.265 (HEVC)", "VP9"]),
     O("crf", "Quality (CRF)", "int", 22), O("fps", "Frame rate (0 = keep)", "int", 0),
     O("height", "Height in pixels (0 = keep)", "int", 0), O("abr", "Audio bitrate (kbps)", "int", 160)])
def b_recode(o, c):
    crf = int(o["crf"])
    vf = []
    if int(o["height"]):
        vf.append(f"scale=-2:{int(o['height'])}")
    if int(o["fps"]):
        vf.append(f"fps={int(o['fps'])}")
    a = ["-i", c.src] + (["-vf", ",".join(vf)] if vf else [])
    if o["codec"] == "H.264":
        a += vcodec(crf) + ["-c:a", "aac", "-b:a", f"{o['abr']}k"]
        ext = ".mp4"
    elif o["codec"].startswith("H.265"):
        a += ["-c:v", "libx265", "-preset", "veryfast", "-crf", str(crf), "-tag:v", "hvc1", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", f"{o['abr']}k"]
        ext = ".mp4"
    else:
        a += ["-c:v", "libvpx-vp9", "-crf", str(min(63, crf + 8)), "-b:v", "0", "-c:a", "libopus", "-b:a", f"{o['abr']}k"]
        ext = ".webm"
    return [job(a, c.out("_recode", ext), c.dur)]


# ======================= CATEGORY: AUDIO =======================
# =========================================================================== AUDIO
# Shared helper: apply an audio filter chain `af` and encode in the right format for the source (used by volume, denoise, eq, fade...).
def _afilt(c, suffix, af):
    if c.has_v:
        ext = c.ext if c.ext in (".mp4", ".mkv", ".mov", ".m4v") else ".mkv"
        args = ["-i", c.src, "-af", af, "-c:v", "copy"] + aargs(ext)
    else:
        ext = c.aout_ext()
        args = ["-i", c.src, "-vn", "-af", af] + aargs(ext)
    return [job(args, c.out(suffix, ext), c.dur)]


# 'Extract audio from video' and 'Convert audio format' share this builder; they are registered with two register() calls just below.
def b_extract(o, c):
    t = o["format"]
    return [job(["-i", c.src, "-vn"] + aargs("." + t), c.out("_audio", "." + t), c.dur)]


# Audio formats offered by extract/convert.
_FORMATS = ["mp3", "wav", "m4a", "flac", "ogg", "opus"]
register("Audio", "extract", "Extract audio from video", b_extract, [O("format", "Format", "choice", "mp3", _FORMATS)], kind="video")
register("Audio", "aconvert", "Convert audio format", b_extract, [O("format", "Format", "choice", "mp3", _FORMATS)], kind="audio")


# Loudness normalise: EBU R128 loudnorm filter, target in LUFS.
@op("Audio", "loudnorm", "Normalise loudness",
    [O("target", "Target", "choice", "-14 LUFS  YouTube / Spotify", ["-14 LUFS  YouTube / Spotify", "-16 LUFS  Podcast / Apple", "-23 LUFS  Broadcast (EBU R128)"])],
    kind="any")
def b_loudnorm(o, c):
    i = re.match(r"(-\d+)", o["target"]).group(1)
    return _afilt(c, "_norm", f"loudnorm=I={i}:TP=-1.5:LRA=11")


# Remove silence: silenceremove with start/stop thresholds.
@op("Audio", "silence", "Remove silence",
    [O("db", "Silence threshold (dB)", "int", -45), O("secs", "Minimum silence to cut (seconds)", "float", 0.5)],
    kind="any", tip="Output is audio only.")
def b_silence(o, c):
    af = (f"silenceremove=start_periods=1:start_threshold={o['db']}dB:"
          f"stop_periods=-1:stop_duration={o['secs']}:stop_threshold={o['db']}dB")
    ext = ".mp3" if c.has_v else c.aout_ext()
    return [job(["-i", c.src, "-vn", "-af", af] + aargs(ext), c.out("_nosilence", ext), c.dur)]


# Trim audio by time.
@op("Audio", "atrim", "Trim audio", [O("start", "Start", default="0"), O("end", "End (blank = to the end)", default="")], kind="audio")
def b_atrim(o, c):
    s = tsec(o["start"])
    e = tsec(o["end"]) if o["end"] else c.dur
    ext = c.aout_ext()
    return [job(["-ss", f"{s}", "-i", c.src, "-t", f"{max(0.1, e - s)}", "-vn"] + aargs(ext), c.out("_trim", ext), e - s)]


# Audio fade in/out; fade-out start is computed from the file duration.
@op("Audio", "fade", "Fade in / out",
    [O("fin", "Fade in (seconds)", "float", 2), O("fout", "Fade out (seconds)", "float", 2), O("video", "Fade the picture too", "bool", False)], kind="any")
def b_fade(o, c):
    fin, fout = float(o["fin"]), float(o["fout"])
    af = f"afade=t=in:st=0:d={fin},afade=t=out:st={max(0, c.dur - fout)}:d={fout}"
    if c.has_v and o["video"]:
        vf = f"fade=t=in:st=0:d={fin},fade=t=out:st={max(0, c.dur - fout)}:d={fout}"
        return [job(["-i", c.src, "-vf", vf, "-af", af] + vcodec() + AAC, c.out("_fade", ".mp4"), c.dur)]
    return _afilt(c, "_fade", af)


# Gain in dB.
@op("Audio", "volume", "Change volume", [O("db", "Gain in dB (+6 = louder, -6 = quieter)", "float", 6)], kind="any")
def b_volume(o, c):
    return _afilt(c, "_vol", f"volume={o['db']}dB")


# Change speed without changing pitch (atempo chain).
@op("Audio", "tempo", "Change audio speed (keeps pitch)", [O("f", "Speed factor", "float", 1.25)], kind="audio")
def b_tempo(o, c):
    return _afilt(c, "_tempo", atempo(float(o["f"])))


# Pitch shift in semitones: asetrate to move pitch, then atempo to restore speed.
@op("Audio", "pitch", "Change pitch", [O("st", "Semitones (+/-12)", "float", 2)], kind="audio")
def b_pitch(o, c):
    sr = int((c.info["a"] or {}).get("sample_rate", 44100))
    r = 2 ** (float(o["st"]) / 12)
    return _afilt(c, "_pitch", f"asetrate={sr * r:.0f},aresample={sr},{atempo(1 / r)}")


# afftdn denoiser; noise floor in dB.
@op("Audio", "denoise", "Denoise", [O("nf", "Noise floor (dB, -20 gentle ... -40 strong)", "int", -25)], kind="any")
def b_denoise(o, c):
    return _afilt(c, "_clean", f"afftdn=nf={o['nf']}")


# High-pass / low-pass filters at the given cut-off frequencies (0 = off).
@op("Audio", "eq", "High-pass / low-pass filter",
    [O("hp", "Cut below (Hz, 0 = off)", "int", 80), O("lp", "Cut above (Hz, 0 = off)", "int", 0)], kind="any")
def b_eq(o, c):
    parts = []
    if int(o["hp"]):
        parts.append(f"highpass=f={o['hp']}")
    if int(o["lp"]):
        parts.append(f"lowpass=f={o['lp']}")
    if not parts:
        raise ValueError("Set at least one frequency.")
    return _afilt(c, "_eq", ",".join(parts))


# Shared by 'Add music / replace audio' and 'Add narration': mixes a second audio file under the original (amix with weights) or replaces the original, optionally looping the new audio to fit.
def b_mix(o, c):
    new = o["file"]
    if not new:
        raise ValueError("Choose the audio file to add.")
    loop = ["-stream_loop", "-1"] if o["loop"] else []
    ov, nv = float(o["ov"]), float(o["nv"])
    ext = c.ext if c.ext in (".mp4", ".mkv", ".mov", ".m4v") else ".mp4"
    if o["mode"].startswith("Replace") or not c.has_a:
        fc = f"[1:a]volume={nv}[a]"
    else:
        fc = f"[0:a]volume={ov}[o];[1:a]volume={nv}[n];[o][n]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[a]"
    a = ["-i", c.src] + loop + ["-i", new, "-filter_complex", fc, "-map", "0:v", "-map", "[a]", "-c:v", "copy"] + AAC + ["-shortest"]
    return [job(a, c.out("_mixed", ext), c.dur)]


# Choices for what to do with the existing audio.
_MIXCH = ["Mix under the original audio", "Replace the original audio"]
register("Audio", "mix", "Add music / replace audio", b_mix,
         [O("file", "Audio file", "file", ftype="audio"), O("mode", "Mode", "choice", _MIXCH[0], _MIXCH),
          O("ov", "Original volume (0-2)", "float", 1.0), O("nv", "New audio volume (0-2)", "float", 0.25), O("loop", "Loop the new audio", "bool", True)],
         tip="Background music under the video's own sound, or swap the sound entirely.")
register("Audio", "narration", "Add narration / voiceover", b_mix,
         [O("file", "Narration audio (e.g. from your TTS foundry)", "file", ftype="audio"), O("mode", "Mode", "choice", _MIXCH[0], _MIXCH),
          O("ov", "Original volume (0-2)", "float", 0.3), O("nv", "Narration volume (0-2)", "float", 1.0), O("loop", "Loop the narration", "bool", False)],
         tip="Lays a voiceover over the video, ducking the original sound.")


# Channels: downmix to mono or split left/right into two files.
@op("Audio", "channels", "Mono / split stereo channels",
    [O("how", "Action", "choice", "Convert to mono", ["Convert to mono", "Split into left + right files"])], kind="any")
def b_channels(o, c):
    ext = c.aout_ext() if not c.has_v else ".wav"
    if o["how"].startswith("Convert"):
        if c.has_v:
            return [job(["-i", c.src, "-c:v", "copy", "-ac", "1"] + AAC, c.out("_mono", c.ext if c.ext in (".mp4", ".mkv", ".mov") else ".mkv"), c.dur)]
        return [job(["-i", c.src, "-vn", "-ac", "1"] + aargs(ext), c.out("_mono", ext), c.dur)]
    l, r = c.out("_left", ext), c.out("_right", ext)
    return [job(["-i", c.src, "-filter_complex", "channelsplit=channel_layout=stereo[l][r]", "-map", "[l]"] + aargs(ext) + [l, "-map", "[r]"] + aargs(ext),
                r, c.dur, outs=[l])]


# ======================= CATEGORY: IMAGES & FRAMES =======================
# =========================================================================== IMAGES & FRAMES
# Thumbnail: one frame at a chosen time (live preview supported).
@op("Images & Frames", "thumb", "Grab a thumbnail / single frame", [O("t", "Time (hh:mm:ss or seconds)", default="1")])
def b_thumb(o, c):
    return [job(["-ss", f"{tsec(o['t'])}", "-i", c.src, "-frames:v", "1", "-q:v", "2"], c.out("_thumb", ".jpg"), 0)]


# Frames: image sequence into a new folder, one frame every N seconds.
@op("Images & Frames", "frames", "Extract frames to a folder", [O("every", "One frame every N seconds", "float", 1)])
def b_frames(o, c):
    d = c.out("_frames", folder=True)
    return [job(["-i", c.src, "-vf", f"fps=1/{float(o['every'])}", os.path.join(d, "frame_%04d.png")], d, c.dur, mkdir=d, raw_out=True)]


# Contact sheet: tile filter builds a grid of evenly spaced frames in one image.
@op("Images & Frames", "contact", "Contact sheet (grid of frames)",
    [O("cols", "Columns", "int", 5), O("rows", "Rows", "int", 4), O("tw", "Thumbnail width", "int", 320)])
def b_contact(o, c):
    cols, rows = int(o["cols"]), int(o["rows"])
    iv = max(0.1, c.dur / (cols * rows))
    return [job(["-i", c.src, "-vf", f"fps=1/{iv:.3f},scale={o['tw']}:-1,tile={cols}x{rows}:padding=4:margin=4", "-frames:v", "1", "-q:v", "2"],
                c.out("_contact", ".jpg"), c.dur)]


# GIF: palettegen + paletteuse for good colours at small size.
@op("Images & Frames", "gif", "Make a GIF (optimised palette)",
    [O("start", "Start", default="0"), O("dur", "Length (seconds)", "float", 5), O("fps", "Frames per second", "int", 12), O("w", "Width", "int", 480)])
def b_gif(o, c):
    vf = f"fps={o['fps']},scale={o['w']}:-1:flags=lanczos,split[s0][s1];[s0]palettegen=stats_mode=diff[p];[s1][p]paletteuse=dither=bayer:bayer_scale=5"
    return [job(["-ss", f"{tsec(o['start'])}", "-t", f"{o['dur']}", "-i", c.src, "-vf", vf, "-loop", "0"], c.out("_anim", ".gif"), float(o["dur"]))]


# Image convert/resize (kind=image): jpg / png / webp with optional width (0 = keep); jpg uses -q:v 2.
@op("Images & Frames", "imgconv", "Convert / resize image",
    [O("fmt", "Format", "choice", "jpg", ["jpg", "png", "webp"]), O("w", "Width (0 = keep)", "int", 0)], kind="image",
    tip="Pick a folder with 'Whole folder' to convert every image in it.")
def b_imgconv(o, c):
    a = ["-i", c.src]
    if int(o["w"]):
        a += ["-vf", f"scale={o['w']}:-2"]
    if o["fmt"] == "jpg":
        a += ["-q:v", "2"]
    return [job(a + ["-frames:v", "1"], c.out("_conv", "." + o["fmt"]), 0)]


# ======================= CATEGORY: ANALYSIS =======================
#  These produce reports/images rather than edited media. The detectors run ffmpeg to the null muxer with info=True; run_job then shows only the log lines matching the job's `show` regex (or the last `tail` lines) in the app's log box. Nothing is written to disk.
# =========================================================================== ANALYSIS
# Builds the human-readable full ffprobe report text (format, every stream, tags, chapters).
def _probe_text(c):
    """Readable summary of a file (what you usually look for first), then the complete ffprobe data."""
    raw = c.info["raw"] or {}
    fm = raw.get("format", {})
    L = ["FULL FILE REPORT", "=" * 60, f"File:      {c.src}"]
    try:
        L.append(f"Size:      {os.path.getsize(c.src) / 1048576:.2f} MB")
    except OSError:
        pass
    if fm.get("format_long_name"):
        L.append(f"Container: {fm['format_long_name']}")
    if c.dur:
        L.append(f"Duration:  {fmt_ms(c.dur)}  ({c.dur:.3f} s)")
    if fm.get("bit_rate"):
        L.append(f"Bit rate:  {int(float(fm['bit_rate'])) // 1000} kb/s overall")
    for st in raw.get("streams", []):
        kind = st.get("codec_type", "?")
        line = f"Stream #{st.get('index')}: {kind}, {st.get('codec_name', '?')}"
        if kind == "video":
            line += f", {st.get('width')}x{st.get('height')}, {st.get('r_frame_rate', '?')} fps"
            if st.get("pix_fmt"):
                line += f", {st['pix_fmt']}"
        elif kind == "audio":
            line += f", {st.get('sample_rate', '?')} Hz, {st.get('channels', '?')} ch"
        if st.get("bit_rate"):
            line += f", {int(float(st['bit_rate'])) // 1000} kb/s"
        L.append(line)
    tags = fm.get("tags") or {}
    if tags:
        L.append("Tags:     " + "; ".join(f"{k}={v}" for k, v in tags.items()))
    L += ["", "COMPLETE ffprobe DATA", "=" * 60, json.dumps(raw, indent=2, ensure_ascii=False), ""]
    return "\n".join(L)


# Returns a function(log) that writes the report to the .txt file; stored in the job as func= so run_job calls it instead of ffmpeg. After the job, the GUI opens the file in Notepad on Windows.
def _probe_report(c, path):
    def f(log):
        text = _probe_text(c)
        Path(path).write_text(text, encoding="utf-8")
        log(text)
        log(f"\nSaved: {path}")
        if not os.environ.get("OM_NO_OPEN"):
            try:
                # show the report straight away: Notepad on Windows, TextEdit on macOS, default editor on Linux
                subprocess.Popen(["notepad.exe", path] if IS_WIN else (["open", "-t", path] if IS_MAC else ["xdg-open", path]))
            except OSError:
                pass
        return 0
    return f


# Full file report: writes 'full report <name>.txt' in the output folder (never overwrites - adds (2), (3)...).
@op("Analysis", "probe", "Full file report (ffprobe)", kind="any")
def b_probe(o, c):
    p = c.outdir / f"full report {c.stem}.txt"
    n = 1
    while p.exists():
        n += 1
        p = c.outdir / f"full report {c.stem} ({n}).txt"
    return [job([], str(p), 0, func=_probe_report(c, str(p)))]


# Detect silences (silencedetect filter); matching 'silence_' lines are shown in the log.
@op("Analysis", "silencedetect", "Detect silences", [O("db", "Threshold (dB)", "int", -35), O("d", "Min length (s)", "float", 0.5)], kind="any")
def b_sd(o, c):
    return [job(["-i", c.src, "-af", f"silencedetect=noise={o['db']}dB:d={o['d']}", "-vn", "-f", "null", os.devnull], None, c.dur, info=True, show=r"silence_")]


# Detect black frames.
@op("Analysis", "blackdetect", "Detect black frames", [O("d", "Min length (s)", "float", 0.1)])
def b_bd(o, c):
    return [job(["-i", c.src, "-vf", f"blackdetect=d={o['d']}:pic_th=0.98", "-an", "-f", "null", os.devnull], None, c.dur, info=True, show=r"black_")]


# Detect frozen frames.
@op("Analysis", "freezedetect", "Detect frozen frames", [O("d", "Min freeze (s)", "float", 2)])
def b_fd(o, c):
    return [job(["-i", c.src, "-vf", f"freezedetect=n=-60dB:d={o['d']}", "-an", "-f", "null", os.devnull], None, c.dur, info=True, show=r"freeze_")]


# Scene-change detection via select='gt(scene,T)',showinfo; the log lines containing pts_time are the cut times.
@op("Analysis", "scenes", "Detect scene changes", [O("th", "Sensitivity 0.1-0.9 (lower = more cuts)", "float", 0.4)])
def b_sc(o, c):
    return [job(["-i", c.src, "-vf", f"select='gt(scene,{o['th']})',showinfo", "-an", "-f", "null", os.devnull], None, c.dur, info=True, show=r"pts_time:[\d.]+")]


# Loudness measurement (ebur128) - prints integrated LUFS etc.
@op("Analysis", "loudness", "Measure loudness (LUFS)", kind="any")
def b_ld(o, c):
    return [job(["-i", c.src, "-af", "ebur128=peak=true", "-vn", "-f", "null", os.devnull], None, c.dur, info=True, tail=14)]


# Waveform PNG (showwavespic).
@op("Analysis", "wave", "Waveform image", kind="any")
def b_wave(o, c):
    return [job(["-i", c.src, "-filter_complex", "showwavespic=s=1600x400:colors=#3b82f6", "-frames:v", "1"], c.out("_wave", ".png"), 0)]


# Spectrogram PNG (showspectrumpic).
@op("Analysis", "spectro", "Spectrogram image", kind="any")
def b_spec(o, c):
    return [job(["-i", c.src, "-lavfi", "showspectrumpic=s=1600x800", "-frames:v", "1"], c.out("_spectrogram", ".png"), 0)]


# Strip metadata with -map_metadata -1 and stream copy.
@op("Analysis", "stripmeta", "Strip metadata (no re-encode)", kind="any")
def b_strip(o, c):
    return [job(["-i", c.src, "-map", "0", "-map_metadata", "-1", "-c", "copy"], c.out("_clean"), c.dur)]


# ======================= CATEGORY: STREAMING =======================
# =========================================================================== STREAMING
# HLS: writes an .m3u8 playlist plus .ts segments into a new folder (folder output).
@op("Streaming", "hls", "Create HLS stream (m3u8 + segments)", [O("seg", "Segment length (s)", "int", 6)])
def b_hls(o, c):
    d = c.out("_hls", folder=True)
    return [job(["-i", c.src] + vcodec() + AAC + ["-hls_time", str(o["seg"]), "-hls_playlist_type", "vod",
                 "-hls_segment_filename", os.path.join(d, "seg_%03d.ts"), os.path.join(d, "index.m3u8")], d, c.dur, mkdir=d, raw_out=True)]


# ======================= VIDEO (extra ops added later; they still appear on the Video tab) =======================
# =========================================================================== VIDEO (extra)
# Freeze frame: a MULTI-STEP op - cut before/at/after the freeze point into temp files (tmpout), hold one frame for N seconds, then concat the pieces into the final file.
@op("Video", "freeze", "Freeze a frame",
    [O("t", "Freeze at (hh:mm:ss or seconds)", default="2"), O("d", "Hold for (seconds)", "float", 3)])
def b_freeze(o, c):
    T, D = tsec(o["t"]), float(o["d"])
    if not (0 < T < c.dur):
        raise ValueError("The freeze time must be inside the video.")
    fps = c.info["fps"] or 30
    fr = f"{fps:.3f}"
    tmp = c.tmp
    a_ = os.path.join(tmp, "a.mp4")
    f_ = os.path.join(tmp, "f.mp4")
    b_ = os.path.join(tmp, "b.mp4")
    png = os.path.join(tmp, "frame.png")
    aud = ["-ar", "48000", "-ac", "2"] + AAC if c.has_a else ["-an"]
    jobs = [
        job(["-i", c.src, "-t", f"{T}", "-r", fr] + vcodec() + aud, a_, T, tmpout=True),
        job(["-ss", f"{T}", "-i", c.src, "-frames:v", "1"], png, 0, tmpout=True),
   ]
    still = ["-loop", "1", "-framerate", fr, "-i", png]
    if c.has_a:
        still += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
    jobs.append(job(still + ["-t", f"{D}", "-r", fr] + vcodec() + aud, f_, D, tmpout=True))
    jobs.append(job(["-ss", f"{T}", "-i", c.src, "-r", fr] + vcodec() + aud, b_, c.dur - T, tmpout=True))
    lst = os.path.join(tmp, "list.txt")
    with open(lst, "w", encoding="utf-8") as fh:
        for p in (a_, f_, b_):
            fh.write("file '" + p.replace("\\", "/").replace("'", "'\\''") + "'\n")
    jobs.append(job(["-f", "concat", "-safe", "0", "-i", lst, "-c", "copy"], c.out("_freeze", ".mp4"), c.dur + D))
    return jobs


# ======================= CATEGORY: COMBINE =======================
# =========================================================================== COMBINE
# Corner/centre presets for overlays; _xy(pos, margin) converts a preset name to ffmpeg overlay x:y expressions.
_POS = ["Bottom-right", "Bottom-left", "Top-right", "Top-left", "Centre"]


def _xy(pos, m):
    return {"Bottom-right": (f"W-w-{m}", f"H-h-{m}"), "Bottom-left": (f"{m}", f"H-h-{m}"),
            "Top-right": (f"W-w-{m}", f"{m}"), "Top-left": (f"{m}", f"{m}"), "Centre": ("(W-w)/2", "(H-h)/2")}[pos]


# Logo/watermark overlay with size (% of video width), opacity and corner.
@op("Combine", "watermark", "Add logo / watermark",
    [O("img", "Logo image (PNG works best)", "file", ftype="image"), O("pos", "Position", "choice", "Bottom-right", _POS),
     O("size", "Logo width (% of video width)", "int", 15), O("opacity", "Opacity (0.1-1)", "float", 0.8), O("margin", "Margin (pixels)", "int", 24)])
def b_watermark(o, c):
    if not o["img"]:
        raise ValueError("Choose a logo image.")
    x, y = _xy(o["pos"], o["margin"])
    wpx = max(16, int((c.w or 1280) * int(o["size"]) / 100))
    fc = f"[1:v]scale={wpx}:-1,format=rgba,colorchannelmixer=aa={o['opacity']}[wm];[0:v][wm]overlay={x}:{y}[v]"
    return [job(["-i", c.src, "-i", o["img"], "-filter_complex", fc, "-map", "[v]", "-map", "0:a?"] + vcodec() + AAC, c.out("_logo", ".mp4"), c.dur)]


# Picture-in-picture: a second video scaled and overlaid on the main one.
@op("Combine", "pip", "Picture-in-picture (small video over big)",
    [O("vid", "Small video", "file", ftype="video"), O("pos", "Position", "choice", "Bottom-right", _POS),
     O("size", "Small video width (% of main)", "int", 28), O("margin", "Margin (pixels)", "int", 24)])
def b_pip(o, c):
    if not o["vid"]:
        raise ValueError("Choose the small video.")
    x, y = _xy(o["pos"], o["margin"])
    wpx = max(32, int((c.w or 1280) * int(o["size"]) / 100)) // 2 * 2
    fc = f"[1:v]scale={wpx}:-2[p];[0:v][p]overlay={x}:{y}:eof_action=pass[v]"
    return [job(["-i", c.src, "-i", o["vid"], "-filter_complex", fc, "-map", "[v]", "-map", "0:a?"] + vcodec() + AAC, c.out("_pip", ".mp4"), c.dur)]


# Grid: hstack/vstack/xstack to put several videos side by side.
@op("Combine", "grid", "Side-by-side / grid of videos",
    [O("files", "Other videos to add", "files"), O("layout", "Layout", "choice", "Side by side", ["Side by side", "Stacked", "Grid (2 columns)"]),
     O("cw", "Width of each cell", "int", 640)],
    tip="Leave the Input box empty and add all your clips below, in order - or select the first clip and add the rest. Audio comes from the first video.", folder_one=True)
def b_grid(o, c):
    files = [c.src] + list(o["files"])
    n = len(files)
    if n < 2:
        raise ValueError("Add at least one more video.")
    W = int(o["cw"]) // 2 * 2
    H = int(W * 9 / 16) // 2 * 2
    args, fc = [], []
    for i, f in enumerate(files):
        args += ["-i", f]
        fc.append(f"[{i}:v]scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30[v{i}]")
    ins = "".join(f"[v{i}]" for i in range(n))
    if o["layout"] == "Side by side":
        fc.append(f"{ins}hstack=inputs={n}:shortest=1[v]")
    elif o["layout"] == "Stacked":
        fc.append(f"{ins}vstack=inputs={n}:shortest=1[v]")
    else:
        lay = "|".join(f"{'0' if i % 2 == 0 else 'w0'}_{'0' if i // 2 == 0 else 'h0'}" for i in range(n))
        fc.append(f"{ins}xstack=inputs={n}:layout={lay}:shortest=1[v]")
    return [job(args + ["-filter_complex", ";".join(fc), "-map", "[v]", "-map", "0:a?"] + vcodec() + AAC + ["-shortest"], c.out("_grid", ".mp4"), c.dur)]


# Crossfade: xfade (video) + acrossfade (audio) between consecutive clips; offsets are computed from each clip's duration.
@op("Combine", "crossfade", "Join clips with crossfade transitions",
    [O("files", "Clips to append after the selected file", "files"), O("tr", "Transition length (seconds)", "float", 1.0),
     O("style", "Style", "choice", "fade", ["fade", "dissolve", "fadeblack", "wipeleft", "wiperight", "slideleft", "slideright", "circleopen", "circleclose", "pixelize", "radial"])],
    tip="Leave the Input box empty and add all your clips below, in order - or select the first clip and add the rest. Each clip must be longer than the transition.", folder_one=True)
def b_crossfade(o, c):
    files = [c.src] + list(o["files"])
    n = len(files)
    if n < 2:
        raise ValueError("Add at least one more clip.")
    tr = float(o["tr"])
    infos = [c.info] + [probe(f) for f in files[1:]]
    durs = [i["dur"] for i in infos]
    if min(durs) <= tr + 0.1:
        raise ValueError("Every clip must be longer than the transition.")
    has_a = all(i["has_a"] for i in infos)
    W, H = (c.w or 1920) // 2 * 2, (c.h or 1080) // 2 * 2
    args, fc = [], []
    for i, f in enumerate(files):
        args += ["-i", f]
        fc.append(f"[{i}:v]scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30,format=yuv420p[v{i}]")
        if has_a:
            fc.append(f"[{i}:a]aresample=48000,aformat=channel_layouts=stereo[a{i}]")
    L, prev, aprev = durs[0], "v0", "a0"
    for k in range(1, n):
        lab = "v" if k == n - 1 else f"x{k}"
        fc.append(f"[{prev}][v{k}]xfade=transition={o['style']}:duration={tr}:offset={L - tr:.3f}[{lab}]")
        prev = lab
        if has_a:
            alab = "a" if k == n - 1 else f"ax{k}"
            fc.append(f"[{aprev}][a{k}]acrossfade=d={tr}[{alab}]")
            aprev = alab
        L = L + durs[k] - tr
    maps = ["-map", "[v]"] + (["-map", "[a]"] if has_a else [])
    return [job(args + ["-filter_complex", ";".join(fc)] + maps + vcodec() + (AAC if has_a else []), c.out("_xfade", ".mp4"), L)]


# ---------------------------------------------------------------------------------------------------------------------------------
# Timeline: a multi-track video and audio editor. The project is plain data (see tl_new) kept as JSON; the render is ONE ffmpeg command
# (tl_graph) that lays every clip on a black canvas in time and mixes all the sound, so the saved video is full quality.
#   project = {"v": 1, "canvas": "Match the first clip" | "1920x1080" ..., "fps": 30,
#              "tracks": [{"kind": "v" | "a", "name": "...", "hide": False, "mute": False, "clips": [clip, ...]}, ...]}
#   track order = top to bottom as drawn; the FIRST video track is on top of the picture.
#   clip = {"id": n, "g": link group or 0, "src": path, "media": "v" | "a" | "i", "in": seconds into the source, "dur": seconds on the timeline,
#           "pos": start on the timeline, "vol": 0-200 (percent), "vm": True = ignore this video's own sound, "fi"/"fo": fade seconds,
#           "x"/"y": offset in percent of the canvas, "sc": size in percent (100 = fits the canvas)}
TL_CANVAS = ["Match the first clip",
             "TikTok / Reels / Shorts / Snapchat - 1080x1920 (9:16)",
             "YouTube / Facebook / Vimeo - 1920x1080 (16:9)",
             "Instagram feed - 1080x1350 (4:5)",
             "Instagram / Facebook / LinkedIn square - 1080x1080 (1:1)",
             "X (Twitter) / LinkedIn video - 1280x720 (16:9)",
             "Pinterest - 1000x1500 (2:3)",
             "Instagram / Facebook Stories - 1080x1920 (9:16)",
             "YouTube 4K - 3840x2160 (16:9)",
             "YouTube 1440p - 2560x1440 (16:9)",
             "Cinema widescreen - 1920x800 (2.4:1)",
             "Old TV / 4:3 - 1440x1080 (4:3)",
             "Small / quick - 854x480 (16:9)"]


# ffmpeg helpers for the Timeline and previews: every child process is remembered so that none is left running when a job is
# cancelled, a window is closed or the program exits.
TL_KIDS = []


def tl_track(proc):
    TL_KIDS[:] = [k for k in TL_KIDS if k.poll() is None]
    TL_KIDS.append(proc)
    return proc


def tl_run(cmd):
    """Run an ffmpeg command that writes to stdout; returns an object with .stdout (bytes). Killable through tl_kill_all()."""
    proc = tl_track(subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW))
    out = proc.communicate()[0]
    return types.SimpleNamespace(stdout=out or b"", returncode=proc.returncode)


def tl_kill_all():
    for k in list(TL_KIDS):
        try:
            if k.poll() is None:
                k.kill()
        except Exception:  # noqa: BLE001
            pass
    TL_KIDS.clear()


atexit.register(tl_kill_all)


def tl_new():
    return {"v": 1, "canvas": TL_CANVAS[0], "fps": 30, "next": 1,
            "tracks": [{"kind": "v", "name": "Video 1", "hide": False, "mute": False, "clips": []},
                       {"kind": "a", "name": "Audio 1", "hide": False, "mute": False, "clips": []}]}


def tl_end(p):
    return max([c["pos"] + c["dur"] for t in p["tracks"] if t["kind"] != "f" for c in t["clips"]] or [0.0])


def tl_parse(text):
    """Project JSON text -> project dict (raises ValueError if unreadable)."""
    try:
        p = json.loads(text)
        assert isinstance(p, dict) and isinstance(p["tracks"], list)
        for t in p["tracks"]:
            assert t["kind"] in ("v", "a", "f")
            for c in t["clips"]:
                c["pos"], c["dur"], c["in"] = float(c["pos"]), float(c["dur"]), float(c.get("in", 0))
                c["spd"] = min(max(float(c.get("spd", 1.0) or 1.0), 0.1), 8.0)
                assert c["dur"] > 0
        return p
    except (ValueError, KeyError, TypeError, AssertionError):
        raise ValueError("The timeline project could not be read.")


def tl_srct(c, t):
    """Source time shown at timeline time t for clip c (takes speed and 'play backwards' into account)."""
    off = t - c["pos"]
    spd = float(c.get("spd", 1.0) or 1.0)
    return c["in"] + (c["dur"] - off) * spd if c.get("rev") else c["in"] + off * spd


def tl_set_speed(p, cid, spd):
    """Change the speed of a clip (and its linked sound): 2 = twice as fast, 0.5 = half speed. The clip keeps the same part of the source and
    gets shorter or longer on the timeline. Returns True if applied (False if the longer clip would run into the next one)."""
    spd = min(max(float(spd), 0.1), 8.0)
    grp = [x for x in tl_group(p, cid) if x["media"] in ("v", "a")]
    if not grp:
        return False
    ids = {x["id"] for x in tl_group(p, cid)}
    plan = []
    for x in grp:
        nd = x["dur"] * float(x.get("spd", 1.0) or 1.0) / spd
        xt, _ = tl_find(p, x["id"])
        if nd < 0.1 or not tl_free(p["tracks"][xt], x["pos"], nd, ids):
            return False
        plan.append((x, nd))
    for x, nd in plan:
        x["dur"], x["spd"] = nd, spd
    return True


def tl_set_reverse(p, cid, flag):
    for x in tl_group(p, cid):
        if x["media"] in ("v", "a"):
            x["rev"] = bool(flag)


def tl_canvas_tag(p):
    """Short name of the picture size for the output file name, e.g. Tiktok, Old_TV, Youtube_4K (empty for 'Match the first clip')."""
    c = str(p.get("canvas") or "")
    if not re.search(r"\d{3,5}x\d{3,5}", c):
        return ""
    for key, tag in (("TikTok", "Tiktok"), ("YouTube 4K", "Youtube_4K"), ("YouTube 1440p", "Youtube_1440p"), ("YouTube", "Youtube"), ("Instagram feed", "Instagram_feed"),
                     ("Instagram / Facebook Stories", "Stories"), ("Instagram", "Square"), ("X (Twitter)", "X"), ("Pinterest", "Pinterest"), ("Cinema", "Cinema"),
                     ("Old TV", "Old_TV"), ("Small", "Small")):
        if c.startswith(key):
            return tag
    m = re.search(r"(\d{3,5}x\d{3,5})", c)
    return m.group(1)


def tl_canvas(p, first_info=None):
    c = str(p.get("canvas") or TL_CANVAS[0])
    m = re.search(r"(\d{3,5})x(\d{3,5})", c)
    if m:
        return int(m.group(1)) // 2 * 2, int(m.group(2)) // 2 * 2
    if first_info and first_info.get("w") and first_info.get("h"):
        return first_info["w"] // 2 * 2, first_info["h"] // 2 * 2
    return 1920, 1080


def tl_window(p, t0, secs):
    """A copy of the project holding only what plays between t0 and t0+secs, moved to start at 0 (for a quick sound preview)."""
    import copy
    q_ = copy.deepcopy(p)
    t1 = t0 + secs
    for t in q_["tracks"]:
        keep = []
        for c in t["clips"]:
            s_, e_ = max(c["pos"], t0), min(c["pos"] + c["dur"], t1)
            if e_ - s_ < 0.05:
                continue
            if s_ > c["pos"]:
                c["fi"] = 0.0
            if e_ < c["pos"] + c["dur"]:
                c["fo"] = 0.0
            sp_ = float(c.get("spd", 1.0) or 1.0)
            c["in"] = c["in"] + ((c["pos"] + c["dur"] - e_) if c.get("rev") else (s_ - c["pos"])) * sp_
            c["pos"], c["dur"] = s_ - t0, e_ - s_
            keep.append(c)
        t["clips"] = keep
    return q_


def tl_graph(p, infos, canvas):
    """-> (input args, filter_complex text, total seconds, has_audio). infos = {path: probe dict}. Raises ValueError if there is nothing to render."""
    W, H = canvas
    fps = int(p.get("fps") or 30)
    vtracks = [t for t in p["tracks"] if t["kind"] == "v" and not t.get("hide")]
    atracks = [t for t in p["tracks"] if t["kind"] == "a" and not t.get("mute") and not t.get("hide")]
    silent = {k for t in p["tracks"] if t["kind"] == "v" and t.get("mute") for c in t["clips"] for k in (c["id"], c.get("g"))}  # muted video track: its linked sound goes too
    vclips = [c for t in reversed(vtracks) for c in sorted(t["clips"], key=lambda c: c["pos"])]  # bottom track first
    if not vclips:
        raise ValueError("Add at least one video or picture clip to the timeline.")
    aclips = []
    for t in p["tracks"]:
        if t.get("mute") or (t["kind"] == "a" and t.get("hide")):
            continue
        for c in t["clips"]:
            if t["kind"] == "a" and (c["id"] in silent or c.get("g") in silent):
                continue
            if t["kind"] == "a" or (t["kind"] == "v" and not t.get("hide") and not c.get("vm") and infos.get(c["src"], {}).get("has_a")):
                if t["kind"] == "a" and not infos.get(c["src"], {}).get("has_a"):
                    continue
                aclips.append(c)
    total = max(tl_end(p), 0.1)
    trk = {c["id"]: t for t in p["tracks"] for c in t["clips"]}
    byid = {c["id"]: c for t in p["tracks"] for c in t["clips"]}

    def tvol(t):
        return max(0.0, float(t.get("vol", 100))) / 100.0
    enter, hold = {}, {}  # transitions that change how a clip comes in; the clip before it is held on its last picture until the transition ends
    for t in p["tracks"][::-1]:
        if t["kind"] != "f" or t.get("hide"):
            continue
        for tc in sorted(t["clips"], key=lambda c: c["pos"]):
            if tc.get("fx") != "trans" or tc.get("fxn") not in TRANS_B:
                continue
            cand = [c for c in vclips if tc["pos"] - 0.05 <= c["pos"] <= tc["pos"] + tc["dur"] * 0.5]
            if not cand:
                continue
            b_ = min(cand, key=lambda c: abs(c["pos"] - tc["pos"]))
            if b_["id"] in enter:
                continue
            enter[b_["id"]] = tc
            a_ = next((c for c in vclips if c is not b_ and trk[c["id"]] is trk[b_["id"]] and abs(c["pos"] + c["dur"] - b_["pos"]) < 0.05), None)
            if a_ is not None and a_["id"] not in hold:
                hold[a_["id"]] = min(tc["dur"], b_["dur"])
    srcs = []
    for c in vclips + aclips:
        if c["src"] not in srcs:
            srcs.append(c["src"])
    idx = {s: i for i, s in enumerate(srcs)}
    args = []
    stills = {c["src"] for c in vclips if c["media"] == "i"}
    for s in srcs:
        if s in stills:
            args += ["-loop", "1", "-framerate", str(fps), "-t", f"{total:.3f}", "-i", s]
        else:
            args += ["-i", s]
    fc = []
    vuse, ause = {}, {}
    for c in vclips:
        vuse.setdefault(c["src"], []).append(c)
    for c in aclips:
        ause.setdefault(c["src"], []).append(c)
    vlab, alab = {}, {}
    for s, cl in vuse.items():
        if len(cl) == 1:
            vlab[cl[0]["id"]] = f"{idx[s]}:v"
        else:
            labs = [f"vs{idx[s]}_{k}" for k in range(len(cl))]
            fc.append(f"[{idx[s]}:v]split={len(cl)}" + "".join(f"[{x}]" for x in labs))
            for c, x in zip(cl, labs):
                vlab[c["id"]] = x
    for s, cl in ause.items():
        if len(cl) == 1:
            alab[cl[0]["id"]] = f"{idx[s]}:a"
        else:
            labs = [f"as{idx[s]}_{k}" for k in range(len(cl))]
            fc.append(f"[{idx[s]}:a]asplit={len(cl)}" + "".join(f"[{x}]" for x in labs))
            for c, x in zip(cl, labs):
                alab[c["id"]] = x
    fc.append(f"color=c=black:s={W}x{H}:r={fps}:d={total:.3f}[b0]")
    prev = "b0"
    for n, c in enumerate(vclips):
        sc = max(5.0, float(c.get("sc", 100))) / 100.0
        sp = float(c.get("spd", 1.0) or 1.0)
        ch = [f"trim=start={c['in']:.3f}:duration={c['dur'] * sp:.3f}", "setpts=PTS-STARTPTS"]
        if c.get("rev"):
            ch.append("reverse")
        if abs(sp - 1.0) > 0.001:
            ch.append(f"setpts=PTS/{sp:.4f}")
        ch += [f"fps={fps}",
              f"scale={2 * round(W * sc / 2)}:{2 * round(H * sc / 2)}:force_original_aspect_ratio=decrease", "setsar=1"]
        fi, fo = float(c.get("fi", 0) or 0), float(c.get("fo", 0) or 0)
        hd = hold.get(c["id"], 0.0)
        tc = enter.get(c["id"])
        kind = TRANS_B.get(tc["fxn"]) if tc else None
        td = min(tc["dur"], c["dur"]) if tc else 0.0
        if hd > 0:
            ch.append(f"tpad=stop_mode=clone:stop_duration={hd:.3f}")
            fo = 0.0
        if kind == "zoom":
            q_ = f"min(t/{max(td, 0.05):.3f},1)"
            zz = f"(0.55+0.45*(1-pow(1-{q_},3)))"
            ch.append(f"scale=w='2*trunc(iw*{zz}/2)':h='2*trunc(ih*{zz}/2)':eval=frame")
        op = min(max(float(trk[c["id"]].get("op", 100)), 0.0), 100.0) / 100.0
        if fi > 0 or fo > 0 or op < 0.999 or kind in ("fade", "zoom"):
            ch.append("format=yuva420p")
            if kind in ("fade", "zoom"):
                ch.append(f"fade=t=in:st=0:d={td if kind == 'fade' else min(td, 0.4):.3f}:alpha=1")
            if fi > 0:
                ch.append(f"fade=t=in:st=0:d={min(fi, c['dur']):.3f}:alpha=1")
            if fo > 0:
                ch.append(f"fade=t=out:st={max(0.0, c['dur'] - fo):.3f}:d={min(fo, c['dur']):.3f}:alpha=1")
            if op < 0.999:
                ch.append(f"colorchannelmixer=aa={op:.3f}")
        ch.append(f"setpts=PTS+{c['pos']:.3f}/TB")
        fc.append(f"[{vlab[c['id']]}]" + ",".join(ch) + f"[cv{n}]")
        nxt = f"b{n + 1}"
        x = f"(W-w)/2+W*{float(c.get('x', 0)) / 100:.4f}"
        y = f"(H-h)/2+H*{float(c.get('y', 0)) / 100:.4f}"
        if kind in ("left", "right", "top", "bottom"):
            e_ = f"(1-pow(1-min(max((t-{c['pos']:.3f})/{max(td, 0.05):.3f},0),1),3))"
            if kind == "left":
                x += f"-W*(1-{e_})"
            elif kind == "right":
                x += f"+W*(1-{e_})"
            elif kind == "top":
                y += f"-H*(1-{e_})"
            else:
                y += f"+H*(1-{e_})"
        fc.append(f"[{prev}][cv{n}]overlay=x='{x}':y='{y}':enable='between(t,{c['pos']:.3f},{c['pos'] + c['dur'] + hd:.3f})':eof_action=pass:format=auto[{nxt}]")
        prev = nxt
    fc.append(f"[{prev}]format=yuv420p[vb]")
    cur = "vb"
    fxn = 0
    for t in p["tracks"][::-1]:  # lower effect tracks first, so the top track is applied last
        if t["kind"] != "f" or t.get("hide"):
            continue
        for c in sorted(t["clips"], key=lambda c: c["pos"]):
            ent = next((e for e in FX.get(c.get("fx"), []) if e[0] == c.get("fxn") and e[3] is not None), None)
            if ent is None or (c.get("fx") == "trans" and c.get("fxn") in TRANS_B):
                continue
            a_ = min(100, max(0, float(c.get("amt", ent[1])))) / 100.0
            b_ = min(100, max(0, float(c.get("amt2", ent[2])))) / 100.0
            if c.get("fx") == "text":  # text is drawn straight onto the picture (no copy needed); the style sets box, outline and fade
                g = ent[3](a_, b_, W, H, str(c.get("colour") or "White"), zx=min(max(float(c.get("zx", 50)), 0), 100) / 100.0,
                           zy=min(max(float(c.get("zy", 50)), 0), 100) / 100.0, dur=float(c["dur"]), text=str(c.get("text") or " "), pos=float(c["pos"]))
                fc.append(g.replace("{i}", f"[{cur}]").replace("{o}", f"[fxc{fxn}]"))
                cur = f"fxc{fxn}"
                fxn += 1
                continue
            kw = {"p": "min(max((t-%.3f)/%.3f,0),1)" % (c["pos"], c["dur"]), "zx": min(max(float(c.get("zx", 50)), 0), 100) / 100.0,
                  "zy": min(max(float(c.get("zy", 50)), 0), 100) / 100.0} if c.get("fx") in ("motion", "trans") else {}
            g = ent[3](a_, b_, W, H, str(c.get("colour") or "Red"), **kw).replace("{i}", f"[fxi{fxn}]").replace("{o}", f"[fxo{fxn}]")
            g = re.sub(r"\[([A-Za-z]\w*)\](?!_)", lambda m_: m_.group(0) if m_.group(1).startswith(("fxi", "fxo")) else f"[{m_.group(1)}_x{fxn}]", g)
            fc.append(f"[{cur}]split=2[fxb{fxn}][fxi{fxn}]")
            fc.append(g)
            fc.append(f"[fxb{fxn}][fxo{fxn}]overlay=enable='between(t,{c['pos']:.3f},{c['pos'] + c['dur']:.3f})':format=auto[fxc{fxn}]")
            cur = f"fxc{fxn}"
            fxn += 1
    fc.append(f"[{cur}]null[v]")
    for n, c in enumerate(aclips):
        sp = float(c.get("spd", 1.0) or 1.0)
        ch = [f"atrim=start={c['in']:.3f}:duration={c['dur'] * sp:.3f}", "asetpts=PTS-STARTPTS"]
        if c.get("rev"):
            ch.append("areverse")
        if abs(sp - 1.0) > 0.001:
            ch.append(atempo(sp))
        ch += ["aresample=48000", "aformat=channel_layouts=stereo"]
        vol = max(0.0, float(c.get("vol", 100))) / 100.0 * tvol(trk[c["id"]])
        if trk[c["id"]]["kind"] == "v":
            vol *= tvol(trk[c["id"]])
        elif c.get("g"):
            for x in byid.values():  # the volume of the video's track also covers its linked sound
                if x.get("g") == c["g"] and trk[x["id"]]["kind"] == "v":
                    vol *= tvol(trk[x["id"]])
                    break
        if abs(vol - 1.0) > 0.001:
            ch.append(f"volume={vol:.3f}")
        fi, fo = float(c.get("fi", 0) or 0), float(c.get("fo", 0) or 0)
        if fi > 0:
            ch.append(f"afade=t=in:st=0:d={min(fi, c['dur']):.3f}")
        if fo > 0:
            ch.append(f"afade=t=out:st={max(0.0, c['dur'] - fo):.3f}:d={min(fo, c['dur']):.3f}")
        ms = int(round(c["pos"] * 1000))
        ch.append(f"adelay={ms}|{ms}")
        fc.append(f"[{alab[c['id']]}]" + ",".join(ch) + f"[ca{n}]")
    if aclips:
        if len(aclips) == 1:
            fc.append("[ca0]alimiter=limit=0.97[a]")
        else:
            fc.append("".join(f"[ca{n}]" for n in range(len(aclips))) + f"amix=inputs={len(aclips)}:normalize=0:dropout_transition=0,alimiter=limit=0.97[a]")
    return args, ";".join(fc), total, bool(aclips)


# --- Timeline editing rules (no window code, so they can be tested). Clips on one track never overlap; a video added with sound gets its
# sound as a linked audio clip (same "g"), and linked clips move, trim, split and delete together.
def tl_find(p, cid):
    for ti, t in enumerate(p["tracks"]):
        for c in t["clips"]:
            if c["id"] == cid:
                return ti, c
    return None, None


def tl_group(p, cid):
    ti, c = tl_find(p, cid)
    if c is None:
        return []
    if not c.get("g"):
        return [c]
    return [x for t in p["tracks"] for x in t["clips"] if x.get("g") == c["g"]]


def tl_id(p):
    n = p["next"]
    p["next"] = n + 1
    return n


def tl_free(track, pos, dur, ignore=()):
    """True if [pos, pos+dur) is empty on this track (clips whose id is in ignore don't count)."""
    for c in track["clips"]:
        if c["id"] in ignore:
            continue
        if pos < c["pos"] + c["dur"] - 1e-6 and pos + dur > c["pos"] + 1e-6:
            return False
    return True


def tl_track_end(track):
    return max([c["pos"] + c["dur"] for c in track["clips"]] or [0.0])


def _tl_name(p, kind):
    word = {"v": "Video ", "a": "Audio ", "f": "Effects "}[kind]
    used = [int(t["name"][len(word):]) for t in p["tracks"] if t["name"].startswith(word) and t["name"][len(word):].isdigit()]
    return word + str(max(used or [0]) + 1)


def tl_pair_audio(p, vt, create=True):
    """The audio track directly under a video track (it carries that video's sound). Made if missing and create is True."""
    i = p["tracks"].index(vt)
    if i + 1 < len(p["tracks"]) and p["tracks"][i + 1]["kind"] == "a":
        return p["tracks"][i + 1]
    if not create:
        return None
    t = {"kind": "a", "name": _tl_name(p, "a"), "hide": False, "mute": False, "clips": []}
    p["tracks"].insert(i + 1, t)
    return t


def tl_is_paired(p, at):
    i = p["tracks"].index(at)
    return i > 0 and p["tracks"][i - 1]["kind"] == "v"


def tl_add_track(p, kind, at=None, pair=True):
    """A new video track goes on top with its own audio track right under it; a new audio track goes at the bottom."""
    t = {"kind": kind, "name": _tl_name(p, kind), "hide": False, "mute": False, "clips": []}
    if at is None:
        at = 0 if kind in ("v", "f") else len(p["tracks"])
    p["tracks"].insert(at, t)
    if kind == "v" and pair:
        tl_pair_audio(p, t)
    return t


def tl_add_fx(p, tool, name, pos, dur=None, track=None):
    """Put an effect clip (colour grade, look, stylise, fix-up) on an effects track at pos. Returns the clip, or None if the effect is unknown."""
    ent = next((e for e in FX.get(tool, []) if e[0] == name and e[3] is not None), None)
    if ent is None:
        return None
    if dur is None:
        dur = 1.0 if tool == "trans" else 3.0
    pos = max(0.0, pos)
    if tool == "trans":  # a transition clicks onto the nearest cut: an entrance starts at the next clip, a dip or flash is centred on the cut
        starts = sorted({c["pos"] for t in p["tracks"] if t["kind"] == "v" and not t.get("hide") for c in t["clips"]})
        ends = sorted({c["pos"] + c["dur"] for t in p["tracks"] if t["kind"] == "v" and not t.get("hide") for c in t["clips"]})
        if name in TRANS_B:
            near = [s_ for s_ in starts if abs(s_ - pos) <= 0.7]
            if near:
                pos = min(near, key=lambda s_: abs(s_ - pos))
        else:
            cuts = [x for x in starts + ends if x > 0.05 and abs(x - (pos + dur / 2)) <= 0.7]
            if cuts:
                pos = max(0.0, min(cuts, key=lambda x: abs(x - (pos + dur / 2))) - dur / 2)
    cands = [t for t in p["tracks"] if t["kind"] == "f"]
    if track is not None and track in cands:
        cands.remove(track)
        cands.insert(0, track)
    tr = next((t for t in cands if tl_free(t, pos, dur)), None)
    if tr is None:
        tr = tl_add_track(p, "f")
    c = {"id": tl_id(p), "g": 0, "src": "", "media": "f", "in": 0.0, "dur": float(dur), "sd": 0.0, "pos": pos, "vol": 100, "vm": False,
         "fi": 0.0, "fo": 0.0, "x": 0.0, "y": 0.0, "sc": 100, "fx": tool, "fxn": name, "amt": ent[1], "amt2": ent[2], "colour": "Red", "zx": 50.0, "zy": 50.0}
    if tool == "text":
        st = TEXT_STYLES[name]
        c.update(text="Your text", zx=float(st[0]), zy=float(st[1]), colour="White")
    tr["clips"].append(c)
    return c


def _tl_slot(p, kind, pos, dur, prefer=None):
    """A track of this kind with room at pos (makes a new one if none has)."""
    cands = [t for t in p["tracks"] if t["kind"] == kind]
    if kind == "v":
        cands = cands[::-1]  # the bottom video track first
    if prefer is not None and prefer in cands:
        cands.remove(prefer)
        cands.insert(0, prefer)
    for t in cands:
        if kind == "a" and tl_is_paired(p, t) and t is not prefer:
            continue  # a video's own audio track is not a parking place for other sound
        if tl_free(t, pos, dur):
            return t
    return tl_add_track(p, kind)


def tl_add(p, src, info, pos=None, track=None):
    """Put a file on the timeline. Returns the new clip(s). Video with sound also adds a linked audio clip."""
    ext = Path(src).suffix.lower()
    media = "i" if (ext in IMAGE_EXT and not (ext == ".gif" and float(info.get("dur") or 0) > 0.2)) else ("v" if info.get("has_v") else "a")
    sd = 0.0 if media == "i" else float(info.get("dur") or 0)
    dur = 5.0 if media == "i" else sd
    if dur <= 0:
        raise ValueError(f"{Path(src).name} has no length (is it a valid media file?)")

    def mk(media_):
        return {"id": tl_id(p), "g": 0, "src": src, "media": media_, "in": 0.0, "dur": dur, "sd": sd, "pos": 0.0, "vol": 100, "vm": False,
                "fi": 0.0, "fo": 0.0, "x": 0.0, "y": 0.0, "sc": 100}
    kind = "a" if media == "a" else "v"
    if kind == "v":
        if track is not None and track["kind"] == "v":
            tr = track
        else:
            empty = [t for t in p["tracks"] if t["kind"] == "v" and not t["clips"]]
            tr = empty[0] if empty else tl_add_track(p, "v", pair=bool(media == "v" and info.get("has_a")))
        if pos is None:
            pos = tl_end(p) if track is None else tl_track_end(tr)
    else:
        tr = track if (track is not None and track["kind"] == "a") else None
        if pos is None:
            pos = tl_track_end(tr) if tr is not None else 0.0
    pos = max(0.0, pos)
    tr = _tl_slot(p, kind, pos, dur, tr)
    c = mk(media)
    c["pos"] = pos
    tr["clips"].append(c)
    out = [c]
    if media == "v" and info.get("has_a"):
        a = mk("a")
        a["pos"], a["g"], c["g"], c["vm"] = pos, c["id"], c["id"], True
        pa = tl_pair_audio(p, tr)
        if not tl_free(pa, pos, dur):  # cannot happen for a fresh pair, but never overlap
            pa = {"kind": "a", "name": _tl_name(p, "a"), "hide": False, "mute": False, "clips": []}
            p["tracks"].insert(p["tracks"].index(tr) + 1, pa)
        pa["clips"].append(a)
        out.append(a)
    return out


def tl_snap(p, t, ignore, thresh, playhead=None):
    best, bd = t, thresh
    pts = [0.0] + ([playhead] if playhead is not None else []) + [float(m_) for m_ in p.get("markers", [])]
    for tr in p["tracks"]:
        for c in tr["clips"]:
            if c["id"] not in ignore:
                pts += [c["pos"], c["pos"] + c["dur"]]
    for q in pts:
        if abs(q - t) < bd:
            best, bd = q, abs(q - t)
    return best


def tl_move(p, cid, newpos, newtrack=None):
    """Move a clip (and its linked partners) to newpos (seconds); newtrack = index of another track of the same kind for this clip.
    Returns True if it fitted (nothing changes otherwise)."""
    grp = tl_group(p, cid)
    ti, c = tl_find(p, cid)
    if c is None:
        return False
    d = newpos - c["pos"]
    d = max(d, -min(x["pos"] for x in grp))
    ids = {x["id"] for x in grp}
    plan = []
    ntr = p["tracks"][newtrack] if newtrack is not None else None
    made = None
    if ntr is not None and ntr["kind"] == p["tracks"][ti]["kind"] and ntr is not p["tracks"][ti] and c["media"] != "a" and any(x["media"] == "a" for x in grp if x is not c):
        made = tl_pair_audio(p, ntr, create=False) is None
        pa = tl_pair_audio(p, ntr)  # the video's sound follows it to the audio track under the new video track
    else:
        pa = None
    for x in grp:
        xt, _ = tl_find(p, x["id"])
        if x is c and ntr is not None and ntr["kind"] == p["tracks"][xt]["kind"]:
            dest = ntr
        elif pa is not None and x is not c and x["media"] == "a":
            dest = pa
        else:
            dest = p["tracks"][xt]
        if not tl_free(dest, x["pos"] + d, x["dur"], ids):
            if made:
                p["tracks"].remove(pa)
            return False
        plan.append((x, xt, dest))
    for x, xt, dest in plan:
        x["pos"] += d
        if dest is not p["tracks"][xt]:
            p["tracks"][xt]["clips"].remove(x)
            dest["clips"].append(x)
    return True


def tl_trim(p, cid, side, t):
    """Drag the left ('l') or right ('r') end of a clip to timeline time t (linked partners follow). Returns True if applied."""
    grp = tl_group(p, cid)
    ti, c = tl_find(p, cid)
    if c is None:
        return False
    ids = {x["id"] for x in grp}

    def room(x, left):  # how far this end can move outwards before the source runs out (timeline seconds)
        if x["media"] == "f":
            return 1e9
        sp = float(x.get("spd", 1.0) or 1.0)
        before = x["in"] / sp
        after = (x["sd"] - (x["in"] + x["dur"] * sp)) / sp if x.get("sd") else 1e9
        return (after if x.get("rev") else before) if left else (before if x.get("rev") else after)
    if side == "l":
        d = min(max(t - c["pos"], -min(room(x, True) for x in grp), -min(x["pos"] for x in grp)), c["dur"] - 0.1)
    else:
        d = max(min(t - (c["pos"] + c["dur"]), min(room(x, False) for x in grp)), 0.1 - c["dur"])
    plan = []
    for x in grp:
        xt, _ = tl_find(p, x["id"])
        sp = float(x.get("spd", 1.0) or 1.0)
        if side == "l":
            npos, ndur, nin = x["pos"] + d, x["dur"] - d, (x["in"] if x.get("rev") else x["in"] + d * sp)
        else:
            npos, ndur, nin = x["pos"], x["dur"] + d, (x["in"] - d * sp if x.get("rev") else x["in"])
        if not tl_free(p["tracks"][xt], npos, ndur, ids):
            return False
        plan.append((x, npos, ndur, max(0.0, nin)))
    for x, npos, ndur, nin in plan:
        x["pos"], x["dur"], x["in"] = npos, ndur, nin
    return True


def tl_split(p, t, only=None):
    """Cut at time t: the clips under t (or just the group of clip id 'only'). Returns how many clips were cut."""
    todo = []
    for tr in p["tracks"]:
        for c in tr["clips"]:
            if c["pos"] + 0.05 < t < c["pos"] + c["dur"] - 0.05:
                todo.append((tr, c))
    if only is not None:
        ids = {x["id"] for x in tl_group(p, only)}
        todo = [(tr, c) for tr, c in todo if c["id"] in ids]
    newg = {}
    for tr, c in todo:
        r = dict(c)
        r["id"] = tl_id(p)
        sp = float(c.get("spd", 1.0) or 1.0)
        if c.get("rev"):  # played backwards: the first part is the END of the source
            c["in"] = c["in"] + (c["dur"] - (t - c["pos"])) * sp
        else:
            r["in"] = c["in"] + (t - c["pos"]) * sp
        r["pos"], r["dur"] = t, c["pos"] + c["dur"] - t
        r["fi"], c["fo"] = 0.0, 0.0
        c["dur"] = t - c["pos"]
        if c.get("g"):
            newg.setdefault(c["g"], r["id"])
            r["g"] = newg[c["g"]]
        tr["clips"].append(r)
    return len(todo)


def tl_delete(p, cid):
    for x in tl_group(p, cid):
        for tr in p["tracks"]:
            if x in tr["clips"]:
                tr["clips"].remove(x)


def tl_ripple_delete(p, cid):
    """Delete a clip (and its linked sound) and slide the later clips on the same track(s) left to close the gap."""
    shifts = []
    for x in tl_group(p, cid):
        for tr in p["tracks"]:
            if x in tr["clips"]:
                shifts.append((tr, x["pos"] + x["dur"], x["dur"]))
    tl_delete(p, cid)
    for tr, end, gap in shifts:
        for c in tr["clips"]:
            if c["pos"] >= end - 1e-6:
                c["pos"] = max(0.0, c["pos"] - gap)
    return len(shifts)


def tl_cut_side(p, t, side, only=None):
    """Delete everything left ('l') or right ('r') of time t on the clip(s) under t (just the selected clip if only is given). Returns how many clips changed."""
    done, n = set(), 0
    for tr in p["tracks"]:
        for c in list(tr["clips"]):
            if c["id"] in done or (only is not None and c["id"] not in {x["id"] for x in tl_group(p, only)}):
                continue
            if c["pos"] + 0.05 < t < c["pos"] + c["dur"] - 0.05:
                done |= {x["id"] for x in tl_group(p, c["id"])}
                if tl_trim(p, c["id"], side, t):
                    n += 1
    return n


def tl_mark(p, t):
    """Add a marker at t, or remove the one that is already there. Returns 'added' or 'removed'."""
    ms = [float(m_) for m_ in p.get("markers", [])]
    near = [m_ for m_ in ms if abs(m_ - t) < 0.15]
    if near:
        p["markers"] = sorted(m_ for m_ in ms if m_ not in near)
        return "removed"
    p["markers"] = sorted(ms + [round(t, 3)])
    return "added"


@op("Combine", "timeline", "Timeline AV Studio (multi-track video, audio and effects)",
    [O("project", "Project", "text", ""), O("canvas", "Picture size", "choice", TL_CANVAS[0], TL_CANVAS)],
    tip="Lay clips on video and audio tracks, trim, split, fade and mix them, then export one video.")
def b_timeline(o, c):
    fx_scan_plugins()
    p = tl_parse(o.get("project") or "")
    p["canvas"] = o.get("canvas") or p.get("canvas") or TL_CANVAS[0]
    infos = {}
    for t in p["tracks"]:
        for cl in t["clips"]:
            if cl["media"] != "f" and cl["src"] not in infos:
                if not os.path.exists(cl["src"]):
                    raise ValueError(f"A clip's file is missing: {cl['src']}")
                infos[cl["src"]] = probe(cl["src"])
    first = next((infos[cl["src"]] for t in p["tracks"] if t["kind"] == "v" for cl in t["clips"]), None)
    args, fg, total, has_a = tl_graph(p, infos, tl_canvas(p, first))
    maps = ["-map", "[v]"] + (["-map", "[a]"] if has_a else [])
    return [job(args + ["-filter_complex", fg] + maps + ["-t", f"{total:.3f}"] + vcodec() + (AAC if has_a else []), c.out("_timeline" + ("_" + tl_canvas_tag(p) if tl_canvas_tag(p) else ""), ".mp4"), total)]


# Slideshow: images -> video, optional Ken Burns zoompan, optional music, crossfades between photos. Uses folder_one logic (several images = one video).
@op("Combine", "slideshow", "Photos to video (slideshow / Ken Burns)",
    [O("files", "More photos to add", "files"), O("secs", "Seconds per photo", "float", 4),
     O("fx", "Effect", "choice", "Slow zoom in", ["Slow zoom in", "Slow zoom out", "None (still)"]),
     O("size", "Video size", "choice", "1920x1080 landscape", ["1920x1080 landscape", "1080x1920 vertical", "1080x1080 square"]),
     O("tr", "Crossfade between photos (seconds, 0 = cut)", "float", 0.5), O("music", "Music (optional)", "file", ftype="audio")],
    kind="image", tip="Choose your photos with 'Add…' or 'Add folder…' below (the Input box can stay empty), or pick a folder with 'Whole folder'. Photos are used in name order.", folder_one=True)
def b_slideshow(o, c):
    imgs = [c.src] + list(o["files"])
    n = len(imgs)
    W, H = map(int, o["size"].split(" ")[0].split("x"))
    fps = 30
    sec, tr = float(o["secs"]), float(o["tr"])
    if tr >= sec:
        raise ValueError("The crossfade must be shorter than the time per photo.")
    frames = int(round((sec + tr) * fps)) if tr else int(round(sec * fps))
    args, fc = [], []
    for i, f in enumerate(imgs):
        args += ["-i", f]
        base = f"[{i}:v]scale={W * 2}:{H * 2}:force_original_aspect_ratio=increase,crop={W * 2}:{H * 2},"
        if o["fx"].startswith("Slow zoom in"):
            z = "min(zoom+0.0012,1.25)"
        elif o["fx"].startswith("Slow zoom out"):
            z = "if(eq(on,0),1.25,max(zoom-0.0012,1.0))"
        else:
            z = "1"
        fc.append(base + f"zoompan=z='{z}':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={W}x{H}:fps={fps},setsar=1,format=yuv420p[s{i}]")
    if n == 1:
        last = "s0"
    elif tr:
        prev = "s0"
        for k in range(1, n):
            lab = "v" if k == n - 1 else f"x{k}"
            fc.append(f"[{prev}][s{k}]xfade=transition=fade:duration={tr}:offset={k * sec:.3f}[{lab}]")
            prev = lab
        last = "v"
    else:
        fc.append("".join(f"[s{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=0[v]")
        last = "v"
    total = n * sec
    a = args
    maps = ["-map", f"[{last}]"]
    if o["music"]:
        a = args + ["-stream_loop", "-1", "-i", o["music"]]
        maps += ["-map", f"{n}:a"]
    tail = vcodec() + (AAC + ["-shortest"] if o["music"] else [])
    a += ["-filter_complex", ";".join(fc)] + maps + ["-t", f"{total:.3f}"] + tail
    return [job(a, c.out("_slideshow", ".mp4"), total)]


# ======================= CATEGORY: TEXT & SUBTITLES =======================
# =========================================================================== TEXT & SUBTITLES
# Escaping helpers: ffmpeg filter strings treat : \\ ' % specially, and Windows paths contain drive colons - these make paths/text safe inside -vf.
def esc_path(p):
    p = str(p).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
    return "'" + p + "'"


def esc_text(t):
    return t.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\u2019").replace("%", "\\%")


# Pick a font file that exists on this OS (Windows Arial, else common Linux paths) for drawtext.
def fontfile():
    for p in (r"C:\Windows\Fonts\arial.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/System/Library/Fonts/Supplemental/Arial.ttf"):
        if os.path.exists(p):
            return esc_path(p)
    return None


def fontfile_bold():
    for p in (r"C:\Windows\Fonts\arialbd.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf"):
        if os.path.exists(p):
            return esc_path(p)
    return fontfile()


# Burn captions into the picture with the subtitles filter.
@op("Text & Subtitles", "burnsubs", "Burn in captions (SRT / ASS)",
    [O("sub", "Subtitle file (.srt / .ass)", "file", ftype="sub"), O("size", "Font size", "int", 24),
     O("pos", "Position", "choice", "Bottom", ["Bottom", "Middle", "Top"]), O("outline", "Outline thickness", "int", 2)])
def b_burn(o, c):
    if not o["sub"]:
        raise ValueError("Choose a subtitle file.")
    al = {"Bottom": 2, "Middle": 5, "Top": 8}[o["pos"]]
    st = f"FontSize={o['size']},Outline={o['outline']},Alignment={al}"
    vf = f"subtitles={esc_path(o['sub'])}:force_style='{st}'"
    return [job(["-i", c.src, "-vf", vf] + vcodec() + ["-c:a", "copy"], c.out("_captioned", ".mp4"), c.dur)]


# Add subtitles as a separate (switchable) track, with language tag.
@op("Text & Subtitles", "addsubs", "Add a soft subtitle track (can be turned off)",
    [O("sub", "Subtitle file (.srt)", "file", ftype="sub"), O("lang", "Language code (eng, urd, pan...)", default="eng")])
def b_addsubs(o, c):
    if not o["sub"]:
        raise ValueError("Choose a subtitle file.")
    mkv = c.ext == ".mkv"
    codec = "srt" if mkv else "mov_text"
    return [job(["-i", c.src, "-i", o["sub"], "-map", "0", "-map", "1", "-c", "copy", "-c:s", codec, "-metadata:s:s:0", f"language={o['lang']}"],
                c.out("_subs", ".mkv" if mkv else ".mp4"), c.dur)]


# Extract the Nth subtitle track to a file.
@op("Text & Subtitles", "extractsubs", "Extract subtitles from a video",
    [O("fmt", "Save as", "choice", "srt", ["srt", "ass", "vtt"]), O("track", "Subtitle track number (1 = first)", "int", 1)])
def b_extractsubs(o, c):
    return [job(["-i", c.src, "-map", f"0:s:{int(o['track']) - 1}"], c.out("_subs", "." + o["fmt"]), 0)]


# Convert between SRT / ASS / VTT.
@op("Text & Subtitles", "convsubs", "Convert subtitle file format",
    [O("fmt", "Convert to", "choice", "srt", ["srt", "ass", "vtt"])], kind="sub", tip="Select a subtitle file (.srt, .ass, .vtt) at the top first.")
def b_convsubs(o, c):
    return [job(["-i", c.src], c.out("_conv", "." + o["fmt"]), 0)]


# Maps a position name ('Lower third', 'Top-right'...) to drawtext x/y expressions. _TPOS lists the names.
def _textpos(pos, size):
    m = max(20, int(size) // 2)
    return {"Top": ("(w-text_w)/2", f"{m}"), "Middle": ("(w-text_w)/2", "(h-text_h)/2"), "Bottom": ("(w-text_w)/2", f"h-text_h-{m}"),
            "Top-left": (f"{m}", f"{m}"), "Top-right": (f"w-text_w-{m}", f"{m}"), "Bottom-left": (f"{m}", f"h-text_h-{m}"),
            "Bottom-right": (f"w-text_w-{m}", f"h-text_h-{m}"), "Lower third": ("w*0.05", "h*0.78")}[pos]


_TPOS = ["Bottom", "Middle", "Top", "Lower third", "Top-left", "Top-right", "Bottom-left", "Bottom-right"]


# Shared drawtext builder for the title and timer ops: font, size, colour, optional dark box and outline, enable='between(t,a,b)' for show/hide times.
def _drawtext(c, text, o, suffix):
    ff = fontfile()
    x, y = _textpos(o["pos"], o["size"])
    parts = [f"text='{text}'", f"fontsize={o['size']}", f"fontcolor={o['color']}", f"x={x}", f"y={y}"]
    if ff:
        parts.insert(0, f"fontfile={ff}")
    if o.get("box"):
        parts += ["box=1", "boxcolor=black@0.55", "boxborderw=14"]
    else:
        parts += ["borderw=2", "bordercolor=black"]
    if o.get("end"):
        parts.append(f"enable='between(t,{tsec(o.get('start', '0'))},{tsec(o['end'])})'")
    elif o.get("start") and tsec(o["start"]) > 0:
        parts.append(f"enable='gte(t,{tsec(o['start'])})'")
    return [job(["-i", c.src, "-vf", "drawtext=" + ":".join(parts)] + vcodec() + ["-c:a", "copy"], c.out(suffix, ".mp4"), c.dur)]


# Title / lower-third text.
@op("Text & Subtitles", "drawtext", "Add a title / lower third",
    [O("text", "Text", default="My Title"), O("pos", "Position", "choice", "Bottom", _TPOS), O("size", "Font size", "int", 56),
     O("color", "Colour", default="white"), O("box", "Dark box behind the text", "bool", True),
     O("start", "Show from (seconds)", default="0"), O("end", "Hide at (blank = until the end)", default="")])
def b_drawtext(o, c):
    if not o["text"]:
        raise ValueError("Type some text.")
    return _drawtext(c, esc_text(o["text"]), o, "_title")


# Timer / countdown using drawtext's %{eif:...} time expressions.
@op("Text & Subtitles", "timer", "Add a timer / countdown",
    [O("mode", "Type", "choice", "Count up from 0", ["Count up from 0", "Count down from…"]), O("from", "Countdown from (seconds)", "int", 60),
     O("pos", "Position", "choice", "Top-right", _TPOS), O("size", "Font size", "int", 56), O("color", "Colour", default="white"),
     O("box", "Dark box behind the text", "bool", True)])
def b_timer(o, c):
    if o["mode"].startswith("Count up"):
        text = "%{pts\\:hms}"
    else:
        text = "%{eif\\:trunc(max(0\\," + str(int(o["from"])) + "-t))\\:d}"
    return _drawtext(c, text, o, "_timer")


# ======================= CATEGORY: EFFECTS & COLOUR =======================
# =========================================================================== EFFECTS & COLOUR
# Shared helper: run a simple video-filter chain and keep audio via stream copy.
def _vf(c, suffix, vf):
    a = ["-i", c.src, "-vf", vf] + vcodec()
    a += ["-c:a", "copy"] if c.has_a else []
    return [job(a, c.out(suffix, ".mp4"), c.dur)]


# Brightness / contrast / saturation / gamma via the eq filter.
@op("Effects & Colour", "colour", "Colour correction (brightness, contrast…)",
    [O("b", "Brightness (-0.5 to 0.5)", "float", 0.05), O("c", "Contrast (0.5 to 2)", "float", 1.1),
     O("s", "Saturation (0 to 3)", "float", 1.2), O("g", "Gamma (0.5 to 2)", "float", 1.0)])
def b_colour(o, c):
    return _vf(c, "_graded", f"eq=brightness={o['b']}:contrast={o['c']}:saturation={o['s']}:gamma={o['g']}")


# Apply a .cube 3D LUT (lut3d).
@op("Effects & Colour", "lut", "Apply a LUT (.cube colour preset)", [O("lut", "LUT file (.cube)", "file", ftype="lut")])
def b_lut(o, c):
    if not o["lut"]:
        raise ValueError("Choose a .cube LUT file.")
    return _vf(c, "_lut", f"lut3d=file={esc_path(o['lut'])}")


# ---------------------------------------------------------------------------------------------------------------------------------
# Effects library: four tools (Looks, Colour grading, Stylise, Fix-ups), each a list of effects picked from a drop-down. Every effect has a
# Strength (0-100) and sometimes a Second setting (0-100); each can be limited to part of the video with Start / End (drawn on the film strip).
# An effect is a function (a, b, w, h, target) -> ffmpeg filter graph text using {i} for its input picture and {o} for its output, where
# a and b are the two settings as 0-1 fractions (0.5 = the middle). Effects that only add detail (grain, glow...) keep the picture size.
def _lin(chain):
    return "{i}" + chain + "{o}"


def _glowfx(a, b, w, h, tg):
    return ("{i}split=2[g1][g2];[g2]gblur=sigma=%.1f[g3];[g1][g3]blend=all_mode=screen:all_opacity=%.2f{o}" % (6 + 40 * b, 0.25 + 0.75 * a))


FX_COLOURS = {"Red": "0xE03030", "Orange": "0xF08A20", "Yellow": "0xF0D820", "Green": "0x30B050", "Cyan": "0x20C8D8", "Blue": "0x2050E0", "Purple": "0x8030D0", "Pink": "0xF060A8"}


def _shake(a, b, w, h, tg):
    z = 1.0 + 0.04 + 0.08 * a
    ev = 6 + 30 * b
    return _lin("scale=%d:%d,crop=%d:%d:x='(iw-%d)/2+(iw-%d)/2*sin(t*%.1f)':y='(ih-%d)/2+(ih-%d)/2*cos(t*%.1f)'" % (
        2 * round(w * z / 2), 2 * round(h * z / 2), w, h, w, w, ev, h, h, ev * 1.17))


def _mirror(vertical):
    def f(a, b, w, h, tg):
        if vertical:
            return ("{i}split=2[m1][m2];[m1]crop=iw:ih/2:0:0[m3];[m2]crop=iw:ih/2:0:0,vflip[m4];[m3][m4]vstack{o}")
        return ("{i}split=2[m1][m2];[m1]crop=iw/2:ih:0:0[m3];[m2]crop=iw/2:ih:0:0,hflip[m4];[m3][m4]hstack{o}")
    return f


def _cartoon(a, b, w, h, tg):
    lv = max(3, int(round(10 - 6 * b)))
    st = 256 // lv
    return ("{i}split=2[c1][c2];[c1]bilateral=sigmaS=%.0f:sigmaR=0.25,format=rgb24,lutrgb=r='floor(val/%d)*%d':g='floor(val/%d)*%d':b='floor(val/%d)*%d'[c3];"
            "[c2]format=gray,edgedetect=low=%.2f:high=%.2f,negate,format=rgb24[c4];[c3][c4]blend=all_mode=multiply:all_opacity=%.2f,format=yuv420p{o}"
            % (4 + 12 * a, st, st, st, st, st, st, 0.12 - 0.08 * a, 0.3 - 0.15 * a, 0.6 + 0.4 * a))


def _emboss(a, b, w, h, tg):
    k = "-2 -1 0 -1 1 1 0 1 2"
    return _lin("format=gray,convolution='%s:%s:%s:%s':0bias=128:1bias=128:2bias=128:3bias=128,format=yuv420p" % (k, k, k, k))


def _posterize(a, b, w, h, tg):
    lv = max(2, int(round(12 - 10 * a)))
    st = 256 // lv
    return _lin("format=rgb24,lutrgb=r='floor(val/%d)*%d':g='floor(val/%d)*%d':b='floor(val/%d)*%d',format=yuv420p" % (st, st, st, st, st, st))


def _keepcolour(a, b, w, h, tg):
    return _lin("colorhold=color=%s:similarity=%.2f:blend=%.2f" % (FX_COLOURS.get(tg, "0xE03030"), 0.08 + 0.5 * a, 0.05 + 0.3 * b))


def _zoomfx(zin):
    """Slow zoom in / out over the length of the clip on the Timeline. p is the progress 0..1 as an ffmpeg expression (stretch the clip = slower zoom)."""
    def f(a, b, w, h, tg, p="0.5", zx=0.5, zy=0.5):
        q = p if zin else "(1-%s)" % p
        z = "(1+%.3f*%s)" % (1.5 * a, q)
        # the view moves from the middle of the picture towards the chosen spot (zx, zy = 0..1) as it zooms, and never leaves the picture
        cx = "max(0,min(iw-ow,iw*(0.5+(%.4f-0.5)*%s)-ow/2))" % (zx, q)
        cy = "max(0,min(ih-oh,ih*(0.5+(%.4f-0.5)*%s)-oh/2))" % (zy, q)
        return ("{i}scale=w='2*trunc(iw*%s/2)':h='2*trunc(ih*%s/2)':eval=frame:flags=bilinear,crop=%d:%d:x='%s':y='%s'{o}" % (z, z, w, h, cx, cy))
    return f


FX = {
    "looks": [
        ("VHS tape", 50, 50, lambda a, b, w, h, tg: _lin("gblur=sigma=%.2f,chromashift=crh=%d:cbh=%d,noise=alls=%d:allf=t,eq=saturation=%.2f:contrast=1.05,format=yuv420p" % (0.4 + 1.4 * a, -2 - 8 * a, 2 + 8 * a, 4 + 30 * a, 1.1 + 0.4 * a))),
        ("Old film (flicker and dust)", 50, 50, lambda a, b, w, h, tg: _lin("colorchannelmixer=.393:.769:.189:0:.349:.686:.168:0:.272:.534:.131,noise=alls=%d:allf=t,eq=brightness='%.3f*sin(t*47)':eval=frame,vignette=angle=PI/5,format=yuv420p" % (8 + 40 * a, 0.02 + 0.06 * b))),
        ("Glitch (2nd = how often)", 50, 50, lambda a, b, w, h, tg: _lin("rgbashift=rh=%d:bh=%d:gv=%d:edge=wrap:enable='lt(mod(t,%.1f),0.18)',noise=alls=%d:allf=t:enable='lt(mod(t,%.1f),0.18)'" % (-4 - 20 * a, 4 + 20 * a, 2 + 8 * a, 0.8 + 3 * (1 - b), 10 + 40 * a, 0.8 + 3 * (1 - b)))),
        ("Film grain", 40, 50, lambda a, b, w, h, tg: _lin("noise=alls=%d:allf=t+u" % (5 + 55 * a))),
        ("CRT scan lines", 50, 50, lambda a, b, w, h, tg: _lin("gblur=sigma=0.6,drawgrid=w=iw:h=%d:t=1:c=black@%.2f,eq=saturation=1.2:contrast=1.1" % (3 + round(4 * b), 0.1 + 0.5 * a))),
        ("Camera shake (2nd = speed)", 40, 50, _shake),
        ("Cinematic teal and orange", 50, 50, lambda a, b, w, h, tg: _lin("colorbalance=rs=%.2f:bs=%.2f:rh=%.2f:gh=%.2f:bh=%.2f,eq=contrast=%.2f:saturation=%.2f" % (-0.25 * a, 0.3 * a, 0.3 * a, 0.05 * a, -0.3 * a, 1 + 0.25 * a, 1 + 0.2 * a))),
        ("Warm faded vintage", 50, 50, lambda a, b, w, h, tg: _lin("curves=all='0/%.2f 1/%.2f',colorbalance=rm=%.2f:bm=%.2f,eq=saturation=%.2f" % (0.08 * a, 1 - 0.06 * a, 0.12 * a, -0.12 * a, 1 - 0.25 * a))),
        ("Cyberpunk neon", 50, 50, lambda a, b, w, h, tg: _lin("colorbalance=rs=%.2f:bs=%.2f:rh=%.2f:bh=%.2f:gh=%.2f,eq=contrast=1.15:saturation=%.2f" % (0.2 * a, 0.3 * a, 0.15 * a, 0.2 * a, -0.1 * a, 1 + 0.6 * a))),
        ("Film noir (black and white, grainy)", 50, 40, lambda a, b, w, h, tg: _lin("hue=s=0,eq=contrast=%.2f:brightness=-0.03,noise=alls=%d:allf=t,vignette=angle=PI/4,format=yuv420p" % (1.2 + 0.6 * a, 5 + 25 * b))),
        ("Flash / strobe (2nd = speed)", 40, 50, lambda a, b, w, h, tg: _lin("eq=brightness='if(lt(mod(t,%.2f),0.06),%.2f,0)':eval=frame" % (1.4 - 1.1 * b, 0.15 + 0.6 * a))),
        ("Dreamy glow (2nd = spread)", 50, 50, _glowfx),
    ],
    "grade": [
        ("Warmth (low = cool, high = warm)", 60, 50, lambda a, b, w, h, tg: _lin("colortemperature=temperature=%d" % (6500 + (a - 0.5) * 7000))),
        ("Tint (low = green, high = magenta)", 50, 50, lambda a, b, w, h, tg: _lin("colorbalance=gs=%.2f:gm=%.2f:gh=%.2f" % (-(a - 0.5) * 0.6, -(a - 0.5) * 0.6, -(a - 0.5) * 0.6))),
        ("Vibrance (low = muted, high = vivid)", 65, 50, lambda a, b, w, h, tg: _lin("vibrance=intensity=%.2f" % ((a - 0.5) * 4))),
        ("Exposure (low = darker, high = brighter)", 55, 50, lambda a, b, w, h, tg: _lin("exposure=exposure=%.2f" % ((a - 0.5) * 4))),
        ("Lift shadows (show detail in the dark)", 50, 50, lambda a, b, w, h, tg: _lin("curves=all='0/0 0.25/%.2f 1/1'" % (0.25 + 0.3 * a))),
        ("Recover highlights (tame the bright)", 50, 50, lambda a, b, w, h, tg: _lin("curves=all='0/0 0.75/%.2f 1/1'" % (0.75 - 0.22 * a))),
        ("Contrast curve (punchier)", 50, 50, lambda a, b, w, h, tg: _lin("curves=all='0/0 0.25/%.2f 0.75/%.2f 1/1'" % (0.25 - 0.12 * a, 0.75 + 0.12 * a))),
        ("Hue shift (rotate the colours)", 25, 50, lambda a, b, w, h, tg: _lin("hue=h=%d" % (a * 360))),
        ("Keep one colour, rest black and white", 40, 40, _keepcolour),
        ("Auto white balance", 50, 50, lambda a, b, w, h, tg: _lin("grayworld")),
        ("Auto levels (use the full range)", 80, 50, lambda a, b, w, h, tg: _lin("normalize=strength=%.2f" % a)),
        ("Equalise contrast", 50, 50, lambda a, b, w, h, tg: _lin("histeq=strength=%.2f:intensity=%.2f" % (0.2 + 0.8 * a, 0.1 + 0.3 * b))),
        ("Fade the colour (low = a little)", 40, 50, lambda a, b, w, h, tg: _lin("eq=saturation=%.2f" % (1 - a))),
        ("Negative (invert colours)", 50, 50, lambda a, b, w, h, tg: _lin("negate")),
        ("Swap red and blue", 50, 50, lambda a, b, w, h, tg: _lin("colorchannelmixer=rr=0:rb=1:br=1:bb=0")),
    ],
    "stylise": [
        ("Cartoon (2nd = flatness)", 50, 40, _cartoon),
        ("Pencil sketch", 50, 50, lambda a, b, w, h, tg: _lin("format=gray,edgedetect=low=%.2f:high=%.2f,negate,format=yuv420p" % (0.1 - 0.07 * a, 0.3 - 0.15 * a))),
        ("Emboss", 50, 50, _emboss),
        ("Posterize (fewer colours)", 50, 50, _posterize),
        ("Painting (smooth and flat)", 50, 50, lambda a, b, w, h, tg: _lin("bilateral=sigmaS=%.0f:sigmaR=0.3,bilateral=sigmaS=%.0f:sigmaR=0.3" % (6 + 12 * a, 6 + 12 * a))),
        ("Edge glow", 50, 50, lambda a, b, w, h, tg: _lin("edgedetect=mode=colormix:high=%.2f,eq=brightness=%.2f:saturation=2" % (0.3 - 0.2 * a, 0.02 * a))),
        ("RGB split (2nd = direction)", 40, 50, lambda a, b, w, h, tg: _lin("rgbashift=rh=%d:bh=%d:rv=%d:bv=%d:edge=smear" % (-2 - 20 * a, 2 + 20 * a, round((b - 0.5) * 24), round((0.5 - b) * 24)))),
        ("Mirror (left half copied to the right)", 50, 50, _mirror(False)),
        ("Mirror (top half copied to the bottom)", 50, 50, _mirror(True)),
        ("Black and white threshold", 50, 50, lambda a, b, w, h, tg: _lin("format=gray,lutyuv=y='if(gt(val,%d),255,0)',format=yuv420p" % (40 + 180 * a))),
        ("Thermal camera", 50, 50, lambda a, b, w, h, tg: _lin("format=gray,pseudocolor=preset=heat,format=yuv420p")),
    ],
    "fixups": [
        ("Remove banding (smooth gradients)", 50, 50, lambda a, b, w, h, tg: _lin("deband=1thr=%.3f:2thr=%.3f:3thr=%.3f:range=%d:blur=1" % (0.01 + 0.05 * a, 0.01 + 0.05 * a, 0.01 + 0.05 * a, 8 + 40 * b))),
        ("Remove flicker (steady brightness)", 50, 50, lambda a, b, w, h, tg: _lin("deflicker=size=%d:mode=pm" % (3 + round(17 * a)))),
        ("Fix lens distortion (low = barrel, high = pincushion)", 50, 50, lambda a, b, w, h, tg: _lin("lenscorrection=k1=%.3f:k2=%.3f" % ((a - 0.5) * 0.8, (a - 0.5) * 0.4))),
        ("Brighten a dark video", 50, 50, lambda a, b, w, h, tg: _lin("eq=gamma=%.2f:brightness=%.3f,curves=all='0/0 0.3/%.2f 1/1'" % (1 + 1.2 * a, 0.04 * a, 0.3 + 0.2 * a))),
        ("Fix a colour cast (auto)", 50, 50, lambda a, b, w, h, tg: _lin("grayworld")),
        ("Fix washed-out footage", 60, 50, lambda a, b, w, h, tg: _lin("normalize=strength=%.2f,eq=saturation=%.2f:contrast=%.2f" % (a, 1 + 0.3 * a, 1 + 0.15 * a))),
        ("Reduce haze", 50, 50, lambda a, b, w, h, tg: _lin("curves=all='0/0 0.3/%.2f 1/1',eq=saturation=%.2f,unsharp=5:5:%.2f" % (0.3 - 0.12 * a, 1 + 0.35 * a, 0.3 + 0.8 * b))),
        ("Soften skin (smooth but keep edges)", 40, 50, lambda a, b, w, h, tg: _lin("bilateral=sigmaS=%.0f:sigmaR=%.2f" % (4 + 14 * a, 0.1 + 0.3 * b))),
        ("Tame shaky small jitter (blend frames)", 40, 50, lambda a, b, w, h, tg: _lin("tmix=frames=%d" % (2 + round(4 * a)))),
        ("Remove a logo or mark (set the area below)", 50, 50, None),  # needs the Area box, see fx_graph
    ],
}
FX["motion"] = [("Slow zoom in (stretch the clip = slower)", 50, 50, _zoomfx(True)), ("Slow zoom out (stretch the clip = slower)", 50, 50, _zoomfx(False))]


def _tdip(white):
    """Dip to black / white around a cut: the picture goes dark (or bright) in the middle of the transition and comes back. p = progress 0..1."""
    def f(a, b, w, h, tg, p="0.5", zx=0.5, zy=0.5):
        k = "min(1,2*(1-abs(2*(%s)-1)))" % p
        if white:
            return "{i}eq=brightness='%s':saturation='1-%s':eval=frame{o}" % (k, k)
        return "{i}eq=brightness='-%s':saturation='1-%s':eval=frame{o}" % (k, k)
    return f


def _tflash(a, b, w, h, tg, p="0.5", zx=0.5, zy=0.5):
    k = "min(1,3*(1-abs(2*(%s)-1)))" % p
    return "{i}eq=brightness='%s':contrast='1+%s*0.6':saturation='1-%s*0.7':eval=frame{o}" % (k, k, k)


def _tpic(graph):
    """A picture of what an entrance transition looks like, for its card only (the real work is done in tl_graph)."""
    def f(a, b, w, h, tg, p="0.5", zx=0.5, zy=0.5):
        return graph
    return f


# Transitions: the first group changes how the NEXT clip comes in (tl_graph); the last three are pure effects on the picture at the cut.
TRANS_B = {"Crossfade (the next clip fades in)": "fade", "Slide from left": "left", "Slide from right": "right",
           "Slide from top": "top", "Slide from bottom": "bottom", "Zoom in (the next clip pops in)": "zoom"}
FX["trans"] = [
    ("Crossfade (the next clip fades in)", 50, 50, _tpic("{i}split[ta][tb];[tb]hflip[tc];[ta][tc]blend=all_expr='A*0.5+B*0.5'{o}")),
    ("Slide from left", 50, 50, _tpic("{i}drawbox=x=0:y=0:w=iw*0.45:h=ih:color=black@0.6:t=fill{o}")),
    ("Slide from right", 50, 50, _tpic("{i}drawbox=x=iw*0.55:y=0:w=iw*0.45:h=ih:color=black@0.6:t=fill{o}")),
    ("Slide from top", 50, 50, _tpic("{i}drawbox=x=0:y=0:w=iw:h=ih*0.45:color=black@0.6:t=fill{o}")),
    ("Slide from bottom", 50, 50, _tpic("{i}drawbox=x=0:y=ih*0.55:w=iw:h=ih*0.45:color=black@0.6:t=fill{o}")),
    ("Zoom in (the next clip pops in)", 50, 50, _tpic("{i}scale=iw*0.6:ih*0.6,pad=iw/0.6:ih/0.6:(ow-iw)/2:(oh-ih)/2:black{o}")),
    ("Dip to black", 50, 50, _tdip(False)),
    ("Dip to white", 50, 50, _tdip(True)),
    ("Flash", 50, 50, _tflash),
]
TEXT_COLOURS = {"White": "white", "Black": "black", "Yellow": "0xF8E020", "Red": "0xE03030", "Orange": "0xF08A20", "Green": "0x30C060",
                "Cyan": "0x20D0E0", "Blue": "0x3070F0", "Pink": "0xF070B0"}


def _textfx(size, box, bold=True, outline=2):
    """A text style for the Timeline's Text tab. Size (Strength) is a share of the picture height; Extra = fade in/out time; the Across/Down sliders place the middle of the text."""
    def f(a, b, w, h, tg, p="0.5", zx=0.5, zy=0.5, dur=None, text="Your text", pos=None):
        fs = max(10, int(h * (size * (0.4 + 1.2 * a))))
        est = len(text or " ") * fs * 0.58 + (fs * 0.66 if box else 0)  # long lines shrink to fit the picture width
        if est > 0.92 * w:
            fs = max(10, int(fs * 0.92 * w / est))
        ff = fontfile_bold() if bold else fontfile()
        parts = []
        if ff:
            parts.append("fontfile=" + ff)
        parts += ["text='%s'" % (text or " ").replace("\\", "/").replace("'", "\u2019").replace(":", "\\:").replace("%", "\\\\%"), "fontsize=%d" % fs, "fontcolor=%s" % TEXT_COLOURS.get(tg, "white"),
                  "x='max(0,min(w-text_w,w*%.4f-text_w/2))'" % zx, "y='max(0,min(h-text_h,h*%.4f-text_h/2))'" % zy]
        if box:
            parts += ["box=1", "boxcolor=black@0.6", "boxborderw=%d" % max(6, fs // 3)]
        else:
            parts += ["borderw=%d" % max(1, round(fs * 0.06 * outline / 2)), "bordercolor=black@0.85", "shadowx=2", "shadowy=2", "shadowcolor=black@0.5"]
        if pos is not None and dur:
            fr = 1.5 * b  # fade length in seconds (the Extra slider)
            if fr > 0.04:
                fr = min(fr, dur / 2)
                parts.append("alpha='min(1,min((t-%.3f)/%.3f,(%.3f-t)/%.3f))'" % (pos, fr, pos + dur, fr))
            parts.append("enable='between(t,%.3f,%.3f)'" % (pos, pos + dur))
        return "{i}drawtext=" + ":".join(parts) + "{o}"
    return f


# name -> (default position across %, down %, default strength, default fade 0..100)
TEXT_STYLES = {
    "Title (big, centred)": (50, 45, 60, 25, _textfx(0.085, False)),
    "Lower third (name bar)": (30, 84, 35, 25, _textfx(0.05, True, True)),
    "Caption (bottom, boxed)": (50, 90, 35, 0, _textfx(0.05, True, False)),
    "Big shout (huge, outlined)": (50, 50, 90, 0, _textfx(0.11, False, True, 3)),
    "Top banner": (50, 9, 40, 25, _textfx(0.05, True, True)),
    "Plain text (small, outlined)": (50, 50, 30, 0, _textfx(0.05, False, False)),
}
FX["text"] = [(n, v[2], v[3], v[4]) for n, v in TEXT_STYLES.items()]
FX_TOOLS = {"looks": ("Looks (VHS, old film, glitch, grain...)", "Effects & Colour"), "grade": ("Colour grading", "Effects & Colour"),
            "stylise": ("Stylise (cartoon, sketch, glow...)", "Effects & Colour"), "fixups": ("Fix-ups (banding, flicker, lens, haze...)", "Effects & Colour")}


def fx_names(tool):
    return [e[0] for e in FX[tool]]


def fx_graph(tool, o, w, h, dur=None):
    """The ffmpeg -filter_complex text (ending in [v]) for the chosen effect, limited to Start-End if given. Raises ValueError for bad input."""
    ent = next((e for e in FX[tool] if e[0] == o.get("effect")), None)
    if ent is None:
        raise ValueError("Pick an effect.")
    a = min(100, max(0, float(o.get("amt", ent[1])))) / 100.0
    b = min(100, max(0, float(o.get("amt2", ent[2])))) / 100.0
    t0 = tsec(o["start"]) if str(o.get("start") or "").strip() else 0.0
    t1 = tsec(o["end"]) if str(o.get("end") or "").strip() else None
    if t1 is not None and t1 <= t0:
        raise ValueError("The end time must be after the start time.")
    slack = float(o.get("__slack") or 0)
    if slack:
        t0, t1 = max(0.0, t0 - slack), (None if t1 is None else t1 + slack)
    if ent[3] is None:  # logo remover: one or more boxes "x y width height [@ from-to]" separated by ";" (a box without times uses Start/End)
        chain = []
        for part in re.split(r"[;\n]+", str(o.get("area") or "")):
            if not part.strip():
                continue
            geo, _, tm = part.partition("@")
            try:
                x, y, ww, hh = [float(p_) for p_ in geo.replace("%", " ").replace(",", " ").split()[:4]]
                if ww <= 0 or hh <= 0:
                    raise ValueError
                b0, b1 = t0, t1
                if tm.strip():
                    l_, _, r_ = tm.partition("-")
                    b0 = tsec(l_.strip()) if l_.strip() else 0.0
                    b1 = tsec(r_.strip()) if r_.strip() else None
            except (ValueError, TypeError):
                raise ValueError("Type each area to remove as: x y width height, in percent of the picture (for example 80 4 16 10). "
                                 "Add @ from-to for the seconds it is there, and separate several areas with ;")
            px, py = max(1, round(x / 100 * w)), max(1, round(y / 100 * h))
            pw_, ph_ = max(2, min(w - px - 1, round(ww / 100 * w))), max(2, min(h - py - 1, round(hh / 100 * h)))
            if slack:  # the live preview picture may sit a hair outside the times, so it is shown a little early / late
                b0, b1 = max(0.0, b0 - slack), (None if b1 is None else b1 + slack)
            en = "" if (b0 <= 0 and b1 is None) else (":enable='gte(t,%.3f)'" % b0 if b1 is None else ":enable='between(t,%.3f,%.3f)'" % (b0, b1))
            chain.append("delogo=x=%d:y=%d:w=%d:h=%d%s" % (px, py, pw_, ph_, en))
        if not chain:
            raise ValueError("Draw a box over the logo first.")
        return "[0:v]" + ",".join(chain) + "[v]"
    else:
        g = ent[3](a, b, w, h, str(o.get("colour") or "Red"))
    if t0 <= 0 and t1 is None:
        return g.replace("{i}", "[0:v]").replace("{o}", "[v]")
    en = "gte(t,%.3f)" % t0 if t1 is None else "between(t,%.3f,%.3f)" % (t0, t1)
    return "[0:v]split=2[fxb][fxi];" + g.replace("{i}", "[fxi]").replace("{o}", "[fxo]") + ";[fxb][fxo]overlay=enable='%s':shortest=0:format=auto[v]" % en


def logo_times(area, start, end, dur):
    """[(from, to)] in seconds for each logo box in the Area text, in order (a box without times takes the Start / End boxes)."""
    def one(v):
        v = str(v or "").strip()
        return tsec(v) if v else None
    try:
        g0, g1 = one(start) or 0.0, one(end)
    except (ValueError, TypeError):
        g0, g1 = 0.0, None
    out = []
    for part in re.split(r"[;\n]+", str(area or "")):
        geo, _, tm = part.partition("@")
        if len(geo.replace("%", " ").replace(",", " ").split()) < 4:
            continue
        a, b = g0, g1
        try:
            if tm.strip():
                l_, _, r_ = tm.partition("-")
                a, b = one(l_) or 0.0, one(r_)
        except (ValueError, TypeError):
            pass
        out.append((a, dur if b is None else min(b, dur)))
    return out


def fx_apply_frame(raw, w, h, tool, name, amt=None, amt2=None, colour="Red", prog=0.7, zx=50, zy=50, text=None):
    """Run ONE picture (raw BGR bytes, w x h) through a colour/effect tool with ffmpeg. -> raw BGR bytes of the same size (w and h are made even), or None."""
    ent = next((e for e in FX.get(tool, []) if e[0] == name and e[3] is not None), None)
    if ent is None:
        return None
    w2, h2 = w // 2 * 2, h // 2 * 2
    if w2 < 16 or h2 < 16:
        return None
    if (w2, h2) != (w, h):
        import numpy as np
        raw = np.frombuffer(raw, np.uint8).reshape(h, w, 3)[:h2, :w2].tobytes()
    a = min(100, max(0, float(ent[1] if amt is None else amt))) / 100.0
    b = min(100, max(0, float(ent[2] if amt2 is None else amt2))) / 100.0
    if tool == "text":
        g = ent[3](a, b, w2, h2, str(colour or "White"), zx=zx / 100.0, zy=zy / 100.0, text=text if text else "Your text")
    elif tool in ("motion", "trans"):
        g = ent[3](a, b, w2, h2, str(colour or "Red"), p="%.3f" % min(max(prog, 0.0), 1.0), zx=zx / 100.0, zy=zy / 100.0)
    else:
        g = ent[3](a, b, w2, h2, str(colour or "Red"))
    g = g.replace("{i}", "[0:v]").replace("{o}", "[fxout]")
    try:
        r = subprocess.run([FFMPEG, "-hide_banner", "-nostdin", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w2}x{h2}", "-framerate", "30",
                            "-i", "-", "-filter_complex", g, "-map", "[fxout]", "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
                           input=raw, capture_output=True, creationflags=NO_WINDOW, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 and len(r.stdout) == w2 * h2 * 3 else None


FX_PLUGIN_DIR = DATA_DIR / "Effects"


def fx_scan_plugins():
    """Plug-in effects: every .cube / .3dl colour look (LUT) dropped in the Effects folder becomes a card under 'My looks'. Returns how many."""
    def mk(path):
        def f(a, b, w, h, tg):
            return "{i}split=2[pa][pb];[pa]lut3d=file=" + esc_path(str(path)) + "[pc];[pb][pc]blend=all_mode=normal:all_opacity=%.2f{o}" % a
        return f
    items = []
    try:
        FX_PLUGIN_DIR.mkdir(parents=True, exist_ok=True)
        for fp in sorted(FX_PLUGIN_DIR.rglob("*")):
            if fp.suffix.lower() in (".cube", ".3dl") and fp.is_file():
                items.append((fp.stem[:60], 100, 50, mk(fp)))
    except OSError:
        pass
    FX["plugins"] = items
    return len(items)


def fx_cards(tool):
    """[(effect name, short name to show on its card)] for the effects that can sit on the timeline (the logo remover needs a drawn box, so it is left out)."""
    out, seen = [], set()
    for e in FX[tool]:
        if e[3] is None:
            continue
        sh = re.sub(r"\s*\(.*?\)", "", e[0]).strip() or e[0]
        if sh in seen:
            sh = e[0]
        seen.add(sh)
        out.append((e[0], sh))
    return out


def _fx_job(tool):
    def fn(o, c):
        if not c.w or not c.h:
            raise ValueError("Could not read the size of this video.")
        fg = fx_graph(tool, o, int(c.w), int(c.h), c.dur)
        a = ["-i", c.src, "-filter_complex", fg, "-map", "[v]"] + (["-map", "0:a?", "-c:a", "copy"] if c.has_a else []) + vcodec()
        return [job(a, c.out("_" + tool, ".mp4"), c.dur)]
    return fn


def _fx_opts(tool):
    first = FX[tool][0]
    opts = [O("effect", "Effect", "choice", first[0], fx_names(tool)),
            O("amt", "Strength (0-100)", "int", first[1]),
            O("amt2", "Second setting (0-100; only some effects use it, see the name)", "int", first[2])]
    if tool == "grade":
        opts.append(O("colour", "Colour to keep (for Keep one colour)", "choice", "Red", list(FX_COLOURS)))
    if tool == "fixups":
        opts.append(O("area", "Areas to remove: x y width height in %, @ from-to seconds, ; between boxes (only for Remove a logo)", default="80 4 16 10"))
    opts += [O("start", "Apply from (blank = the start)", default=""), O("end", "Apply until (blank = the end)", default="")]
    return opts


for _t, (_lab, _cat) in FX_TOOLS.items():
    op(_cat, _t, _lab, _fx_opts(_t), tip="Pick an effect, set how strong it is, and choose which part of the video it covers on the film strip.")(_fx_job(_t))


# Box blur.
# ---------------------------------------------------------------------------------------------------------------------------------
# Blur: seven kinds of blur, over the whole picture or only over shapes (rectangle, circle/oval, freehand) that each have a start and an end
# time. Shapes are kept in one text line:  R x y w h @ from-to ; E x y w h @ from-to ; P x,y x,y x,y ... @ from-to
# R = rectangle, E = oval (the rectangle's inscribed ellipse), P = freehand polygon. Positions are percent of the picture (0-100), times
# are seconds (or m:ss); "@ from-to" is optional and an empty "to" means "until the end".
BLUR_KINDS = ["Box (classic)", "Smooth (gaussian)", "Pixelate", "Frosted glass", "Motion left-right", "Motion up-down", "Black out"]
BLUR_WHERE = ["Inside the shapes", "Everything outside the shapes"]


def parse_blurshapes(text):
    """The shapes text -> list of dicts {k: 'R'|'E'|'P', pts: [(x%, y%), ...], t0: seconds, t1: seconds or None}. Raises ValueError if unreadable."""
    out = []
    for part in re.split(r"[;\n]+", text or ""):
        part = part.strip()
        if not part:
            continue
        geo, _, tm = part.partition("@")
        t0, t1 = 0.0, None
        if tm.strip():
            l_, _, r_ = tm.partition("-")
            try:
                t0 = tsec(l_.strip()) if l_.strip() else 0.0
                t1 = tsec(r_.strip()) if r_.strip() else None
            except (ValueError, TypeError):
                raise ValueError(f"Cannot read the times in '{part}'")
            if t1 is not None and t1 <= t0:
                raise ValueError(f"The end time must be after the start in '{part}'")
        tok = geo.split()
        if not tok:
            raise ValueError("Empty shape")
        k = tok[0].upper()
        try:
            if k in ("R", "E"):
                x, y, w, h = [float(v) for v in tok[1:5]]
                if len(tok) != 5 or w <= 0 or h <= 0:
                    raise ValueError
                pts = [(x, y), (x + w, y + h)]
            elif k == "P":
                pts = [tuple(float(v) for v in t.split(",")) for t in tok[1:]]
                if len(pts) < 3 or any(len(q_) != 2 for q_ in pts):
                    raise ValueError
            else:
                raise ValueError
        except ValueError:
            raise ValueError(f"Cannot read the shape '{part}'")
        pts = [(min(100.0, max(0.0, a)), min(100.0, max(0.0, b))) for a, b in pts]
        out.append({"k": k, "pts": pts, "t0": max(0.0, t0), "t1": t1})
    return out


def _bs_num(v):
    return ("%.2f" % v).rstrip("0").rstrip(".") or "0"


def format_blurshapes(shapes):
    parts = []
    for s_ in shapes:
        if s_["k"] in ("R", "E"):
            (x0, y0), (x1, y1) = s_["pts"]
            geo = f"{s_['k']} {_bs_num(x0)} {_bs_num(y0)} {_bs_num(x1 - x0)} {_bs_num(y1 - y0)}"
        else:
            geo = "P " + " ".join(f"{_bs_num(a)},{_bs_num(b)}" for a, b in s_["pts"])
        if s_["t0"] > 0 or s_["t1"] is not None:
            geo += f" @ {_bs_num(s_['t0'])}-{'' if s_['t1'] is None else _bs_num(s_['t1'])}"
        parts.append(geo)
    return "; ".join(parts)


_BLUR_FROST = {}


def blur_effect(np, cv2, img, kind, amt, rel, ab):
    """A blurred copy of img (BGR). rel = longest side of the whole picture / 640, so the look is the same at any resolution;
    ab = this picture's size / the real video's size (only 'Box (classic)' is measured in real pixels, like the old tool)."""
    amt = max(1, min(30, int(amt)))
    if kind.startswith("Black"):
        return np.zeros_like(img)
    if kind.startswith("Box"):
        r = max(1, int(round(amt * ab)))
        ks = (2 * r + 1, 2 * r + 1)
        return cv2.blur(cv2.blur(img, ks), ks)
    if kind.startswith("Smooth"):
        return cv2.GaussianBlur(img, (0, 0), max(0.8, amt * rel * 0.8))
    h, w = img.shape[:2]
    if kind.startswith("Pixel"):
        b = max(2, int(round(amt * rel)))
        small = cv2.resize(img, (max(1, w // b), max(1, h // b)), interpolation=cv2.INTER_AREA)
        return cv2.resize(small, (w, h), interpolation=cv2.INTER_NEAREST)
    if kind.startswith("Frosted"):
        r = max(1, int(round(amt * rel * 0.5)))
        key = (h, w, r)
        if key not in _BLUR_FROST:
            rng = np.random.default_rng(7)
            yy, xx = np.indices((h, w))
            _BLUR_FROST[key] = (np.clip(yy + rng.integers(-r, r + 1, (h, w)), 0, h - 1), np.clip(xx + rng.integers(-r, r + 1, (h, w)), 0, w - 1))
            if len(_BLUR_FROST) > 6:
                _BLUR_FROST.pop(next(iter(_BLUR_FROST)))
        yy, xx = _BLUR_FROST[key]
        return cv2.GaussianBlur(img[yy, xx], (0, 0), max(0.6, r * 0.35))
    length = max(3, int(round(amt * rel * 2))) | 1
    kern = np.ones((1, length), np.float32) / length if "left" in kind else np.ones((length, 1), np.float32) / length
    return cv2.filter2D(img, -1, kern, borderType=cv2.BORDER_REPLICATE)


def blur_mask(np, cv2, shapes, W, H, soft_px):
    """Black picture with the given shapes filled white (and soft edges); uint8 H x W."""
    m = np.zeros((H, W), np.uint8)
    for s_ in shapes:
        if s_["k"] == "R":
            (x0, y0), (x1, y1) = s_["pts"]
            cv2.rectangle(m, (int(round(x0 / 100 * W)), int(round(y0 / 100 * H))), (int(round(x1 / 100 * W)), int(round(y1 / 100 * H))), 255, -1)
        elif s_["k"] == "E":
            (x0, y0), (x1, y1) = s_["pts"]
            cv2.ellipse(m, (int(round((x0 + x1) / 200 * W)), int(round((y0 + y1) / 200 * H))),
                        (max(1, int(round((x1 - x0) / 200 * W))), max(1, int(round((y1 - y0) / 200 * H)))), 0, 0, 360, 255, -1)
        else:
            cv2.fillPoly(m, [np.array([(int(round(a / 100 * W)), int(round(b / 100 * H))) for a, b in s_["pts"]], np.int32)], 255)
    if soft_px >= 1:
        k = int(soft_px) * 2 + 1
        m = cv2.GaussianBlur(m, (k, k), 0)
    return m


def blur_spec(o, shapes=None):
    """Settings dict from the dialog's options."""
    return {"kind": str(o.get("kind") or BLUR_KINDS[0]), "amt": int(o.get("amt", 8)), "soft": max(0, min(40, int(o.get("soft", 6) or 0))),
            "outside": str(o.get("where") or "").startswith("Everything"),
            "shapes": parse_blurshapes(o.get("shapes", "")) if shapes is None else shapes}


def blur_apply(np, cv2, frame, spec, t, ab=1.0, cache=None):
    """The picture at time t with the blur applied: returns a new picture, or the same one when nothing is blurred at that moment."""
    H, W = frame.shape[:2]
    shapes = spec["shapes"]
    rel = max(W, H) / 640.0
    if not shapes:  # no shapes at all = the whole picture, the whole video
        return blur_effect(np, cv2, frame, spec["kind"], spec["amt"], rel, ab)
    act = tuple(i for i, s_ in enumerate(shapes) if s_["t0"] - 1e-6 <= t and (s_["t1"] is None or t < s_["t1"]))
    if not act:
        return frame
    cache = cache if cache is not None else {}
    key = (act, W, H)
    if key not in cache:
        soft = spec["soft"] * rel
        m = blur_mask(np, cv2, [shapes[i] for i in act], W, H, soft)
        if spec["outside"]:
            m = 255 - m
        x, y, w, h = cv2.boundingRect(m)
        cache.clear()
        cache[key] = (m, (x, y, w, h))
    m, (x, y, w, h) = cache[key]
    if w <= 0 or h <= 0:
        return frame
    pad = int(max(spec["amt"] * rel * 3, spec["amt"] * ab * 2 + 4, 8))
    x0, y0, x1, y1 = max(0, x - pad), max(0, y - pad), min(W, x + w + pad), min(H, y + h + pad)
    roi = frame[y0:y1, x0:x1]
    bl = blur_effect(np, cv2, roi, spec["kind"], spec["amt"], rel, ab)
    mr = m[y0:y1, x0:x1]
    out = frame.copy()
    if spec["soft"] <= 0:
        sel = mr > 127
        out[y0:y1, x0:x1][sel] = bl[sel]
    else:
        a = (mr.astype(np.float32) / 255.0)[:, :, None]
        out[y0:y1, x0:x1] = (roi * (1.0 - a) + bl * a).astype(np.uint8)
    return out


def _blur_job(c, o, outp):
    def run(log, progress, cancel):
        try:
            import numpy as np
            import cv2
        except ImportError:
            log("Blur with shapes needs the OpenCV and numpy Python packages. Install them with: pip install opencv-python-headless numpy "
                "(the installer version of the app already has them, so if you see this there, please re-install).")
            return 1
        cv2.setNumThreads(max(1, (os.cpu_count() or 2) - 1))
        spec = blur_spec(o)
        W, H, fps, fps_s = _video_geometry(c)
        if W < 16 or H < 16:
            log("Could not read the size of this video.")
            return 1
        total = max(1, int(c.dur * fps))
        cache = {}
        return _frame_pipeline(c, outp, f"Blur ({spec['kind']}, strength {spec['amt']}): {len(spec['shapes'])} shape(s), about {total} pictures.",
                               lambda frame, t: blur_apply(np, cv2, frame, spec, t, 1.0, cache), W, H, W, H, fps, fps_s, total, log, progress, cancel)
    return run


def blur_preview(o, src, t, out_png):
    """One picture of the result at time t (used before the in-memory preview copy is ready)."""
    import numpy as np
    import cv2
    tmp = out_png + ".src.png"
    if not grab_frame(src, t, tmp):
        return False
    img = cv2.imread(tmp)
    try:
        os.remove(tmp)
    except OSError:
        pass
    if img is None:
        return False
    spec = blur_spec(o)
    ab = img.shape[1] / float(max(1, (probe(src) or {}).get("w") or img.shape[1]))
    return bool(cv2.imwrite(out_png, blur_apply(np, cv2, img, spec, t, ab)))


@op("Effects & Colour", "blur", "Blur",
    [O("kind", "Type of blur", "choice", BLUR_KINDS[0], BLUR_KINDS),
     O("amt", "Strength (1-30)", "int", 8),
     O("where", "Where to blur", "choice", BLUR_WHERE[0], BLUR_WHERE),
     O("soft", "Soft edge (0-40)", "int", 6),
     O("shapes", "Shapes to blur (draw them on the picture; empty = the whole picture)", "text", "")],
    tip="Blur the whole picture, or only shapes you draw on it, for the times you choose. Seven kinds of blur.")
def b_blur(o, c):
    spec = blur_spec(o)
    if not spec["shapes"] and spec["kind"] == BLUR_KINDS[0]:  # the classic whole-picture box blur stays a plain, fast ffmpeg filter
        return _vf(c, "_blur", f"boxblur={int(o['amt'])}:2")
    outp = c.out("_blur", ".mp4")
    return [job([], outp, c.dur, func=_blur_job(c, o, outp), pc=True)]


# ---------------------------------------------------------------- FACE BLUR (super tool)
# Looks for faces with a small bundled neural network (Ultra-Light-Fast-Generic-Face-Detector, MIT licence, Resource/facedetect, run by OpenCV - no download), follows each face from picture to picture and covers it with a blur, pixelation, a black shape or an emoji picture (Resource/emoji). It is a pure-Python job: ffmpeg decodes the pictures into a pipe, we change them, and a second ffmpeg encodes them again with the sound. OpenCV + numpy are loaded only when the tool runs, so the rest of the app works without them. No detector finds every face: the tracker therefore follows fast movement closely, keeps covering a lost face for a short time and makes the cover bigger the longer a face has not been seen.
FACE_DIR = RES_DIR / "Resource" / "facedetect"
EMOJI_DIR = RES_DIR / "Resource" / "emoji"
FACE_COVERS = ["Blur", "Pixelate", "Black", "Emoji"]
FACE_SHAPES = ["Circle", "Square"]
FACE_WHICH = ["All faces", "All except the faces I pick", "Only the faces I pick"]
FACE_SENS = {"Low (fewest mistakes)": 0.9, "Normal": 0.7, "High (finds more)": 0.5}
_FB_LOCK = threading.Lock()  # the preview thread and a running job must not use the detector at the same time


def emoji_names():
    try:
        return sorted(p.stem for p in EMOJI_DIR.glob("*.png"))
    except OSError:
        return []


def _face_soft_mask(np, cv2, size, shape):
    m = np.zeros((size, size), np.uint8)
    if shape == "Circle":
        cv2.circle(m, (size // 2, size // 2), size // 2 - 1, 255, -1)
    else:
        m[:] = 255
    k = max(3, (size // 24) | 1)
    m = cv2.GaussianBlur(m, (k, k), 0)
    return m.astype(np.float32)[:, :, None] / 255.0


def _face_blur_fast(np, cv2, roi, k):
    """Gaussian blur of strength k. Big areas are shrunk first, blurred, and enlarged again (looks the same, about 100 times quicker)."""
    h, w = roi.shape[:2]
    f = max(1, min(h, w) // 80)
    if f > 1:
        small = cv2.resize(roi, (max(2, w // f), max(2, h // f)), interpolation=cv2.INTER_AREA)
        ks = max(3, int(k / f) | 1)
        return cv2.resize(cv2.GaussianBlur(small, (ks, ks), 0), (w, h), interpolation=cv2.INTER_LINEAR)
    return cv2.GaussianBlur(roi, (k, k), 0)


def _face_apply(np, cv2, frame, cx, cy, side, o, emoji_img, cache):
    """Cover one square area (centre cx,cy, width side) of frame (BGR, changed in place)."""
    H, W = frame.shape[:2]
    side = max(8, int(side))
    x0, y0 = int(cx - side / 2), int(cy - side / 2)
    x1, y1 = x0 + side, y0 + side
    cx0, cy0, cx1, cy1 = max(0, x0), max(0, y0), min(W, x1), min(H, y1)
    if cx1 - cx0 < 4 or cy1 - cy0 < 4:
        return
    roi = frame[cy0:cy1, cx0:cx1]
    key = (side, o["shape"])
    if key not in cache:
        for k_ in [k_ for k_ in cache if k_[0] != "emoji"]:
            del cache[k_]
        cache[key] = _face_soft_mask(np, cv2, side, o["shape"])
    mask = cache[key][cy0 - y0:cy1 - y0, cx0 - x0:cx1 - x0]
    cover = o["cover"]
    strength = 20 + max(1, min(100, int(o["strength"]))) * 0.8  # never weaker than a clear blur
    if cover in ("Blur", "Emoji"):  # an emoji sits on top of a blur, so its see-through parts never show the face
        eff = _face_blur_fast(np, cv2, roi, max(3, int(side * strength / 45) | 1))
    elif cover == "Pixelate":
        blocks = max(3, int(12 - strength * 0.09))  # blocks across the face: fewer = harder to recognise
        h_, w_ = roi.shape[:2]
        small = cv2.resize(roi, (max(2, w_ * blocks // side), max(2, h_ * blocks // side)), interpolation=cv2.INTER_AREA)
        eff = cv2.resize(small, (w_, h_), interpolation=cv2.INTER_NEAREST)
    else:
        eff = np.zeros_like(roi)
    roi[:] = (eff.astype(np.float32) * mask + roi.astype(np.float32) * (1.0 - mask)).astype(np.uint8)
    if cover == "Emoji":  # emoji picture, same square, with its own transparency
        ek = ("emoji", side)
        if ek not in cache:
            cache[ek] = cv2.resize(emoji_img, (side, side), interpolation=cv2.INTER_AREA)
        e = cache[ek][cy0 - y0:cy1 - y0, cx0 - x0:cx1 - x0]
        a = (e[:, :, 3:4].astype(np.float32) / 255.0)
        roi[:] = (e[:, :, :3].astype(np.float32) * a + roi.astype(np.float32) * (1.0 - a)).astype(np.uint8)


def _face_iou(a, b):
    ax0, ay0, ax1, ay1 = a[0] - a[2] / 2, a[1] - a[2] / 2, a[0] + a[2] / 2, a[1] + a[2] / 2
    bx0, by0, bx1, by1 = b[0] - b[2] / 2, b[1] - b[2] / 2, b[0] + b[2] / 2, b[1] + b[2] / 2
    iw, ih = min(ax1, bx1) - max(ax0, bx0), min(ay1, by1) - max(ay0, by0)
    if iw <= 0 or ih <= 0:
        return 0.0
    inter = iw * ih
    return inter / (a[2] * a[2] + b[2] * b[2] - inter)


def _face_ioa(a, b):
    """Overlap as a share of the SMALLER of two squares (1.0 = one lies completely inside the other)."""
    iw = min(a[0] + a[2] / 2, b[0] + b[2] / 2) - max(a[0] - a[2] / 2, b[0] - b[2] / 2)
    ih = min(a[1] + a[2] / 2, b[1] + b[2] / 2) - max(a[1] - a[2] / 2, b[1] - b[2] / 2)
    if iw <= 0 or ih <= 0:
        return 0.0
    return iw * ih / (min(a[2], b[2]) ** 2)


class FaceTracker:
    """Follows every face seen recently. A detection moves the cover straight onto the face (no lag); between detections the cover keeps moving at the face's last speed; a face that is not found keeps being covered for `hold` frames and the cover grows a little each frame so it still hides a face that moved on."""

    def __init__(self, hold_frames):
        self.tracks = []  # each: dict(x, y, s, vx, vy, seen, last)
        self.hold = hold_frames

    def update(self, dets, fi):
        used = set()
        for t in self.tracks:
            gap = min(fi - t["last"], 6)
            px, py = t["x"] + t["vx"] * gap, t["y"] + t["vy"] * gap
            best, bi = 0.1, -1
            for i, d in enumerate(dets):
                if i in used:
                    continue
                v = max(_face_iou((px, py, t["s"]), d), _face_iou((t["x"], t["y"], t["s"]), d))
                if v > best:
                    best, bi = v, i
            if bi >= 0:
                d = dets[bi]
                used.add(bi)
                dt = max(1, fi - t["last"]) if t["last"] > -10 ** 8 else 1
                if t["last"] <= -10 ** 8:
                    t["vx"] = t["vy"] = 0.0
                t["vx"] = 0.5 * t["vx"] + 0.5 * (d[0] - t["x"]) / dt
                t["vy"] = 0.5 * t["vy"] + 0.5 * (d[1] - t["y"]) / dt
                t["x"], t["y"] = d[0], d[1]
                t["s"] = 0.5 * t["s"] + 0.5 * d[2]  # only the size is smoothed
                t["s"] = max(t["s"], d[2] * 0.9)
                t["last"] = fi
                if t.get("pf"):
                    t["pin"] = max(t["pin"], fi + t["pf"])
        for i, d in enumerate(dets):
            if i not in used:
                self.tracks.append(dict(x=d[0], y=d[1], s=d[2], vx=0.0, vy=0.0, last=fi))
        self.tracks = [t for t in self.tracks if fi - t["last"] <= self.hold or t.get("pin", -1) >= fi]
        # two tracks on one face (an old one still being held plus a new one): keep the newer
        self.tracks.sort(key=lambda t: -t["last"])
        keep = []
        for t in self.tracks:
            dup = next((k for k in keep if _face_ioa((t["x"], t["y"], t["s"]), (k["x"], k["y"], k["s"])) >= 0.6), None)
            if dup is None:
                keep.append(t)
            elif t.get("pin", -1) >= fi:  # a hand-placed cover on a face that is now also found: one cover, with the hand-placed lifetime
                dup["pin"] = max(dup.get("pin", -1), t["pin"])
                dup["pf"] = max(dup.get("pf", 0), t.get("pf", 0))
        self.tracks = keep

    def pin(self, x, y, s, until, follow=0):
        """A cover placed by hand: stays where it was put until frame `until`, and follows a detected face that comes into it. With follow>0 (no end time given) it lasts until no face has been seen there for `follow` pictures."""
        self.tracks.append(dict(x=x, y=y, s=s, vx=0.0, vy=0.0, last=-10 ** 9, pin=until, pf=follow))

    def current_all(self, fi):
        """[(x, y, side, placed_by_hand)] for every cover that is active now."""
        out = []
        for t in self.tracks:
            miss = fi - t["last"] if t["last"] > -10 ** 8 else 0
            damp = min(miss, 4)  # extrapolate for a few pictures only
            out.append((t["x"] + t["vx"] * damp, t["y"] + t["vy"] * damp, t["s"] * (1.0 + 0.03 * min(miss, 15)), t.get("pin", -1) >= fi))
        return out

    def current(self, fi):
        return [c[:3] for c in self.current_all(fi)]


def parse_manual_faces(text):
    """'x y size [from [to]]; ...' -> [(x%, y%, size%, from_s, to_s or None)]. x, y and size are percentages of the picture (size of its height); times in seconds. Raises ValueError with a plain message."""
    out = []
    for part in re.split(r"[;\n]+", str(text or "")):
        part = part.strip()
        if not part:
            continue
        f = part.replace(",", " ").split()
        try:
            if len(f) < 3 or len(f) > 5:
                raise ValueError
            x, y, sz = float(f[0]), float(f[1]), float(f[2])
            t0 = tsec(f[3]) if len(f) > 3 else 0.0
            t1 = tsec(f[4]) if len(f) > 4 else None
        except ValueError:
            raise ValueError(f"Extra cover '{part}' is not understood. Write: across down size from to  (for example 70 30 15 2 5).")
        if not (0 <= x <= 100 and 0 <= y <= 100 and 1 <= sz <= 100):
            raise ValueError(f"Extra cover '{part}': across and down must be 0-100 and size 1-100.")
        out.append((x, y, sz, t0, t1))
    return out


def _face_net_load(np, cv2):
    """The detector, loaded from memory so a non-ASCII install path or user name cannot break it."""
    mp = FACE_DIR / "version-RFB-640.onnx"
    return cv2.dnn.readNetFromONNX(np.fromfile(str(mp), np.uint8))


def _face_run_net(np, cv2, net, img, thr, ox=0, oy=0):
    """Run the network on one picture (padded to 4:3, not stretched). Returns [(cx, cy, side, score)] in the coordinates of the full picture."""
    H, W = img.shape[:2]
    if W * 3 >= H * 4:
        cw, ch = W, int(math.ceil(W * 3 / 4.0))
    else:
        cw, ch = int(math.ceil(H * 4 / 3.0)), H
    if (cw, ch) != (W, H):
        canvas = np.full((ch, cw, 3), 127, np.uint8)
        canvas[:H, :W] = img
    else:
        canvas = img
    blob = cv2.dnn.blobFromImage(canvas, 1 / 128.0, (640, 480), (127, 127, 127), swapRB=True)
    net.setInput(blob)
    sc, bx = net.forward(["scores", "boxes"])
    sc = sc[0][:, 1]
    keep = np.where(sc > thr)[0]
    boxes, scores = [], []
    for i in keep:
        x1, y1, x2, y2 = bx[0][i]
        boxes.append([float(x1 * cw), float(y1 * ch), float((x2 - x1) * cw), float((y2 - y1) * ch)])
        scores.append(float(sc[i]))
    if not boxes:
        return []
    out = []
    for i in np.array(cv2.dnn.NMSBoxes(boxes, scores, float(thr), 0.3)).flatten():
        x, y, w, h = boxes[int(i)]
        if w < 8 or h < 8:
            continue
        out.append((ox + x + w / 2, oy + y + h / 2, max(w, h), scores[int(i)]))
    return out


def _face_detect(np, cv2, net, frame, thr):
    """Faces in one picture: [(cx, cy, side)]. Big pictures are also searched in overlapping tiles so small faces are not lost. The side is a little larger than the detector's box, so the whole head is inside it."""
    H, W = frame.shape[:2]
    found = _face_run_net(np, cv2, net, frame, thr)
    if max(W, H) > 1100:
        tw, th = int(W * 0.6), int(H * 0.6)
        for ox in (0, W - tw):
            for oy in (0, H - th):
                found += _face_run_net(np, cv2, net, frame[oy:oy + th, ox:ox + tw], thr, ox, oy)
    merged = []
    for d in sorted(found, key=lambda z: -z[3]):
        if all(_face_iou(d, m) < 0.35 for m in merged):
            merged.append(d)
    return [(d[0], d[1], d[2] * 1.1) for d in merged]


def _face_hits(c, pk):
    """True if cover c = (x, y, side, ...) sits on one of the picked-face squares pk = [(x, y, side)]."""
    return any(_face_ioa((c[0], c[1], c[2]), p) >= 0.4 for p in pk)


def _faceblur_analyse(np, cv2, net, dec, W, H, total, step, thr, hold, seeds, picks, fps, cancel, progress, lock):
    """First pass, used when faces are picked: read the whole video once to find and follow every face, then follow each picked face BOTH forwards and backwards from the moment it was picked, so the person is covered before and after that moment too. Returns (covers per picture, picked squares per picture), or None if cancelled / failed."""
    tracker = FaceTracker(hold)
    seeds = list(seeds)
    cur_all, dets_at = [], {}
    pd = subprocess.Popen(dec, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
    fsz = W * H * 3
    fi = 0
    try:
        while True:
            if cancel.is_set():
                return None
            buf = pd.stdout.read(fsz)
            if len(buf) < fsz:
                break
            frame = np.frombuffer(buf, np.uint8).reshape(H, W, 3)
            for sd_ in [z for z in seeds if z[3] <= fi]:
                seeds.remove(sd_)
                if sd_[4] >= fi:
                    tracker.pin(sd_[0], sd_[1], sd_[2], sd_[4], sd_[5])
            if fi % step == 0:
                with lock:
                    d_ = _face_detect(np, cv2, net, frame, thr)
                dets_at[fi] = d_
                tracker.update(d_, fi)
            cur_all.append(tracker.current_all(fi))
            fi += 1
            if fi % 5 == 0:
                progress(min(0.5, 0.5 * fi / max(1, total)))
    finally:
        try:
            pd.stdout.close()
        except Exception:  # noqa: BLE001
            pass
        pd.kill()
        pd.wait()
    n = len(cur_all)
    if n == 0:
        return None
    pk_at = [[] for _ in range(n)]
    keys = sorted(dets_at)
    for (x, y, sz, t0, t1) in picks:
        f0 = min(max(0, t0), n - 1)
        for direction in (1, -1):
            px, py, ps, last = x, y, sz, f0
            fr = f0 if direction == 1 else f0 - 1
            while 0 <= fr < n:
                if direction == 1 and t1 is not None and fr > t1:
                    break
                if fr in dets_at:
                    best, bd = None, None
                    for d in dets_at[fr]:
                        dist = math.hypot(d[0] - px, d[1] - py)
                        if dist < 0.9 * max(d[2], ps) and (bd is None or dist < bd):
                            best, bd = d, dist
                    if best is not None:
                        px, py, ps, last = best[0], best[1], best[2], fr
                if abs(fr - last) > hold:
                    break
                pk_at[fr].append((px, py, ps))
                fr += direction
    return cur_all, pk_at


def _faceblur_job(c, o, outp):
    def run(log, progress, cancel):
        try:
            import numpy as np
            import cv2
        except ImportError:
            log("Face Blur needs the OpenCV and numpy Python packages. Install them with: pip install opencv-python-headless numpy "
                "(the installer version of the app already has them, so if you see this there, please re-install).")
            return 1
        cv2.setNumThreads(max(1, (os.cpu_count() or 2) - 1))
        try:
            net = _face_net_load(np, cv2)
        except Exception as e:  # noqa: BLE001
            log(f"Could not load the face detector ({FACE_DIR / 'version-RFB-640.onnx'}): {e}")
            return 1
        emoji_img = None
        if o["cover"] == "Emoji":
            ep = EMOJI_DIR / (o["emoji"] + ".png")
            try:
                emoji_img = cv2.imdecode(np.fromfile(str(ep), np.uint8), cv2.IMREAD_UNCHANGED)
            except Exception:  # noqa: BLE001
                emoji_img = None
            if emoji_img is None or emoji_img.ndim < 3 or emoji_img.shape[2] != 4:
                log("Could not load the emoji picture: " + str(ep))
                return 1
        v = c.info["v"] or {}
        W, H = c.w, c.h
        try:  # pictures that are not square pixels: make them the size they are shown at
            sn, sd_ = (v.get("sample_aspect_ratio") or "1:1").split(":")
            if int(sd_) > 0 and int(sn) > 0 and int(sn) != int(sd_):
                W = int(round(W * int(sn) / int(sd_)))
        except (ValueError, TypeError):
            pass
        rot = 0
        try:
            rot = int((v.get("tags") or {}).get("rotate", 0))
        except ValueError:
            pass
        for sd in v.get("side_data_list", []) or []:
            if "rotation" in sd:
                rot = int(float(sd["rotation"]))
        if abs(rot) % 180 == 90:
            W, H = H, W
        W, H = W // 2 * 2, H // 2 * 2
        if W < 16 or H < 16:
            log("Could not read the size of this video.")
            return 1
        fps = c.info["fps"] or 0.0
        fps_s = v.get("r_frame_rate") or ""
        if fps <= 0 or fps_s in ("", "0/0"):
            fps, fps_s = 25.0, "25"
        total = max(1, int(c.dur * fps))
        thr = FACE_SENS.get(o["sens"], 0.7)
        step = 1 if fps <= 32 else 2  # look for faces on (nearly) every picture
        tracker = FaceTracker(int(max(0.0, float(o["hold"])) * fps) + step + 1)
        follow = int(3 * fps)  # no end time: follow the face while it is seen, and hold its place for 3 seconds after
        seeds = [(x / 100.0 * W, y / 100.0 * H, sz / 100.0 * H, int(t0 * fps), (int(t1 * fps) if t1 is not None else int(t0 * fps) + follow), 0 if t1 is not None else follow)
                 for (x, y, sz, t0, t1) in parse_manual_faces(o.get("manual", ""))]
        grow = max(50, min(400, int(o["size"]))) / 100.0
        which = o.get("faces") or FACE_WHICH[0]
        pk_fr = [(x / 100.0 * W, y / 100.0 * H, sz / 100.0 * H, int(t0 * fps), (int(t1 * fps) if t1 is not None else None))
                 for (x, y, sz, t0, t1) in parse_manual_faces(o.get("picked", ""))]
        if which != FACE_WHICH[0] and seeds:
            log(f"Note: {len(seeds)} extra cover(s) in the 'Extra covers' box are always drawn, even in this mode. Press Clear covers if you do not want them.")
        if which != FACE_WHICH[0] and not pk_fr:
            log("You chose to pick faces, but none are picked yet: " + ("all faces will be covered." if which == FACE_WHICH[1] else "nothing will be covered."))
        dec = [FFMPEG, "-hide_banner", "-nostdin", "-loglevel", "error", "-i", c.src, "-an", "-sn", "-dn",
               "-vf", f"scale={W}:{H},setsar=1", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
        enc = [FFMPEG, "-hide_banner", "-nostdin", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24",
               "-s", f"{W}x{H}", "-r", fps_s, "-i", "-", "-i", c.src, "-map", "0:v:0", "-map", "1:a?",
               "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p"] + vcodec(20) + AAC + \
              ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-movflags", "+faststart", outp]
        log(f"Looking for faces in {Path(c.src).name} ({W}x{H}, about {total} pictures). This is slower than the video's own length, "
            "especially for big pictures.")
        pre = None
        if which != FACE_WHICH[0] and pk_fr:
            log("Picked faces: reading the whole video first so each picked person is covered before and after the moment you picked them.")
            pre = _faceblur_analyse(np, cv2, net, dec, W, H, total, step, thr, int(max(0.0, float(o["hold"])) * fps) + step + 1,
                                    seeds, pk_fr, fps, cancel, progress, _FB_LOCK)
            if pre is None:
                if cancel.is_set():
                    log("Cancelled.")
                else:
                    log("Could not read this video.")
                return 1
            log("Now drawing the covers.")
        pd = subprocess.Popen(dec, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
        pe = subprocess.Popen(enc, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
        errs, derrs = [], []
        te = threading.Thread(target=lambda: [errs.append(x.decode("utf-8", "replace").rstrip()) for x in pe.stderr], daemon=True)
        td = threading.Thread(target=lambda: [derrs.append(x.decode("utf-8", "replace").rstrip()) for x in pd.stderr], daemon=True)
        te.start()
        td.start()
        fsz = W * H * 3
        cache = {}
        fi = 0
        seen = 0
        covered = 0
        ok = True
        try:
            while True:
                if cancel.is_set():
                    ok = False
                    break
                buf = pd.stdout.read(fsz)
                if len(buf) < fsz:
                    break
                frame = np.frombuffer(buf, np.uint8).reshape(H, W, 3).copy()
                if pre is not None:  # the first pass already found and followed everything
                    cur = pre[0][fi] if fi < len(pre[0]) else []
                    pkf = pre[1][fi] if fi < len(pre[1]) else []
                    if which == FACE_WHICH[1]:
                        cur = [c for c in cur if c[3] or not _face_hits(c, pkf)]
                    else:
                        cur = [c for c in cur if c[3] or _face_hits(c, pkf)]
                else:
                    for sd_ in [z for z in seeds if z[3] <= fi]:
                        seeds.remove(sd_)
                        if sd_[4] >= fi:
                            tracker.pin(sd_[0], sd_[1], sd_[2], sd_[4], sd_[5])
                    if fi % step == 0:
                        with _FB_LOCK:
                            dets_ = _face_detect(np, cv2, net, frame, thr)
                        tracker.update(dets_, fi)
                    cur = tracker.current_all(fi)
                    if which != FACE_WHICH[0]:  # faces to pick but none picked yet
                        cur = [c for c in cur if c[3]] if which == FACE_WHICH[2] else cur
                cur = [c[:3] for c in cur]
                seen = max(seen, len(cur))
                if cur:
                    covered += 1
                for (cx, cy, sd) in cur:
                    side = sd * grow * (1.0 if o["shape"] == "Square" else 1.15)  # a circle needs to be wider to hide the corners of the face
                    _face_apply(np, cv2, frame, cx, cy, side, o, emoji_img, cache)
                    if o["debug"]:
                        h2 = int(sd / 2)
                        cv2.rectangle(frame, (int(cx - h2), int(cy - h2)), (int(cx + h2), int(cy + h2)), (0, 255, 0), 2)
                try:
                    pe.stdin.write(frame.tobytes())
                except (BrokenPipeError, OSError):
                    ok = False
                    break
                fi += 1
                if fi % 5 == 0:
                    progress(min(0.99, (0.5 + 0.5 * fi / total) if pre is not None else fi / total))
        finally:
            try:
                pd.stdout.close()
            except Exception:  # noqa: BLE001
                pass
            if not ok:
                pd.kill()
            try:
                pe.stdin.close()
            except Exception:  # noqa: BLE001
                pass
            if not ok:
                pe.kill()
            pd.wait()
            pe.wait()
            te.join(timeout=5)
            td.join(timeout=5)

        def drop_partial():
            try:
                if os.path.exists(outp):
                    os.remove(outp)
            except OSError:
                pass
        if not ok:
            if cancel.is_set():
                log("Cancelled.")
            else:
                for x in errs[-5:]:
                    log(x)
            drop_partial()
            return 1
        if pe.returncode != 0 or fi == 0:
            for x in (errs or derrs)[-5:]:
                log(x)
            drop_partial()
            return pe.returncode or 1
        if pd.returncode not in (0, None) or derrs:
            log("Warning: the video could not be read to the end, so the result may be shorter than the original. " + (derrs[-1] if derrs else ""))
        if covered == 0:
            log(f"WARNING: no faces were found in this video ({fi} pictures), so nothing was covered. Try Sensitivity: High, or check the file.")
        else:
            log(f"Done: a cover was drawn on {covered} of {fi} pictures (up to {seen} faces at once). "
                "Please watch the result: no detector finds every face, and blurring does not hide a voice, clothes or a number plate.")
        progress(1.0)
        return 0
    return run


_FB_NET = {}


def _faceblur_still(np, cv2, o, frame, t, emoji_img, rings=False):
    """Find the faces in ONE picture and cover them (in place). t = time in the video, or None for a photo (times in the covers are ignored)."""
    grow = max(50, min(400, int(o["size"]))) / 100.0
    cache = {}
    with _FB_LOCK:
        if "net" not in _FB_NET:
            _FB_NET["net"] = _face_net_load(np, cv2)
        faces = _face_detect(np, cv2, _FB_NET["net"], frame, FACE_SENS.get(o["sens"], 0.7))
    extra_ = []  # hand-placed covers are always drawn, whatever "Which faces to cover" says (same as Run)
    try:
        hh, ww = frame.shape[:2]
        for (x, y, sz, t0, t1) in parse_manual_faces(o.get("manual", "")):
            if t is None or (t0 - 0.05 <= t and t <= (t1 if t1 is not None else t0 + 3.0) + 0.05):
                sd_ = sz / 100.0 * hh
                if not any(abs(cx_ - x / 100.0 * ww) < sd_ * 0.6 and abs(cy_ - y / 100.0 * hh) < sd_ * 0.6 for (cx_, cy_, _s) in faces):
                    extra_.append((x / 100.0 * ww, y / 100.0 * hh, sd_))
    except ValueError:
        pass
    which = o.get("faces") or FACE_WHICH[0]
    kept = []
    if which != FACE_WHICH[0]:
        try:
            hh, ww = frame.shape[:2]
            pks = [(x / 100.0 * ww, y / 100.0 * hh, sz / 100.0 * hh) for (x, y, sz, t0, t1) in parse_manual_faces(o.get("picked", ""))
                   if t is None or (t0 - 0.05 <= t and (t1 is None or t <= t1 + 0.05))]
        except ValueError:
            pks = []
        hit = [any(math.hypot(f[0] - px, f[1] - py) < 0.9 * max(f[2], ps) for (px, py, ps) in pks) for f in faces]
        if which == FACE_WHICH[1]:
            kept = [f for f, h_ in zip(faces, hit) if h_]
            faces = [f for f, h_ in zip(faces, hit) if not h_]
        else:
            kept = [f for f, h_ in zip(faces, hit) if not h_]
            faces = [f for f, h_ in zip(faces, hit) if h_]
    faces = faces + extra_
    for (cx, cy, sd) in (kept if rings else []):  # preview only: a thin green ring on faces left uncovered so you can see what the picks do
        cv2.circle(frame, (int(cx), int(cy)), int(sd * 0.6), (0, 200, 0), 2)
    for (cx, cy, sd) in faces:
        _face_apply(np, cv2, frame, cx, cy, sd * grow * (1.0 if o["shape"] == "Square" else 1.15), o, emoji_img, cache)
        if o["debug"]:
            h2 = int(sd / 2)
            cv2.rectangle(frame, (int(cx - h2), int(cy - h2)), (int(cx + h2), int(cy + h2)), (0, 255, 0), 2)
    return frame


def faceblur_preview(o, src, t, out_png):
    """One-picture preview for Face Blur: grab the frame at time t, find the faces in it and cover them. True on success."""
    try:
        import numpy as np
        import cv2
    except ImportError:
        return False
    tmp = tempfile.mkdtemp(prefix="ffprev_")
    try:
        fp = os.path.join(tmp, "f.png")
        if Path(src).suffix.lower() in IMAGE_EXT:  # a photo: read it exactly the way the job does (so turned phone photos match)
            frame = cv2.imdecode(np.fromfile(str(src), np.uint8), cv2.IMREAD_COLOR)
        else:
            if not grab_frame(src, t, fp, box=None):
                return False
            frame = cv2.imdecode(np.fromfile(fp, np.uint8), cv2.IMREAD_COLOR)
        if frame is None:
            return False
        emoji_img = None
        if o["cover"] == "Emoji":
            emoji_img = cv2.imdecode(np.fromfile(str(EMOJI_DIR / (o["emoji"] + ".png")), np.uint8), cv2.IMREAD_UNCHANGED)
            if emoji_img is None or emoji_img.ndim < 3 or emoji_img.shape[2] != 4:
                return False
        frame = _faceblur_still(np, cv2, o, frame, None if Path(src).suffix.lower() in IMAGE_EXT else t, emoji_img, rings=True)
        ok, buf = cv2.imencode(".png", frame)
        if not ok:
            return False
        buf.tofile(out_png)
        return os.path.exists(out_png) and os.path.getsize(out_png) > 0
    except Exception:  # noqa: BLE001
        return False
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# Face Blur for photos: same finder and covers as the video tool, one picture in, one picture out (same format, orientation applied).
def _faceblur_photo_job(c, o, outp):
    def run(log, progress, cancel):
        try:
            import numpy as np
            import cv2
        except ImportError:
            log("Face Blur needs the OpenCV and numpy Python packages. Install them with: pip install opencv-python-headless numpy")
            return 1
        try:
            emoji_img = None
            if o["cover"] == "Emoji":
                emoji_img = cv2.imdecode(np.fromfile(str(EMOJI_DIR / (o["emoji"] + ".png")), np.uint8), cv2.IMREAD_UNCHANGED)
                if emoji_img is None or emoji_img.ndim < 3 or emoji_img.shape[2] != 4:
                    log("Could not load the emoji picture.")
                    return 1
            frame = cv2.imdecode(np.fromfile(c.src, np.uint8), cv2.IMREAD_COLOR)
            if frame is None:
                log("Could not read the picture: " + c.src)
                return 1
            with _FB_LOCK:
                if "net" not in _FB_NET:
                    _FB_NET["net"] = _face_net_load(np, cv2)
            progress(0.3)
            n0 = frame.shape[:2]
            frame = _faceblur_still(np, cv2, o, frame, None, emoji_img)
            ext = Path(outp).suffix.lower()
            params = [cv2.IMWRITE_JPEG_QUALITY, 95] if ext in (".jpg", ".jpeg") else ([cv2.IMWRITE_WEBP_QUALITY, 95] if ext == ".webp" else [])
            ok, buf = cv2.imencode(ext, frame, params)
            if not ok:
                log("Could not save the picture as " + ext)
                return 1
            buf.tofile(outp)
            progress(1.0)
            return 0
        except Exception as e:  # noqa: BLE001
            log(f"Face Blur (photo) failed: {e!r}")
            return 1
    return run


@op("Images & Frames", "faceblurphoto", "Face Blur (photo)",
    [O("shape", "Shape", "choice", "Circle", FACE_SHAPES),
     O("cover", "Cover faces with", "choice", "Blur", FACE_COVERS),
     O("size", "Size (% of the face, 100 = just the face)", "int", 110),
     O("strength", "Blur / pixel strength (1-100)", "int", 60),
     O("emoji", "Emoji (when covering with an emoji)", "choice", "smile", emoji_names() or ["smile"]),
     O("sens", "Sensitivity", "choice", "Normal", list(FACE_SENS)),
     O("faces", "Which faces to cover", "choice", FACE_WHICH[0], FACE_WHICH),
     O("picked", "Picked faces (choose 'Pick a face' under the picture, then press on a face)", "text", ""),
     O("manual", "Extra covers for faces it misses (press on the After picture to add)", "text", ""),
     O("debug", "Draw green boxes where faces were found (to check)", "bool", False)],
    kind="image", tip="Hide faces in a photo with a blur, pixels, a black shape or an emoji.")
def b_faceblur_photo(o, c):
    if c.ext.lower() not in (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"):
        raise ValueError("Face Blur (photo) works on JPG, PNG, WebP, BMP and TIFF pictures.")
    parse_manual_faces(o.get("manual", ""))
    parse_manual_faces(o.get("picked", ""))
    outp = c.out("_faceblur", c.ext)
    return [job([], outp, 0, func=_faceblur_photo_job(c, o, outp), pc=True)]


@op("Effects & Colour", "faceblur", "Face Blur",
    [O("shape", "Shape", "choice", "Circle", FACE_SHAPES),
     O("cover", "Cover faces with", "choice", "Blur", FACE_COVERS),
     O("size", "Size (% of the face, 100 = just the face)", "int", 110),
     O("strength", "Blur / pixel strength (1-100)", "int", 60),
     O("emoji", "Emoji (when covering with an emoji)", "choice", "smile", emoji_names() or ["smile"]),
     O("sens", "Sensitivity", "choice", "Normal", list(FACE_SENS)),
     O("hold", "Keep covering after a face is lost (seconds)", "float", 0.5),
     O("faces", "Which faces to cover", "choice", FACE_WHICH[0], FACE_WHICH),
     O("picked", "Picked faces (choose 'Pick a face' under the picture, then press on a face)", "text", ""),
     O("manual", "Extra covers for faces it misses (press on the After picture to add)", "text", ""),
     O("debug", "Draw green boxes where faces were found (to check)", "bool", False)],
    kind="video", tip="Hide faces with a blur, pixels, a black shape or an emoji.")
def b_faceblur(o, c):
    if not c.has_v:
        raise ValueError("Face Blur needs a video file.")
    parse_manual_faces(o.get("manual", ""))  # complain early if it is not understood
    parse_manual_faces(o.get("picked", ""))
    outp = c.out("_faceblur", ".mp4")
    return [job([], outp, c.dur, func=_faceblur_job(c, o, outp), pc=True)]


# ---- ZOOM & PAN (super tool): keyframed zoom and pan along the length of a video.
#  Two independent lanes of markers: Zoom (time, zoom) and Pan (time, centre x %, centre y %), each marker with a speed style for the move into it.
ZP_EASE = ["Smooth", "Steady", "Slow start", "Slow end", "Jump"]
ZP_SIZES = ["Same as the video", "1080x1920 (vertical, TikTok)", "1920x1080 (wide)", "1080x1080 (square)", "1080x1350 (4:5)"]
ZP_MAXZOOM = 8.0


def _zp_ease_name(s):
    k = str(s or "").lower().replace(" ", "").replace("-", "").replace("_", "")
    m = {"": "Smooth", "smooth": "Smooth", "steady": "Steady", "linear": "Steady", "slowstart": "Slow start", "slowend": "Slow end", "jump": "Jump", "cut": "Jump"}
    if k not in m:
        raise ValueError("unknown speed style")
    return m[k]


def parse_zoompan(text):
    """'Z 0 1; Z 4 2.5 slow end; P 0 50 50; P 6 30 40' -> ([(t, zoom, ease)...], [(t, x%, y%, ease)...]), each sorted by time."""
    zk, pk = [], []
    for part in str(text or "").split(";"):
        part = part.strip()
        if not part:
            continue
        tok = part.split()
        try:
            kind = tok[0].upper()
            n = {"Z": 1, "P": 2}[kind]
            if len(tok) < 2 + n:
                raise ValueError("short")
            t = tsec(tok[1])
            vals = [float(x) for x in tok[2:2 + n]]
            ease = _zp_ease_name(" ".join(tok[2 + n:]))
        except (ValueError, KeyError, IndexError):
            raise ValueError(f"Could not read the marker '{part}'. Use  Z time zoom [speed]  or  P time x y [speed]  (speed: Smooth, Steady, Slow start, Slow end, Jump).") from None
        if t < 0:
            raise ValueError(f"A marker time cannot be negative: '{part}'.")
        if kind == "Z":
            zk.append((t, min(max(1.0, vals[0]), ZP_MAXZOOM), ease))
        else:
            pk.append((t, min(max(0.0, vals[0]), 100.0), min(max(0.0, vals[1]), 100.0), ease))
    zk.sort(key=lambda k: k[0])
    pk.sort(key=lambda k: k[0])
    return zk, pk


def format_zoompan(zk, pk):
    out = []
    for t, z, e in zk:
        out.append(f"Z {t:.2f} {z:.3f}" + ("" if e == "Smooth" else " " + e))
    for t, x, y, e in pk:
        out.append(f"P {t:.2f} {x:.1f} {y:.1f}" + ("" if e == "Smooth" else " " + e))
    return "; ".join(out)


def _zp_curve(u, ease):
    if ease == "Steady":
        return u
    if ease == "Slow start":
        return u * u
    if ease == "Slow end":
        return 1.0 - (1.0 - u) * (1.0 - u)
    if ease == "Jump":
        return 1.0 if u >= 1.0 else 0.0
    return u * u * u * (u * (6.0 * u - 15.0) + 10.0)  # smooth: slow in, slow out


def _zp_seg(keys, t):
    """(a, b, curved u) for the two markers around time t, or (key, None, 0) when t is before / after all of them."""
    if t <= keys[0][0]:
        return keys[0], None, 0.0
    for a, b in zip(keys, keys[1:]):
        if t < b[0]:
            return a, b, _zp_curve((t - a[0]) / (b[0] - a[0]), b[-1])
    return keys[-1], None, 0.0


def zp_zoom_at(keys, t):
    if not keys:
        return 1.0
    a, b, e = _zp_seg(keys, t)
    if b is None:
        return a[1]
    return math.exp(math.log(a[1]) + (math.log(b[1]) - math.log(a[1])) * e)  # zoom changes evenly "in steps of the same ratio"


def zp_pan_at(keys, t):
    if not keys:
        return 50.0, 50.0
    a, b, e = _zp_seg(keys, t)
    if b is None:
        return a[1], a[2]
    return a[1] + (b[1] - a[1]) * e, a[2] + (b[2] - a[2]) * e


def zp_window(W, H, oW, oH, zoom, px, py):
    """The part of the picture that is kept: (x0, y0, w, h) in source pixels. Zoom 1 = the biggest window of the output's shape that fits."""
    a = oW / float(oH)
    if W / float(H) > a:
        bh = float(H)
        bw = bh * a
    else:
        bw = float(W)
        bh = bw / a
    w, h = bw / zoom, bh / zoom
    x0 = min(max(0.0, px / 100.0 * W - w / 2.0), W - w)
    y0 = min(max(0.0, py / 100.0 * H - h / 2.0), H - h)
    return x0, y0, w, h


def zp_out_size(o, W, H):
    m = re.match(r"\s*(\d+)\s*x\s*(\d+)", str(o.get("size") or ""))
    if m:
        return int(m.group(1)) // 2 * 2, int(m.group(2)) // 2 * 2
    return W // 2 * 2, H // 2 * 2


def zp_render(np, cv2, frame, win, oW, oH):
    x0, y0, w, h = win
    sx, sy = oW / w, oH / h
    if sx >= 0.999:  # zooming in: sharp (cubic) scaling straight from the exact window
        M = np.float32([[sx, 0, -x0 * sx], [0, sy, -y0 * sy]])
        return cv2.warpAffine(frame, M, (oW, oH), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    xi0, yi0 = int(x0), int(y0)
    xi1, yi1 = min(frame.shape[1], int(math.ceil(x0 + w))), min(frame.shape[0], int(math.ceil(y0 + h)))
    return cv2.resize(frame[yi0:yi1, xi0:xi1], (oW, oH), interpolation=cv2.INTER_AREA)


def _video_geometry(c):
    """Shown size (turned / non-square-pixel videos corrected), frame rate and its text, for the Python-side video tools."""
    v = c.info["v"] or {}
    W, H = c.w, c.h
    try:
        sn, sd_ = (v.get("sample_aspect_ratio") or "1:1").split(":")
        if int(sd_) > 0 and int(sn) > 0 and int(sn) != int(sd_):
            W = int(round(W * int(sn) / int(sd_)))
    except (ValueError, TypeError):
        pass
    rot = 0
    try:
        rot = int((v.get("tags") or {}).get("rotate", 0))
    except ValueError:
        pass
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = int(float(sd["rotation"]))
    if abs(rot) % 180 == 90:
        W, H = H, W
    W, H = W // 2 * 2, H // 2 * 2
    fps = c.info["fps"] or 0.0
    fps_s = v.get("r_frame_rate") or ""
    if fps <= 0 or fps_s in ("", "0/0"):
        fps, fps_s = 25.0, "25"
    return W, H, fps, fps_s


def _frame_pipeline(c, outp, label, frame_fn, W, H, oW, oH, fps, fps_s, total, log, progress, cancel):
    """Pure-Python video pipeline shared by Zoom & Pan and Blur: ffmpeg decodes the pictures into a pipe, frame_fn(frame, t) makes the new
    picture (an oH x oW x 3 BGR numpy array), and a second ffmpeg encodes them again with the original sound. Returns 0 on success."""
    import numpy as np
    dec = [FFMPEG, "-hide_banner", "-nostdin", "-loglevel", "error", "-i", c.src, "-an", "-sn", "-dn",
           "-vf", f"scale={W}:{H},setsar=1", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    enc = [FFMPEG, "-hide_banner", "-nostdin", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24",
           "-s", f"{oW}x{oH}", "-r", fps_s, "-i", "-", "-i", c.src, "-map", "0:v:0", "-map", "1:a?",
           "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p"] + vcodec(18) + AAC + \
          ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-movflags", "+faststart", outp]
    log(label)
    pd = subprocess.Popen(dec, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
    pe = subprocess.Popen(enc, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
    errs, derrs = [], []
    te = threading.Thread(target=lambda: [errs.append(x.decode("utf-8", "replace").rstrip()) for x in pe.stderr], daemon=True)
    td = threading.Thread(target=lambda: [derrs.append(x.decode("utf-8", "replace").rstrip()) for x in pd.stderr], daemon=True)
    te.start()
    td.start()
    fsz = W * H * 3
    fi = 0
    ok = True
    try:
        while True:
            if cancel.is_set():
                ok = False
                break
            buf = pd.stdout.read(fsz)
            if len(buf) < fsz:
                break
            out = frame_fn(np.frombuffer(buf, np.uint8).reshape(H, W, 3), fi / fps)
            try:
                pe.stdin.write(out.tobytes())
            except (BrokenPipeError, OSError):
                ok = False
                break
            fi += 1
            if fi % 5 == 0:
                progress(min(0.99, fi / total))
    finally:
        try:
            pd.stdout.close()
        except Exception:  # noqa: BLE001
            pass
        if not ok:
            pd.kill()
        try:
            pe.stdin.close()
        except Exception:  # noqa: BLE001
            pass
        if not ok:
            pe.kill()
        pd.wait()
        pe.wait()
        te.join(timeout=5)
        td.join(timeout=5)

    def drop_partial():
        try:
            if os.path.exists(outp):
                os.remove(outp)
        except OSError:
            pass
    if not ok:
        if cancel.is_set():
            log("Cancelled.")
        else:
            for x in errs[-5:]:
                log(x)
        drop_partial()
        return 1
    if pe.returncode != 0 or fi == 0:
        for x in (errs or derrs)[-5:]:
            log(x)
        drop_partial()
        return pe.returncode or 1
    if pd.returncode not in (0, None) or derrs:
        log("Warning: the video could not be read to the end, so the result may be shorter than the original. " + (derrs[-1] if derrs else ""))
    progress(1.0)
    return 0


def _zoompan_job(c, o, outp):
    def run(log, progress, cancel):
        try:
            import numpy as np
            import cv2
        except ImportError:
            log("Zoom & Pan needs the OpenCV and numpy Python packages. Install them with: pip install opencv-python-headless numpy "
                "(the installer version of the app already has them, so if you see this there, please re-install).")
            return 1
        cv2.setNumThreads(max(1, (os.cpu_count() or 2) - 1))
        zk, pk = parse_zoompan(o.get("keys", ""))
        W, H, fps, fps_s = _video_geometry(c)
        if W < 16 or H < 16:
            log("Could not read the size of this video.")
            return 1
        oW, oH = zp_out_size(o, W, H)
        total = max(1, int(c.dur * fps))

        def frame_fn(frame, t):
            px, py = zp_pan_at(pk, t)
            return zp_render(np, cv2, frame, zp_window(W, H, oW, oH, zp_zoom_at(zk, t), px, py), oW, oH)
        return _frame_pipeline(c, outp, f"Zoom & Pan: {W}x{H} -> {oW}x{oH}, {len(zk)} zoom marker(s), {len(pk)} pan marker(s), about {total} pictures.",
                               frame_fn, W, H, oW, oH, fps, fps_s, total, log, progress, cancel)
    return run


class ZPProxy:
    """A small copy of the video kept in memory (JPEG pictures), so Zoom & Pan can be scrubbed and played at once
    without asking ffmpeg for a picture every time. Built in the background; early parts are usable while it grows."""
    PW, MAXF, MAXFPS = 640, 3000, 12.0

    def __init__(self, src):
        self.src, self.frames, self.fps = src, [], 1.0
        self.dur, self.W, self.H, self.pw, self.ph = 0.0, 0, 0, 0, 0
        self.done = self.failed = self.stopped = False
        self.proc = None
        self._last = (-1, None)

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def stop(self):
        self.stopped = True
        try:
            if self.proc is not None and self.proc.poll() is None:
                self.proc.kill()
        except Exception:  # noqa: BLE001
            pass

    def progress(self):
        if self.done:
            return 1.0
        return min(0.99, (len(self.frames) / self.fps) / self.dur) if self.dur > 0 else 0.0

    def _run(self):
        try:
            import numpy as np
            import cv2
            c = Ctx(self.src, None, "")
            W, H, _fps, _fs = _video_geometry(c)
            if W < 16 or H < 16 or not c.dur:
                raise ValueError("size or length unknown")
            self.dur, self.W, self.H = float(c.dur), W, H
            self.pw = min(self.PW, W) // 2 * 2
            self.ph = max(2, int(round(H * self.pw / float(W))) // 2 * 2)
            self.fps = max(0.2, min(self.MAXFPS, self.MAXF / max(1.0, self.dur)))
            cmd = [FFMPEG, "-hide_banner", "-nostdin", "-loglevel", "error", "-i", self.src, "-an", "-sn", "-dn",
                   "-vf", f"fps={self.fps:.4f},scale={W}:{H},setsar=1,scale={self.pw}:{self.ph}",
                   "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
            self.proc = tl_track(subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW))
            fsz = self.pw * self.ph * 3
            while not self.stopped:
                buf = self.proc.stdout.read(fsz)
                if len(buf) < fsz:
                    break
                ok, enc = cv2.imencode(".jpg", np.frombuffer(buf, np.uint8).reshape(self.ph, self.pw, 3), [cv2.IMWRITE_JPEG_QUALITY, 85])
                if ok:
                    self.frames.append(enc.tobytes())
            self.proc.wait()
            self.done = True
            if not self.frames:
                self.failed = True
        except Exception as e:  # noqa: BLE001
            write_log(f"zoom and pan preview copy failed: {e!r}")
            self.failed = True

    def frame(self, t):
        """The picture nearest to time t (the last one built so far if t is not reached yet), or None."""
        n = len(self.frames)
        if n == 0:
            return None
        i = min(max(0, int(t * self.fps + 0.5)), n - 1)
        if self._last[0] == i:
            return self._last[1]
        import numpy as np
        import cv2
        img = cv2.imdecode(np.frombuffer(self.frames[i], np.uint8), cv2.IMREAD_COLOR)
        self._last = (i, img)
        return img


def zp_live_result(np, cv2, frame, zk, pk, t, size_text):
    """The result at time t drawn from a (small) picture: same maths as the real render. Returns a BGR picture."""
    H, W = frame.shape[:2]
    m = re.match(r"\s*(\d+)\s*x\s*(\d+)", str(size_text or ""))
    if m and int(m.group(1)) > 0 and int(m.group(2)) > 0:
        a = int(m.group(1)) / float(int(m.group(2)))
        oW, oH = (W, max(2, int(round(W / a)))) if a >= 1 else (max(2, int(round(H * a))), H)
    else:
        oW, oH = W, H
    px, py = zp_pan_at(pk, t)
    return zp_render(np, cv2, frame, zp_window(W, H, oW, oH, zp_zoom_at(zk, t), px, py), oW, oH)


def zp_ppm(cv2, img, maxw, maxh):
    """A picture shrunk to fit maxw x maxh and packed for tkinter's PhotoImage (PPM, no PNG step)."""
    h, w = img.shape[:2]
    k = min(maxw / float(w), maxh / float(h))
    if abs(k - 1.0) > 1e-3:
        img = cv2.resize(img, (max(1, int(w * k)), max(1, int(h * k))), interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_LINEAR)
    rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
    return b"P6\n%d %d\n255\n" % (rgb.shape[1], rgb.shape[0]) + rgb.tobytes()


def zoompan_preview(o, src, t, out_png):
    """One picture of the result at time t (what the output looks like at that moment). True on success."""
    try:
        import numpy as np
        import cv2
        zk, pk = parse_zoompan(o.get("keys", ""))
    except (ImportError, ValueError):
        return False
    tmp = tempfile.mkdtemp(prefix="ffprev_")
    try:
        fp = os.path.join(tmp, "f.png")
        if not grab_frame(src, t, fp, box=None):
            return False
        frame = cv2.imdecode(np.fromfile(fp, np.uint8), cv2.IMREAD_COLOR)
        if frame is None:
            return False
        H, W = frame.shape[:2]
        oW, oH = zp_out_size(o, W, H)
        px, py = zp_pan_at(pk, t)
        out = zp_render(np, cv2, frame, zp_window(W, H, oW, oH, zp_zoom_at(zk, t), px, py), oW, oH)
        if max(oW, oH) > 960:  # a preview does not need to be big
            k = 960.0 / max(oW, oH)
            out = cv2.resize(out, (max(2, int(oW * k)), max(2, int(oH * k))), interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".png", out)
        if not ok:
            return False
        buf.tofile(out_png)
        return True
    except Exception as e:  # noqa: BLE001
        write_log(f"zoompan preview failed: {e!r}")
        return False
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@op("Video", "zoompan", "Zoom & Pan",
    [O("size", "Output size", "choice", ZP_SIZES[0], ZP_SIZES),
     O("keys", "Zoom and pan markers (use the timeline under the picture)", "text", "")],
    kind="video", tip="Zoom in and out and pan across the picture at different speeds, set with markers along the length of the video.")
def b_zoompan(o, c):
    zk, pk = parse_zoompan(o.get("keys", ""))
    if not zk and not pk:
        raise ValueError("Add at least one Zoom or Pan marker first (use the timeline under the picture).")
    outp = c.out("_zoompan", ".mp4")
    return [job([], outp, c.dur, func=_zoompan_job(c, o, outp), pc=True)]


# Unsharp mask.
@op("Effects & Colour", "sharpen", "Sharpen", [O("amt", "Strength (0.5-3)", "float", 1.0)])
def b_sharpen(o, c):
    return _vf(c, "_sharp", f"unsharp=5:5:{o['amt']}:5:5:0")


# hqdn3d video denoise.
@op("Effects & Colour", "vdenoise", "Denoise video", [O("amt", "Strength (1-10)", "float", 4)])
def b_vdenoise(o, c):
    return _vf(c, "_denoised", f"hqdn3d={o['amt']}:{o['amt']}:6:6")


# Vignette filter.
@op("Effects & Colour", "vignette", "Vignette (darkened corners)", [O("angle", "Strength (0.2-1.2, lower = stronger)", "float", 0.6)])
def b_vignette(o, c):
    return _vf(c, "_vignette", f"vignette=angle=PI*{o['angle']}")


# Chroma key: colorkey/chromakey over a solid colour or a chosen background image; similarity + edge softness options.
@op("Effects & Colour", "chroma", "Remove green screen (chroma key)",
    [O("key", "Key colour", default="0x00ff00"), O("sim", "Similarity (0.05-0.4)", "float", 0.15), O("blend", "Edge softness (0-0.3)", "float", 0.1),
     O("bgimg", "Background image (optional)", "file", ftype="image"), O("bgcol", "…or background colour", default="black")],
    tip="Replaces the key colour with a picture or a solid colour.")
def b_chroma(o, c):
    W, H = (c.w or 1280) // 2 * 2, (c.h or 720) // 2 * 2
    if o["bgimg"]:
        bg = ["-loop", "1", "-i", o["bgimg"]]
    else:
        bg = ["-f", "lavfi", "-i", f"color=c={o['bgcol']}:s={W}x{H}:r=30"]
    fc = f"[0:v]chromakey={o['key']}:{o['sim']}:{o['blend']}[fg];[1:v]scale={W}:{H},setsar=1[bg];[bg][fg]overlay=shortest=1[v]"
    return [job(["-i", c.src] + bg + ["-filter_complex", fc, "-map", "[v]", "-map", "0:a?"] + vcodec() + AAC, c.out("_keyed", ".mp4"), c.dur)]


# Fade picture and (optionally) sound in/out, to/from black or white.
@op("Effects & Colour", "vfade", "Fade in / out (picture + sound)",
    [O("fin", "Fade in (seconds)", "float", 1), O("fout", "Fade out (seconds)", "float", 1),
     O("col", "Fade to / from", "choice", "black", ["black", "white"])])
def b_vfade(o, c):
    fin, fout = float(o["fin"]), float(o["fout"])
    st = max(0, c.dur - fout)
    vf = f"fade=t=in:st=0:d={fin}:color={o['col']},fade=t=out:st={st}:d={fout}:color={o['col']}"
    a = ["-i", c.src, "-vf", vf]
    if c.has_a:
        a += ["-af", f"afade=t=in:st=0:d={fin},afade=t=out:st={st}:d={fout}"]
    return [job(a + vcodec() + AAC, c.out("_fade", ".mp4"), c.dur)]


# Black & white or sepia (colorchannelmixer).
@op("Effects & Colour", "bw", "Black and white", [O("tone", "Look", "choice", "Black & white", ["Black & white", "Sepia"])])
def b_bw(o, c):
    if o["tone"] == "Sepia":
        vf = "colorchannelmixer=.393:.769:.189:0:.349:.686:.168:0:.272:.534:.131"
    else:
        vf = "hue=s=0"
    return _vf(c, "_bw", vf)


# Speed ramp: ONE filter_complex - trim into before / section / after, change the speed of the middle part (setpts + atempo), concat the three.
@op("Effects & Colour", "ramp", "Speed ramp (slow down or speed up a section)",
    [O("s", "Section starts at (seconds)", "float", 1), O("e", "Section ends at (seconds)", "float", 3),
     O("f", "Speed in the section (0.25 = slow-mo, 3 = fast)", "float", 0.4)])
def b_ramp(o, c):
    s, e, f = float(o["s"]), float(o["e"]), float(o["f"])
    if not (0 < s < e < c.dur):
        raise ValueError("Start and end must be inside the video, with start before end.")
    fc = (f"[0:v]trim=0:{s},setpts=PTS-STARTPTS[v0];[0:v]trim={s}:{e},setpts=(PTS-STARTPTS)/{f}[v1];[0:v]trim={e},setpts=PTS-STARTPTS[v2];")
    if c.has_a:
        fc += (f"[0:a]atrim=0:{s},asetpts=PTS-STARTPTS[a0];[0:a]atrim={s}:{e},asetpts=PTS-STARTPTS,{atempo(f)}[a1];"
               f"[0:a]atrim={e},asetpts=PTS-STARTPTS[a2];[v0][a0][v1][a1][v2][a2]concat=n=3:v=1:a=1[v][a]")
        maps = ["-map", "[v]", "-map", "[a]"]
    else:
        fc += "[v0][v1][v2]concat=n=3:v=1:a=0[v]"
        maps = ["-map", "[v]"]
    return [job(["-i", c.src, "-filter_complex", fc] + maps + vcodec() + (AAC if c.has_a else []), c.out("_ramp", ".mp4"), c.dur)]


# Deinterlace with yadif.
@op("Effects & Colour", "deinterlace", "Deinterlace old footage")
def b_deint(o, c):
    return _vf(c, "_deint", "yadif=mode=0")


CATEGORIES = ["Video", "Format & Quality", "Audio", "Combine", "Text & Subtitles", "Effects & Colour", "Images & Frames", "Analysis", "Streaming"]


# --- 7. ENGINE ---------------------------------------------------------------
#  Everything from here down to the settings section runs jobs. It is GUI-free,
#  which is why --selftest can exercise it on a headless server.
# --------------------------------------------------------------------------- engine
# Default value of every option of a spec, keyed by option key (used for the dialogs and the self-test).
def default_opts(spec):
    return {s["key"]: s["default"] for s in spec["opts"]}


# Does this file suit the operation's kind? (e.g. audio ops accept audio files or videos with sound; image ops accept images.) Used to skip wrong files in batch mode.
def kind_ok(spec, info, ext):
    k = spec["kind"]
    if k == "image":
        return ext in IMAGE_EXT
    if k == "sub":
        return ext in SUB_EXT
    if k == "video":
        return info["has_v"]
    if k == "audio":
        return info["has_a"] and not info["has_v"]
    return info["has_v"] or info["has_a"]


# Extensions that count for a kind - drives file-dialog filters and folder scanning.
def kind_exts(kind):
    return {"video": VIDEO_EXT, "audio": AUDIO_EXT, "image": IMAGE_EXT, "sub": SUB_EXT}.get(kind, VIDEO_EXT | AUDIO_EXT)


# Remembers the commands of the most recent file so 'Copy last command' works after a run.
LAST_CMDS = []  # ffmpeg commands (copy-paste form) of the file most recently processed


# Render a job as a full ffmpeg command line. clean=True returns the copy-and-paste friendly form (no -progress flags).
def job_cmd(j, clean=False):
    """Full ffmpeg argument list for a job. clean=True gives the tidy copy-paste form."""
    if clean:
        cmd = ["ffmpeg", "-y"] + j["args"]
    else:
        level = "info" if j.get("info") else "warning"
        cmd = [FFMPEG, "-hide_banner", "-nostdin", "-y", "-loglevel", level, "-nostats", "-progress", "pipe:1"] + j["args"]
    if j.get("out") and not j.get("raw_out"):
        cmd.append(j["out"])
    return cmd


# Run ONE job. Two kinds:
#    * func job  -> call j["func"](log) (pure Python, e.g. the full report)
#    * ffmpeg job -> spawn ffmpeg with -progress pipe:1, parse out_time to drive
#      the progress callback, honour `cancel` (kills the process), and return
#      (ok, output_text). Output lines are forwarded to `log`.
def run_job(j, log, progress, cancel, show_cmd=False):
    """Runs one job dict. Returns the process return code."""
    if j.get("func"):
        # func jobs flagged pc=True also get the progress callback and the cancel event (the Face Blur engine uses them)
        return j["func"](log, progress, cancel) if j.get("pc") else j["func"](log)
    if j.get("mkdir"):
        os.makedirs(j["mkdir"], exist_ok=True)
    cmd = job_cmd(j)
    LAST_CMDS.append(subprocess.list2cmdline(job_cmd(j, clean=True)))
    if show_cmd:
        log("> " + subprocess.list2cmdline(cmd))
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                         cwd=j.get("cwd"), creationflags=NO_WINDOW)
    tl_track(p)  # remembered, so it is killed if the program is closed while it runs

    def _watch():  # Cancel stops ffmpeg at once, even when it is busy and not printing progress
        while p.poll() is None:
            if cancel.is_set():
                try:
                    p.kill()
                except OSError:
                    pass
                return
            time.sleep(0.2)
    threading.Thread(target=_watch, daemon=True).start()
    err = []
    t = threading.Thread(target=lambda: [err.append(x.rstrip()) for x in p.stderr], daemon=True)
    t.start()
    dur = j.get("dur") or 0
    for line in p.stdout:
        if cancel.is_set():
            p.kill()
            break
        if dur and line.startswith("out_time_us="):
            try:
                progress(min(1.0, int(line.split("=")[1]) / 1e6 / dur))
            except ValueError:
                pass
    p.wait()
    t.join(timeout=5)
    lines = err
    if j.get("show"):
        lines = [x for x in err if re.search(j["show"], x)] or ["(nothing found)"]
    elif j.get("tail"):
        lines = err[-j["tail"]:]
    elif p.returncode == 0:
        lines = [x for x in err if x.strip()][-5:]
    for x in lines:
        log(x)
    progress(1.0)
    return p.returncode


# Paths of everything a job list will create (used for the self-test and 'open output folder').
def output_paths(j):
    if j.get("tmpout"):
        return []
    if j.get("outs"):
        return list(j["outs"]) + ([j["out"]] if j.get("out") else [])
    return [j["out"]] if j.get("out") else []


# Run an operation over a list of files:
#    for each file -> make a Ctx -> check kind_ok -> call the builder -> run each
#    job. If a GPU (NVENC) run fails, retry once on the CPU and switch the GPU
#    checkbox state off. Failures write the full command + output to the log.
#    Returns (ok_count, fail_count, output_paths).
def execute(spec, opts, files, outdir, log, progress, cancel, show_cmd=False):
    """Run spec on every file. Returns (ok_count, fail_count, outputs)."""
    ok = fail = 0
    outputs = []
    if outdir:
        os.makedirs(outdir, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="ffstudio_")
    try:
        for fi, f in enumerate(files):
            if cancel.is_set():
                break
            log(f"\n=== {Path(f).name} ===")
            del LAST_CMDS[:]
            try:
                c = Ctx(f, outdir, tmp)
                if not kind_ok(spec, c.info, c.ext):
                    log("Skipped: this operation does not apply to this kind of file.")
                    write_log(f"Skipped '{spec['id']}' on {f}: not applicable to this kind of file.")
                    fail += 1
                    continue
                jobs = spec["fn"](opts, c)
            except Exception as e:  # noqa: BLE001
                log(f"Error: {e}")
                write_log(f"ERROR building '{spec['id']}' for {f}: {e!r}")
                fail += 1
                continue
            good = False
            for attempt in (1, 2):
                cap = []

                def log2(m, cap=cap):
                    cap.append(str(m))
                    log(m)
                good, new_outs = True, []
                for ji, j in enumerate(jobs):
                    base = (fi + ji / len(jobs)) / len(files)
                    span = 1.0 / (len(files) * len(jobs))
                    rc = run_job(j, log2, lambda fr, b=base, s=span: progress(b + fr * s), cancel, show_cmd)
                    if rc != 0:
                        good = False
                        log(f"ffmpeg failed (exit {rc}).")
                        break
                    new_outs.extend(output_paths(j))
                if good:
                    outputs.extend(new_outs)
                    break
                enc_ = GPU_ENCODERS[STATE["gpu_enc"]]
                if attempt == 1 and STATE["gpu"] and not cancel.is_set() and any(t_ in x.lower() for x in cap for t_ in enc_["tag"]):
                    STATE["gpu"] = False
                    write_log(f"{enc_['label']} failed for '{spec['id']}' on {Path(f).name}; switched to CPU. ffmpeg said:\n" + "\n".join(cap[-15:]))
                    log(f"The GPU encoder ({enc_['label']}) failed on this computer, so I switched to CPU encoding and am retrying. "
                        "(GPU stays off until you restart the app.)")
                    try:
                        jobs = spec["fn"](opts, c)
                    except Exception as e:  # noqa: BLE001
                        log(f"Error: {e}")
                        break
                    continue
                break
            if not good and not cancel.is_set():
                write_log(f"FAILED operation '{spec['id']}' on {f}\noptions: {opts}\n" + "\n".join(cap[-40:]))
                log(f"Details saved to {LOG_FILE}")
            ok, fail = (ok + 1, fail) if good else (ok, fail + 1)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    progress(1.0)
    return ok, fail, outputs


# Turn the dialog's raw string values into typed values (int/float/bool/file lists). Raises ValueError for a bad number, which the GUI shows as 'One of the numbers isn't valid.'
def convert_opts(spec, raw):
    out = {}
    for s in spec["opts"]:
        v = raw.get(s["key"], s["default"])
        t = s["type"]
        if t == "int":
            v = int(float(v))
        elif t == "float":
            v = float(v)
        elif t == "bool":
            v = bool(v)
        elif t == "files":
            v = list(v)
        else:
            v = str(v).strip()
        out[s["key"]] = v
    return out


# --------------------------------------------------------------------------- settings
# --- 8. COPY-COMMAND / LIVE PREVIEW / QUEUE ---------------------------------
#  GUI-independent pieces that the dialog windows lean on.
# --------------------------------------------------------------------------- copy command / preview / queue (engine)
# Format seconds as MMM:SS:mmm - the same format tsec() parses back, so sliders and text boxes round-trip.
def fmt_ms(t):
    """Seconds -> 'MMM:SS:mmm' (minutes:seconds:milliseconds), the format the time boxes use."""
    ms = max(0, int(round(float(t) * 1000)))
    return f"{ms // 60000:03d}:{ms // 1000 % 60:02d}:{ms % 1000:03d}"


# Tiny, safe arithmetic evaluator (parses with ast, never eval()) for ffmpeg size expressions like min(iw,ih) or (iw-ow)/2, so the crop sliders can show real numbers.
def eval_expr(txt, env):
    """Evaluate a simple ffmpeg size expression like 'min(iw,ih)' or '(iw-ow)/2'. Returns a float, or None if it can't."""
    import ast
    import operator
    binops = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}

    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) and not isinstance(n.value, bool):
            return float(n.value)
        if isinstance(n, ast.Name) and n.id in env:
            return float(env[n.id])
        if isinstance(n, ast.BinOp) and type(n.op) in binops:
            return binops[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.UAdd)):
            v = ev(n.operand)
            return -v if isinstance(n.op, ast.USub) else v
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in ("min", "max") and not n.keywords and n.args:
            return (min if n.func.id == "min" else max)(*[ev(a) for a in n.args])
        raise ValueError("unsupported")
    try:
        return ev(ast.parse(str(txt).strip(), mode="eval"))
    except (ValueError, SyntaxError, ZeroDivisionError, TypeError, RecursionError):
        return None


# Options that get a slider in their window: (operation id, option key) -> (kind, low, high)
# kinds: pos = a time inside the clip (high = clip length), posend = same but far right means "to the end" (blank),
#        len = a length in seconds, num = a plain number, cw/ch/cx/cy = crop width/height/x/y in pixels
# Which options get a slider in which operation, and what kind: pos/posend (time), len (duration), num/inum (numbers), cw/ch/cx/cy (crop box). Min/max can be expressions of the video's duration/width/height.
SLIDERS = {
    ("trim", "start"): ("pos", 0, None), ("trim", "end"): ("posend", 0, None),
    ("atrim", "start"): ("pos", 0, None), ("atrim", "end"): ("posend", 0, None),
    ("thumb", "t"): ("pos", 0, None),
    ("gif", "start"): ("pos", 0, None), ("gif", "dur"): ("len", 0.5, 30), ("gif", "fps"): ("num", 1, 30), ("gif", "w"): ("num", 120, 1280),
    ("freeze", "t"): ("pos", 0, None), ("freeze", "d"): ("len", 0.5, 20),
    ("split", "seconds"): ("len", 1, None),
    ("silence", "db"): ("num", -90, -10), ("silence", "secs"): ("len", 0.1, 5),
    ("fade", "fin"): ("len", 0, 10), ("fade", "fout"): ("len", 0, 10),
    ("vfade", "fin"): ("len", 0, 10), ("vfade", "fout"): ("len", 0, 10),
    ("crossfade", "tr"): ("len", 0.1, 5),
    ("drawtext", "start"): ("pos", 0, None), ("drawtext", "end"): ("posend", 0, None),
    **{(t_, k_): v_ for t_ in ("looks", "grade", "stylise", "fixups") for k_, v_ in (("start", ("pos", 0, None)), ("end", ("posend", 0, None)), ("amt", ("inum", 0, 100)), ("amt2", ("inum", 0, 100)))},
    ("timer", "from"): ("num", 1, 600),
    ("ramp", "s"): ("len", 0, None), ("ramp", "e"): ("len", 0, None),
    ("faceblur", "size"): ("inum", 50, 400), ("faceblur", "strength"): ("inum", 1, 100), ("faceblurphoto", "size"): ("inum", 50, 400), ("faceblurphoto", "strength"): ("inum", 1, 100), ("faceblur", "hold"): ("num", 0, 3),
    ("resize", "width"): ("inum", 160, 3840), ("resize", "height"): ("inum", 120, 2160),
    ("crop", "w"): ("cw", 2, None), ("crop", "h"): ("ch", 2, None), ("crop", "x"): ("cx", 0, None), ("crop", "y"): ("cy", 0, None),
}


# Look an operation up by id (queue items store ids, not functions).
def find_op(op_id):
    return next((s for s in OPS if s["id"] == op_id), None)


# Build the printable ffmpeg commands for a spec + options + file, without running anything ('Copy ffmpeg command' button).
def format_commands(spec, opts, f, outdir=None):
    """The ffmpeg command line(s) an operation would run on file f, as text to paste into a terminal. Runs nothing."""
    tmp = tempfile.mkdtemp(prefix="ffstudio_")
    try:
        c = Ctx(f, outdir, tmp)
        if not kind_ok(spec, c.info, c.ext):
            raise ValueError("This operation does not apply to this kind of file.")
        out = []
        for j in spec["fn"](opts, c):
            if j.get("func"):
                out.append("REM (built-in step - no ffmpeg command)")
            else:
                out.append(subprocess.list2cmdline(job_cmd(j, clean=True)))
        return "\n".join(out)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# Grab one frame as PNG at time t with an optional filter, scaled to fit a box - the basis of every preview.
def grab_frame(path, t, out_png, vf="", box=(420, 240)):
    """Save one frame at time t (seconds) as a PNG scaled to fit inside box (box=None: full size). Returns True on success."""
    parts = [vf] if vf else []
    if box:
        parts.append(f"scale=w={box[0]}:h={box[1]}:force_original_aspect_ratio=decrease")
    cmd = [FFMPEG, "-hide_banner", "-nostdin", "-y", "-loglevel", "error", "-ss", f"{max(0.0, t):.3f}", "-i", path, "-frames:v", "1"]
    if parts:
        cmd += ["-vf", ",".join(parts)]
    cmd.append(out_png)
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=30, creationflags=NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0 and os.path.exists(out_png) and os.path.getsize(out_png) > 0


# Film strip for the Trim window: one PNG of small thumbnails tiled across the whole video.
#  Cached in the temp folder (keyed by file path, date and size) so reopening is instant.
def make_strip(path, dur, w, h, cw=560, th=48):
    """Return (png_path, width, height) of a tiled film strip, or (None, 0, 0) if it can't be made."""
    if dur <= 0 or w <= 0 or h <= 0:
        return None, 0, 0
    n = max(4, int(round(cw / max(1.0, th * w / h))))  # whole thumbnails that fill the strip width
    tw = max(24, (cw // n) // 2 * 2)
    th = max(28, min(84, int(round(tw * h / w / 2.0)) * 2))
    try:
        st_ = os.stat(path)
        key = f"{path}|{st_.st_mtime_ns}|{st_.st_size}|{tw}|{th}|{n}"
        d = os.path.join(tempfile.gettempdir(), "om_video_studio_strips")
        os.makedirs(d, exist_ok=True)
    except OSError:
        return None, 0, 0
    out = os.path.join(d, hashlib.md5(key.encode("utf-8", "replace")).hexdigest() + ".png")
    if os.path.exists(out) and os.path.getsize(out) > 0:
        sw, sh = png_size(out)
        return (out, sw, sh) if sw else (None, 0, 0)
    vf = (f"fps={n}/{dur:.3f},scale={tw}:{th}:force_original_aspect_ratio=decrease,"
          f"pad={tw}:{th}:(ow-iw)/2:(oh-ih)/2:color=black,tile={n}x1")
    part = out[:-4] + ".part.png"
    cmd = [FFMPEG, "-hide_banner", "-nostdin", "-y", "-loglevel", "error"]
    if dur > 180:
        cmd += ["-skip_frame", "nokey"]  # long video: decode keyframes only so the strip appears quickly
    cmd += ["-i", path, "-an", "-sn", "-vf", vf, "-frames:v", "1", part]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=240, creationflags=NO_WINDOW)
        if r.returncode != 0 or not os.path.exists(part) or os.path.getsize(part) == 0:
            return None, 0, 0
        os.replace(part, out)
    except (OSError, subprocess.SubprocessError):
        return None, 0, 0
    sw, sh = png_size(out)
    return (out, sw, sh) if sw else (None, 0, 0)


# Scrub cache for the Trim window: small frames (about one per second, at most ~300) saved as
#  s_00001.png, s_00002.png ... so the preview can show something instantly while a handle is
#  dragged (the sharp exact frame follows). Kept in the temp folder, keyed by the file; old
#  caches are removed after 3 days. Frame k is the picture at time (k-1) * step.
SCRUB_BOX = (280, 158)

# Which operations get the film strip with handles in their window, and which boxes the two handles control.
#  a / b = option keys; mode "range" = a is the start time and b the end time, "window" = a is the start
#  and b the LENGTH (Make a GIF); fa / fb = how a value is written into the box ("ms" = 001:22:400 like the
#  sliders use, "num" = plain seconds); blank = an empty end box means "until the end of the file".
STRIP_OPS = {
    "trim": dict(a="start", b="end", mode="range", fa="ms", fb="ms", blank=True, bottom=True),
    "atrim": dict(a="start", b="end", mode="range", fa="ms", fb="ms", blank=True, audio=True),
    "drawtext": dict(a="start", b="end", mode="range", fa="ms", fb="ms", blank=True),
    "looks": dict(a="start", b="end", mode="range", fa="ms", fb="ms", blank=True),
    "grade": dict(a="start", b="end", mode="range", fa="ms", fb="ms", blank=True),
    "stylise": dict(a="start", b="end", mode="range", fa="ms", fb="ms", blank=True),
    "fixups": dict(a="start", b="end", mode="range", fa="ms", fb="ms", blank=True, logos=True),
    "ramp": dict(a="s", b="e", mode="range", fa="num", fb="num", blank=False),
    "gif": dict(a="start", b="dur", mode="window", fa="ms", fb="num", blank=False),
}


def make_wave(path, dur, cw, th=64, t0=0.0, tlen=None):
    """Waveform picture for audio files (the film strip of an audio file). Returns (png_path, width, height)."""
    if dur <= 0:
        return None, 0, 0
    try:
        st_ = os.stat(path)
        key = f"{path}|{st_.st_mtime_ns}|{st_.st_size}|wave|{cw}|{th}|{t0:.3f}|{tlen}"
        d = os.path.join(tempfile.gettempdir(), "om_video_studio_strips")
        os.makedirs(d, exist_ok=True)
    except OSError:
        return None, 0, 0
    out = os.path.join(d, hashlib.md5(key.encode("utf-8", "replace")).hexdigest() + ".png")
    if os.path.exists(out) and os.path.getsize(out) > 0:
        sw, sh = png_size(out)
        return (out, sw, sh) if sw else (None, 0, 0)
    part = out[:-4] + ".part.png"
    seek = ["-ss", f"{t0:.3f}", "-t", f"{tlen:.3f}"] if tlen else []  # zoomed view: only draw that part of the file
    cmd = [FFMPEG, "-hide_banner", "-nostdin", "-y", "-loglevel", "error"] + seek + ["-i", path, "-vn", "-filter_complex",
           f"aformat=channel_layouts=mono,showwavespic=s={cw}x{th}:colors=0x4fa3e0", "-frames:v", "1", part]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=240, creationflags=NO_WINDOW)
        if r.returncode != 0 or not os.path.exists(part) or os.path.getsize(part) == 0:
            return None, 0, 0
        os.replace(part, out)
    except (OSError, subprocess.SubprocessError):
        return None, 0, 0
    sw, sh = png_size(out)
    return (out, sw, sh) if sw else (None, 0, 0)


def scrub_dir_for(path, step):
    try:
        st_ = os.stat(path)
    except OSError:
        return None
    key = f"{path}|{st_.st_mtime_ns}|{st_.st_size}|{step:.3f}|{SCRUB_BOX}"
    base = os.path.join(tempfile.gettempdir(), "om_video_studio_scrub")
    try:
        os.makedirs(base, exist_ok=True)
        now = time.time()
        for n_ in os.listdir(base):  # tidy up caches nobody has used for 3 days
            pth = os.path.join(base, n_)
            if os.path.isdir(pth) and now - os.path.getmtime(pth) > 3 * 86400:
                shutil.rmtree(pth, ignore_errors=True)
    except OSError:
        pass
    return os.path.join(base, hashlib.md5(key.encode("utf-8", "replace")).hexdigest())


def make_scrub(path, dur, outdir, step):
    """Fill outdir with small frames every `step` seconds. Returns True when finished (or already cached)."""
    done = os.path.join(outdir, "ok")
    if os.path.exists(done):
        try:
            os.utime(outdir)
        except OSError:
            pass
        return True
    os.makedirs(outdir, exist_ok=True)
    vf = f"fps=1/{step:.3f},scale={SCRUB_BOX[0]}:{SCRUB_BOX[1]}:force_original_aspect_ratio=decrease"
    cmd = [FFMPEG, "-hide_banner", "-nostdin", "-y", "-loglevel", "error"]
    if dur > 180:
        cmd += ["-skip_frame", "nokey"]
    cmd += ["-i", path, "-an", "-sn", "-vf", vf, os.path.join(outdir, "s_%05d.png")]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=900, creationflags=NO_WINDOW)
        if r.returncode != 0:
            return False
        with open(done, "w") as f:
            f.write("ok")
        return True
    except (OSError, subprocess.SubprocessError):
        return False


# Encoder-only ffmpeg flags (codec, CRF, preset...) that preview_frame removes from a job's arguments so a single-frame preview can be produced from the same command.
_STRIP1 = {"-c:v", "-crf", "-preset", "-pix_fmt", "-profile:v", "-c:a", "-b:a", "-ar", "-ac", "-movflags", "-b:v", "-maxrate",
           "-bufsize", "-cq", "-rc", "-tune", "-level", "-c", "-codec", "-acodec", "-vcodec", "-b:a:0"}


# Read width/height straight from a PNG header (no imaging library needed).
def png_size(path):
    """(width, height) of a PNG file, or (0, 0)."""
    try:
        with open(path, "rb") as f:
            h = f.read(24)
        if h[:8] == b"\x89PNG\r\n\x1a\n":
            return int.from_bytes(h[16:20], "big"), int.from_bytes(h[20:24], "big")
    except OSError:
        pass
    return 0, 0


# Render the 'after' picture for the live preview using the same filter the real job would use.
def preview_frame(spec, opts, src, t, out_png):
    """Render ONE frame of what an operation would do (its real filters, no encoding) to a PNG. True on success."""
    if spec["id"] in ("faceblur", "faceblurphoto"):
        return faceblur_preview(opts, src, t, out_png)
    if spec["id"] == "zoompan":
        return zoompan_preview(opts, src, t, out_png)
    if spec["id"] == "blur" and (str(opts.get("shapes") or "").strip() or not str(opts.get("kind") or BLUR_KINDS[0]).startswith("Box")):
        return blur_preview(opts, src, t, out_png)
    tmp = tempfile.mkdtemp(prefix="ffprev_")
    try:
        c = Ctx(src, tmp, tmp)
        if spec["id"] in _FX_IDS:
            opts = dict(opts, __slack=0.12)
        j = next((x for x in spec["fn"](opts, c) if not x.get("func") and not x.get("raw_out")), None)
        if not j or "-i" not in j["args"]:
            return False
        a, out, i = list(j["args"]), [], 0
        while i < len(a):
            if a[i] in _STRIP1 and i + 1 < len(a):
                i += 2
                continue
            if a[i] == "-map" and i + 1 < len(a) and re.search(r"^\[?a|:a", a[i + 1]):
                i += 2
                continue
            out.append(a[i])
            i += 1
        if "-ss" not in out:
            k = out.index("-i")
            out[k:k] = (["-copyts"] if spec["id"] in _FX_IDS else []) + ["-ss", f"{max(0.0, t):.3f}"]  # -copyts: the effect's Start/End times stay the real ones
        cmd = [FFMPEG, "-hide_banner", "-nostdin", "-y", "-loglevel", "error"] + out + ["-an", "-frames:v", "1", out_png]
        r = subprocess.run(cmd, capture_output=True, timeout=40, cwd=j.get("cwd"), creationflags=NO_WINDOW)
        return r.returncode == 0 and os.path.exists(out_png) and os.path.getsize(out_png) > 0
    except Exception:  # noqa: BLE001
        return False
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# Play a short sample: renders a few seconds of what an operation would do (its real settings, so you
#  see or hear the result before running the whole job), then ffplay plays it. Only for operations in
#  SAMPLE_OPS: effects, geometry, text and audio operations that work on one input. Operations that
#  look at the time of the picture (title, timer, speed ramp) keep their real timeline by seeking on
#  the OUTPUT side; everything else seeks on the input side (fast).
SAMPLE_OPS = {"looks", "grade", "stylise", "fixups", "colour", "sharpen", "vdenoise", "vignette", "chroma", "vfade", "bw", "ramp", "deinterlace",
              "resize", "crop", "rotate", "flip", "aspect", "speed", "reverse", "drawtext", "timer", "watermark",
              "loudnorm", "volume", "tempo", "pitch", "denoise", "eq", "fade", "mix", "narration"}
_FX_IDS = ("looks", "grade", "stylise", "fixups")
_OUT_SEEK_OPS = {"drawtext", "timer", "ramp", "looks", "grade", "stylise", "fixups"}
_FROM_START_OPS = {"vfade", "fade"}
_AUDIO_OUT = {".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg", ".opus", ".wma", ".mka"}


def sample_start(spec, opts, dur, secs):
    """Where in the file the sample should begin (seconds)."""
    if spec["id"] in _FROM_START_OPS:
        return 0.0
    try:
        if spec["id"] == "drawtext":
            return max(0.0, tsec(opts.get("start") or "0") - 1.0)
        if spec["id"] == "ramp":
            return max(0.0, float(opts.get("s") or 0) - 1.0)
        if spec["id"] in _FX_IDS and str(opts.get("start") or "").strip():
            return max(0.0, tsec(opts["start"]) - 1.0)
    except (ValueError, TypeError):
        pass
    return max(0.0, min(dur / 3.0, dur - secs)) if dur else 0.0


def make_sample(spec, opts, src, t0, secs, out_dir):
    """Render the sample into out_dir. Returns (path, is_audio_only). Raises ValueError with a plain message."""
    tmp = tempfile.mkdtemp(prefix="ffsamp_")
    try:
        c = Ctx(src, tmp, tmp)
        j = next((x for x in spec["fn"](opts, c) if not x.get("func") and not x.get("raw_out") and x.get("out")), None)
        if not j or "-i" not in j["args"]:
            raise ValueError("A sample isn't available for this operation.")
        a = list(j["args"])
        if "-preset" in a and a.index("-preset") + 1 < len(a):
            a[a.index("-preset") + 1] = "ultrafast"  # a sample only needs to be quick
        if spec["id"] in _OUT_SEEK_OPS:
            a += ["-ss", f"{t0:.3f}", "-t", f"{secs}"]
        else:
            if "-ss" not in a:
                k = a.index("-i")
                a[k:k] = ["-ss", f"{t0:.3f}", "-t", f"{secs + 1}"]  # limit the INPUT too, so Reverse doesn't load the whole clip
            a += ["-t", f"{secs}"]
        ext = Path(j["out"]).suffix or ".mp4"
        out = os.path.join(out_dir, "sample" + ext)
        if os.path.exists(out):
            os.remove(out)
        cmd = [FFMPEG, "-hide_banner", "-nostdin", "-y", "-loglevel", "error"] + a + [out]
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240,
                           cwd=j.get("cwd"), creationflags=NO_WINDOW)
        if r.returncode != 0 or not os.path.exists(out) or os.path.getsize(out) == 0:
            tail = (r.stderr or "").strip().splitlines()[-1:] or ["unknown error"]
            raise ValueError("Couldn't make the sample: " + tail[0][:160])
        return out, ext.lower() in _AUDIO_OUT
    except subprocess.SubprocessError as e:
        raise ValueError(f"Couldn't make the sample: {e}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# Turn the chosen path (file / folder / multi-selection) into the actual list of files for this operation, honouring folder_one and kind filters.
def resolve_files(spec, opts, path, multi=None):
    """Work out which files an operation runs on. Returns (files, opts, error_message_or_None)."""
    needs_extra = any(s["type"] in ("file", "files") for s in spec["opts"])
    extras = list(opts.get("files", [])) if spec.get("folder_one") else []
    if (spec.get("folder_one") and extras and not multi
            and (not path or not os.path.exists(path) or (os.path.isfile(path) and Path(path).suffix.lower() not in kind_exts(spec["kind"])))):
        # clips/photos were listed in the window and the input box is empty or holds something else: use the listed ones
        return [extras[0]], {**opts, "files": extras[1:]}, None
    if multi:
        files = [f for f in multi if os.path.isfile(f)]
        if not files:
            return [], opts, "None of the selected files exist."
    elif not path or not os.path.exists(path):
        return [], opts, "Choose a file or a folder first."
    elif os.path.isdir(path):
        exts = kind_exts(spec["kind"])
        files = sorted(str(f) for f in Path(path).iterdir() if f.is_file() and f.suffix.lower() in exts)
        if not files:
            return [], opts, "No matching files in that folder."
    else:
        return [path], opts, None
    if needs_extra and not spec.get("folder_one"):
        return [], opts, "This operation needs extra files, so it can't run on several files at once. Pick a single file."
    if spec.get("folder_one"):
        opts = dict(opts)
        opts["files"] = files[1:] + extras
        files = files[:1]
    return files, opts, None


# Run queued items one after another through execute(); returns total ok / fail counts.
def run_queue(items, log, progress, cancel, show_cmd=False):
    """items: list of dicts {spec, opts, files, outdir}. Runs them one after another. Returns (ok, fail, outputs)."""
    ok = fail = 0
    outs = []
    n = len(items)
    for i, it in enumerate(items):
        if cancel.is_set():
            log(f"Queue cancelled - {n - i} job(s) not started.")
            break
        log(f"\n##### Queue {i + 1}/{n}: {it['spec']['label']}  ({len(it['files'])} file{'s' if len(it['files']) != 1 else ''})")
        o_, f_, outs_ = execute(it["spec"], it["opts"], it["files"], it.get("outdir"), log,
                                lambda fr, i=i: progress((i + fr) / n), cancel, show_cmd)
        ok, fail = ok + o_, fail + f_
        outs.extend(outs_)
    progress(1.0)
    return ok, fail, outs


# --- 9. SETTINGS & STARTUP SOUND -------------------------------------------
#  ~/.om_video_studio.json keeps: theme, language, font size, recent files,
#  favourites, last-used option values, GPU/sound switches. Both functions
#  swallow errors - settings must never stop the app starting.
def load_settings():
    try:
        return json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_settings(d):
    try:
        SETTINGS_PATH.write_text(json.dumps(d, indent=2), encoding="utf-8")
    except Exception:
        pass


# Optional start-up jingle bundled in Resource/. play_startup_sound plays it asynchronously on Windows via winsound / MCI; silently does nothing elsewhere.
STARTUP_SOUND = RES_DIR / "Resource" / "Whips _the_Llama_Ass.mp3"


def play_startup_sound():
    """Play the launch sound. Windows: convert the mp3 to a small wav with ffmpeg, then play it with winsound
    (standard library, same path as normal Windows sounds). Fallback: ffplay. Turn off with
    "startup_sound": false in the settings file. Every step is written to om_video_studio_log.txt."""
    if not load_settings().get("startup_sound", True):
        return
    try:
        import atexit
        snd = STARTUP_SOUND
        if not snd.exists():  # fall back to any mp3 in the Resource folder (handles renamed files)
            found = sorted(snd.parent.glob("*.mp3")) if snd.parent.is_dir() else []
            if not found:  # normal for the public installer: it ships without a sound
                return
            snd = found[0]
        if os.name == "nt":
            try:
                import winsound
                wav = Path(tempfile.gettempdir()) / "om_video_studio_start.wav"
                r = subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-i", str(snd), "-vn", "-acodec", "pcm_s16le",
                                    "-ar", "44100", "-ac", "2", str(wav)], capture_output=True, text=True, encoding="utf-8",
                                   errors="replace", creationflags=NO_WINDOW, timeout=20)
                if r.returncode == 0 and wav.exists():
                    winsound.PlaySound(str(wav), winsound.SND_FILENAME | winsound.SND_ASYNC)
                    write_log(f"Startup sound: playing {snd.name} via winsound")
                    return
                write_log("Startup sound: wav conversion failed: " + (r.stderr or "")[-300:])
            except Exception as e:  # noqa: BLE001
                write_log(f"Startup sound: winsound path failed: {e!r}")
        if IS_MAC:  # afplay plays mp3 directly
            try:
                subprocess.Popen(["afplay", str(snd)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                write_log(f"Startup sound: playing {snd.name} via afplay")
                return
            except Exception as e:  # noqa: BLE001
                write_log(f"Startup sound: afplay failed: {e!r}")
        ffplay = find_tool("ffplay") or str(Path(FFMPEG).with_name("ffplay" + (".exe" if os.name == "nt" else "")))
        if os.path.exists(ffplay):
            proc = subprocess.Popen([ffplay, "-nodisp", "-autoexit", "-loglevel", "error", str(snd)],
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                    creationflags=NO_WINDOW)
            atexit.register(lambda: proc.poll() is None and proc.kill())
            write_log(f"Startup sound: playing {snd.name} via ffplay")

            def _watch():
                try:
                    err = proc.communicate(timeout=60)[1].decode("utf-8", "replace").strip()
                    if err:
                        write_log("Startup sound (ffplay said): " + err[-300:])
                except Exception:  # noqa: BLE001
                    pass
            threading.Thread(target=_watch, daemon=True).start()
        else:
            write_log("Startup sound: no way to play (ffplay not found)")
    except Exception as e:  # noqa: BLE001
        write_log(f"Startup sound failed: {e!r}")


# --- 10. LANGUAGES ----------------------------------------------------------
#  English strings in the code ARE the translation keys. om_translations.py
#  supplies LANGS (code -> native name) and TR (code -> {english: translated}).
#  tr(s) looks a string up in the current language and returns s unchanged if
#  missing, so a missing translation can never crash the UI. Templates containing
#  {} (e.g. "Running: {}") are matched by pattern so dynamic text still translates.
#  The language is applied at start-up (gui() patches ttk/tk widgets so every
#  text= is passed through tr); changing language asks for a restart.
# --------------------------------------------------------------------------- languages
try:
    from om_translations import LANGS, TR  # language names + {code: {english text: translation}}
except Exception:  # noqa: BLE001 - the app still works (in English) without the translation file
    LANGS, TR = {"en": "English"}, {}
# Current language state: code and compiled template patterns.
LANG = {"code": "en", "templ": []}


# Select a language and precompile its {} templates.
def set_lang(code):
    LANG["code"] = code if code in LANGS else "en"
    tbl = TR.get(LANG["code"], {})
    # "Running: {}" style entries match any text of that shape
    LANG["templ"] = [(re.compile("^" + re.escape(k).replace(r"\{\}", "(.+?)") + "$", re.S), v) for k, v in tbl.items() if "{}" in k]


# Translate one string (handles category labels with an icon prefix and multi-line labels).
def tr(s):
    """Translate an English UI text into the chosen language (unknown texts stay English)."""
    if not isinstance(s, str) or LANG["code"] == "en" or not s.strip():
        return s
    tbl = TR.get(LANG["code"], {})
    if s in tbl:
        return tbl[s]
    if "\n(" in s and s.replace("\n(", " (") in tbl:  # operation buttons wrap their label before the bracket
        return tbl[s.replace("\n(", " (")].replace(" (", "\n(", 1)
    for rx, v in LANG["templ"]:
        m = rx.match(s)
        if m:
            parts = []
            for g in m.groups():
                parts.append(tr(g))
            return v.format(*parts) if "{}" in v else v
    m = re.match(r"^(\S{1,3}\s{2,})(.+)$", s, re.S)  # "icon  Category"
    if m and m.group(2) in tbl:
        return m.group(1) + tbl[m.group(2)]
    return s


# --- 11. COMPLETION PINGS -----------------------------------------------------
#  Three short tone patterns are synthesised with the wave module (no audio
#  files shipped): SOUNDS['job'] single job, ['batch'] several files/queue,
#  ['error'] something failed. Written once to the temp folder, played
#  asynchronously with winsound. The 'Sound' checkbox switches them off.
# --------------------------------------------------------------------------- completion sounds
# Synthesise a WAV of sine notes with a small fade to avoid clicks.
def _tone_wav(path, notes, rate=44100):
    """Write a small mono 16-bit wav of bell-like notes. notes = [(freq_hz, start_s, length_s, volume 0-1)]."""
    import math, struct, wave
    total = max(st + ln for _, st, ln, _ in notes) + 0.15
    n = int(total * rate)
    buf = [0.0] * n
    for f, st, ln, vol in notes:
        i0 = int(st * rate)
        for i in range(int(ln * rate)):
            if i0 + i >= n:
                break
            t = i / rate
            env = min(1.0, i / (0.004 * rate)) * math.exp(-4.2 * t / ln)  # quick attack, smooth decay
            v = math.sin(2 * math.pi * f * t) + 0.3 * math.sin(2 * math.pi * f * 2.01 * t) + 0.12 * math.sin(2 * math.pi * f * 3.02 * t)
            buf[i0 + i] += vol * env * v
    peak = max(1e-9, max(abs(x) for x in buf))
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", int(max(-1, min(1, x / peak * 0.85)) * 32767)) for x in buf))


# kind -> notes. "job" = one job finished (short two-note ping), "batch" = queue / many files finished
# (a different, longer rising chime), "error" = something failed (low, falling).
# The three ping melodies (note frequency, length).
SOUNDS = {
    "job": [(1319, 0.00, 0.22, 0.8), (1760, 0.11, 0.30, 0.9)],
    "batch": [(523, 0.00, 0.35, 0.8), (659, 0.16, 0.35, 0.8), (784, 0.32, 0.35, 0.8), (1047, 0.48, 0.70, 0.95)],
    "error": [(330, 0.00, 0.30, 0.9), (247, 0.20, 0.45, 0.9)],
}


# Make the WAV for a ping kind on first use and return its path.
def sound_file(kind):
    p = Path(tempfile.gettempdir()) / f"om_video_studio_{kind}.wav"
    if not p.exists():
        _tone_wav(p, SOUNDS[kind])
    return p


# Fire-and-forget playback (Windows only; ignored elsewhere or on error).
def play_ping(kind):
    """Play a completion sound (Windows: winsound, asynchronous). Off when the settings file has "sounds": false."""
    try:
        if not load_settings().get("sounds", True):
            return False
        p = sound_file(kind)
        if os.name == "nt":
            import winsound
            winsound.PlaySound(str(p), winsound.SND_FILENAME | winsound.SND_ASYNC)
            return True
        if IS_MAC:  # afplay ships with macOS; Popen returns immediately so playback is asynchronous
            subprocess.Popen(["afplay", str(p)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
    except Exception as e:  # noqa: BLE001
        write_log(f"Ping failed: {e!r}")
    return False


# The "you need to do something" alert: standard Windows exclamation sound / macOS Funk sound. Returns False if nothing could be played
# (the caller then falls back to Tk's bell). Deliberately ignores the Sound checkbox - it is a warning, not a completion ping.
def play_alert():
    try:
        if os.name == "nt":
            import winsound
            winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
            return True
        if IS_MAC:
            subprocess.Popen(["afplay", "/System/Library/Sounds/Funk.aiff"], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
    except Exception:  # noqa: BLE001
        pass
    return False


# Choose which ping: error if any failure, batch if more than one file/queue, else single-job.
def ping_kind(ok, fail, batch):
    return "error" if fail and not ok else ("batch" if batch else "job")


# Looks for a hardware H.264 encoder that this ffmpeg lists AND can really use here (a tiny test encode must succeed), trying NVIDIA, AMD, Intel, then Apple. Returns the GPU_ENCODERS key, or None (CPU only).
def detect_gpu():
    try:
        r = subprocess.run([FFMPEG, "-hide_banner", "-encoders"], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", creationflags=NO_WINDOW)
    except Exception:
        return None
    for key, enc in GPU_ENCODERS.items():
        if enc["codec"] not in r.stdout:
            continue
        try:
            t = subprocess.run([FFMPEG, "-hide_banner", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=640x360:d=0.2",
                                "-c:v", enc["codec"]] + enc["args"](23) + ["-f", "null", os.devnull], capture_output=True,
                               text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW, timeout=30)
            if t.returncode == 0:  # only offer the GPU option if a real test encode works
                return key
        except Exception:
            continue
    return None


# Plain-English report for the "Check GPU" button: which graphics cards Windows sees, and for each hardware encoder whether this ffmpeg has it and whether a real test encode works. Returns (text, working_key_or_None).
def gpu_report():
    lines, found = [], None
    if sys.platform == "win32":
        try:
            r = subprocess.run(["powershell", "-NoProfile", "-Command",
                                "Get-CimInstance Win32_VideoController | ForEach-Object { $_.Name }"],
                               capture_output=True, text=True, encoding="utf-8", errors="replace",
                               creationflags=NO_WINDOW, timeout=20)
            cards = [x.strip() for x in r.stdout.splitlines() if x.strip()]
            lines.append("Graphics cards Windows can see:\n  " + ("\n  ".join(cards) if cards else "none found"))
        except Exception:
            lines.append("Graphics cards Windows can see: could not check")
    try:
        enc_list = subprocess.run([FFMPEG, "-hide_banner", "-encoders"], capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", creationflags=NO_WINDOW).stdout
    except Exception as e:  # noqa: BLE001
        return f"Could not run ffmpeg: {e}", None
    lines.append("\nHardware encoders (a real 0.2 s test encode is tried for each):")
    for key, enc in GPU_ENCODERS.items():
        if enc["codec"] not in enc_list:
            lines.append(f"  {enc['label']}: not in this ffmpeg build")
            continue
        try:
            t = subprocess.run([FFMPEG, "-hide_banner", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=640x360:d=0.2",
                                "-c:v", enc["codec"]] + enc["args"](23) + ["-f", "null", os.devnull], capture_output=True,
                               text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW, timeout=30)
            if t.returncode == 0:
                lines.append(f"  {enc['label']}: WORKS")
                found = found or key
            else:
                why = (t.stderr.strip().splitlines() or ["failed"])[0][:110]
                lines.append(f"  {enc['label']}: no card / driver here ({why})")
        except Exception as e:  # noqa: BLE001
            lines.append(f"  {enc['label']}: test failed ({e})")
    lines.append("\n" + (f"Result: {GPU_ENCODERS[found]['label']} will be used." if found else
                          "Result: no usable GPU encoder, so the CPU will be used (slower, but everything still works)."))
    return "\n".join(lines), found


# --- 12. GUI ------------------------------------------------------------------
#  The entire interface lives inside gui(). Widgets and handlers are closures
#  sharing local state, which keeps the module namespace clean and lets the file
#  stay a single script. Reading order inside gui():
#     a. imports, translation patching, theme/fonts/styles
#     b. worker<->GUI queue and pump()
#     c. header (theme toggle, language)
#     d. Input card + info strip
#     e. bottom bar (Cancel, Open folder, Queue, Copy, GPU, Sound, A+/A-, log)
#     f. sidebar categories + button grids (+ Favourites)
#     g. open_dialog(): per-operation option window (+ sliders + live preview)
#     h. run / queue / copy-command logic
#     i. ffmpeg install offer, update check, start-up
# --------------------------------------------------------------------------- GUI
# Emoji icon for each category tab (the text before the label in the sidebar).
# Interface fonts per system (Segoe UI / Consolas only exist on Windows).
UI_FONT, MONO_FONT = (("Segoe UI", "Consolas") if IS_WIN else ("Helvetica Neue", "Menlo") if IS_MAC else ("DejaVu Sans", "DejaVu Sans Mono"))
CAT_ICONS = {"Favourites": "★", "Video": "\U0001F3AC", "Format & Quality": "\U0001F527", "Audio": "\U0001F3B5", "Combine": "\U0001F9E9",
             "Text & Subtitles": "\U0001F4AC", "Effects & Colour": "\U0001F3A8", "Images & Frames": "\U0001F5BC", "Analysis": "\U0001F50D",
             "Streaming": "\U0001F4E1"}
# One icon per popular tool for the cards (other tools use their group's icon).
TOOL_ICONS = {"trim": "\u2702", "join": "\U0001F517", "split": "\u2797", "speed": "\u23E9", "reverse": "\u23EA", "resize": "\U0001F4D0",
              "crop": "\U0001F4CF", "rotate": "\U0001F504", "flip": "\u2194", "aspect": "\U0001F4F1", "loop": "\U0001F501",
              "stabilise": "\U0001F4F7", "freeze": "\u2744", "convert": "\U0001F500", "remux": "\U0001F4E6", "faststart": "\u26A1",
              "social": "\U0001F4F2", "compress": "\U0001F5DC", "extract": "\U0001F3B5", "loudnorm": "\U0001F50A", "silence": "\U0001F507",
              "volume": "\U0001F50A", "fade": "\U0001F305", "denoise": "\U0001F9F9", "narration": "\U0001F399", "thumb": "\U0001F5BC",
              "frames": "\U0001F39E", "gif": "\U0001F300", "watermark": "\U0001F4A7", "pip": "\U0001F5D7", "slideshow": "\U0001F304",
              "burnsubs": "\U0001F4AC", "drawtext": "\U0001F524", "timer": "\u23F1", "colour": "\U0001F3A8", "blur": "\U0001F32B", "faceblur": "\U0001F648", "faceblurphoto": "\U0001F648", "zoompan": "\U0001F50D", "looks": "\U0001F4FC", "grade": "\U0001F3A8", "stylise": "\U0001F58C", "fixups": "\U0001F527",
              "bw": "\u26AB", "probe": "\U0001F50D"}
# Light and dark colour sets; BRAND_* are the accent colours used for headers and the primary button.
PALETTE = {
    "light": dict(bg="#fafafa", fg="#1a1a1a", muted="#666666", log_bg="#ffffff", log_fg="#202020", sel="#cfe3ff",
                  panel="#ffffff", border="#d9dde3", chip="#eceff3", hover="#f1f5fb", side_sel="#fff3d3", brand="#0f2a47", gold="#f4be46"),
    "dark": dict(bg="#1c1c1c", fg="#f0f0f0", muted="#a6a6a6", log_bg="#141414", log_fg="#e6e6e6", sel="#33507a",
                 panel="#252a31", border="#373d46", chip="#303741", hover="#2e353f", side_sel="#3a3220", brand="#0f2a47", gold="#f4be46"),
}
BRAND_BG, BRAND_FG, BRAND_GOLD = "#0f2a47", "#ffffff", "#f4be46"
# White one-colour O.M. Industries logo (transparent PNG, base64) for the header band. 1x = normal screens, 2x = high-DPI. tk.PhotoImage reads PNG natively, so no extra libraries are needed.
LOGO_B64 = {
    "1x": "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",
    "2x": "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",
}
# Full-colour badge for the start-up splash screen (palette PNG with transparency, base64).
SPLASH_B64 = {
    "1x": "iVBORw0KGgoAAAANSUhEUgAAAVQAAAFUCAMAAABMTDSHAAABIFBMVEXSl2mqZ1JYKyUAAGeko5vcspllWjtITFKbiHQaKTmLajrGdVnPzME9QToiIzOKLBh9gH6egD3ix5IADiR7NSaNNR7DZzLLhzaqVQB/goCOKyLlwnb/AACNNB4cMEJlMigAAP8Af3++wbMAAAAZKTnm1rDx58+0RyrbqD6MOibZ1cj79NoJGi+5tqrOx7QxMzmwOx5uNiyNQS/+/eLn3MQrOEWVl5Tlx670uUDbtZq5VDevPSGsiT3ssz+Odjxzd3ZLVFrIfGB2ZjwiLTpKSDrARyc4RE7x4binpZiqqqTirT6RNB2GiIQAVVUBPT1bYmXHmz4aKTpaUzvEvKwaKTlla2waKTnXqI4aKTgXKDdUXGHZ0brBaEwaKTm5kj3bqkEQgfwxAAAAYHRSTlP///4C//////9z/////wv6/////wNo//8D/xb/AaP/pQEC/wD+//////7//////////v/////////////////////////////////+/wME///N//9Q/67/MBP///+S//8Yaam+AAA7SklEQVR42u2diUPiSNrwQ3ugtrZ97O7szO6+7/d9QgQSgi0BRbnGMFyiIDReqPP//xffU2cqSQUSCGiPW7tjK+SqX567KhXl4O20q+tr/vun+/sf29vPt7c3NwlXu7m5vX3e3v5xf/+Jb359ffWGOqK8jctYY1AwzOdbD0l5uwG6Ntyr67X/QuUCSv59AJoBYXrgAtsHKrNX7x4qBfpwv307J09RbLfvH94EWOU1VR7/c//jeWGeosz+uCdg194f1KsrovGzgOagNVAbQsO/oE9mgn2wz/FeoGIpur7f9gNq5fYamxfVcnkwSKW6lcqp0CqVbjc1eCl/qV5sNvZy/mCxKVi7fh9Qr9awiN7KBbMxvKi+AEiED+ABvXK1Wr3gbada/QKwU3ST1KBcvRg25GxvscCuXf3VoeIeyonmGghnhZFCYuiv5hYyCkiYB2SPl+qFlCzherX2F4aKdPFaQhR4fhl0EZwygiNnaVly2d6Dm1FGaLuDLzKytz+u6an/glCxuNw/S4AiJMBzZyjitCwfivbXlii5wx16GAnY5/vVmgFlhULq9UwIKIjYS3VzzybEftNRwx8UhGY5vnIIMJCtvoDAI7Bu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",
    "2x": "iVBORw0KGgoAAAANSUhEUgAAAlgAAAJYCAMAAACJuGjuAAABIFBMVEWvZEyfn5oAAGXUrpLUnW/q6NRjJhgaKTmJazrGdlujiXY9QDuJLRkdHjXjyJSqVQCONR99gH6egD0Af3/IhzbmwnN5GQ9/goCPMxt0dACONB/HdjR8MyFbYF//AAC/wrsaKTkAAADx58/m1rC0RinbqD6MOifZ1cj889kMHTC4tarr3MTirT6wOx7osD+OQS/PyLQtLTfhuqGTlpUsNToqN0SLMx2Hioo4RE5xdXSQdjx1ZTyqqqNJSDpMVVuuPiFTNDOriD12NCXASSkAPj7Hmj3x4bhkamynpZlvKxq6kz3Eva1BTFQaKTkaKTkZKDkaKTm5VjgAVVXCaU3kx60aKTkYKTfUp41ZUzvcqkFlWztbYmbY0bz0uUFUXGLNh2xOyB1MAAAAYHRSTlP//wL////+bP/////6CP8DqP//Av//A/8ZAmL/T/8B//4A//////7//////////////v/////+///////////////+/wT//////////8+OLa3/A///UBT///////////8kOGtMAABsrUlEQVR42u29iVrbyrauLbqEhGSenazZrH32Oec3MsaNHJBjG9u4YZFJ42CS0CUQYJL7v4u/OknVSqXOlozredaaBIyRVa/G+OqrUVXG5qJdHR0dUf88+vHt2/fvL19+/Xpx8QW0gqTB719cfP368vv3b99+/Fimf/3o6GpxTzeN5/zhl4+OPCQgTi8RS4XQDVAGIQOMyd97AdYzQsoDCvIUBScVYoCwH88eL+MZMkUy1fKPb5CoQioN8vXtx5GTa5cXYD2LOJUmUiJejvZaXoA1lwrdY2oKSDF4UXRdLcCaP6iAmpo2UzRdjvJ6HnAZzwWq718vCjNvF1+/Pxe45hqsZQzVLAOVPHRhuJYXYOWx4X77kQhUjUajRRr4MhG4flDkL8DKV/57GxGqVmtjOLy77/f39/cPDw/Pzs6OUSuV8H+Pz87At8EP1/v3d8MhgC0OXHOaFecQrCsUqr69vAiLE4QJkAQAKtXr9R3Q6lQroUZ/B78CfPMYgLbfvx9uhEXs4iXKistXC7BykQBD5b8GAArwdAZ4qmOUPH4ouEosWDvuj5xvgn9CxN7v34MYFjpwzV1SnCuwjrCqutBGChKFgHIBcWLQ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",
}


# First line of `ffmpeg -version`, shown in the status line.
def ff_version():
    try:
        r = subprocess.run([FFMPEG, "-version"], capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
        m = re.search(r"ffmpeg version (\S+)", r.stdout)
        return m.group(1) if m else ""
    except Exception:
        return ""


# Build and run the whole window. Returns when the window closes.
# One plain-English description per tool (shown in the About window and in docs/ABOUT.md). Keys are the tool ids.
TOOL_DOCS = {
    # ---- Video
    "trim": "Cut one section out of a video, or keep several and join them: press 'Keep another section' on the film strip (or type them in 'More sections', like 1:00-1:30; 2:00-2:20). Kept parts show green and cut parts red; click a green band or a row in the section list to edit it. Invert swaps kept and cut, Undo/Redo (Ctrl+Z / Ctrl+Y) steps back, Space plays, I / O set the start / end, N adds a section, and 'Preview all kept sections' plays the joined result. Sections are joined in time order (always re-encoded). Type a start and end time (hh:mm:ss or plain seconds); leave End blank to go to the end. 'Re-encode' gives a frame-exact cut, 'Copy' is instant but cuts on the nearest keyframe. A film strip with draggable handles, a live preview and a Play selection button help you find the exact moment. Fill screen (or F11) makes the window as big as your screen.",
    "join": "Join several clips into one video, in the order listed. Leave the Input box empty and add all your clips (or a whole folder) in the dialog, or pick a first clip and append the rest. A clip timeline lets you reorder them; everything is scaled to the first clip's size.",
    "split": "Cut a long video into equal-length parts, for example 59 seconds each for Shorts and Reels. Choose 'Re-encode' for exact lengths or 'Copy' for a fast cut on keyframes.",
    "speed": "Slow motion or time-lapse for the whole clip. 0.5 is half speed, 2 is twice as fast. The sound is speeded or slowed to match, without changing its pitch.",
    "reverse": "Play the clip backwards, picture and sound. The whole clip is held in memory, so use it on short clips.",
    "resize": "Change the picture size. Pick a size from 144p up to 8K (the number is the short side, so it works for vertical video too) or choose Custom and type a width and height. 'Never enlarge' keeps smaller videos as they are.",
    "crop": "Cut away the edges of the picture. Drag the box on the picture to choose what to keep (drag a square to resize it, use the mouse wheel to make it bigger or smaller). The defaults crop a centred square; the boxes accept numbers or expressions such as iw/2 (half the width).",
    "rotate": "Turn the picture 90 degrees clockwise, 90 counter-clockwise or 180 degrees. Handy for phone clips that came out sideways.",
    "flip": "Mirror the picture horizontally, flip it vertically, or both.",
    "aspect": "Reshape a video for TikTok, Reels or Shorts (9:16), square (1:1), portrait (4:5) or landscape (16:9) without stretching it. The empty bars can be filled with a blurred copy of the video, a solid colour, or you can crop to fill the frame.",
    "loop": "Repeat a clip a chosen number of times to make a longer video, for example a short background loop.",
    "stabilise": "Smooth out shaky hand-held footage with a two-pass stabiliser. Shakiness says how bad the shake is; Smoothing says how much to even it out. Needs an ffmpeg build that includes libvidstab (the Gyan 'full' build does).",
    "freeze": "Pause the picture on one moment and hold it for a few seconds, then carry on. Type the time to freeze at and how long to hold.",
    # ---- Format & Quality
    "convert": "Change a video to another format: mp4, mov, mkv, ts (transport stream), webm, avi or an animated GIF. The video is re-encoded; lower Quality (CRF) numbers mean better quality and bigger files. For a lossless swap use Re-wrap instead.",
    "remux": "Move the video and sound into a different container (mp4, mkv, mov or ts transport stream) without re-encoding. It takes seconds and loses no quality, as long as the codecs fit the new container. If they do not (for example VP9, AV1 or Opus from a webm), choose the ts re-encode entry to convert to H.264 and AAC for maximum compatibility.",
    "faststart": "Reorder an MP4 so it starts playing straight away on a website or phone before it has finished downloading. Nothing is re-encoded, so it is instant.",
    "social": "One click to make a video that TikTok, Instagram Reels, YouTube Shorts, YouTube, X or an Instagram feed post will accept: the right size, H.264 video, AAC sound and a fast-start MP4. If the shape does not match you choose blurred background, black bars or crop to fill.",
    "compress": "Shrink a video to a target file size with a two-pass encode. Pick a ready-made limit (Discord 25 MB, WhatsApp 16 MB, email 10 MB, Telegram 50 MB) or type your own size in MB.",
    "recode": "Full control over how the video is encoded: codec (H.264, H.265 or VP9), quality, frame rate, height in pixels and audio bitrate. Use 0 to keep the frame rate or height as it is.",
    # ---- Audio
    "extract": "Pull the sound out of a video and save it as mp3, wav, m4a, flac, ogg or opus.",
    "aconvert": "Convert an audio file to another format: mp3, wav, m4a, flac, ogg or opus.",
    "loudnorm": "Even out the loudness to a standard target: -14 LUFS for YouTube and Spotify, -16 for podcasts and Apple, or -23 for broadcast. Works on audio and video files.",
    "silence": "Cut out the quiet gaps from a recording. Set how quiet counts as silence (dB) and how long a gap must last before it is removed. The result is audio only.",
    "atrim": "Cut one section out of an audio file. Type a start and end time; leave End blank to go to the end. Has the same film strip as Trim, with a waveform that fills the window under the tool. The selection shows its length; the mouse wheel (or + / -) zooms in and Shift + wheel pans. Play selection shows a moving green marker; Pause holds it, and Start here / End here set the handles at the marker.",
    "fade": "Fade the sound in at the start and out at the end, with the length of each in seconds. Tick 'Fade the picture too' to fade a video's picture as well.",
    "volume": "Make the sound louder or quieter. Gain is in decibels: +6 is roughly twice as loud, -6 roughly half.",
    "tempo": "Speed up or slow down audio without changing its pitch, so voices do not turn into chipmunks. 1.25 is a quarter faster.",
    "pitch": "Raise or lower the pitch in semitones (up to 12 either way) while keeping the speed the same.",
    "denoise": "Reduce steady background hiss and hum in a recording. A noise floor of -25 dB is gentle; -40 dB is strong.",
    "eq": "A simple high-pass and low-pass filter. Cut below a frequency to remove rumble (80 Hz is common) and/or cut above a frequency to remove hiss. 0 turns a side off.",
    "mix": "Add background music under a video's own sound, or replace the sound completely. Choose the music file, set both volumes (the music defaults to a quiet 0.25) and tick Loop to repeat short music for the whole video.",
    "narration": "Lay a voiceover on a video. The original sound is turned down (ducked) under the narration, or replaced entirely. Made for recordings from the Narration Engine, but any audio file works.",
    "channels": "Turn stereo sound into mono, or split it into separate left and right files.",
    # ---- Images & Frames
    "thumb": "Save a single frame from the video as a picture. Type the time to grab it from. A slider with a live picture lets you find the right frame.",
    "frames": "Save a series of pictures from the video into a folder, one every N seconds.",
    "contact": "Make one picture showing a grid of frames from across the whole video, like a contact sheet. Choose the number of columns, rows and the thumbnail width.",
    "gif": "Turn a section of a video into an animated GIF with an optimised colour palette. Set the start, length, frames per second and width. The film strip shows the section as a window you can drag.",
    "imgconv": "Convert a picture to jpg, png or webp and optionally resize it. Choose 'Whole folder' at the top to convert every image in a folder at once.",
    # ---- Analysis
    "probe": "Write a full technical report about a file (codecs, size, bitrate, tracks, metadata) to a text file, using ffprobe.",
    "silencedetect": "List where the quiet gaps are in a file, with start times and lengths, without changing the file.",
    "blackdetect": "List where black frames appear in a video, handy for finding fades and bad cuts.",
    "freezedetect": "List where the picture is frozen for longer than a chosen time, handy for spotting dropped frames.",
    "scenes": "List the times where the scene changes. Lower sensitivity numbers find more cuts.",
    "loudness": "Measure how loud a file is (integrated LUFS, loudness range, true peak) without changing it.",
    "wave": "Draw the sound as a waveform picture.",
    "spectro": "Draw the sound as a spectrogram picture, showing how the frequencies change over time.",
    "stripmeta": "Remove the hidden metadata (location, device, title and so on) from a file without re-encoding, so there is no quality loss.",
    # ---- Streaming
    "hls": "Cut a video into small pieces with a playlist (.m3u8) so it can be streamed from a website. Choose how long each piece is.",
    # ---- Combine
    "watermark": "Put your logo on a video. Choose the logo picture (PNG with transparency works best), where it goes, how wide it is as a percentage of the video, its opacity and the margin.",
    "pip": "Show a small video in the corner of a bigger one (picture-in-picture). Choose the small video, its corner, its size as a percentage of the main video and the margin.",
    "grid": "Put several videos on screen at once: side by side, stacked, or in a 2-column grid. Add the clips in the dialog; the sound comes from the first video.",
    "timeline": "Timeline AV Studio is a multi-track editor: add video, photos and audio to tracks, drag clips to move them, drag their ends to trim, press S to split at the red line. Each clip has its own volume, fades, position and size, so you can layer a small picture over a big one. Preview follows the red line; Export mixes everything into one video. The Effects tab on the left holds transitions, text styles and every colour and effect tool as cards: double-click one or drag it onto an Effects track, then drag its ends to stretch it over the part of the video you want. Drop .cube colour looks into the Effects folder (Open folder button) to add your own.",
    "crossfade": "Join clips with a transition between them. Choose the transition length and a style such as fade, dissolve, fade to black, wipe, slide or circle open. Each clip must be longer than the transition.",
    "slideshow": "Turn photos into a video with an optional slow zoom (Ken Burns) effect. Add photos or a folder, choose seconds per photo, effect, video size, crossfade length and optional music.",
    # ---- Text & Subtitles
    "burnsubs": "Burn captions permanently into the picture from an .srt or .ass file. Choose font size, position (bottom, middle, top) and outline thickness.",
    "addsubs": "Add a subtitle track to a video that viewers can switch on and off. Choose the .srt file and its language code (eng, urd, pan and so on). No re-encoding.",
    "extractsubs": "Save a video's built-in subtitles as an srt, ass or vtt file. Choose which subtitle track to take.",
    "convsubs": "Convert a subtitle file between srt, ass and vtt. Select the subtitle file as the Input first.",
    "drawtext": "Write a title or lower third on the video. Choose the text, position, size, colour, an optional dark box behind it, and the times it appears and disappears.",
    "timer": "Put a running clock on the video: count up from 0 or count down from a number of seconds. Choose position, size, colour and an optional dark box.",
    # ---- Effects & Colour
    "colour": "Adjust brightness, contrast, saturation and gamma. The defaults give a small, pleasing lift. The dialog shows a preview of the result, and a Play sample button.",
    "lut": "Apply a colour 'look' from a .cube LUT file, like the presets sold for cinematic grading.",
    "looks": "Give the video a look: VHS tape, old film, glitch, film grain, CRT scan lines, camera shake, teal and orange, vintage, neon, noir, strobe or dreamy glow. Pick the effect, set Strength (and the Second setting where the name says so), then use the film strip to choose which part of the video it covers. Before and After show the result at the moment you scrub to. Press Play 5 s sample to watch it.",
    "grade": "Colour grading in simple steps: warmth, tint, vibrance, exposure, lift shadows, recover highlights, contrast curve, hue shift, keep one colour (the rest black and white), auto white balance, auto levels, equalise contrast, fade the colour, negative, or swap red and blue. Choose how much, and which part of the video, on the film strip.",
    "stylise": "Artistic effects: cartoon, pencil sketch, emboss, posterize, painting, edge glow, RGB split, mirror (side or top), black and white threshold or thermal camera. Set Strength, and choose which part of the video it covers on the film strip.",
    "fixups": "Repair tools: remove banding, remove flicker, fix lens distortion, brighten a dark video, fix a colour cast, fix washed-out footage, reduce haze, soften skin, steady small jitter, or remove a logo (type its area as x y width height in percent). Choose which part of the video it covers on the film strip.",
    "blur": "Blur it all, or just shapes you draw, for times you choose. Shapes can be a rectangle, circle or freehand, each with its own start and end. Pick from seven kinds of blur: Box, Smooth, Pixelate, Frosted glass, Motion left-right, Motion up-down or Black out. Strength runs from 1 to 30, and Soft edge feathers the shape's border. Draw shapes on the picture, then use the film strip to set where each one starts and ends. Press Play preview to watch it before you run it.",
    "zoompan": "Zoom in and out and move across the picture at different speeds, anywhere along the video. Scrub to a moment on the timeline, then turn the mouse wheel on the picture to zoom and drag to move the gold box: a marker appears in the Zoom or Pan lane. Slide markers left or right to change when things happen, pick one to change its speed style (Smooth, Steady, Slow start, Slow end or Jump) or its exact value, and right-click it to remove it. The picture moves between markers, so the gap between two markers sets how fast it zooms or moves. Press Play preview to watch the move in a separate window (a rough copy, no sound). Output size can keep the video as it is or reframe it, for example vertical for TikTok. The sound is kept.",
    "faceblurphoto": "Looks for faces in a photo and covers each one with a circle or a square: a blur, pixels, a plain black shape or an emoji picture (40 are built in). Size sets how big the cover is compared with the face (150 = a little larger than the face). Press on the After picture and drag outwards to add a cover for a face it missed, or choose which faces to cover. The result is saved next to the original as a new picture in the same format. Black is the safest cover; a light blur or pixelation can sometimes be recognised. No detector finds every face (small, turned-away or hidden faces can be missed), so always check the result before you share it.",
    "faceblur": "Looks for faces in a video, follows each one as it moves and covers it with a circle or a square. Cover faces with a blur, pixels, a plain black shape or an emoji picture (40 are built in). Size sets how big the cover is compared with the face (150 = a little larger than the face). A face that is lost is still covered for the 'keep covering' time (half a second by default). Tick the green boxes option first to check what was found. All sound tracks are kept (re-encoded as AAC); subtitles and chapters are not. Black is the safest cover; a light blur or pixelation can sometimes be recognised. No detector finds every face (small, turned-away or hidden faces can be missed), and a blur does not hide a voice, clothes or a number plate, so always watch the result before you share it. Big videos take much longer than their own length to process.",
    "sharpen": "Make the picture crisper. Strength runs from 0.5 to 3.",
    "vdenoise": "Reduce grain and noise in the picture. Strength runs from 1 to 10.",
    "vignette": "Darken the corners of the picture for a focused, cinematic look. Lower numbers give a stronger effect.",
    "chroma": "Remove a green screen (or any single colour) and replace it with a picture or a solid colour. Choose the key colour, how similar a colour must be to count, and how soft the edge is.",
    "vfade": "Fade the picture and sound in at the start and out at the end, to black or to white.",
    "bw": "Turn colour footage black and white, or give it a sepia (old photograph) tint.",
    "ramp": "Slow down or speed up just one section of the video while the rest plays normally. Choose where the section starts and ends and its speed (0.25 is slow motion, 3 is fast).",
    "deinterlace": "Remove the comb-like lines from old interlaced footage, such as video from old camcorders or TV recordings.",
}
CAT_DOCS = {
    "Video": "Cut, join, reshape and re-time video.",
    "Format & Quality": "Change formats, shrink file sizes and prepare videos for social media and the web.",
    "Audio": "Convert, clean up, fix the loudness of and add sound.",
    "Images & Frames": "Grab frames, make GIFs and contact sheets, convert pictures.",
    "Analysis": "Look inside a file without changing it: reports, silences, scenes, loudness, waveforms.",
    "Streaming": "Prepare video for streaming from a website.",
    "Combine": "Put clips, photos, logos and videos together.",
    "Text & Subtitles": "Captions, subtitle files, titles and timers.",
    "Effects & Colour": "Colour, blur, fades, green screen and speed ramps.",
}


def gui():
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    from tkinter import font as tkfont

    try:
        import sv_ttk
    except Exception:  # noqa: BLE001
        sv_ttk = None
    try:
        from tkinterdnd2 import DND_FILES, TkinterDnD
    except Exception:  # noqa: BLE001
        DND_FILES = TkinterDnD = None

    root = None
    if TkinterDnD is not None:
        try:
            root = TkinterDnD.Tk()
        except Exception:  # noqa: BLE001
            root = None
    dnd = root is not None
    if root is None:
        root = tk.Tk()
    root.title(APP)
    root.geometry("1280x900")
    root.minsize(1020, 700)

    # Start-up splash: the main window stays hidden while it is built, a colour logo card shows for ~2 s, then the window appears.
    splash = {"win": None, "t0": time.time()}
    try:
        root.withdraw()
        sw = tk.Toplevel(root)
        sw.overrideredirect(True)
        sw.attributes("-topmost", True)
        sp_bg, sp_fg = "#f7f1e1", "#0f2a47"
        hi = float(root.tk.call("tk", "scaling")) >= 1.7
        sp_img = tk.PhotoImage(data=SPLASH_B64["2x" if hi else "1x"], master=sw)
        card = tk.Frame(sw, bg=sp_bg, highlightthickness=3, highlightbackground=sp_fg)
        card.pack(fill="both", expand=True)
        lb = tk.Label(card, image=sp_img, bg=sp_bg, bd=0)
        lb.image = sp_img
        lb.pack(padx=40, pady=(30, 8))
        tk.Label(card, text=f"{APP}  {VERSION}", bg=sp_bg, fg=sp_fg, font=("Segoe UI", 16, "bold")).pack()
        tk.Label(card, text="O.M. Industries Inc", bg=sp_bg, fg="#b5472a", font=("Segoe UI", 11)).pack(pady=(0, 4))
        tk.Label(card, text="Loading...", bg=sp_bg, fg="#6b7280", font=("Segoe UI", 9)).pack(pady=(0, 22))
        sw.update_idletasks()
        w_, h_ = sw.winfo_reqwidth(), sw.winfo_reqheight()
        sw.geometry(f"{w_}x{h_}+{(sw.winfo_screenwidth() - w_) // 2}+{(sw.winfo_screenheight() - h_) // 2}")
        sw.update()
        splash["win"] = sw
    except Exception:  # noqa: BLE001 - never let the splash stop the app from starting
        splash["win"] = None
        try:
            root.deiconify()
        except Exception:  # noqa: BLE001
            pass

    settings = load_settings()
    set_lang(settings.get("lang", "en"))
    if LANG["code"] != "en":
        # Translate every label / button / message at the moment it is created or changed, so the whole window follows
        # the chosen language without touching each widget. Texts with no translation simply stay English.
        for cls in (ttk.Label, ttk.Button, ttk.Checkbutton, ttk.Radiobutton, ttk.LabelFrame, tk.Label, tk.Button):
            def _patch(cls=cls):
                oi, oc = cls.__init__, cls.configure

                def init(self, *a, **k):
                    if "text" in k:
                        k["text"] = tr(k["text"])
                    oi(self, *a, **k)

                def conf(self, cnf=None, **k):
                    if "text" in k:
                        k["text"] = tr(k["text"])
                    return oc(self, cnf, **k) if cnf is not None else oc(self, **k)
                cls.__init__, cls.configure, cls.config = init, conf, conf
            _patch()
        for nm in ("showinfo", "showwarning", "showerror", "askyesno"):
            def _wrap(nm=nm, orig=getattr(messagebox, nm)):
                def f(title=None, message=None, **k):
                    return orig(tr(title), tr(message), **k)
                setattr(messagebox, nm, f)
            _wrap()
        _otitle = tk.Wm.title

        def _title(self, string=None):
            return _otitle(self, tr(string) if string is not None else None)
        tk.Wm.title = _title
        tk.Wm.wm_title = _title
    theme = settings.get("theme", "dark") if sv_ttk else "light"
    if theme not in PALETTE:
        theme = "light"
    style = ttk.Style()
    if sv_ttk:
        try:
            sv_ttk.set_theme(theme)
        except Exception:  # noqa: BLE001
            pass
    else:
        try:
            style.theme_use("vista" if os.name == "nt" else "clam")
        except tk.TclError:
            pass

    fsize = {"v": int(settings.get("fsize", 13))}
    f_base = tkfont.Font(family=UI_FONT, size=fsize["v"])
    f_bold = tkfont.Font(family=UI_FONT, size=fsize["v"], weight="bold")
    f_head = tkfont.Font(family=UI_FONT, size=fsize["v"] + 3, weight="bold")
    f_mono = tkfont.Font(family=MONO_FONT, size=fsize["v"] - 1)
    f_title = tkfont.Font(family=UI_FONT, size=fsize["v"] + 9, weight="normal")
    f_brand = tkfont.Font(family=UI_FONT, size=fsize["v"] + 2, weight="normal")
    f_small = tkfont.Font(family=UI_FONT, size=fsize["v"] - 1)
    f_icon = tkfont.Font(family=UI_FONT, size=fsize["v"] + 6)
    # Report Tk callback exceptions to the log and a message box instead of failing silently.
    def _tk_error(et, ev, tb):
        import traceback
        write_log("GUI ERROR\n" + "".join(traceback.format_exception(et, ev, tb)))
        sys.__excepthook__(et, ev, tb)
    root.report_callback_exception = _tk_error
    write_log(f"--- {APP} v{VERSION} started ({'installed exe' if FROZEN else 'script'}, python {sys.version.split()[0]}, ffmpeg: {ff_version() if find_tool('ffmpeg') else 'not found'}) ---")
    wrapped, themed_text, themed_canvas = [], [], []
    themed, rethemers = [], []  # plain tk widgets that follow the light/dark palette
    state = {"running": False, "outputs": [], "outdir": None, "theme": theme, "multi": None, "multi_label": "", "queue": []}

    # Current palette (light or dark).
    def pal():
        return PALETTE[state["theme"]]

    # Scale all named fonts from the A+/A- size setting.
    def apply_fonts():
        n = fsize["v"]
        for f_, extra in ((f_base, 0), (f_bold, 0), (f_head, 3), (f_mono, -1), (f_title, 9), (f_brand, 2), (f_small, -1), (f_icon, 6)):
            f_.configure(size=n + extra)
        for nm in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont", "TkCaptionFont", "TkSmallCaptionFont", "TkTooltipFont"):
            try:
                tkfont.nametofont(nm).configure(family=UI_FONT, size=n)
            except tk.TclError:
                pass
        for nm, extra in (("SunValleyBodyFont", 0), ("SunValleyCaptionFont", -1), ("SunValleyBodyStrongFont", 0),
                          ("SunValleyBodyLargeFont", 2), ("SunValleySubtitleFont", 4)):
            try:
                tkfont.nametofont(nm).configure(size=n + extra)
            except tk.TclError:
                pass

    # Configure ttk styles (cards, buttons, tabs) from the palette.
    def apply_styles():
        p = pal()
        apply_fonts()
        try:
            root.configure(bg=p["bg"])
        except tk.TclError:
            pass
        for st in ("TLabel", "TButton", "TCheckbutton", "TRadiobutton", "TEntry", "TCombobox", "TLabelframe.Label", "Toolbutton"):
            try:
                style.configure(st, font=f_base)
            except tk.TclError:
                pass
        style.configure("Op.TButton", padding=(10, 14), font=f_base)
        style.configure("Run.TButton", padding=(18, 8), font=f_bold)
        try:
            style.configure("Accent.TButton", padding=(18, 8), font=f_bold)
        except tk.TclError:
            pass
        style.configure("Side.Toolbutton", padding=(14, 11), font=f_base, anchor="w")
        style.configure("Muted.TLabel", foreground=p["muted"], font=f_base)
        style.configure("Head.TLabel", font=f_head)
        root.option_add("*TCombobox*Listbox.font", f_base)
        for w in themed_text:
            try:
                w.configure(bg=p["log_bg"], fg=p["log_fg"], insertbackground=p["log_fg"], selectbackground=p["sel"])
            except tk.TclError:
                pass
        for cv_ in themed_canvas:
            try:
                cv_.configure(bg=p["bg"])
            except tk.TclError:
                pass
        for lbl in wrapped:
            lbl.configure(wraplength=max(500, 62 * fsize["v"]))

    # Dark/light native title bar on Windows 10/11 via pywinstyles (best effort).
    def title_bar():
        if os.name != "nt":
            return
        try:
            import pywinstyles
            pywinstyles.apply_style(root, "dark" if state["theme"] == "dark" else "normal")
        except Exception:  # noqa: BLE001
            pass

    apply_styles()
    run_style = "Accent.TButton" if sv_ttk else "Run.TButton"

    # A+/A- buttons: change font size and persist it.
    def set_fsize(delta):
        fsize["v"] = max(10, min(22, fsize["v"] + delta))
        apply_styles()
        retheme()
        settings["fsize"] = fsize["v"]
        save_settings(settings)

    # Switch light/dark (sv_ttk) and re-apply styles and title bar.
    def toggle_theme():
        if not sv_ttk:
            return
        state["theme"] = "dark" if state["theme"] == "light" else "light"
        sv_ttk.set_theme(state["theme"])
        apply_styles()
        retheme()
        for c_ in ["Favourites"] + CATEGORIES:
            build_cat(c_)
        build_search() if search_var.get().strip() else show_cat()
        settings["theme"] = state["theme"]
        save_settings(settings)
        title_bar()

    q = queue.Queue()
    cancel = threading.Event()
    have_ff = refresh_tools()
    gpu_key = detect_gpu() if have_ff else None
    gpu_available = gpu_key is not None
    if gpu_key:
        STATE["gpu_enc"] = gpu_key
    path_var = tk.StringVar()
    # A saved output folder on a drive that is not connected now (for example a network drive) is dropped, so jobs still run.
    saved_out = settings.get("outdir", "")
    try:
        drv = os.path.splitdrive(saved_out)[0]
        if saved_out and ((drv and not os.path.isdir(drv + os.sep)) or (not drv and not os.path.isdir(saved_out) and not os.path.isdir(os.path.dirname(saved_out) or "."))):
            write_log(f"saved output folder not available, using the source folder instead: {saved_out}")
            saved_out = ""
            settings["outdir"] = ""
    except OSError:
        saved_out = ""
    out_var = tk.StringVar(value=saved_out)
    gpu_var = tk.BooleanVar(value=bool(gpu_available))  # GPU on by default when a real hardware test encode works; CPU otherwise
    STATE["gpu"] = bool(gpu_available)
    cmd_var = tk.BooleanVar(value=False)
    info_var = tk.StringVar(value="Choose a file or a folder to begin.")
    status_var = tk.StringVar(value=tr("Ready"))
    _sv_set = status_var.set
    status_var.set = lambda v: _sv_set(tr(v))  # status messages follow the chosen language too

    # About window: what the app is, plus every tool in every group with a plain-English description. Written from TOOL_DOCS so it always matches the real tool list.
    ABOUT_URL = f"https://github.com/{GITHUB_REPO}/blob/main/docs/ABOUT.md"

    def show_about():
        import webbrowser
        w = tk.Toplevel(root)
        w.title(tr("About"))
        w.transient(root)
        w.geometry("820x860")
        w.configure(bg=pal()["bg"])
        top_f = ttk.Frame(w, padding=(18, 14, 18, 6))
        top_f.pack(fill="x")
        try:
            big = tk.PhotoImage(data=SPLASH_B64["1x"], master=w)
            small = big.subsample(2, 2)
            lb = tk.Label(top_f, image=small, bg=pal()["bg"], bd=0)
            lb.image = small
            lb.pack(side="left", padx=(0, 16))
        except Exception:  # noqa: BLE001
            pass
        tx = ttk.Frame(top_f)
        tx.pack(side="left", fill="x", expand=True)
        ttk.Label(tx, text=f"{APP} {VERSION}", style="Head.TLabel").pack(anchor="w")
        ttk.Label(tx, text="O.M. Industries Inc", style="Muted.TLabel").pack(anchor="w")
        ttk.Label(tx, text="A friendly point-and-click front end for ffmpeg: choose a file, press a tool, set a few options, run. "
                           f"{len(OPS)} tools in {len(CATEGORIES)} groups, nothing to type on a command line.",
                  wraplength=520, justify="left").pack(anchor="w", pady=(6, 6))
        btns = ttk.Frame(tx)
        btns.pack(anchor="w")
        ttk.Button(btns, text="Open the illustrated guide", command=lambda: webbrowser.open(ABOUT_URL)).pack(side="left")
        ttk.Button(btns, text="GitHub page", command=lambda: webbrowser.open(f"https://github.com/{GITHUB_REPO}")).pack(side="left", padx=6)
        btns2 = ttk.Frame(tx)
        btns2.pack(anchor="w", pady=(6, 0))
        if DONATE_URL:
            ttk.Button(btns2, text="\u2764  Support the project", command=lambda: webbrowser.open(DONATE_URL)).pack(side="left", padx=(0, 6))
        ttk.Button(btns2, text="Close", command=w.destroy).pack(side="left")
        if DONATE_URL:
            ttk.Label(tx, text="O.M. Video Studio is free. If it saves you time, a small donation helps me keep improving it. Thank you!",
                      style="Muted.TLabel", wraplength=520, justify="left").pack(anchor="w", pady=(8, 0))
        # ---- Contact form (bottom of the About window)
        cf = ttk.LabelFrame(w, text="Help improve O.M. Video Studio", padding=(12, 8))
        cf.pack(side="bottom", fill="x", padx=18, pady=(0, 14))
        ttk.Label(cf, text="Found a bug, want a new tool, or have an idea? Tell me. Messages are delivered by Formspree. "
                           "Please don't put private details in the message.", style="Muted.TLabel", wraplength=740, justify="left").grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 6))
        cn, ce_, cm = tk.StringVar(), tk.StringVar(), tk.StringVar()
        ca = random.randint(2, 9)
        cb = random.randint(2, 9)
        cs = tk.StringVar()
        ttk.Label(cf, text="Your name").grid(row=1, column=0, sticky="w")
        ttk.Entry(cf, textvariable=cn, width=26).grid(row=1, column=1, sticky="w", padx=(6, 14))
        ttk.Label(cf, text="Your email (so I can reply)").grid(row=1, column=2, sticky="w")
        ttk.Entry(cf, textvariable=ce_, width=30).grid(row=1, column=3, sticky="we", padx=(6, 0))
        ttk.Label(cf, text="Message").grid(row=2, column=0, sticky="nw", pady=(6, 0))
        mt = tk.Text(cf, height=4, wrap="word", bg=pal()["log_bg"], fg=pal()["log_fg"], relief="flat", padx=8, pady=6, font=f_base, insertbackground=pal()["fg"])
        mt.grid(row=2, column=1, columnspan=3, sticky="we", padx=(6, 0), pady=(6, 0))
        cf.columnconfigure(3, weight=1)
        sp = ttk.Frame(cf)
        sp.grid(row=3, column=0, columnspan=4, sticky="we", pady=(8, 0))
        ttk.Label(sp, text=f"Spam check: what is {ca} + {cb}?").pack(side="left")
        ttk.Entry(sp, textvariable=cs, width=5).pack(side="left", padx=(6, 14))
        cstat = ttk.Label(sp, text="", style="Muted.TLabel")

        def compose():
            return (f"From: {cn.get().strip()} <{ce_.get().strip()}>\nApp: {APP} {VERSION}\n\n" + mt.get("1.0", "end").strip())

        def copy_msg():
            root.clipboard_clear()
            root.clipboard_append(compose())
            cstat.configure(text="Copied - paste it into an email if you prefer.")

        def send_msg():
            msg = mt.get("1.0", "end").strip()
            if not msg:
                cstat.configure(text="Please write a message first.")
                return
            em = ce_.get().strip()
            if em and not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", em):
                cstat.configure(text="That email address doesn't look right.")
                return
            if cs.get().strip() != str(ca + cb):
                cstat.configure(text="Spam check: please answer the sum.")
                return
            if not CONTACT_URL:
                cstat.configure(text="The contact form isn't connected yet. Use Copy message for now.")
                return
            sbtn.configure(state="disabled")
            cstat.configure(text="Sending...")
            payload = json.dumps({"name": cn.get().strip(), "email": em, "message": msg, "app": f"{APP} {VERSION}",
                                  "_subject": f"{APP} {VERSION}: feedback"}).encode("utf-8")

            def work_send():
                import urllib.request
                try:
                    req = urllib.request.Request(CONTACT_URL, data=payload, method="POST",
                                                 headers={"Content-Type": "application/json", "Accept": "application/json", "User-Agent": f"{APP}/{VERSION}"})
                    with urlopen_robust(req, timeout=30) as r:
                        ok_ = 200 <= r.status < 300
                    res = "Sent - thank you!" if ok_ else "Couldn't send. Try Copy message."
                except Exception as e:  # noqa: BLE001
                    write_log(f"contact form failed: {e!r}")
                    ok_, res = False, "Couldn't send (no internet?). Try Copy message."

                def done():
                    try:
                        cstat.configure(text=res)
                        sbtn.configure(state="normal")
                        if ok_:
                            mt.delete("1.0", "end")
                    except tk.TclError:
                        pass
                q.put(("call", done))
            threading.Thread(target=work_send, daemon=True).start()
        sbtn = ttk.Button(sp, text="Send message", command=send_msg)
        sbtn.pack(side="left")
        ttk.Button(sp, text="Copy message", command=copy_msg).pack(side="left", padx=6)
        cstat.pack(side="left", padx=8)
        body_f = ttk.Frame(w, padding=(18, 6, 18, 14))
        body_f.pack(fill="both", expand=True)
        txt = tk.Text(body_f, wrap="word", bg=pal()["log_bg"], fg=pal()["log_fg"], relief="flat", padx=14, pady=10,
                      font=f_base, cursor="arrow", spacing1=2, spacing3=4)
        sb = ttk.Scrollbar(body_f, orient="vertical", command=txt.yview)
        txt.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        txt.pack(side="left", fill="both", expand=True)
        txt.tag_configure("cat", font=f_head, foreground=BRAND_GOLD if state["theme"] == "dark" else "#0f2a47", spacing1=14, spacing3=2)
        txt.tag_configure("catd", foreground=pal()["muted"], spacing3=6)
        txt.tag_configure("tool", font=f_bold, spacing1=8)
        for cat in CATEGORIES:
            txt.insert("end", f"{CAT_ICONS.get(cat, '')}  {tr(cat)}\n", "cat")
            if CAT_DOCS.get(cat):
                txt.insert("end", CAT_DOCS[cat] + "\n", "catd")
            for o in OPS:
                if o["cat"] == cat:
                    txt.insert("end", o["label"] + "\n", "tool")
                    txt.insert("end", TOOL_DOCS.get(o["id"], o.get("tip") or "") + "\n")
        txt.insert("end", "\nGPU encoding\n", "cat")
        txt.insert("end", "If a supported graphics card is found (NVIDIA, AMD, Intel or Apple) the app uses it to encode video faster; "
                          "otherwise it uses the CPU. Settings has a Check graphics card button that shows what was found.\n")
        txt.configure(state="disabled")

    # ------------------------------------------------------------------ new look: colours, small widgets, header
    GOLD, GOLD_HOVER, ON_GOLD, GREEN = "#f4be46", "#ffd77a", "#1a1405", "#5fd08a"

    # Register a plain tk widget so its colours follow the light/dark palette (opts: option -> palette key).
    def reg(w, **opts):
        themed.append((w, opts))
        try:
            w.configure(**{k: pal()[v] for k, v in opts.items()})
        except tk.TclError:
            pass
        return w

    # Re-colour every registered widget after a theme switch.
    def retheme():
        p = pal()
        try:
            root.configure(bg=p["bg"])
        except tk.TclError:
            pass
        alive = []
        for w, opts in list(themed):
            try:
                w.configure(**{k: p[v] for k, v in opts.items()})
                alive.append((w, opts))
            except tk.TclError:
                pass  # widget was destroyed: forget it
        themed[:] = alive
        for fn in list(rethemers):
            try:
                fn()
            except tk.TclError:
                if fn in rethemers:
                    rethemers.remove(fn)
            except Exception:  # noqa: BLE001
                pass

    # Rounded rectangle on a canvas (a smoothed polygon).
    def rrect(cv, x1, y1, x2, y2, r, **kw):
        r = max(1, min(r, (x2 - x1) // 2, (y2 - y1) // 2))
        pts = []
        for cx, cy, a0 in ((x2 - r, y1 + r, -90), (x2 - r, y2 - r, 0), (x1 + r, y2 - r, 90), (x1 + r, y1 + r, 180)):
            for k in range(9):
                a = math.radians(a0 + k * 10)
                pts += [cx + r * math.cos(a), cy + r * math.sin(a)]
        return cv.create_polygon(pts, **kw)

    # A panel with rounded corners. Returns (canvas, inner frame): pack/grid the canvas, put the content in the inner frame.
    def round_frame(parent, fill="panel", line="border", r=10, bgkey="bg"):
        m = max(3, r // 2)
        cv = tk.Canvas(parent, highlightthickness=0, bd=0, height=20)
        reg(cv, bg=bgkey)
        inner = reg(tk.Frame(cv), bg=fill)
        win = cv.create_window(m, m, window=inner, anchor="nw")

        def draw(*_):
            w, h = cv.winfo_width(), cv.winfo_height()
            if w < 8 or h < 8:
                return
            p = pal()
            try:
                cv.delete("bg")
                rrect(cv, 1, 1, w - 1, h - 1, r, fill=p[fill], outline=p[line], tags="bg")
                cv.tag_lower("bg")
                cv.itemconfigure(win, width=w - 2 * m, height=h - 2 * m)
            except tk.TclError:
                pass

        def fit(_e=None):
            try:
                cv.configure(height=inner.winfo_reqheight() + 2 * m)
            except tk.TclError:
                pass
        cv.bind("<Configure>", draw)
        inner.bind("<Configure>", fit)
        rethemers.append(draw)
        cv.redraw = draw
        return cv, inner

    # A rounded button drawn on a canvas (gold = main action, ghost = bordered, hdr = on the navy header).
    def flat_btn(parent, text, command, kind="ghost", font=None, bgkey=None):
        fnt = font or (f_bold if kind == "gold" else f_base)
        padx, pady = {"gold": (18, 9), "hdr": (12, 7)}.get(kind, (14, 8))
        bgkey = bgkey or ("brand" if kind == "hdr" else "panel")
        cv = tk.Canvas(parent, highlightthickness=0, bd=0, cursor="hand2")
        reg(cv, bg=bgkey)
        st = {"hover": False, "text": tr(text)}

        def draw(*_):
            p = pal()
            try:
                w = fnt.measure(st["text"]) + 2 * padx
                h = fnt.metrics("linespace") + 2 * pady
                cv.configure(width=w, height=h)
                cv.delete("all")
                if kind == "gold":
                    fill = line = GOLD_HOVER if st["hover"] else GOLD
                    fg = ON_GOLD
                elif kind == "hdr":
                    fill = line = "#1d4470" if st["hover"] else BRAND_BG
                    fg = "#ffffff" if st["hover"] else "#c9d6e6"
                else:
                    fill, line, fg = (p["hover"] if st["hover"] else p["panel"]), p["border"], p["fg"]
                rrect(cv, 1, 1, w - 1, h - 1, 12, fill=fill, outline=line)
                cv.create_text(w // 2, h // 2, text=st["text"], font=fnt, fill=fg)
            except tk.TclError:
                pass

        def hov(on):
            st["hover"] = on
            draw()

        def set_text(t):
            st["text"] = tr(t)
            draw()
        cv.set_text = set_text
        cv.bind("<Enter>", lambda e: hov(True))
        cv.bind("<Leave>", lambda e: hov(False))
        cv.bind("<Button-1>", lambda e: command())
        rethemers.append(draw)
        draw()
        return cv

    # On/off switch drawn on a canvas (gold when on).
    def make_switch(parent, var, command=None):
        cv = tk.Canvas(parent, width=46, height=26, highlightthickness=0, bd=0, cursor="hand2", takefocus=1)

        def draw(*_):
            p = pal()
            try:
                cv.configure(bg=p["bg"])
                cv.delete("all")
                on = bool(var.get())
                off_track = "#3a4553" if state["theme"] == "dark" else "#b8c0ca"
                dis = str(cv.cget("state")) == "disabled"
                track = (GOLD if on else off_track) if not dis else off_track
                cv.create_oval(0, 0, 26, 26, fill=track, outline=track)
                cv.create_oval(20, 0, 46, 26, fill=track, outline=track)
                cv.create_rectangle(13, 0, 33, 26, fill=track, outline=track)
                x = 23 if on else 3
                cv.create_oval(x, 3, x + 20, 23, fill=("#14181d" if on and not dis else "#e8edf2"), outline="")
            except tk.TclError:
                pass

        def click(_e=None):
            if str(cv.cget("state")) == "disabled":
                return
            var.set(not var.get())
            if command:
                command()
        cv.bind("<Button-1>", click)
        cv.bind("<space>", click)
        cv.bind("<Return>", click)
        var.trace_add("write", lambda *a: draw())
        cv.redraw = draw
        draw()
        rethemers.append(draw)
        return cv

    # ------------------------------------------------------------------ header band (logo, name, About, Settings)
    header = reg(tk.Frame(root, bg=BRAND_BG), bg="brand")
    header.pack(fill="x")
    try:
        hi_dpi = float(root.tk.call("tk", "scaling")) >= 1.7
        logo_img = tk.PhotoImage(data=LOGO_B64["2x" if hi_dpi else "1x"])
        logo_lbl = reg(tk.Label(header, image=logo_img, bg=BRAND_BG, bd=0), bg="brand")
        logo_lbl.image = logo_img  # keep a reference or tk drops the picture
        logo_lbl.pack(side="left", padx=(18, 4), pady=6)
    except Exception:  # noqa: BLE001 - the header simply stays without a logo
        pass
    reg(tk.Label(header, text=APP, bg=BRAND_BG, fg=BRAND_FG, font=f_brand), bg="brand").pack(side="left", padx=(8, 8), pady=10)
    reg(tk.Label(header, text=f"v{VERSION}", bg=BRAND_BG, fg="#9fb6cf", font=f_small), bg="brand").pack(side="left", pady=(14, 8))
    flat_btn(header, "⚙  Settings", lambda: open_settings(), "hdr").pack(side="right", padx=(0, 14), pady=10)
    flat_btn(header, "About", lambda: show_about(), "hdr").pack(side="right", padx=2, pady=10)

    lang_var = tk.StringVar(value=LANGS.get(LANG["code"], "English"))

    # Language combobox handler: save the choice and offer to restart so every widget picks it up.
    def on_lang(_e=None):
        code = next((c for c, n in LANGS.items() if n == lang_var.get()), "en")
        if code == LANG["code"]:
            return
        settings["lang"] = code
        save_settings(settings)
        # the new language is read when the app starts, so offer to restart it right away
        if messagebox.askyesno(APP, "Restart the app now to switch language?\n(Your files and settings are kept.)"):
            try:
                if getattr(sys, "frozen", False):
                    subprocess.Popen([sys.executable])
                else:
                    subprocess.Popen([sys.executable, str(Path(__file__).resolve())])
                root.destroy()
            except Exception:  # noqa: BLE001
                messagebox.showinfo(APP, "Please close and reopen the app to use the new language.")

    # ------------------------------------------------------------------ input card: thumbnail, name, info chips, save folder
    name_var = tk.StringVar(value="No file chosen")
    save_var = tk.StringVar()
    chips_state = {"items": []}
    hint = "Drag a file or folder onto this window, or use the buttons on the right." if dnd else "Choose a file or a folder with the buttons on the right. (pip install tkinterdnd2 adds drag-and-drop.)"
    info_var.set(hint)
    card_cv, card = round_frame(root, "panel", "border", 16)
    card_cv.pack(fill="x", padx=14, pady=(10, 4))
    card.columnconfigure(1, weight=1)
    thumb_box = reg(tk.Frame(card, width=172, height=100), bg="chip")
    thumb_box.grid(row=0, column=0, rowspan=2, sticky="nw", padx=12, pady=12)
    thumb_box.pack_propagate(False)
    thumb_lbl = reg(tk.Label(thumb_box, text="＋", font=f_title), bg="chip", fg="muted")
    thumb_lbl.pack(fill="both", expand=True)
    mid = reg(tk.Frame(card), bg="panel")
    mid.grid(row=0, column=1, sticky="nsew", pady=(12, 0))
    reg(tk.Label(mid, textvariable=name_var, font=f_head, anchor="w"), bg="panel", fg="fg").pack(fill="x")
    chips_fr = reg(tk.Frame(mid), bg="panel")
    chips_fr.pack(fill="x", pady=(6, 2))
    info_lbl = reg(tk.Label(mid, textvariable=info_var, font=f_small, anchor="w", justify="left", wraplength=700), bg="panel", fg="muted")
    info_lbl.pack(fill="x")
    wrapped.append(info_lbl)
    saves = reg(tk.Frame(mid), bg="panel")
    saves.pack(fill="x", pady=(6, 0))
    reg(tk.Label(saves, text="Saves to", font=f_small), bg="panel", fg="muted").pack(side="left")
    reg(tk.Label(saves, textvariable=save_var, font=f_small), bg="panel", fg="fg").pack(side="left", padx=(6, 8))
    chg = tk.Label(saves, text="Change", font=f_small, fg=GOLD, cursor="hand2")
    reg(chg, bg="panel")
    chg.pack(side="left")
    rst = tk.Label(saves, text="Same as source", font=f_small, fg=GOLD, cursor="hand2")
    reg(rst, bg="panel")
    rst.pack(side="left", padx=(12, 0))
    right = reg(tk.Frame(card), bg="panel")
    right.grid(row=0, column=2, sticky="ne", padx=12, pady=12)
    # Second line: a path box (paste or type a path) and the recent-files list.
    pathrow = reg(tk.Frame(card), bg="panel")
    pathrow.grid(row=1, column=1, columnspan=2, sticky="ew", padx=(0, 12), pady=(0, 12))
    pathrow.columnconfigure(0, weight=1)
    ent = ttk.Entry(pathrow, textvariable=path_var)
    ent.grid(row=0, column=0, sticky="ew")
    recent = ttk.Combobox(pathrow, values=settings.get("recent", []), state="readonly", width=22)
    recent.grid(row=0, column=1, padx=(8, 0))
    recent.set(tr("Recent files"))

    def out_changed(*_):
        save_var.set(out_var.get() or tr("next to the original file"))
    out_var.trace_add("write", out_changed)
    out_changed()

    # Draw the little grey info chips (length, size, codec ...) under the file name.
    def set_chips(items=None):
        if items is not None:
            chips_state["items"] = list(items)
        for c in chips_fr.winfo_children():
            c.destroy()
        p = pal()
        for t in chips_state["items"]:
            tk.Label(chips_fr, text=t, font=f_small, bg=p["chip"], fg=p["fg"], padx=8, pady=2).pack(side="left", padx=(0, 6))
        register_drop_tree(chips_fr)
    rethemers.append(set_chips)

    # Thumbnail of the chosen file (or a placeholder symbol).
    def set_thumb(png=None, glyph="＋"):
        try:
            if png:
                img = tk.PhotoImage(file=png)
                thumb_lbl.configure(image=img, text="")
                thumb_lbl.image = img
            else:
                thumb_lbl.configure(image="", text=glyph)
                thumb_lbl.image = None
        except tk.TclError:
            thumb_lbl.configure(image="", text=glyph)

    # Hide the small grey message line when it is empty.
    def info_changed(*_):
        if info_var.get().strip():
            info_lbl.pack(fill="x", before=saves)
        else:
            info_lbl.pack_forget()
    info_var.trace_add("write", info_changed)

    # Set the main Input path and refresh the info strip and recents.
    def set_path(p):
        state["multi"] = None
        path_var.set(p)
        refresh_info()
        if os.path.isfile(p):
            rec = [x for x in settings.get("recent", []) if x != p]
            settings["recent"] = ([p] + rec)[:10]
            recent["values"] = settings["recent"]
            save_settings(settings)

    # Hold a multi-file selection (several files chosen at once).
    def set_multi(files):
        files = [os.path.normpath(f) for f in files]
        state["multi"] = files
        state["multi_label"] = f"{len(files)} files selected: " + ", ".join(Path(f).name for f in files[:3]) + (" ..." if len(files) > 3 else "")
        path_var.set(state["multi_label"])
        name_var.set(f"{len(files)} files selected")
        set_chips([Path(f).name for f in files[:3]] + (["..."] if len(files) > 3 else []))
        set_thumb(None, "▦")
        info_var.set("Pick an operation to run it on all of them (or add it to the queue).")

    # Return the multi-selection if it is still valid.
    def current_multi():
        return state["multi"] if state["multi"] and path_var.get() == state["multi_label"] else None

    # 'Choose files...' dialog (multi-select).
    def browse_file():
        ft = [("Media files", " ".join("*" + e for e in sorted(VIDEO_EXT | AUDIO_EXT | IMAGE_EXT | SUB_EXT))), ("All files", "*.*")]
        ps = filedialog.askopenfilenames(title="Choose one or more files", filetypes=ft, initialdir=settings.get("lastdir") or None)
        if ps:
            settings["lastdir"] = str(Path(ps[0]).parent)
            if len(ps) > 1:
                set_multi(ps)
            else:
                set_path(os.path.normpath(ps[0]))

    # 'Whole folder...' dialog.
    def browse_folder():
        p = filedialog.askdirectory(title="Choose a folder (batch)", initialdir=settings.get("lastdir") or None)
        if p:
            settings["lastdir"] = p
            set_path(os.path.normpath(p))

    flat_btn(right, "Choose files…", browse_file, "gold").pack(fill="x")
    flat_btn(right, "Whole folder…", browse_folder, "ghost").pack(fill="x", pady=(8, 0))
    recent.bind("<<ComboboxSelected>>", lambda e: set_path(recent.get()))

    # 'Change' for a custom output folder; empty = same folder as the source.
    def browse_out():
        p = filedialog.askdirectory(title="Output folder")
        if p:
            out_var.set(os.path.normpath(p))
            settings["outdir"] = out_var.get()
            save_settings(settings)
    chg.bind("<Button-1>", lambda e: browse_out())
    rst.bind("<Button-1>", lambda e: out_var.set(""))
    ent.bind("<Return>", lambda e: refresh_info())

    # Short chips for the info strip: length, size, codec ...
    def chips_for(inf):
        out = []
        if inf["dur"]:
            mm, ss = divmod(inf["dur"], 60)
            hh, mm = divmod(int(mm), 60)
            out.append(f"{hh}:{mm:02d}:{int(ss):02d}" if hh else f"{mm}:{int(ss):02d}")
        if inf["has_v"]:
            out.append(f'{inf["w"]}x{inf["h"]}')
            out.append((f'{inf["v"].get("codec_name", "?")} ' + (f'{inf["fps"]:.0f}fps' if inf["fps"] else "")).strip())
        if inf["has_a"]:
            out.append(f'audio {inf["a"].get("codec_name", "?")}')
        if inf["size"]:
            out.append(f'{inf["size"] / 1e6:.1f} MB')
        return out

    # Apply a finished file probe (only if the box still holds the same file).
    def show_file(p, items, png, glyph):
        if path_var.get().strip().strip('"') != p:
            return
        set_chips(items)
        set_thumb(png, glyph)
        info_var.set("")

    # Probe the current input in a worker thread and show its name, chips and thumbnail.
    def refresh_info():
        if current_multi():
            return
        p = path_var.get().strip().strip('"')
        if not p:
            name_var.set("No file chosen")
            set_chips([])
            set_thumb(None)
            info_var.set(hint)
            return
        if not have_ff:
            info_var.set("ffmpeg is not installed yet. Use the Install ffmpeg prompt (or restart the app) to download it.")
            return
        if os.path.isdir(p):
            n = sum(1 for f in Path(p).iterdir() if f.suffix.lower() in (VIDEO_EXT | AUDIO_EXT | IMAGE_EXT))
            name_var.set(Path(p).name or p)
            set_chips([f"{n} media files"])
            set_thumb(None, "\U0001F4C1")
            info_var.set("Whole folder: every media file in it is processed.")
        elif os.path.isfile(p):
            name_var.set(Path(p).name)
            set_chips([])
            info_var.set("Reading file…")

            def work():
                inf = probe(p)
                items = chips_for(inf)
                png, glyph = None, "\U0001F3B5"
                if inf["has_v"]:
                    glyph = "\U0001F3AC"
                    tmp = os.path.join(tempfile.gettempdir(), "om_input_thumb.png")
                    try:
                        if os.path.exists(tmp):
                            os.remove(tmp)
                    except OSError:
                        pass
                    if grab_frame(p, min(1.0, inf["dur"] / 3) if inf["dur"] else 0, tmp, box=(168, 96)):
                        png = tmp
                q.put(("call", lambda: show_file(p, items, png, glyph)))
            threading.Thread(target=work, daemon=True).start()
        else:
            name_var.set("No file chosen")
            set_chips([])
            set_thumb(None)
            info_var.set("That path does not exist.")

    # ------------------------------------------------------------------ bottom bar (packed first so the body can expand)
    bot = reg(tk.Frame(root), bg="bg")
    bot.pack(side="bottom", fill="x")
    row_cv, row = round_frame(bot, "panel", "border", 16)
    row_cv.pack(side="bottom", fill="x", padx=14, pady=(4, 10))
    # Details panel: the full log. Hidden until "Show details" is pressed (opens by itself when something fails).
    detail = reg(tk.Frame(bot), bg="bg")
    dhead = reg(tk.Frame(detail), bg="bg")
    dhead.pack(fill="x", pady=(0, 4))
    reg(tk.Label(dhead, text="Details", font=f_bold), bg="bg", fg="fg").pack(side="left")
    ttk.Button(dhead, text="Copy last command", command=lambda: copy_last()).pack(side="right")
    logwrap = tk.Frame(detail)
    logwrap.pack(fill="x")
    logbox = tk.Text(logwrap, height=8, wrap="word", font=f_mono, state="disabled", relief="flat", borderwidth=0, padx=8, pady=6)
    logsb = ttk.Scrollbar(logwrap, orient="vertical", command=logbox.yview)
    logbox.configure(yscrollcommand=logsb.set)
    logsb.pack(side="right", fill="y")
    logbox.pack(side="left", fill="x", expand=True)
    themed_text.append(logbox)

    dot = tk.Canvas(row, width=14, height=14, highlightthickness=0, bd=0)
    reg(dot, bg="panel")
    dot.pack(side="left", padx=(12, 6), pady=12)
    dot_item = dot.create_oval(2, 2, 12, 12, fill=GREEN, outline="")
    status = reg(tk.Label(row, textvariable=status_var, font=f_base, anchor="w", width=24), bg="panel", fg="fg")
    status.pack(side="left")

    # Colour of the status dot: green = ready / finished, gold = running, red = something failed.
    def status_dot(*_):
        s = status_var.get()
        low = s.lower()
        col = GOLD if low.startswith(("running", "queue running", "reading")) else ("#ff6b6b" if ("failed" in low and " 0 failed" not in low) else GREEN)
        dot.itemconfigure(dot_item, fill=col)
    status_var.trace_add("write", status_dot)

    det = {"on": False}

    # Show or hide the details (log) panel.
    def set_details(on):
        det["on"] = bool(on)
        if on:
            detail.pack(fill="x", padx=14, pady=(6, 0), before=row_cv)
            details_btn.configure(text="Hide details")
        else:
            detail.pack_forget()
            details_btn.configure(text="Show details")
    open_btn = ttk.Button(row, text="Open output folder", state="disabled", command=lambda: open_folder())
    open_btn.pack(side="right", padx=(6, 12), pady=8)
    queue_btn = ttk.Button(row, text="Queue (0)", command=lambda: open_queue())
    queue_btn.pack(side="right", padx=3, pady=8)
    cancel_btn = ttk.Button(row, text="Cancel", state="disabled", command=lambda: cancel.set())
    cancel_btn.pack(side="right", padx=3, pady=8)
    details_btn = ttk.Button(row, text="Show details", command=lambda: set_details(not det["on"]))
    details_btn.pack(side="right", padx=3, pady=8)
    pill = tk.Label(row, text="", font=f_small, padx=10, pady=3, cursor="hand2")
    reg(pill, bg="chip")
    pill.pack(side="right", padx=8, pady=8)
    pill.bind("<Button-1>", lambda e: open_settings())
    bar = ttk.Progressbar(row, maximum=1000)
    bar.pack(side="left", fill="x", expand=True, padx=10)

    # ------------------------------------------------------------------ graphics card state (switch lives in Settings)
    gpu_info = {"label": GPU_ENCODERS[gpu_key]["label"] if gpu_available else None}
    gpu_ui = {}

    # Update the bottom-bar pill and, if open, the Settings window's graphics-card row.
    def refresh_gpu_ui():
        p = pal()
        if gpu_info["label"] and gpu_var.get():
            pill.configure(text="●  Graphics card on", fg=GREEN)
        elif gpu_info["label"]:
            pill.configure(text="Graphics card off", fg=p["muted"])
        else:
            pill.configure(text="Using the processor", fg=p["muted"])
        try:
            lbl, sw = gpu_ui.get("status"), gpu_ui.get("switch")
            if lbl is not None:
                if gpu_info["label"]:
                    lbl.configure(text=f"Graphics card found and working ({gpu_info['label']})", fg=GREEN)
                else:
                    lbl.configure(text="No graphics card found. The processor is used.", fg=p["muted"])
            if sw is not None:
                sw.configure(state="normal" if gpu_info["label"] else "disabled")
                sw.redraw()
        except tk.TclError:
            pass
    rethemers.append(refresh_gpu_ui)

    # "Check graphics card": re-runs detection (e.g. after installing a driver), shows the details, and updates the switch.
    def check_gpu():
        if not refresh_tools():
            messagebox.showinfo("Check GPU", "ffmpeg was not found, so the GPU cannot be tested yet.")
            return
        btn = gpu_ui.get("btn")
        try:
            btn.set_text("Checking...")
        except (tk.TclError, AttributeError):
            pass

        def work():
            text, key = gpu_report()
            root.after(0, lambda: done(text, key))

        def done(text, key):
            try:
                btn.set_text("Check graphics card")
            except (tk.TclError, AttributeError):
                pass
            if key:
                STATE["gpu_enc"] = key
                gpu_info["label"] = GPU_ENCODERS[key]["label"]
                gpu_var.set(True)
                STATE["gpu"] = True
            else:
                gpu_info["label"] = None
                gpu_var.set(False)
                STATE["gpu"] = False
            refresh_gpu_ui()
            messagebox.showinfo("Check GPU", text)
        threading.Thread(target=work, daemon=True).start()
    snd_var = tk.BooleanVar(value=settings.get("sounds", True))
    startup_var = tk.BooleanVar(value=settings.get("startup_sound", True))

    # Sound switches: persist the setting and play a sample ping when "job finished" is switched on.
    def toggle_sound():
        settings["sounds"] = snd_var.get()
        save_settings(settings)
        if snd_var.get():
            play_ping("job")

    def toggle_startup():
        settings["startup_sound"] = startup_var.get()
        save_settings(settings)

    # ------------------------------------------------------------------ Settings window
    settings_win = {"w": None}

    def open_settings():
        old = settings_win["w"]
        if old is not None:
            try:
                old.deiconify()
                old.lift()
                old.focus_force()
                return
            except tk.TclError:
                settings_win["w"] = None
        w = tk.Toplevel(root)
        settings_win["w"] = w
        w.title("Settings")
        w.transient(root)
        w.resizable(False, False)
        reg(w, bg="bg")
        hb = reg(tk.Frame(w, bg=BRAND_BG), bg="brand")
        hb.pack(fill="x")
        reg(tk.Label(hb, text="Settings", bg=BRAND_BG, fg=BRAND_FG, font=f_brand), bg="brand").pack(side="left", padx=24, pady=14)
        foot = reg(tk.Frame(w, highlightthickness=1), bg="panel", highlightbackground="border")
        foot.pack(side="bottom", fill="x")

        def close():
            settings_win["w"] = None
            for k in ("status", "switch", "btn"):
                gpu_ui.pop(k, None)
            w.destroy()
        flat_btn(foot, "Done", close, "gold").pack(side="right", padx=24, pady=12)
        w.protocol("WM_DELETE_WINDOW", close)
        w.bind("<Escape>", lambda e: close())
        bodyf = reg(tk.Frame(w), bg="bg")
        bodyf.pack(fill="both", expand=True, padx=24, pady=(16, 8))

        def section(title, first=False):
            if not first:
                reg(tk.Frame(bodyf, height=1), bg="border").pack(fill="x", pady=(14, 14))
            reg(tk.Label(bodyf, text=title.upper(), font=f_small, anchor="w"), bg="bg", fg="muted").pack(fill="x", pady=(0, 8))

        def line(label, sub=None):
            fr = reg(tk.Frame(bodyf), bg="bg")
            fr.pack(fill="x", pady=5)
            lf = reg(tk.Frame(fr), bg="bg")
            lf.pack(side="left", fill="x", expand=True)
            reg(tk.Label(lf, text=label, font=f_base, anchor="w", justify="left"), bg="bg", fg="fg").pack(anchor="w")
            subl = None
            if sub is not None:
                subl = reg(tk.Label(lf, text=sub, font=f_small, anchor="w", justify="left"), bg="bg", fg="muted")
                subl.pack(anchor="w")
            return fr, subl

        section("Appearance", first=True)
        if sv_ttk:
            fr, _ = line("Theme")
            seg = reg(tk.Frame(fr, highlightthickness=1), bg="chip", highlightbackground="border")
            seg.pack(side="right")
            seg_btns = {}

            def draw_seg():
                for nm, b in seg_btns.items():
                    on = state["theme"] == nm
                    try:
                        b.configure(bg=GOLD if on else pal()["chip"], fg=ON_GOLD if on else pal()["fg"], font=f_bold if on else f_base)
                    except tk.TclError:
                        pass

            def pick(nm):
                if state["theme"] != nm:
                    toggle_theme()
                draw_seg()
            for nm, txt in (("dark", "Dark"), ("light", "Light")):
                b = tk.Label(seg, text=txt, padx=16, pady=6, cursor="hand2")
                b.pack(side="left", padx=2, pady=2)
                b.bind("<Button-1>", lambda e, nm=nm: pick(nm))
                seg_btns[nm] = b
            draw_seg()
            rethemers.append(draw_seg)
        fr, _ = line("Language")
        lb = ttk.Combobox(fr, textvariable=lang_var, values=list(LANGS.values()), state="readonly", width=18)
        lb.pack(side="right")
        lb.bind("<<ComboboxSelected>>", on_lang)
        fr, _ = line("Text size")
        reg(tk.Label(fr, text="A", font=f_small), bg="bg", fg="muted").pack(side="left", padx=(0, 6))
        fs_var = tk.DoubleVar(value=fsize["v"])

        def on_fs(v):
            n = int(round(float(v)))
            if n != fsize["v"]:
                set_fsize(n - fsize["v"])
        sc = ttk.Scale(fr, from_=10, to=22, orient="horizontal", length=150, variable=fs_var, command=on_fs)
        sc.pack(side="left")
        reg(tk.Label(fr, text="A", font=f_head), bg="bg", fg="muted").pack(side="left", padx=(6, 0))

        section("Speed")
        fr, sub = line("Use the graphics card when there is one", "")
        sw = make_switch(fr, gpu_var, lambda: (STATE.update(gpu=gpu_var.get()), refresh_gpu_ui()))
        sw.pack(side="right")
        gpu_ui["status"], gpu_ui["switch"] = sub, sw
        fr, _ = line("")
        gbtn = flat_btn(fr, "Check graphics card", check_gpu, "ghost", bgkey="bg")
        gbtn.pack(side="left")
        gpu_ui["btn"] = gbtn
        refresh_gpu_ui()

        section("Sounds")
        fr, _ = line("Play a sound when a job finishes")
        make_switch(fr, snd_var, toggle_sound).pack(side="right")
        fr, _ = line("Play the start-up sound")
        make_switch(fr, startup_var, toggle_startup).pack(side="right")

        section("For experts")
        fr, _ = line("Show the ffmpeg commands in the details")
        make_switch(fr, cmd_var).pack(side="right")
        w.update_idletasks()
        try:
            w.geometry(f"+{root.winfo_rootx() + 80}+{root.winfo_rooty() + 40}")
        except tk.TclError:
            pass
        title_bar_for(w)

    # Dark native title bar for a secondary window (best effort).
    def title_bar_for(win):
        if os.name != "nt":
            return
        try:
            import pywinstyles
            pywinstyles.apply_style(win, "dark" if state["theme"] == "dark" else "normal")
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------ body: sidebar + content
    body = ttk.Frame(root)
    body.pack(fill="both", expand=True, padx=14, pady=(8, 4))
    body.columnconfigure(1, weight=1)
    body.rowconfigure(0, weight=1)
    scrollers = {}

    # Create a canvas-based vertically scrolling frame (used by category pages and long dialogs).
    def make_scroll(parent, fit_width=False):
        """A frame that gets a vertical scroll bar (only when needed) and mouse-wheel scrolling."""
        outer = ttk.Frame(parent)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(0, weight=1)
        cv = tk.Canvas(outer, highlightthickness=0, borderwidth=0, yscrollincrement=24, bg=pal()["bg"])
        vs = ttk.Scrollbar(outer, orient="vertical", command=cv.yview)
        inner = ttk.Frame(cv)
        win = cv.create_window((0, 0), window=inner, anchor="nw")
        cv.configure(yscrollcommand=vs.set)
        cv.grid(row=0, column=0, sticky="nsew")
        vs.grid(row=0, column=1, sticky="ns")
        themed_canvas.append(cv)

        def sync(_e=None):
            cv.configure(scrollregion=cv.bbox("all"))
            if fit_width:
                cv.configure(width=inner.winfo_reqwidth())
            if inner.winfo_reqheight() <= cv.winfo_height():
                cv.yview_moveto(0)

        def on_canvas(e):
            cv.itemconfigure(win, width=e.width)
            sync()
        inner.bind("<Configure>", sync)
        cv.bind("<Configure>", on_canvas)
        root.after(300, sync)
        scrollers[outer] = (cv, inner)
        return outer, inner

    # Mouse-wheel routing to whichever scroll area is under the pointer.
    def on_wheel(e):
        try:
            w = root.winfo_containing(e.x_root, e.y_root)
        except Exception:  # noqa: BLE001
            return
        while w is not None:
            if w in scrollers:
                cv, inner = scrollers[w]
                if inner.winfo_reqheight() > cv.winfo_height():
                    cv.yview_scroll(-1 if e.delta > 0 else 1, "units")
                    cv.yview_scroll(-1 if e.delta > 0 else 1, "units")
                return
            w = getattr(w, "master", None)
    root.bind_all("<MouseWheel>", on_wheel)

    side_outer, side = make_scroll(body, fit_width=True)
    side_outer.grid(row=0, column=0, sticky="ns", padx=(0, 12))
    content = ttk.Frame(body)
    content.grid(row=0, column=1, sticky="nsew")
    content.columnconfigure(0, weight=1)
    content.rowconfigure(1, weight=1)
    # Search box above the tool grid.
    search_var = tk.StringVar()
    sbar = ttk.Frame(content)
    sbar.grid(row=0, column=0, sticky="ew", pady=(0, 8))
    sbar.columnconfigure(1, weight=1)
    ttk.Label(sbar, text=f"\U0001F50E  Search all {len(OPS)} tools").grid(row=0, column=0, padx=(2, 10))
    search_ent = ttk.Entry(sbar, textvariable=search_var)
    search_ent.grid(row=0, column=1, sticky="ew")
    pages = ttk.Frame(content)
    pages.grid(row=1, column=0, sticky="nsew")
    pages.columnconfigure(0, weight=1)
    pages.rowconfigure(0, weight=1)

    cat_frames, cat_inner = {}, {}
    cat_var = tk.StringVar(value=settings.get("cat", "Video") if settings.get("cat") in CATEGORIES + ["Favourites"] else "Video")
    ops_by_id = {o["id"]: o for o in OPS}

    # Button press handler: checks an input is chosen before opening an operation's option window.
    def open_op(spec):
        """Operation button pressed. If no input file/folder is chosen yet, play the Windows warning sound, tell the user
        and put the cursor in the Input box instead of opening the option window. Operations that let you list their own
        clips/photos inside their window (join, crossfade, slideshow: folder_one) may start with an empty Input box."""
        p = path_var.get().strip().strip('"')
        if not spec.get("folder_one") and spec["id"] != "timeline" and not current_multi() and not (p and os.path.exists(p)):
            if not play_alert():  # standard Windows / macOS alert sound
                root.bell()
            ent.focus_set()
            messagebox.showwarning(APP, "Please select an input file or folder first.\n\nUse Choose files..., Whole folder..., or drag a file onto this window.")
            return
        open_dialog(spec)

    # One-line description for a tool card: the first sentence of its plain-English description.
    def short_doc(spec):
        d = TOOL_DOCS.get(spec["id"]) or spec.get("tip") or ""
        d = d.strip().split(". ")[0].rstrip(".")
        if len(d) > 74:
            d = d[:74].rsplit(" ", 1)[0] + "…"
        return d

    # One tool card: icon, short title and a grey one-line description. The whole card is clickable.
    def make_card(parent, spec):
        p = pal()
        outer, c = round_frame(parent, "panel", "border", 16)
        c.configure(cursor="hand2", takefocus=1)
        c.columnconfigure(1, weight=1)
        icon = TOOL_ICONS.get(spec["id"]) or CAT_ICONS.get(spec["cat"], "")
        ic = tk.Label(c, text=icon, font=f_icon, bg=p["panel"], fg=GOLD, width=2)
        ic.grid(row=0, column=0, rowspan=2, padx=(8, 4), pady=8)
        title = tr(spec["label"]).split(" (")[0]
        tl = tk.Label(c, text=title, font=f_bold, bg=p["panel"], fg=p["fg"], anchor="w", justify="left")
        tl.grid(row=0, column=1, sticky="ew", padx=(0, 8), pady=(8, 0))
        dl = tk.Label(c, text=short_doc(spec), font=f_small, bg=p["panel"], fg=p["muted"], anchor="nw", justify="left")
        dl.grid(row=1, column=1, sticky="new", padx=(0, 8), pady=(0, 8))
        for x in (ic, tl, dl):
            themed.append((x, {"bg": "panel"}))
        tl_fg = (tl, {"fg": "fg"})
        themed.append(tl_fg)
        themed.append((dl, {"fg": "muted"}))
        themed.append((ic, {"fg": "gold"}))

        def inside():
            try:
                x, y = outer.winfo_pointerxy()
                return outer.winfo_rootx() <= x < outer.winfo_rootx() + outer.winfo_width() and outer.winfo_rooty() <= y < outer.winfo_rooty() + outer.winfo_height()
            except tk.TclError:
                return False

        def hover(on):
            try:
                outer.itemconfigure("bg", outline=GOLD if on else pal()["border"])
            except tk.TclError:
                pass
        for x in (outer, c, ic, tl, dl):
            x.bind("<Enter>", lambda e: hover(True))
            x.bind("<Leave>", lambda e: hover(inside()))
            x.bind("<Button-1>", lambda e, s=spec: open_op(s))
        c.bind("<Return>", lambda e, s=spec: open_op(s))
        c.bind("<space>", lambda e, s=spec: open_op(s))

        def wrap(e):
            w_ = max(120, e.width - 70)
            tl.configure(wraplength=w_)
            dl.configure(wraplength=w_)
        c.bind("<Configure>", wrap, add="+")
        return outer

    # Lay operation cards out in a responsive 3-column grid.
    def fill_buttons(fr, ops, start_row=1):
        for i, spec in enumerate(ops):
            make_card(fr, spec).grid(row=start_row + i // 3, column=i % 3, sticky="nsew", padx=6, pady=6)
        for col in range(3):
            fr.columnconfigure(col, weight=1, uniform="c")
        for rw in range((len(ops) + 2) // 3):
            fr.rowconfigure(start_row + rw, uniform="rows", minsize=88)

    # Get (or create) a scrolling page frame and clear it.
    def page(key):
        if key not in cat_frames:
            outer_, inner_ = make_scroll(pages)
            outer_.grid(row=0, column=0, sticky="nsew")
            cat_frames[key], cat_inner[key] = outer_, inner_
        fr = cat_inner[key]
        for w in fr.winfo_children():
            w.destroy()
        return fr

    # Build one category page (heading, one-line description and its tool cards).
    def build_cat(cat):
        fr = page(cat)
        if cat == "Favourites":
            ops = [ops_by_id[i] for i in settings.get("favs", []) if i in ops_by_id]
        else:
            ops = [o for o in OPS if o["cat"] == cat]
        ttk.Label(fr, text=f"{CAT_ICONS.get(cat, '')}  {cat}", style="Head.TLabel").grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 2))
        if not ops:
            ttk.Label(fr, text="No favourites yet.\nOpen any operation and tick ★ Add to favourites.", style="Muted.TLabel").grid(row=1, column=0, columnspan=3, sticky="w", pady=20)
        else:
            fill_buttons(fr, ops, 1)
        register_drop_tree(fr)
        style_side()

    # Show the matching tools from every group while the search box has text.
    def build_search():
        text = search_var.get().strip().lower()
        if not text:
            show_cat()
            return
        hits = [o for o in OPS if text in " ".join([o["label"], tr(o["label"]), o["cat"], TOOL_DOCS.get(o["id"], "")]).lower()]
        fr = page("__search__")
        ttk.Label(fr, text=f"\U0001F50E  {len(hits)} found for “{search_var.get().strip()}”", style="Head.TLabel").grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 6))
        if hits:
            fill_buttons(fr, hits, 1)
        else:
            ttk.Label(fr, text="Nothing matches. Try a shorter word, for example trim, speed or audio.", style="Muted.TLabel").grid(row=1, column=0, columnspan=3, sticky="w", pady=20)
        register_drop_tree(fr)
        cat_frames["__search__"].tkraise()
        style_side()

    search_job = {"id": None}

    def on_search(*_):
        if search_job["id"]:
            root.after_cancel(search_job["id"])
        search_job["id"] = root.after(180, build_search)
    search_var.trace_add("write", on_search)
    search_ent.bind("<Escape>", lambda e: search_var.set(""))

    # Switch the visible category page (and clear any search).
    def show_cat():
        settings["cat"] = cat_var.get()
        save_settings(settings)
        if search_var.get():
            search_var.set("")
            return
        fr = cat_frames.get(cat_var.get())
        if fr is not None:
            fr.tkraise()
        style_side()

    # Sidebar: one row per group with an icon, its tool count and a gold marker on the selected group.
    side_rows = {}

    def style_side():
        p = pal()
        searching = bool(search_var.get().strip())
        for cat, (rw, mark, ic, nm, ct) in side_rows.items():
            on = cat == cat_var.get() and not searching
            bg = p["side_sel"] if on else p["bg"]
            for x in (rw, ic, nm, ct):
                x.configure(bg=bg)
            mark.configure(bg=GOLD if on else bg)
            ic.configure(fg=GOLD if on else p["muted"])
            nm.configure(fg=p["fg"], font=f_bold if on else f_base)
            ct.configure(fg=p["muted"])
            n = len(settings.get("favs", [])) if cat == "Favourites" else sum(1 for o in OPS if o["cat"] == cat)
            ct.configure(text=str(n))

    def select_cat(cat):
        cat_var.set(cat)
        show_cat()

    def build_side():
        for w in side.winfo_children():
            w.destroy()
        side_rows.clear()
        for cat in ["Favourites"] + CATEGORIES:
            rw = tk.Frame(side, cursor="hand2", takefocus=1)
            mark = tk.Frame(rw, width=4)
            mark.pack(side="left", fill="y")
            ic = tk.Label(rw, text=CAT_ICONS.get(cat, ""), font=f_bold, width=3)
            ic.pack(side="left", pady=9)
            nm = tk.Label(rw, text=cat, anchor="w", width=17)
            nm.pack(side="left", fill="x", expand=True)
            ct = tk.Label(rw, font=f_small, width=3, anchor="e")
            ct.pack(side="right", padx=(0, 8))
            for x in (rw, ic, nm, ct):
                x.bind("<Button-1>", lambda e, c=cat: select_cat(c))
            rw.bind("<Return>", lambda e, c=cat: select_cat(c))
            rw.bind("<space>", lambda e, c=cat: select_cat(c))
            rw.pack(fill="x", pady=2)
            side_rows[cat] = (rw, mark, ic, nm, ct)
        style_side()
    rethemers.append(lambda: style_side())

    # Drag-and-drop a file/folder onto the window (tkinterdnd2).
    def on_drop(event):
        try:
            files = root.tk.splitlist(event.data)
        except Exception:  # noqa: BLE001
            files = [event.data]
        if files:
            if len(files) > 1 and all(os.path.isfile(f) for f in files):
                set_multi(files)
            else:
                set_path(os.path.normpath(files[0]))
                if len(files) > 1:
                    log(f"You dropped {len(files)} items including a folder; using the first. Drop several files together to batch them.")

    # Make every child widget a drop target too.
    def register_drop_tree(w):
        if not dnd:
            return
        try:
            w.drop_target_register(DND_FILES)
            w.dnd_bind("<<Drop>>", on_drop)
        except Exception:  # noqa: BLE001
            pass
        for c in w.winfo_children():
            register_drop_tree(c)

    build_side()

    # Repaint every themed widget once the window is on screen (guards against colours being reset while it opens).
    def refresh_all():
        retheme()
        for c_ in ["Favourites"] + CATEGORIES:
            build_cat(c_)
        show_cat()
        try:
            write_log(f"colours: header={header.cget('bg')} card={card.cget('bg')} (expected {pal()['brand']} / {pal()['panel']})")
        except Exception:  # noqa: BLE001
            pass
    refresh_gpu_ui()
    status_dot()
    info_changed()
    # ------------------------------------------------------------------ helpers used by dialogs / worker
    # Append a line to the log box (always called on the GUI thread via the queue).
    def log(msg):
        q.put(("log", msg))

    # 'Open output folder' button (Explorer / xdg-open / open).
    def open_folder_path(d):
        if os.name == "nt":
            os.startfile(d)  # noqa: S606
        else:
            subprocess.Popen(["open" if IS_MAC else "xdg-open", d])

    def open_folder():
        d = state["outdir"]
        if d and os.path.isdir(d):
            open_folder_path(d)

    # Heart of thread safety: worker threads never touch Tk. They put tuples on the
    #  queue `q` - ('log', text), ('prog', fraction), ('info', text), ('call', fn),
    #  ('done', ok, fail) - and pump() drains it every 100 ms on the GUI thread.
    #  The 'done' branch re-enables buttons, plays the completion ping and updates
    #  the status line.
    def pump():
        try:
            while True:
                kind, val = q.get_nowait()
                if kind == "log":
                    logbox.configure(state="normal")
                    logbox.insert("end", val + "\n")
                    logbox.see("end")
                    logbox.configure(state="disabled")
                elif kind == "prog":
                    bar["value"] = val * 1000
                elif kind == "info":
                    info_var.set(val)
                elif kind == "call":
                    try:
                        val()
                    except Exception:  # noqa: BLE001
                        pass
                elif kind == "done":
                    state["running"] = False
                    cancel_btn.configure(state="disabled")
                    ok, fail, outs = val
                    play_ping(ping_kind(ok, fail, state.get("batch", False) or ok + fail > 1))
                    if outs:
                        state["outdir"] = str(Path(outs[-1]).parent if not os.path.isdir(outs[-1]) else outs[-1])
                        open_btn.configure(state="normal")
                    logbox.configure(state="normal")
                    logbox.insert("end", f"\nFinished: {ok} ok, {fail} failed.\n")
                    for o in outs[:20]:
                        logbox.insert("end", f"  -> {o}\n")
                    logbox.see("end")
                    logbox.configure(state="disabled")
                    status_var.set(f"Finished: {ok} ok, {fail} failed")
                    if fail:
                        set_details(True)
        except queue.Empty:
            pass
        root.after(100, pump)

    # Map an option's ftype to the file-dialog filter list.
    def ft_for(t):
        ex = {"audio": AUDIO_EXT | VIDEO_EXT, "image": IMAGE_EXT, "video": VIDEO_EXT, "sub": SUB_EXT, "lut": {".cube", ".3dl"},
              "media": VIDEO_EXT | AUDIO_EXT | IMAGE_EXT}.get(t)
        return ([("Files", " ".join("*" + e for e in sorted(ex))), ("All files", "*.*")] if ex else [("All files", "*.*")])

    # ------------------------------------------------------------------ option dialog
    # The per-operation window: builds one widget per option in spec['opts'] (entry,
    #  spinbox-like int/float, checkbox, combobox, file picker, multi-file list),
    #  adds sliders where SLIDERS defines them, a tip line, the Favourite star, and
    #  the buttons: Copy ffmpeg command / Add to queue / Run. `collect()` reads the
    #  widgets back into a raw dict; `go(mode)` validates, then runs, queues or
    #  copies. Last-used values are remembered per operation.
    # ------------------------------------------------------------------ Timeline editor (multi-track video and audio)
    def open_timeline(spec):
        import copy
        if state.get("tl_win") is not None:
            try:
                state["tl_win"].deiconify()
                state["tl_win"].lift()
                return
            except tk.TclError:
                state["tl_win"] = None
        win = tk.Toplevel(root)
        state["tl_win"] = win
        win.title("Timeline AV Studio - multi-track video, audio and effects")
        win.geometry("1240x820")
        win.minsize(900, 600)
        P = {"p": tl_new(), "sel": None, "t": 0.0, "pps": 40.0, "undo": [], "redo": [], "snap": True, "play": None, "drag": None,
             "px": {}, "peaks": {}, "thumbs": {}, "imgs": {}, "infos": {}, "pv": None, "pvkey": None, "path": None, "busy": False, "pool": [], "mth": {}, "msel": None, "mdrag": None, "tsel": None}
        ROW = {"v": 100, "a": 78, "f": 40}
        HEAD_W, RULER_H = 168, 28
        SL0, SL1 = 44, HEAD_W - 40  # the little sliders in each track label
        pl = pal()
        C_BG, C_ROW, C_V, C_I, C_A, C_SEL, C_TXT = pl["log_bg"], pl["panel"], "#2f6fdb", "#1f8a8a", "#8e5bd0", GOLD, "#ffffff"
        C_F = "#c2570c"
        FGT, MUT = pl["fg"], pl["muted"]
        win.configure(bg=pl["bg"])
        # the same navy band as the main window: logo, name, and where this tool lives
        hb = tk.Frame(win, bg=BRAND_BG)
        hb.pack(fill="x")
        try:
            tl_logo = tk.PhotoImage(data=LOGO_B64["1x"])
            ll = tk.Label(hb, image=tl_logo, bg=BRAND_BG, bd=0)
            ll.image = tl_logo
            ll.pack(side="left", padx=(14, 4), pady=4)
        except tk.TclError:
            pass
        tk.Label(hb, text="Timeline AV Studio", bg=BRAND_BG, fg=BRAND_FG, font=f_brand).pack(side="left", padx=(8, 8), pady=8)
        tk.Label(hb, text="Combine  \u203A  multi-track video and audio", bg=BRAND_BG, fg="#9fb6cf", font=f_small).pack(side="left", pady=(10, 4))
        fav_on = [spec["id"] in settings.get("favs", [])]
        fav_lbl = tk.Label(hb, text="", bg=BRAND_BG, fg=GOLD, font=(UI_FONT, 11), cursor="hand2")
        fav_lbl.pack(side="right", padx=14)

        def fav_show():
            fav_lbl.config(text=("\u2605  In favourites" if fav_on[0] else "\u2606  Add to favourites"))

        def fav_toggle(_e=None):
            fav_on[0] = not fav_on[0]
            favs = [i for i in settings.get("favs", []) if i != spec["id"]]
            if fav_on[0]:
                favs.append(spec["id"])
            settings["favs"] = favs
            save_settings(settings)
            fav_show()
            try:
                build_cat("Favourites")
            except Exception:
                pass
        fav_lbl.bind("<Button-1>", fav_toggle)
        fav_show()
        try:
            _st = ttk.Style(win)
            _st.configure("TL.TButton", font=(UI_FONT, 11), padding=(14, 10))
        except tk.TclError:
            pass
        gold_line = tk.Frame(win, bg=GOLD, height=2)
        gold_line.pack(fill="x")
        top = tk.Frame(win, bg=pl["bg"])
        top.pack(fill="x", padx=8, pady=(8, 2))
        top2 = tk.Frame(win, bg=pl["bg"])
        top2.pack(fill="x", padx=8, pady=(0, 6))
        mid = ttk.Frame(win)
        pass
        mid.columnconfigure(1, weight=1)
        mid.rowconfigure(0, weight=1)
        stage = tk.Frame(mid, bg="#101010")
        media = ttk.LabelFrame(mid, text="Media", padding=6, width=300)
        media.grid(row=0, column=0, sticky="ns", padx=(8, 4), pady=4)
        media.grid_propagate(False)
        stage.grid(row=0, column=1, sticky="nsew", padx=(4, 4), pady=4)
        pic = tk.Label(stage, bg="#101010", bd=0)
        pic.pack(expand=True)
        props = ttk.LabelFrame(mid, text="Selected clip", padding=8, width=250)
        props.grid(row=0, column=2, sticky="ns", padx=(4, 8), pady=4)
        props.grid_propagate(False)
        tbar = tk.Frame(win, bg=pl["bg"])
        pass
        tl_frame = tk.Frame(win, bg=pl["bg"])
        pass
        head = tk.Canvas(tl_frame, width=HEAD_W, height=200, bg=C_BG, highlightthickness=0)
        head.grid(row=0, column=0, sticky="ns")
        cv = tk.Canvas(tl_frame, height=200, bg=C_BG, highlightthickness=0, cursor="arrow")
        cv.grid(row=0, column=1, sticky="ew")
        hs = ttk.Scrollbar(tl_frame, orient="horizontal", command=cv.xview)
        hs.grid(row=1, column=1, sticky="ew")
        def yview(*a):
            cv.yview(*a)
            head.yview(*a)
        vs = ttk.Scrollbar(tl_frame, orient="vertical", command=yview)
        vs.grid(row=0, column=2, sticky="ns")
        cv.configure(xscrollcommand=hs.set, yscrollcommand=vs.set)
        tl_frame.columnconfigure(1, weight=1)
        sbar = tk.Frame(win, bg=pl["bg"])
        sbar.pack(side="bottom", fill="x", padx=10, pady=(0, 8))
        tl_frame.pack(side="bottom", fill="x", padx=8, pady=(2, 4))
        tbar.pack(side="bottom", fill="x", padx=8, pady=(0, 4))
        mid.pack(side="top", fill="both", expand=True)
        status = ttk.Label(sbar, text="Add clips with the buttons above, drag them to move, drag their ends to trim, press S to split.", style="Muted.TLabel")
        status.pack(side="left", fill="x", expand=True)
        stop_btn = flat_btn(sbar, "Stop export", lambda: (cancel.set(), status.configure(text="Stopping the export...")), bgkey="bg")
        def open_out():
            d = state.get("outdir") or out_var.get().strip()
            if not (d and os.path.isdir(d)):
                first_ = next((c["src"] for t_ in P["p"]["tracks"] for c in t_["clips"] if c["media"] in ("v", "i")), None)
                d = os.path.dirname(first_) if first_ else ""
            if d and os.path.isdir(d):
                open_folder_path(d)
            else:
                status.configure(text="No output folder yet. Export first, or choose one in the main window.")
        flat_btn(sbar, "Open output folder", open_out, bgkey="bg").pack(side="right", padx=(8, 0))
        xbar = ttk.Progressbar(sbar, orient="horizontal", length=260, mode="determinate", maximum=1000)
        xpct = ttk.Label(sbar, text="", style="Muted.TLabel", width=6)
        P["xwas"] = False

        def watch_export():
            if not win.winfo_exists():
                return
            running = bool(state.get("running")) and P.get("xmine", False)
            if running:
                if not P["xwas"]:
                    xpct.pack(side="right")
                    stop_btn.pack(side="right", padx=(8, 0))
                    xbar.pack(side="right", padx=(8, 0))
                    P["xwas"] = True
                v = float(bar["value"])
                xbar["value"] = v
                xpct.configure(text="%d%%" % round(v / 10))
            elif P["xwas"]:
                P["xwas"] = False
                P["xmine"] = False
                for w_ in (xbar, xpct, stop_btn):
                    w_.pack_forget()
                st_ = status_var.get()
                status.configure(text=st_ + (". Saved in: " + state["outdir"] if state.get("outdir") and "ok" in st_ and "0 ok" not in st_ else ""))
            win.after(250, watch_export)
        win.after(250, watch_export)

        # ---- helpers
        def info(src):
            if src not in P["infos"]:
                P["infos"][src] = probe(src)
            return P["infos"][src]

        def dur_all():
            return tl_end(P["p"])

        def x_of(t):
            return t * P["pps"]

        def t_of(x):
            return max(0.0, x / P["pps"])

        def clock(t):
            return f"{int(t // 60)}:{t % 60:04.1f}"

        def snapshot():
            P["undo"].append(json.dumps(P["p"]))
            del P["undo"][:-60]
            P["redo"].clear()

        def restore(text):
            P["p"] = json.loads(text)
            if P["sel"] is not None and tl_find(P["p"], P["sel"])[1] is None:
                P["sel"] = None
            changed()

        def undo(*_):
            if P["undo"]:
                P["redo"].append(json.dumps(P["p"]))
                restore(P["undo"].pop())

        def redo(*_):
            if P["redo"]:
                P["undo"].append(json.dumps(P["p"]))
                restore(P["redo"].pop())

        def sel_clip():
            return tl_find(P["p"], P["sel"])[1] if P["sel"] is not None else None

        def first_video_info():
            for t in P["p"]["tracks"]:
                for c in t["clips"]:
                    if c["media"] in ("v", "i"):
                        return info(c["src"])
            return None

        def canvas_wh():
            P["p"]["canvas"] = canvas_var.get()
            return tl_canvas(P["p"], first_video_info())

        # ---- background copies for preview, thumbnails and waveforms
        def need_proxy(c):
            if c["media"] == "f":
                return
            if c["media"] == "v" and c["src"] not in P["px"]:
                px = ZPProxy(c["src"])
                px.start()
                P["px"][c["src"]] = px
                win.after(900, tick_build)
            if c["media"] != "i" and c["src"] not in P["peaks"] and info(c["src"]).get("has_a"):
                P["peaks"][c["src"]] = None

                def work(src=c["src"]):
                    try:
                        import numpy as np
                        r = tl_run([FFMPEG, "-hide_banner", "-nostdin", "-loglevel", "error", "-i", src, "-vn", "-ac", "1", "-ar", "2000", "-f", "f32le", "-"])
                        a = np.abs(np.frombuffer(r.stdout, np.float32))
                        n = len(a) // 100  # 20 values per second
                        P["peaks"][src] = a[:n * 100].reshape(n, 100).max(axis=1) if n else a[:0]
                    except Exception as e:  # noqa: BLE001
                        write_log(f"timeline waveform failed: {e!r}")
                        P["peaks"][src] = []
                    q.put(("call", lambda: redraw()))
                threading.Thread(target=work, daemon=True).start()

        def tick_build():
            if not win.winfo_exists():
                return
            busy = [px for px in P["px"].values() if not px.done and not px.failed]
            if busy:
                P["thumbs"].clear()
            P["pvkey"] = None
            redraw()
            show_preview()
            if busy:
                win.after(900, tick_build)

        def src_frame(src, st):
            c_px = P["px"].get(src)
            return c_px.frame(st) if c_px is not None and not c_px.failed else None

        def still(src):
            if src not in P["imgs"]:
                import cv2
                P["imgs"][src] = cv2.imread(src)
            return P["imgs"][src]

        # ---- preview: the picture at the playhead, built from the small copies
        def compose(t, maxw, maxh, fx=True):
            import numpy as np
            import cv2
            W, H = canvas_wh()
            k = min(maxw / float(W), maxh / float(H))
            pw, ph = max(2, int(W * k)), max(2, int(H * k))
            out = np.zeros((ph, pw, 3), np.uint8)
            for tr in reversed([t_ for t_ in P["p"]["tracks"] if t_["kind"] == "v" and not t_.get("hide")]):
                for c in tr["clips"]:
                    if not (c["pos"] <= t < c["pos"] + c["dur"]):
                        continue
                    fr = still(c["src"]) if c["media"] == "i" else src_frame(c["src"], tl_srct(c, t))
                    if fr is None:
                        continue
                    sc = max(5.0, float(c.get("sc", 100))) / 100.0
                    bh, bw = fr.shape[:2]
                    f = min(pw * sc / bw, ph * sc / bh)
                    nw, nh = max(1, int(bw * f)), max(1, int(bh * f))
                    img = cv2.resize(fr, (nw, nh), interpolation=cv2.INTER_AREA if f < 1 else cv2.INTER_LINEAR)
                    x0 = int((pw - nw) / 2 + pw * float(c.get("x", 0)) / 100)
                    y0 = int((ph - nh) / 2 + ph * float(c.get("y", 0)) / 100)
                    xa, ya, xb, yb = max(0, x0), max(0, y0), min(pw, x0 + nw), min(ph, y0 + nh)
                    if xb <= xa or yb <= ya:
                        continue
                    al = min(max(float(tr.get("op", 100)), 0.0), 100.0) / 100.0
                    fi, fo = float(c.get("fi", 0) or 0), float(c.get("fo", 0) or 0)
                    if fi > 0:
                        al = min(al, (t - c["pos"]) / fi)
                    if fo > 0:
                        al = min(al, (c["pos"] + c["dur"] - t) / fo)
                    al = min(max(al, 0.0), 1.0)
                    part = img[ya - y0:yb - y0, xa - x0:xb - x0]
                    if al >= 0.999:
                        out[ya:yb, xa:xb] = part
                    else:
                        out[ya:yb, xa:xb] = (out[ya:yb, xa:xb] * (1 - al) + part * al).astype(np.uint8)
            if fx and P["play"] is None:  # effects show in the picture while paused or scrubbing (not while playing, to keep it smooth)
                for tr in reversed([t_ for t_ in P["p"]["tracks"] if t_["kind"] == "f" and not t_.get("hide")]):
                    for c in tr["clips"]:
                        if c["pos"] <= t < c["pos"] + c["dur"]:
                            res = fx_apply_frame(out.tobytes(), pw, ph, c["fx"], c["fxn"], c.get("amt"), c.get("amt2"), c.get("colour"), prog=(t - c["pos"]) / max(c["dur"], 0.1), zx=float(c.get("zx", 50)), zy=float(c.get("zy", 50)), text=c.get("text"))
                            if res is not None:
                                w2, h2 = pw // 2 * 2, ph // 2 * 2
                                out[:h2, :w2] = np.frombuffer(res, np.uint8).reshape(h2, w2, 3)
            return out

        def show_preview(*_):
            try:
                import cv2
                t = P["t"]
                key = (round(t, 3), json.dumps(P["p"]["tracks"], sort_keys=True)[:20000], canvas_var.get(), sum(len(px.frames) for px in P["px"].values()), P["sel"])
                if key == P["pvkey"]:
                    return
                P["pvkey"] = key
                mw, mh = max(200, stage.winfo_width() - 8), max(120, stage.winfo_height() - 8)
                arr = compose(t, mw, mh)
                sc_ = sel_clip()
                if sc_ is not None and sc_["media"] == "f" and sc_.get("fx") == "motion" and not (sc_["pos"] <= t < sc_["pos"] + sc_["dur"]):
                    ph_, pw_ = arr.shape[:2]  # the green ring: where this zoom goes to (visible while the red line is outside the zoom)
                    fx_, fy_ = int(pw_ * float(sc_.get("zx", 50)) / 100), int(ph_ * float(sc_.get("zy", 50)) / 100)
                    cv2.circle(arr, (fx_, fy_), max(10, ph_ // 12), (60, 220, 60), 3)
                    cv2.line(arr, (fx_ - 6, fy_), (fx_ + 6, fy_), (60, 220, 60), 2)
                    cv2.line(arr, (fx_, fy_ - 6), (fx_, fy_ + 6), (60, 220, 60), 2)
                P["pv"] = tk.PhotoImage(data=zp_ppm(cv2, arr, mw, mh))
                pic.configure(image=P["pv"])
            except (tk.TclError, ImportError, ValueError, KeyError) as e:
                write_log(f"timeline preview: {e!r}")

        def pic_click(e):
            c = sel_clip()
            if c is None or c["media"] != "f" or c.get("fx") not in ("motion", "text") or P["pv"] is None:
                return
            iw_, ih_ = P["pv"].width(), P["pv"].height()
            x_ = (e.x - (pic.winfo_width() - iw_) / 2) / float(max(iw_, 1))
            y_ = (e.y - (pic.winfo_height() - ih_) / 2) / float(max(ih_, 1))
            if not (0 <= x_ <= 1 and 0 <= y_ <= 1):
                return
            snapshot()
            c["zx"], c["zy"] = round(x_ * 100, 1), round(y_ * 100, 1)
            P["pvkey"] = None
            changed()
        pic.bind("<Button-1>", pic_click)

        # ---- drawing the timeline
        def rows():
            """[(track index, y top, height)]"""
            y, out = RULER_H, []
            for i, t in enumerate(P["p"]["tracks"]):
                h = ROW[t["kind"]]
                out.append((i, y, h))
                y += h + 4
            return out, y

        def thumb(src, st, h):
            key = (src, int(st * 2), h)
            if key not in P["thumbs"]:
                import cv2
                fr = src_frame(src, st)
                if fr is None:
                    return None
                f = h / float(fr.shape[0])
                P["thumbs"][key] = tk.PhotoImage(data=zp_ppm(cv2, fr, int(fr.shape[1] * f) + 1, h))
                if len(P["thumbs"]) > 400:
                    P["thumbs"].pop(next(iter(P["thumbs"])))
            return P["thumbs"][key]

        def redraw(*_):
            if not win.winfo_exists():
                return
            cv.delete("all")
            head.delete("all")
            rws, total_h = rows()
            end = max(dur_all(), 10.0) + 10.0
            cv.configure(scrollregion=(0, 0, x_of(end), total_h), height=min(total_h + 4, 330))
            head.configure(height=min(total_h + 4, 330), scrollregion=(0, 0, HEAD_W, total_h))
            x0v = cv.canvasx(0)
            x1v = x0v + max(300, cv.winfo_width())
            step = next((s_ for s_ in (0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600) if s_ * P["pps"] >= 70), 600)
            t = int(t_of(x0v) // step) * step
            while x_of(t) <= x1v:
                cv.create_line(x_of(t), RULER_H - 8, x_of(t), RULER_H, fill="#888")
                cv.create_text(x_of(t) + 3, RULER_H - 10, text=clock(t), anchor="sw", fill=MUT, font=f_small)
                t += step
            for m_ in P["p"].get("markers", []):
                mx = x_of(float(m_))
                cv.create_polygon(mx - 6, 2, mx + 6, 2, mx + 6, 11, mx, 17, mx - 6, 11, fill=GOLD, outline="")
            for i, ytop, h in rws:
                tr = P["p"]["tracks"][i]
                cv.create_rectangle(0, ytop, max(x_of(end), x1v + 50), ytop + h, fill=C_ROW, outline="")
                head.create_rectangle(0, ytop, HEAD_W, ytop + h, fill=C_ROW, outline="")
                if P["tsel"] == tr["name"]:
                    head.create_rectangle(0, ytop, 4, ytop + h, fill=GOLD, outline="")
                    head.create_rectangle(1, ytop, HEAD_W - 1, ytop + h, outline=GOLD, width=1)
                head.create_text(10, ytop + (h // 2 if tr["kind"] == "f" else 6), anchor="w" if tr["kind"] == "f" else "nw", text=tr["name"], fill=FGT, font=f_small)
                extra = []
                if abs(float(tr.get("vol", 100)) - 100) > 0.5:
                    extra.append("vol %d%%" % round(float(tr.get("vol", 100))))
                if abs(float(tr.get("op", 100)) - 100) > 0.5:
                    extra.append("opacity %d%%" % round(float(tr.get("op", 100))))
                for si, (key, lab, hi) in enumerate(((k_, l_, h_) for k_, l_, h_ in (("op", "Opa", 100), ("vol", "Vol", 200)) if (k_ == "vol" and tr["kind"] != "f") or (k_ == "op" and tr["kind"] == "v"))):
                    sy = ytop + 30 + si * 20
                    val = min(max(float(tr.get(key, 100)), 0.0), hi)
                    kx = SL0 + (SL1 - SL0) * val / hi
                    head.create_text(10, sy, anchor="w", text=lab, fill=MUT, font=f_small)
                    head.create_line(SL0, sy, SL1, sy, fill="#4a525e", width=3)
                    head.create_line(SL0, sy, kx, sy, fill=GOLD, width=3)
                    head.create_oval(kx - 6, sy - 6, kx + 6, sy + 6, fill=GOLD, outline="")
                    head.create_text(HEAD_W - 6, sy, anchor="e", text="%d" % round(val), fill=FGT, font=f_small)
                for bi, (key, off, on_t) in enumerate((("hide", "Hide", "Unhide"), ("mute", "Mute", "Unmute"))[:1 if tr["kind"] == "f" else 2]):
                    bx = HEAD_W - 76 if tr["kind"] == "f" else 8 + bi * 74
                    by = ytop + 8 if tr["kind"] == "f" else ytop + h - 26
                    on = bool(tr.get(key))
                    head.create_rectangle(bx, by, bx + 68, by + 22, fill="#b3402e" if on else "#3a3a3a", outline="", tags=f"tg{i}")
                    head.create_text(bx + 34, by + 11, text=on_t if on else off, fill=C_TXT, font=f_small, tags=f"tg{i}")
                if not tr["clips"] and sum(1 for t_ in P["p"]["tracks"] if t_["kind"] == tr["kind"]) > 1:
                    rx = 76 if tr["kind"] == "f" else HEAD_W - 26
                    head.create_rectangle(rx, ytop + 8, rx + 20, ytop + 26, fill="#3a3a3a", outline="", tags=f"rm{i}")
                    head.create_text(rx + 10, ytop + 17, text="x", fill=C_TXT, font=f_small, tags=f"rm{i}")
                for c in tr["clips"]:
                    xa, xb = x_of(c["pos"]), x_of(c["pos"] + c["dur"])
                    if xb < x0v - 5 or xa > x1v + 5:
                        continue
                    col = C_F if c["media"] == "f" else (C_A if c["media"] == "a" else (C_I if c["media"] == "i" else C_V))
                    selected = P["sel"] is not None and c["id"] in {x["id"] for x in tl_group(P["p"], P["sel"])}
                    cv.create_rectangle(xa, ytop + 1, xb, ytop + h - 1, fill=col, outline=C_SEL if selected else "#0d0d0d", width=3 if selected else 1, tags=f"c{c['id']}")
                    if c["media"] == "v":
                        th = h - 4
                        tw = max(30, int(th * 16 / 9))
                        xx = max(xa + 2, x0v - tw)
                        while xx < min(xb - 2, x1v):
                            im = thumb(c["src"], tl_srct(c, c["pos"] + (xx - xa) / P["pps"]), th)
                            if im is not None and xx + im.width() <= xb:
                                cv.create_image(xx, ytop + 2, image=im, anchor="nw", tags=f"c{c['id']}")
                            xx += tw
                    elif c["media"] == "a":
                        pk = P["peaks"].get(c["src"])
                        if pk is not None and len(pk) > 0:
                            mid_y = ytop + h / 2 + 6
                            xx = max(xa, x0v)
                            while xx < min(xb, x1v):
                                i0 = int(tl_srct(c, c["pos"] + (xx - xa) / P["pps"]) * 20)
                                if 0 <= i0 < len(pk):
                                    amp = min(1.0, float(pk[i0]) * float(c.get("vol", 100)) / 100.0) * (h / 2 - 10)
                                    cv.create_line(xx, mid_y - amp, xx, mid_y + amp, fill="#e5d4ff", tags=f"c{c['id']}")
                                xx += 2
                    label = (("\U0001F524 " + str(c.get("text") or "")) if c.get("fx") == "text" else ("\u2728 " + next((sh for n_, sh in fx_cards(c["fx"]) if n_ == c["fxn"]), c["fxn"]))) if c["media"] == "f" else Path(c["src"]).name
                    if c["media"] == "f":  # a slim strip: the name sits in the middle, large and clear
                        cv.create_text(xa + 8, ytop + h // 2, anchor="w", text=label, fill=C_TXT, font=f_bold, width=max(20, xb - xa - 16), tags=f"c{c['id']}")
                    else:
                        cv.create_rectangle(xa + 1, ytop + 1, min(xb - 1, xa + 8 + f_small.measure(label)), ytop + 17, fill="#000000", stipple="gray50", outline="", tags=f"c{c['id']}")
                        cv.create_text(xa + 4, ytop + 2, anchor="nw", text=label, fill=C_TXT, font=f_small, tags=f"c{c['id']}")
                    if selected:
                        for hx in (xa, xb):
                            cv.create_rectangle(hx - 3, ytop + 1, hx + 3, ytop + h - 1, fill=C_SEL, outline="", tags=f"c{c['id']}")
            xp = x_of(P["t"])
            cv.create_line(xp, 0, xp, total_h, fill="#ff5252", width=2, tags="ph")
            cv.create_polygon(xp - 6, 0, xp + 6, 0, xp, 10, fill="#ff5252", outline="", tags="ph")
            tcur.configure(text=f"{clock(P['t'])} / {clock(dur_all())}")

        def changed():
            for tr in P["p"]["tracks"]:
                for c in tr["clips"]:
                    if c["media"] == "f":
                        continue
                    try:
                        if not os.path.exists(c["src"]):
                            continue  # a file that has gone missing (moved, or its drive is off) must not stop the rest from showing
                        need_proxy(c)
                        if c["src"] not in P["pool"]:
                            P["pool"].append(c["src"])
                            mthumb_start(c["src"])
                    except Exception as e:  # noqa: BLE001
                        write_log(f"timeline: could not load {c['src']}: {e!r}")
            mdraw()
            P["pvkey"] = None
            redraw()
            show_preview()
            fill_props()
            fn_ = P.get("autosave_fn")
            if fn_:
                fn_()

        # ---- mouse on the timeline
        def clip_at(x, y):
            rws, _ = rows()
            for i, ytop, h in rws:
                if ytop <= y < ytop + h:
                    for c in P["p"]["tracks"][i]["clips"]:
                        if x_of(c["pos"]) - 3 <= x <= x_of(c["pos"] + c["dur"]) + 3:
                            return i, c
                    return i, None
            return None, None

        def set_time(t, redraw_now=True):
            P["t"] = min(max(0.0, t), max(dur_all(), 0.0))
            P["pvkey"] = None
            cv.delete("ph")
            xp = x_of(P["t"])
            _, th_ = rows()
            cv.create_line(xp, 0, xp, th_, fill="#ff5252", width=2, tags="ph")
            cv.create_polygon(xp - 6, 0, xp + 6, 0, xp, 10, fill="#ff5252", outline="", tags="ph")
            tcur.configure(text=f"{clock(P['t'])} / {clock(dur_all())}")
            show_preview()

        def c_press(e):
            cv.focus_set()
            x, y = cv.canvasx(e.x), cv.canvasy(e.y)
            if y < RULER_H:
                P["drag"] = {"mode": "scrub"}
                hit = [m_ for m_ in P["p"].get("markers", []) if abs(x_of(float(m_)) - x) <= 7]
                set_time(float(hit[0]) if hit else t_of(x))
                return
            ti, c = clip_at(x, y)
            if c is None:
                P["sel"] = None
                P["drag"] = {"mode": "scrub"}
                set_time(t_of(x))
                changed()
                return
            P["sel"] = c["id"]
            P["tsel"] = P["p"]["tracks"][ti]["name"]
            xa, xb = x_of(c["pos"]), x_of(c["pos"] + c["dur"])
            mode = "l" if abs(x - xa) <= 7 else ("r" if abs(x - xb) <= 7 else "m")
            P["drag"] = {"mode": mode, "id": c["id"], "x": x, "pos": c["pos"], "snap0": json.dumps(P["p"]), "moved": False, "ti": ti}
            redraw()
            fill_props()

        def c_drag(e):
            d = P["drag"]
            if not d:
                return
            x, y = cv.canvasx(e.x), cv.canvasy(e.y)
            if d["mode"] == "scrub":
                set_time(t_of(x))
                return
            p = P["p"]
            ti, c = tl_find(p, d["id"])
            if c is None:
                return
            grp = {g["id"] for g in tl_group(p, d["id"])}
            th = 8.0 / P["pps"]
            ph = P["t"] if P["snap"] else None
            if d["mode"] == "m":
                np_ = d["pos"] + (x - d["x"]) / P["pps"]
                if P["snap"]:
                    a, b = tl_snap(p, np_, grp, th, ph), tl_snap(p, np_ + c["dur"], grp, th, ph) - c["dur"]
                    np_ = a if abs(a - np_) <= abs(b - np_) else b
                dest = None
                rws, _ = rows()
                for i, ytop, h in rws:
                    if ytop <= y < ytop + h and p["tracks"][i]["kind"] == p["tracks"][ti]["kind"] and i != ti:
                        dest = i
                if tl_move(p, d["id"], max(0.0, np_), dest):
                    d["moved"] = True
            else:
                tt = t_of(x)
                if P["snap"]:
                    tt = tl_snap(p, tt, grp, th, ph)
                if tl_trim(p, d["id"], d["mode"], tt):
                    d["moved"] = True
            P["pvkey"] = None
            redraw()
            show_preview()

        def c_release(_e):
            d, P["drag"] = P["drag"], None
            if d and d.get("moved"):
                P["undo"].append(d["snap0"])
                del P["undo"][:-60]
                P["redo"].clear()
                changed()

        def c_motion(e):
            if P["drag"]:
                return
            x, y = cv.canvasx(e.x), cv.canvasy(e.y)
            ti, c = clip_at(x, y)
            cur = "arrow"
            if c is not None:
                cur = "sb_h_double_arrow" if (abs(x - x_of(c["pos"])) <= 7 or abs(x - x_of(c["pos"] + c["dur"])) <= 7) else "fleur"
            try:
                cv.configure(cursor=cur)
            except tk.TclError:
                pass

        def c_wheel(e):
            if e.state & 0x4:  # Ctrl + wheel = zoom
                zoom(1.25 if e.delta > 0 else 0.8)
            elif e.state & 0x1:  # Shift + wheel = sideways
                cv.xview_scroll(-3 if e.delta > 0 else 3, "units")
                redraw()
            else:  # plain wheel = up and down through the tracks
                yview("scroll", -1 if e.delta > 0 else 1, "units")
        cv.bind("<ButtonPress-1>", c_press)
        cv.bind("<Button-3>", lambda e: clip_menu(e))
        cv.bind("<B1-Motion>", c_drag)
        cv.bind("<ButtonRelease-1>", c_release)
        cv.bind("<Motion>", c_motion)
        cv.bind("<MouseWheel>", c_wheel)
        cv.bind("<Configure>", lambda e: redraw())

        def h_slide(e):
            hd = P.get("hdrag")
            if not hd:
                return
            tr = next((t_ for t_ in P["p"]["tracks"] if t_["name"] == hd["name"]), None)
            if tr is None:
                return
            hi = 200.0 if hd["key"] == "vol" else 100.0
            tr[hd["key"]] = round(min(max((e.x - SL0) / float(SL1 - SL0), 0.0), 1.0) * hi)
            P["pvkey"] = None
            fill_track()
            redraw()
            show_preview()

        def h_release(_e):
            P["hdrag"] = None

        def h_press(e):
            ey = head.canvasy(e.y)
            for i, ytop, h in rows()[0]:
                if ytop <= ey < ytop + h:
                    tr = P["p"]["tracks"][i]
                    rel = ey - ytop
                    for si, key in enumerate(("op", "vol") if tr["kind"] == "v" else (() if tr["kind"] == "f" else ("vol",))):
                        sy = 30 + si * 20
                        if abs(rel - sy) <= 9 and SL0 - 8 <= e.x <= SL1 + 8:
                            snapshot()
                            P["tsel"] = tr["name"]
                            P["hdrag"] = {"name": tr["name"], "key": key}
                            h_slide(e)
                            return
                    if tr["kind"] == "f" and 8 <= rel <= 30 and e.x >= HEAD_W - 76:
                        snapshot()
                        tr["hide"] = not tr.get("hide")
                        changed()
                    elif tr["kind"] == "f" and 8 <= rel <= 26 and 76 <= e.x <= 96 and not tr["clips"] and sum(1 for t_ in P["p"]["tracks"] if t_["kind"] == "f") > 1:
                        snapshot()
                        P["p"]["tracks"].pop(i)
                        changed()
                    elif tr["kind"] != "f" and h - 26 <= rel <= h - 4 and 8 <= e.x <= 150:
                        snapshot()
                        key = "hide" if e.x < 78 else "mute"
                        if tr["kind"] == "f" and key == "mute":
                            return
                        tr[key] = not tr.get(key)
                        changed()
                    elif rel <= 24 and e.x >= HEAD_W - 28 and not tr["clips"] and sum(1 for t_ in P["p"]["tracks"] if t_["kind"] == tr["kind"]) > 1:
                        snapshot()
                        P["p"]["tracks"].pop(i)
                        changed()
                    else:
                        P["tsel"] = tr["name"]
                        redraw()
                        fill_props()
                    return
        head.bind("<ButtonPress-1>", h_press)
        head.bind("<B1-Motion>", h_slide)
        head.bind("<ButtonRelease-1>", h_release)
        head.bind("<MouseWheel>", lambda e: yview("scroll", -1 if e.delta > 0 else 1, "units"))

        # ---- actions
        def zoom(f):
            c = P["t"]
            P["pps"] = min(400.0, max(2.0, P["pps"] * f))
            redraw()
            cv.xview_moveto(max(0.0, (x_of(c) - cv.winfo_width() / 2) / max(1.0, float(cv.cget("scrollregion").split()[2]))))
            redraw()

        def zoom_fit():
            P["pps"] = min(400.0, max(2.0, (max(300, cv.winfo_width()) - 30) / max(5.0, dur_all())))
            cv.xview_moveto(0)
            redraw()

        # ---- the media pool on the left (like CapCut): import files, then click + or drag them onto the timeline
        MROW = 74
        tabs = tk.Frame(media, bg=pl["bg"])
        tabs.pack(fill="x", pady=(0, 6))
        mpane = ttk.Frame(media)
        fpane = ttk.Frame(media)
        imp_row = ttk.Frame(mpane)
        imp_row.pack(fill="x")
        mlist = tk.Canvas(mpane, width=270, bg=C_BG, highlightthickness=0)
        mlist.pack(fill="both", expand=True, pady=(6, 0))
        ttk.Label(mpane, text="Double-click or drag a file onto a track.", style="Muted.TLabel", wraplength=270).pack(fill="x", pady=(4, 0))

        def pool_add(paths):
            for f in paths:
                if f not in P["pool"]:
                    P["pool"].append(f)
                    mthumb_start(f)
            mdraw()

        def mthumb_start(f):
            def work():
                try:
                    import cv2
                    import numpy as np
                    if Path(f).suffix.lower() in AUDIO_EXT:
                        return
                    r = tl_run([FFMPEG, "-hide_banner", "-nostdin", "-loglevel", "error", "-ss", "0.5", "-i", f, "-frames:v", "1", "-vf", "scale=128:-2", "-f", "image2pipe", "-vcodec", "mjpeg", "-"])
                    if not r.stdout:
                        r = tl_run([FFMPEG, "-hide_banner", "-nostdin", "-loglevel", "error", "-i", f, "-frames:v", "1", "-vf", "scale=128:-2", "-f", "image2pipe", "-vcodec", "mjpeg", "-"])
                    img = cv2.imdecode(np.frombuffer(r.stdout, np.uint8), cv2.IMREAD_COLOR)
                    if img is not None:
                        ppm = zp_ppm(cv2, img, 96, 56)
                        q.put(("call", lambda: (P["mth"].__setitem__(f, tk.PhotoImage(data=ppm)), mdraw())))
                except Exception as e:  # noqa: BLE001
                    write_log(f"timeline media thumbnail failed: {e!r}")
            threading.Thread(target=work, daemon=True).start()

        def mdraw(*_):
            if not win.winfo_exists():
                return
            mlist.delete("all")
            for i, f in enumerate(P["pool"]):
                y = i * MROW
                sel = P["msel"] == f
                mlist.create_rectangle(0, y + 2, 270, y + MROW - 2, fill=pl["side_sel"] if sel else C_ROW, outline="")
                if sel:
                    mlist.create_rectangle(0, y + 2, 4, y + MROW - 2, fill=GOLD, outline="")
                im = P["mth"].get(f)
                if im is not None:
                    mlist.create_image(6, y + 8, image=im, anchor="nw")
                else:
                    mlist.create_rectangle(6, y + 8, 102, y + 64, fill=C_A if Path(f).suffix.lower() in AUDIO_EXT else "#333333", outline="")
                    mlist.create_text(54, y + 36, text="audio" if Path(f).suffix.lower() in AUDIO_EXT else "...", fill=C_TXT, font=f_small)
                mlist.create_text(262, y + 14, text="\u2715", fill=MUT, font=f_small)
                nm = Path(f).name
                mlist.create_text(110, y + 10, anchor="nw", text=(nm if len(nm) < 34 else nm[:31] + "..."), fill=FGT, font=f_small, width=136)
                d = info(f).get("dur") or 0
                mlist.create_text(110, y + 54, anchor="nw", text=(clock(d) if d else "picture"), fill="#aaaaaa", font=f_small)
            mlist.configure(scrollregion=(0, 0, 270, max(len(P["pool"]) * MROW, 10)))

        def m_at(y):
            i = int(mlist.canvasy(y) // MROW)
            return P["pool"][i] if 0 <= i < len(P["pool"]) else None

        def add_to_timeline(f, pos=None, track=None):
            snapshot()
            try:
                tl_add(P["p"], f, info(f), pos=pos, track=track)
            except ValueError as e:
                P["undo"].pop()
                messagebox.showwarning(APP, str(e), parent=win)
                return
            changed()
            if len(P["undo"]) == 1:
                zoom_fit()

        def remove_from_pool(f):
            if not f or f not in P["pool"]:
                return
            used = [c for t_ in P["p"]["tracks"] for c in t_["clips"] if c["src"] == f]
            if used:
                if not messagebox.askyesno(APP, "This file is used on the timeline. Remove it from the timeline as well?", parent=win):
                    return
                snapshot()
                for c in used:
                    tl_delete(P["p"], c["id"])
                P["sel"] = None
            P["pool"].remove(f)
            P["mth"].pop(f, None)
            P["msel"] = None
            changed()

        def m_press(e):
            f = m_at(e.y)
            if f and e.x >= 246 and (mlist.canvasy(e.y) % MROW) < 30:
                remove_from_pool(f)
                return
            P["msel"] = f
            P["mdrag"] = f
            mdraw()

        def m_release(e):
            f, P["mdrag"] = P["mdrag"], None
            if not f:
                return
            try:
                px_, py_ = win.winfo_pointerxy()
                lx, ly = px_ - cv.winfo_rootx(), py_ - cv.winfo_rooty()
                over = 0 <= lx < cv.winfo_width() and -RULER_H <= ly < cv.winfo_height()
            except tk.TclError:
                over = False
            if over:
                x, y = cv.canvasx(lx), cv.canvasy(ly)
                kind = "a" if Path(f).suffix.lower() in AUDIO_EXT else "v"
                tgt = None
                for i, ytop, h in rows()[0]:
                    if ytop <= y < ytop + h and P["p"]["tracks"][i]["kind"] == kind:
                        tgt = P["p"]["tracks"][i]
                add_to_timeline(f, pos=t_of(x), track=tgt)

        def m_double(e):
            f = m_at(e.y)
            if f:
                add_to_timeline(f)
        mlist.bind("<ButtonPress-1>", m_press)
        mlist.bind("<ButtonRelease-1>", m_release)
        mlist.bind("<Double-Button-1>", m_double)
        mlist.bind("<Delete>", lambda e: remove_from_pool(P["msel"]))
        mlist.bind("<Enter>", lambda e: mlist.focus_set())
        mlist.bind("<MouseWheel>", lambda e: (mlist.yview_scroll(-2 if e.delta > 0 else 2, "units"), mdraw()))

        def import_files():
            fs = filedialog.askopenfilenames(parent=win, title="Import video, photo or audio files",
                                             filetypes=[("Media files", " ".join("*" + e for e in sorted(VIDEO_EXT | AUDIO_EXT | IMAGE_EXT))), ("All files", "*.*")])
            if fs:
                pool_add(list(fs))

        flat_btn(imp_row, "Import...", import_files, "gold", font=f_head, bgkey="bg").pack(side="left")
        flat_btn(imp_row, "Remove", lambda: remove_from_pool(P["msel"]), bgkey="bg").pack(side="left", padx=(8, 0))

        # ---- the Effects tab (like CapCut): cards for every colour and effect tool; double-click or drag one onto an Effects track
        FCATS = (("trans", "Transitions"), ("text", "Text"), ("motion", "Zoom"), ("looks", "Looks"), ("grade", "Colour"), ("stylise", "Stylise"), ("fixups", "Fix-ups"), ("plugins", "My looks"))
        fx_scan_plugins()
        FW, FH, FCW, FCH = 128, 72, 134, 104
        P.update(fcat="motion", fth={}, fsel=None, fdrag=None, fbusy=False, fsample=None, fkey=None, tab="m", fxafter=None)
        fcat_row = tk.Frame(fpane, bg=pl["bg"])
        fcat_row.pack(fill="x")
        fcv = tk.Canvas(fpane, width=270, bg=C_BG, highlightthickness=0)
        fcv.pack(fill="both", expand=True, pady=(6, 0))
        ttk.Label(fpane, text="Double-click a card to add it at the playhead, or drag it onto an Effects track. Drag its ends to stretch it.", style="Muted.TLabel", wraplength=270).pack(fill="x", pady=(4, 0))

        def fx_sample():
            import numpy as np
            import cv2
            first = next((c for t_ in P["p"]["tracks"] for c in t_["clips"] if c["media"] in ("v", "i")), None)
            key = (first["src"], round(P["t"], 1)) if first else None
            if P["fsample"] is not None and P["fkey"] == key:
                return P["fsample"]
            P["fth"].clear()
            P["fkey"] = key
            arr = None
            if first is not None:
                try:
                    arr = compose(P["t"], FW, FH, fx=False)
                except (ImportError, ValueError, KeyError, tk.TclError):
                    arr = None
            if arr is None or not arr.any():
                hsv = np.zeros((FH, FW, 3), np.uint8)
                hsv[..., 0] = np.linspace(0, 179, FW, dtype=np.uint8)[None, :]
                hsv[..., 1] = 210
                hsv[..., 2] = np.linspace(255, 80, FH, dtype=np.uint8)[:, None]
                arr = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)
                cv2.circle(arr, (FW // 2, FH // 2), 18, (235, 235, 235), -1)
                cv2.rectangle(arr, (8, 8), (40, 30), (30, 30, 30), -1)
            arr = np.ascontiguousarray(arr)
            P["fsample"] = (arr.shape[1], arr.shape[0], arr.tobytes())
            return P["fsample"]

        def fdraw(*_):
            if not win.winfo_exists():
                return
            fcv.delete("all")
            cards = fx_cards(P["fcat"])
            for i, (n, sh) in enumerate(cards):
                x, y = (i % 2) * FCW + 2, (i // 2) * FCH + 2
                sel = P["fsel"] == (P["fcat"], n)
                fcv.create_rectangle(x, y, x + FCW - 4, y + FCH - 4, fill=pl["side_sel"] if sel else C_ROW, outline=GOLD if sel else "", width=2)
                im = P["fth"].get((P["fcat"], n))
                if im:
                    fcv.create_image(x + 2, y + 2, image=im, anchor="nw")
                else:
                    fcv.create_rectangle(x + 2, y + 2, x + FW + 2, y + FH + 2, fill="#333333", outline="")
                    fcv.create_text(x + FW // 2 + 2, y + FH // 2 + 2, text="...", fill=C_TXT, font=f_small)
                fcv.create_text(x + 5, y + FH + 6, anchor="nw", text=(sh if len(sh) <= 20 else sh[:18] + ".."), fill=FGT, font=f_small)
            if not cards:
                fcv.create_text(135, 20, anchor="n", width=250, fill=MUT, font=f_small,
                                text="No plug-in looks yet. Click Open folder, drop .cube LUT files in it, then click My looks again.")
            fcv.configure(scrollregion=(0, 0, 270, max(((len(cards) + 1) // 2) * FCH, 10)))

        def fx_thumbs():
            tool = P["fcat"]
            todo = [n for n, _ in fx_cards(tool) if (tool, n) not in P["fth"]]
            if not todo or P["fbusy"]:
                return
            try:
                smp = fx_sample()
            except ImportError:
                return
            P["fbusy"] = True

            def work():
                for n in todo:
                    res = fx_apply_frame(smp[2], smp[0], smp[1], tool, n)

                    def put(n=n, res=res):
                        try:
                            import cv2
                            import numpy as np
                            w2, h2 = smp[0] // 2 * 2, smp[1] // 2 * 2
                            if res is None or (tool, n) in P["fth"]:
                                P["fth"].setdefault((tool, n), None)
                            else:
                                P["fth"][(tool, n)] = tk.PhotoImage(data=zp_ppm(cv2, np.frombuffer(res, np.uint8).reshape(h2, w2, 3), FW, FH))
                            if P["fcat"] == tool:
                                fdraw()
                        except (tk.TclError, ImportError, ValueError):
                            pass
                    q.put(("call", put))
                q.put(("call", lambda: P.update(fbusy=False)))
            threading.Thread(target=work, daemon=True).start()

        def open_plugin_folder():
            try:
                FX_PLUGIN_DIR.mkdir(parents=True, exist_ok=True)
                os.startfile(str(FX_PLUGIN_DIR))  # noqa: S606
            except (OSError, AttributeError):
                messagebox.showinfo(APP, f"Put your .cube files in:\n{FX_PLUGIN_DIR}", parent=win)

        def set_cat(cat):
            if cat == "plugins":
                fx_scan_plugins()
            P["fcat"] = cat
            for w_ in fcat_row.winfo_children():
                w_.destroy()
            for i, (cid, lab) in enumerate(FCATS):
                flat_btn(fcat_row, lab, lambda c_=cid: set_cat(c_), "gold" if cid == cat else "ghost", font=f_small, bgkey="bg").grid(row=i // 2, column=i % 2, padx=(0, 6), pady=(0, 4), sticky="w")
            flat_btn(fcat_row, "Open folder", open_plugin_folder, "ghost", font=f_small, bgkey="bg").grid(row=(len(FCATS) + 1) // 2, column=0, padx=(0, 6), pady=(0, 4), sticky="w")
            fcv.yview_moveto(0)
            fdraw()
            fx_thumbs()

        def show_tab(name):
            P["tab"] = name
            for w_ in tabs.winfo_children():
                w_.destroy()
            flat_btn(tabs, "Media", lambda: show_tab("m"), "gold" if name == "m" else "ghost", bgkey="bg").pack(side="left")
            flat_btn(tabs, "Effects", lambda: show_tab("f"), "gold" if name == "f" else "ghost", bgkey="bg").pack(side="left", padx=(6, 0))
            mpane.pack_forget()
            fpane.pack_forget()
            if name == "m":
                mpane.pack(fill="both", expand=True)
            else:
                fpane.pack(fill="both", expand=True)
                set_cat(P["fcat"])

        def f_at(x, y):
            col, row = int(x // FCW), int(fcv.canvasy(y) // FCH)
            cards = fx_cards(P["fcat"])
            i = row * 2 + col
            return cards[i][0] if 0 <= col < 2 and 0 <= i < len(cards) else None

        def add_fx(tool, name, pos=None, track=None):
            snapshot()
            c = tl_add_fx(P["p"], tool, name, P["t"] if pos is None else pos, track=track)
            if c is None:
                P["undo"].pop()
                return
            P["sel"] = c["id"]
            ti_, _ = tl_find(P["p"], c["id"])
            P["tsel"] = P["p"]["tracks"][ti_]["name"]
            changed()

        def f_press(e):
            n = f_at(e.x, e.y)
            P["fsel"] = (P["fcat"], n) if n else None
            P["fdrag"] = (P["fcat"], n) if n else None
            fdraw()

        def f_release(e):
            d, P["fdrag"] = P["fdrag"], None
            if not d:
                return
            try:
                px_, py_ = win.winfo_pointerxy()
                lx, ly = px_ - cv.winfo_rootx(), py_ - cv.winfo_rooty()
                over = 0 <= lx < cv.winfo_width() and -RULER_H <= ly < cv.winfo_height()
            except tk.TclError:
                over = False
            if over:
                x, y = cv.canvasx(lx), cv.canvasy(ly)
                tgt = None
                for i, ytop, h in rows()[0]:
                    if ytop <= y < ytop + h and P["p"]["tracks"][i]["kind"] == "f":
                        tgt = P["p"]["tracks"][i]
                add_fx(d[0], d[1], pos=t_of(x), track=tgt)

        def f_double(e):
            n = f_at(e.x, e.y)
            if n:
                add_fx(P["fcat"], n)
        fcv.bind("<ButtonPress-1>", f_press)
        fcv.bind("<ButtonRelease-1>", f_release)
        fcv.bind("<Double-Button-1>", f_double)
        fcv.bind("<Enter>", lambda e: fcv.focus_set())
        fcv.bind("<MouseWheel>", lambda e: (fcv.yview_scroll(-2 if e.delta > 0 else 2, "units"), fdraw()))

        def add_files():
            fs = filedialog.askopenfilenames(parent=win, title="Add video, photo or audio files",
                                             filetypes=[("Media files", " ".join("*" + e for e in sorted(VIDEO_EXT | AUDIO_EXT | IMAGE_EXT))), ("All files", "*.*")])
            if not fs:
                return
            pool_add(list(fs))
            snapshot()
            for f in fs:
                try:
                    tl_add(P["p"], f, info(f))
                except ValueError as e:
                    messagebox.showwarning(APP, str(e), parent=win)
            changed()
            if len(P["undo"]) == 1:
                zoom_fit()

        def add_track(kind):
            snapshot()
            tl_add_track(P["p"], kind)
            changed()

        def split(*_):
            snapshot()
            n = tl_split(P["p"], P["t"], P["sel"])
            if not n:
                P["undo"].pop()
                status.configure(text="Nothing to split here: move the red line over a clip first (or select one).")
                return
            changed()

        def cut_side(side):
            snapshot()
            n = tl_cut_side(P["p"], P["t"], side, P["sel"])
            if not n:
                P["undo"].pop()
                status.configure(text="Nothing to cut: move the red line over a clip first (or select one).")
                return
            changed()

        def mark(*_):
            snapshot()
            r = tl_mark(P["p"], P["t"])
            status.configure(text="Marker " + r + " at " + clock(P["t"]) + ". Markers are snap points; press M on the same spot to remove it.")
            changed()

        def delete(*_):
            if P["sel"] is None:
                return
            snapshot()
            tl_delete(P["p"], P["sel"])
            P["sel"] = None
            changed()

        def ripple_delete(*_):
            if P["sel"] is None:
                return
            snapshot()
            tl_ripple_delete(P["p"], P["sel"])
            P["sel"] = None
            changed()

        def save_part(kind):
            """Save the selected clip's audio on its own (name_Audio.m4a) or its picture without sound (name_Video.mp4)."""
            c = sel_clip()
            if c is None or c["media"] not in ("v", "a"):
                status.configure(text="Click a video or audio clip first.")
                return
            if not have_ff:
                messagebox.showerror(APP, "ffmpeg is not installed yet.", parent=win)
                return
            src = c["src"]
            if kind == "audio" and not info(src).get("has_a"):
                status.configure(text="That clip has no sound.")
                return
            if kind == "video" and c["media"] != "v":
                status.configure(text="That is an audio clip. Click the video clip for Video only.")
                return
            d = out_var.get().strip()
            if not (d and os.path.isdir(d)):
                d = os.path.dirname(src)
            stem = os.path.splitext(os.path.basename(src))[0]
            tag = "Audio" if kind == "audio" else "Video"
            status.configure(text=f"Saving {tag.lower()} only...")
            state["outdir"] = d
            seek = ["-ss", f"{c['in']:.3f}", "-t", f"{c['dur']:.3f}", "-i", src]
            head = [FFMPEG, "-y", "-hide_banner", "-nostdin", "-loglevel", "error"]

            def free(ext):
                out, n = os.path.join(d, f"{stem}_{tag}{ext}"), 1
                while os.path.exists(out):
                    n += 1
                    out = os.path.join(d, f"{stem}_{tag}_{n}{ext}")
                return out

            def run1(cmd, out):
                try:
                    proc = tl_track(subprocess.Popen(cmd + [out], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=NO_WINDOW))
                    err = (proc.communicate()[1] or b"").decode("utf-8", "replace")
                    ok = proc.returncode == 0 and os.path.exists(out)
                except OSError as e:
                    ok, err = False, str(e)
                if not ok:
                    write_log(f"timeline save {tag}: {err[-400:]}")
                return ok

            def work():
                saved = []
                if kind == "video":
                    out = free(".mp4")
                    if run1(head + seek + ["-map", "0:v:0", "-an"] + vcodec() + ["-pix_fmt", "yuv420p"], out):
                        saved.append(out)
                else:
                    codec = ""
                    try:
                        codec = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=codec_name", "-of", "csv=p=0", src],
                                               capture_output=True, text=True, creationflags=NO_WINDOW, timeout=30).stdout.strip().split(",")[0]
                    except (OSError, subprocess.SubprocessError):
                        pass
                    ext = {"aac": ".m4a", "mp3": ".mp3", "opus": ".opus", "vorbis": ".ogg", "flac": ".flac", "ac3": ".ac3", "eac3": ".eac3", "alac": ".m4a"}.get(codec) or (".wav" if codec.startswith("pcm") else ".mka")
                    out = free(ext)
                    if run1(head + seek + ["-vn", "-map", "0:a:0", "-c:a", "copy"], out):  # the original sound, untouched
                        saved.append(out)
                    out = free(".mp3")
                    if run1(head + seek + ["-vn", "-map", "0:a:0", "-c:a", "libmp3lame", "-b:a", "320k"], out):  # MP3 at its highest quality (320 kbps)
                        saved.append(out)
                names = " and ".join(os.path.basename(x) for x in saved)
                def done():
                    status.configure(text=(f"Saved: {names}" if saved else f"Could not save the {tag.lower()}. See the log."))
                    if saved:
                        play_ping("job")
                q.put(("call", done))
            threading.Thread(target=work, daemon=True).start()

        def clip_menu(e):
            x, y = cv.canvasx(e.x), cv.canvasy(e.y)
            i_, c = clip_at(x, y)
            if c is None:
                return
            P["sel"] = c["id"]
            P["tsel"] = P["p"]["tracks"][i_]["name"]
            redraw()
            fill_props()
            m = tk.Menu(win, tearoff=0)
            m.add_command(label="Split here", command=split)
            m.add_command(label="Delete", command=delete)
            m.add_command(label="Delete and close the gap", command=ripple_delete)
            if c["media"] in ("v", "a"):
                m.add_separator()
                m.add_command(label="Save audio only (original + MP3 320k)", command=lambda: save_part("audio"))
                if c["media"] == "v":
                    m.add_command(label="Save video only (no sound)", command=lambda: save_part("video"))
            try:
                m.tk_popup(e.x_root, e.y_root)
            finally:
                m.grab_release()

        def unlink():
            c = sel_clip()
            if c is not None and c.get("g"):
                snapshot()
                for x in tl_group(P["p"], c["id"]):
                    x["g"] = 0
                changed()

        def save_project():
            f = P["path"] or filedialog.asksaveasfilename(parent=win, defaultextension=".omtl", filetypes=[("Timeline project", "*.omtl")], title="Save the timeline project")
            if f:
                P["p"]["canvas"] = canvas_var.get()
                Path(f).write_text(json.dumps(P["p"], indent=1), encoding="utf-8")
                P["path"] = f
                status.configure(text=f"Saved {f}")

        def open_project():
            f = filedialog.askopenfilename(parent=win, filetypes=[("Timeline project", "*.omtl"), ("All files", "*.*")], title="Open a timeline project")
            if f:
                try:
                    P["p"] = tl_parse(Path(f).read_text(encoding="utf-8"))
                except (OSError, ValueError) as e:
                    messagebox.showwarning(APP, str(e), parent=win)
                    return
                P["path"], P["sel"], P["undo"], P["redo"] = f, None, [], []
                canvas_var.set(P["p"].get("canvas") or TL_CANVAS[0])
                changed()
                zoom_fit()

        # ---- playing
        def stop_play():
            if P["play"] is not None:
                try:
                    win.after_cancel(P["play"]["after"])
                except (tk.TclError, KeyError):
                    pass
                P["play"] = None
            play_btn.set_text("▶  Play")

        def play_tick():
            pl_ = P["play"]
            if pl_ is None or not win.winfo_exists():
                return
            now = time.monotonic()
            t = P["t"] + (now - pl_["last"])
            pl_["last"] = now
            if t >= dur_all():
                set_time(dur_all())
                stop_play()
                return
            set_time(t)
            xv = cv.canvasx(0)
            if x_of(t) > xv + cv.winfo_width() - 40:
                cv.xview_moveto(x_of(t) / max(1.0, float(cv.cget("scrollregion").split()[2])))
                redraw()
            pl_["after"] = win.after(40, play_tick)

        def toggle_play(*_):
            if P["play"] is not None:
                stop_play()
                return
            if dur_all() <= 0:
                return
            if P["t"] >= dur_all() - 0.05:
                set_time(0.0)
            P["play"] = {"last": time.monotonic(), "after": None}
            play_btn.set_text("⏸  Pause")
            P["play"]["after"] = win.after(1, play_tick)

        def play_sound(full=False):
            """Render 10 s from the red line at a small size, with sound, and play it. Only that 10 s is processed, and a wait window shows it is working."""
            if P.get("snd_busy"):
                return
            try:
                p = copy.deepcopy(P["p"])
                p["canvas"] = canvas_var.get()
                W, H = tl_canvas(p, first_video_info())
                if not full:
                    t0 = min(P["t"], max(0.0, tl_end(p) - 1.0))
                    p = tl_window(p, t0, 10.0)
                infos = {c["src"]: info(c["src"]) for t_ in p["tracks"] for c in t_["clips"] if c["media"] != "f"}
                args, fg, total, has_a = tl_graph(p, infos, (W, H))
            except ValueError:
                messagebox.showinfo(APP, "There is no picture at the red line to play. Move the red line over a clip first.", parent=win)
                return
            sw = 640
            sh = max(2, int(H * sw / W) // 2 * 2)
            out = os.path.join(tempfile.gettempdir(), "om_timeline_full.mp4" if full else "om_timeline_sample.mp4")
            P["snd_busy"] = True
            stat = {"t0": time.monotonic(), "proc": None, "cancel": False, "frac": 0.0}
            P["snd_stat"] = stat
            wait = tk.Toplevel(win)
            wait.title("Please wait")
            wait.transient(win)
            wait.resizable(False, False)
            wait.configure(bg=pl["bg"])
            tk.Frame(wait, bg=GOLD, height=3).pack(fill="x")
            ttk.Label(wait, text=("Rendering the whole timeline for playback..." if full else "Getting the sound and picture ready..."), font=f_bold).pack(padx=24, pady=(16, 4))
            wl = ttk.Label(wait, text="Please wait, this takes a few seconds (0 s)", style="Muted.TLabel")
            wl.pack(padx=24)
            wb = ttk.Progressbar(wait, orient="horizontal", length=320, mode="determinate", maximum=1000)
            wb.pack(padx=24, pady=12)
            flat_btn(wait, "Cancel", lambda: (stat.update(cancel=True), stat["proc"] and stat["proc"].kill()), bgkey="bg").pack(pady=(0, 14))
            try:
                wait.update_idletasks()
                wait.geometry("+%d+%d" % (win.winfo_rootx() + win.winfo_width() // 2 - 190, win.winfo_rooty() + win.winfo_height() // 3))
            except tk.TclError:
                pass

            def tick():
                if not P.get("snd_busy"):
                    return
                try:
                    wl.configure(text="Rendering %d%%   (%d s)   - the picture is small, the sound is full" % (round(stat["frac"] * 100), int(time.monotonic() - stat["t0"])))
                    wb["value"] = stat["frac"] * 1000
                    wait.after(400, tick)
                except tk.TclError:
                    pass
            tick()
            status.configure(text="Making a 10 second sample with sound...")

            def work():
                cmd = [FFMPEG, "-hide_banner", "-nostdin", "-y", "-loglevel", "error", "-nostats", "-progress", "pipe:1"] + args + ["-filter_complex", fg, "-map", "[v]"] + (["-map", "[a]"] if has_a else []) + \
                      ["-t", f"{total:.3f}", "-s", f"{sw}x{sh}", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28", "-pix_fmt", "yuv420p"] + \
                      (["-c:a", "aac", "-b:a", "128k"] if has_a else []) + [out]
                ok = False
                try:
                    stat["proc"] = tl_track(subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace", creationflags=NO_WINDOW))
                    lines_ = []
                    for ln in stat["proc"].stdout:
                        ln = ln.strip()
                        if ln.startswith("out_time_us=") or ln.startswith("out_time_ms="):
                            try:
                                stat["frac"] = min(0.99, max(0.0, int(ln.split("=")[1]) / 1e6 / max(total, 0.1)))
                            except ValueError:
                                pass
                        elif "=" not in ln:
                            lines_.append(ln)
                    stat["proc"].wait()
                    err = "\n".join(lines_[-30:])
                    ok = stat["proc"].returncode == 0 and os.path.exists(out)
                    if not ok and not stat["cancel"]:
                        write_log("timeline sample failed: " + (err or "")[-1500:])
                except (subprocess.SubprocessError, OSError) as e:
                    write_log(f"timeline sample failed: {e!r}")
                    try:
                        stat["proc"].kill()
                    except Exception:  # noqa: BLE001
                        pass

                def done():
                    P["snd_busy"] = False
                    try:
                        wb.stop()
                        wait.destroy()
                    except tk.TclError:
                        pass
                    if stat["cancel"]:
                        status.configure(text="Cancelled.")
                        return
                    if not ok:
                        status.configure(text="Could not make the sample (see the log for details).")
                        return
                    status.configure(text="Playing the sample.")
                    fp = find_tool("ffplay")
                    try:
                        if fp:
                            P["ffp"] = tl_track(subprocess.Popen([fp, "-autoexit", "-loglevel", "error", out], creationflags=NO_WINDOW))
                        else:
                            os.startfile(out)  # noqa: S606
                    except (OSError, AttributeError) as e:
                        status.configure(text=f"Could not play the sample: {e}")
                q.put(("call", done))
            threading.Thread(target=work, daemon=True).start()

        def stop_all():
            """Stop the silent play, cancel a sample that is being made, and close the sample player."""
            stop_play()
            st_ = P.get("snd_stat")
            if P.get("snd_busy") and st_:
                st_["cancel"] = True
                try:
                    if st_["proc"] is not None:
                        st_["proc"].kill()
                except OSError:
                    pass
            fp_ = P.get("ffp")
            if fp_ is not None and fp_.poll() is None:
                try:
                    fp_.terminate()
                except OSError:
                    pass
            status.configure(text="Stopped.")

        def export():
            p = P["p"]
            if state.get("running"):
                messagebox.showinfo(APP, "Another job is running. Wait for it to finish (or add this to the queue from the main window).", parent=win)
                return
            first = next((c for t_ in p["tracks"] for c in t_["clips"] if c["media"] in ("v", "i")), None)
            if first is None:
                messagebox.showwarning(APP, "Add at least one video or picture clip first.", parent=win)
                return
            if not have_ff:
                messagebox.showerror(APP, "ffmpeg is not installed yet. Restart the app and choose Install ffmpeg when asked.", parent=win)
                return
            p["canvas"] = canvas_var.get()
            outdir = out_var.get().strip() or None
            P["xmine"] = True
            start(spec, ([first["src"]], {"project": json.dumps(p), "canvas": canvas_var.get()}, outdir))
            status.configure(text="Exporting... you can keep editing; Stop export cancels it.")

        # ---- the toolbar
        canvas_var = tk.StringVar(value=TL_CANVAS[0])
        flat_btn(top, "Add clips...", add_files, bgkey="bg").pack(side="left")
        flat_btn(top, "+ Video track", lambda: add_track("v"), bgkey="bg").pack(side="left", padx=(6, 0))
        flat_btn(top, "+ Audio track", lambda: add_track("a"), bgkey="bg").pack(side="left", padx=(6, 0))
        flat_btn(top, "+ Effects track", lambda: add_track("f"), bgkey="bg").pack(side="left", padx=(6, 12))
        flat_btn(top2, "Split (S)", split, bgkey="bg").pack(side="left")
        flat_btn(top2, "Cut left (Q)", lambda: cut_side("l"), bgkey="bg").pack(side="left", padx=(6, 0))
        flat_btn(top2, "Cut right (W)", lambda: cut_side("r"), bgkey="bg").pack(side="left", padx=(6, 0))
        flat_btn(top2, "Delete", delete, bgkey="bg").pack(side="left", padx=(6, 0))
        flat_btn(top2, "Delete + close gap", ripple_delete, bgkey="bg").pack(side="left", padx=(6, 0))
        flat_btn(top2, "Save audio", lambda: save_part("audio"), bgkey="bg").pack(side="left", padx=(6, 0))
        flat_btn(top2, "Save video only", lambda: save_part("video"), bgkey="bg").pack(side="left", padx=(6, 0))
        flat_btn(top2, "Mark (M)", mark, bgkey="bg").pack(side="left", padx=(6, 0))
        flat_btn(top2, "Undo", undo, bgkey="bg").pack(side="left", padx=(14, 0))
        flat_btn(top2, "Redo", redo, bgkey="bg").pack(side="left", padx=(6, 12))
        snap_v = tk.BooleanVar(value=True)
        ttk.Checkbutton(top2, text="Snap", variable=snap_v, command=lambda: P.update(snap=snap_v.get())).pack(side="left", padx=(0, 12))
        ttk.Label(top, text="Picture:", style="Muted.TLabel").pack(side="left")
        cb_ = ttk.Combobox(top, textvariable=canvas_var, values=TL_CANVAS, state="readonly", width=44)
        cb_.pack(side="left", padx=(4, 0))
        cb_.bind("<<ComboboxSelected>>", lambda e: (P.update(pvkey=None), show_preview()))
        flat_btn(top, "Export", export, "gold", bgkey="bg").pack(side="right")
        flat_btn(top, "Open...", open_project, bgkey="bg").pack(side="right", padx=(0, 6))
        flat_btn(top, "Save...", save_project, bgkey="bg").pack(side="right", padx=(0, 6))
        play_btn = flat_btn(tbar, "\u25B6  Play", toggle_play, bgkey="bg")
        play_btn.pack(side="left")
        flat_btn(tbar, "Play with sound (10 s)", play_sound, bgkey="bg").pack(side="left", padx=(6, 0))
        flat_btn(tbar, "Play full", lambda: play_sound(True), bgkey="bg").pack(side="left", padx=(6, 0))
        flat_btn(tbar, "Stop", stop_all, bgkey="bg").pack(side="left", padx=(6, 12))
        win.bind("<Escape>", lambda e: stop_all())
        tcur = ttk.Label(tbar, text="0:00.0 / 0:00.0", style="Muted.TLabel", width=18)
        tcur.pack(side="left")
        flat_btn(tbar, "Zoom +", lambda: zoom(1.4), bgkey="bg").pack(side="right")
        flat_btn(tbar, "Zoom -", lambda: zoom(1 / 1.4), bgkey="bg").pack(side="right", padx=(0, 6))
        flat_btn(tbar, "Fit", zoom_fit, bgkey="bg").pack(side="right", padx=(0, 6))

        # ---- the properties of the selected clip
        pv = {k: tk.StringVar() for k in ("pos", "dur", "spd", "vol", "fi", "fo", "x", "y", "sc")}
        rev_var = tk.BooleanVar(value=False)
        own_sound = tk.BooleanVar(value=True)
        pf = {}
        r_ = 0
        pname = ttk.Label(props, text="Nothing selected", wraplength=225, justify="left")
        pname.grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))
        for key, lab in (("pos", "Starts at (s)"), ("dur", "Length (s)"), ("spd", "Speed (1 = normal)"), ("vol", "Volume (%)"), ("fi", "Fade in (s)"), ("fo", "Fade out (s)"),
                         ("x", "Across (%)"), ("y", "Down (%)"), ("sc", "Size (%)")):
            r_ += 1
            pf[key] = (ttk.Label(props, text=lab), ttk.Entry(props, textvariable=pv[key], width=9))
            pf[key][0].grid(row=r_, column=0, sticky="w", pady=2)
            pf[key][1].grid(row=r_, column=1, sticky="e", pady=2)
        r_ += 1
        own_cb = ttk.Checkbutton(props, text="Use this video's own sound", variable=own_sound)
        own_cb.grid(row=r_, column=0, columnspan=2, sticky="w", pady=(6, 0))
        r_ += 1
        rev_cb = ttk.Checkbutton(props, text="Play backwards", variable=rev_var)
        rev_cb.grid(row=r_, column=0, columnspan=2, sticky="w", pady=(4, 0))
        r_ += 1
        unl_btn = ttk.Button(props, text="Unlink picture and sound", command=unlink)
        unl_btn.grid(row=r_, column=0, columnspan=2, sticky="w", pady=(6, 0))
        r_ += 1
        hint_lab = ttk.Label(props, text="Press Enter after typing a number.", style="Muted.TLabel", wraplength=225)
        hint_lab.grid(row=r_, column=0, columnspan=2, sticky="w", pady=(8, 0))

        fxbox = ttk.Frame(props)
        fxbox.grid(row=60, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        fxs, fxl = {}, {}
        colour_var = tk.StringVar(value="Red")

        def fx_slide(key, val):
            c = sel_clip()
            if P["busy"] or c is None or c["media"] != "f":
                return
            c[key] = round(float(val), 1)
            fxl[key].configure(text="%d" % round(float(val)))
            P["pvkey"] = None
            if P["fxafter"]:
                win.after_cancel(P["fxafter"])
            P["fxafter"] = win.after(200, show_preview)

        def fx_colour(*_):
            c = sel_clip()
            if P["busy"] or c is None or c["media"] != "f":
                return
            snapshot()
            c["colour"] = colour_var.get()
            changed()
        ttk.Label(fxbox, text="Effect settings", style="Muted.TLabel").grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 4))
        for ri, (key, lab) in enumerate((("amt", "Strength"), ("amt2", "Extra"), ("zx", "Zoom to: across"), ("zy", "Zoom to: down"))):
            fxl[key] = ttk.Label(fxbox, text="50", width=4)
            fxs[key] = (ttk.Label(fxbox, text=lab), ttk.Scale(fxbox, from_=0, to=100, orient="horizontal", length=120, command=lambda v, k=key: fx_slide(k, v)))
            fxs[key][0].grid(row=ri + 1 if ri < 2 else ri + 2, column=0, sticky="w", pady=2)
            fxs[key][1].grid(row=ri + 1 if ri < 2 else ri + 2, column=1, sticky="ew", padx=4)
            fxl[key].grid(row=ri + 1 if ri < 2 else ri + 2, column=2, sticky="e")
            fxs[key][1].bind("<ButtonPress-1>", lambda e: snapshot())
            fxs[key][1].bind("<ButtonRelease-1>", lambda e: changed())
        zoom_hint = ttk.Label(fxbox, text="Click the picture to choose where it zooms to (the green ring).", style="Muted.TLabel", wraplength=225)
        zoom_hint.grid(row=6, column=0, columnspan=3, sticky="w", pady=(2, 0))
        txt_lab = ttk.Label(fxbox, text="Text")
        txt_ent = ttk.Entry(fxbox, width=22)
        txt_lab.grid(row=7, column=0, sticky="w", pady=(6, 2))
        txt_ent.grid(row=7, column=1, columnspan=2, sticky="ew", padx=4, pady=(6, 2))

        def txt_changed(*_):
            # read the box after each key (no variable trace), so nothing can overwrite the words while you type
            try:
                c = sel_clip()
                if P["busy"] or c is None or c.get("fx") != "text":
                    return
                now = txt_ent.get()
                if now == c.get("text"):
                    return
                if not P.get("txt_snap"):
                    snapshot()
                    P["txt_snap"] = True
                c["text"] = now
                P["pvkey"] = None
                if P["fxafter"]:
                    win.after_cancel(P["fxafter"])
                P["fxafter"] = win.after(600, show_preview)
            except Exception as e:  # noqa: BLE001
                write_log(f"timeline text box: {e!r}")
        txt_ent.bind("<KeyRelease>", txt_changed, add="+")
        txt_ent.bind("<<Paste>>", lambda e: win.after(50, txt_changed), add="+")
        txt_ent.bind("<<Cut>>", lambda e: win.after(50, txt_changed), add="+")
        txt_ent.bind("<FocusOut>", lambda e: (P.update(txt_snap=False), changed()))
        txt_ent.bind("<Return>", lambda e: (P.update(txt_snap=False), changed()))
        fx_col_lab = ttk.Label(fxbox, text="Colour")
        fx_col = ttk.Combobox(fxbox, textvariable=colour_var, values=list(FX_COLOURS), state="readonly", width=9)
        fx_col_lab.grid(row=3, column=0, sticky="w", pady=2)
        fx_col.grid(row=3, column=1, columnspan=2, sticky="w", padx=4)
        fx_col.bind("<<ComboboxSelected>>", fx_colour)
        fxbox.grid_remove()

        tv_ = {k: tk.StringVar() for k in ("vol", "op")}
        tname = ttk.Label(tbar, text="Track: click a track name", width=20)
        tname.pack(side="left", padx=(14, 6))
        tpf, tsl = {}, {}
        slid = {"snap": False}

        def slide(key, v):
            t_ = sel_track()
            if t_ is None or P["busy"]:
                return
            if not slid["snap"]:
                snapshot()
                slid["snap"] = True
            t_[key] = round(float(v))
            P["busy"] = True
            try:
                tv_[key].set(str(int(round(float(v)))))
            finally:
                P["busy"] = False
            P["pvkey"] = None
            redraw()
            show_preview()
        for key, lab, hi in (("op", "Opacity %", 100), ("vol", "Volume %", 200)):
            la_ = ttk.Label(tbar, text=lab)
            en_ = ttk.Entry(tbar, textvariable=tv_[key], width=5)
            sc_ = ttk.Scale(tbar, from_=0, to=hi, length=110, orient="horizontal", command=lambda v, k=key: slide(k, v))
            sc_.bind("<ButtonRelease-1>", lambda e: slid.update(snap=False))
            la_.pack(side="left", padx=(8, 3))
            sc_.pack(side="left")
            en_.pack(side="left", padx=(4, 0))
            tpf[key] = (la_, en_)
            tsl[key] = sc_

        def sel_track():
            return next((t_ for t_ in P["p"]["tracks"] if t_["name"] == P["tsel"]), None)

        def fill_track():
            t_ = sel_track()
            P["busy"] = True
            try:
                if t_ is None:
                    tname.configure(text="Track: click a track name")
                    for key, (a_, b_) in tpf.items():
                        tv_[key].set("")
                        b_.state(["disabled"])
                        tsl[key].state(["disabled"])
                    return
                tname.configure(text="Track: " + t_["name"])
                for key, (a_, b_) in tpf.items():
                    usable = key == "vol" or t_["kind"] == "v"
                    b_.state(["!disabled"] if usable else ["disabled"])
                    tsl[key].state(["!disabled"] if usable else ["disabled"])
                    tsl[key].set(float(t_.get(key, 100)))
                    tv_[key].set(("%.1f" % float(t_.get(key, 100))).rstrip("0").rstrip(".") if (key == "vol" or t_["kind"] == "v") else "")
            finally:
                P["busy"] = False

        def apply_track(*_):
            t_ = sel_track()
            if t_ is None or P["busy"]:
                return
            new = {}
            for key in ("vol", "op"):
                try:
                    v_ = float(tv_[key].get())
                except ValueError:
                    continue
                if key == "op" and t_["kind"] != "v":
                    continue
                new[key] = min(max(v_, 0.0), 200.0 if key == "vol" else 100.0)
            if all(abs(float(t_.get(k_, 100)) - v_) < 1e-6 for k_, v_ in new.items()):
                return
            snapshot()
            t_.update(new)
            changed()
        for key in tpf:
            tpf[key][1].bind("<Return>", apply_track)
            tpf[key][1].bind("<FocusOut>", apply_track)

        def fill_props():
            fill_track()
            c = sel_clip()
            P["busy"] = True
            try:
                isf = c is not None and c["media"] == "f"  # an effect clip only needs Starts at / Length and its own settings, so the rest is hidden to keep the settings in view
                for k, (a_, b_) in pf.items():
                    for w_ in (a_, b_):
                        (w_.grid_remove if (isf and k not in ("pos", "dur")) else w_.grid)()
                for w_ in (own_cb, rev_cb, unl_btn, hint_lab):
                    (w_.grid_remove if isf else w_.grid)()
                if not isf:
                    fxbox.grid_remove()
                if c is None:
                    pname.configure(text="Nothing selected")
                    for k, (a_, b_) in pf.items():
                        pv[k].set("")
                        b_.state(["disabled"])
                    rev_cb.state(["disabled"])
                    own_cb.state(["disabled"])
                    unl_btn.state(["disabled"])
                    return
                if c["media"] == "f":
                    pname.configure(text=("Transition: " if c.get("fx") == "trans" else "Effect: ") + c["fxn"])
                    (fxbox.grid_remove if c.get("fx") == "trans" else fxbox.grid)()
                    istx = c.get("fx") == "text"
                    uses2 = "2nd" in c["fxn"] or istx
                    for key, lab_ in (("amt", "Size" if istx else "Strength"), ("amt2", "Fade in / out" if istx else "Extra"),
                                      ("zx", "Across" if istx else "Zoom to: across"), ("zy", "Down" if istx else "Zoom to: down")):
                        fxs[key][0].configure(text=lab_)
                    for w_ in (txt_lab, txt_ent):
                        (w_.grid if istx else w_.grid_remove)()
                    if istx and txt_ent.get() != c.get("text", "") and (win.focus_get() is not txt_ent or P.get("txt_id") != c["id"]):  # never rewrite the box while you are typing in it
                        txt_ent.delete(0, "end")
                        txt_ent.insert(0, c.get("text", ""))
                    if istx:
                        P["txt_id"] = c["id"]
                    fx_col["values"] = list(TEXT_COLOURS) if istx else list(FX_COLOURS)
                    for key, val in (("amt", c.get("amt", 50)), ("amt2", c.get("amt2", 50)), ("zx", c.get("zx", 50)), ("zy", c.get("zy", 50))):
                        fxs[key][1].set(float(val))
                        fxl[key].configure(text="%d" % round(float(val)))
                    for w_ in fxs["amt2"] + (fxl["amt2"],):
                        (w_.grid if uses2 else w_.grid_remove)()
                    for w_ in fxs["zx"] + fxs["zy"] + (fxl["zx"], fxl["zy"], zoom_hint):
                        (w_.grid if c.get("fx") in ("motion", "text") else w_.grid_remove)()
                    zoom_hint.configure(text=("Click the picture to place the text." if istx else "Click the picture to choose where it zooms to (the green ring)."))
                    uses_c = c["fxn"].startswith("Keep one colour") or istx
                    colour_var.set(c.get("colour") or ("White" if istx else "Red"))
                    for w_ in (fx_col_lab, fx_col):
                        (w_.grid if uses_c else w_.grid_remove)()
                    for k, (a_, b_) in pf.items():
                        b_.state(["!disabled"] if k in ("pos", "dur") else ["disabled"])
                        v = c.get(k, 0) if k in ("pos", "dur") else ""
                        pv[k].set(("%.2f" % float(v)).rstrip("0").rstrip(".") if v != "" else "")
                    own_cb.state(["disabled"])
                    unl_btn.state(["disabled"])
                    return
                pname.configure(text=Path(c["src"]).name)
                for k, (a_, b_) in pf.items():
                    b_.state(["!disabled"] if (k not in ("x", "y", "sc") or c["media"] in ("v", "i")) and (k != "vol" or c["media"] != "i") and (k != "spd" or c["media"] in ("v", "a")) else ["disabled"])
                    v = c.get(k, 1.0 if k == "spd" else 0) if k not in ("pos", "dur") else c[k]
                    pv[k].set(("%.2f" % float(v)).rstrip("0").rstrip(".") if v != "" else "")
                own_sound.set(not c.get("vm"))
                rev_var.set(bool(c.get("rev")))
                rev_cb.state(["!disabled"] if c["media"] in ("v", "a") else ["disabled"])
                own_cb.state(["!disabled"] if c["media"] == "v" else ["disabled"])
                unl_btn.state(["!disabled"] if c.get("g") else ["disabled"])
            finally:
                P["busy"] = False

        def apply_props(*_):
            c = sel_clip()
            if c is None or P["busy"]:
                return
            try:
                vals = {k: float(pv[k].get()) for k in pv if pv[k].get().strip() != ""}
            except ValueError:
                fill_props()
                return
            snapshot()
            ids = {x["id"] for x in tl_group(P["p"], c["id"])}
            if "pos" in vals and abs(vals["pos"] - c["pos"]) > 1e-6:
                tl_move(P["p"], c["id"], max(0.0, vals["pos"]))
            if "dur" in vals and abs(vals["dur"] - c["dur"]) > 1e-6:
                tl_trim(P["p"], c["id"], "r", c["pos"] + max(0.1, vals["dur"]))
            if "spd" in vals and c["media"] in ("v", "a") and abs(vals["spd"] - float(c.get("spd", 1.0) or 1.0)) > 1e-6:
                if not tl_set_speed(P["p"], c["id"], vals["spd"]):
                    status.configure(text="Not enough room after this clip for the slower speed. Move the next clip first.")
            if c["media"] in ("v", "a") and bool(c.get("rev")) != rev_var.get():
                tl_set_reverse(P["p"], c["id"], rev_var.get())
                if rev_var.get() and c["dur"] * float(c.get("spd", 1.0) or 1.0) > 30:
                    status.configure(text="Playing backwards holds the whole clip in memory while exporting. Long clips need a lot of RAM: try splitting it first.")
            for k in ("vol", "fi", "fo", "x", "y", "sc"):
                if k in vals:
                    c[k] = min(max(vals[k], 0.0), 200.0) if k == "vol" else (max(vals[k], 0.0) if k in ("fi", "fo") else vals[k])
            if c["media"] == "v":
                c["vm"] = not own_sound.get()
                if c.get("g") and own_sound.get():  # sound comes from the video itself, so mute its linked audio clip instead of doubling
                    pass
            changed()
        for k in pv:
            pf[k][1].bind("<Return>", apply_props)
            pf[k][1].bind("<FocusOut>", apply_props)
        own_cb.configure(command=apply_props)
        rev_cb.configure(command=apply_props)

        # ---- autosave and crash recovery: the project is written to the app's data folder a few seconds after every change; a clean close with
        # everything saved (or an empty timeline) removes it, so what is left behind is work that was lost to a crash or never saved
        AUTOSAVE = DATA_DIR / "Timeline autosave.omtl"

        def project_text():
            P["p"]["canvas"] = canvas_var.get()
            return json.dumps(P["p"], indent=1)

        def meaningful():  # the user has changed something (just opening a file does not count)
            return len(P["undo"]) > P.get("undo_base", 0) or bool(P.get("recovered"))

        def autosave_now():
            P["as_after"] = None
            try:
                if any(t_["clips"] for t_ in P["p"]["tracks"]) and meaningful():
                    DATA_DIR.mkdir(parents=True, exist_ok=True)
                    AUTOSAVE.write_text(project_text(), encoding="utf-8")
            except (OSError, tk.TclError, ValueError) as e:
                write_log(f"timeline autosave: {e!r}")

        def autosave_soon():
            try:
                if P.get("as_after"):
                    win.after_cancel(P["as_after"])
                P["as_after"] = win.after(3000, autosave_now)
            except tk.TclError:
                pass
        P["autosave_fn"] = autosave_soon

        def recover_check():
            """Offer the unsaved timeline from last time. Returns True if it was brought back."""
            try:
                if not AUTOSAVE.exists() or any(t_["clips"] for t_ in P["p"]["tracks"]):
                    return False
                when = time.strftime("%d %b %H:%M", time.localtime(AUTOSAVE.stat().st_mtime))
                saved_text = AUTOSAVE.read_text(encoding="utf-8")  # read it first: nothing may touch the file while the question is open
                if not messagebox.askyesno(APP, f"A timeline from {when} was not saved (the app may have closed unexpectedly).\n\nBring it back?", parent=win):
                    AUTOSAVE.unlink()
                    return False
                p_ = tl_parse(saved_text)
                gone = sorted({Path(c["src"]).name for t_ in p_["tracks"] for c in t_["clips"] if c["media"] != "f" and not Path(c["src"]).exists()})
                P["p"], P["sel"], P["undo"], P["redo"] = p_, None, [], []
                P["recovered"] = True
                write_log(f"timeline recover: {sum(len(t_['clips']) for t_ in p_['tracks'])} clips from {AUTOSAVE}")
                canvas_var.set(p_.get("canvas") or TL_CANVAS[0])
                changed()
                zoom_fit()
                if gone:
                    messagebox.showwarning(APP, "These files could not be found any more, so their clips will show nothing until you put them back:\n\n" + "\n".join(gone[:8]), parent=win)
                return True
            except Exception as e:  # noqa: BLE001
                write_log(f"timeline recover failed: {e!r}")
                try:
                    messagebox.showwarning(APP, f"The unsaved timeline could not be brought back ({e}).", parent=win)
                except tk.TclError:
                    pass
            return False

        def on_close():
            try:
                if P.get("as_after"):
                    win.after_cancel(P["as_after"])
                saved = P["path"] and Path(P["path"]).exists() and Path(P["path"]).read_text(encoding="utf-8") == project_text()
                if saved or not any(t_["clips"] for t_ in P["p"]["tracks"]) or not meaningful():
                    if AUTOSAVE.exists():
                        AUTOSAVE.unlink()
                else:
                    autosave_now()
            except (OSError, tk.TclError, ValueError):
                pass
            stop_play()
            for px in P["px"].values():
                px.stop()
            st_ = P.get("snd_stat")
            if st_:
                st_["cancel"] = True
            tl_kill_all()
            state["tl_win"] = None
            try:
                win.destroy()
            except tk.TclError:
                pass
        win.protocol("WM_DELETE_WINDOW", on_close)
        win.bind("<space>", lambda e: (toggle_play() if win.focus_get() is not None and "entry" not in str(win.focus_get()).lower() else None))
        win.bind("s", lambda e: split() if "entry" not in str(win.focus_get()).lower() else None)
        win.bind("<Delete>", lambda e: delete() if "entry" not in str(win.focus_get()).lower() else None)
        win.bind("<Shift-Delete>", lambda e: ripple_delete() if "entry" not in str(win.focus_get()).lower() else None)
        win.bind("q", lambda e: cut_side("l") if "entry" not in str(win.focus_get()).lower() else None)
        win.bind("w", lambda e: cut_side("r") if "entry" not in str(win.focus_get()).lower() else None)
        win.bind("m", lambda e: mark() if "entry" not in str(win.focus_get()).lower() else None)
        win.bind("<Control-z>", undo)
        win.bind("<Control-y>", redo)
        win.bind("<Control-Z>", redo)
        show_tab("m")
        changed()
        win.after(200, show_preview)
        # On opening: first offer back an unsaved timeline from last time; otherwise start with the file(s) chosen in the main window (if any).
        # Nothing is asked for: use Add clips... when you want files.
        def startup():
            if recover_check():
                return
            first = current_multi() or ([path_var.get()] if path_var.get() and os.path.isfile(path_var.get()) else [])
            first = [f for f in first if os.path.isfile(f) and Path(f).suffix.lower() in (VIDEO_EXT | AUDIO_EXT | IMAGE_EXT)]
            if first:
                pool_add(first)
                snapshot()
                for f in first:
                    try:
                        tl_add(P["p"], f, info(f))
                    except ValueError as e:
                        messagebox.showwarning(APP, str(e), parent=win)
                changed()
                zoom_fit()
            P["undo_base"] = len(P["undo"])
        win.after(350, startup)

    def open_dialog(spec):
        if spec["id"] == "timeline":
            return open_timeline(spec)
        top_ = tk.Toplevel(root)
        top_.title(spec["label"])
        top_.transient(root)
        try:
            top_.configure(bg=pal()["bg"])
        except tk.TclError:
            pass
        # Not modal: the main window stays clickable so other tools can be opened side by side.
        frm = ttk.Frame(top_, padding=18)
        frm.pack(fill="both", expand=True)
        ttk.Label(frm, text=spec["label"], style="Head.TLabel").grid(row=0, column=0, columnspan=3, sticky="w")
        r = 1
        if spec["tip"]:
            ttk.Label(frm, text=spec["tip"], style="Muted.TLabel", wraplength=max(500, 52 * fsize["v"])).grid(row=r, column=0, columnspan=3, sticky="w", pady=(2, 8))
            r += 1
        last = settings.get("last", {}).get(spec["id"], {})
        getters = {}
        tkvars = {}
        meta = {"dur": 0.0, "w": 0, "h": 0}
        if any((spec["id"], o_["key"]) in SLIDERS for o_ in spec["opts"]) and preview_source():
            try:
                inf = probe(preview_source())
                meta = {"dur": float(inf["dur"] or 0), "w": int(inf["w"] or 0), "h": int(inf["h"] or 0)}
            except Exception:  # noqa: BLE001
                pass
        for s in spec["opts"]:
            ttk.Label(frm, text=s["label"]).grid(row=r, column=0, sticky="w", pady=4, padx=(0, 12))
            t = s["type"]
            dflt = last.get(s["key"], s["default"]) if t not in ("file", "files") else s["default"]
            if t == "choice":
                if dflt not in s["choices"]:
                    dflt = s["default"]
                v = tk.StringVar(value=dflt)
                ttk.Combobox(frm, textvariable=v, values=s["choices"], state="readonly", width=38).grid(row=r, column=1, columnspan=2, sticky="ew")
                getters[s["key"]] = v.get
                tkvars[s["key"]] = v
            elif t == "bool":
                v = tk.BooleanVar(value=bool(dflt))
                ttk.Checkbutton(frm, variable=v).grid(row=r, column=1, sticky="w")
                getters[s["key"]] = v.get
                tkvars[s["key"]] = v
            elif t == "file":
                v = tk.StringVar()
                ttk.Entry(frm, textvariable=v, width=34).grid(row=r, column=1, sticky="ew")
                ttk.Button(frm, text="…", width=3, command=lambda v=v, t=s["ftype"]: v.set(filedialog.askopenfilename(filetypes=ft_for(t)) or v.get())).grid(row=r, column=2, padx=4)
                getters[s["key"]] = v.get
                tkvars[s["key"]] = v
            elif t == "files":
                lb = tk.Listbox(frm, height=5, width=40, relief="flat", bg=pal()["log_bg"], fg=pal()["log_fg"], selectbackground=pal()["sel"], highlightthickness=1)
                lb.grid(row=r, column=1, sticky="ew")
                top_.om_files_lb = lb  # the clip timeline (Join) reads and re-orders this list
                bf = ttk.Frame(frm)
                bf.grid(row=r, column=2, padx=4)
                ttk.Button(bf, text="Add…", command=lambda lb=lb, kind=spec["kind"]: [lb.insert("end", os.path.normpath(p)) for p in filedialog.askopenfilenames(filetypes=ft_for("image" if kind == "image" else "media"))] + [top_.event_generate("<<FilesChanged>>")]).pack(fill="x")

                def add_folder(lb=lb, kind=spec["kind"]):
                    d = filedialog.askdirectory(title="Add every file in a folder", initialdir=settings.get("lastdir") or None)
                    if d:
                        ex = kind_exts(kind)
                        for f in sorted(Path(d).iterdir()):
                            if f.is_file() and f.suffix.lower() in ex:
                                lb.insert("end", os.path.normpath(str(f)))
                        top_.event_generate("<<FilesChanged>>")
                ttk.Button(bf, text="Add folder…", command=add_folder).pack(fill="x", pady=(2, 0))
                ttk.Button(bf, text="Remove", command=lambda lb=lb: [lb.delete(i) for i in reversed(lb.curselection())] + [top_.event_generate("<<FilesChanged>>")]).pack(fill="x", pady=2)
                getters[s["key"]] = lambda lb=lb: list(lb.get(0, "end"))
            else:
                v = tk.StringVar(value=str(dflt))
                ttk.Entry(frm, textvariable=v, width=40).grid(row=r, column=1, columnspan=2, sticky="ew")
                getters[s["key"]] = v.get
                tkvars[s["key"]] = v
                cfg = SLIDERS.get((spec["id"], s["key"]))
                if cfg:
                    try:
                        if add_slider(frm, r + 1, v, cfg, meta, tkvars, s["type"] == "int"):
                            r += 1
                    except Exception as e:  # noqa: BLE001
                        write_log(f"slider setup failed for {spec['id']}.{s['key']}: {e!r}")
            r += 1
        if not spec["opts"]:
            ttk.Label(frm, text="No options - just press Run.").grid(row=r, column=0, columnspan=3, sticky="w", pady=6)
            r += 1
        fav_var = tk.BooleanVar(value=spec["id"] in settings.get("favs", []))
        ttk.Checkbutton(frm, text="★  Add to favourites", variable=fav_var).grid(row=r, column=0, columnspan=2, sticky="w", pady=(10, 0))
        bf = ttk.Frame(frm)
        bf.grid(row=r, column=1, columnspan=2, sticky="e", pady=(10, 0))

        def collect():
            raw = {k: g() for k, g in getters.items()}
            try:
                opts = convert_opts(spec, raw)
            except ValueError:
                messagebox.showerror(APP, "One of the numbers is not valid.", parent=top_)
                return None
            return raw, opts

        def go(mode="run"):
            if mode == "run" and state["running"]:
                messagebox.showinfo(APP, "A job is already running. Use 'Add to queue' to line this one up.", parent=top_)
                return
            got = collect()
            if got is None:
                return
            raw, opts = got
            prep = prepare(spec, opts, top_)
            if prep is None:
                return
            favs = [i for i in settings.get("favs", []) if i != spec["id"]]
            if fav_var.get():
                favs.append(spec["id"])
            changed = favs != settings.get("favs", [])
            settings["favs"] = favs
            settings.setdefault("last", {})[spec["id"]] = {k: v for k, v in raw.items() if not isinstance(v, list)
                                                              and next(x for x in spec["opts"] if x["key"] == k)["type"] != "file"}
            save_settings(settings)
            top_.destroy()
            if changed:
                build_cat("Favourites")
            if mode == "queue":
                enqueue(spec, prep)
            else:
                start(spec, prep)

        def copy_cmd():
            got = collect()
            if got is None:
                return
            prep = prepare(spec, got[1], top_)
            if prep is None:
                return
            files, opts2, outdir = prep
            try:
                text = format_commands(spec, opts2, files[0], outdir)
            except Exception as e:  # noqa: BLE001
                messagebox.showerror(APP, f"Couldn't build the command: {e}", parent=top_)
                return
            copy_text(text, "the ffmpeg command" + (f" (for {Path(files[0]).name})" if len(files) > 1 else ""))
            log("Copied ffmpeg command:\n" + text)
        if spec["id"] in SAMPLE_OPS and have_ff:
            smp = {"proc": None, "busy": False, "dir": None}
            secs_ = 10 if spec["id"] in ("loudnorm", "volume", "tempo", "pitch", "denoise", "eq", "fade", "mix", "narration") else 5

            def stop_sample():
                p_ = smp["proc"]
                smp["proc"] = None
                if p_ is not None and p_.poll() is None:
                    try:
                        p_.terminate()
                        p_.wait(timeout=3)
                    except (OSError, subprocess.SubprocessError):
                        pass

            def play_sample():
                if smp["busy"]:
                    return
                got = collect()
                if got is None:
                    return
                prep = prepare(spec, got[1], top_)
                if prep is None:
                    return
                files, opts2, _outdir = prep
                src_ = files[0]
                ff = find_tool("ffplay") or str(Path(FFMPEG).with_name("ffplay" + (".exe" if os.name == "nt" else "")))
                if not (os.path.exists(ff) or shutil.which(ff)):
                    messagebox.showinfo(APP, "ffplay (the player that comes with ffmpeg) was not found, so a sample can't be played. "
                                        "The ffmpeg that this app downloads includes it.", parent=top_)
                    return
                stop_sample()
                if not smp["dir"]:
                    smp["dir"] = tempfile.mkdtemp(prefix="ffsample_")
                smp["busy"] = True
                sbtn.configure(text="Making the sample…", state="disabled")

                def work():
                    path, audio, err = None, False, ""
                    try:
                        dur_ = float(probe(src_)["dur"] or 0)
                        path, audio = make_sample(spec, opts2, src_, sample_start(spec, opts2, dur_, secs_), secs_, smp["dir"])
                    except ValueError as e:
                        err = str(e)
                    except Exception as e:  # noqa: BLE001
                        err = f"Couldn't make the sample: {e}"
                    q.put(("call", lambda: finished(path, audio, err)))

                def finished(path, audio, err):
                    smp["busy"] = False
                    if not top_.winfo_exists():
                        return
                    sbtn.configure(text=f"▶  Play {secs_} s sample", state="normal")
                    if err:
                        messagebox.showinfo(APP, err, parent=top_)
                        return
                    cmd = [ff, "-hide_banner", "-loglevel", "error", "-autoexit", "-window_title", "Sample - close this window to stop"]
                    cmd += ["-nodisp"] if audio else ["-x", "960"]
                    try:
                        smp["proc"] = subprocess.Popen(cmd + ["-i", path], creationflags=NO_WINDOW)
                    except OSError as e:
                        messagebox.showinfo(APP, f"Couldn't start the player: {e}", parent=top_)
                threading.Thread(target=work, daemon=True).start()

            def sample_cleanup(e):
                if e.widget is top_:
                    stop_sample()
                    if smp["dir"]:
                        shutil.rmtree(smp["dir"], ignore_errors=True)
            sbtn = ttk.Button(bf, text=f"▶  Play {secs_} s sample", command=play_sample)
            sbtn.pack(side="left", padx=(0, 6))
            top_.bind("<Destroy>", sample_cleanup, add="+")
        ttk.Button(bf, text="Copy ffmpeg command", command=copy_cmd).pack(side="left", padx=(0, 6))
        ttk.Button(bf, text="Add to queue", command=lambda: go("queue")).pack(side="left", padx=(0, 6))
        ttk.Button(bf, text="Cancel", command=top_.destroy).pack(side="left", padx=6)
        ttk.Button(bf, text="Run", style=run_style, command=go).pack(side="left")
        top_.bind("<Return>", lambda e: go())
        top_.bind("<Escape>", lambda e: top_.destroy())
        has_preview = spec["id"] in ("trim", "crop") or spec["id"] in STRIP_OPS or spec["kind"] in ("video", "image")
        if has_preview:
            fs_keep = {}

            def fill_screen():
                try:
                    if top_.state() == "zoomed":
                        top_.state("normal")
                        fs_btn.configure(text="Fill screen")
                        if fs_keep:  # go back to the size it had; otherwise it keeps the big size the pictures asked for
                            top_.geometry(f"{fs_keep['w']}x{fs_keep['h']}")
                    else:
                        fs_keep["w"], fs_keep["h"] = top_.winfo_width(), top_.winfo_height()
                        top_.state("zoomed")
                        fs_btn.configure(text="Normal size")
                except tk.TclError:
                    try:  # platforms without 'zoomed': fill the screen by hand
                        top_.geometry(f"{top_.winfo_screenwidth() - 20}x{top_.winfo_screenheight() - 80}+0+0")
                    except tk.TclError:
                        pass
            fs_btn = ttk.Button(bf, text="Fill screen", command=fill_screen)
            fs_btn.pack(side="left", padx=(8, 0))
            top_.bind("<F11>", lambda e: fill_screen())
        if spec["id"] in ("trim", "crop") or spec["id"] in STRIP_OPS or spec["kind"] in ("video", "image"):
            try:
                attach_preview(top_, frm, spec, getters, tkvars, r + 1)
            except Exception as e:  # noqa: BLE001
                write_log(f"preview setup failed: {e!r}")
        try:
            top_.update_idletasks()
            x = root.winfo_rootx() + max(0, (root.winfo_width() - top_.winfo_reqwidth()) // 2)
            y = root.winfo_rooty() + max(0, (root.winfo_height() - top_.winfo_reqheight()) // 3)
            top_.geometry(f"+{x}+{y}")
            if has_preview:
                # Windows hides the maximise button on a "transient" window, so release it: the window can then be dragged bigger or maximised.
                top_.transient("")
                top_.minsize(top_.winfo_reqwidth(), top_.winfo_reqheight())
                top_.resizable(True, True)
                top_.lift()
                top_.focus_force()
        except Exception:  # noqa: BLE001
            pass

    # Validate input, convert options, resolve files and output folder; returns a 'prep' bundle or shows a message box and returns None.
    def prepare(spec, opts, parent=None):
        """Validate input and work out the files. Returns (files, opts, outdir) or None (after telling the user)."""
        if not have_ff:
            messagebox.showerror(APP, "ffmpeg is not installed yet. Restart the app and choose Install ffmpeg when asked.", parent=parent)
            return None
        p = path_var.get().strip().strip('"')
        files, opts2, err = resolve_files(spec, opts, p, current_multi())
        if err:
            messagebox.showwarning(APP, err, parent=parent)
            return None
        outdir = out_var.get().strip() or None
        if outdir:
            try:
                os.makedirs(outdir, exist_ok=True)
            except OSError as e:
                write_log(f"cannot use output folder {outdir}: {e!r}")
                messagebox.showwarning(APP, f"The output folder cannot be used:\n{outdir}\n\n{e}\n\nChoose another folder with Change, or press Same as source in the main window.", parent=parent)
                return None
        return files, opts2, outdir

    # Disable buttons, reset progress and remember whether this run is a batch (decides which ping plays).
    def begin_run(label, batch=False):
        state.update(running=True, outputs=[], batch=batch)
        cancel.clear()
        cancel_btn.configure(state="normal")
        open_btn.configure(state="disabled")
        bar["value"] = 0
        status_var.set(f"Running: {label}")

    # Run one operation on a worker thread. Refuses if a job is already running.
    def start(spec, prep):
        files, opts, outdir = prep
        begin_run(spec["label"])
        log(f"\n##### {spec['label']}  ({len(files)} file{'s' if len(files) > 1 else ''})")

        def work():
            res = execute(spec, opts, files, outdir, log, lambda f: q.put(("prog", f)), cancel, cmd_var.get())
            q.put(("done", res))
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------------ copy command
    # Clipboard helper with a friendly fallback message.
    def copy_text(text, what):
        try:
            root.clipboard_clear()
            root.clipboard_append(text)
            root.update()
            status_var.set(f"Copied {what} to the clipboard")
        except tk.TclError:
            messagebox.showinfo(APP, "Couldn't reach the clipboard. The command is in the log below instead.")

    # 'Copy last command' button.
    def copy_last():
        if not LAST_CMDS:
            messagebox.showinfo(APP, "Nothing to copy yet - run something first (or use 'Copy ffmpeg command' in an operation's window).")
            return
        copy_text("\n".join(LAST_CMDS), "the last ffmpeg command")

    # ------------------------------------------------------------------ job queue
    qwin = {"w": None, "refresh": None}

    # Update the 'Queue (n)' button label.
    def refresh_queue_btn():
        queue_btn.configure(text=f"Queue ({len(state['queue'])})")
        if qwin["refresh"]:
            try:
                qwin["refresh"]()
            except tk.TclError:
                pass

    # Add the prepared operation to the queue (stored by op id + options + files).
    def enqueue(spec, prep):
        files, opts, outdir = prep
        state["queue"].append(dict(spec=spec, opts=opts, files=files, outdir=outdir))
        refresh_queue_btn()
        msg = f"Added to queue: {spec['label']} ({len(files)} file{'s' if len(files) != 1 else ''}) - {len(state['queue'])} waiting."
        status_var.set(msg)
        log(msg)

    # Run the whole queue on a worker thread.
    def run_queue_gui():
        if state["running"]:
            messagebox.showinfo(APP, "A job is already running. Start the queue when it finishes.")
            return
        if not state["queue"]:
            messagebox.showinfo(APP, "The queue is empty.")
            return
        items = list(state["queue"])
        state["queue"] = []
        refresh_queue_btn()
        begin_run(f"queue of {len(items)} job(s)", batch=True)

        def work():
            res = run_queue(items, log, lambda f: q.put(("prog", f)), cancel, cmd_var.get())
            q.put(("done", res))
        threading.Thread(target=work, daemon=True).start()

    # Queue window: list, move up/down, remove, clear, run.
    def open_queue():
        if qwin["w"] is not None:
            try:
                if qwin["w"].winfo_exists():
                    qwin["w"].lift()
                    return
            except tk.TclError:
                pass
        w = tk.Toplevel(root)
        qwin["w"] = w
        w.title("Job queue")
        w.transient(root)
        try:
            w.configure(bg=pal()["bg"])
        except tk.TclError:
            pass
        fr = ttk.Frame(w, padding=16)
        fr.pack(fill="both", expand=True)
        ttk.Label(fr, text="Job queue", style="Head.TLabel").grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(fr, text="Jobs run one after another, in this order. Add jobs with 'Add to queue' in any operation's window.",
                  style="Muted.TLabel", wraplength=560).grid(row=1, column=0, columnspan=2, sticky="w", pady=(2, 8))
        lb = tk.Listbox(fr, height=12, width=78, relief="flat", bg=pal()["log_bg"], fg=pal()["log_fg"],
                        selectbackground=pal()["sel"], highlightthickness=1, activestyle="none")
        lb.grid(row=2, column=0, sticky="nsew")
        side_ = ttk.Frame(fr)
        side_.grid(row=2, column=1, sticky="n", padx=(10, 0))

        def fill():
            sel = lb.curselection()
            lb.delete(0, "end")
            for i, it in enumerate(state["queue"]):
                n = len(it["files"])
                first = Path(it["files"][0]).name
                lb.insert("end", f"{i + 1}.  {it['spec']['label']}  -  " + (f"{n} files, starting {first}" if n > 1 else first))
            if sel and sel[0] < lb.size():
                lb.selection_set(sel[0])

        qwin["refresh"] = fill

        def move(d):
            sel = lb.curselection()
            if not sel:
                return
            i, j = sel[0], sel[0] + d
            qq = state["queue"]
            if 0 <= j < len(qq):
                qq[i], qq[j] = qq[j], qq[i]
                fill()
                lb.selection_clear(0, "end")
                lb.selection_set(j)

        def remove():
            for i in reversed(lb.curselection()):
                del state["queue"][i]
            refresh_queue_btn()

        def clear():
            state["queue"] = []
            refresh_queue_btn()

        def run_it():
            if state["running"]:
                messagebox.showinfo(APP, "A job is already running. Start the queue when it finishes.", parent=w)
                return
            if not state["queue"]:
                messagebox.showinfo(APP, "The queue is empty.", parent=w)
                return
            w.destroy()
            run_queue_gui()
        for text, cmd in (("Move up", lambda: move(-1)), ("Move down", lambda: move(1)), ("Remove", remove), ("Clear all", clear)):
            ttk.Button(side_, text=text, command=cmd, width=12).pack(pady=2)
        bf2 = ttk.Frame(fr)
        bf2.grid(row=3, column=0, columnspan=2, sticky="e", pady=(12, 0))
        ttk.Button(bf2, text="Close", command=w.destroy).pack(side="left", padx=6)
        ttk.Button(bf2, text="Run queue", style=run_style, command=run_it).pack(side="left")
        w.bind("<Escape>", lambda e: w.destroy())
        w.bind("<Destroy>", lambda e: qwin.update(refresh=None) if e.widget is w else None)
        fill()

    # ------------------------------------------------------------------ live preview (trim / crop)
    # Which file the live preview should read (first of the selection / folder).
    def preview_source():
        try:
            src = (current_multi() or [path_var.get().strip().strip('"')])[0]
            if os.path.isdir(src):
                vids = [str(f) for f in sorted(Path(src).iterdir()) if f.is_file() and f.suffix.lower() in VIDEO_EXT]
                src = vids[0] if vids else ""
            return src if (have_ff and src and os.path.isfile(src)) else ""
        except Exception:  # noqa: BLE001
            return ""

    # Create one slider bound to a text box. The two stay in sync in both directions
    #  (typing moves the slider, dragging rewrites the text) with a lock flag to stop
    #  feedback loops; +/- nudge buttons give fine control. Kinds are described at
    #  SLIDERS above.
    def add_slider(frm, row, var, cfg, meta, tkvars, is_int=False):
        """A slider kept in step with a text box. cfg = (kind, low, high); meta = clip duration / size. Returns False if not usable."""
        kind, lo, hi = cfg
        if kind == "inum":
            kind, is_int = "num", True
        dur, W, H = meta["dur"], meta["w"], meta["h"]
        if kind in ("pos", "posend"):
            if dur <= 0:
                return False
            lo, hi = 0.0, dur
        elif hi is None:
            hi = {"cw": W, "cx": W, "ch": H, "cy": H}.get(kind) or dur
        if kind in ("len", "num") and meta["dur"] > 0 and cfg[2] is not None and kind == "len":
            hi = min(hi, max(lo + 0.1, dur))
        if not hi or hi <= lo:
            return False
        timey = kind in ("pos", "posend", "len")
        rowf = ttk.Frame(frm)
        rowf.grid(row=row, column=1, columnspan=2, sticky="ew", pady=(0, 2))
        sc = ttk.Scale(rowf, from_=lo, to=hi, orient="horizontal")
        read = ttk.Label(rowf, text="", style="Muted.TLabel", width=11, anchor="e")
        lock = {"on": False}

        def env():
            e = {"iw": W, "ih": H, "in_w": W, "in_h": H}
            for k, nm in (("w", "ow"), ("h", "oh")):
                if k in tkvars:
                    v_ = eval_expr(tkvars[k].get(), e)
                    if v_ is not None:
                        e[nm] = v_
            return e

        def value_of_text():
            txt = str(var.get()).strip()
            if kind in ("pos", "posend"):
                if not txt:
                    return hi if kind == "posend" else 0.0
                return tsec(txt)
            if kind in ("cw", "ch", "cx", "cy"):
                return eval_expr(txt, env())
            return float(txt)

        def text_of_value(t):
            if kind == "posend" and t >= hi - 0.05:
                return ""
            if kind in ("pos", "posend"):
                return fmt_ms(t)
            if kind in ("cw", "ch", "cx", "cy"):
                return str(max(0, int(round(t / 2.0)) * 2))
            if is_int:
                return str(int(round(t)))
            return f"{t:.3f}".rstrip("0").rstrip(".") if lo < 1 or hi < 100 else f"{t:.1f}".rstrip("0").rstrip(".")

        def set_read(t):
            read.configure(text=(fmt_ms(t) if kind == "len" else (f"/ {fmt_ms(dur)}" if kind in ("pos", "posend") else "")))

        def from_scale(val):
            if lock["on"]:
                return
            t = float(val)
            lock["on"] = True
            try:
                var.set(text_of_value(t))
                set_read(t)
            finally:
                lock["on"] = False

        def from_var(*_):
            if lock["on"]:
                return
            try:
                t = value_of_text()
            except ValueError:
                return
            if t is None:
                return
            lock["on"] = True
            try:
                sc.set(min(max(t, lo), hi))
                set_read(t)
            finally:
                lock["on"] = False

        def nudge(d):
            try:
                t = value_of_text()
            except ValueError:
                return
            if t is None:
                return
            t = min(max(t + d, lo), hi)
            lock["on"] = True
            try:
                var.set(text_of_value(t))
                sc.set(t)
                set_read(t)
            finally:
                lock["on"] = False
            var.set(var.get())  # one write so the live preview refreshes
        sc.configure(command=from_scale)
        if timey:
            for text, d in (("-1s", -1.0), ("-.1s", -0.1), ("+.1s", 0.1), ("+1s", 1.0)):
                ttk.Button(rowf, text=text, width=4, command=lambda d=d: nudge(d)).pack(side="right", padx=1)
        read.pack(side="right", padx=(6, 0))
        sc.pack(side="left", fill="x", expand=True)
        var.trace_add("write", from_var)
        if kind in ("pos", "posend") and str(var.get()).strip():
            try:
                lock["on"] = True
                var.set(fmt_ms(tsec(var.get())))
            except ValueError:
                pass
            finally:
                lock["on"] = False
        from_var()
        return True

    # Film strip for Trim (CapCut style): thumbnails across the whole video, a time ruler, two
    #  draggable handles for Start and End (the parts being cut out are dimmed) and a hover
    #  line with the time. It reads and writes the same Start/End text boxes as the sliders,
    #  so all of them stay in sync. st["focus"] says which handle was moved last (the big
    #  preview shows that frame).
    def attach_strip(top_, box, tkvars, cur_src, st, q_, pw, cfg=None):
        cfg = cfg or STRIP_OPS["trim"]
        KA, KB, WINDOW = cfg["a"], cfg["b"], cfg["mode"] == "window"
        MORE = cfg["mode"] == "range" and "more" in tkvars  # Trim: several kept sections
        XTRA = (f_base.metrics("linespace") + 10) if MORE else 0  # room under the strip for the length counter

        def num(t):
            return (f"{max(0.0, t):.3f}".rstrip("0").rstrip(".")) or "0"
        FMT = {"ms": fmt_ms, "num": num}
        PAD, TH0 = 8, 48
        RULER = f_base.metrics("linespace") + 8  # the time labels use the same font as the "Clip length" line
        max_labels = max(4, int((pw - 2 * PAD) / (f_base.measure("0:00:00") + 22)))
        S = {"img": None, "dur": 0.0, "sw": pw - 2 * PAD, "th": TH0, "msg": "Building film strip…", "drag": None, "prev": (None, None)}
        BOTTOM = bool(cfg.get("bottom"))  # the strip sits under the whole dialog: the holder asks for no width, so it never widens the window
        holder = None
        if BOTTOM:
            holder = ttk.Frame(box, width=10, height=RULER + TH0 + 6 + XTRA)
            holder.pack(fill="x", pady=(0, 6))
            holder.pack_propagate(False)
        cv = tk.Canvas(holder or box, width=pw, height=RULER + TH0 + 6 + XTRA, highlightthickness=0, bg=pal()["log_bg"], cursor="hand2")
        cv.pack(pady=(0, 6), anchor="w") if BOTTOM else cv.pack(pady=(0, 6))

        # Play selection: opens ffplay in its own window with sound, playing only the part between
        #  the two handles. (tkinter has no built-in video player, so this is the closest thing.)
        play = {"proc": None, "hold": None}

        def stop_play(keep=False):
            p_ = play["proc"]
            play["proc"] = None
            play["t0"] = None
            if not keep:
                play["hold"] = None
                try:
                    pbtn.configure(text="⏸  Pause")
                except (NameError, tk.TclError):
                    pass
            try:
                cv.delete("ph")
            except tk.TclError:
                pass
            if p_ is not None and p_.poll() is None:
                try:
                    p_.terminate()
                except OSError:
                    pass
            if not keep:
                ap_ = play.pop("all", None)
                if ap_ is not None and ap_.poll() is None:
                    try:
                        ap_.terminate()
                    except OSError:
                        pass

        def play_sel(start=None):
            stop_play()
            src = cur_src()
            if not src or S["dur"] <= 0:
                messagebox.showinfo(APP, "Choose a video first (and wait for the film strip to appear).", parent=top_)
                return
            ff = find_tool("ffplay") or str(Path(FFMPEG).with_name("ffplay" + (".exe" if os.name == "nt" else "")))
            if not (os.path.exists(ff) or shutil.which(ff)):
                messagebox.showinfo(APP, "ffplay (the player that comes with ffmpeg) was not found, so the selection can't be played here. "
                                    "The ffmpeg that this app downloads includes it.", parent=top_)
                return
            s_, e_ = times()
            if start is not None and s_ <= start < e_ - 0.05:
                s_ = start  # resume from the paused marker
            cmd = [ff, "-hide_banner", "-loglevel", "error", "-autoexit", "-ss", f"{s_:.3f}", "-t", f"{max(0.1, e_ - s_):.3f}",
                   "-window_title", "Your selection - close this window to stop"]
            if cfg.get("audio"):
                cmd += ["-nodisp"]
            else:
                cmd += ["-x", "960"] if S.get("vw", 16) >= S.get("vh", 9) else ["-y", "720"]
            try:
                play["proc"] = subprocess.Popen(cmd + ["-i", src], creationflags=NO_WINDOW)
                play["t0"], play["s"], play["e"] = time.monotonic(), s_, e_
                pbtn.configure(text="⏸  Pause")
                tick()
            except OSError as e:
                messagebox.showinfo(APP, f"Couldn't start the player: {e}", parent=top_)
        def play_all():
            """Build a small quick copy of the joined result (all kept sections) and play it with sound."""
            src = cur_src()
            if not MORE or not src or S["dur"] <= 0:
                messagebox.showinfo(APP, "Choose a video first (and wait for the film strip to appear).", parent=top_)
                return
            ff = find_tool("ffplay") or str(Path(FFMPEG).with_name("ffplay" + (".exe" if os.name == "nt" else "")))
            if not (os.path.exists(ff) or shutil.which(ff)):
                messagebox.showinfo(APP, "ffplay (the player that comes with ffmpeg) was not found, so the result can't be played here.", parent=top_)
                return
            stop_play()
            rngs = merge_ranges(extras() + [times()])
            out_ = os.path.join(tempfile.gettempdir(), f"om_preview_{os.getpid()}.mp4")
            abtn.configure(text="Building preview…", state="disabled")

            def build():
                err = ""
                try:
                    fc, maps, au = multi_filter(rngs, bool(probe(src)["has_a"]), small=True)
                    r = subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-i", src, "-filter_complex", fc] + maps +
                                       ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "32", "-pix_fmt", "yuv420p"] + au + [out_],
                                       capture_output=True, text=True, creationflags=NO_WINDOW)
                    if r.returncode != 0 or not os.path.exists(out_):
                        err = (r.stderr or "ffmpeg failed")[-300:]
                except Exception as e:  # noqa: BLE001
                    err = repr(e)

                def done():
                    if not alive():
                        return
                    abtn.configure(text="▶  Preview all kept sections", state="normal")
                    if err:
                        messagebox.showinfo(APP, f"Couldn't build the preview:\n{err}", parent=top_)
                        return
                    try:
                        play["all"] = subprocess.Popen([ff, "-hide_banner", "-loglevel", "error", "-autoexit", "-x", "960",
                                                        "-window_title", "All kept sections - close this window to stop", out_], creationflags=NO_WINDOW)
                    except OSError as e:
                        messagebox.showinfo(APP, f"Couldn't start the player: {e}", parent=top_)
                q_.put(("call", done))
            threading.Thread(target=build, daemon=True).start()

        if MORE:  # buttons on the left; the colour key, shortcuts and section list on the right when the window is wide enough (else underneath)
            low = ttk.Frame(box)
            low.pack(fill="x")
            lowl, lowr = ttk.Frame(low), ttk.Frame(low)
            lowl.grid(row=0, column=0, sticky="nw")
            lowr.grid(row=1, column=0, sticky="ew", pady=(8, 0))  # starts underneath so the window does not grow wider; moves right when there is room
            low.columnconfigure(1, weight=1)
            side = {"on": False}

            def relayout(_e=None):
                try:
                    wide = top_.winfo_width() >= lowl.winfo_reqwidth() + 520
                    if wide != side["on"]:
                        side["on"] = wide
                        if wide:
                            lowr.grid_configure(row=0, column=1, sticky="nsew", padx=(24, 0), pady=0)
                        else:
                            lowr.grid_configure(row=1, column=0, sticky="ew", padx=0, pady=(8, 0))
                except tk.TclError:
                    pass
            top_.bind("<Configure>", relayout, add="+")
            top_.after(400, relayout)
        else:
            lowl = lowr = box
        brow = ttk.Frame(lowl)
        brow.pack(fill="x", pady=(0, 6))
        ttk.Button(brow, text="▶  Play selection (with sound)", command=play_sel).pack(side="left")
        ttk.Button(brow, text="■  Stop", command=stop_play).pack(side="left", padx=(6, 0))

        # Pause keeps a green marker where the sound stopped; drag a yellow edge onto it (it snaps) or use the Start here / End here buttons.
        def pause_or_resume():
            if play["proc"] is not None and play.get("t0") is not None:
                pos = play.get("pos", play["s"])
                stop_play(keep=True)
                play["hold"] = pos
                pbtn.configure(text="▶  Resume")
                redraw()
            elif play.get("hold") is not None:
                play_sel(start=play["hold"])

        brow2 = ttk.Frame(lowl)
        brow2.pack(fill="x", pady=(0, 6))
        pbtn = ttk.Button(brow2, text="⏸  Pause", command=pause_or_resume)
        pbtn.pack(side="left")

        def set_here(which):
            t = play.get("hold")
            if t is None:
                return
            s_, e_ = times()
            if which == "a":
                tkvars[KA].set(FMT[cfg["fa"]](min(t, max(0.0, e_ - 0.1))))
            else:
                t = max(t, s_ + 0.1)
                tkvars[KB].set("" if (cfg["blank"] and t >= S["dur"] - 0.05) else FMT[cfg["fb"]](t if cfg["blank"] else min(t, S["dur"] - 0.1)))
        if MORE:
            ttk.Button(brow2, text="+ Keep another section", command=lambda: add_section()).pack(side="left", padx=(6, 0))
            ttk.Button(brow2, text="Remove this section", command=lambda: remove_section()).pack(side="left", padx=(6, 0))
            ttk.Button(brow2, text="Invert (cut these, keep the rest)", command=lambda: invert()).pack(side="left", padx=(6, 0))
            brow3 = ttk.Frame(lowl)
            brow3.pack(fill="x", pady=(0, 6))
            ttk.Button(brow3, text="↶ Undo", command=lambda: undo()).pack(side="left")
            ttk.Button(brow3, text="↷ Redo", command=lambda: redo()).pack(side="left", padx=(6, 0))
            abtn = ttk.Button(brow3, text="▶  Preview all kept sections", command=lambda: play_all())
            abtn.pack(side="left", padx=(6, 0))
            ttk.Label(lowr, text="Green = kept sections   |   Gold = the section you are editing (kept)   |   Red = CUT out", style="Muted.TLabel", wraplength=520, justify="left").pack(anchor="w", pady=(0, 2))
            SMALL = top_.winfo_screenheight() < 950  # small screens: the shortcut text and the section list sit behind buttons so the window fits
            KEYS_TXT = "Space = play / pause\nI / O = set start / end at the pointer (or the paused green marker)\nN = keep another section\n← / → = nudge the last handle one frame (Shift = 1 second)\nCtrl+Z / Ctrl+Y = undo / redo"
            if SMALL:
                ttk.Button(brow3, text="Shortcuts", command=lambda: messagebox.showinfo(APP, KEYS_TXT, parent=top_)).pack(side="left", padx=(6, 0))
            else:
                ttk.Label(lowr, text="Keys: " + KEYS_TXT.replace("\n", "  |  "), style="Muted.TLabel", wraplength=520, justify="left").pack(anchor="w", pady=(0, 4))
            slist = ttk.Treeview(lowr, columns=("n", "start", "end", "len"), show="headings", height=6, selectmode="browse")
            for col_, txt_, w_ in (("n", "#", 36), ("start", "Start", 110), ("end", "End", 110), ("len", "Length", 150)):
                slist.heading(col_, text=txt_)
                slist.column(col_, width=w_, anchor="w")
            SL = {"rows": [], "busy": False, "shown": not SMALL}
            if not SMALL:
                slist.pack(fill="x", pady=(0, 4))
            else:
                def toggle_list():
                    if SL["shown"]:
                        slist.pack_forget()
                    else:
                        slist.pack(fill="x", pady=(0, 4))
                    SL["shown"] = not SL["shown"]
                ttk.Button(brow3, text="Section list", command=toggle_list).pack(side="left", padx=(6, 0))

            def refresh_list():
                if not alive() or S["dur"] <= 0:
                    return
                SL["busy"] = True
                try:
                    slist.delete(*slist.get_children())
                    SL["rows"] = all_sections()
                    for n_, (a_, b_, k_) in enumerate(SL["rows"]):
                        slist.insert("", "end", iid=str(n_), values=(n_ + 1, fmt_ms(a_), fmt_ms(b_) if b_ < S["dur"] - 0.05 else "end", fmt_ms(b_ - a_) + ("   (editing)" if k_ is None else "")))
                        if k_ is None:
                            slist.selection_set(str(n_))
                finally:
                    SL["busy"] = False

            def pick_row(_e=None):
                if SL["busy"]:
                    return
                sel = slist.selection()
                if not sel:
                    return
                a_, b_, k_ = SL["rows"][int(sel[0])]
                if k_ is None:
                    return  # already the one being edited
                prev = snap()
                ex = extras()
                s0, e0 = times()
                ex[k_] = (s0, e0)
                put_extras(ex)
                set_active(a_, b_)
                push(prev)
            slist.bind("<<TreeviewSelect>>", pick_row)
            st["refresh_list"] = refresh_list
        if not WINDOW:
            ttk.Button(brow2, text="Start here", command=lambda: set_here("a")).pack(side="left", padx=(6, 0))
            ttk.Button(brow2, text="End here", command=lambda: set_here("b")).pack(side="left", padx=(6, 0))
        zt = {"after": None}

        def zoom_render():
            zt["after"] = None
            if alive() and st.get("resize_strip"):
                st["resize_strip"](S.get("wpw", pw), S.get("wth", 64))

        def set_view(v0, v1):
            d = S["dur"]
            L = min(max(v1 - v0, 0.25), d)
            v0 = min(max(v0, 0.0), max(0.0, d - L))
            S["v0"], S["v1"] = v0, v0 + L
            redraw()
            if zt["after"]:
                try:
                    top_.after_cancel(zt["after"])
                except tk.TclError:
                    pass
            zt["after"] = top_.after(220, zoom_render)  # the waveform picture is re-made for the new part of the file

        def zoom(factor, at=None):
            if S["dur"] <= 0 or not cfg.get("audio"):
                return
            v0, v1 = view()
            s_, e_ = times()
            c_ = (s_ + e_) / 2
            at = c_ if v0 <= c_ <= v1 else (v0 + v1) / 2  # zoom around the selection so it stays on screen
            L = (v1 - v0) / factor
            frac = (at - v0) / (v1 - v0)
            n0 = at - frac * L
            m_ = L * 0.06  # a little room each side so both handles stay visible
            if e_ - s_ + 2 * m_ <= L:  # the whole selection fits: keep it fully in view
                n0 = max(min(n0, s_ - m_), e_ + m_ - L)
            set_view(n0, n0 + L)

        def pan(frac):
            if S["dur"] <= 0 or not cfg.get("audio"):
                return
            v0, v1 = view()
            set_view(v0 + (v1 - v0) * frac, v1 + (v1 - v0) * frac)

        def zoom_reset():
            S["v0"], S["v1"] = 0.0, None
            set_view(0.0, S["dur"])

        def mouse_t():
            v0, v1 = view()
            mx = S.get("mx")
            return t_of(mx) if mx is not None else (v0 + v1) / 2

        if cfg.get("audio"):
            ttk.Button(brow, text="+", width=3, command=lambda: zoom(1.6)).pack(side="left", padx=(14, 0))
            ttk.Button(brow, text="-", width=3, command=lambda: zoom(1 / 1.6)).pack(side="left", padx=(4, 0))
            ttk.Button(brow, text="Whole file", command=zoom_reset).pack(side="left", padx=(4, 0))

            def wheel(e):
                d_ = getattr(e, "delta", 0) or (120 if getattr(e, "num", 0) == 4 else -120)
                if e.state & 0x1:  # Shift + wheel = move along the file
                    pan(-0.2 if d_ > 0 else 0.2)
                else:
                    zoom(1.35 if d_ > 0 else 1 / 1.35, t_of(e.x))
                return "break"
            cv.bind("<MouseWheel>", wheel)
            cv.bind("<Button-4>", wheel)
            cv.bind("<Button-5>", wheel)
            cv.configure(takefocus=1)
            cv.bind("<Enter>", lambda e: cv.focus_set(), add="+")
            for k_ in ("<plus>", "<equal>", "<KP_Add>"):
                cv.bind(k_, lambda e: zoom(1.35, mouse_t()))
            for k_ in ("<minus>", "<KP_Subtract>"):
                cv.bind(k_, lambda e: zoom(1 / 1.35, mouse_t()))
            cv.bind("<Left>", lambda e: pan(-0.15))
            cv.bind("<Right>", lambda e: pan(0.15))
            cv.bind("<Key-0>", lambda e: zoom_reset())
            cv.bind("<Home>", lambda e: zoom_reset())
            ttk.Label(box, text="Zoom: mouse wheel (or + / -) over the waveform. Move: Shift + wheel or the arrow keys. 0 = whole file.", style="Muted.TLabel", wraplength=420).pack(anchor="w", pady=(0, 4))
        top_.bind("<Destroy>", lambda e: stop_play() if e.widget is top_ else None, add="+")

        def clock(t, step=1):
            if step < 1:  # zoomed in: show fractions of a second
                return f"{int(t // 60)}:{t - int(t // 60) * 60:05.2f}"
            t = int(round(t))
            return f"{t // 3600}:{t // 60 % 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60}:{t % 60:02d}"

        def times():
            d = S["dur"]
            try:
                s_ = tsec(tkvars[KA].get() or "0")
            except ValueError:
                s_ = 0.0
            try:
                et = str(tkvars[KB].get()).strip()
                if WINDOW:
                    e_ = s_ + max(0.1, float(et or 0))
                else:
                    e_ = tsec(et) if et else d
            except ValueError:
                e_ = d
            s_ = min(max(s_, 0.0), d)
            e_ = min(max(e_, 0.0), d)
            return s_, max(e_, s_)

        def extras():
            if not MORE:
                return []
            try:
                return parse_ranges(tkvars["more"].get(), S["dur"] or 1e9)
            except ValueError:
                return []

        def put_extras(lst):
            tkvars["more"].set("; ".join(f"{fmt_ms(a)}-{fmt_ms(b)}" for a, b in lst))

        def set_active(a, b):
            tkvars[KA].set(fmt_ms(a))
            tkvars[KB].set("" if b >= S["dur"] - 0.05 else fmt_ms(b))

        H = {"undo": [], "redo": [], "drag0": None}
        SL_LAST = {}

        def snap():
            return (tkvars[KA].get(), tkvars[KB].get(), tkvars["more"].get()) if MORE else None

        def push(prev):
            """Remember the state from before a change so Undo can bring it back."""
            if MORE and prev is not None and prev != snap():
                H["undo"].append(prev)
                del H["undo"][:-100]
                H["redo"].clear()

        def restore(sn):
            tkvars["more"].set(sn[2])
            tkvars[KA].set(sn[0])
            tkvars[KB].set(sn[1])

        def undo(*_):
            if MORE and H["undo"]:
                H["redo"].append(snap())
                restore(H["undo"].pop())

        def redo(*_):
            if MORE and H["redo"]:
                H["undo"].append(snap())
                restore(H["redo"].pop())

        def add_section():
            if S["dur"] <= 0:
                return
            prev = snap()
            s_, e_ = times()
            put_extras(extras() + [(s_, e_)])
            ln = max(0.5, e_ - s_)
            a = e_ if e_ < S["dur"] - 0.5 else max(0.0, s_ - ln)  # the new one starts where the last ended (or before it, at the end of the clip)
            set_active(a, min(S["dur"], a + ln))
            push(prev)

        def remove_section():
            ex = extras()
            if not ex:
                return
            prev = snap()
            a, b = ex.pop()  # the last extra section takes the place of the active one
            put_extras(ex)
            set_active(a, b)
            push(prev)

        def invert():
            """Cut what is kept and keep what is cut (so you can mark the bits to throw away)."""
            if S["dur"] <= 0:
                return
            prev = snap()
            kept = merge_ranges(extras() + [times()])
            gaps, p_ = [], 0.0
            for a_, b_ in kept:
                if a_ - p_ >= 0.1:
                    gaps.append((p_, a_))
                p_ = max(p_, b_)
            if S["dur"] - p_ >= 0.1:
                gaps.append((p_, S["dur"]))
            if not gaps:
                messagebox.showinfo(APP, "Everything is kept, so there is nothing left to swap to.", parent=top_)
                return
            put_extras(gaps[1:])
            set_active(*gaps[0])
            push(prev)

        def all_sections():
            """[(start, end, extras index or None for the one being edited)] in time order."""
            rows = [(a_, b_, k_) for k_, (a_, b_) in enumerate(extras())]
            s_, e_ = times()
            rows.append((s_, e_, None))
            return sorted(rows, key=lambda r: (r[0], r[1]))

        def view():
            """The part of the file on show (seconds): all of it unless the audio waveform is zoomed in."""
            d = S["dur"]
            v0 = S.get("v0", 0.0)
            v1 = S.get("v1") or d
            return (v0, v1) if (d > 0 and v1 - v0 > 0.05) else (0.0, d)

        def x_of(t):
            v0, v1 = view()
            return PAD + ((t - v0) / (v1 - v0) * S["sw"] if S["dur"] > 0 else 0)

        def t_of(x):
            v0, v1 = view()
            return min(max(v0 + (x - PAD) / S["sw"] * (v1 - v0), v0), v1) if S["dur"] > 0 else 0.0

        def alive():
            try:
                return bool(cv.winfo_exists())
            except tk.TclError:
                return False

        def redraw(*_):
            if not alive():
                return
            pl = pal()
            cv.delete("all")
            cv.configure(bg=pl["log_bg"])
            d = S["dur"]
            h_ = RULER + S["th"]
            if d <= 0 or S["img"] is None:
                cv.create_text(int(cv.cget("width")) // 2, h_ // 2 + 3, text=S["msg"], fill=pl["muted"])
                return
            cv.create_image(PAD, RULER, image=S["img"], anchor="nw")
            v0_, v1_ = view()
            step = next((s_ for s_ in (0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600) if (v1_ - v0_) / s_ <= max_labels), 7200)
            t = math.ceil(v0_ / step - 1e-9) * step
            while t <= v1_ + 1e-6:
                x = x_of(t)
                cv.create_line(x, RULER - 5, x, RULER, fill=pl["muted"])
                cv.create_text(x + 3, RULER - 3, text=clock(t, step), anchor="sw", fill=pl["fg"] if "fg" in pl else pl["muted"], font=f_base)
                t += step
            s_, e_ = times()
            xs, xe = x_of(s_), x_of(e_)
            lo_, hi_ = PAD, PAD + S["sw"]
            cs, ce = min(max(xs, lo_), hi_), min(max(xe, lo_), hi_)
            ex = extras()
            if MORE:  # Trim: everything NOT kept is dimmed hard and marked CUT, kept parts get a green frame
                kept = merge_ranges(ex + [(s_, e_)])
                gaps, prev = [], 0.0
                for a_, b_ in kept:
                    if a_ > prev:
                        gaps.append((prev, a_))
                    prev = max(prev, b_)
                if prev < d:
                    gaps.append((prev, d))
                for a_, b_ in gaps:
                    xa, xb = min(max(x_of(a_), lo_), hi_), min(max(x_of(b_), lo_), hi_)
                    if xb - xa < 1:
                        continue
                    cv.create_rectangle(xa, RULER, xb, h_, outline="#ef4444", width=2)
                    if xb - xa > 34:
                        cv.create_text((xa + xb) / 2, RULER + S["th"] / 2, text="CUT", fill="#fca5a5", font=f_base)
                for k_, (a_, b_) in enumerate(ex):
                    xa, xb = min(max(x_of(a_), lo_), hi_), min(max(x_of(b_), lo_), hi_)
                    cv.create_rectangle(xa, RULER, xb, h_, outline="#22c55e", width=3)
                    if xb - xa > 18:
                        cv.create_text(xa + 5, RULER + 3, text=str(k_ + 1), anchor="nw", fill="#86efac", font=f_base)
            else:
                cv.create_rectangle(lo_, RULER, cs, h_, fill="#000000", stipple="gray50", width=0)
                cv.create_rectangle(ce, RULER, hi_, h_, fill="#000000", stipple="gray50", width=0)
            if cfg.get("logos") and "area" in tkvars and tkvars["effect"].get().startswith("Remove a logo"):  # hashed green band + number for each logo box
                for k_, (a_, b_) in enumerate(logo_times(tkvars["area"].get(), tkvars[KA].get(), tkvars[KB].get(), d)):
                    xa, xb = min(max(x_of(a_), lo_), hi_), min(max(x_of(b_), lo_), hi_)
                    if xb - xa < 1:
                        continue
                    cv.create_rectangle(xa, RULER, xb, h_, fill="#22c55e", stipple="gray25", outline="#22c55e", width=2)
                    cv.create_text(xa + 5, RULER + 3, text=str(k_ + 1), anchor="nw", fill="#ffffff", font=f_base)
            cv.create_rectangle(cs, RULER, ce, h_, outline=BRAND_GOLD, width=2)
            for x, side in ((xs, -1), (xe, 1)):
                x = min(max(x, lo_ + 8), hi_ - 8)  # a handle beyond the zoomed view is shown at the edge so it can still be grabbed
                x0, x1 = (x - 8, x) if side < 0 else (x, x + 8)
                cv.create_rectangle(x0, RULER - 2, x1, h_ + 2, fill=BRAND_GOLD, outline=BRAND_GOLD)
                cv.create_line(x0 + 4, RULER + 10, x0 + 4, h_ - 8, fill="#5a4300")
            # length of the selection (the delta between the two handles), centred at the top of the box
            txt = "Length " + fmt_ms(max(0.0, e_ - s_))
            if ex:
                txt += f"  |  {len(ex) + 1} sections, {fmt_ms(sum(b - a for a, b in merge_ranges(ex + [(s_, e_)])))} kept"
            tw = f_base.measure(txt) + 14
            cx = (cs + ce) / 2
            lh = f_base.metrics("linespace") + 6
            cw_ = int(cv.cget("width"))
            cx = min(max(cx, tw / 2 + 2), cw_ - tw / 2 - 2)  # keep the label inside the picture
            ly0 = h_ + 6 if MORE else (RULER + 6 if ce - cs > tw + 24 else h_ - lh - 6)  # Trim: the counter sits under the strip; others: a short selection puts it low, clear of the handles
            cv.create_rectangle(cx - tw / 2, ly0, cx + tw / 2, ly0 + lh, fill="#000000", outline=BRAND_GOLD)
            cv.create_text(cx, ly0 + lh / 2, text=txt, fill=BRAND_GOLD, font=f_base)
            draw_ph()
            if MORE and st.get("refresh_list"):
                key_ = (tkvars[KA].get(), tkvars[KB].get(), tkvars["more"].get())
                if SL_LAST.get("k") != key_:  # only rebuild the list when the sections changed
                    SL_LAST["k"] = key_
                    st["refresh_list"]()

        # Moving play marker: a green line with the time, so you can hear where to cut (the player starts about a quarter of a second late).
        PH, PHT = "#22c55e", "#86efac"  # green marker

        def draw_ph():
            cv.delete("ph")
            if play.get("t0") is None and play.get("hold") is None:
                return
            pos = play["hold"] if play.get("t0") is None else play.get("pos", play["s"])
            x = x_of(pos)
            if x < PAD or x > PAD + S["sw"]:
                return
            cv.create_line(x, RULER - 2, x, RULER + S["th"], fill=PH, width=2, tags="ph")
            txt_ = fmt_ms(pos)
            tw_ = f_base.measure(txt_) + 10
            lx = min(max(x + 4, PAD), int(cv.cget("width")) - tw_ - 2)
            ly = RULER + S["th"] - f_base.metrics("linespace") - 8
            cv.create_rectangle(lx, ly, lx + tw_, ly + f_base.metrics("linespace") + 4, fill="#000000", outline=PH, tags="ph")
            cv.create_text(lx + 5, ly + 2, text=txt_, anchor="nw", fill=PHT, font=f_base, tags="ph")

        def tick():
            p_ = play["proc"]
            if p_ is None or p_.poll() is not None or not alive() or play.get("t0") is None:
                play["proc"] = None
                play["t0"] = None
                if alive():
                    draw_ph()  # keeps the green marker if paused, clears it otherwise
                return
            pos = min(play["e"], play["s"] + max(0.0, time.monotonic() - play["t0"] - 0.25))
            play["pos"] = pos
            v0_, v1_ = view()
            if cfg.get("audio") and v1_ - v0_ < S["dur"] - 0.05 and not (v0_ <= pos <= v1_) and st.get("resize_strip"):
                try:
                    set_view(pos - (v1_ - v0_) * 0.1, pos + (v1_ - v0_) * 0.9)  # follow the marker when zoomed in
                except NameError:
                    pass
            draw_ph()
            top_.after(40, tick)

        def track(*_):
            """Remember which handle changed last (the big preview follows it), then redraw."""
            if S["dur"] > 0:
                s_, e_ = times()
                ps, pe = S["prev"]
                if ps is not None:
                    if abs(s_ - ps) > 1e-6:
                        st["focus"] = "start"
                    elif abs(e_ - pe) > 1e-6:
                        st["focus"] = "end"
                S["prev"] = (s_, e_)
                st["focus_t"] = s_ if st["focus"] == "start" else e_
                if st.get("scrub_show"):
                    st["scrub_show"](s_ if st["focus"] == "start" else e_)
            redraw()

        def hover(x):
            S["mx"] = x
            cv.delete("hov")
            if S["dur"] <= 0 or S["img"] is None:
                return
            x = min(max(x, PAD), PAD + S["sw"])
            cv.create_line(x, RULER, x, RULER + S["th"], fill="#ffffff", tags="hov")
            lab = fmt_ms(t_of(x))
            wlab = f_base.measure("000:00:000") + 10
            lx = min(x + 6, int(cv.cget("width")) - wlab - 2)
            ly = RULER + S["th"] - f_base.metrics("linespace") // 2 - 4
            bg_ = cv.create_rectangle(lx - 3, ly - f_base.metrics("linespace") // 2 - 1, lx + wlab - 3, ly + f_base.metrics("linespace") // 2 + 2,
                                      fill="#000000", outline="", tags="hov")
            cv.create_text(lx, ly, text=lab, anchor="w", fill="#ffffff", font=f_base, tags="hov")

        def press(e):
            if S["dur"] <= 0 or S["img"] is None:
                return
            s_, e_ = times()
            ds, de = abs(e.x - x_of(s_)), abs(e.x - x_of(e_))
            if MORE and min(ds, de) > 12 and not (x_of(s_) < e.x < x_of(e_)):
                t = t_of(e.x)
                ex = extras()
                for k_, (a_, b_) in enumerate(ex):
                    if a_ <= t <= b_:  # clicked another kept section: make it the one being edited
                        prev = snap()
                        ex[k_] = (s_, e_)
                        put_extras(ex)
                        set_active(a_, b_)
                        push(prev)
                        return
            S["drag"] = "start" if ds <= de else "end"
            H["drag0"] = snap()
            move(e)

        def move(e):
            if not S["drag"]:
                hover(e.x)
                return
            t = t_of(e.x)
            hd = play.get("hold")
            if hd is not None and abs(x_of(hd) - e.x) < 10:
                t = hd  # snap to the green marker
            s_, e_ = times()
            if S["drag"] == "start":
                t = min(t, max(0.0, e_ - 0.1))
                if WINDOW:  # the length follows, so the END stays where it is
                    tkvars[KB].set(num(max(0.1, e_ - t)))
                tkvars[KA].set(FMT[cfg["fa"]](t))
            else:
                t = max(t, s_ + 0.1)
                if WINDOW:
                    tkvars[KB].set(num(min(30.0, max(0.1, t - s_))))  # a GIF longer than 30 s would be enormous
                elif cfg["blank"] and t >= S["dur"] - 0.05:
                    tkvars[KB].set("")
                else:
                    tkvars[KB].set(FMT[cfg["fb"]](t if cfg["blank"] else min(t, S["dur"] - 0.1)))
            hover(e.x)

        def release(e):
            S["drag"] = None
            if MORE and H.get("drag0") is not None:
                push(H["drag0"])  # one Undo step per drag
                H["drag0"] = None

        cv.bind("<ButtonPress-1>", press)
        cv.bind("<B1-Motion>", move)
        cv.bind("<ButtonRelease-1>", release)
        cv.bind("<Motion>", lambda e: hover(e.x) if not S["drag"] else None)
        cv.bind("<Leave>", lambda e: cv.delete("hov"))
        for v in (tkvars[KA], tkvars[KB]) + ((tkvars["more"],) if MORE else ()):
            v.trace_add("write", track)
        if cfg.get("logos") and "area" in tkvars:  # the logo boxes are drawn on the strip, so redraw when they change
            tkvars["area"].trace_add("write", lambda *_: redraw())
            tkvars["effect"].trace_add("write", lambda *_: redraw())

        if MORE:
            def typing():
                try:
                    return top_.focus_get().winfo_class() in ("TEntry", "Entry", "TCombobox", "Combobox", "Text", "TSpinbox")
                except (KeyError, AttributeError, tk.TclError):
                    return False

            def key_time():
                if play.get("hold") is not None:
                    return play["hold"]
                return t_of(S["mx"]) if S.get("mx") is not None else None

            def mark(which):
                t = key_time()
                if t is None or S["dur"] <= 0:
                    return
                prev = snap()
                s_, e_ = times()
                if which == "a":
                    tkvars[KA].set(fmt_ms(min(t, max(0.0, e_ - 0.1))))
                else:
                    t = max(t, s_ + 0.1)
                    tkvars[KB].set("" if t >= S["dur"] - 0.05 else fmt_ms(t))
                push(prev)

            def nudge(sign, e):
                if S["dur"] <= 0:
                    return
                step = (1.0 if (e.state & 1) else 0.04) * sign
                prev = snap()
                s_, e_ = times()
                if st.get("focus") == "end":
                    t = min(max(e_ + step, s_ + 0.1), S["dur"])
                    tkvars[KB].set("" if t >= S["dur"] - 0.05 else fmt_ms(t))
                else:
                    tkvars[KA].set(fmt_ms(min(max(s_ + step, 0.0), max(0.0, e_ - 0.1))))
                push(prev)

            def guarded(fn):
                def h(e):
                    try:
                        fc_ = top_.focus_get().winfo_class()
                    except (KeyError, AttributeError, tk.TclError):
                        fc_ = ""
                    if typing() or fc_ in ("Treeview", "TScale", "Scale", "TButton", "Button"):
                        return None  # those widgets use these keys themselves
                    fn(e)
                    return "break"
                return h
            top_.bind("<Key-i>", guarded(lambda e: mark("a")), add="+")
            top_.bind("<Key-o>", guarded(lambda e: mark("b")), add="+")
            top_.bind("<Key-n>", guarded(lambda e: add_section()), add="+")
            top_.bind("<Key-space>", guarded(lambda e: pause_or_resume() if (play["proc"] is not None or play.get("hold") is not None) else play_sel()), add="+")
            top_.bind("<Left>", guarded(lambda e: nudge(-1, e)), add="+")
            top_.bind("<Right>", guarded(lambda e: nudge(1, e)), add="+")
            top_.bind("<Control-z>", lambda e: (undo(), "break")[1], add="+")
            top_.bind("<Control-y>", lambda e: (redo(), "break")[1], add="+")

        def install(png, dur, sw, sh):
            if not alive():
                return
            try:
                S["img"] = tk.PhotoImage(file=png)
            except tk.TclError:
                S["img"] = None
            if S["img"] is None:
                S["msg"] = "No film strip for this file"
            else:
                S.update(dur=dur, sw=sw, th=sh)
                S["prev"] = times()
                cv.configure(width=sw + 2 * PAD, height=RULER + sh + 6 + XTRA)
                if holder is not None:
                    holder.configure(height=RULER + sh + 12 + XTRA)
            redraw()

        def work():
            png, sw, sh, dur = None, 0, 0, 0.0
            try:
                src = cur_src()
                if src:
                    inf = probe(src)
                    dur = float(inf["dur"] or 0)
                    S["vw"], S["vh"] = int(inf["w"] or 16), int(inf["h"] or 9)
                    if cfg.get("audio"):
                        png, sw, sh = make_wave(src, dur, pw - 2 * PAD)
                    else:
                        png, sw, sh = make_strip(src, dur, int(inf["w"] or 0), int(inf["h"] or 0), cw=pw - 2 * PAD)
            except Exception as e:  # noqa: BLE001
                write_log(f"film strip failed: {e!r}")
            if png:
                q_.put(("call", lambda: install(png, dur, sw, sh)))
            else:
                def fail():
                    S["msg"] = "No film strip for this file"
                    redraw()
                q_.put(("call", fail))
        redraw()
        threading.Thread(target=work, daemon=True).start()

        # Window stretched: re-tile the strip for the new width (cached per width).
        def resize_strip(new_pw, th=None):
            S["wpw"], S["wth"] = new_pw, (th or 64)
            S["tok"] = S.get("tok", 0) + 1
            tok = S["tok"]

            def w2():
                png, sw, sh, dur = None, 0, 0, 0.0
                try:
                    src = cur_src()
                    if src:
                        inf = probe(src)
                        dur = float(inf["dur"] or 0)
                        if cfg.get("audio"):
                            v0_, v1_ = view()
                            zoomed = v1_ - v0_ < dur - 0.05
                            png, sw, sh = make_wave(src, dur, new_pw - 2 * PAD, th or 64, v0_, (v1_ - v0_) if zoomed else None)
                        else:
                            png, sw, sh = make_strip(src, dur, int(inf["w"] or 0), int(inf["h"] or 0), cw=new_pw - 2 * PAD)
                except Exception as e:  # noqa: BLE001
                    write_log(f"film strip resize failed: {e!r}")
                if png:
                    q_.put(("call", lambda: install(png, dur, sw, sh) if tok == S["tok"] else None))
            threading.Thread(target=w2, daemon=True).start()
        st["resize_strip"] = resize_strip

    # Clip timeline for Join clips / Join with crossfade: every clip as a block, in order, with its first
    #  frame, name and length (block width = length). Drag a block left or right to change the order; the
    #  list in the window is re-ordered to match. A clip that comes from the Input box is locked in first
    #  place. Crossfade shows the overlap marks and the shortened total.
    def attach_timeline(top_, box, spec, getters, tkvars, st, pw, tmpd):
        lb = getattr(top_, "om_files_lb", None)
        if lb is None:
            return
        H, THUMB = 92, (80, 45)
        T = {"w": pw, "clips": [], "locked": 0, "info": {}, "imgs": {}, "drag": None, "mx": 0, "gen": 0}
        cv = tk.Canvas(box, width=pw, height=H, highlightthickness=0, bg=pal()["log_bg"], cursor="hand2")
        cv.pack(pady=(0, 6))
        hint = ttk.Label(box, text="Drag a clip left or right to change the order.", style="Muted.TLabel")
        hint.pack(anchor="w")

        def alive():
            try:
                return bool(cv.winfo_exists())
            except tk.TclError:
                return False

        def clips_now():
            extras = list(lb.get(0, "end"))
            try:
                files, opts2, err = resolve_files(spec, {"files": extras}, path_var.get().strip().strip('"'), current_multi())
            except Exception:  # noqa: BLE001
                return extras, 0
            if err or not files:
                return extras, 0
            allc = list(files) + list(opts2.get("files", []))
            return allc, max(0, len(allc) - len(extras))

        def trlen():
            try:
                return max(0.0, float(str(tkvars["tr"].get()).strip() or 0)) if "tr" in tkvars else 0.0
            except ValueError:
                return 0.0

        def layout():
            W = T["w"] - 8
            durs = [max(0.1, T["info"].get(c, (0.0,))[0] or 1.0) for c in T["clips"]]
            tot = sum(durs) or 1.0
            ws = [max(54.0, d / tot * W) for d in durs]
            sc = min(1.0, W / (sum(ws) or 1.0))
            ws = [w * sc for w in ws]
            xs, x = [], 4.0
            for w in ws:
                xs.append(x)
                x += w
            return xs, ws, durs

        def clock(t):
            t = int(round(t))
            return f"{t // 3600}:{t // 60 % 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60}:{t % 60:02d}"

        def redraw():
            if not alive():
                return
            pl = pal()
            cv.delete("all")
            cv.configure(bg=pl["log_bg"], width=T["w"])
            if not T["clips"]:
                cv.create_text(T["w"] // 2, H // 2, text="Add clips to see the timeline", fill=pl["muted"])
                return
            xs, ws, durs = layout()
            drag = T["drag"]
            order = list(range(len(T["clips"])))
            for i in order:
                x0, w = xs[i], ws[i]
                if drag is not None and i == drag:
                    continue
                draw_block(i, x0, w, durs[i], pl, 0)
            if drag is not None:
                draw_block(drag, T["mx"] - ws[drag] / 2, ws[drag], durs[drag], pl, 1)
                ins = insert_index(xs, ws)
                ix = xs[ins] if ins < len(xs) else xs[-1] + ws[-1]
                cv.create_line(ix, 2, ix, H - 2, fill=BRAND_GOLD, width=3)
            total = sum(T["info"].get(c, (0.0,))[0] or 0.0 for c in T["clips"])
            tr = trlen() if spec["id"] == "crossfade" else 0.0
            if tr and len(T["clips"]) > 1:
                total = max(0.0, total - tr * (len(T["clips"]) - 1))
            hint.configure(text=f"{len(T['clips'])} clips, about {clock(total)} in total" + (" (after the crossfades)" if tr else "")
                           + "  -  drag a clip to change the order")

        def draw_block(i, x0, w, dur, pl, lifted):
            c = T["clips"][i]
            locked = i < T["locked"]
            y0, y1 = (2 if lifted else 6), H - 4
            fill = "#3a5f8f" if lifted else ("#2b3f5c" if i % 2 == 0 else "#35506f")
            cv.create_rectangle(x0 + 1, y0, x0 + w - 1, y1, fill=fill, outline=BRAND_GOLD if locked else "#6f8fb8", width=2 if locked else 1)
            img = T["imgs"].get(c)
            if img is not None and w >= 92:
                cv.create_image(x0 + 6, y0 + 5, image=img, anchor="nw")
            name = Path(c).name
            maxc = max(4, int((w - 8) / 7))
            if len(name) > maxc:
                name = name[:maxc - 1] + "…"
            d = T["info"].get(c, (0.0,))[0]
            cv.create_text(x0 + 6, y1 - 22, text=name, anchor="w", fill="#ffffff", font=("TkDefaultFont", 9, "bold"))
            cv.create_text(x0 + 6, y1 - 8, text=(clock(d) if d else "…") + ("  (Input box)" if locked and w > 120 else ""), anchor="w", fill="#c8d6ea", font=("TkDefaultFont", 8))
            if spec["id"] == "crossfade" and i > 0 and not lifted:
                cv.create_text(x0, y0 + 8, text="✕", fill=BRAND_GOLD, font=("TkDefaultFont", 10, "bold"))

        def insert_index(xs, ws):
            """Where the dragged block would land (a position among the movable clips)."""
            mx = T["mx"]
            idx = len(xs)
            for j in range(len(xs)):
                if j == T["drag"] or j < T["locked"]:
                    continue
                if mx < xs[j] + ws[j] / 2:
                    idx = j
                    break
            return max(idx, T["locked"])

        def press(e):
            if not T["clips"]:
                return
            xs, ws, _ = layout()
            for i in range(len(xs)):
                if xs[i] <= e.x <= xs[i] + ws[i] and i >= T["locked"]:
                    T["drag"], T["mx"] = i, e.x
                    redraw()
                    return

        def move(e):
            if T["drag"] is not None:
                T["mx"] = e.x
                redraw()

        def release(e):
            i = T["drag"]
            if i is None:
                return
            xs, ws, _ = layout()
            T["mx"] = e.x
            ins = insert_index(xs, ws)
            T["drag"] = None
            new = list(T["clips"])
            item = new.pop(i)
            ins = ins - 1 if ins > i else ins
            new.insert(max(T["locked"], ins), item)
            if new != T["clips"]:
                extras = new[T["locked"]:]
                lb.delete(0, "end")
                for f in extras:
                    lb.insert("end", f)
                top_.event_generate("<<FilesChanged>>")
            else:
                redraw()

        cv.bind("<ButtonPress-1>", press)
        cv.bind("<B1-Motion>", move)
        cv.bind("<ButtonRelease-1>", release)

        def info_worker(clips, gen):
            for c in clips:
                if T["gen"] != gen:
                    return
                if c in T["info"] and c in T["imgs"]:
                    continue
                try:
                    d = float(probe(c)["dur"] or 0)
                except Exception:  # noqa: BLE001
                    d = 0.0
                png = os.path.join(tmpd, f"tl_{abs(hash(c))}.png")
                ok = os.path.exists(png) or grab_frame(c, min(1.0, d / 2) if d else 0, png, box=THUMB)

                def apply(c=c, d=d, png=png, ok=ok):
                    if not alive():
                        return
                    T["info"][c] = (d,)
                    if ok:
                        try:
                            T["imgs"][c] = tk.PhotoImage(file=png)
                        except tk.TclError:
                            pass
                    redraw()
                q.put(("call", apply))

        def refresh(*_):
            if not alive():
                return
            T["clips"], T["locked"] = clips_now()
            T["gen"] += 1
            redraw()
            threading.Thread(target=info_worker, args=(list(T["clips"]), T["gen"]), daemon=True).start()

        def resize_tl(new_pw):
            T["w"] = new_pw
            redraw()
        st["resize_tl"] = resize_tl
        if "tr" in tkvars:
            tkvars["tr"].trace_add("write", lambda *_: redraw())
        top_.bind("<<FilesChanged>>", refresh, add="+")
        refresh()

    # Live preview panel inside the dialog: fixed-size picture holders (so the window
    #  never jumps), 600 ms debounce after any change, then a worker renders frames
    #  with grab_frame/preview_frame. Shows Before/After pairs for most filters,
    #  start/end frames for Trim, and the cropped result for Crop. Images are
    #  subsampled with tk PhotoImage to fit.
    # Interactive crop box for the Crop window: the full frame with a draggable box. Drag inside to move it, drag a
    #  square to resize it, use the mouse wheel to grow / shrink it. It reads and writes the Width / Height / X / Y
    #  boxes, so the sliders and typed values stay in step with it.
    def crop_editor(hold, tkvars):
        cv = tk.Canvas(hold, highlightthickness=0, bd=0, bg="#101010", cursor="fleur")
        S = {"img": None, "W": 0, "H": 0, "s": 1.0, "ox": 0, "oy": 0, "drag": None}
        lock = tk.BooleanVar(value=False)
        MIN = 16

        def read_rect():
            W, H = S["W"], S["H"]
            if not W or not H:
                return None
            e = {"iw": W, "ih": H, "in_w": W, "in_h": H}
            try:
                w = eval_expr(tkvars["w"].get(), e)
                h = eval_expr(tkvars["h"].get(), e)
                if w is None or h is None:
                    return None
                e["ow"], e["oh"] = w, h
                x = eval_expr(tkvars["x"].get(), e)
                y = eval_expr(tkvars["y"].get(), e)
            except (KeyError, tk.TclError):
                return None
            if x is None or y is None:
                return None
            w, h = min(max(2.0, w), W), min(max(2.0, h), H)
            return min(max(0.0, x), W - w), min(max(0.0, y), H - h), w, h

        # Write a new box into the four text boxes (whole, even numbers inside the picture); sliders and preview follow.
        def put(x, y, w, h):
            W, H = S["W"], S["H"]
            w, h = int(round(min(max(MIN, w), W) / 2.0) * 2), int(round(min(max(MIN, h), H) / 2.0) * 2)
            x, y = int(round(min(max(0, x), W - w) / 2.0) * 2), int(round(min(max(0, y), H - h) / 2.0) * 2)
            for k, v in (("w", w), ("h", h), ("x", x), ("y", y)):
                if tkvars[k].get() != str(v):
                    tkvars[k].set(str(v))
            draw()

        def handles(X1, Y1, X2, Y2):
            mx, my = (X1 + X2) / 2, (Y1 + Y2) / 2
            return [("nw", X1, Y1), ("ne", X2, Y1), ("se", X2, Y2), ("sw", X1, Y2), ("n", mx, Y1), ("e", X2, my), ("s", mx, Y2), ("w", X1, my)]

        def screen_rect():
            r = read_rect()
            if r is None:
                return None
            x, y, w, h = r
            s, ox, oy = S["s"], S["ox"], S["oy"]
            return ox + x * s, oy + y * s, ox + (x + w) * s, oy + (y + h) * s

        def draw(*_):
            try:
                cv.delete("all")
                img = S["img"]
                if img is None:
                    cv.create_text(10, 10, anchor="nw", text="loading…", fill="#9aa7b4")
                    return
                ox, oy, iw_, ih_ = S["ox"], S["oy"], img.width(), img.height()
                cv.create_image(ox, oy, image=img, anchor="nw")
                sr = screen_rect()
                if sr is None:
                    return
                X1, Y1, X2, Y2 = sr
                for b in ((ox, oy, ox + iw_, Y1), (ox, Y2, ox + iw_, oy + ih_), (ox, Y1, X1, Y2), (X2, Y1, ox + iw_, Y2)):
                    cv.create_rectangle(*b, fill="#000000", stipple="gray50", outline="")
                for k in (1, 2):
                    cv.create_line(X1 + (X2 - X1) * k / 3, Y1, X1 + (X2 - X1) * k / 3, Y2, fill="#ffffff", dash=(2, 4))
                    cv.create_line(X1, Y1 + (Y2 - Y1) * k / 3, X2, Y1 + (Y2 - Y1) * k / 3, fill="#ffffff", dash=(2, 4))
                cv.create_rectangle(X1, Y1, X2, Y2, outline=GOLD, width=2)
                for _n, px, py in handles(X1, Y1, X2, Y2):
                    cv.create_rectangle(px - 5, py - 5, px + 5, py + 5, fill=GOLD, outline="#1a1405")
                r = read_rect()
                cv.create_text(X1 + 8, Y1 + 6, anchor="nw", text=f"{int(r[2])} x {int(r[3])}", fill="#ffffff", font=f_small)
            except tk.TclError:
                pass

        def layout(*_):
            img = S["img"]
            if img is not None:
                S["ox"] = max(0, (cv.winfo_width() - img.width()) // 2)
                S["oy"] = max(0, (cv.winfo_height() - img.height()) // 2)
            draw()

        # Called with the full-frame picture and the video's real size (pixels) whenever the preview refreshes.
        def set_image(path, wh):
            try:
                img = tk.PhotoImage(file=path) if path else None
            except tk.TclError:
                img = None
            S["img"] = img
            if wh and wh[0] and wh[1] and img is not None:
                S["W"], S["H"] = wh
                S["s"] = img.width() / float(wh[0])
            layout()

        def hit(ex, ey):
            sr = screen_rect()
            if sr is None:
                return None
            X1, Y1, X2, Y2 = sr
            for nm, px, py in handles(X1, Y1, X2, Y2):
                if abs(ex - px) <= 9 and abs(ey - py) <= 9:
                    return nm
            return "move" if (X1 <= ex <= X2 and Y1 <= ey <= Y2) else "out"

        CUR = {"nw": "size_nw_se", "se": "size_nw_se", "ne": "size_ne_sw", "sw": "size_ne_sw", "n": "sb_v_double_arrow",
               "s": "sb_v_double_arrow", "e": "sb_h_double_arrow", "w": "sb_h_double_arrow", "move": "fleur", "out": "crosshair"}

        def on_move(e):
            if S["drag"] is None:
                try:
                    cv.configure(cursor=CUR.get(hit(e.x, e.y) or "move", "fleur"))
                except tk.TclError:
                    pass

        def on_press(e):
            r = read_rect()
            if r is None or S["img"] is None:
                return
            mode = hit(e.x, e.y)
            if mode == "out":  # click outside the box: centre the box on that spot, then keep dragging it
                x, y, w, h = r
                put((e.x - S["ox"]) / S["s"] - w / 2, (e.y - S["oy"]) / S["s"] - h / 2, w, h)
                r = read_rect()
                mode = "move"
            S["drag"] = {"mode": mode, "x0": e.x, "y0": e.y, "r0": r}

        def on_drag(e):
            d = S["drag"]
            if not d:
                return
            s, W, H = S["s"], S["W"], S["H"]
            dx, dy = (e.x - d["x0"]) / s, (e.y - d["y0"]) / s
            x0, y0, w0, h0 = d["r0"]
            if d["mode"] == "move":
                put(min(max(0, x0 + dx), W - w0), min(max(0, y0 + dy), H - h0), w0, h0)
                return
            m = d["mode"]
            L, T, R, B = x0, y0, x0 + w0, y0 + h0
            if "w" in m:
                L = min(max(0, L + dx), R - MIN)
            if "e" in m:
                R = max(min(W, R + dx), L + MIN)
            if "n" in m:
                T = min(max(0, T + dy), B - MIN)
            if "s" in m:
                B = max(min(H, B + dy), T + MIN)
            if lock.get() and w0 and h0:
                ratio = w0 / h0
                if len(m) == 2:  # corner: width decides, height follows, the opposite corner stays put
                    nh = (R - L) / ratio
                    if "n" in m:
                        T = B - nh
                    else:
                        B = T + nh
                elif m in ("n", "s"):  # top/bottom edge: width follows, centred
                    nw = (B - T) * ratio
                    cx = x0 + w0 / 2
                    L, R = cx - nw / 2, cx + nw / 2
                else:  # left/right edge: height follows, centred
                    nh = (R - L) / ratio
                    cy = y0 + h0 / 2
                    T, B = cy - nh / 2, cy + nh / 2
                if L < 0 or T < 0 or R > W or B > H:
                    return  # would leave the picture: ignore this step
            put(L, T, R - L, B - T)

        def on_release(_e):
            S["drag"] = None

        def on_wheel(e):
            r = read_rect()
            if r is None:
                return
            x, y, w, h = r
            f = 0.94 if e.delta > 0 else 1 / 0.94
            k = min(f, S["W"] / w, S["H"] / h)  # never bigger than the picture
            nw, nh = w * k, h * k
            put(x + (w - nw) / 2, y + (h - nh) / 2, nw, nh)

        cv.bind("<Motion>", on_move)
        cv.bind("<ButtonPress-1>", on_press)
        cv.bind("<B1-Motion>", on_drag)
        cv.bind("<ButtonRelease-1>", on_release)
        cv.bind("<MouseWheel>", on_wheel)
        cv.bind("<Configure>", layout)
        for v in tkvars.values():
            v.trace_add("write", lambda *a: draw())
        return {"canvas": cv, "set_image": set_image, "lock": lock, "draw": draw}

    # ---- Zoom & Pan editor: the whole picture with a gold box (what you keep) at the playhead's moment, plus a timeline with a Zoom lane and a
    #  Pan lane. Mouse wheel on the picture = zoom, drag = move the box (each writes / updates a marker at the playhead). Markers can be slid
    #  along the lanes, picked to change their speed style or value, and removed. Everything is stored in the "markers" text box.
    def zoompan_editor(top_, box, hold, tkvars, pos_var, st, dim, later, before=None, result_lab=None, note=None, src_fn=None):
        cv = tk.Canvas(hold, highlightthickness=0, bd=0, bg="#101010", cursor="fleur")
        cv.place(x=0, y=0, relwidth=1, relheight=1)
        S = {"img": None, "ox": 0, "oy": 0, "drag": None, "sel": None, "tdrag": None, "busy": False}
        TL_H, PADL, PADR, TOL = 110, 62, 30, 0.05
        ZY, PY = (24, 62), (66, 104)
        BLUE = "#4fc3f7"
        tl = tk.Canvas(box, width=max(300, dim["w"] - 30), height=TL_H, highlightthickness=0, bd=0, bg="#151515")
        ef = ttk.Frame(box)
        if before is not None:
            tl.pack(fill="x", padx=(0, 14), pady=(4, 0), before=before)
            ef.pack(fill="x", before=before)
        else:
            tl.pack(fill="x", padx=(0, 14), pady=(4, 0))
            ef.pack(fill="x")

        def keys():
            try:
                return parse_zoompan(tkvars["keys"].get())
            except ValueError:
                return None

        def put(zk, pk):
            tkvars["keys"].set(format_zoompan(zk, pk))

        def dur():
            try:
                return float(st.get("dur_") or 0)
            except (TypeError, ValueError):
                return 0.0

        def cur_t():
            try:
                f = min(max(0.0, float(pos_var.get())), 1.0)
            except (tk.TclError, ValueError):
                f = 0.0
            return f * dur()

        def set_t(t, fire=True):
            d = dur()
            if d > 0:
                pos_var.set(min(max(0.0, t / d), 1.0))
                if fire:
                    later()

        def out_aspect(iw, ih):
            m = re.match(r"\s*(\d+)\s*x\s*(\d+)", tkvars["size"].get() if "size" in tkvars else "")
            return (int(m.group(1)), int(m.group(2))) if m else (iw, ih)

        def window_now():
            img, kz = S["img"], keys()
            if img is None or kz is None:
                return None
            iw, ih = img.width(), img.height()
            ow, oh = out_aspect(iw, ih)
            t = cur_t()
            px, py = zp_pan_at(kz[1], t)
            return zp_window(iw, ih, ow, oh, zp_zoom_at(kz[0], t), px, py), (iw, ih), zp_zoom_at(kz[0], t)

        # --- change markers (lists so they can be edited, then written back as text)
        def lists():
            kz = keys()
            if kz is None:
                return None
            return [list(k) for k in kz[0]], [list(k) for k in kz[1]]

        def upsert(lane, t, vals):
            ls = lists()
            if ls is None:
                return
            zk, pk = ls
            L = zk if lane == "Z" else pk
            before_vals = (zp_zoom_at(zk, t),) if lane == "Z" else zp_pan_at(pk, t)
            hit = next((k for k in L if abs(k[0] - t) <= TOL), None)
            if hit is None:
                if not L and t > TOL:  # first marker of a lane: also keep the starting look until it
                    L.append([0.0] + list(before_vals) + ["Smooth"])
                hit = [round(t, 2)] + list(vals) + ["Smooth"]
                L.append(hit)
            else:
                hit[1:1 + len(vals)] = list(vals)
            L.sort(key=lambda k: k[0])
            S["sel"] = (lane, round(hit[0], 2))
            put(zk, pk)

        def sel_marker(ls=None):
            if not S["sel"]:
                return None, None
            ls = ls or lists()
            if ls is None:
                return None, None
            lane, t0 = S["sel"]
            for k in (ls[0] if lane == "Z" else ls[1]):
                if abs(k[0] - t0) < 0.006:
                    return lane, k
            return None, None

        def remove_sel(*_):
            ls = lists()
            lane, k = sel_marker(ls)
            if k is None:
                return
            (ls[0] if lane == "Z" else ls[1]).remove(k)
            S["sel"] = None
            put(*ls)

        def clear_all():
            S["sel"] = None
            tkvars["keys"].set("")

        # --- the picture with the box
        def draw_frame():
            try:
                cv.delete("all")
                img = S["img"]
                if img is None:
                    cv.create_text(10, 10, anchor="nw", text="loading…", fill="#9aa7b4")
                    return
                ox, oy = S["ox"], S["oy"]
                cv.create_image(ox, oy, image=img, anchor="nw")
                w = window_now()
                if w is None:
                    cv.create_text(ox + 8, oy + 6, anchor="nw", text="The markers box has something that cannot be read", fill="#ff8a80", font=f_small)
                    return
                (x0, y0, ww, hh), (iw, ih), z = w
                X1, Y1, X2, Y2 = ox + x0, oy + y0, ox + x0 + ww, oy + y0 + hh
                for b in ((ox, oy, ox + iw, Y1), (ox, Y2, ox + iw, oy + ih), (ox, Y1, X1, Y2), (X2, Y1, ox + iw, Y2)):
                    cv.create_rectangle(*b, fill="#000000", stipple="gray50", outline="")
                cv.create_rectangle(X1, Y1, X2, Y2, outline=GOLD, width=2)
                cv.create_text(X1 + 8, Y1 + 6, anchor="nw", text=f"x{z:.2f}", fill="#ffffff", font=f_small)
            except tk.TclError:
                pass

        def layout_frame(*_):
            img = S["img"]
            if img is not None:
                S["ox"] = max(0, (cv.winfo_width() - img.width()) // 2)
                S["oy"] = max(0, (cv.winfo_height() - img.height()) // 2)
            draw_frame()

        def set_image(path):
            try:
                S["img"] = tk.PhotoImage(file=path) if path else None
            except tk.TclError:
                S["img"] = None
            layout_frame()
            draw_timeline()

        def f_press(e):
            w = window_now()
            if w is None:
                return
            (x0, y0, ww, hh), _wh, _z = w
            S["drag"] = {"x": e.x, "y": e.y, "cx": x0 + ww / 2, "cy": y0 + hh / 2}

        def f_drag(e):
            d, w = S["drag"], window_now()
            if not d or w is None:
                return
            (x0, y0, ww, hh), (iw, ih), _z = w
            ncx = min(max(ww / 2, d["cx"] + e.x - d["x"]), iw - ww / 2)
            ncy = min(max(hh / 2, d["cy"] + e.y - d["y"]), ih - hh / 2)
            upsert("P", cur_t(), (round(ncx / iw * 100, 1), round(ncy / ih * 100, 1)))

        def f_release(_e):
            S["drag"] = None

        def f_wheel(e):
            w = window_now()
            if w is None:
                return
            z = w[2] * (1.12 if e.delta > 0 else 1 / 1.12)
            z = min(max(1.0, z), ZP_MAXZOOM)
            if abs(z - w[2]) > 1e-6:
                upsert("Z", cur_t(), (round(z, 3),))

        cv.bind("<ButtonPress-1>", f_press)
        cv.bind("<B1-Motion>", f_drag)
        cv.bind("<ButtonRelease-1>", f_release)
        cv.bind("<MouseWheel>", f_wheel)
        cv.bind("<Configure>", layout_frame)

        # --- the timeline
        def tl_w():
            w_ = tl.winfo_width()
            return w_ if w_ > 120 else dim["w"]

        def tx(t):
            return PADL + (tl_w() - PADL - PADR) * (t / (dur() or 1.0))

        def tt(x):
            return min(max(0.0, (x - PADL) / float(max(1, tl_w() - PADL - PADR)) * dur()), dur())

        def draw_timeline():
            try:
                tl.delete("all")
                d = dur()
                if d <= 0:
                    tl.create_text(10, 10, anchor="nw", text="loading…", fill="#9aa7b4", font=f_small)
                    return
                span = tl_w() - PADL - PADR
                step = next((s_ for s_ in (0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600) if span * s_ / d >= 56), 600)
                t_ = 0.0
                while t_ <= d + 1e-6:
                    x = tx(t_)
                    tl.create_line(x, 14, x, TL_H, fill="#262626")
                    tl.create_text(x + 3, 1, anchor="nw", text=(f"{int(t_ // 60)}:{int(t_ % 60):02d}" if step >= 1 else f"{t_:.1f}s"), fill="#9aa7b4", font=f_small)
                    t_ += step
                for nm, (y0, y1) in (("Zoom", ZY), ("Pan", PY)):
                    tl.create_rectangle(PADL, y0, tl_w() - PADR, y1, fill="#1d1d1d", outline="#2c2c2c")
                    tl.create_text(6, (y0 + y1) / 2, anchor="w", text=nm, fill="#cfd8dc", font=f_small)
                kz = keys()
                if kz is not None:
                    for lane, L, (y0, y1), col in (("Z", kz[0], ZY, GOLD), ("P", kz[1], PY, BLUE)):
                        cy = y0 + 13
                        if len(L) > 1:
                            tl.create_line(*[c_ for k in L for c_ in (tx(k[0]), cy)], fill=col, width=1)
                        for k in L:
                            x = tx(k[0])
                            on = S["sel"] == (lane, round(k[0], 2))
                            tl.create_polygon(x - 7, cy, x, cy - 7, x + 7, cy, x, cy + 7, fill=col, outline="#ffffff" if on else "#1a1a1a", width=2 if on else 1)
                            tl.create_text(x, y1 - 6, text=(f"x{k[1]:.2g}" if lane == "Z" else f"{k[1]:.0f},{k[2]:.0f}"), fill="#e0e0e0", font=f_small)
                x = tx(cur_t())
                tl.create_line(x, 0, x, TL_H, fill="#ff5252", width=2)
                tl.create_polygon(x - 5, 0, x + 5, 0, x, 8, fill="#ff5252", outline="")
            except tk.TclError:
                pass

        def hit_marker(ex, ey):
            kz = keys()
            if kz is None:
                return None, None
            for lane, L, (y0, y1) in (("Z", kz[0], ZY), ("P", kz[1], PY)):
                if y0 <= ey <= y1:
                    for k in L:
                        if abs(tx(k[0]) - ex) <= 9:
                            return lane, k
            return None, None

        def t_press(e):
            tl.focus_set()
            lane, k = hit_marker(e.x, e.y)
            if k is not None:
                S["sel"] = (lane, round(k[0], 2))
                S["tdrag"] = ["m", lane, round(k[0], 2)]
                set_t(k[0])
            else:
                S["tdrag"] = ["p"]
                if e.y > ZY[0] - 2:
                    S["sel"] = None
                set_t(tt(e.x))
            refresh()

        def t_drag(e):
            d = S["tdrag"]
            if not d:
                return
            if d[0] == "p":
                set_t(tt(e.x))
                refresh()
                return
            ls = lists()
            if ls is None:
                return
            L = ls[0] if d[1] == "Z" else ls[1]
            k = next((k_ for k_ in L if abs(k_[0] - d[2]) < 0.006), None)
            nt = round(tt(e.x), 2)
            if k is None or nt == d[2] or any(o_ is not k and abs(o_[0] - nt) < 0.01 for o_ in L):
                return
            k[0] = nt
            L.sort(key=lambda k_: k_[0])
            S["sel"] = (d[1], nt)
            d[2] = nt
            put(*ls)
            set_t(nt)

        def t_release(_e):
            S["tdrag"] = None

        def t_right(e):
            lane, k = hit_marker(e.x, e.y)
            if k is not None:
                S["sel"] = (lane, round(k[0], 2))
                remove_sel()

        tl.bind("<ButtonPress-1>", t_press)
        tl.bind("<B1-Motion>", t_drag)
        tl.bind("<ButtonRelease-1>", t_release)
        tl.bind("<Button-3>", t_right)
        tl.bind("<Button-2>", t_right)
        tl.bind("<Delete>", remove_sel)
        tl.bind("<BackSpace>", remove_sel)

        # --- buttons and the selected marker's values
        def add_zoom():
            kz = keys()
            if kz is not None:
                upsert("Z", cur_t(), (round(zp_zoom_at(kz[0], cur_t()), 3),))

        def add_pan():
            kz = keys()
            if kz is not None:
                px, py = zp_pan_at(kz[1], cur_t())
                upsert("P", cur_t(), (round(px, 1), round(py, 1)))
        r1 = ttk.Frame(ef)
        r1.pack(fill="x", pady=(4, 2))
        ttk.Button(r1, text="Zoom marker here", command=add_zoom).pack(side="left", padx=(0, 4))
        ttk.Button(r1, text="Pan marker here", command=add_pan).pack(side="left", padx=(0, 4))
        ttk.Button(r1, text="Remove marker", command=remove_sel).pack(side="left", padx=(0, 4))
        ttk.Button(r1, text="Clear all", command=clear_all).pack(side="left")
        r2 = ttk.Frame(ef)
        r2.pack(fill="x", pady=(2, 2))
        play_btn = ttk.Button(r2, text="\u25B6  Play preview", command=lambda: open_player())
        play_btn.pack(side="right")
        sel_lbl = ttk.Label(r2, text="Pick a marker on the timeline to change its speed or value.", style="Muted.TLabel")
        sel_lbl.pack(side="left", padx=(0, 8))
        ease_var, a_var, b_var = tk.StringVar(value=ZP_EASE[0]), tk.StringVar(), tk.StringVar()
        r3 = ttk.Frame(ef)
        r3.pack(fill="x", pady=(0, 2))
        ttk.Label(r3, text="Speed into it:", style="Muted.TLabel").pack(side="left", padx=(0, 4))
        ease_cb = ttk.Combobox(r3, textvariable=ease_var, values=ZP_EASE, state="readonly", width=11)
        ease_cb.pack(side="left", padx=(0, 10))
        a_lbl = ttk.Label(r3, text="Zoom x", style="Muted.TLabel")
        a_lbl.pack(side="left", padx=(0, 4))
        a_ent = ttk.Entry(r3, textvariable=a_var, width=7)
        a_ent.pack(side="left", padx=(0, 8))
        b_lbl = ttk.Label(r3, text="Down %", style="Muted.TLabel")
        b_ent = ttk.Entry(r3, textvariable=b_var, width=7)
        ttk.Label(ef, text="Scrub, then mouse wheel = zoom, drag = move the box. Right-click a marker to remove it.",
                  style="Muted.TLabel", wraplength=max(300, dim["w"] - 30), justify="left").pack(anchor="w", pady=(2, 0))

        def edit_ease(*_):
            if S["busy"]:
                return
            ls = lists()
            lane, k = sel_marker(ls)
            if k is not None and k[-1] != ease_var.get():
                k[-1] = ease_var.get()
                put(*ls)

        def edit_vals(*_):
            if S["busy"]:
                return
            ls = lists()
            lane, k = sel_marker(ls)
            if k is None:
                return
            try:
                if lane == "Z":
                    k[1] = min(max(1.0, float(a_var.get())), ZP_MAXZOOM)
                else:
                    k[1], k[2] = min(max(0.0, float(a_var.get())), 100.0), min(max(0.0, float(b_var.get())), 100.0)
            except ValueError:
                return
            put(*ls)
        ease_cb.bind("<<ComboboxSelected>>", edit_ease)
        for ent in (a_ent, b_ent):
            ent.bind("<Return>", lambda e: (edit_vals(), "break")[1])  # Enter applies the value; it must not also press Run
            ent.bind("<FocusOut>", edit_vals)

        def refresh_controls():
            S["busy"] = True
            try:
                lane, k = sel_marker()
                if k is None:
                    sel_lbl.configure(text="Pick a marker on the timeline to change its speed or value.")
                    for w_ in (ease_cb, a_ent, b_ent):
                        w_.state(["disabled"])
                    return
                for w_ in (ease_cb, a_ent, b_ent):
                    w_.state(["!disabled"])
                sel_lbl.configure(text=("Zoom" if lane == "Z" else "Pan") + f" marker at {int(k[0] // 60)}:{k[0] % 60:04.1f}")
                ease_var.set(k[-1])
                if lane == "Z":
                    a_lbl.configure(text="Zoom x")
                    a_var.set(f"{k[1]:.2f}")
                    b_lbl.pack_forget()
                    b_ent.pack_forget()
                else:
                    a_lbl.configure(text="Across %")
                    a_var.set(f"{k[1]:.1f}")
                    b_var.set(f"{k[2]:.1f}")
                    b_lbl.pack(side="left", padx=(0, 4))
                    b_ent.pack(side="left")
            finally:
                S["busy"] = False

        def refresh(*_):
            draw_frame()
            draw_timeline()
            refresh_controls()

        def resize(nw):
            try:
                tl.configure(width=max(300, nw - 30))
            except tk.TclError:
                return
            draw_timeline()
        tl.bind("<Configure>", lambda e: draw_timeline())
        tkvars["keys"].trace_add("write", refresh)
        if "size" in tkvars:
            tkvars["size"].trace_add("write", refresh)
        # --- live preview from a small in-memory copy of the video (no ffmpeg call per move), and the Play window
        P = {"px": None, "key": None, "img_r": None, "poll": None, "win": None}

        def active():
            px = P["px"]
            return px is not None and not px.failed and len(px.frames) > 0

        def fmt_t(t):
            return f"{int(t // 60)}:{t % 60:04.1f}"

        def result_ppm(t, maxw, maxh):
            """(ppm of the result at time t, ppm of the whole frame at that time) or None."""
            px, kz = P["px"], keys()
            if px is None or kz is None:
                return None
            import numpy as np
            import cv2
            fr = px.frame(t)
            if fr is None:
                return None
            res = zp_live_result(np, cv2, fr, kz[0], kz[1], t, tkvars["size"].get() if "size" in tkvars else "")
            return zp_ppm(cv2, res, maxw, maxh), fr

        def live(*_):
            if not active():
                return False
            px, t = P["px"], cur_t()
            try:
                if keys() is None:
                    return False
                import cv2
                size_t = tkvars["size"].get() if "size" in tkvars else ""
                cw_, ch_ = max(80, cv.winfo_width()), max(50, cv.winfo_height())
                key = (min(max(0, int(t * px.fps + 0.5)), len(px.frames) - 1), round(t, 3), tkvars["keys"].get(), size_t, cw_, ch_, px.done)
                if key == P["key"]:
                    return True
                got = result_ppm(t, dim["w"] - 10, dim["h"] - 5)
                if got is None:
                    return False
                ppm, fr = got
                S["img"] = tk.PhotoImage(data=zp_ppm(cv2, fr, cw_ - 4, ch_ - 4))
                P["img_r"] = tk.PhotoImage(data=ppm)
                if result_lab is not None:
                    result_lab.configure(image=P["img_r"], text="")
                if note is not None:
                    note.configure(text=f"Result at {fmt_t(t)}" + ("" if px.done else f"    (getting the preview ready: {int(px.progress() * 100)}%)"))
                P["key"] = key
                layout_frame()
                return True
            except (tk.TclError, ValueError, ImportError) as e:
                write_log(f"zoom and pan live preview: {e!r}")
                return False

        def poll():
            P["poll"] = None
            px = P["px"]
            if px is None or not top_.winfo_exists():
                return
            P["key"] = None
            live()
            if not px.done and not px.failed:
                P["poll"] = top_.after(700, poll)

        def start_proxy(src):
            if not src or (P["px"] is not None and P["px"].src == src):
                return
            if P["px"] is not None:
                P["px"].stop()
            P["px"] = ZPProxy(src)
            P["px"].start()
            P["poll"] = top_.after(500, poll)

        def open_player():
            if P["win"] is not None:
                try:
                    P["win"].deiconify()
                    P["win"].lift()
                    return
                except tk.TclError:
                    P["win"] = None
            if not active():
                if note is not None:
                    note.configure(text="The preview is still being prepared - try Play again in a moment.")
                return
            PL = {"playing": False, "t": cur_t(), "last": time.monotonic(), "after": None, "busy": False}
            w = tk.Toplevel(top_)
            P["win"] = w
            w.title("Zoom & Pan - preview")
            w.transient(top_)
            body = ttk.Frame(w, padding=10)
            body.pack(fill="both", expand=True)
            MW, MH = 720, 420
            stage = tk.Frame(body, width=MW, height=MH, bg="#101010")
            stage.pack()
            stage.pack_propagate(False)
            pic = tk.Label(stage, bg="#101010", bd=0)
            pic.pack(expand=True)
            ctr = ttk.Frame(body)
            ctr.pack(fill="x", pady=(8, 0))
            tvar = tk.DoubleVar(value=PL["t"])
            btn = ttk.Button(ctr, text="\u25B6  Play", width=10)
            btn.pack(side="left")
            ttk.Button(ctr, text="\u23EE", width=3, command=lambda: seek(0.0)).pack(side="left", padx=(4, 8))
            tlab = ttk.Label(ctr, text="", style="Muted.TLabel", width=16)
            sc = ttk.Scale(ctr, from_=0.0, to=max(0.1, dur()), variable=tvar, orient="horizontal", command=lambda v: seek(float(v), from_scale=True))
            loop_v, spd_v = tk.BooleanVar(value=False), tk.StringVar(value="1x")
            ttk.Checkbutton(ctr, text="Loop", variable=loop_v).pack(side="right")
            ttk.Combobox(ctr, textvariable=spd_v, values=["0.25x", "0.5x", "1x", "2x", "4x"], state="readonly", width=5).pack(side="right", padx=(0, 8))
            tlab.pack(side="left", padx=(0, 8))
            sc.pack(side="left", fill="x", expand=True, padx=(0, 10))
            ttk.Label(body, text="A rough, small copy so it plays smoothly. The saved video is full quality (and keeps its sound). "
                                 "You can keep editing the markers while this is open.", style="Muted.TLabel", wraplength=MW, justify="left").pack(anchor="w", pady=(6, 0))

            def draw(t):
                px = P["px"]
                try:
                    got = result_ppm(t, MW - 4, MH - 4)
                    if got is not None:
                        PL["img"] = tk.PhotoImage(data=got[0])
                        pic.configure(image=PL["img"])
                    tlab.configure(text=f"{fmt_t(t)} / {fmt_t(dur())}" + ("" if (px is None or px.done) else "  ..."))
                    PL["busy"] = True
                    tvar.set(t)
                    PL["busy"] = False
                    set_t(t, fire=False)  # the red line on the main timeline follows
                except tk.TclError:
                    pass

            def tick():
                PL["after"] = None
                if not w.winfo_exists():
                    return
                now = time.monotonic()
                if PL["playing"]:
                    try:
                        sp = float(spd_v.get().rstrip("x"))
                    except ValueError:
                        sp = 1.0
                    t = PL["t"] + (now - PL["last"]) * sp
                    if t >= dur():
                        if loop_v.get():
                            t = 0.0
                        else:
                            t = dur()
                            set_play(False)
                    PL["t"] = t
                PL["last"] = now
                draw(PL["t"])
                if PL["playing"]:
                    PL["after"] = w.after(40, tick)

            def set_play(on):
                PL["playing"] = on
                PL["last"] = time.monotonic()
                btn.configure(text="\u23F8  Pause" if on else "\u25B6  Play")
                if on:
                    if dur() > 0 and PL["t"] >= dur() - 0.05:
                        PL["t"] = 0.0
                    if PL["after"] is None:
                        PL["after"] = w.after(1, tick)

            def seek(t, from_scale=False):
                if from_scale and PL["busy"]:
                    return
                PL["t"] = min(max(0.0, t), dur())
                PL["last"] = time.monotonic()
                if not PL["playing"]:
                    draw(PL["t"])

            def redraw_after_edit(*_):
                if P["win"] is not None and w.winfo_exists() and not PL["playing"]:
                    draw(PL["t"])

            def close():
                PL["playing"] = False
                if PL["after"]:
                    try:
                        w.after_cancel(PL["after"])
                    except tk.TclError:
                        pass
                P["win"] = None
                try:
                    w.destroy()
                except tk.TclError:
                    pass
            btn.configure(command=lambda: set_play(not PL["playing"]))
            w.protocol("WM_DELETE_WINDOW", close)
            w.bind("<space>", lambda e: set_play(not PL["playing"]))
            for nm in ("keys", "size"):
                if nm in tkvars:
                    tkvars[nm].trace_add("write", redraw_after_edit)
            try:
                w.update_idletasks()
                x = top_.winfo_rootx() + top_.winfo_width() + 8
                if x + w.winfo_reqwidth() > w.winfo_screenwidth():
                    x = max(0, w.winfo_screenwidth() - w.winfo_reqwidth() - 8)
                w.geometry(f"+{x}+{max(0, top_.winfo_rooty())}")
            except tk.TclError:
                pass
            draw(PL["t"])
            set_play(True)

        def on_destroy(e):
            if e.widget is top_ and P["px"] is not None:
                P["px"].stop()
        top_.bind("<Destroy>", on_destroy, add="+")

        pos_var.trace_add("write", lambda *a: (live() or draw_frame(), draw_timeline()))
        refresh()
        return {"set_image": set_image, "refresh": refresh, "resize": resize, "live": live, "active": active, "start_proxy": start_proxy}

    # A small pop-out player used by Blur: plays the in-memory copy through render(t) (no sound). The main timeline follows it.
    def open_play_window(top_, P, render, dur_fn, t0, set_t, watch_vars, title, hint):
        if P.get("win") is not None:
            try:
                P["win"].deiconify()
                P["win"].lift()
                return
            except tk.TclError:
                P["win"] = None
        PL = {"playing": False, "t": t0, "last": time.monotonic(), "after": None, "busy": False}
        w = tk.Toplevel(top_)
        P["win"] = w
        w.title(title)
        w.transient(top_)
        body = ttk.Frame(w, padding=10)
        body.pack(fill="both", expand=True)
        MW, MH = 720, 420
        stage = tk.Frame(body, width=MW, height=MH, bg="#101010")
        stage.pack()
        stage.pack_propagate(False)
        pic = tk.Label(stage, bg="#101010", bd=0)
        pic.pack(expand=True)
        ctr = ttk.Frame(body)
        ctr.pack(fill="x", pady=(8, 0))
        tvar = tk.DoubleVar(value=t0)
        btn = ttk.Button(ctr, text="▶  Play", width=10)
        btn.pack(side="left")
        ttk.Button(ctr, text="⏮", width=3, command=lambda: seek(0.0)).pack(side="left", padx=(4, 8))
        tlab = ttk.Label(ctr, text="", style="Muted.TLabel", width=16)
        sc = ttk.Scale(ctr, from_=0.0, to=max(0.1, dur_fn()), variable=tvar, orient="horizontal", command=lambda v: seek(float(v), from_scale=True))
        loop_v, spd_v = tk.BooleanVar(value=False), tk.StringVar(value="1x")
        ttk.Checkbutton(ctr, text="Loop", variable=loop_v).pack(side="right")
        ttk.Combobox(ctr, textvariable=spd_v, values=["0.25x", "0.5x", "1x", "2x", "4x"], state="readonly", width=5).pack(side="right", padx=(0, 8))
        tlab.pack(side="left", padx=(0, 8))
        sc.pack(side="left", fill="x", expand=True, padx=(0, 10))
        ttk.Label(body, text=hint, style="Muted.TLabel", wraplength=MW, justify="left").pack(anchor="w", pady=(6, 0))

        def fmt(t):
            return f"{int(t // 60)}:{t % 60:04.1f}"

        def draw(t):
            try:
                ppm = render(t, MW - 4, MH - 4)
                if ppm is not None:
                    PL["img"] = tk.PhotoImage(data=ppm)
                    pic.configure(image=PL["img"])
                tlab.configure(text=f"{fmt(t)} / {fmt(dur_fn())}")
                PL["busy"] = True
                tvar.set(t)
                PL["busy"] = False
                set_t(t, fire=False)
            except tk.TclError:
                pass

        def tick():
            PL["after"] = None
            if not w.winfo_exists():
                return
            now = time.monotonic()
            if PL["playing"]:
                try:
                    sp = float(spd_v.get().rstrip("x"))
                except ValueError:
                    sp = 1.0
                t = PL["t"] + (now - PL["last"]) * sp
                if t >= dur_fn():
                    if loop_v.get():
                        t = 0.0
                    else:
                        t = dur_fn()
                        set_play(False)
                PL["t"] = t
            PL["last"] = now
            draw(PL["t"])
            if PL["playing"]:
                PL["after"] = w.after(40, tick)

        def set_play(on):
            PL["playing"] = on
            PL["last"] = time.monotonic()
            btn.configure(text="⏸  Pause" if on else "▶  Play")
            if on:
                if dur_fn() > 0 and PL["t"] >= dur_fn() - 0.05:
                    PL["t"] = 0.0
                if PL["after"] is None:
                    PL["after"] = w.after(1, tick)

        def seek(t, from_scale=False):
            if from_scale and PL["busy"]:
                return
            PL["t"] = min(max(0.0, t), dur_fn())
            PL["last"] = time.monotonic()
            if not PL["playing"]:
                draw(PL["t"])

        def redraw(*_):
            if P.get("win") is not None and w.winfo_exists() and not PL["playing"]:
                draw(PL["t"])

        def close():
            PL["playing"] = False
            if PL["after"]:
                try:
                    w.after_cancel(PL["after"])
                except tk.TclError:
                    pass
            P["win"] = None
            try:
                w.destroy()
            except tk.TclError:
                pass
        btn.configure(command=lambda: set_play(not PL["playing"]))
        w.protocol("WM_DELETE_WINDOW", close)
        w.bind("<space>", lambda e: set_play(not PL["playing"]))
        for v_ in watch_vars:
            v_.trace_add("write", redraw)
        try:
            w.update_idletasks()
            x = top_.winfo_rootx() + top_.winfo_width() + 8
            if x + w.winfo_reqwidth() > w.winfo_screenwidth():
                x = max(0, w.winfo_screenwidth() - w.winfo_reqwidth() - 8)
            w.geometry(f"+{x}+{max(0, top_.winfo_rooty())}")
        except tk.TclError:
            pass
        draw(PL["t"])
        set_play(True)

    # Blur editor: draw shapes on the picture (rectangle, circle/oval, freehand), see the real result at once from the in-memory copy,
    #  and set where each shape starts and ends on a film strip along the bottom. Shapes live in the "shapes" text box (see parse_blurshapes).
    def blur_editor(top_, box, sbox, hold, tkvars, pos_var, st, dim, later, before=None, result_lab=None, note=None, src_fn=None):
        cv = tk.Canvas(hold, highlightthickness=0, bd=0, bg="#101010", cursor="crosshair")
        cv.place(x=0, y=0, relwidth=1, relheight=1)
        S = {"img": None, "ox": 0, "oy": 0, "sel": None, "drag": None, "busy": False, "thumbs": [], "tkey": None, "sdrag": None}
        PADL, PADR, RULER_Y, LANE0, LANE_H, TH = 10, 10, 50, 66, 18, 44
        CYAN = "#4fc3f7"
        tool = tk.StringVar(value="R")
        ef = ttk.Frame(sbox)
        ef.pack(fill="x")
        tl = tk.Canvas(sbox, width=560, height=100, highlightthickness=0, bd=0, bg="#151515")
        tl.pack(fill="x", pady=(6, 0))

        def shapes():
            try:
                return parse_blurshapes(tkvars["shapes"].get())
            except ValueError:
                return None

        def put(sh):
            tkvars["shapes"].set(format_blurshapes(sh))

        def dur():
            try:
                return float(st.get("dur_") or 0)
            except (TypeError, ValueError):
                return 0.0

        def cur_t():
            try:
                f = min(max(0.0, float(pos_var.get())), 1.0)
            except (tk.TclError, ValueError):
                f = 0.0
            return f * dur()

        def set_t(t, fire=True):
            d = dur()
            if d > 0:
                pos_var.set(min(max(0.0, t / d), 1.0))
                if fire:
                    later()

        def fmt_t(t):
            return f"{int(t // 60)}:{t % 60:04.1f}"

        def end_of(s_):
            return dur() if s_["t1"] is None else s_["t1"]

        def active_at(s_, t):
            return s_["t0"] - 1e-6 <= t and (s_["t1"] is None or t < s_["t1"])

        # ---- geometry on the picture (percent <-> canvas pixels)
        def to_px(x, y):
            img = S["img"]
            return S["ox"] + x / 100.0 * img.width(), S["oy"] + y / 100.0 * img.height()

        def to_pc(px_, py_):
            img = S["img"]
            return (min(100.0, max(0.0, (px_ - S["ox"]) / max(1, img.width()) * 100.0)),
                    min(100.0, max(0.0, (py_ - S["oy"]) / max(1, img.height()) * 100.0)))

        def inside(s_, x, y):
            if s_["k"] == "R":
                (a, b), (c_, d_) = s_["pts"]
                return a <= x <= c_ and b <= y <= d_
            if s_["k"] == "E":
                (a, b), (c_, d_) = s_["pts"]
                rx, ry = max(0.01, (c_ - a) / 2), max(0.01, (d_ - b) / 2)
                return ((x - (a + c_) / 2) / rx) ** 2 + ((y - (b + d_) / 2) / ry) ** 2 <= 1
            pts, n, hit, j = s_["pts"], len(s_["pts"]), False, len(s_["pts"]) - 1
            for i in range(n):
                if (pts[i][1] > y) != (pts[j][1] > y) and x < (pts[j][0] - pts[i][0]) * (y - pts[i][1]) / ((pts[j][1] - pts[i][1]) or 1e-9) + pts[i][0]:
                    hit = not hit
                j = i
            return hit

        def draw_frame():
            try:
                cv.delete("all")
                img = S["img"]
                if img is None:
                    cv.create_text(10, 10, anchor="nw", text="loading…", fill="#9aa7b4")
                    return
                cv.create_image(S["ox"], S["oy"], image=img, anchor="nw")
                sh = shapes()
                if sh is None:
                    cv.create_text(S["ox"] + 8, S["oy"] + 6, anchor="nw", text="The shapes box has something that cannot be read", fill="#ff8a80", font=f_small)
                    return
                if not sh:
                    cv.create_text(S["ox"] + 8, S["oy"] + 6, anchor="nw", text="No shapes: the whole picture is blurred. Draw a shape to blur just that.", fill="#ffffff", font=f_small)
                t = cur_t()
                for i, s_ in enumerate(sh):
                    on, sel = active_at(s_, t), S["sel"] == i
                    kw = {"outline": GOLD if sel else (CYAN if on else "#8a8a8a"), "width": 3 if sel else 2}
                    if not on and not sel:
                        kw["dash"] = (4, 3)
                    if s_["k"] in ("R", "E"):
                        (a, b), (c_, d_) = s_["pts"]
                        (x0, y0), (x1, y1) = to_px(a, b), to_px(c_, d_)
                        (cv.create_rectangle if s_["k"] == "R" else cv.create_oval)(x0, y0, x1, y1, **kw)
                        lx, ly = x0 + 4, y0 + 2
                    else:
                        flat = [v for p_ in s_["pts"] for v in to_px(*p_)]
                        cv.create_polygon(*flat, fill="", **kw)
                        lx, ly = flat[0] + 4, flat[1] + 2
                    cv.create_text(lx, ly, anchor="nw", text=str(i + 1), fill=kw["outline"], font=f_small)
                d = S["drag"]
                if d and d.get("draw"):
                    kw = {"outline": "#ffffff", "width": 2, "dash": (3, 2)}
                    if d["k"] == "P" and len(d["pts"]) > 1:
                        cv.create_line(*[v for p_ in d["pts"] for v in p_], fill="#ffffff", width=2)
                    elif d["k"] in ("R", "E"):
                        (cv.create_rectangle if d["k"] == "R" else cv.create_oval)(d["x0"], d["y0"], d["x1"], d["y1"], **kw)
            except tk.TclError:
                pass

        def layout_frame(*_):
            img = S["img"]
            if img is not None:
                S["ox"] = max(0, (cv.winfo_width() - img.width()) // 2)
                S["oy"] = max(0, (cv.winfo_height() - img.height()) // 2)
            draw_frame()

        def set_image(path):
            try:
                S["img"] = tk.PhotoImage(file=path) if path else None
            except tk.TclError:
                S["img"] = None
            layout_frame()
            draw_timeline()

        def new_shape(k, pts):
            sh = shapes()
            if sh is None:
                return
            sh.append({"k": k, "pts": pts, "t0": 0.0, "t1": None})
            S["sel"] = len(sh) - 1
            put(sh)

        # ---- mouse on the picture
        def f_press(e):
            if S["img"] is None:
                return
            cv.focus_set()
            if tool.get() == "S":
                x, y = to_pc(e.x, e.y)
                sh = shapes() or []
                hit = next((i for i in range(len(sh) - 1, -1, -1) if inside(sh[i], x, y)), None)
                S["sel"] = hit
                S["drag"] = {"draw": False, "x": x, "y": y, "orig": [list(p_) for p_ in sh[hit]["pts"]]} if hit is not None else None
                refresh()
                return
            if tool.get() == "P":
                S["drag"] = {"draw": True, "k": "P", "pts": [(e.x, e.y)]}
            else:
                S["drag"] = {"draw": True, "k": tool.get(), "x0": e.x, "y0": e.y, "x1": e.x, "y1": e.y}

        def f_drag(e):
            d = S["drag"]
            if not d:
                return
            if d.get("draw"):
                if d["k"] == "P":
                    if abs(e.x - d["pts"][-1][0]) + abs(e.y - d["pts"][-1][1]) >= 3:
                        d["pts"].append((e.x, e.y))
                else:
                    d["x1"], d["y1"] = e.x, e.y
                draw_frame()
                return
            sh = shapes()
            if sh is None or S["sel"] is None or S["sel"] >= len(sh):
                return
            x, y = to_pc(e.x, e.y)
            dx, dy = x - d["x"], y - d["y"]
            xs, ys = [p_[0] for p_ in d["orig"]], [p_[1] for p_ in d["orig"]]
            dx = min(max(dx, -min(xs)), 100 - max(xs))  # keep the whole shape on the picture
            dy = min(max(dy, -min(ys)), 100 - max(ys))
            sh[S["sel"]]["pts"] = [(p_[0] + dx, p_[1] + dy) for p_ in d["orig"]]
            put(sh)

        def f_release(e):
            d, S["drag"] = S["drag"], None
            if not d or not d.get("draw"):
                return
            if d["k"] == "P":
                pts = d["pts"]
                if len(pts) >= 3:
                    import numpy as np
                    import cv2
                    arr = np.array(pts, np.float32).reshape(-1, 1, 2)
                    app = cv2.approxPolyDP(arr, max(1.5, 0.006 * (S["img"].width() + S["img"].height())), True).reshape(-1, 2)
                    if len(app) >= 3:
                        new_shape("P", [to_pc(float(a), float(b)) for a, b in app])
                        return
            else:
                (x0, y0), (x1, y1) = to_pc(d["x0"], d["y0"]), to_pc(min(max(e.x, 0), 10 ** 6), min(max(e.y, 0), 10 ** 6))
                if abs(x1 - x0) >= 1.5 and abs(y1 - y0) >= 1.5:
                    new_shape(d["k"], [(min(x0, x1), min(y0, y1)), (max(x0, x1), max(y0, y1))])
                    return
            draw_frame()

        def f_wheel(e):
            sh = shapes()
            if sh is None or S["sel"] is None or S["sel"] >= len(sh):
                return
            f = 1.08 if (getattr(e, "delta", 0) > 0 or getattr(e, "num", 0) == 4) else 1 / 1.08
            s_ = sh[S["sel"]]
            cx = sum(p_[0] for p_ in s_["pts"]) / len(s_["pts"]) if s_["k"] == "P" else (s_["pts"][0][0] + s_["pts"][1][0]) / 2
            cy = sum(p_[1] for p_ in s_["pts"]) / len(s_["pts"]) if s_["k"] == "P" else (s_["pts"][0][1] + s_["pts"][1][1]) / 2
            s_["pts"] = [(min(100.0, max(0.0, cx + (a - cx) * f)), min(100.0, max(0.0, cy + (b - cy) * f))) for a, b in s_["pts"]]
            put(sh)
        cv.bind("<ButtonPress-1>", f_press)
        cv.bind("<B1-Motion>", f_drag)
        cv.bind("<ButtonRelease-1>", f_release)
        cv.bind("<MouseWheel>", f_wheel)
        cv.bind("<Button-4>", f_wheel)
        cv.bind("<Button-5>", f_wheel)
        cv.bind("<Configure>", layout_frame)

        # ---- the controls (tools, times of the picked shape)
        r1 = ttk.Frame(ef)
        r1.pack(fill="x")
        ttk.Label(r1, text="Draw:", style="Muted.TLabel").pack(side="left", padx=(0, 6))
        for txt, val in (("Rectangle", "R"), ("Circle / oval", "E"), ("Freehand", "P"), ("Pick / move", "S")):
            ttk.Radiobutton(r1, text=txt, variable=tool, value=val).pack(side="left", padx=(0, 8))

        def remove_sel(*_):
            sh = shapes()
            if sh is not None and S["sel"] is not None and S["sel"] < len(sh):
                del sh[S["sel"]]
                S["sel"] = None
                put(sh)

        def clear_all():
            S["sel"] = None
            tkvars["shapes"].set("")
        ttk.Button(r1, text="Clear all", command=clear_all).pack(side="right")
        ttk.Button(r1, text="Delete shape", command=remove_sel).pack(side="right", padx=(0, 6))
        r2 = ttk.Frame(ef)
        r2.pack(fill="x", pady=(4, 0))
        play_btn = ttk.Button(r2, text="▶  Play preview", command=lambda: open_player())
        play_btn.pack(side="right")
        sel_lbl = ttk.Label(r2, text="Draw a shape on the picture. Pick it to change when it starts and ends.", style="Muted.TLabel")
        sel_lbl.pack(side="left", padx=(0, 8))
        a_var, b_var = tk.StringVar(), tk.StringVar()
        r3 = ttk.Frame(ef)
        r3.pack(fill="x", pady=(4, 0))
        ttk.Label(r3, text="Starts at", style="Muted.TLabel").pack(side="left", padx=(0, 4))
        a_ent = ttk.Entry(r3, textvariable=a_var, width=9)
        a_ent.pack(side="left", padx=(0, 4))
        a_btn = ttk.Button(r3, text="Here", width=6)
        a_btn.pack(side="left", padx=(0, 12))
        ttk.Label(r3, text="Ends at", style="Muted.TLabel").pack(side="left", padx=(0, 4))
        b_ent = ttk.Entry(r3, textvariable=b_var, width=9)
        b_ent.pack(side="left", padx=(0, 4))
        b_btn = ttk.Button(r3, text="Here", width=6)
        b_btn.pack(side="left", padx=(0, 12))
        w_btn = ttk.Button(r3, text="Whole video")
        w_btn.pack(side="left")
        ttk.Label(ef, text="Draw on the picture (drag). Pick / move: click a shape, drag to move it, mouse wheel to resize. "
                  "Blank end = until the end of the video.", style="Muted.TLabel", wraplength=900, justify="left").pack(anchor="w", pady=(3, 0))
        sel_widgets = (a_ent, b_ent, a_btn, b_btn, w_btn)

        def sel_shape(sh=None):
            sh = sh if sh is not None else shapes()
            if sh is None or S["sel"] is None or S["sel"] >= len(sh):
                return None, None
            return sh, sh[S["sel"]]

        def edit_times(*_):
            if S["busy"]:
                return
            sh, s_ = sel_shape()
            if s_ is None:
                return
            try:
                t0 = tsec(a_var.get().strip()) if a_var.get().strip() else 0.0
                t1 = tsec(b_var.get().strip()) if b_var.get().strip() else None
            except (ValueError, TypeError):
                return
            if t1 is not None and t1 <= t0:
                return
            s_["t0"], s_["t1"] = max(0.0, t0), t1
            put(sh)
        for ent in (a_ent, b_ent):
            ent.bind("<Return>", lambda e: (edit_times(), "break")[1])
            ent.bind("<FocusOut>", edit_times)

        def start_here():
            sh, s_ = sel_shape()
            if s_ is not None and (s_["t1"] is None or cur_t() < s_["t1"] - 0.05):
                s_["t0"] = round(cur_t(), 2)
                put(sh)

        def end_here():
            sh, s_ = sel_shape()
            if s_ is not None and cur_t() > s_["t0"] + 0.05:
                s_["t1"] = None if cur_t() >= dur() - 0.05 else round(cur_t(), 2)
                put(sh)

        def whole():
            sh, s_ = sel_shape()
            if s_ is not None:
                s_["t0"], s_["t1"] = 0.0, None
                put(sh)
        a_btn.configure(command=start_here)
        b_btn.configure(command=end_here)
        w_btn.configure(command=whole)

        def refresh_controls():
            S["busy"] = True
            try:
                sh, s_ = sel_shape()
                if s_ is None:
                    sel_lbl.configure(text="Draw a shape on the picture. Pick it to change when it starts and ends.")
                    a_var.set("")
                    b_var.set("")
                    for w_ in sel_widgets:
                        w_.state(["disabled"])
                    return
                for w_ in sel_widgets:
                    w_.state(["!disabled"])
                nm = {"R": "Rectangle", "E": "Circle / oval", "P": "Freehand shape"}[s_["k"]]
                sel_lbl.configure(text=f"Shape {S['sel'] + 1} ({nm})")
                a_var.set(fmt_ms(s_["t0"]))
                b_var.set("" if s_["t1"] is None else fmt_ms(s_["t1"]))
            finally:
                S["busy"] = False

        # ---- the film strip with one bar per shape
        def tl_w():
            return max(300, tl.winfo_width() or int(tl.cget("width")))

        def x_of(t):
            d = dur() or 1.0
            return PADL + (tl_w() - PADL - PADR) * min(max(0.0, t / d), 1.0)

        def t_of(x):
            d = dur()
            return min(max(0.0, (x - PADL) / max(1, tl_w() - PADL - PADR)), 1.0) * d

        def build_thumbs():
            px = P["px"]
            if px is None or px.failed or not px.frames or dur() <= 0:
                return
            w_ = tl_w() - PADL - PADR
            n = max(2, w_ // 64)
            built = int(len(px.frames) / px.fps)
            key = (n, w_, px.done, built // max(1, int(dur() / 8)))
            if key == S["tkey"]:
                return
            S["tkey"] = key
            import cv2
            tw = w_ // n
            th = TH
            out = []
            for i in range(n):
                t = (i + 0.5) * dur() / n
                if t > len(px.frames) / px.fps + 0.2 and not px.done:
                    out.append(None)
                    continue
                fr = px.frame(t)
                out.append(tk.PhotoImage(data=zp_ppm(cv2, fr, tw, th)) if fr is not None else None)
            S["thumbs"] = out

        def draw_timeline(*_):
            try:
                tl.delete("all")
                w = tl_w()
                d = dur()
                sh = shapes() or []
                tl.configure(height=LANE0 + LANE_H * max(1, len(sh)) + 8)
                if d <= 0:
                    tl.create_text(10, 10, anchor="nw", text="Choose a video to see the film strip.", fill="#9aa7b4")
                    return
                build_thumbs()
                n = len(S["thumbs"]) or 1
                tw = (w - PADL - PADR) / n
                tl.create_rectangle(PADL, 2, w - PADR, 2 + TH, fill="#222", outline="")
                for i, im in enumerate(S["thumbs"]):
                    if im is not None:
                        tl.create_image(PADL + i * tw + tw / 2, 2 + TH / 2, image=im)
                step = next((s for s in (1, 2, 5, 10, 15, 30, 60, 120, 300, 600) if d / s <= max(3, (w - 40) // 60)), 600)
                for k in range(int(d // step) + 1):
                    x = x_of(k * step)
                    tl.create_line(x, RULER_Y - 2, x, RULER_Y + 4, fill="#888")
                    tl.create_text(x + 3, RULER_Y + 5, anchor="nw", text=f"{int(k * step // 60)}:{int(k * step % 60):02d}", fill="#9aa7b4", font=f_small)
                for i, s_ in enumerate(sh):
                    y = LANE0 + i * LANE_H
                    on_ = S["sel"] == i
                    tl.create_rectangle(PADL, y, w - PADR, y + LANE_H - 3, fill="#1d1d1d", outline="")
                    x0, x1 = x_of(s_["t0"]), x_of(end_of(s_))
                    tl.create_rectangle(x0, y, max(x1, x0 + 4), y + LANE_H - 3, fill=GOLD if on_ else CYAN, outline="#ffffff" if on_ else "")
                    tl.create_text(x0 + 4, y + 1, anchor="nw", text=str(i + 1), fill="#000000", font=f_small)
                    for hx in (x0, x1):
                        tl.create_rectangle(hx - 2, y - 1, hx + 2, y + LANE_H - 2, fill="#ffffff", outline="")
                xp = x_of(cur_t())
                tl.create_line(xp, 0, xp, LANE0 + LANE_H * max(1, len(sh)), fill="#ff5252", width=2)
            except tk.TclError:
                pass

        def lane_at(y):
            i = int((y - LANE0) // LANE_H)
            sh = shapes() or []
            return i if 0 <= i < len(sh) and y >= LANE0 else None

        def t_press(e):
            sh = shapes()
            i = lane_at(e.y) if sh else None
            if i is None:
                S["sdrag"] = {"mode": "scrub"}
                set_t(t_of(e.x))
                return
            S["sel"] = i
            s_ = sh[i]
            x0, x1 = x_of(s_["t0"]), x_of(end_of(s_))
            mode = "l" if abs(e.x - x0) <= 6 else ("r" if abs(e.x - x1) <= 6 else "m")
            S["sdrag"] = {"mode": mode, "i": i, "t": t_of(e.x), "t0": s_["t0"], "t1": end_of(s_)}
            refresh()

        def t_drag(e):
            d_ = S["sdrag"]
            if not d_:
                return
            if d_["mode"] == "scrub":
                set_t(t_of(e.x))
                return
            sh = shapes()
            if sh is None or d_["i"] >= len(sh):
                return
            s_, D, t = sh[d_["i"]], dur(), t_of(e.x)
            if d_["mode"] == "l":
                s_["t0"] = round(min(max(0.0, t), d_["t1"] - 0.1), 2)
            elif d_["mode"] == "r":
                nt = max(t, d_["t0"] + 0.1)
                s_["t1"] = None if nt >= D - 0.05 else round(nt, 2)
            else:
                span = d_["t1"] - d_["t0"]
                n0 = min(max(0.0, d_["t0"] + t - d_["t"]), max(0.0, D - span))
                s_["t0"], s_["t1"] = round(n0, 2), (None if n0 + span >= D - 0.05 else round(n0 + span, 2))
            put(sh)

        def t_release(_e):
            S["sdrag"] = None

        def t_cursor(e):
            sh = shapes() or []
            i = lane_at(e.y) if sh else None
            c = ""
            if i is not None:
                x0, x1 = x_of(sh[i]["t0"]), x_of(end_of(sh[i]))
                c = "sb_h_double_arrow" if (abs(e.x - x0) <= 6 or abs(e.x - x1) <= 6) else "fleur"
            try:
                tl.configure(cursor=c)
            except tk.TclError:
                pass
        tl.bind("<ButtonPress-1>", t_press)
        tl.bind("<B1-Motion>", t_drag)
        tl.bind("<ButtonRelease-1>", t_release)
        tl.bind("<Motion>", t_cursor)
        tl.bind("<Configure>", lambda e: draw_timeline())

        def refresh(*_):
            draw_frame()
            draw_timeline()
            refresh_controls()

        def resize(nw):
            try:
                tl.configure(width=max(300, nw))
            except tk.TclError:
                return
            draw_timeline()
        watch = [tkvars[k] for k in ("shapes", "kind", "amt", "where", "soft") if k in tkvars]
        tkvars["shapes"].trace_add("write", refresh)

        # ---- live preview from a small in-memory copy of the video (no ffmpeg call per move)
        P = {"px": None, "key": None, "img_r": None, "poll": None, "win": None}

        def active():
            px = P["px"]
            return px is not None and not px.failed and len(px.frames) > 0

        def spec_now():
            try:
                o = {k: tkvars[k].get() for k in ("kind", "amt", "where", "soft", "shapes") if k in tkvars}
                return blur_spec(o)
            except (ValueError, tk.TclError):
                return None

        def render_ppm(t, maxw, maxh):
            px, sp = P["px"], spec_now()
            if px is None or sp is None:
                return None, None
            import numpy as np
            import cv2
            fr = px.frame(t)
            if fr is None:
                return None, None
            res = blur_apply(np, cv2, fr, sp, t, px.pw / float(max(1, px.W)))
            return zp_ppm(cv2, res, maxw, maxh), fr

        def live(*_):
            if not active():
                return False
            px, t = P["px"], cur_t()
            try:
                if shapes() is None:
                    return False
                import cv2
                cw_, ch_ = max(80, cv.winfo_width()), max(50, cv.winfo_height())
                key = (min(max(0, int(t * px.fps + 0.5)), len(px.frames) - 1), round(t, 3), tuple(v.get() for v in watch), cw_, ch_, px.done)
                if key == P["key"]:
                    return True
                ppm, fr = render_ppm(t, dim["w"] - 10, dim["h"] - 5)
                if ppm is None:
                    return False
                S["img"] = tk.PhotoImage(data=zp_ppm(cv2, fr, cw_ - 4, ch_ - 4))
                P["img_r"] = tk.PhotoImage(data=ppm)
                if result_lab is not None:
                    result_lab.configure(image=P["img_r"], text="")
                if note is not None:
                    note.configure(text=f"Result at {fmt_t(t)}" + ("" if px.done else f"    (getting the preview ready: {int(px.progress() * 100)}%)"))
                P["key"] = key
                layout_frame()
                return True
            except (tk.TclError, ValueError, ImportError) as e:
                write_log(f"blur live preview: {e!r}")
                return False

        def poll():
            P["poll"] = None
            px = P["px"]
            if px is None or not top_.winfo_exists():
                return
            P["key"] = None
            live()
            draw_timeline()
            if not px.done and not px.failed:
                P["poll"] = top_.after(700, poll)

        def start_proxy(src):
            if not src or (P["px"] is not None and P["px"].src == src):
                return
            if P["px"] is not None:
                P["px"].stop()
            P["px"] = ZPProxy(src)
            P["px"].start()
            P["poll"] = top_.after(500, poll)

        def open_player():
            if not active():
                if note is not None:
                    note.configure(text="The preview is still being prepared - try Play again in a moment.")
                return
            open_play_window(top_, P, lambda t, w_, h_: render_ppm(t, w_, h_)[0], dur, cur_t(), set_t, watch,
                             "Blur - preview", "A rough, small copy so it plays smoothly. The saved video is full quality (and keeps its sound). "
                                               "You can keep drawing and changing shapes while this is open.")

        def on_destroy(e):
            if e.widget is top_ and P["px"] is not None:
                P["px"].stop()
        top_.bind("<Destroy>", on_destroy, add="+")
        pos_var.trace_add("write", lambda *a: (live() or draw_frame(), draw_timeline()))
        refresh()
        return {"set_image": set_image, "refresh": refresh, "resize": resize, "live": live, "active": active, "start_proxy": start_proxy}

    # Logo remover helper: drag a box on the Before picture to set the area (written into the "Area" box as: x y width height, in percent).
    def area_editor(hold, tkvars, dim):
        cv = tk.Canvas(hold, highlightthickness=0, bd=0, bg="#101010", cursor="crosshair")
        S = {"img": None, "ox": 0, "oy": 0, "drag": None, "on": False}

        def boxes():
            """[(x, y, w, h, 'times text')] from the Area text (several boxes are separated by ;)."""
            out = []
            for part in re.split(r"[;\n]+", str(tkvars["area"].get())):
                geo, _, tm = part.partition("@")
                try:
                    v = [float(x) for x in geo.replace("%", " ").replace(",", " ").split()[:4]]
                except ValueError:
                    continue
                if len(v) == 4:
                    out.append((v[0], v[1], v[2], v[3], tm.strip()))
            return out

        def put(bl):
            tkvars["area"].set("; ".join(" ".join(("%.1f" % v).rstrip("0").rstrip(".") for v in b[:4]) + (" @ " + b[4] if b[4] else "") for b in bl))

        def draw(*_):
            try:
                cv.delete("all")
                img = S["img"]
                if img is None:
                    cv.create_text(10, 10, anchor="nw", text="loading…", fill="#9aa7b4")
                    return
                cv.create_image(S["ox"], S["oy"], image=img, anchor="nw")
                cv.create_text(S["ox"] + 6, S["oy"] + 4, anchor="nw", text="Drag a box over each logo", fill="#ffffff", font=f_small)
                iw, ih = img.width(), img.height()
                bl = [(b[0], b[1], b[2], b[3], b[4], str(i + 1)) for i, b in enumerate(boxes())]
                if S["drag"] and S["drag"]["box"]:
                    bl.append(tuple(S["drag"]["box"]) + ("", "+"))
                for b in bl:
                    x0, y0 = S["ox"] + b[0] / 100 * iw, S["oy"] + b[1] / 100 * ih
                    cv.create_rectangle(x0, y0, x0 + b[2] / 100 * iw, y0 + b[3] / 100 * ih, outline=GOLD, width=2)
                    cv.create_text(x0 + 3, y0 + 2, anchor="nw", text=b[5] + (f"  {b[4]}" if b[4] else ""), fill=GOLD, font=f_small)
            except tk.TclError:
                pass

        def layout(*_):
            img = S["img"]
            if img is not None:
                S["ox"] = max(0, (cv.winfo_width() - img.width()) // 2)
                S["oy"] = max(0, (cv.winfo_height() - img.height()) // 2)
            draw()

        def set_image(path):
            try:
                img = tk.PhotoImage(file=path) if path else None
                if img is not None:
                    k = max(1, -(-img.width() // (dim["w"] - 10)), -(-img.height() // (dim["h"] - 5)))
                    img = img.subsample(k, k) if k > 1 else img
                S["img"] = img
            except tk.TclError:
                S["img"] = None
            layout()

        def pc(e):
            img = S["img"]
            return (min(100.0, max(0.0, (e.x - S["ox"]) / max(1, img.width()) * 100)), min(100.0, max(0.0, (e.y - S["oy"]) / max(1, img.height()) * 100)))

        def press(e):
            if S["img"] is not None:
                S["drag"] = {"p": pc(e), "box": None}

        def drag(e):
            d = S["drag"]
            if d:
                x, y = pc(e)
                d["box"] = [min(x, d["p"][0]), min(y, d["p"][1]), abs(x - d["p"][0]), abs(y - d["p"][1])]
                draw()

        def release(_e):
            d, S["drag"] = S["drag"], None
            if d and d["box"] and d["box"][2] >= 1 and d["box"][3] >= 1:
                st_, en_ = str(tkvars["start"].get()).strip() if "start" in tkvars else "", str(tkvars["end"].get()).strip() if "end" in tkvars else ""
                tm = f"{st_ or '0'}-{en_}" if (st_ or en_) else ""  # the box takes the Start / End shown on the film strip when you draw it
                put(boxes() + [tuple(d["box"]) + (tm,)])
            draw()

        def undo(*_):
            bl = boxes()
            if bl:
                put(bl[:-1])

        def clear(*_):
            tkvars["area"].set("")

        def show(on):
            S["on"] = on
            if on:
                cv.place(x=0, y=0, relwidth=1, relheight=1)
                layout()
            else:
                cv.place_forget()
        cv.bind("<ButtonPress-1>", press)
        cv.bind("<B1-Motion>", drag)
        cv.bind("<ButtonRelease-1>", release)
        cv.bind("<Configure>", layout)
        tkvars["area"].trace_add("write", draw)
        return {"set_image": set_image, "show": show, "undo": undo, "clear": clear}

    def attach_preview(top_, frm, spec, getters, tkvars, nrows):
        def cur_src(raw=None):
            src_ = preview_source()
            if spec["kind"] == "image" and (not src_ or Path(src_).suffix.lower() not in IMAGE_EXT):
                fl = (raw or {}).get("files") or []
                src_ = fl[0] if fl and os.path.isfile(fl[0]) else ""
            elif not src_ and spec.get("folder_one"):  # Join etc.: the Input box is empty, so the first listed clip is the picture
                fl = (raw or {}).get("files") or []
                src_ = fl[0] if fl and os.path.isfile(fl[0]) else ""
            return src_
        src = cur_src({"files": getters["files"]()} if "files" in getters else None)
        box = ttk.LabelFrame(frm, text="Live preview", padding=8)
        box.grid(row=0, column=3, rowspan=max(nrows, 4), sticky="n", padx=(18, 0))
        sbox = None
        if spec["id"] in ("trim", "blur"):  # the film strip goes along the bottom of the dialog, full width
            sbox = ttk.LabelFrame(frm, text="Film strip: keep / cut" if spec["id"] == "trim" else "Shapes and film strip: where each blur starts and ends", padding=8)
            sbox.grid(row=nrows + 1, column=0, columnspan=4, sticky="ew", pady=(12, 0))
        if spec["id"] == "atrim":  # audio file: no pictures, just the waveform with its two handles
            box.configure(text="Selection")
            ast = {"n": 0, "after": None, "imgs": [], "focus": "start"}
            attach_strip(top_, box, tkvars, cur_src, ast, q, 430, STRIP_OPS["atrim"])
            # Window stretched or filled to the screen: the waveform moves under the tool, takes the whole width and gets taller.
            home = dict(box.grid_info())
            A = {"after": None, "big": False, "base": 0, "pw": 430, "th": 64}

            def wave_layout():
                A["after"] = None
                if not top_.winfo_exists():
                    return
                wd, ht = top_.winfo_width(), top_.winfo_height()
                if not A["big"]:
                    A["base"] = max(A["base"], top_.winfo_reqwidth())
                big = wd > A["base"] + 120
                if big:
                    pw_, th_ = max(430, wd - 90), int(min(420, max(96, ht - 330)))
                    if not A["big"]:
                        box.grid_configure(row=nrows + 1, column=0, columnspan=4, rowspan=1, sticky="ew", padx=0, pady=(14, 0))
                else:
                    pw_, th_ = 430, 64
                    if A["big"]:
                        box.grid_configure(row=home.get("row", 0), column=home.get("column", 3), columnspan=1, rowspan=home.get("rowspan", 1), sticky=home.get("sticky", "n"), padx=(18, 0), pady=0)
                A["big"] = big
                if (pw_, th_) != (A["pw"], A["th"]) and ast.get("resize_strip"):
                    A["pw"], A["th"] = pw_, th_
                    ast["resize_strip"](pw_, th_)

            def wave_cfg(e):
                if e.widget is not top_:
                    return
                if A["after"]:
                    try:
                        top_.after_cancel(A["after"])
                    except tk.TclError:
                        pass
                A["after"] = top_.after(300, wave_layout)
            top_.bind("<Configure>", wave_cfg, add="+")
            return
        strip_cfg = STRIP_OPS.get(spec["id"])
        is_trim = spec["id"] == "trim"
        dim = {"w": 560, "h": 315} if (is_trim or spec["id"] == "crop") else ({"w": 480, "h": 185} if spec["id"] == "zoompan" else ({"w": 440, "h": 215} if spec["id"] == "blur" else {"w": 430, "h": 245}))  # picture slot size; Trim gets a bigger one and follows the window size
        holds = []
        base_w, base_h = dim["w"], dim["h"]
        names = ["Frame: the gold box is what you keep. Drag to move it, mouse wheel to zoom.", "Result at this moment"] if spec["id"] == "zoompan" else ["Draw shapes here: pick a tool below, then drag on the picture.", "Result at this moment"] if spec["id"] == "blur" else ["Preview (the handle you moved last)"] if is_trim else (["Result of the crop"] if spec["id"] == "crop" else (["First clip", "Second clip (joined after it)"] if spec["id"] in ("join", "crossfade") else ["Before", "After (this is what the result will look like)"]))
        labels = []
        name_lbl = None
        for nm in names:
            name_lbl = ttk.Label(box, text=nm, style="Muted.TLabel")
            name_lbl.pack(anchor="w")
            hold = ttk.Frame(box, width=dim["w"], height=dim["h"])
            holds.append(hold)  # fixed slot so the window does not jump when a picture appears
            hold.pack(pady=(0, 6))
            hold.pack_propagate(False)
            lab = ttk.Label(hold, text="loading…", anchor="center")
            lab.pack(expand=True)
            labels.append(lab)
        # Crop: a draggable box over the full picture (drag to move, squares to resize, wheel to grow/shrink).
        crop_ed = None
        zp_ed = None
        area_ed = None
        if spec["id"] == "crop" and all(k in tkvars for k in ("w", "h", "x", "y")):
            crop_ed = crop_editor(holds[0], tkvars)
            view = tk.StringVar(value="move")
            vrow = ttk.Frame(box)
            vrow.pack(fill="x", pady=(0, 4))

            def set_view(*_):
                if view.get() == "move":
                    crop_ed["canvas"].place(x=0, y=0, relwidth=1, relheight=1)
                    name_lbl.configure(text="Drag the box to move it. Drag a square to resize. Mouse wheel = bigger / smaller.")
                else:
                    crop_ed["canvas"].place_forget()
                    name_lbl.configure(text="Result of the crop")
            ttk.Radiobutton(vrow, text="Position the crop", variable=view, value="move", command=set_view).pack(side="left")
            ttk.Radiobutton(vrow, text="Result", variable=view, value="result", command=set_view).pack(side="left", padx=10)
            ttk.Checkbutton(vrow, text="Keep the shape", variable=crop_ed["lock"]).pack(side="right")
            set_view()
        # Face Blur: press on a missed face in the After picture and drag outwards to set the size; the cover is written into the "Extra covers" box.
        #  It follows that face while the detector sees it and holds its place for 3 seconds after (or until the end time, if one is given).
        if spec["id"] in ("faceblur", "faceblurphoto") and "manual" in tkvars and len(labels) > 1:
            pos_var_ref = {"v": None}
            drag = {}
            click_mode = tk.StringVar(value="cover")

            def pic_xy(ev):
                img = labels[1].cget("image")
                if not img:
                    return None
                w_, h_ = labels[1].winfo_width(), labels[1].winfo_height()
                iw, ih = int(labels[1].tk.call("image", "width", img)), int(labels[1].tk.call("image", "height", img))
                px, py = ev.x - (w_ - iw) / 2, ev.y - (h_ - ih) / 2
                return px, py, iw, ih

            def tnow():
                return (pos_var_ref["v"].get() * st.get("dur_", 0)) if pos_var_ref["v"] is not None else 0.0

            def cover_press(ev):
                try:
                    r = pic_xy(ev)
                    if r and 0 <= r[0] <= r[2] and 0 <= r[1] <= r[3]:
                        drag.update(x=r[0], y=r[1], iw=r[2], ih=r[3])
                    else:
                        drag.clear()
                except Exception as e:  # noqa: BLE001
                    write_log(f"face blur press failed: {e!r}")

            def cover_drag(ev):
                try:
                    r = pic_xy(ev)
                    if drag and r:
                        d_ = math.hypot(r[0] - drag["x"], r[1] - drag["y"])
                        note.configure(text=f"New cover: size {max(3, min(100, 2 * d_ / drag['ih'] * 100)):.0f}  (let go to add it)")
                except Exception:  # noqa: BLE001
                    pass

            def cover_release(ev):
                try:
                    r = pic_xy(ev)
                    if not drag or not r:
                        return
                    d_ = math.hypot(r[0] - drag["x"], r[1] - drag["y"])
                    size = 14 if d_ < 6 else max(3, min(100, 2 * d_ / drag["ih"] * 100))
                    x, y = drag["x"] / drag["iw"] * 100, drag["y"] / drag["ih"] * 100
                    drag.clear()
                    key_ = "picked" if (click_mode.get() == "pick" and "picked" in tkvars) else "manual"
                    cur = tkvars[key_].get().strip()
                    tkvars[key_].set((cur + "; " if cur else "") + f"{x:.0f} {y:.0f} {14 if key_ == 'picked' else size:.0f} {tnow():.1f}")
                except Exception as e:  # noqa: BLE001
                    write_log(f"face blur release failed: {e!r}")

            def edit_last(idx):
                """Set the start (idx 3) or end (idx 4) of the last cover to the moment shown by the Preview-at slider."""
                parts = [x.strip() for x in tkvars["manual"].get().split(";") if x.strip()]
                if not parts:
                    return
                f = parts[-1].replace(",", " ").split()
                while len(f) < 3:
                    f.append("0")
                f = f[:5]
                while len(f) <= idx:
                    f.append("0")
                f[idx] = f"{tnow():.1f}"
                parts[-1] = " ".join(f)
                tkvars["manual"].set("; ".join(parts))

            def remove_last():
                parts = [x.strip() for x in tkvars["manual"].get().split(";") if x.strip()]
                tkvars["manual"].set("; ".join(parts[:-1]))
            labels[1].configure(cursor="crosshair")
            labels[1].bind("<ButtonPress-1>", cover_press)
            labels[1].bind("<B1-Motion>", cover_drag)
            labels[1].bind("<ButtonRelease-1>", cover_release)
            ttk.Label(box, text="Press on the After picture. Add an extra cover: press on a missed face and drag outwards to set the size. Pick a face: press on a face to choose it for 'Which faces to cover'.", style="Muted.TLabel", wraplength=dim["w"] + 10).pack(anchor="w")
            crow = ttk.Frame(box)
            crow.pack(fill="x", pady=(0, 2))
            ttk.Radiobutton(crow, text="Add an extra cover", variable=click_mode, value="cover").pack(side="left", padx=(0, 10))
            ttk.Radiobutton(crow, text="Pick a face", variable=click_mode, value="pick").pack(side="left")
            mrow = ttk.Frame(box)
            mrow.pack(fill="x", pady=(0, 4))
            if spec["id"] == "faceblur":  # start / end times only make sense in a video
                ttk.Button(mrow, text="Last cover starts here", command=lambda: edit_last(3)).pack(side="left", padx=(0, 4))
                ttk.Button(mrow, text="ends here", command=lambda: edit_last(4)).pack(side="left", padx=(0, 4))
            ttk.Button(mrow, text="Remove last", command=remove_last).pack(side="left", padx=(0, 4))
            ttk.Button(mrow, text="Clear covers", command=lambda: tkvars["manual"].set("")).pack(side="left", padx=(0, 4))
            ttk.Button(mrow, text="Clear picks", command=lambda: tkvars["picked"].set("") if "picked" in tkvars else None).pack(side="left")
        # "Preview at": slide through the video to see the effect at any moment (Trim and the strip tools
        #  follow their handles instead).
        pos_var, pos_cb = None, {"f": None}
        if not is_trim and not strip_cfg and spec["kind"] != "image" and spec["id"] not in ("join", "crossfade"):
            pos_var = tk.DoubleVar(value=1 / 3)
            if spec["id"] == "faceblur":
                pos_var_ref["v"] = pos_var
            prow = ttk.Frame(box)
            prow.pack(fill="x", pady=(0, 4))
            ttk.Label(prow, text="Preview at:", style="Muted.TLabel").pack(side="left", padx=(0, 8))
            ttk.Scale(prow, from_=0.0, to=1.0, variable=pos_var, orient="horizontal",
                      command=lambda v: pos_cb["f"]() if pos_cb["f"] else None).pack(side="left", fill="x", expand=True)
        tmpd = tempfile.mkdtemp(prefix="ffprev_")
        st = {"n": 0, "after": None, "imgs": [], "focus": "start"}
        if is_trim:
            sc_ = {"dir": None, "step": 1.0}

            def scrub_worker():
                try:
                    src_ = cur_src()
                    if not src_:
                        return
                    dur_ = float(probe(src_)["dur"] or 0)
                    if dur_ <= 0:
                        return
                    step_ = max(1.0, round(dur_ / 300.0, 2))
                    d_ = scrub_dir_for(src_, step_)
                    if not d_:
                        return
                    sc_["step"], sc_["dir"] = step_, d_  # frames become usable while they are still being made
                    make_scrub(src_, dur_, d_, step_)
                except Exception as e:  # noqa: BLE001
                    write_log(f"scrub cache failed: {e!r}")
            threading.Thread(target=scrub_worker, daemon=True).start()

            def scrub_show(t):
                """Instant (small, a bit blurry) frame for time t from the cache; the sharp one follows."""
                d_ = sc_["dir"]
                if not d_ or not labels or not top_.winfo_exists():
                    return
                k = int(round(max(0.0, t) / sc_["step"])) + 1
                for kk in (k, k - 1, k - 2):
                    f_ = os.path.join(d_, f"s_{kk:05d}.png")
                    if kk >= 1 and os.path.exists(f_):
                        break
                else:
                    return
                try:
                    im_ = tk.PhotoImage(file=f_)
                    z_ = max(1, int(min((dim["w"] - 10) / max(1, im_.width()), (dim["h"] - 5) / max(1, im_.height())) + 0.3))
                    if z_ > 1:
                        im_ = im_.zoom(z_, z_)
                except tk.TclError:
                    return
                st["n"] += 1  # a sharp frame from an older request must not replace this one
                st["imgs"] = [im_]
                labels[0].configure(image=im_, text="")
            st["scrub_show"] = scrub_show
        if spec["id"] in ("join", "crossfade"):
            try:
                attach_timeline(top_, box, spec, getters, tkvars, st, dim["w"], tmpd)
            except Exception as e:  # noqa: BLE001
                write_log(f"clip timeline setup failed: {e!r}")
        if strip_cfg and strip_cfg["a"] in tkvars and strip_cfg["b"] in tkvars:
            try:
                attach_strip(top_, sbox or box, tkvars, cur_src, st, q, 900 if sbox else dim["w"], strip_cfg)
            except Exception as e:  # noqa: BLE001
                write_log(f"film strip setup failed: {e!r}")
        note = ttk.Label(box, text="", style="Muted.TLabel", wraplength=dim["w"] + 10)
        note.pack(anchor="w")
        pair = spec["id"] not in ("trim", "crop")

        def work(n, raw):
            paths, msg = [], ""
            src = cur_src(raw)
            try:
                if not src:
                    raise ValueError("Add some photos to see a preview." if spec["kind"] == "image" else "Choose a file in the Input box first.")
                dur = probe(src)["dur"] or 0
                st["dur_"] = dur
                if spec["id"] == "trim":
                    s_ = tsec(raw["start"] or "0")
                    e_ = tsec(raw["end"]) if str(raw["end"]).strip() else dur
                    if dur:
                        s_, e_ = min(s_, max(0.0, dur - 0.1)), min(e_, dur)
                    if e_ <= s_:
                        msg = "The end must be after the start."
                    else:
                        msg = f"Clip length: {e_ - s_:.1f} s  (video is {dur:.1f} s)" if dur else f"Clip length: {e_ - s_:.1f} s"
                        t = s_ if raw.get("__focus") != "end" else max(s_, e_ - 0.1)
                        f = os.path.join(tmpd, f"t{n}.png")
                        paths.append(f if grab_frame(src, t, f, box=(raw["__w"] - 10, raw["__h"] - 5)) else None)
                        msg += f"\nShowing the frame at {fmt_ms(t)} ({'start' if raw.get('__focus') != 'end' else 'end'} handle)"
                elif spec["id"] in ("join", "crossfade"):
                    # nothing to "preview" for a join: show the first clip and the one that follows it
                    f0, f1 = os.path.join(tmpd, f"j0_{n}.png"), os.path.join(tmpd, f"j1_{n}.png")
                    paths.append(f0 if grab_frame(src, min(1.0, dur / 2) if dur else 0, f0) else None)
                    nxt = next((x for x in (raw.get("files") or []) if os.path.isfile(x) and os.path.normpath(x) != os.path.normpath(src)), "")
                    if nxt:
                        d2 = probe(nxt)["dur"] or 0
                        paths.append(f1 if grab_frame(nxt, min(1.0, d2 / 2) if d2 else 0, f1) else None)
                        fl_ = raw.get("files") or []
                        n_cl = len(fl_) if any(os.path.normpath(x) == os.path.normpath(src) for x in fl_) else 1 + len(fl_)
                        msg = f"{n_cl} clips will be joined, in the order shown on the timeline."
                    else:
                        paths.append(None)
                        msg = "Add at least one more clip to join."
                elif spec["id"] in ("zoompan", "blur"):
                    t0 = (raw["__f"] * dur) if (raw.get("__f") is not None and dur) else (dur / 3 if dur else 0)
                    t0 = min(max(0.0, t0), max(0.0, dur - 0.2)) if dur else 0
                    f0, f1 = os.path.join(tmpd, f"b{n}.png"), os.path.join(tmpd, f"a{n}.png")
                    paths.append(f0 if grab_frame(src, t0, f0, box=(raw["__w"] - 10, raw["__h"] - 5)) else None)
                    try:
                        o2 = convert_opts(spec, raw)
                    except ValueError:
                        o2 = None
                    if o2 is not None and preview_frame(spec, o2, src, t0, f1):
                        paths.append(f1)
                        msg = f"Result at {int(t0 // 60)}:{t0 % 60:04.1f}"
                    else:
                        paths.append(None)
                        msg = "Move along the timeline and add markers to see the result."
                elif spec["id"] != "crop":
                    t0 = raw["__t"] if raw.get("__t") is not None else ((raw["__f"] * dur) if (raw.get("__f") is not None and dur) else (dur / 3 if dur else 0))
                    t0 = min(max(0.0, t0), max(0.0, dur - 0.2)) if dur else 0
                    f0, f1 = os.path.join(tmpd, f"b{n}.png"), os.path.join(tmpd, f"a{n}.png")
                    paths.append(f0 if grab_frame(src, t0, f0, box=None) else None)
                    try:
                        o2 = convert_opts(spec, raw)
                    except ValueError:
                        o2 = None
                        msg = "Fill in the options to see the preview."
                    if o2 is not None:
                        ok2 = preview_frame(spec, o2, src, t0, f1)
                        paths.append(f1 if ok2 else None)
                        if ok2:
                            w1, h1 = png_size(f1)
                            w0, h0 = png_size(f0)
                            msg = (f"Size: {w0}x{h0}  ->  {w1}x{h1}" if (w0 and w1) else "") + (f"\nPreview at {fmt_ms(t0)}" if dur else "")
                        else:
                            msg = "No preview for these settings (or this kind of operation) - Run will still work."
                else:
                    o = {k: (str(raw[k]).strip() or next(x for x in spec["opts"] if x["key"] == k)["default"]) for k in ("w", "h", "x", "y")}
                    f = os.path.join(tmpd, f"c{n}.png")
                    tc = min(max(0.0, (raw["__f"] * dur) if (raw.get("__f") is not None and dur) else (dur / 3 if dur else 0)), max(0.0, dur - 0.2)) if dur else 0
                    ok = grab_frame(src, tc, f, crop_filter(o), box=(raw["__w"] - 10, raw["__h"] - 5))
                    paths.append(f if ok else None)
                    msg = "" if ok else "These crop values don't work yet - check the width, height and offsets."
                    # the whole frame (for the draggable box); only re-made when the moment or the picture size changes
                    key_ = (src, round(tc, 2), raw["__w"], raw["__h"])
                    if st.get("full_key") != key_ or not os.path.exists(st.get("full_png", "")):
                        ff_ = os.path.join(tmpd, f"full{n}.png")
                        if grab_frame(src, tc, ff_, box=(raw["__w"] - 10, raw["__h"] - 5)):
                            st["full_key"], st["full_png"] = key_, ff_
                    pi_ = probe(src)
                    st["srcwh"] = (pi_["w"], pi_["h"])
                    paths.append(st.get("full_png"))
            except Exception as e:  # noqa: BLE001
                msg = f"No preview: {e}"
            q.put(("call", lambda: show(n, paths, msg)))

        def show(n, paths, msg):
            if n != st["n"] or not top_.winfo_exists():
                return
            if zp_ed is not None:
                try:
                    zp_ed["start_proxy"](cur_src())
                except Exception as e:  # noqa: BLE001
                    write_log(f"zoom and pan preview copy: {e!r}")
                if zp_ed["active"]() and zp_ed["live"]():
                    return
            st["imgs"] = []
            loaded = []
            for pth in paths + [None] * (len(labels) - len(paths)):
                try:
                    loaded.append(tk.PhotoImage(file=pth) if pth else None)
                except tk.TclError:
                    loaded.append(None)
            if pair:  # same shrink factor for both so a smaller result really looks smaller
                kk = max([1] + [max(-(-i_.width() // (dim["w"] - 10)), -(-i_.height() // (dim["h"] - 5))) for i_ in loaded if i_ is not None])
                ks = [kk] * len(loaded)
            else:
                ks = [max(1, -(-i_.width() // (dim["w"] - 10)), -(-i_.height() // (dim["h"] - 5))) if i_ is not None else 1 for i_ in loaded]
            for lab, img, k in zip(labels, loaded, ks):
                if img is not None and k > 1:
                    img = img.subsample(k, k)
                if img:
                    st["imgs"].append(img)
                    lab.configure(image=img, text="")
                else:
                    lab.configure(image="", text="(no preview)")
            note.configure(text=msg)
            if crop_ed is not None:
                crop_ed["set_image"](paths[1] if len(paths) > 1 else None, st.get("srcwh"))
            if zp_ed is not None:
                zp_ed["set_image"](paths[0] if paths else None)
            if area_ed is not None:
                area_ed["set_image"](paths[0] if paths else None)

        def kick():
            st["after"] = None
            if not top_.winfo_exists():
                return
            st["n"] += 1
            try:
                raw = {k: g() for k, g in getters.items()}
            except Exception:  # noqa: BLE001
                return
            raw["__focus"] = st["focus"]
            raw["__w"], raw["__h"] = dim["w"], dim["h"]
            raw["__t"] = st.get("focus_t") if (spec["id"] == "gif" or spec["id"] in _FX_IDS) else None  # GIF and the effects: show the frame at the handle you moved last
            raw["__f"] = pos_var.get() if pos_var is not None else None  # "Preview at" position (0..1)
            note.configure(text="Updating…")
            threading.Thread(target=work, args=(st["n"], raw), daemon=True).start()

        def later(*_):
            if zp_ed is not None and zp_ed["live"]():  # Zoom & Pan: drawn at once from the in-memory copy
                return
            if st["after"]:
                try:
                    top_.after_cancel(st["after"])
                except tk.TclError:
                    pass
            st["after"] = top_.after(200 if strip_cfg else (350 if pos_var is not None else 600), kick)
        pos_cb["f"] = later
        if spec["id"] in _FX_IDS and "effect" in tkvars and "amt" in tkvars:  # picking another effect resets Strength / Second setting to that effect's own defaults
            def fx_defaults(*_):
                ent_ = next((e_ for e_ in FX[spec["id"]] if e_[0] == tkvars["effect"].get()), None)
                if ent_ is not None:
                    tkvars["amt"].set(str(ent_[1]))
                    if "amt2" in tkvars:
                        tkvars["amt2"].set(str(ent_[2]))
            tkvars["effect"].trace_add("write", fx_defaults)
            if spec["id"] == "fixups" and "area" in tkvars:
                area_ed = area_editor(holds[0], tkvars, dim)
                arow = ttk.Frame(box)
                arow.pack(fill="x", pady=(0, 4), before=note)
                ttk.Button(arow, text="Undo last box", command=area_ed["undo"]).pack(side="left", padx=(0, 6))
                ttk.Button(arow, text="Clear boxes", command=area_ed["clear"]).pack(side="left", padx=(0, 8))
                ttk.Label(arow, text="Each box you draw takes the Start / End on the film strip.", style="Muted.TLabel").pack(side="left")

                def fx_area_mode(*_):
                    area_ed["show"](tkvars["effect"].get().startswith("Remove a logo"))
                tkvars["effect"].trace_add("write", fx_area_mode)
                fx_area_mode()
        if spec["id"] == "blur" and pos_var is not None and "shapes" in tkvars and sbox is not None:
            try:
                zp_ed = blur_editor(top_, box, sbox, holds[0], tkvars, pos_var, st, dim, later, before=note, result_lab=labels[1], note=note, src_fn=cur_src)
                st["resize_strip"] = lambda sw, th=None: zp_ed["resize"](sw - 4)
            except Exception as e:  # noqa: BLE001
                write_log(f"blur editor setup failed: {e!r}")
        if spec["id"] == "zoompan" and pos_var is not None and "keys" in tkvars:
            try:
                zp_ed = zoompan_editor(top_, box, holds[0], tkvars, pos_var, st, dim, later, before=note, result_lab=labels[1], note=note, src_fn=cur_src)
                st["resize_tl"] = zp_ed["resize"]
            except Exception as e:  # noqa: BLE001
                write_log(f"zoom and pan editor setup failed: {e!r}")

        # Trim only: the dialog can be stretched. Everything extra goes to the preview and the
        #  film strip (the picture is re-made at the new size, the strip is re-tiled wider).
        rz = {"after": None}

        def apply_size():
            rz["after"] = None
            if not top_.winfo_exists():
                return
            # how much bigger the window is than the size its contents ask for = room to give to the preview
            if sbox is not None and st.get("resize_strip"):  # the strip follows the window width
                sw_ = max(560, top_.winfo_width() - 60)
                if abs(sw_ - rz.get("sw", 0)) > 8:
                    rz["sw"] = sw_
                    st["resize_strip"](sw_, 70)
            nw = max(base_w, dim["w"] + top_.winfo_width() - top_.winfo_reqwidth())
            nh = max(base_h, dim["h"] + (top_.winfo_height() - top_.winfo_reqheight()) // max(1, len(holds)))  # extra height is shared between the pictures
            if abs(nw - dim["w"]) < 8 and abs(nh - dim["h"]) < 8:
                return
            dim["w"], dim["h"] = nw, nh
            for h_ in holds:
                h_.configure(width=nw, height=nh)
            note.configure(wraplength=nw + 10)
            if st.get("resize_strip") and sbox is None:
                st["resize_strip"](nw)
            if st.get("resize_tl"):
                st["resize_tl"](nw)
            later()

        def on_resize(e):
            if e.widget is not top_:
                return
            if rz["after"]:
                try:
                    top_.after_cancel(rz["after"])
                except tk.TclError:
                    pass
            rz["after"] = top_.after(300, apply_size)
        top_.bind("<Configure>", on_resize, add="+")

        def cleanup(e):
            if e.widget is top_:
                shutil.rmtree(tmpd, ignore_errors=True)
        for v in tkvars.values():
            v.trace_add("write", later)
        top_.bind("<Destroy>", cleanup, add="+")
        top_.bind("<<FilesChanged>>", later, add="+")
        kick()

    # ------------------------------------------------------------------ finish up
    for cat in ["Favourites"] + CATEGORIES:
        build_cat(cat)
    show_cat()
    # If ffmpeg/ffprobe are missing, ask the user and run install_ffmpeg in the background, then restart the app.
    def offer_ffmpeg_install():
        if IS_MAC:
            cmd = "brew install ffmpeg"
            try:
                root.clipboard_clear()
                root.clipboard_append(cmd)
            except tk.TclError:
                pass
            messagebox.showwarning(APP, "ffmpeg was not found on this Mac.\n\nOpen Terminal and run:\n\n    " + cmd + "\n\n(The command has been copied - just paste it. "
                                   "If you don't have Homebrew, get it from https://brew.sh first.) Then restart this app.")
            return
        if os.name != "nt":
            messagebox.showwarning(APP, "ffmpeg / ffprobe were not found on PATH. Install ffmpeg with your package manager, then restart.")
            return
        if not messagebox.askyesno(APP, "ffmpeg is needed to process video and audio, and it is not installed on this computer.\n\n"
                                   "Download it now? (about 100 MB, saved in your user folder, no admin rights needed)"):
            return
        dlg = tk.Toplevel(root)
        dlg.title("Installing ffmpeg")
        dlg.transient(root)
        dlg.resizable(False, False)
        dlg.protocol("WM_DELETE_WINDOW", lambda: None)
        msg_var = tk.StringVar(value="Starting…")
        ttk.Label(dlg, textvariable=msg_var, width=52).pack(padx=20, pady=(18, 6))
        bar = ttk.Progressbar(dlg, length=380, maximum=100)
        bar.pack(padx=20, pady=(0, 18))
        res = {}

        def work():
            res["ok"], res["msg"] = install_ffmpeg(lambda fr, tx: (bar.configure(value=fr * 100), msg_var.set(tx)))

        t = threading.Thread(target=work, daemon=True)
        t.start()

        def poll():
            if t.is_alive():
                dlg.after(150, poll)
                return
            dlg.destroy()
            if res.get("ok"):
                messagebox.showinfo(APP, "ffmpeg is installed. The app will now restart.")
                cmd = [sys.executable] if FROZEN else [sys.executable, str(Path(__file__).resolve())]
                subprocess.Popen(cmd, creationflags=NO_WINDOW if FROZEN else 0)
                root.destroy()
            else:
                messagebox.showerror(APP, res.get("msg", "Install failed."))
        poll()

    apply_styles()
    register_drop_tree(root)
    title_bar()
    try:
        ico = RES_DIR / "app.ico"
        if ico.exists() and os.name == "nt":
            root.iconbitmap(default=str(ico))
    except Exception:  # noqa: BLE001
        pass
    ver = ff_version() if have_ff else ""
    extras = []
    if not sv_ttk:
        extras.append("modern theme off (pip install sv-ttk)")
    if not dnd:
        extras.append("drag-and-drop off (pip install tkinterdnd2)")
    status_var.set(tr("Ready") + (f"   |   ffmpeg {ver}" if ver else "") + ("   |   " + "; ".join(extras) if extras else ""))
    if not have_ff:
        refresh_info()
        root.after(300, offer_ffmpeg_install)
    # Background thread asks GitHub's releases API for the latest tag; if newer than VERSION, shows a clickable notice. Silent on any network error.
    def check_update():
        """Ask GitHub for the latest release (background thread); prompt only if a newer one exists."""
        def work():
            try:
                import urllib.request
                req = urllib.request.Request(f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest", headers={"User-Agent": "OM-Video-Studio"})
                with urlopen_robust(req, timeout=8) as r:
                    data = json.loads(r.read().decode("utf-8"))
                tag = str(data.get("tag_name", "")).lstrip("vV")
                parse = lambda v: tuple(int(x) for x in re.findall(r"\d+", v)[:3])  # noqa: E731
                if tag and parse(tag) > parse(VERSION):
                    url = data.get("html_url") or f"https://github.com/{GITHUB_REPO}/releases/latest"

                    def ask():
                        if messagebox.askyesno(APP, f"Version {tag} is available (you have {VERSION}).\n\nOpen the download page?"):
                            import webbrowser
                            webbrowser.open(url)
                    root.after(0, ask)
            except Exception as e:  # noqa: BLE001  (offline / no releases yet is normal)
                write_log(f"Update check skipped: {type(e).__name__}")
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------------ documentation screenshots
    #  `python om_video_studio.py --docshots [folder]` opens every tool's window with a sample file and saves a screenshot of each
    #  (Windows only; pure standard library: screen capture via ctypes, PNG written with zlib). Used to build docs/ABOUT.md.
    def run_docshots():
        import ctypes
        import struct
        import zlib
        from ctypes import wintypes
        i_ = sys.argv.index("--docshots")
        outdir = Path(sys.argv[i_ + 1]) if len(sys.argv) > i_ + 1 and not sys.argv[i_ + 1].startswith("--") else Path(__file__).resolve().parent / "docshots"
        outdir.mkdir(parents=True, exist_ok=True)
        medir = outdir / "media"
        medir.mkdir(exist_ok=True)
        logf = outdir / "docshots_log.txt"
        logf.write_text("", encoding="utf-8")

        def dlog(msg):
            with open(logf, "a", encoding="utf-8") as fh:
                fh.write(msg + "\n")

        here = Path(__file__).resolve().parent
        clip = next((c for c in (here / "docshots_media" / "OM_Test_Clip_A_15s.mp4", here / "docs" / "test-media" / "OM_Test_Clip_A_15s.mp4") if c.exists()), None)
        photo = next((c for c in (here / "docshots_media" / "OM_Test_Photo.jpg", here / "docs" / "test-media" / "OM_Test_Photo.jpg") if c.exists()), None)
        if clip is None:
            dlog("ERROR: OM_Test_Clip_A_15s.mp4 not found (put it in a docshots_media folder next to this file).")
            return
        mp3, srt = medir / "sample.mp3", medir / "sample.srt"
        if not mp3.exists():
            subprocess.run([FFMPEG, "-y", "-v", "error", "-i", str(clip), "-vn", "-c:a", "libmp3lame", "-q:a", "4", str(mp3)], creationflags=NO_WINDOW)
        srt.write_text("1\n00:00:01,000 --> 00:00:04,000\nHello from O.M. Video Studio\n\n2\n00:00:05,000 --> 00:00:08,000\nSample subtitle\n", encoding="utf-8")
        for nm in ("showinfo", "showwarning", "showerror", "askyesno", "askokcancel", "askyesnocancel"):
            setattr(messagebox, nm, lambda *a, **k: True)
        # Clean slate so the pictures show the real defaults, not this PC's last-used values, favourites or folders.
        settings["last"], settings["favs"], settings["recent"] = {}, [], []
        globals()["save_settings"] = lambda *a, **k: None
        out_var.set("C:\\Users\\You\\Videos\\Edited")

        user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
        user32.GetDC.restype, user32.GetDC.argtypes = wintypes.HDC, [wintypes.HWND]
        user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
        user32.GetAncestor.restype, user32.GetAncestor.argtypes = wintypes.HWND, [wintypes.HWND, wintypes.UINT]
        gdi32.CreateCompatibleDC.restype, gdi32.CreateCompatibleDC.argtypes = wintypes.HDC, [wintypes.HDC]
        gdi32.CreateCompatibleBitmap.restype, gdi32.CreateCompatibleBitmap.argtypes = wintypes.HBITMAP, [wintypes.HDC, ctypes.c_int, ctypes.c_int]
        gdi32.SelectObject.restype, gdi32.SelectObject.argtypes = wintypes.HGDIOBJ, [wintypes.HDC, wintypes.HGDIOBJ]
        gdi32.BitBlt.restype = wintypes.BOOL
        gdi32.BitBlt.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD]
        gdi32.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]
        gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        gdi32.DeleteDC.argtypes = [wintypes.HDC]

        def write_png(path, w, h, rgb):
            raw = b"".join(b"\x00" + rgb[y * w * 3:(y + 1) * w * 3] for y in range(h))

            def chunk(t, d):
                return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
            with open(path, "wb") as fh:
                fh.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))

        # Screenshot of one window exactly as it looks on screen (title bar included).
        def grab(win, name):
            win.update_idletasks()
            win.update()
            hwnd = user32.GetAncestor(win.winfo_id(), 2)
            rect = wintypes.RECT()
            try:
                ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(hwnd), 9, ctypes.byref(rect), ctypes.sizeof(rect))
            except Exception:  # noqa: BLE001
                user32.GetWindowRect(hwnd, ctypes.byref(rect))
            w, h = rect.right - rect.left, rect.bottom - rect.top
            if w <= 0 or h <= 0:
                raise RuntimeError("empty window rectangle")
            hdc = user32.GetDC(None)
            mdc = gdi32.CreateCompatibleDC(hdc)
            bmp = gdi32.CreateCompatibleBitmap(hdc, w, h)
            gdi32.SelectObject(mdc, bmp)
            gdi32.BitBlt(mdc, 0, 0, w, h, hdc, rect.left, rect.top, 0x00CC0020 | 0x40000000)  # SRCCOPY | CAPTUREBLT
            bih = struct.pack("<IiiHHIIiiII", 40, w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
            buf = ctypes.create_string_buffer(w * h * 4)
            gdi32.GetDIBits(mdc, bmp, 0, h, buf, bih, 0)
            gdi32.DeleteObject(bmp)
            gdi32.DeleteDC(mdc)
            user32.ReleaseDC(None, hdc)
            data = buf.raw
            rgb = bytearray(w * h * 3)
            rgb[0::3], rgb[1::3], rgb[2::3] = data[2::4], data[1::4], data[0::4]
            write_png(str(outdir / (name + ".png")), w, h, bytes(rgb))
            dlog(f"saved {name}.png {w}x{h}")

        def sample_for(spec):
            k = spec["kind"]
            if k == "audio":
                return str(mp3)
            if k == "sub":
                return str(srt)
            if k == "image":
                return str(photo or clip)
            return str(clip)

        def steps():
            root.geometry("1280x900+20+20")
            root.update()
            yield 1500
            set_path(str(clip))
            yield 600
            grab(root, "main")
            for n, cat in enumerate(CATEGORIES, 1):
                cat_var.set(cat)
                show_cat()
                root.update()
                yield 600
                try:
                    grab(root, f"cat_{n:02d}")
                except Exception as e:  # noqa: BLE001
                    dlog(f"cat {cat}: {e}")
            for spec in OPS:
                before = {x for x in root.winfo_children() if isinstance(x, tk.Toplevel)}
                try:
                    set_path(sample_for(spec))
                    yield 300
                    open_dialog(spec)
                    heavy = spec["id"] in STRIP_OPS
                    yield 7000 if heavy else (3500 if any(k[0] == spec["id"] for k in SLIDERS) or spec["id"] in SAMPLE_OPS else 1500)
                    new = [x for x in root.winfo_children() if isinstance(x, tk.Toplevel) and x not in before]
                    if not new:
                        dlog(f"{spec['id']}: no window opened")
                        continue
                    top = new[-1]
                    top.geometry("+10+10")
                    top.lift()
                    top.update()
                    yield 400
                    grab(top, spec["id"])
                except Exception as e:  # noqa: BLE001
                    dlog(f"{spec['id']}: ERROR {e!r}")
                finally:
                    for x in [x for x in root.winfo_children() if isinstance(x, tk.Toplevel) and x not in before]:
                        try:
                            x.destroy()
                        except Exception:  # noqa: BLE001
                            pass
                yield 300
            try:
                show_about()
                yield 1000
                abt = [x for x in root.winfo_children() if isinstance(x, tk.Toplevel)][-1]
                abt.geometry("+10+10")
                abt.update()
                yield 300
                grab(abt, "about")
                abt.destroy()
            except Exception as e:  # noqa: BLE001
                dlog(f"about: ERROR {e!r}")
            dlog("DONE")
            (outdir / "DONE.txt").write_text("done", encoding="utf-8")

        gen = steps()

        def tick():
            try:
                delay = next(gen)
            except StopIteration:
                root.destroy()
                return
            except Exception as e:  # noqa: BLE001
                dlog(f"STOPPED: {e!r}")
                return
            root.after(delay if isinstance(delay, int) else 500, tick)
        tick()

    # Close the splash once it has been up for at least ~2 s, then show the main window.
    def end_splash():
        try:
            if splash["win"] is not None:
                splash["win"].destroy()
            root.deiconify()
            root.lift()
            root.focus_force()
            title_bar()
        except Exception:  # noqa: BLE001
            pass
    if splash["win"] is not None:
        root.after(max(50, int(2000 - (time.time() - splash["t0"]) * 1000)), end_splash)
    root.after(2600, refresh_all)

    pump()
    if "--docshots" in sys.argv and os.name == "nt":
        root.after(3500, run_docshots)  # documentation screenshot run: no update check, no sounds
    else:
        root.after(3000, check_update)
        if have_ff:
            root.after(200, play_startup_sound)
    root.mainloop()


# --- 13. SELF-TEST & COMMAND-LINE ------------------------------------------
#  `python om_video_studio.py --selftest [ids] [--full] [--gpu]`
#    generates a tiny test clip/audio/image/subtitle/LUT with ffmpeg, then runs
#    every (or the listed) operation through execute() and reports PASSED /
#    FAILED / SKIPPED. CI runs `--selftest trim,split,convert,compress,extract,
#    thumb,extras` before building the installer; 'extras' = selftest_extras().
# --------------------------------------------------------------------------- self-test
# Non-ffmpeg checks: translations cover every op/option/category, tr() behaviour, ping sounds are distinct, full-report file naming/contents, settings helpers etc. Each check() prints OK/FAIL.
def selftest_extras():
    """Tests for copy-command, preview frames, file resolving and the job queue."""
    if not refresh_tools():
        print("ffmpeg/ffprobe not found")
        return 1
    work = Path(tempfile.mkdtemp(prefix="ffextra_"))
    fails = []

    def check(name, cond, detail=""):
        print(("ok   " if cond else "FAIL ") + name, detail if not cond else "", flush=True)
        if not cond:
            fails.append(name)
    clip, clip2 = work / "a clip.mp4", work / "b.mp4"
    for c_, sz in ((clip, "640x360"), (clip2, "320x240")):
        subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc=duration=4:size={sz}:rate=25", "-f", "lavfi",
                        "-i", "sine=duration=4", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(c_)], check=True)
    check("fmt_ms", fmt_ms(82.4) == "001:22:400" and fmt_ms(0) == "000:00:000" and fmt_ms(3599.9996) == "060:00:000", fmt_ms(82.4))
    check("tsec min:sec:ms", abs(tsec("001:22:400") - 82.4) < 1e-9 and tsec("1:02:03") == 3723 and tsec("90") == 90 and tsec("1:02:03.5") == 3723.5 and tsec("") == 0)
    check("tsec round trip", all(abs(tsec(fmt_ms(x)) - x) < 0.0006 for x in (0, 0.5, 44, 81.4, 241.2, 3600.123)))
    env_ = {"iw": 640, "ih": 360, "ow": 360, "oh": 360}
    check("eval_expr", eval_expr("min(iw,ih)", env_) == 360 and eval_expr("(iw-ow)/2", env_) == 140 and eval_expr("ih/2", env_) == 180
          and eval_expr("640", env_) == 640 and eval_expr("__import__('os')", env_) is None and eval_expr("iw/0", env_) is None and eval_expr("abc", env_) is None)
    bad = []
    for (oid, key), (kind, lo_, hi_) in SLIDERS.items():
        sp = find_op(oid)
        o_ = next((x for x in sp["opts"] if x["key"] == key), None) if sp else None
        if o_ is None:
            bad.append(f"{oid}.{key} missing")
        elif kind in ("pos", "posend") and o_["type"] != "text":
            bad.append(f"{oid}.{key} time slider on a {o_['type']} box")
        elif kind not in ("pos", "posend") and o_["type"] not in ("int", "float", "text"):
            bad.append(f"{oid}.{key} bad type")
    check("SLIDERS match real options", not bad, str(bad))
    trim, crop = find_op("trim"), find_op("crop")
    check("find_op", trim is not None and crop is not None and find_op("nope") is None)
    topts = convert_opts(trim, {**default_opts(trim), "start": "1", "end": "3"})
    text = format_commands(trim, topts, str(clip), str(work / "out"))
    check("format_commands trim", text.startswith("ffmpeg -y") and "-ss 1" in text and "a clip_trim.mp4" in text and '"' in text, text)
    # multi-section trim: three kept ranges (one overlapping) are cut and joined; total length is the merged sum
    mc = Ctx(str(clip), str(work / "out"), None)
    mo = dict(start="0", end="1", more="0.5-1.5; 2-2.5; 3-", mode="Re-encode (exact cut)")
    mj = b_trim(mo, mc)[0]
    check("multi trim: merged length", abs(mj["dur"] - (1.5 + 0.5 + (mc.dur - 3))) < 0.01, str(mj["dur"]))
    check("multi trim: concat filter", "concat=n=3" in " ".join(mj["args"]), " ".join(mj["args"]))
    try:
        parse_ranges("5-3", 30)
        check("parse_ranges rejects end before start", False)
    except ValueError:
        check("parse_ranges rejects end before start", True)
    check("merge_ranges", merge_ranges([(10, 12), (2, 5), (4, 6)]) == [(2, 6), (10, 12)])
    check("format_commands has no internal flags", "-progress" not in text and "-nostats" not in text, text)
    copts = convert_opts(crop, {**default_opts(crop), "w": "min(iw,ih)", "h": "ih/2"})
    check("crop_filter escapes commas", "min(iw\\,ih)" in crop_filter(copts), crop_filter(copts))
    f1, f2 = work / "f1.png", work / "f2.png"
    check("grab_frame plain", grab_frame(str(clip), 1.0, str(f1)) and f1.stat().st_size > 500)
    check("grab_frame crop", grab_frame(str(clip), 1.0, str(f2), crop_filter(copts)) and f2.stat().st_size > 500)
    check("grab_frame bad filter fails cleanly", not grab_frame(str(clip), 1.0, str(work / "f3.png"), "crop=notanumber"))
    check("grab_frame past end does not hang", isinstance(grab_frame(str(clip), 99.0, str(work / "f4.png")), bool))
    check("resolve single", resolve_files(trim, {}, str(clip))[0] == [str(clip)])
    check("resolve missing", resolve_files(trim, {}, str(work / "none.mp4"))[2] is not None)
    fl, _, err = resolve_files(trim, {}, "", [str(clip), str(clip2)])
    check("resolve multi", fl == [str(clip), str(clip2)] and err is None)
    fl, _, err = resolve_files(trim, {}, str(work))
    check("resolve folder", len(fl) == 2 and err is None, str(fl))
    join = find_op("join")
    fl, o2, err = resolve_files(join, {"files": []}, "", [str(clip), str(clip2)])
    check("resolve folder_one with multi", fl == [str(clip)] and o2["files"] == [str(clip2)], str((fl, o2)))
    for oid in ("resize", "rotate", "social", "blur"):
        sp_ = find_op(oid)
        pf = work / f"pv_{oid}.png"
        check("preview_frame " + oid, preview_frame(sp_, convert_opts(sp_, default_opts(sp_)), str(clip), 1.0, str(pf)))
    check("preview_frame fails cleanly when it can't", not preview_frame(find_op("join"), {"files": []}, str(clip), 1.0, str(work / "pv_join.png")))
    ss = find_op("slideshow")
    photos = []
    for i_ in range(3):
        pp = work / f"photo{i_}.png"
        subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc=size=400x300:rate=1,hue=h={i_ * 60}", "-frames:v", "1", str(pp)], check=True)
        photos.append(str(pp))
    sopts = convert_opts(ss, {**default_opts(ss), "secs": "1", "tr": "0.3", "files": photos})
    fl, o3, err = resolve_files(ss, sopts, str(clip))  # input box holds a VIDEO, photos listed in the window
    check("slideshow: listed photos used when input is a video", fl == [photos[0]] and o3["files"] == photos[1:] and err is None, str((fl, err)))
    fl, o3, err = resolve_files(ss, sopts, "")
    check("slideshow: listed photos used when input is empty", fl == [photos[0]] and err is None)
    photo_dir = work / "photos"
    photo_dir.mkdir()
    for pp in photos:
        shutil.copy(pp, photo_dir)
    fl, o3, err = resolve_files(ss, convert_opts(ss, {**default_opts(ss), "files": [photos[0]]}), str(photo_dir))
    check("slideshow: folder + extra photos", len(fl) == 1 and len(o3["files"]) == 3 and err is None, str((fl, o3)))
    fl, o3, err = resolve_files(ss, sopts, "")
    ok_, fail_, outs_ = execute(ss, o3, fl, str(work / "ss"), lines_.append if False else (lambda m_: None), lambda f: None, threading.Event())
    check("slideshow runs from listed photos", ok_ == 1 and fail_ == 0 and outs_ and os.path.exists(outs_[0]), str((ok_, fail_, outs_)))
    jn = find_op("join")
    two = convert_opts(jn, {**default_opts(jn), "files": [str(clip), str(clip2)]})
    fl, o4, err = resolve_files(jn, two, "")
    check("join: listed clips used when input is empty", fl == [str(clip)] and o4["files"] == [str(clip2)] and err is None, str((fl, o4, err)))
    ok_, fail_, outs_ = execute(jn, o4, fl, str(work / "jn"), lambda m_: None, lambda f: None, threading.Event())
    check("join runs from listed clips", ok_ == 1 and fail_ == 0 and outs_ and os.path.exists(outs_[0]), str((ok_, fail_)))
    fl, o4, err = resolve_files(jn, convert_opts(jn, {**default_opts(jn), "files": [str(clip2)]}), str(clip))
    check("join: valid input stays first", fl == [str(clip)] and o4["files"] == [str(clip2)])
    rz = find_op("resize")
    port = work / "portrait.mp4"
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=duration=1:size=360x640:rate=25", "-pix_fmt", "yuv420p", str(port)], check=True)

    def rz_size(src_, **kw):
        o_ = convert_opts(rz, {**default_opts(rz), **kw})
        r_ = execute(rz, o_, [str(src_)], str(work / "rz"), lambda m_: None, lambda f: None, threading.Event())
        return (probe(r_[2][0])["w"], probe(r_[2][0])["h"]) if r_[0] == 1 else None
    check("resize 240p landscape", rz_size(clip, preset="240p") == (426, 240), str(rz_size(clip, preset="240p")))
    check("resize 720p never enlarges", rz_size(clip, preset="720p (HD)") == (640, 360), str(rz_size(clip, preset="720p (HD)")))
    check("resize 720p enlarge allowed", rz_size(clip, preset="720p (HD)", noup=False) == (1280, 720))
    check("resize 320p portrait uses short side", rz_size(port, preset="320p") == (320, 568), str(rz_size(port, preset="320p")))
    check("resize custom boxes", rz_size(clip, preset=RES_CUSTOM, width="200", height="-2") == (200, 112))
    check("resize presets cover 320p..8K", "320p" in RES and "4320p (8K)" in RES and RES["2160p (4K)"] == 2160)
    fbig = work / "big.png"
    check("grab_frame box=None keeps full size", grab_frame(str(clip), 1.0, str(fbig), box=None) and png_size(str(fbig)) == (640, 360), str(png_size(str(fbig))))
    pw, ph = png_size(str(f1))
    check("png_size", pw > 0 and ph > 0, str((pw, ph)))
    lines = []
    ev = threading.Event()
    prog = []
    items = [dict(spec=trim, opts=topts, files=[str(clip), str(clip2)], outdir=str(work / "q")),
             dict(spec=crop, opts=copts, files=[str(clip)], outdir=str(work / "q"))]
    ok, fail, outs = run_queue(items, lines.append, prog.append, ev)
    check("run_queue results", ok == 3 and fail == 0 and len(outs) == 3 and all(os.path.exists(o) for o in outs), str((ok, fail, outs, lines[-5:])))
    check("run_queue progress ends at 1", prog and prog[-1] == 1.0)
    check("LAST_CMDS filled", len(LAST_CMDS) == 1 and LAST_CMDS[0].startswith("ffmpeg -y"), str(LAST_CMDS))
    ev.set()
    ok, fail, outs = run_queue(items, lines.append, lambda f: None, ev)
    check("run_queue honours cancel", ok == 0 and fail == 0 and outs == [])
    shutil.rmtree(work, ignore_errors=True)
    # ---- languages: every language must cover every operation, category and option text
    cats = {sp["cat"] for sp in OPS} | {"Favourites"}
    need = cats | {sp["label"] for sp in OPS} | {o["label"] for sp in OPS for o in sp["opts"]}
    check("14 languages listed", len(LANGS) == 14 and "en" in LANGS, str(len(LANGS)))
    for code in LANGS:
        if code == "en":
            continue
        tbl = TR.get(code, {})
        miss = [k for k in need if k not in tbl]
        check(f"language {code}: all operations/options translated", not miss, str(miss[:3]))
        check(f"language {code}: templates keep their placeholders", all(k.count("{}") == v.count("{}") for k, v in tbl.items()))
    set_lang("de")
    check("tr: plain text", tr("Cancel") == TR["de"]["Cancel"])
    check("tr: button label wrapped before the bracket", tr("Resize") == TR["de"]["Resize"] and "\n(" in tr("Change speed\n(slow-mo / time-lapse)"))
    check("tr: template", tr("Running: Resize") == "Läuft: " + TR["de"]["Resize"], tr("Running: Resize"))
    check("tr: icon + category", tr("\U0001F3AC  Video").endswith(TR["de"]["Video"]))
    check("tr: unknown text stays English", tr("Some unknown text") == "Some unknown text")
    set_lang("en")
    check("tr: English is untouched", tr("Cancel") == "Cancel")
    set_lang("xx")
    check("tr: unknown language falls back to English", LANG["code"] == "en")
    # ---- completion sounds
    import wave
    lens = {}
    for k in SOUNDS:
        f = sound_file(k)
        with wave.open(str(f)) as w_:
            lens[k] = w_.getnframes() / w_.getframerate()
    check("three different sounds exist", len(set(round(v, 2) for v in lens.values())) == 3, str(lens))
    check("batch chime is longer than the single ping", lens["batch"] > lens["job"] + 0.3)
    check("ping kinds", ping_kind(1, 0, False) == "job" and ping_kind(3, 0, True) == "batch" and ping_kind(0, 2, False) == "error")
    os.environ["OM_NO_OPEN"] = "1"
    pr = find_op("probe")
    work.mkdir(exist_ok=True)  # earlier tests may have cleaned it up
    rclip = work / "rep src.mp4"
    r_ = subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=d=1:s=160x120", "-f", "lavfi", "-i", "sine=d=1", "-shortest", str(rclip)],
                   creationflags=NO_WINDOW, capture_output=True, text=True)
    if not rclip.exists():
        print("report clip not made:", r_.stderr[-300:] if hasattr(r_, "stderr") else "")
    rlog = []
    ok_, fail_, outs_ = execute(pr, {}, [str(rclip)], str(work / "rep"), rlog.append, lambda f: None, threading.Event())
    if not outs_:
        print("\n".join(rlog[-8:]), rclip.exists())
    rep = Path(outs_[0]) if outs_ else None
    check("report: file named 'full report <name>.txt' in the output folder", bool(rep) and rep.name == "full report rep src.txt" and rep.parent == work / "rep", str(outs_))
    txt = rep.read_text(encoding="utf-8") if rep and rep.exists() else ""
    check("report: has summary and full data", "FULL FILE REPORT" in txt and "Stream #0" in txt and '"streams"' in txt)
    ok2, fail2, outs2 = execute(pr, {}, [str(rclip)], str(work / "rep"), lambda m_: None, lambda f: None, threading.Event())
    check("report: second run does not overwrite", bool(outs2) and outs2[0] != outs_[0] and Path(outs2[0]).exists(), str(outs2))
    shutil.rmtree(work, ignore_errors=True)
    print("EXTRAS", "FAILED: " + ", ".join(fails) if fails else "all passed")
    return 1 if fails else 0


# Runs the operations (see banner above).
def selftest():
    wanted = [x for a_ in sys.argv[2:] if not a_.startswith("--") for x in a_.split(",") if x]
    if "extras" in wanted:
        wanted.remove("extras")
        sys.argv = sys.argv[:2] + [",".join(wanted)] + [a_ for a_ in sys.argv[3:] if a_.startswith("--")] if wanted else sys.argv[:2]
        rc = selftest_extras()
        return rc if not wanted else (rc or selftest())
    if not refresh_tools():
        print("ffmpeg/ffprobe not found")
        return 1
    work = Path(tempfile.mkdtemp(prefix="ffself_"))
    clip, music, pic = work / "clip.mp4", work / "music.mp3", work / "pic.png"
    sh = lambda a: subprocess.run([FFMPEG, "-nostdin", "-v", "error", "-y"] + a, check=True, stdin=subprocess.DEVNULL, timeout=120)  # noqa: E731
    srt = work / "subs.srt"
    srt.write_text("1\n00:00:00,500 --> 00:00:02,500\nHello test\n\n2\n00:00:03,000 --> 00:00:05,000\nSecond line\n", encoding="utf-8")
    cube = work / "id.cube"
    cube.write_text("LUT_3D_SIZE 2\n" + "\n".join(f"{r} {g} {b}" for b in (0, 1) for g in (0, 1) for r in (0, 1)) + "\n", encoding="utf-8")
    sh(["-f", "lavfi", "-i", "testsrc=duration=6:size=640x360:rate=25", "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
        "-i", str(srt), "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-c:s", "mov_text", "-t", "6", str(clip)])  # -t, not -shortest: newer ffmpeg can hang on -shortest with a subtitle input
    sh(["-f", "lavfi", "-i", "sine=frequency=220:duration=3", str(music)])
    sh(["-f", "lavfi", "-i", "testsrc=size=320x240", "-frames:v", "1", str(pic)])
    outdir = work / "out"
    outdir.mkdir()
    no_cancel = threading.Event()
    passed, failed, skipped = [], [], []
    full = "--full" in sys.argv
    gpu_test = "--gpu" in sys.argv
    only = [x for a_ in sys.argv[2:] if not a_.startswith("--") for x in a_.split(",") if x]
    if gpu_test:
        STATE["gpu"] = True
    for spec in OPS:
        if only and spec["id"] not in only:
            continue
        src = {"image": pic, "audio": music, "sub": srt}.get(spec["kind"], clip)
        raw = default_opts(spec)
        if spec["id"] == "zoompan":  # needs markers to do anything
            raw["keys"] = "Z 0 1; Z 1 2 slow end; P 0 50 50; P 1 30 40 steady"
        if spec["id"] == "timeline":  # needs a project: two clips on two video tracks (one small, faded), a picture, and a quiet music track
            tp = tl_new()
            tl_add(tp, str(clip), probe(str(clip)))
            tl_add_track(tp, "v")
            tl_add(tp, str(pic), probe(str(pic)), pos=1.0, track=tp["tracks"][0])
            tl_add(tp, str(music), probe(str(music)), pos=0.5)
            for tr_ in tp["tracks"]:
                for c_ in tr_["clips"]:
                    if c_["media"] == "i":
                        c_.update(sc=30, x=30, y=-30, fi=0.3, fo=0.3, dur=2.0)
                    if c_["media"] == "a" and not c_.get("g"):
                        c_.update(vol=60, fi=0.2, fo=0.2)
            tl_add_fx(tp, "grade", FX["grade"][0][0], 0.5, 1.5)  # a colour effect on an Effects track
            tl_add_fx(tp, "motion", FX["motion"][0][0], 0.2, 2.0)  # slow zoom in, stretched to the clip length
            tl_add_fx(tp, "looks", "Film grain", 1.0, 1.5)  # overlaps the first, so it gets its own effects track
            v0 = tp["tracks"][-1] if tp["tracks"][-1]["kind"] == "v" else next(t_ for t_ in tp["tracks"] if t_["kind"] == "v")
            e0 = max(c_["pos"] + c_["dur"] for c_ in v0["clips"])
            tl_add(tp, str(clip), probe(str(clip)), pos=e0, track=v0)  # a second clip straight after the first, to put transitions on the cut
            tl_add_fx(tp, "trans", "Crossfade (the next clip fades in)", e0, 0.8)
            tl_add_fx(tp, "trans", "Dip to black", e0 + 0.5, 0.6)
            pc_ = next(c_ for c_ in v0["clips"] if c_["media"] == "v" and c_["pos"] >= e0 - 0.01)  # the second clip plays twice as fast and backwards
            tl_set_speed(tp, pc_["id"], 2.0)
            tl_set_reverse(tp, pc_["id"], True)
            tx_ = tl_add_fx(tp, "text", "Lower third (name bar)", 0.4, 1.5)
            tx_["text"] = "Selftest: 50% off, it's here"
            raw["project"] = json.dumps(tp)
        if spec["id"] == "blur":  # the default (whole picture, box) is the plain ffmpeg path; test the shapes path with times too
            raw["kind"], raw["shapes"] = "Frosted glass", "R 10 10 40 40 @ 0.5-1.5; E 50 40 30 40; P 5,60 40,60 20,95 @ 1-"
        assets = {"audio": music, "image": pic, "sub": srt, "lut": cube, "video": clip, "any": music}
        for s in spec["opts"]:
            if s["type"] == "file" and not (spec["id"] == "chroma" and s["key"] == "bgimg"):
                raw[s["key"]] = str(assets[s["ftype"]])
            if s["type"] == "files":
                raw[s["key"]] = [str(pic if spec["kind"] == "image" else clip)]
        variants = [("", raw)]
        if full:
            for o_ in spec["opts"]:
                if o_["type"] == "choice":
                    for ch in o_["choices"]:
                        if str(ch) != str(raw.get(o_["key"])):
                            variants.append((f"[{o_['key']}={ch}]", {**raw, o_["key"]: ch}))
        for vtag, vraw in variants:
            name = spec["id"] + vtag
            lines = []
            print("testing", name, flush=True)
            try:
                ok, fail, outs = execute(spec, convert_opts(spec, vraw), [str(src)], str(outdir), lines.append, lambda f: None, no_cancel)
            except Exception as e:  # noqa: BLE001
                ok, fail, outs = 0, 1, []
                lines.append("EXCEPTION " + repr(e))
            text = "\n".join(lines)
            if fail and spec["id"] == "stabilise" and ("vidstab" in text.lower() or "no such filter" in text.lower()):
                skipped.append(name + " (no libvidstab in this ffmpeg build)")
            elif fail:
                failed.append((name, text[-400:]))
            else:
                missing = [o for o in outs if not os.path.exists(o)]
                (failed.append((name, "missing output " + str(missing))) if missing else passed.append(name))
        if gpu_test and STATE["gpu"] is False:
            print("GPU fallback triggered OK for", spec["id"], flush=True)
    print(f"PASSED {len(passed)}/{len(passed) + len(failed) + len(skipped)}: {', '.join(passed)}")
    for s in skipped:
        print("SKIPPED:", s)
    for n, t in failed:
        print(f"FAILED {n}:\n{t}\n")
    shutil.rmtree(work, ignore_errors=True)
    return 1 if failed else 0


# Entry point: --selftest runs tests, --list prints operations, otherwise open the GUI.
if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    if "--docshots" in sys.argv and os.name == "nt":
        try:
            import ctypes
            ctypes.windll.user32.SetProcessDPIAware()  # real pixels, so the screenshots are sharp and the capture rectangles line up
        except Exception:  # noqa: BLE001
            pass
    if "--list" in sys.argv:
        for o in OPS:
            print(f'{o["cat"]:18} {o["id"]:14} {o["label"]}')
        sys.exit(0)
    gui()
