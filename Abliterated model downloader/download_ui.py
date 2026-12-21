#!/usr/bin/env python3
"""A local web UI for download_models.py (Windows and Linux, no extra packages).

Run it and it opens a page in your browser:
    python download_ui.py              opens http://127.0.0.1:<port>/
    python download_ui.py --port 8765  fixed port
    python download_ui.py --no-browser print the address instead of opening it

The page lets you pick models from the catalog, choose where they are saved,
watch each file's progress, pause, resume and cancel, and search Hugging Face
for newer models to add to your own list (custom-models.json). Search can use
Hugging Face itself or Hugging Bay (huggingbay.xyz), an index of Hugging Face
models; files always come from Hugging Face and are checked against its sha256.

The server listens on 127.0.0.1 only and every request must carry a random key
that is part of the address it prints, so other sites and other machines
cannot drive it.
"""

from __future__ import annotations

import argparse
import ctypes
import fnmatch
import json
import os
import re
import secrets
import shutil
import string
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import download_models as dm  # noqa: E402

SETTINGS_PATH = os.path.join(HERE, "ui-settings.json")
CUSTOM_PATH = os.path.join(HERE, "custom-models.json")
PAGE_PATH = os.path.join(HERE, "download_ui.html")
DISCOVER_TERMS = ["abliterated", "uncensored", "heretic", "obliterated", "derestricted",
                  "lorablated", "decensored", "unbound", "josiefied"]
WEIGHT_EXT = (".gguf", ".safetensors", ".bin")
BAY = os.environ.get("HUGGING_BAY", "https://huggingbay.xyz").rstrip("/")
REPO_RE = re.compile(r"^[A-Za-z0-9][\w.-]*/[\w.-]+$")

lock = threading.RLock()
wake = threading.Event()


# ── Settings and the custom catalog ──────────────────────────────────────────

def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return default


def save_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2)
    os.replace(tmp, path)


settings = {
    "dest": os.path.join(HERE, "models"),
    "recent": [],
    "quant": "",
    "full": False,
    "notify": True,
    "vram_gb": None,  # None means use what was detected
    "ram_gb": None,
}
settings.update(load_json(SETTINGS_PATH, {}))
hf_token = os.environ.get("HF_TOKEN") or None  # kept in memory only, never saved


def custom_entries():
    data = load_json(CUSTOM_PATH, [])
    out = []
    for item in data if isinstance(data, list) else []:
        try:
            out.append(("Custom", str(item["label"]), str(item["repo"]),
                        item.get("patterns"), float(item.get("size_gb") or 0), bool(item.get("gated"))))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def catalog():
    return list(dm.CATALOG) + custom_entries()


def model_dir(dest, repo):
    return os.path.join(dest, repo.replace("/", "__"))


def on_disk(dest, repo):
    """'done', 'partial' or '' for a catalog entry's folder under dest."""
    folder = model_dir(dest, repo)
    if not os.path.isdir(folder):
        return ""
    weights = partial = False
    for _root, _dirs, files in os.walk(folder):
        for name in files:
            if name.endswith(".part"):
                partial = True
            elif name.lower().endswith(WEIGHT_EXT):
                weights = True
    if partial:
        return "partial"
    return "done" if weights else ""


def disk_info(path):
    probe = os.path.abspath(path)
    while probe and not os.path.isdir(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    try:
        usage = shutil.disk_usage(probe)
        return {"free": usage.free, "total": usage.total}
    except OSError:
        return {"free": None, "total": None}


# ── Jobs ─────────────────────────────────────────────────────────────────────

jobs: list[dict] = []
log_lines: deque = deque(maxlen=400)
next_id = 1
current_cancel: dict[int, threading.Event] = {}


def log(message, job=None):
    stamp = time.strftime("%H:%M:%S")
    prefix = f"[{job['label']}] " if job else ""
    with lock:
        log_lines.append(f"{stamp}  {prefix}{message}")


def public_job(job):
    keys = ("id", "label", "repo", "status", "dest", "bytes_total", "bytes_done", "speed",
            "eta", "errors", "note", "current_file", "started", "finished")
    out = {key: job.get(key) for key in keys}
    out["files"] = [dict(f) for f in job.get("files", [])]
    return out


def add_jobs(indexes):
    global next_id
    entries = catalog()
    added = 0
    with lock:
        busy = {j["repo"] for j in jobs if j["status"] in ("queued", "planning", "downloading", "paused")}
        for index in indexes:
            if not 0 <= index < len(entries):
                continue
            entry = entries[index]
            if entry[2] in busy:
                continue
            jobs.append({
                "id": next_id, "entry": entry, "label": entry[1], "repo": entry[2],
                "status": "queued", "dest": settings["dest"], "quant": settings["quant"],
                "full": settings["full"], "files": [], "bytes_total": 0, "bytes_done": 0,
                "speed": 0, "eta": None, "errors": [], "note": "", "current_file": "",
                "started": None, "finished": None,
            })
            next_id += 1
            added += 1
    wake.set()
    return added


def plan_job(job):
    args = SimpleNamespace(token=hf_token, full=job["full"], quant=job["quant"] or None)
    plan = dm.plan_model(job["entry"], args)
    target = model_dir(job["dest"], job["repo"])
    files = []
    for name, size in plan["files"]:
        local = os.path.join(target, *name.split("/"))
        have = dm.already_have(local, size)
        part = local + ".part"
        done = size if have else (os.path.getsize(part) if os.path.isfile(part) else 0)
        files.append({"name": name, "size": size, "done": min(done, size or done),
                      "status": "done" if have else "waiting", "local": local})
    return plan, files


def run_job(job, cancel):
    with lock:
        job["status"] = "planning"
        job["started"] = job["started"] or time.time()
        job["errors"] = []
    log("looking up files on Hugging Face", job)
    try:
        plan, files = plan_job(job)
    except dm.SkipModel as reason:
        with lock:
            job["status"], job["errors"], job["finished"] = "error", [str(reason)], time.time()
        log(f"skipped: {reason}", job)
        return
    if cancel.is_set():
        return  # paused or cancelled while looking up
    with lock:
        job["files"] = files
        job["note"] = plan["note"]
        job["bytes_total"] = sum(f["size"] for f in files)
        job["bytes_done"] = sum(f["done"] for f in files)
        job["status"] = "downloading"
    os.makedirs(job["dest"], exist_ok=True)
    needed = sum(f["size"] - f["done"] for f in files if f["status"] != "done")
    free = disk_info(job["dest"])["free"]
    if free is not None and needed > free:
        with lock:
            job["status"], job["finished"] = "error", time.time()
            job["errors"] = [f"not enough disk space: needs {dm.human(needed)}, "
                             f"{dm.human(free)} free"]
        log(job["errors"][0], job)
        return

    samples = deque(maxlen=50)
    for f in files:
        if f["status"] == "done":
            continue
        with lock:
            f["status"] = "downloading"
            job["current_file"] = f["name"]

        def progress(done, total, f=f):
            now = time.monotonic()
            with lock:
                f["done"] = done
                job["bytes_done"] = sum(x["done"] for x in files)
                samples.append((now, job["bytes_done"]))
                if len(samples) > 1 and now - samples[0][0] > 0.5:
                    job["speed"] = (samples[-1][1] - samples[0][1]) / (now - samples[0][0])
                left = job["bytes_total"] - job["bytes_done"]
                job["eta"] = left / job["speed"] if job["speed"] else None

        try:
            result = dm.with_retries(
                lambda: dm.fetch_file(job["repo"], f["name"], f["size"], f["local"], hf_token,
                                      progress=progress, cancel=cancel),
                f"Download of {f['name']}", log=lambda m: log(m, job), cancel=cancel)
            with lock:
                f["status"], f["done"] = "done", f["size"] or f["done"]
                f["verified"] = result == "verified"
            if result == "verified":
                log(f"{f['name']}: checksum matches Hugging Face", job)
        except dm.Cancelled:
            with lock:
                f["status"] = "waiting"
                job["speed"], job["eta"] = 0, None
            return  # status was set by whoever cancelled
        except urllib.error.HTTPError as error:
            message = f"{f['name']}: {dm.explain_http(error)}"
            with lock:
                f["status"] = "error"
                job["errors"].append(message)
            log(message, job)
            if error.code in (401, 403):
                break
        except OSError as error:
            full_disk = getattr(error, "errno", None) == 28
            message = f"{f['name']}: " + ("disk is full" if full_disk else f"{type(error).__name__}: {error}")
            with lock:
                f["status"] = "error"
                job["errors"].append(message)
            log(message, job)
            if full_disk:
                break
        except Exception as error:  # keep going with the other files
            message = f"{f['name']}: {type(error).__name__}: {error}"
            with lock:
                f["status"] = "error"
                job["errors"].append(message)
            log(message, job)

    with lock:
        job["speed"], job["eta"], job["current_file"] = 0, None, ""
        job["finished"] = time.time()
        job["status"] = "error" if job["errors"] else "done"
    log("finished with errors" if job["errors"] else "done", job)


def worker():
    while True:
        wake.wait(1.0)
        wake.clear()
        while True:
            with lock:
                job = next((j for j in jobs if j["status"] == "queued"), None)
                if job is None:
                    break
                cancel = threading.Event()
                current_cancel[job["id"]] = cancel
            try:
                run_job(job, cancel)
            except Exception as error:  # never let the worker die
                with lock:
                    job["status"], job["errors"] = "error", [f"{type(error).__name__}: {error}"]
                log(f"unexpected error: {error}", job)
            finally:
                with lock:
                    current_cancel.pop(job["id"], None)


def control(job_id, action):
    with lock:
        job = next((j for j in jobs if j["id"] == job_id), None)
        if job is None:
            return False
        if action in ("pause", "cancel"):
            if job["status"] in ("queued", "planning", "downloading"):
                job["status"] = "paused" if action == "pause" else "cancelled"
                event = current_cancel.get(job_id)
                if event:
                    event.set()
                log(f"{action}d", job)
        elif action in ("resume", "retry"):
            if job["status"] in ("paused", "cancelled", "error"):
                job["status"], job["errors"], job["finished"] = "queued", [], None
                wake.set()
        elif action == "remove":
            if job["status"] not in ("planning", "downloading"):
                jobs.remove(job)
        elif action == "delete-partial":
            if job["status"] in ("cancelled", "error", "paused"):
                removed = 0
                for f in job.get("files", []):
                    part = f["local"] + ".part"
                    if os.path.isfile(part):
                        os.remove(part)
                        removed += 1
                        f["done"] = 0
                job["bytes_done"] = sum(f["done"] for f in job.get("files", []))
                log(f"deleted {removed} partial file(s)", job)
    return True


# ── Hugging Face search ──────────────────────────────────────────────────────

def hf_get(path):
    with dm.open_url(f"{dm.HUB}{path}", hf_token) as response:
        return json.load(response)


def bay_get(path):
    """Read Hugging Bay's public API. No token or other detail of yours is sent."""
    request = urllib.request.Request(f"{BAY}{path}", headers={"User-Agent": dm.USER_AGENT,
                                                             "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=dm.TIMEOUT) as response:
        return json.load(response)


def number(value):
    return int(value) if isinstance(value, (int, float)) and value >= 0 else 0


def discover_bay(term, sort, gguf_only, uncensored):
    query = {"q": term, "limit": "100",
             "sort": {"downloads": "downloads", "likes": "stars"}.get(sort, "updated")}
    if gguf_only:
        query["format"] = "gguf"
    if uncensored:
        query["uncensored"] = "only"
    try:
        data = bay_get("/api/v1/search?" + urllib.parse.urlencode(query))
    except urllib.error.HTTPError as error:
        raise ValueError(f"Hugging Bay returned HTTP {error.code}. Try again, or search Hugging Face.")
    except (OSError, ValueError) as error:
        raise ValueError(f"could not reach Hugging Bay ({error}). Try again, or search Hugging Face.")
    known = {entry[2].lower() for entry in catalog()}
    out = []
    for row in data.get("rows", []) if isinstance(data, dict) else []:
        upstream = row.get("upstream") or {}
        repo = upstream.get("repoId") or row.get("repo") or ""
        # Only Hugging Face models: that is where the file is fetched and checked.
        if upstream.get("provider") != "huggingface" or not REPO_RE.match(repo):
            continue
        rid = str(row.get("id") or "")
        size = row.get("defaultDownloadBytes")
        out.append({
            "repo": repo, "downloads": number(row.get("downloadCount")),
            "likes": number(row.get("stars")), "updated": str(row.get("updatedAt") or "")[:10],
            "gated": bool(upstream.get("gated")), "known": repo.lower() in known,
            "license": str(row.get("licenseLabel") or row.get("license") or "")[:40],
            "size": int(size) if isinstance(size, (int, float)) and size > 0 else None,
            "bay_url": f"{BAY}/artifact/{rid}" if re.fullmatch(r"[a-z0-9-]{1,200}", rid) else "",
        })
    return {"rows": out, "total": data.get("total") if isinstance(data, dict) else None}


def discover(term, sort, gguf_only, source="hf", uncensored=False):
    term = term.strip()[:80] or "abliterated"
    if source == "bay":
        return discover_bay(term, sort, gguf_only, uncensored)
    query = {"search": term, "sort": sort if sort in ("lastModified", "downloads", "likes", "createdAt") else "lastModified",
             "direction": "-1", "limit": "100", "full": "false"}
    if gguf_only:
        query["filter"] = "gguf"
    results = hf_get("/api/models?" + urllib.parse.urlencode(query))
    known = {entry[2].lower() for entry in catalog()}
    out = []
    for item in results:
        repo = item.get("id") or item.get("modelId")
        if not repo:
            continue
        out.append({
            "repo": repo, "downloads": item.get("downloads", 0), "likes": item.get("likes", 0),
            "updated": (item.get("lastModified") or item.get("createdAt") or "")[:10],
            "gated": bool(item.get("gated")), "known": repo.lower() in known,
        })
    return {"rows": out, "total": None}


def inspect_repo(repo):
    """List a repository's quantizations so a custom entry can pick one."""
    files = dm.list_repo_files(repo, hf_token)
    quants = {}
    aux = []
    for name, size in files:
        low = name.lower()
        if not low.endswith(".gguf"):
            continue
        if dm.AUX_RE.search(name):
            aux.append({"name": name, "size": size})
            continue
        match = None
        for q in ("IQ1_S", "IQ1_M", "IQ2_XXS", "IQ2_XS", "IQ2_S", "IQ2_M", "IQ3_XXS", "IQ3_XS", "IQ3_S",
                  "IQ3_M", "IQ4_XS", "IQ4_NL", "Q2_K_L", "Q2_K", "Q3_K_S", "Q3_K_M", "Q3_K_L", "Q3_K_XL",
                  "Q4_0", "Q4_1", "Q4_K_S", "Q4_K_M", "Q4_K_L", "Q4_K_XL", "Q4_K", "Q5_0", "Q5_1", "Q5_K_S",
                  "Q5_K_M", "Q5_K_L", "Q5_K", "Q6_K_L", "Q6_K", "Q8_0", "MXFP4_MOE", "MXFP4", "F16", "BF16", "F32"):
            if dm.quant_pattern(q).search(name):
                match = q
                break
        key = match or "other"
        bucket = quants.setdefault(key, {"quant": key, "size": 0, "files": []})
        bucket["size"] += size
        bucket["files"].append(name)
    total = sum(size for _n, size in files)
    return {"repo": repo, "quants": sorted(quants.values(), key=lambda q: q["size"]),
            "aux": aux, "total": total, "has_gguf": bool(quants)}


def add_custom(repo, label, quant, include_aux):
    info = inspect_repo(repo)
    patterns = None
    size = info["total"]
    if info["has_gguf"] and quant:
        bucket = next((q for q in info["quants"] if q["quant"] == quant), None)
        if bucket is None:
            raise ValueError(f"no {quant} files in {repo}")
        patterns = list(bucket["files"])
        size = bucket["size"]
        if include_aux:
            mmproj = [a for a in info["aux"] if "mmproj" in a["name"].lower()]
            if mmproj:
                best = sorted(mmproj, key=lambda a: a["size"])[0]  # smallest projector
                patterns.append(best["name"])
                size += best["size"]
    data = load_json(CUSTOM_PATH, [])
    data = [d for d in data if isinstance(d, dict) and d.get("repo", "").lower() != repo.lower()]
    data.append({"label": label or repo.split("/")[-1], "repo": repo, "patterns": patterns,
                 "size_gb": round(size / 1e9, 1), "gated": False,
                 "added": time.strftime("%Y-%m-%d")})
    save_json(CUSTOM_PATH, data)
    return data[-1]


def remove_custom(repo):
    data = load_json(CUSTOM_PATH, [])
    data = [d for d in data if isinstance(d, dict) and d.get("repo", "").lower() != repo.lower()]
    save_json(CUSTOM_PATH, data)


# ── Memory, for "will it fit" ────────────────────────────────────────────────

memory = {"ram": None, "vram": None, "gpu": "", "shared": False, "checked": False}


def detect_memory():
    """Find total RAM and graphics memory. Anything not found stays None."""
    ram = vram = None
    gpu, shared = "", False
    try:
        if os.name == "nt":
            class Status(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + [
                    (n, ctypes.c_ulonglong) for n in ("total", "avail", "page", "apage", "virt", "avirt", "ext")]
            status = Status()
            status.dwLength = ctypes.sizeof(Status)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                ram = status.total
        elif sys.platform == "darwin":
            ram = int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True,
                                     timeout=5).stdout.strip())
        else:
            with open("/proc/meminfo") as handle:
                for line in handle:
                    if line.startswith("MemTotal:"):
                        ram = int(line.split()[1]) * 1024
    except (OSError, ValueError, subprocess.SubprocessError, AttributeError):
        pass
    if sys.platform == "darwin" and os.uname().machine == "arm64" and ram:
        # Apple Silicon shares one pool; macOS lets the GPU use about three quarters.
        vram, gpu, shared = int(ram * 0.75), "Apple Silicon (shared memory)", True
    elif shutil.which("nvidia-smi"):
        try:
            flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
            out = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total",
                                  "--format=csv,noheader,nounits"], capture_output=True, text=True,
                                 timeout=8, creationflags=flags).stdout
            cards = [line.rsplit(",", 1) for line in out.strip().splitlines() if "," in line]
            if cards:
                vram = sum(int(float(mib)) for _n, mib in cards) * 1024 * 1024
                gpu = " + ".join(n.strip() for n, _m in cards)
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    with lock:
        memory.update(ram=ram, vram=vram, gpu=gpu, shared=shared, checked=True)


# ── Folders ──────────────────────────────────────────────────────────────────

HIDDEN_DIRS = {"$recycle.bin", "system volume information", "$windows.~bt", "$windows.~ws",
               "recovery", "config.msi", "msocache", "__pycache__", "lost+found", "proc", "sys", "dev"}
DRIVE_KINDS = {2: "Removable", 3: "Local disk", 4: "Network", 5: "CD/DVD", 6: "RAM disk"}


def with_timeout(func, seconds, default):
    """Run func() in a thread; give up after seconds (slow network or card-reader drives)."""
    box = {}

    def run():
        try:
            box["v"] = func()
        except BaseException as err:  # handed back to the caller below
            box["e"] = err

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(seconds)
    if "e" in box:
        raise box["e"]
    return box.get("v", default)


def list_drives():
    drives = []
    if os.name == "nt":
        import ctypes
        kernel = ctypes.windll.kernel32
        mask = kernel.GetLogicalDrives()  # a bitmask: answers at once, touches no disk
        for i, letter in enumerate(string.ascii_uppercase):
            if mask >> i & 1:
                root = f"{letter}:\\"
                kind = kernel.GetDriveTypeW(ctypes.c_wchar_p(root))
                drives.append({"path": root, "label": f"{letter}:", "kind": DRIVE_KINDS.get(kind, "Drive"),
                               "slow": kind in (2, 4, 5)})
    else:
        drives.append({"path": "/", "label": "/", "kind": "System", "slow": False})
        for base in ("/mnt", "/media", f"/media/{os.environ.get('USER', '')}", "/run/media"):
            try:
                for entry in os.scandir(base):
                    if entry.is_dir() and os.path.ismount(entry.path):
                        drives.append({"path": entry.path, "label": entry.name, "kind": "Mounted", "slow": True})
            except OSError:
                pass

    def usage(drive):
        info = with_timeout(lambda: disk_info(drive["path"]), 1.0 if drive["slow"] else 2.0,
                            {"free": None, "total": None})
        drive.update(info)

    threads = [threading.Thread(target=usage, args=(d,), daemon=True) for d in drives]
    for t in threads:
        t.start()
    for t in threads:
        t.join(2.5)
    return drives


def list_places():
    home = os.path.expanduser("~")
    places = [{"label": "This program", "path": HERE}, {"label": "Home", "path": home}]
    for name in ("Desktop", "Documents", "Downloads"):
        for base in (home, os.path.join(home, "OneDrive")):
            candidate = os.path.join(base, name)
            if os.path.isdir(candidate):
                places.append({"label": name, "path": candidate})
                break
    return places


def browse(path):
    path = os.path.abspath(os.path.expanduser(path or settings["dest"]))
    asked = path
    while not os.path.isdir(path):
        parent = os.path.dirname(path)
        if parent == path:
            break
        path = parent
    error = None

    def scan():
        out = []
        with os.scandir(path) as entries:
            for entry in entries:
                try:
                    if not entry.is_dir() or entry.name.startswith((".", "$")):
                        continue
                    if entry.name.lower() in HIDDEN_DIRS:
                        continue
                    out.append(entry.name)
                except OSError:
                    continue
        return sorted(out, key=str.lower)

    try:
        names = with_timeout(scan, 8.0, None)
        if names is None:
            names, error = [], "This folder took too long to open (a slow network or removable drive?)."
    except OSError as err:
        names, error = [], f"Cannot open this folder: {err.strerror or err}"
    parts = []
    probe = path
    while True:
        head, tail = os.path.split(probe)
        parts.insert(0, {"label": tail or probe, "path": probe})
        if not tail or head == probe:
            break
        probe = head
    parent = os.path.dirname(path)
    return {
        "path": path, "asked": asked, "parent": parent if parent != path else None, "parts": parts,
        "dirs": names[:1000], "more": max(0, len(names) - 1000), "error": error,
        "writable": os.access(path, os.W_OK),
        "model_folders": sum(1 for n in names if "__" in n),
        "disk": with_timeout(lambda: disk_info(path), 2.0, {"free": None, "total": None}),
    }


def pick_native(start):
    """Open the system's own folder dialog (tkinter, in a child process). None if cancelled."""
    code = (
        "import sys, tkinter as tk\n"
        "from tkinter import filedialog\n"
        "root = tk.Tk(); root.withdraw(); root.attributes('-topmost', True)\n"
        "path = filedialog.askdirectory(initialdir=sys.argv[1], title='Choose where to save models', mustexist=False)\n"
        "sys.stdout.write(path or '')\n"
    )
    try:
        done = subprocess.run([sys.executable, "-c", code, start or HERE], capture_output=True,
                              text=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired) as err:
        raise ValueError(f"the system folder dialog could not open: {err}")
    if done.returncode != 0:
        raise ValueError("the system folder dialog is not available here (Python was installed without tkinter)")
    chosen = done.stdout.strip()
    return os.path.abspath(chosen) if chosen else None


def open_folder(path):
    path = os.path.abspath(path)
    dest = os.path.abspath(settings["dest"])
    if not (path == dest or path.startswith(dest + os.sep)) or not os.path.isdir(path):
        raise ValueError("only folders inside the download folder can be opened")
    if os.name == "nt":
        os.startfile(path)  # noqa: S606
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ── HTTP ─────────────────────────────────────────────────────────────────────

KEY = secrets.token_urlsafe(24)


def state():
    dest = settings["dest"]
    entries = catalog()
    with lock:
        active = {j["repo"]: j["status"] for j in jobs}
        rows = [{
            "index": i, "family": e[0], "label": e[1], "repo": e[2], "size_gb": e[4], "gated": e[5],
            "whole_repo": e[3] is None, "disk": on_disk(dest, e[2]), "job": active.get(e[2], ""),
        } for i, e in enumerate(entries)]
        return {
            "catalog": rows,
            "settings": {k: settings[k] for k in ("dest", "recent", "quant", "full", "notify",
                                                  "vram_gb", "ram_gb")},
            "memory": dict(memory),
            "token_set": bool(hf_token),
            "disk": disk_info(dest),
            "jobs": [public_job(j) for j in jobs],
            "log": list(log_lines)[-150:],
            "terms": DISCOVER_TERMS,
        }


class Handler(BaseHTTPRequestHandler):
    server_version = "ModelDownloaderUI"

    def log_message(self, *_):  # keep the console quiet
        pass

    def allowed(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        if host not in ("127.0.0.1", "localhost"):
            return False  # blocks DNS rebinding
        query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        given = self.headers.get("X-Key") or (query.get("key") or [""])[0]
        return secrets.compare_digest(given, KEY)

    def send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(data)

    def body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length > 1_000_000:
            raise ValueError("request too large")
        return json.loads(self.rfile.read(length) or b"{}")

    def do_GET(self):
        if not self.allowed():
            return self.send(403, {"error": "missing or wrong key; use the address the program printed"})
        url = urllib.parse.urlparse(self.path)
        query = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
        try:
            if url.path == "/":
                with open(PAGE_PATH, "rb") as handle:
                    page = handle.read().replace(b"__KEY__", KEY.encode())
                return self.send(200, page, "text/html; charset=utf-8")
            if url.path == "/api/state":
                return self.send(200, state())
            if url.path == "/api/browse":
                return self.send(200, browse(query.get("path", "")))
            if url.path == "/api/places":
                return self.send(200, {"places": list_places(), "drives": list_drives(),
                                       "recent": [r for r in settings["recent"] if os.path.isdir(r)],
                                       "dest": settings["dest"]})
            if url.path == "/api/discover":
                return self.send(200, discover(query.get("q", ""), query.get("sort", ""),
                                               query.get("gguf", "1") == "1",
                                               query.get("source", "hf"), query.get("unc") == "1"))
            if url.path == "/api/inspect":
                return self.send(200, inspect_repo(query["repo"]))
            return self.send(404, {"error": "not found"})
        except urllib.error.HTTPError as error:
            return self.send(502, {"error": dm.explain_http(error)})
        except (OSError, ValueError, KeyError) as error:
            return self.send(400, {"error": f"{type(error).__name__}: {error}"})

    def do_POST(self):
        global hf_token
        if not self.allowed():
            return self.send(403, {"error": "missing or wrong key"})
        path = urllib.parse.urlparse(self.path).path
        try:
            data = self.body()
            if path == "/api/settings":
                with lock:
                    if "dest" in data and str(data["dest"]).strip():
                        dest = os.path.abspath(os.path.expanduser(str(data["dest"]).strip()))
                        settings["dest"] = dest
                        settings["recent"] = ([dest] + [r for r in settings["recent"] if r != dest])[:8]
                    if "quant" in data:
                        settings["quant"] = str(data["quant"]).strip()[:20]
                    if "full" in data:
                        settings["full"] = bool(data["full"])
                    if "notify" in data:
                        settings["notify"] = bool(data["notify"])
                    for key in ("vram_gb", "ram_gb"):
                        if key in data:
                            value = data[key]
                            if value in (None, ""):
                                settings[key] = None
                            else:
                                number = float(value)
                                if not 0 <= number <= 4096:
                                    raise ValueError("memory must be between 0 and 4096 GB")
                                settings[key] = number
                    if "token" in data:
                        hf_token = str(data["token"]).strip() or os.environ.get("HF_TOKEN") or None
                    save_json(SETTINGS_PATH, settings)
                return self.send(200, {"ok": True})
            if path == "/api/mkdir":
                target = os.path.abspath(os.path.join(str(data["parent"]), str(data["name"])))
                if os.path.dirname(target) != os.path.abspath(str(data["parent"])):
                    raise ValueError("a folder name, not a path")
                os.makedirs(target, exist_ok=True)
                return self.send(200, {"path": target})
            if path == "/api/pick-native":
                return self.send(200, {"path": pick_native(str(data.get("start", "")))})
            if path == "/api/queue":
                return self.send(200, {"added": add_jobs([int(i) for i in data.get("indexes", [])])})
            if path == "/api/job":
                return self.send(200, {"ok": control(int(data["id"]), str(data["action"]))})
            if path == "/api/clear":
                with lock:
                    jobs[:] = [j for j in jobs if j["status"] not in ("done", "cancelled")]
                return self.send(200, {"ok": True})
            if path == "/api/pause-all":
                for j in list(jobs):
                    control(j["id"], "pause")
                return self.send(200, {"ok": True})
            if path == "/api/open":
                open_folder(str(data["path"]))
                return self.send(200, {"ok": True})
            if path == "/api/custom/add":
                entry = add_custom(str(data["repo"]).strip(), str(data.get("label", "")).strip()[:60],
                                   str(data.get("quant", "")), bool(data.get("aux", True)))
                log(f"added {entry['repo']} to custom-models.json ({entry['size_gb']} GB)")
                return self.send(200, entry)
            if path == "/api/custom/remove":
                remove_custom(str(data["repo"]))
                return self.send(200, {"ok": True})
            return self.send(404, {"error": "not found"})
        except urllib.error.HTTPError as error:
            return self.send(502, {"error": dm.explain_http(error)})
        except ValueError as error:
            return self.send(400, {"error": str(error)})
        except (OSError, KeyError, TypeError) as error:
            return self.send(400, {"error": f"{type(error).__name__}: {error}"})


def main():
    parser = argparse.ArgumentParser(description="Web UI for the model downloader")
    parser.add_argument("--port", type=int, default=0, help="port (default: any free port)")
    parser.add_argument("--no-browser", action="store_true", help="do not open a browser")
    args = parser.parse_args()

    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    server.daemon_threads = True
    threading.Thread(target=worker, daemon=True).start()
    threading.Thread(target=detect_memory, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/?key={KEY}"
    print("Model downloader UI is running.")
    print(f"Open: {url}", flush=True)
    print("Keep this window open while downloading. Press Ctrl+C to stop.")
    if not args.no_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping. Partial downloads resume next time.")
        with lock:
            for event in current_cancel.values():
                event.set()
    return 0


if __name__ == "__main__":
    sys.exit(main())
