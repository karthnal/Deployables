#!/usr/bin/env python3
"""Download abliterated models from Hugging Face (Windows and Linux).

Pick one, many or all models from the built-in catalog. By default only one
~4-bit quantization per GGUF model is fetched (plus its vision projector, if
any) instead of the whole repository, which is often hundreds of GB.

Examples
    python download_models.py                     interactive menu
    python download_models.py --list              show the catalog
    python download_models.py --select 1,5-8      download entries 1, 5, 6, 7, 8
    python download_models.py --all --yes         download everything, no prompt
    python download_models.py --select 3 --quant Q5_K_M
    python download_models.py --select 3 --full   whole repository
    python download_models.py --all --dry-run     show what would be downloaded

Interrupted downloads resume when the script is run again.
"""

from __future__ import annotations

import argparse
import fnmatch
import os
import re
import shutil
import sys
import time
from datetime import datetime

import json
import urllib.error
import urllib.parse
import urllib.request

HUB = "https://huggingface.co"
USER_AGENT = "model-downloader/1.0"
CHUNK = 1024 * 1024
TIMEOUT = 60

# (family, label, repo id, default file patterns or None for the whole repo,
#  approximate default download size in GB, gated)
CATALOG = [
    ("Qwen", "Qwen2.5 7B Instruct", "mradermacher/Qwen2.5-7B-Instruct-abliterated-i1-GGUF", ["*Q4_K_M.gguf"], 4.7, False),
    ("Qwen", "Qwen2.5-Coder 7B", "bartowski/Qwen2.5-Coder-7B-Instruct-abliterated-GGUF", ["*Q4_K_M.gguf"], 4.7, False),
    ("Qwen", "Qwen2.5-Coder 14B", "bartowski/Qwen2.5-Coder-14B-Instruct-abliterated-GGUF", ["*Q4_K_M.gguf"], 9.0, False),
    ("Qwen", "Qwen2.5-VL 7B (safetensors)", "huihui-ai/Qwen2.5-VL-7B-Instruct-abliterated", None, 16.6, False),
    ("Qwen", "Qwen3 8B", "mradermacher/Huihui-Qwen3-8B-abliterated-v2-GGUF", ["*Q4_K_M.gguf"], 5.0, False),
    ("Qwen", "Qwen3 14B", "bartowski/huihui-ai_Qwen3-14B-abliterated-GGUF", ["*Q4_K_M.gguf"], 9.0, False),
    ("Qwen", "Qwen3 30B-A3B Instruct", "mradermacher/Huihui-Qwen3-30B-A3B-Instruct-2507-abliterated-GGUF", ["*Q4_K_M.gguf"], 18.6, False),
    ("Qwen", "Qwen3 235B-A22B", "mradermacher/Qwen3-235B-A22B-abliterated-i1-GGUF", ["*Q4_K_M.gguf"], 142.2, False),
    ("Qwen", "Qwen3-VL 8B", "mradermacher/Qwen3-VL-8B-Instruct-abliterated-GGUF", ["*Q4_K_M.gguf", "*mmproj-Q8_0.gguf"], 5.8, False),
    ("Qwen", "Qwen3-Coder 30B-A3B", "mradermacher/Huihui-Qwen3-Coder-30B-A3B-Instruct-abliterated-GGUF", ["*Q4_K_M.gguf"], 18.6, False),
    ("Qwen", "Qwen3-Coder-Next", "bartowski/huihui-ai_Qwen3-Coder-Next-abliterated-GGUF", ["*Q4_K_M.gguf"], 48.6, False),
    ("Qwen", "Qwen3.5 2B", "mradermacher/Huihui-Qwen3.5-2B-abliterated-GGUF", ["*Q4_K_M.gguf", "*mmproj-Q8_0.gguf"], 1.6, False),
    ("Qwen", "Qwen3.5 4B", "mradermacher/Huihui-Qwen3.5-4B-abliterated-GGUF", ["*Q4_K_M.gguf", "*mmproj-Q8_0.gguf"], 3.1, False),
    ("Qwen", "Qwen3.5 9B", "mradermacher/Huihui-Qwen3.5-9B-abliterated-GGUF", ["*Q4_K_M.gguf", "*mmproj-Q8_0.gguf"], 6.3, False),
    ("Qwen", "Qwen3.5 122B-A10B", "mradermacher/Qwen3.5-122B-A10B-abliterated-GGUF", ["*Q4_K_M.gguf", "*mmproj-Q8_0.gguf"], 74.8, False),
    ("Qwen", "Qwen3.6 27B (AWQ safetensors)", "shawnw3i/Huihui-Qwen3.6-27B-abliterated-AWQ-MTP", None, 19.6, False),
    ("Qwen", "Qwen3.6 35B-A3B", "mradermacher/Huihui-Qwen3.6-35B-A3B-abliterated-GGUF", ["*Q4_K_M.gguf", "*mmproj-Q8_0.gguf"], 21.8, False),
    ("Qwen", "Qwen3.8 27B", "huihui-ai/Huihui-Qwen3.8-27B-abliterated-GGUF", ["Huihui-Qwen3.8-27B-abliterated-Q4_K.gguf", "mmproj-model-bf16.gguf"], 17.7, False),
    ("Qwen", "Qwen3.8 35B-A3B Distill", "IsValorum/Qwen3.8-35B-A3B-Distill-MTP-APEX-I-MiniPlus-V2.1-Abliterated-GGUF", None, 18.5, False),
    ("Qwen", "Qwen3.8 Flash-Next", "SC117/Qwen3.8-Flash-Next-GSQ-RCO-abliterated-GGUF", ["IQ3_S/*", "mmproj-Qwen3.8-Flash-Next-BF16.gguf"], 84.8, False),
    ("Qwen", "Qwen4 35B-A3B", "SC117/Qwen4-35B-A3B-abliterated-UD-GGUF", ["UD-Q4_K_M/*", "mmproj-BF16.gguf"], 36.1, False),
    ("DeepSeek", "DeepSeek V4-Flash", "huihui-ai/Huihui-DeepSeek-V4-Flash-abliterated-ds4-GGUF", ["*ds4-Q4_K.gguf"], 164.6, False),
    ("DeepSeek", "DeepSeek V4-Flash-0731", "huihui-ai/Huihui-DeepSeek-V4-Flash-0731-abliterated-GGUF", ["DeepSeek-V4-Flash-Q4_K-0731.gguf"], 164.6, False),
    ("DeepSeek", "DeepSeek V4.1-Flash-1017", "orcarouter/DeepSeek-V4.1-Flash-1017-abliterated-GGUF", ["Mix-128G/*", "mmproj-*-BF16.gguf"], 225.5, True),
    ("Gemma", "Gemma 4 12B-it", "huihui-ai/Huihui-gemma-4-12B-it-qat-q4_0-unquantized-abliterated-GGUF", ["*abliterated-Q4_K.gguf", "mmproj-model-bf16.gguf"], 7.6, False),
    ("Gemma", "Gemma 4 26B-A4B-it", "huihui-ai/Huihui-gemma-4-26B-A4B-it-qat-q4_0-unquantized-abliterated-GGUF", ["*abliterated-Q4_K.gguf", "mmproj-model-bf16.gguf"], 18.0, False),
    ("Gemma", "supergemma4 26B multimodal (NVFP4)", "AEON-7/supergemma4-26b-abliterated-multimodal-nvfp4", None, 16.5, False),
    ("OpenAI", "gpt-oss-20b", "DavidAU/OpenAi-GPT-oss-20b-abliterated-uncensored-NEO-Imatrix-gguf", ["OpenAI-20B-NEOPlus-Uncensored-IQ4_NL.gguf"], 11.8, False),
    ("OpenAI", "gpt-oss-120b", "mradermacher/gpt-oss-120b-abliterated-i1-GGUF", ["*Q4_K_M.gguf"], 87.9, False),
    ("Llama", "Llama 3 8B Instruct (safetensors)", "failspy/Meta-Llama-3-8B-Instruct-abliterated-v3", None, 16.1, False),
    ("Llama", "Llama 3.2 8x3B MOE Dark Champion", "DavidAU/Llama-3.2-8X3B-MOE-Dark-Champion-Instruct-uncensored-abliterated-18.4B-GGUF", ["*Q4_k_m.gguf"], 11.3, False),
    ("Mistral", "Mistral-Nemo-Instruct-2407 (AWQ)", "KebalBaguette/Mistral-Nemo-Instruct-2407-abliterated-AWQ", None, 8.4, False),
    ("GLM", "GLM-5.3-Flash", "huihui-ai/Huihui-GLM-5.3-Flash-abliterated-GGUF", ["UD-Q4_K_XL/*", "mmproj-model-bf16.gguf"], 200.9, False),
    ("NVIDIA", "Nemotron-3-Ultra 550B-A55B (NVFP4)", "OpenYourMind/OpenYourMind-NVIDIA-Nemotron-3-Ultra-550B-A55B-abliterated-uncensored-NVFP4", None, 352.4, False),
    ("Other", "Hy4-flash", "orcarouter/Hy4-flash-abliterated-GGUF", ["*Mix-128G-*"], 137.9, True),
    ("Other", "KAT-Coder V2.5 Dev 35B-A3B", "PhillyLabs/KAT-Coder-V2.5-Dev-35B-A3B-ABLITERATED-UNCENSORED-PHILADELPHIA-CLASS", ["Q4_K_M-*.gguf"], 21.2, False),
    ("Other", "Inkling-2-Mini", "huihui-ai/Huihui-Inkling-2-Mini-abliterated-GGUF", ["unsloth/Inkling-2-Mini-UD-Q4_K_M.gguf", "unsloth/mmproj-BF16.gguf"], 17.3, False),
    ("Other", "CyberStrike-OffSec 35B", "huihui-ai/Huihui-CyberStrike-OffSec-35B-abliterated-GGUF", ["*abliterated-Q4_K.gguf", "mmproj-model-bf16.gguf"], 22.6, False),
    ("Other", "Underdog-Saluki 27B", "Kujira/Underdog-Saluki-27B-1.0-MTP-Abliterated-GGUF", None, 8.4, False),
    ("Other", "Qwythos 9B", "huihui-ai/Huihui-Qwythos-9B-Claude-Mythos-5-1M-abliterated-GGUF", ["*abliterated-Q4_K.gguf", "mmproj-model-bf16.gguf"], 6.7, False),
]

# Files that sit next to the weights but are not a model quantization.
AUX_RE = re.compile(r"mmproj|imatrix|(^|[/\-_.])mtp|patch|lora", re.IGNORECASE)
SKIP_ALWAYS = (".gitattributes",)
MAX_RETRIES = 4


class SkipModel(Exception):
    """A model cannot be downloaded; the message says why."""


def human(num_bytes: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if abs(num_bytes) < 1000:
            return f"{num_bytes:.1f} {unit}"
        num_bytes /= 1000
    return f"{num_bytes:.1f} TB"


def print_catalog() -> None:
    family = None
    for index, (fam, label, repo, _pats, size_gb, gated) in enumerate(CATALOG, 1):
        if fam != family:
            family = fam
            print(f"\n  {fam}")
        note = "  [needs HF login]" if gated else ""
        print(f"   {index:>2}. {label:<36} ~{size_gb:>6.1f} GB{note}")
        print(f"       {repo}")
    total = sum(entry[4] for entry in CATALOG)
    print(f"\n  All {len(CATALOG)} models with default files: ~{total:,.0f} GB\n")


def parse_selection(text: str) -> list[int]:
    """Turn '1,3,5-8' or 'all' into sorted zero-based catalog indexes."""
    text = text.strip().lower()
    if text in ("all", "a", "*"):
        return list(range(len(CATALOG)))
    chosen: set[int] = set()
    for part in re.split(r"[,\s]+", text):
        if not part:
            continue
        match = re.fullmatch(r"(\d+)(?:-(\d+))?", part)
        if not match:
            raise ValueError(f"'{part}' is not a number, a range like 3-6, or 'all'")
        first = int(match.group(1))
        last = int(match.group(2) or first)
        if first > last:
            first, last = last, first
        if first < 1 or last > len(CATALOG):
            raise ValueError(f"'{part}' is outside 1-{len(CATALOG)}")
        chosen.update(range(first - 1, last))
    if not chosen:
        raise ValueError("nothing selected")
    return sorted(chosen)


def ask_selection() -> list[int]:
    print_catalog()
    while True:
        try:
            answer = input("Select models (e.g. 1  or  1,4,7-9  or  all; q to quit): ")
        except EOFError:
            sys.exit("\nNo selection given.")
        if answer.strip().lower() in ("q", "quit", "exit"):
            sys.exit(0)
        try:
            return parse_selection(answer)
        except ValueError as error:
            print(f"  Invalid selection: {error}")


def explain_http(error: urllib.error.HTTPError) -> str:
    if error.code in (401, 403):
        return ("access denied: the repository is gated, private or no longer exists. If it is "
                "gated, accept its terms on huggingface.co and pass --token (or set HF_TOKEN)")
    if error.code == 404:
        return "not found on Hugging Face (removed or renamed)"
    return f"Hugging Face returned HTTP {error.code} {error.reason}"


def is_temporary(error: Exception) -> bool:
    if isinstance(error, urllib.error.HTTPError):
        return error.code >= 500 or error.code in (408, 429)
    if isinstance(error, OSError) and getattr(error, "errno", None) == 28:
        return False  # disk full
    # URLError, timeouts, dropped connections and short reads
    return isinstance(error, (OSError, EOFError))


def with_retries(action, what: str):
    """Run action(), retrying temporary network failures with backoff."""
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            return action()
        except Exception as error:
            if not is_temporary(error) or attempt == MAX_RETRIES:
                raise
            wait = 5 * 2 ** (attempt - 1)
            print(f"\n      {what} failed ({type(error).__name__}: {error}).")
            print(f"      Retry {attempt}/{MAX_RETRIES - 1} in {wait}s ...")
            time.sleep(wait)


def open_url(url: str, token, extra_headers=None):
    headers = {"User-Agent": USER_AGENT}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    headers.update(extra_headers or {})
    return urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=TIMEOUT)


def list_repo_files(repo: str, token) -> list[tuple[str, int]]:
    with open_url(f"{HUB}/api/models/{repo}?blobs=true", token) as response:
        info = json.load(response)
    return [(s["rfilename"], s.get("size") or 0) for s in info.get("siblings", [])]


class ProgressBar:
    """One-line progress bar: percent, size, speed and time left."""

    def __init__(self, total: int, done: int = 0):
        self.total = total
        self.done = done
        self.start_bytes = done
        self.start_time = time.monotonic()
        self.last_draw = 0.0
        self.live = sys.stdout.isatty()
        self.next_step = 10  # percent, used when output is not a terminal

    def advance(self, count: int) -> None:
        self.done += count
        now = time.monotonic()
        if self.live:
            if now - self.last_draw >= 0.2:
                self.last_draw = now
                self.draw(now)
        elif self.total and self.done * 100 // self.total >= self.next_step:
            print(f"      {self.text(now)}", flush=True)
            self.next_step = self.done * 100 // self.total // 10 * 10 + 10

    def text(self, now: float) -> str:
        elapsed = max(now - self.start_time, 1e-6)
        speed = (self.done - self.start_bytes) / elapsed
        if self.total:
            fraction = min(self.done / self.total, 1.0)
            left = (self.total - self.done) / speed if speed > 0 else 0
            eta = time.strftime("%H:%M:%S", time.gmtime(left)) if speed > 0 else "--:--:--"
            filled = int(fraction * 30)
            bar = "#" * filled + "-" * (30 - filled)
            return (f"[{bar}] {fraction * 100:5.1f}%  {human(self.done)} / {human(self.total)}"
                    f"  {human(speed)}/s  ETA {eta}")
        return f"{human(self.done)}  {human(speed)}/s"

    def draw(self, now: float) -> None:
        width = shutil.get_terminal_size((100, 20)).columns - 1
        line = ("      " + self.text(now))[:width]
        sys.stdout.write("\r" + line.ljust(width))
        sys.stdout.flush()

    def finish(self) -> None:
        if self.live:
            self.draw(time.monotonic())
            sys.stdout.write("\n")
            sys.stdout.flush()


def fetch_file(repo: str, name: str, size: int, local_path: str, token) -> None:
    """Download one file to local_path, resuming a partial download if present."""
    part_path = local_path + ".part"
    os.makedirs(os.path.dirname(local_path), exist_ok=True)
    url = f"{HUB}/{repo}/resolve/main/{urllib.parse.quote(name)}"

    have = os.path.getsize(part_path) if os.path.isfile(part_path) else 0
    if size and have > size:  # stale partial file from a different version
        os.remove(part_path)
        have = 0
    if not (size and have == size):
        headers = {"Range": f"bytes={have}-"} if have else {}
        with open_url(url, token, headers) as response:
            if have and response.status != 206:  # server ignored the resume request
                have = 0
            bar = ProgressBar(size, have)
            if have:
                print(f"      resuming at {human(have)}")
            try:
                with open(part_path, "ab" if have else "wb") as output:
                    while True:
                        chunk = response.read(CHUNK)
                        if not chunk:
                            break
                        output.write(chunk)
                        bar.advance(len(chunk))
            finally:
                bar.finish()
        got = os.path.getsize(part_path)
        if size and got < size:
            raise EOFError(f"connection closed after {human(got)} of {human(size)}")
        if size and got > size:
            os.remove(part_path)
            raise ValueError(f"received {human(got)}, expected {human(size)}")
    os.replace(part_path, local_path)


def quant_pattern(quant: str) -> re.Pattern:
    # Q4_K must not match Q4_K_M, and Q4_0 must not match IQ4_0.
    return re.compile(r"(?<![A-Za-z0-9])" + re.escape(quant) + r"(?![A-Za-z0-9_])", re.IGNORECASE)


def choose_files(files: list[tuple[str, int]], patterns, args) -> tuple[list[tuple[str, int]], str]:
    """Pick which repository files to download. Returns (files, note)."""
    files = [f for f in files if f[0] not in SKIP_ALWAYS]
    if args.full or patterns is None:
        return files, ""

    def matches_default(name: str) -> bool:
        return any(fnmatch.fnmatchcase(name, pattern) for pattern in patterns)

    default = [f for f in files if matches_default(f[0])]
    if not args.quant:
        return default, ""

    wanted = quant_pattern(args.quant)
    weights = [
        f for f in files
        if f[0].lower().endswith(".gguf") and wanted.search(f[0]) and not AUX_RE.search(f[0])
    ]
    if not weights:
        return default, f"no {args.quant} file in this repo, using the default instead"
    extras = [f for f in default if AUX_RE.search(f[0])]
    return weights + [f for f in extras if f not in weights], ""


def plan_model(entry, args):
    """Look up the repository and work out which files to fetch."""
    _fam, label, repo, patterns, _size, _gated = entry
    try:
        files = with_retries(lambda: list_repo_files(repo, args.token), f"Looking up {repo}")
    except urllib.error.HTTPError as error:
        raise SkipModel(explain_http(error))
    except (OSError, EOFError, ValueError) as error:
        raise SkipModel(f"could not reach Hugging Face: {error}")

    chosen, note = choose_files(files, patterns, args)
    if not chosen:
        raise SkipModel("no files matched (the repository layout may have changed; try --full)")
    return {"label": label, "repo": repo, "files": chosen, "note": note,
            "bytes": sum(size for _name, size in chosen)}


def already_have(path: str, size: int) -> bool:
    return os.path.isfile(path) and (size == 0 or os.path.getsize(path) == size)


def download_model(plan, position: str, args) -> list[str]:
    """Download one model's files. Returns a list of error messages."""
    target = os.path.join(args.dest, plan["repo"].replace("/", "__"))
    errors: list[str] = []
    count = len(plan["files"])
    print(f"\n[{position}] {plan['label']}  ({plan['repo']})")
    print(f"    {count} file(s), {human(plan['bytes'])} -> {target}")

    for number, (name, size) in enumerate(plan["files"], 1):
        local_path = os.path.join(target, *name.split("/"))
        prefix = f"    file {number}/{count}: {name}"
        if already_have(local_path, size):
            print(f"{prefix}  (already downloaded, skipping)")
            continue
        print(f"{prefix}  ({human(size)})")
        try:
            with_retries(
                lambda: fetch_file(plan["repo"], name, size, local_path, args.token),
                f"Download of {name}",
            )
        except urllib.error.HTTPError as error:
            errors.append(f"{name}: {explain_http(error)}")
            if error.code in (401, 403):
                break  # the rest of this repository will fail the same way
        except OSError as error:
            if getattr(error, "errno", None) == 28:
                errors.append(f"{name}: disk is full")
                break
            errors.append(f"{name}: {type(error).__name__}: {error}")
        except Exception as error:  # keep going with the remaining files/models
            errors.append(f"{name}: {type(error).__name__}: {error}")

    for message in errors:
        print(f"    ERROR: {message}")
    if not errors:
        print("    done")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Download abliterated models from Hugging Face.",
        epilog="With no --select/--all, an interactive menu is shown.",
    )
    parser.add_argument("--list", action="store_true", help="show the catalog and exit")
    parser.add_argument("--select", metavar="N[,N-M]", help="entries to download, e.g. 1,4,7-9")
    parser.add_argument("--all", action="store_true", help="download every entry")
    parser.add_argument("--dest", default="models", help="download folder (default: ./models)")
    parser.add_argument("--quant", metavar="NAME",
                        help="GGUF quantization to fetch instead of the default, e.g. Q5_K_M")
    parser.add_argument("--full", action="store_true",
                        help="download every file in each repository (can be very large)")
    parser.add_argument("--token", default=os.environ.get("HF_TOKEN"),
                        help="Hugging Face token for gated repos (default: $HF_TOKEN)")
    parser.add_argument("--yes", "-y", action="store_true", help="do not ask for confirmation")
    parser.add_argument("--dry-run", action="store_true", help="show the plan, download nothing")
    args = parser.parse_args()

    if args.list:
        print_catalog()
        return 0
    if args.all and args.select:
        parser.error("use either --all or --select, not both")
    if args.full and args.quant:
        parser.error("use either --full or --quant, not both")

    if args.all:
        indexes = list(range(len(CATALOG)))
    elif args.select:
        try:
            indexes = parse_selection(args.select)
        except ValueError as error:
            parser.error(f"--select: {error}")
    else:
        indexes = ask_selection()

    args.dest = os.path.abspath(args.dest)
    failures: dict[str, list[str]] = {}
    plans = []

    print(f"\nChecking {len(indexes)} model(s) on Hugging Face ...")
    for index in indexes:
        entry = CATALOG[index]
        try:
            plan = plan_model(entry, args)
        except SkipModel as reason:
            print(f"  {index + 1:>2}. {entry[1]:<36} SKIPPED: {reason}")
            failures[entry[2]] = [str(reason)]
            continue
        plans.append(plan)
        note = f"  ({plan['note']})" if plan["note"] else ""
        print(f"  {index + 1:>2}. {plan['label']:<36} {len(plan['files']):>3} file(s) "
              f"{human(plan['bytes']):>10}{note}")

    if not plans:
        print("\nNothing to download.")
        return 1

    needed = 0
    for plan in plans:
        target = os.path.join(args.dest, plan["repo"].replace("/", "__"))
        needed += sum(size for name, size in plan["files"]
                      if not already_have(os.path.join(target, *name.split("/")), size))
    os.makedirs(args.dest, exist_ok=True)
    free = shutil.disk_usage(args.dest).free
    print(f"\nDestination : {args.dest}")
    print(f"To download : {human(needed)}")
    print(f"Free space  : {human(free)}")
    if needed > free:
        print("WARNING: not enough free disk space for this selection.")

    if args.dry_run:
        print("\nDry run, nothing downloaded.")
        return 0
    if not args.yes:
        if needed > free:
            question = "Continue anyway? [y/N] "
        else:
            question = "Start download? [y/N] "
        try:
            if input(question).strip().lower() not in ("y", "yes"):
                print("Cancelled.")
                return 0
        except EOFError:
            print("\nNo answer given (use --yes to skip this question). Cancelled.")
            return 1
    elif needed > free:
        print("Stopping: free up disk space or choose fewer models.")
        return 1

    completed = 0
    try:
        for number, plan in enumerate(plans, 1):
            errors = download_model(plan, f"{number}/{len(plans)}", args)
            if errors:
                failures[plan["repo"]] = errors
                if any("disk is full" in message for message in errors):
                    print("\nStopping: the disk is full.")
                    break
            else:
                completed += 1
    except KeyboardInterrupt:
        print("\n\nInterrupted. Run the same command again to resume.")
        return 130

    print("\n" + "=" * 60)
    print(f"Finished: {completed} of {len(indexes)} model(s) downloaded to {args.dest}")
    if failures:
        log_path = os.path.join(args.dest, "download-errors.log")
        print(f"{len(failures)} model(s) had problems:")
        lines = []
        for repo, messages in failures.items():
            for message in messages:
                print(f"  - {repo}: {message}")
                lines.append(f"{datetime.now().isoformat(timespec='seconds')}  {repo}  {message}")
        try:
            with open(log_path, "a", encoding="utf-8") as log:
                log.write("\n".join(lines) + "\n")
            print(f"Details appended to {log_path}")
        except OSError as error:
            print(f"(could not write {log_path}: {error})")
        print("Run the same command again to retry; finished files are skipped.")
        return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nCancelled.")
        sys.exit(130)
