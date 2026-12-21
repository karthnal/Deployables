#!/usr/bin/env python3
"""Download abliterated and uncensored models from Hugging Face (Windows and Linux).

Pick one, many or all models from the built-in catalog. By default only one
~4-bit quantization per GGUF model is fetched (plus its vision projector, if
any) instead of the whole repository, which is often hundreds of GB.

Examples
    python download_models.py                     interactive menu
    python download_models.py --list              show the catalog
    python download_models.py --select 1,5-8      download entries 1, 5, 6, 7, 8
    python download_models.py --select heretic    download one whole group
    python download_models.py --all --yes         download everything, no prompt
    python download_models.py --select 3 --quant Q5_K_M
    python download_models.py --select 3 --full   whole repository
    python download_models.py --all --dry-run     show what would be downloaded

Interrupted downloads resume when the script is run again.
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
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

HUB = os.environ.get("HF_ENDPOINT", "https://huggingface.co").rstrip("/")  # HF_ENDPOINT: a mirror
USER_AGENT = "model-downloader/1.0"
CHUNK = 1024 * 1024
TIMEOUT = 60

# (family, label, repo id, default file patterns or None for the whole repo,
#  approximate default download size in GB, gated)
CATALOG = [
    ("Abliterated", "Qwen2.5 7B Instruct", "mradermacher/Qwen2.5-7B-Instruct-abliterated-i1-GGUF", ["*Q4_K_M.gguf"], 4.7, False),
    ("Abliterated", "Qwen2.5-Coder 7B", "bartowski/Qwen2.5-Coder-7B-Instruct-abliterated-GGUF", ["*Q4_K_M.gguf"], 4.7, False),
    ("Abliterated", "Qwen2.5-Coder 14B", "bartowski/Qwen2.5-Coder-14B-Instruct-abliterated-GGUF", ["*Q4_K_M.gguf"], 9.0, False),
    ("Abliterated", "Qwen2.5-VL 7B (safetensors)", "huihui-ai/Qwen2.5-VL-7B-Instruct-abliterated", None, 16.6, False),
    ("Abliterated", "Qwen3 8B", "mradermacher/Huihui-Qwen3-8B-abliterated-v2-GGUF", ["*Q4_K_M.gguf"], 5.0, False),
    ("Abliterated", "Qwen3 14B", "bartowski/huihui-ai_Qwen3-14B-abliterated-GGUF", ["*Q4_K_M.gguf"], 9.0, False),
    ("Abliterated", "Qwen3 30B-A3B Instruct", "mradermacher/Huihui-Qwen3-30B-A3B-Instruct-2507-abliterated-GGUF", ["*Q4_K_M.gguf"], 18.6, False),
    ("Abliterated", "Qwen3 235B-A22B", "mradermacher/Qwen3-235B-A22B-abliterated-i1-GGUF", ["*Q4_K_M.gguf"], 142.2, False),
    ("Abliterated", "Qwen3-VL 8B", "mradermacher/Qwen3-VL-8B-Instruct-abliterated-GGUF", ["*Q4_K_M.gguf", "*mmproj-Q8_0.gguf"], 5.8, False),
    ("Abliterated", "Qwen3-Coder 30B-A3B", "mradermacher/Huihui-Qwen3-Coder-30B-A3B-Instruct-abliterated-GGUF", ["*Q4_K_M.gguf"], 18.6, False),
    ("Abliterated", "Qwen3-Coder-Next", "bartowski/huihui-ai_Qwen3-Coder-Next-abliterated-GGUF", ["*Q4_K_M.gguf"], 48.6, False),
    ("Abliterated", "Qwen3.5 2B", "mradermacher/Huihui-Qwen3.5-2B-abliterated-GGUF", ["*Q4_K_M.gguf", "*mmproj-Q8_0.gguf"], 1.6, False),
    ("Abliterated", "Qwen3.5 4B", "mradermacher/Huihui-Qwen3.5-4B-abliterated-GGUF", ["*Q4_K_M.gguf", "*mmproj-Q8_0.gguf"], 3.1, False),
    ("Abliterated", "Qwen3.5 9B", "mradermacher/Huihui-Qwen3.5-9B-abliterated-GGUF", ["*Q4_K_M.gguf", "*mmproj-Q8_0.gguf"], 6.3, False),
    ("Abliterated", "Qwen3.5 122B-A10B", "mradermacher/Qwen3.5-122B-A10B-abliterated-GGUF", ["*Q4_K_M.gguf", "*mmproj-Q8_0.gguf"], 74.8, False),
    ("Abliterated", "Qwen3.6 27B (AWQ safetensors)", "shawnw3i/Huihui-Qwen3.6-27B-abliterated-AWQ-MTP", None, 19.6, False),
    ("Abliterated", "Qwen3.6 35B-A3B", "mradermacher/Huihui-Qwen3.6-35B-A3B-abliterated-GGUF", ["*Q4_K_M.gguf", "*mmproj-Q8_0.gguf"], 21.8, False),
    ("Abliterated", "Qwen3.8 27B", "huihui-ai/Huihui-Qwen3.8-27B-abliterated-GGUF", ["Huihui-Qwen3.8-27B-abliterated-Q4_K.gguf", "mmproj-model-bf16.gguf"], 17.7, False),
    ("Abliterated", "Qwen3.8 35B-A3B Distill", "IsValorum/Qwen3.8-35B-A3B-Distill-MTP-APEX-I-MiniPlus-V2.1-Abliterated-GGUF", None, 18.5, False),
    ("Abliterated", "Qwen3.8 Flash-Next", "SC117/Qwen3.8-Flash-Next-GSQ-RCO-abliterated-GGUF", ["IQ3_S/*", "mmproj-Qwen3.8-Flash-Next-BF16.gguf"], 84.8, False),
    ("Abliterated", "Qwen4 35B-A3B", "SC117/Qwen4-35B-A3B-abliterated-UD-GGUF", ["UD-Q4_K_M/*", "mmproj-BF16.gguf"], 36.1, False),
    ("Abliterated", "DeepSeek V4-Flash", "huihui-ai/Huihui-DeepSeek-V4-Flash-abliterated-ds4-GGUF", ["*ds4-Q4_K.gguf"], 164.6, False),
    ("Abliterated", "DeepSeek V4-Flash-0731", "huihui-ai/Huihui-DeepSeek-V4-Flash-0731-abliterated-GGUF", ["DeepSeek-V4-Flash-Q4_K-0731.gguf"], 164.6, False),
    ("Abliterated", "DeepSeek V4.1-Flash-1017", "orcarouter/DeepSeek-V4.1-Flash-1017-abliterated-GGUF", ["Mix-128G/*", "mmproj-*-BF16.gguf"], 225.5, True),
    ("Abliterated", "Gemma 4 12B-it", "huihui-ai/Huihui-gemma-4-12B-it-qat-q4_0-unquantized-abliterated-GGUF", ["*abliterated-Q4_K.gguf", "mmproj-model-bf16.gguf"], 7.6, False),
    ("Abliterated", "Gemma 4 26B-A4B-it", "huihui-ai/Huihui-gemma-4-26B-A4B-it-qat-q4_0-unquantized-abliterated-GGUF", ["*abliterated-Q4_K.gguf", "mmproj-model-bf16.gguf"], 18.0, False),
    ("Abliterated", "supergemma4 26B multimodal (NVFP4)", "AEON-7/supergemma4-26b-abliterated-multimodal-nvfp4", None, 16.5, False),
    ("Abliterated", "gpt-oss-20b", "DavidAU/OpenAi-GPT-oss-20b-abliterated-uncensored-NEO-Imatrix-gguf", ["OpenAI-20B-NEOPlus-Uncensored-IQ4_NL.gguf"], 11.8, False),
    ("Abliterated", "gpt-oss-120b", "mradermacher/gpt-oss-120b-abliterated-i1-GGUF", ["*Q4_K_M.gguf"], 87.9, False),
    ("Abliterated", "Llama 3 8B Instruct (safetensors)", "failspy/Meta-Llama-3-8B-Instruct-abliterated-v3", None, 16.1, False),
    ("Abliterated", "Llama 3.2 8x3B MOE Dark Champion", "DavidAU/Llama-3.2-8X3B-MOE-Dark-Champion-Instruct-uncensored-abliterated-18.4B-GGUF", ["*Q4_k_m.gguf"], 11.3, False),
    ("Abliterated", "Mistral-Nemo-Instruct-2407 (AWQ)", "KebalBaguette/Mistral-Nemo-Instruct-2407-abliterated-AWQ", None, 8.4, False),
    ("Abliterated", "GLM-5.3-Flash", "huihui-ai/Huihui-GLM-5.3-Flash-abliterated-GGUF", ["UD-Q4_K_XL/*", "mmproj-model-bf16.gguf"], 200.9, False),
    ("Abliterated", "Nemotron-3-Ultra 550B-A55B (NVFP4)", "OpenYourMind/OpenYourMind-NVIDIA-Nemotron-3-Ultra-550B-A55B-abliterated-uncensored-NVFP4", None, 352.4, False),
    ("Abliterated", "Hy4-flash", "orcarouter/Hy4-flash-abliterated-GGUF", ["*Mix-128G-*"], 137.9, True),
    ("Abliterated", "KAT-Coder V2.5 Dev 35B-A3B", "PhillyLabs/KAT-Coder-V2.5-Dev-35B-A3B-ABLITERATED-UNCENSORED-PHILADELPHIA-CLASS", ["Q4_K_M-*.gguf"], 21.2, False),
    ("Abliterated", "Inkling-2-Mini", "huihui-ai/Huihui-Inkling-2-Mini-abliterated-GGUF", ["unsloth/Inkling-2-Mini-UD-Q4_K_M.gguf", "unsloth/mmproj-BF16.gguf"], 17.3, False),
    ("Abliterated", "CyberStrike-OffSec 35B", "huihui-ai/Huihui-CyberStrike-OffSec-35B-abliterated-GGUF", ["*abliterated-Q4_K.gguf", "mmproj-model-bf16.gguf"], 22.6, False),
    ("Abliterated", "Underdog-Saluki 27B", "Kujira/Underdog-Saluki-27B-1.0-MTP-Abliterated-GGUF", None, 8.4, False),
    ("Abliterated", "Qwythos 9B", "huihui-ai/Huihui-Qwythos-9B-Claude-Mythos-5-1M-abliterated-GGUF", ["*abliterated-Q4_K.gguf", "mmproj-model-bf16.gguf"], 6.7, False),
    ("Abliterated", "Qwen3.5 27B", "mradermacher/Huihui-Qwen3.5-27B-abliterated-GGUF", ["*Q4_K_M.gguf", "Huihui-Qwen3.5-27B-abliterated.mmproj-Q8_0.gguf"], 17.2, False),
    ("Abliterated", "Qwen3.5 35B-A3B", "mradermacher/Huihui-Qwen3.5-35B-A3B-abliterated-GGUF", ["*Q4_K_M.gguf", "Huihui-Qwen3.5-35B-A3B-abliterated.mmproj-Q8_0.gguf"], 21.8, False),
    ("Abliterated", "Qwen3 32B", "RoadToNowhere/Qwen3-32B-abliterated-Q4_K_M-GGUF", None, 19.8, False),
    ("Abliterated", "Dolphin 3.0 Llama 3.1 8B", "mradermacher/Dolphin3.0-Llama3.1-8B-abliterated-GGUF", ["*Q4_K_M.gguf"], 4.9, False),
    ("Abliterated", "Qwen4 35B-A3B (huihui-ai)", "huihui-ai/Huihui-Qwen4-35B-A3B-abliterated-GGUF", ["unsloth/UD-Q4_K_M/*", "unsloth/mmproj-BF16.gguf"], 36.1, False),
    ("Abliterated", "Qwen4 35B-A3B Coder", "mradermacher/Qwen4-35B-A3B-Coder-Uncensored-Abliterated-GGUF", ["*Q4_K_M.gguf", "*mmproj-Q8_0.gguf"], 37.2, False),
    ("Abliterated", "Muse-Glimmer 1.5 30B (CHiPS)", "Kujirachan/Muse-Glimmer-1.5-30B-CHiPS-Abliterated-GGUF", ["*UD-Q4_K_XL.gguf"], 15.7, False),
    ("Abliterated", "DeepSeek V4.1-Flash-1214", "orcarouter/DeepSeek-V4.1-Flash-1214-abliterated-GGUF", ["Mix-128G/*", "mmproj-*-F16.gguf"], 225.5, True),
    ("Abliterated", "NemoChonk-Nano 95B-A7B (APEX)", "mudler/NemoChonk-Nano-95B-A7B-Abliterated-APEX-GGUF", ["*APEX-I-Compact.gguf", "mmproj.gguf"], 49.6, False),
    ("Abliterated", "DeepSeek V4.1 Distill Qwen 9B", "mradermacher/DeepSeek-V4.1-Flash-1017-Distill-Qwen-9B-Abliterated-i1-GGUF", ["*i1-Q4_K_M.gguf"], 5.9, False),
    ("Abliterated", "Jumping-Omni Gemma 4 31B", "mradermacher/Jumping-Omni-Gemma-4-31B-Uncensored-Abliterated-i1-GGUF", ["*i1-Q4_K_M.gguf"], 18.7, False),
    ("Abliterated", "MiniCPM5 15B-A2.5B", "mradermacher/MiniCPM5-15B-A2.5B-Uncensored-Abliterated-i1-GGUF", ["*i1-Q4_K_M.gguf"], 9.1, False),
    ("Obliterated", "Qwen3.8 27B", "OBLITERATUS/Qwen3.8-27B-OBLITERATED", ["*Q4_K_M.gguf", "mmproj-model-bf16.gguf"], 17.7, False),
    ("Obliterated", "Qwen4 35B-A3B", "dmognie/Qwen4-35B-A3B-OBLITERATED-GGUF", ["*Q4_K_M.gguf"], 35.5, False),
    ("Obliterated", "Ornith 1.5 9B", "OBLITERATUS/Ornith-1.5-9B-OBLITERATED", ["*Q4_K_M.gguf", "mmproj-Ornith-1.5-9B-bf16.gguf"], 6.7, False),
    ("Obliterated", "Cyber-Ornith 1.5 9B", "mradermacher/Cyber-Ornith-1.5-9B-OBLITERATED-i1-GGUF", ["*Q4_K_M.gguf"], 5.6, False),
    ("Obliterated", "Gemma 4 E4B", "mradermacher/gemma-4-E4B-it-OBLITERATED-i1-GGUF", ["*Q4_K_M.gguf"], 5.3, False),
    ("Obliterated", "Gemma 4 12B", "mradermacher/Gemma-4-12B-OBLITERATED-GGUF", ["*Q4_K_M.gguf"], 7.4, False),
    ("Obliterated", "DeepSeek V4.1-Flash", "HumanjavaEnterprises/DeepSeek-V4.1-Flash-1017-obliterated-upstream-GGUF", None, 252.1, False),
    ("Obliterated", "Inkling-2-Mini", "OBLITERATUS/Inkling-2-Mini-OBLITERATED", None, 15.3, False),
    ("Obliterated", "Muse-Glimmer 1.5 30B", "OBLITERATUS/Muse-Glimmer-1.5-30B-OBLITERATED", ["*Q4_K_M.gguf", "mmproj-*-BF16.gguf"], 21.1, False),
    ("Obliterated", "NemoChonk-Nano 95B-A7B", "OBLITERATUS/NemoChonk-Nano-95B-A7B-OBLITERATED-GGUF", ["*MXFP4-*-of-*.gguf", "mmproj-*-BF16.gguf"], 61.4, False),
    ("Obliterated", "NemoChonk-Flash 422B-A24B", "OBLITERATUS/NemoChonk-Flash-422B-A24B-OBLITERATED-GGUF", ["*MXFP4-*-of-*.gguf", "mmproj-*-BF16.gguf"], 252.0, False),
    ("Derestricted", "GLM 4.5-Air", "bartowski/ArliAI_GLM-4.5-Air-Derestricted-GGUF", ["*Q4_K_M-*-of-*.gguf"], 73.5, False),
    ("Derestricted", "GLM 4.6", "bartowski/ArliAI_GLM-4.6-Derestricted-GGUF", ["*Q4_K_M-*-of-*.gguf"], 217.7, False),
    ("Derestricted", "GLM 4.6 REAP 268B", "mradermacher/GLM-4.6-REAP-268B-A32B-Derestricted-i1-GGUF", ["*Q4_K_M.gguf"], 162.3, False),
    ("Derestricted", "GLM 4.7-Flash", "mradermacher/GLM-4.7-Flash-Derestricted-GGUF", ["*Q4_K_M.gguf"], 18.1, False),
    ("Derestricted", "gpt-oss-20b", "MaziyarPanahi/gpt-oss-20b-Derestricted-GGUF", ["*Q4_K_M.gguf"], 15.8, False),
    ("Derestricted", "gpt-oss-120b", "gghfez/gpt-oss-120b-Derestricted.MXFP4_MOE-gguf", None, 63.4, False),
    ("Derestricted", "Qwen3.5 27B", "mradermacher/Qwen3.5-27B-Derestricted-i1-GGUF", ["*Q4_K_M.gguf"], 16.5, False),
    ("Derestricted", "Qwen3.5 35B-A3B", "mradermacher/Qwen3.5-35B-A3B-Derestricted-GGUF", ["*Q4_K_M.gguf", "Qwen3.5-35B-A3B-Derestricted.mmproj-Q8_0.gguf"], 21.8, False),
    ("Lorablated", "Hermes 3 Llama 3.1 8B", "bartowski/Hermes-3-Llama-3.1-8B-lorablated-GGUF", ["*Q4_K_M.gguf"], 4.9, False),
    ("Lorablated", "Hermes 3 Llama 3.1 70B", "bartowski/Hermes-3-Llama-3.1-70B-lorablated-GGUF", ["*Q4_K_M.gguf"], 42.5, False),
    ("Lorablated", "Llama 3.1 70B Instruct", "mlabonne/Llama-3.1-70B-Instruct-lorablated-GGUF", ["*Q4_K_M.gguf"], 42.5, False),
    ("Lorablated", "Llama 3.3 Nemotron 70B", "mradermacher/Llama-3.3-Nemotron-70B-Instruct-Lorablated-TA_v0.10-GGUF", ["*Q4_K_M.gguf"], 42.5, False),
    ("Josiefied", "Qwen3 0.6B", "Goekdeniz-Guelmez/Josiefied-Qwen3-0.6B-abliterated-v1-gguf", ["josiefied-qwen3-0.6b-abliterated-v1.q4_0.gguf"], 0.4, False),
    ("Josiefied", "Qwen3 4B", "Goekdeniz-Guelmez/Josiefied-Qwen3-4B-abliterated-v1-gguf", ["josiefied-qwen3-4b-abliterated-v1_q4_k_m.gguf"], 2.5, False),
    ("Josiefied", "Qwen3 8B", "bartowski/Goekdeniz-Guelmez_Josiefied-Qwen3-8B-abliterated-v1-GGUF", ["*Q4_K_M.gguf"], 5.0, False),
    ("Josiefied", "Qwen3 14B", "bartowski/Goekdeniz-Guelmez_Josiefied-Qwen3-14B-abliterated-v3-GGUF", ["*Q4_K_M.gguf"], 9.0, False),
    ("Josiefied", "Qwen3 30B-A3B", "mradermacher/Josiefied-Qwen3-30B-A3B-abliterated-v2-GGUF", ["*Q4_K_M.gguf"], 18.6, False),
    ("Josiefied", "Qwen2.5 1.5B", "Goekdeniz-Guelmez/Josiefied-Qwen2.5-1.5B-Instruct-abliterated-v3-gguf", ["*Q4_K_M.gguf"], 1.0, False),
    ("Josiefied", "Qwen2.5 14B", "mradermacher/Josiefied-Qwen2.5-14B-Instruct-abliterated-v2-i1-GGUF", ["*Q4_K_M.gguf"], 9.0, False),
    ("Josiefied", "Llama 3.2 1B", "mradermacher/Josiefied-Llama-3.2-1B-Instruct-abliterated-v1-GGUF", ["*Q4_K_M.gguf"], 0.8, False),
    ("Josiefied", "DeepSeek R1 0528 Qwen3 8B", "mradermacher/Josiefied-DeepSeek-R1-0528-Qwen3-8B-abliterated-v1-i1-GGUF", ["*Q4_K_M.gguf"], 5.0, False),
    ("Ablated", "DeepSeek R1 Qwen2.5 32B", "bartowski/deepseek-r1-qwen-2.5-32B-ablated-GGUF", ["*Q4_K_M.gguf"], 19.9, False),
    ("Ablated", "Llama 3.3 70B Instruct", "bartowski/Llama-3.3-70B-Instruct-ablated-GGUF", ["*Q4_K_M.gguf"], 42.5, False),
    ("Ablated", "Llama 3.1 8B Instruct", "mradermacher/Meta-Llama-3.1-8B-Instruct-ablated-i1-GGUF", ["*Q4_K_M.gguf"], 4.9, False),
    ("Decensored", "Qwen3.8 9B", "hUh63/Qwen3.8-9B-Decensored-MTP-Q4_K_M-GGUF", None, 7.7, False),
    ("Decensored", "granite 4.2 8B", "qcokvd1/granite-4.2-8b-decensored-GGUF", ["*Q4_K_M.gguf"], 5.3, False),
    ("Decensored", "LFM 1.7B", "mradermacher/LFM1.7B-heretic-nosyco-decensored-i1-GGUF", ["*Q4_K_M.gguf"], 1.1, False),
    ("Decensored", "Gemma 4 12B", "prithivMLmods/gemma-4-12B-it-heretic_decensored-GGUF", ["*Q4_K_M.gguf", "gemma-4-12B-it-heretic_decensored.mmproj-q8_0.gguf"], 7.5, False),
    ("NoRefusal", "Llama 3 8B Instruct", "mradermacher/Llama-3-8B-Instruct-norefusal-GGUF", ["*Q4_K_M.gguf"], 4.9, False),
    ("NoRefusal", "Llama 3 70B Instruct", "mradermacher/Llama-3-70B-Instruct-norefusal-GGUF", ["*Q4_K_M.gguf"], 42.5, False),
    ("Jailbroken", "Qwen3 8B", "mradermacher/Qwen3-8B-Jailbroken-GGUF", ["*Q4_K_M.gguf"], 5.0, False),
    ("Jailbroken", "Qwen2.5 7B Instruct", "mradermacher/Qwen2.5-7B-Instruct-Jailbroken-GGUF", ["*Q4_K_M.gguf"], 4.7, False),
    ("Heretic", "Qwen4 35B-A3B", "synthetic0x/Qwen4-35B-A3B-Heretic-GGUF", ["Qwen4-35B-A3B-Heretic-Q4_K_M.gguf", "mmproj-Qwen4-35B-A3B-Heretic-BF16.gguf"], 36.9, False),
    ("Heretic", "Qwen3.8 27B", "0bserverx/Qwen3.8-27B-Heretic-Abliterated-Uncensored-GGUF", ["Qwen3.8-27B-Heretic-Q4_K_M.gguf", "mmproj-Qwen3.8-27B-Q8_0.gguf"], 17.2, False),
    ("Heretic", "Qwen3.6 35B-A3B", "mradermacher/Qwen3.6-35B-A3B-uncensored-heretic-i1-GGUF", ["*Q4_K_M.gguf"], 21.2, False),
    ("Heretic", "Qwen3.5 122B-A10B", "mradermacher/Qwen3.5-122B-A10B-heretic-v2-GGUF", ["*Q4_K_M.gguf", "Qwen3.5-122B-A10B-heretic-v2.mmproj-Q8_0.gguf"], 74.8, False),
    ("Heretic", "Gemma 4 E4B", "llmfan46/gemma-4-E4B-it-ultra-uncensored-heretic-GGUF", ["*Q4_K_M.gguf", "gemma-4-E4B-it-mmproj-BF16.gguf"], 6.3, False),
    ("Heretic", "Gemma 4 12B", "culturerevolt/gemma-4-12b-heretic-abliterated-GGUF", ["*Q4_K_M.gguf", "gemma-4-12b-heretic-mmproj-f16.gguf"], 7.6, False),
    ("Heretic", "Gemma 4 26B-A4B", "llmfan46/gemma-4-26B-A4B-it-ultra-uncensored-heretic-GGUF", ["*Q4_K_M.gguf", "gemma-4-26B-A4B-it-mmproj-BF16.gguf"], 18.0, False),
    ("Heretic", "Gemma 4 31B", "mradermacher/gemma-4-31B-it-heretic-GGUF", ["*Q4_K_M.gguf"], 18.7, False),
    ("Heretic", "Mistral-Small-4 119B", "Rioky/Mistral-Small-4-119B-2603-heretic-gguf", ["*Q4_K_M.gguf", "Mistral-Small-4-119B-2603-heretic-mmproj-Q8_0.gguf"], 73.8, False),
    ("Heretic", "gpt-oss-120b", "bartowski/kldzj_gpt-oss-120b-heretic-v2-GGUF", ["*MXFP4_MOE-*-of-*.gguf"], 63.4, False),
    ("Heretic", "Spark-X2.5 4B", "soyaakinohara/Spark-X2.5-4B-Heretic-jp-gguf", ["*Q4_K_M.gguf"], 2.6, False),
    ("Heretic", "Inkling-2-Mini", "JoaoZaokk/Inkling-2-Mini-Heretic-GGUF", ["*Q4_K_M.gguf", "mmproj-Inkling-2-Mini-Q8_0.gguf"], 17.0, False),
    ("Heretic", "Laguna-S-2.1", "mradermacher/Laguna-S-2.1-Uncensored-Heretic-i1-GGUF", ["*Q4_K_M.gguf"], 71.2, False),
    ("Heretic", "Ternary-Bonsai 2 27B", "OS-Software/Ternary-Bonsai-2-27B-Uncensored-Heretic-GGUF", None, 14.7, False),
    ("Heretic", "Llama 3 8B Instruct", "lenalibon/Meta-Llama-3-8B-Instruct-heretic-mlabonne", None, 16.1, False),
    ("Heretic", "Swift-Qwen4 35B-A3B", "OS-Software/Swift-Qwen4-35B-A3B-Uncensored-Heretic-GGUF", ["*UD-IQ4_XS-*-of-*.gguf", "mmproj-Qwen4-35B-A3B-BF16.gguf"], 32.9, False),
    ("Heretic", "Muse-Glimmer 1.5 30B", "synthetic0x/Muse-Glimmer-1.5-30B-Heretic-GGUF", ["*Heretic-Q4_K_M.gguf", "mmproj-*-F16.gguf"], 20.8, False),
    ("Heretic", "NemoChonk-Nano 95B-A7B", "synthetic0x/NemoChonk-Nano-95B-A7B-Heretic-GGUF", ["MXFP4_MOE/*", "mmproj-*-BF16.gguf"], 58.6, False),
    ("Uncensored", "Qwen4 35B-A3B (AtomicChat)", "AtomicChat/Qwen4-35B-A3B-Uncensored-GGUF", ["*Q4_K_M-*-of-*.gguf", "mmproj-Qwen4-35B-A3B-F16.gguf"], 39.5, False),
    ("Uncensored", "Inkling-2-Mini (AtomicChat)", "AtomicChat/Inkling-2-Mini-Uncensored-GGUF", ["Inkling-2-Mini-Uncensored-AD-Q4_K.gguf", "mmproj-Inkling-2-Mini-Uncensored-F16.gguf"], 17.2, False),
    ("Uncensored", "LFM2.5 24B-A2B (AtomicChat)", "AtomicChat/LFM2.5-24B-A2B-Uncensored-GGUF", ["*Q4_K_M.gguf"], 15.4, False),
    ("Uncensored", "LFM3 1.7B (AtomicChat)", "AtomicChat/LFM3-1.7B-Uncensored-GGUF", ["*Q4_K_M.gguf"], 1.1, False),
    ("Uncensored", "MiniCPM-V 4.7 35B (AtomicChat)", "AtomicChat/MiniCPM-V-4.7-35B-A3B-Uncensored-GGUF", ["MiniCPM-V-4.7-35B-A3B-Uncensored-AD-Q4_K-IQ4_XS.gguf", "mmproj-MiniCPM-V-4.7-35B-A3B-Uncensored-F16.gguf"], 21.2, False),
    ("Uncensored", "Ternary-Bonsai 2.5 27B (AtomicChat)", "AtomicChat/Ternary-Bonsai-2.5-27B-Uncensored-GGUF", None, 6.0, False),
    ("Uncensored", "DeepSeek V4.1-Flash (AtomicChat)", "AtomicChat/DeepSeek-V4.1-Flash-1017-Uncensored-GSQ-RCO-GGUF", ["*IQ2_XXS-*-of-*.gguf"], 138.2, False),
    ("Uncensored", "Qwen3.5 2B (HauhauCS)", "HauhauCS/Qwen3.5-2B-Uncensored-HauhauCS-Aggressive", ["*Q4_K_M.gguf", "mmproj-Qwen3.5-2B-Uncensored-HauhauCS-Aggressive-f16.gguf"], 1.9, False),
    ("Uncensored", "Qwen3.5 4B (HauhauCS)", "HauhauCS/Qwen3.5-4B-Uncensored-HauhauCS-Aggressive", ["*Q4_K_M.gguf", "mmproj-Qwen3.5-4B-Uncensored-HauhauCS-Aggressive-BF16.gguf"], 3.4, False),
    ("Uncensored", "Qwen3.5 9B (HauhauCS)", "HauhauCS/Qwen3.5-9B-Uncensored-HauhauCS-Aggressive", ["*Q4_K_M.gguf", "mmproj-Qwen3.5-9B-Uncensored-HauhauCS-Aggressive-BF16.gguf"], 6.5, False),
    ("Uncensored", "Qwen3.5 35B-A3B (HauhauCS)", "HauhauCS/Qwen3.5-35B-A3B-Uncensored-HauhauCS-Aggressive", ["*Q4_K_M.gguf", "mmproj-Qwen3.5-35B-A3B-Uncensored-HauhauCS-Aggressive-f16.gguf"], 22.1, False),
    ("Uncensored", "Qwen3.5 122B-A10B (HauhauCS)", "HauhauCS/Qwen3.5-122B-A10B-Uncensored-HauhauCS-Aggressive", ["*Q4_K_M.gguf", "mmproj-Qwen3.5-122B-A10B-Uncensored-HauhauCS-Aggressive-f16.gguf"], 75.1, False),
    ("Uncensored", "Qwen3.6 27B (HauhauCS)", "HauhauCS/Qwen3.6-27B-Uncensored-HauhauCS-Aggressive", ["*IQ4_XS.gguf", "mmproj-Qwen3.6-27B-Uncensored-HauhauCS-Aggressive-f16.gguf"], 16.0, False),
    ("Uncensored", "Qwen3.6 35B-A3B (HauhauCS)", "HauhauCS/Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive", ["*Q4_K_M.gguf", "mmproj-Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive-f16.gguf"], 22.1, False),
    ("Uncensored", "Qwen3.8 27B (HauhauCS)", "HauhauCS/Qwen3.8-27B-Uncensored-HauhauCS-Aggressive-MTP-GGUF", ["*IQ4_XS.gguf", "mmproj-Qwen3.8-27B-Uncensored-HauhauCS-Aggressive-BF16.gguf"], 16.6, False),
    ("Uncensored", "Gemma 4 E2B (HauhauCS)", "HauhauCS/Gemma-4-E2B-Uncensored-HauhauCS-Aggressive", ["*IQ3_M.gguf", "mmproj-Gemma-4-E2B-Uncensored-HauhauCS-Aggressive-f16.gguf"], 4.1, False),
    ("Uncensored", "Gemma 4 E4B (HauhauCS)", "HauhauCS/Gemma-4-E4B-Uncensored-HauhauCS-Aggressive", ["*Q4_K_M.gguf", "mmproj-Gemma-4-E4B-Uncensored-HauhauCS-Aggressive-f16.gguf"], 6.3, False),
    ("Uncensored", "Gemma 4 12B (HauhauCS)", "HauhauCS/Gemma4-12B-QAT-Uncensored-HauhauCS-Balanced", None, 7.8, False),
    ("Uncensored", "Gemma 4 26B-A4B (HauhauCS)", "HauhauCS/Gemma4-26B-A4B-QAT-Uncensored-HauhauCS-Balanced-MTP", None, 18.2, False),
    ("Uncensored", "Gemma 4 31B (HauhauCS)", "HauhauCS/Gemma4-31B-QAT-Uncensored-HauhauCS-Balanced-MTP", None, 20.2, False),
    ("Uncensored", "GLM 4.7-Flash (HauhauCS)", "HauhauCS/GLM-4.7-Flash-Uncensored-HauhauCS-Aggressive", ["*Q4_K_M.gguf"], 18.1, False),
    ("Uncensored", "Nemotron3-Nano 4B (HauhauCS)", "HauhauCS/Nemotron3-Nano-4B-Uncensored-HauhauCS-Aggressive", ["*Q4_K_M.gguf"], 2.8, False),
    ("Uncensored", "Qwen3.6 27B (AEON-7)", "AEON-7/Qwen3.6-27B-AEON-Ultimate-Uncensored-BF16", None, 55.6, False),
    ("Uncensored", "Qwen3.8 27B (AEON-7)", "AEON-7/Qwen3.8-27B-AEON-ULTIMATE-UNCENSORED-BF16", None, 55.6, False),
    ("Uncensored", "Ornith 1.0 35B (AEON-7)", "AEON-7/Ornith-1.0-35B-AEON-Ultimate-Uncensored-BF16", None, 70.2, False),
    ("Uncensored", "Gemma 4 E4B (AEON-7)", "AEON-7/Gemma-4-E4B-it-Uncensored-NVFP4", None, 10.2, False),
    ("Uncensored", "Gemma 4 26B-A4B (AEON-7)", "AEON-7/Gemma-4-26B-A4B-it-Uncensored-NVFP4", None, 16.5, False),
    ("Uncensored", "Ornith 1.5 9B", "mradermacher/Ornith-1.5-9B-uncensored-GGUF", ["*Q4_K_M.gguf", "Ornith-1.5-9B-uncensored.mmproj-Q8_0.gguf"], 6.3, False),
    ("Uncensored", "Qwen3.8 Flash-Next", "mradermacher/Qwen3.8-Flash-Next-Uncensored-GGUF", ["*IQ4_XS.gguf", "Qwen3.8-Flash-Next-Uncensored.mmproj-Q8_0.gguf"], 99.0, False),
    ("Uncensored", "Qwen3.8 27B", "JonathanColetti/Qwen3.8-27B-Uncensored-GGUF", ["Qwen3.8-27B-Uncensored-Q4_K_M.gguf", "mmproj-Qwen3.8-27B-Uncensored-F16.gguf"], 17.7, False),
    ("Uncensored", "GLM-5.3-Flash", "BoldingBuilds/GLM-5.3-Flash-Uncensored-GGUF", None, 77.9, False),
    ("Uncensored", "Hy4-flash", "alesha-pro/Hy4-flash-Uncensored-GGUF", ["*IQ2_XXS-*-of-*.gguf", "mmproj-Hy4-flash-bf16.gguf"], 115.5, False),
    ("Uncensored", "gpt-oss-120b", "mradermacher/gpt-oss-120b-Uncensored-i1-GGUF", ["*Q4_K_M.gguf"], 87.9, False),
    ("Uncensored", "Laguna-S-2.1", "mradermacher/Laguna-S-2.1-Uncensored-i1-GGUF", ["*Q4_K_M.gguf"], 71.2, False),
    ("Uncensored", "Sakura MiniMax-H3", "webmp3/Sakura-MiniMax-H3-Uncensored-GGUF", ["*Q4_K_M*.gguf"], 15.1, False),
    ("Uncensored", "Qwen4 35B-A3B (HauhauCS)", "HauhauCS/Qwen4-35B-A3B-Uncensored-HauhauCS-Balanced", ["*IQ4_XS.gguf", "mmproj-*-f16.gguf"], 42.1, False),
    ("Uncensored", "Muse-Glimmer 1.5 30B (AtomicChat)", "AtomicChat/Muse-Glimmer-1.5-30B-Uncensored-GGUF", ["*Uncensored-Q4_K_M.gguf", "mmproj-*-F16.gguf"], 20.8, False),
    ("Uncensored", "DeepSeek V4.1-Flash-1214 (AtomicChat)", "AtomicChat/DeepSeek-V4.1-Flash-1214-Uncensored-GSQ-RCO-GGUF", ["DeepSeek-V4.1-Flash-1214-GSQ-RCO-IQ2_XXS-000??-of-00007.gguf", "mmproj-DeepSeek-V4.1-Flash-1214-BF16.gguf"], 250.0, False),
    ("Uncensored", "NemoChonk-Nano 95B-A7B (AtomicChat)", "AtomicChat/NemoChonk-Nano-95B-A7B-Uncensored-GGUF", ["*-Q4_K_M/*", "mmproj-*-BF16.gguf"], 62.4, False),
    ("Uncensored", "Ling-3.2-air", "mradermacher/Ling-3.2-air-Uncensored-i1-GGUF", ["*i1-Q4_K_M.gguf"], 77.0, False),
    ("Uncensored", "Jumping-Omni Gemma 4 26B-A4B", "mradermacher/Jumping-Omni-Gemma-4-26B-A4B-Uncensored-i1-GGUF", ["*i1-Q4_K_M.gguf"], 16.8, False),
    ("Uncensored", "Nanbeige4.3 3B", "barozp/Nanbeige4.3-3B-Uncensored-GGUF", ["*Q4_K_M.gguf"], 2.6, False),
    ("Dolphin", "Dolphin 2.9.1 Yi 1.5 34B", "mradermacher/dolphin-2.9.1-yi-1.5-34b-GGUF", ["*Q4_K_M.gguf"], 20.7, False),
    ("Dolphin", "Dolphin 3.0 Llama 3.1 8B", "dphn/Dolphin3.0-Llama3.1-8B-GGUF", ["*Q4_K_M.gguf"], 4.9, False),
    ("Dolphin", "Dolphin 3.0 Llama 3.2 3B", "bartowski/Dolphin3.0-Llama3.2-3B-GGUF", ["*Q4_K_M.gguf"], 2.0, False),
    ("Dolphin", "Dolphin Mistral 24B Venice", "bartowski/cognitivecomputations_Dolphin-Mistral-24B-Venice-Edition-GGUF", ["*Q4_K_M.gguf"], 14.3, False),
    ("Dolphin", "Dolphin 3.0 Mistral 24B", "bartowski/cognitivecomputations_Dolphin3.0-Mistral-24B-GGUF", ["*Q4_K_M.gguf"], 14.3, False),
    ("Dolphin", "Dolphin 2.9 Llama 3 8B", "bartowski/dolphin-2.9-llama3-8b-GGUF", ["*Q4_K_M.gguf"], 4.9, False),
    ("Dolphin", "Dolphin 2.9.3 Mistral Nemo 12B", "dphn/dolphin-2.9.3-mistral-nemo-12b-gguf", ["*Q4_K_M.gguf"], 7.5, False),
    ("Dolphin", "Dolphin 2.6 Phi-2", "TheBloke/dolphin-2_6-phi-2-GGUF", ["*Q4_K_M.gguf"], 1.8, False),
    ("Dolphin", "Dolphin 3.0 Qwen2.5 1.5B", "bartowski/Dolphin3.0-Qwen2.5-1.5B-GGUF", ["*Q4_K_M.gguf"], 1.0, False),
    ("Amoral", "Gemma 3 1B", "mradermacher/amoral-gemma3-1B-v2-GGUF", ["*Q4_K_M.gguf"], 0.8, False),
    ("Amoral", "Gemma 3 4B", "bartowski/soob3123_amoral-gemma3-4B-GGUF", ["*Q4_K_M.gguf"], 2.5, False),
    ("Amoral", "Gemma 3 12B", "bartowski/soob3123_amoral-gemma3-12B-v2-GGUF", ["*Q4_K_M.gguf"], 7.3, False),
    ("Amoral", "Gemma 3 27B", "mradermacher/amoral-gemma3-27B-v2-qat-i1-GGUF", ["*Q4_K_M.gguf"], 16.5, False),
    ("Amoral", "Qwen3 14B", "Alcoft/soob3123_amoral-qwen3-14B-GGUF", ["*Q4_K_M.gguf"], 9.0, False),
    ("Unaligned", "Llama 3 8B", "bartowski/LLAMA-3_8B_Unaligned_BETA-GGUF", ["*Q4_K_M.gguf"], 4.9, False),
    ("Unaligned", "Phi-4 Thinker", "mradermacher/Unaligned-Thinker-PHI-4-i1-GGUF", ["*Q4_K_M.gguf"], 8.9, False),
    ("Unbound", "Inkling-2-Mini", "nokeepai/Inkling-2-Mini-Unbound-GGUF", ["Inkling-2-Mini-Unbound-Q4_K_M.gguf", "mmproj-Inkling-2-Mini-Q8_0.gguf"], 17.9, False),
    ("Unbound", "Qwen4 35B-A3B", "nokeepai/Qwen4-35B-A3B-Unbound-GGUF", ["Q4_K_M/*", "mmproj-Q8_0.gguf"], 37.9, False),
    ("Unbound", "Gemma 4 31B Vellum", "ND911/Gemma-4-31B-Vellum-Unbound-GGUF", ["*Q4_K_M.gguf", "mmproj-Gemma-4-31B-Vellum-Unbound-f16.gguf"], 19.9, False),
    ("Unhinged", "mythos 9B", "fableforge-ai/mythos-9b-unhinged-GGUF", ["*Q4_K_M.gguf"], 5.0, False),
    ("Unhinged", "Dobby Llama 3.3 70B", "bartowski/SentientAGI_Dobby-Unhinged-Llama-3.3-70B-GGUF", ["*Q4_K_M.gguf"], 42.5, False),
    ("Unhinged", "Dobby Mini Llama 3.1 8B", "mradermacher/Dobby-Mini-Unhinged-Llama-3.1-8B-i1-GGUF", ["*Q4_K_M.gguf"], 4.9, False),
    ("Merges", "Qwen3.5 9B Defiant Fable (DavidAU)", "DavidAU/Qwen3.5-9B-The-Defiant-Fable-Uncensored-Heretic-NEO-IMATRIX-MAX-MTP-GGUF", ["Qwen3.5-9B-The-Defiant-Fable-Uncnr-Heretic-NEO-MAX-Q4_K_M.gguf", "mmproj-F16.gguf"], 7.7, False),
    ("Merges", "Qwen3.6 27B Fable Fusion (DavidAU)", "DavidAU/Qwen3.6-27B-Fable-Fusion-711-Uncensored-Heretic-NM-DAU-NEO-MAX-MTP-GGUF", ["Qwen3.6-27B-Fable-Fus-711-UnHeretic-NM-DAU-NEO-MAX-NEO-Q4_K_M.gguf", "mmproj-F16.gguf"], 19.0, False),
    ("Merges", "Qwen3.6 40B Deckard (DavidAU)", "DavidAU/Qwen3.6-40B-Claude-4.6-Opus-Deckard-Heretic-Uncensored-Thinking-NEO-CODE-Di-IMatrix-MAX-GGUF", ["*Q4_K_M.gguf", "mmproj-F16.gguf"], 25.2, False),
    ("Merges", "Qwen3.8 27B Cold Fusion (DavidAU)", "DavidAU/Qwen3.8-27B-TURBO-Fable-Cold-Fusion-735-882-Heretic-Uncensored-NEO-CODER-MAX-MTP-GGUF", ["Qwen3.8-27B-TurboFCFusion-735-882-Here-Uncen-NEO-CODER-MAX-Q4_K_M.gguf", "mmproj-F16.gguf"], 19.0, False),
    ("Merges", "Qwen3.8 40B Ultimate (DavidAU)", "DavidAU/Qwen3.8-40B-Ultimate-Heretic-Uncensored-Turbo-Brilliance-2.0-50x-NEO-GGUF", ["Qwen3.8-40B-Ultimate-Heretic-Uncn-Turbo-Brilli-50x-AGI-NEO-IQ4_XS.gguf", "mmproj-F16.gguf"], 22.7, False),
    ("Merges", "Inkling-2-Mini 26B (DavidAU)", "DavidAU/Inkling-2-Mini-26B-Heretic-Uncensored-Turbo-Brilliance-V2.0-50X-NEO-GGUF", ["*Q4_K_M.gguf", "mmproj-F16.gguf"], 18.1, False),
]

# Files that sit next to the weights but are not a model quantization.
AUX_RE = re.compile(
    r"mmproj|(^|[/\-_.])imatrix|(^|[/\-_.])mtp|patch|(^|[/\-_.])lora([\-_.]|$)", re.IGNORECASE
)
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
            members = [entry for entry in CATALOG if entry[0] == fam]
            group_gb = sum(entry[4] for entry in members)
            print(f"\n  {fam}  ({len(members)} models, ~{group_gb:,.0f} GB)")
        note = "  [needs HF login]" if gated else ""
        print(f"  {index:>3}. {label:<36} ~{size_gb:>6.1f} GB{note}")
        print(f"       {repo}")
    total = sum(entry[4] for entry in CATALOG)
    print(f"\n  All {len(CATALOG)} models with default files: ~{total:,.0f} GB\n")


def parse_selection(text: str) -> list[int]:
    """Turn '1,3,5-8', group names or 'all' into sorted zero-based catalog indexes."""
    text = text.strip().lower()
    if text in ("all", "a", "*"):
        return list(range(len(CATALOG)))
    chosen: set[int] = set()
    for part in re.split(r"[,\s]+", text):
        if not part:
            continue
        match = re.fullmatch(r"(\d+)(?:-(\d+))?", part)
        if not match:
            in_group = [i for i, entry in enumerate(CATALOG) if entry[0].lower() == part]
            if not in_group:
                raise ValueError(
                    f"'{part}' is not a number, a range like 3-6, a group name or 'all'")
            chosen.update(in_group)
            continue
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
            answer = input("Select models (e.g. 1  or  1,4,7-9  or  a group name like heretic  or  all;\n"
                           "q to quit): ")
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


class Cancelled(Exception):
    """The user stopped the download (used by the UI)."""


class ChecksumError(ValueError):
    """The finished file does not match the sha256 Hugging Face lists for it."""


# sha256 of each large file, as Hugging Face lists it: {(repo, name): hex digest}.
# Filled by list_repo_files; fetch_file checks every download against it.
HASHES: dict[tuple[str, str], str] = {}


def with_retries(action, what: str, log=None, cancel=None):
    """Run action(), retrying temporary network failures with backoff."""
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            return action()
        except Cancelled:
            raise
        except Exception as error:
            if not is_temporary(error) or attempt == MAX_RETRIES:
                raise
            wait = 5 * 2 ** (attempt - 1)
            message = (f"{what} failed ({type(error).__name__}: {error}). "
                       f"Retry {attempt}/{MAX_RETRIES - 1} in {wait}s ...")
            if log:
                log(message)
            else:
                print(f"\n      {message}")
            for _ in range(wait * 10):
                if cancel is not None and cancel.is_set():
                    raise Cancelled()
                time.sleep(0.1)


def open_url(url: str, token, extra_headers=None):
    headers = {"User-Agent": USER_AGENT}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    headers.update(extra_headers or {})
    return urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=TIMEOUT)


def list_repo_files(repo: str, token) -> list[tuple[str, int]]:
    with open_url(f"{HUB}/api/models/{repo}?blobs=true", token) as response:
        info = json.load(response)
    siblings = info.get("siblings", [])
    for s in siblings:
        digest = (s.get("lfs") or {}).get("sha256")
        if isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest):
            HASHES[(repo, s["rfilename"])] = digest
    return [(s["rfilename"], s.get("size") or 0) for s in siblings]


def hash_file(path: str, hasher, cancel=None) -> None:
    """Feed an existing file into hasher (used for the part already downloaded)."""
    with open(path, "rb") as handle:
        while True:
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            chunk = handle.read(CHUNK * 8)
            if not chunk:
                return
            hasher.update(chunk)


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


def fetch_file(repo: str, name: str, size: int, local_path: str, token,
               progress=None, cancel=None) -> str:
    """Download one file to local_path, resuming a partial download if present.

    progress(done_bytes, total_bytes), if given, replaces the terminal bar.
    cancel, a threading.Event, stops the download (the .part file is kept).
    Returns "verified" when the file matched Hugging Face's sha256, or
    "unchecked" when Hugging Face lists none (small files such as README.md).
    Raises ChecksumError, and deletes the file, when it does not match.
    """
    expected = HASHES.get((repo, name))
    hasher = hashlib.sha256() if expected else None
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
            if hasher and have:
                hash_file(part_path, hasher, cancel)  # the part downloaded earlier
            bar = None if progress else ProgressBar(size, have)
            if have and not progress:
                print(f"      resuming at {human(have)}")
            done = have
            if progress:
                progress(done, size)
            try:
                with open(part_path, "ab" if have else "wb") as output:
                    while True:
                        if cancel is not None and cancel.is_set():
                            raise Cancelled()
                        chunk = response.read(CHUNK)
                        if not chunk:
                            break
                        output.write(chunk)
                        if hasher:
                            hasher.update(chunk)
                        done += len(chunk)
                        if progress:
                            progress(done, size)
                        else:
                            bar.advance(len(chunk))
            finally:
                if bar:
                    bar.finish()
        got = os.path.getsize(part_path)
        if size and got < size:
            raise EOFError(f"connection closed after {human(got)} of {human(size)}")
        if size and got > size:
            os.remove(part_path)
            raise ValueError(f"received {human(got)}, expected {human(size)}")
    elif hasher:  # the whole file was already in the .part file
        hash_file(part_path, hasher, cancel)
    if hasher and hasher.hexdigest() != expected:
        os.remove(part_path)
        raise ChecksumError("the file does not match the checksum Hugging Face lists for it, so it "
                            "was deleted. It was damaged or changed on the way. Try again.")
    os.replace(part_path, local_path)
    return "verified" if hasher else "unchecked"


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
            result = with_retries(
                lambda: fetch_file(plan["repo"], name, size, local_path, args.token),
                f"Download of {name}",
            )
            if result == "verified":
                print("      checksum matches Hugging Face")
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
        description="Download abliterated and uncensored models from Hugging Face.",
        epilog="With no --select/--all, an interactive menu is shown.",
    )
    parser.add_argument("--list", action="store_true", help="show the catalog and exit")
    parser.add_argument("--select", metavar="N[,N-M]", help="entries to download, e.g. 1,4,7-9 or a group name such as heretic")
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
            print(f"  {index + 1:>3}. {entry[1]:<36} SKIPPED: {reason}")
            failures[entry[2]] = [str(reason)]
            continue
        plans.append(plan)
        note = f"  ({plan['note']})" if plan["note"] else ""
        print(f"  {index + 1:>3}. {plan['label']:<36} {len(plan['files']):>3} file(s) "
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
