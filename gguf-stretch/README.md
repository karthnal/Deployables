# gguf-stretch

A small Rust layer that sits in front of [llama.cpp](https://github.com/ggml-org/llama.cpp)'s
`llama-server` and makes old hardware useful again. It:

- runs models that are too big for one GPU, by spreading their layers over several cards
  and putting what is left in system RAM;
- keeps several models loaded at once, tracking the memory each one was promised;
- gives old cards (a Tesla K80, for example) their own llama.cpp build, since current
  builds and Ollama refuse them;
- serves all of it on one OpenAI-style endpoint and loads a model the first time it is asked for.

It is slower than fitting everything on one modern GPU. That is the trade.

## Build

```bash
cargo build --release
```

The binary is `target/release/gguf-stretch` (`.exe` on Windows). It does not contain
llama.cpp: point it at one or more `llama-server` builds in the config.

## Use

```bash
gguf-stretch devices                  # RAM and NVIDIA cards on this machine
gguf-stretch inspect model.gguf       # layer sizes of a model
gguf-stretch plan                     # where every model would land, loaded in order
gguf-stretch plan big-model small-one # same, for just these
gguf-stretch serve                    # start the API
```

Copy `stretch.example.toml` to `stretch.toml` first. All commands read `stretch.toml` from
the current folder, or the file given with `--config`.

Point any OpenAI-compatible client at `http://127.0.0.1:8080/v1`. The `model` field of the
request picks the model. Also available:

| Path | What it does |
| --- | --- |
| `GET /v1/models` | configured models and whether each is loaded |
| `GET /status` | memory planned per card and in RAM, and what is loaded where |
| `POST /admin/load/{model}` | load now instead of on first request |
| `POST /admin/unload/{model}` | unload (refused while the model is answering) |

Each model's `llama-server` output goes to `logs/<model>.log`.

## How placement works

The GGUF header gives the size of every layer. For a model, each backend is tried: its
cards are filled fastest first (by the `speed` you set), and remaining layers go to system
RAM. The backend with the most layers on fast memory wins, and the result is passed to
`llama-server` as `-ngl` and `--tensor-split`. Memory promised to loaded models is
subtracted before the next one is planned, so a second model lands on whatever is still
free, often the old card or RAM.

When a model fits nowhere, the model idle longest is unloaded and planning is retried.
With `on_pressure = "evict"` idle models are also unloaded whenever that gets the new model
onto faster memory.

The numbers are estimates: layer weights and KV cache are computed, and llama.cpp's
scratch buffers are covered by `overhead_mb` per card (700 by default). If a load fails
with out-of-memory in the log, raise `overhead_mb` or `reserve_mb` for that card.

## Old cards

A card can only be used through a llama.cpp build that still supports it. For a Tesla K80
that means the 470-series NVIDIA driver and CUDA 11.4 at most, so build llama.cpp from
source against CUDA 11.4 (an older llama.cpp release may be needed), or try a Vulkan build.
Give that build its own `[[backend]]`. A model runs inside one backend, so one model
cannot be split between cards that need different builds; different models can use
different backends at the same time.

Models pulled with Ollama are GGUF files too: the large `sha256-...` blobs under its
`models/blobs` folder can be used as a model `path`.

## Limits

- Text models only (anything `llama-server` runs).
- Card memory comes from the config, not from live readings, so memory used by other
  programs is only covered by `reserve_mb`.
- Tested against a stand-in for `llama-server` and a real GGUF header; not yet run on
  real GPUs.
