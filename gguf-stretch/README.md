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

See [docs/nodes.md](docs/nodes.md) for what hardware can be a node — Android phones (via
Termux, no root), PS4s, mini-PCs, Raspberry Pis — and what can't (iPhones, Xbox One).

## Build

```bash
cargo build --release
```

Builds for ARM64 too (`cargo build --release --target aarch64-unknown-linux-gnu`, or just
build it in Termux on the phone), so phones are first-class nodes.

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
| `GET /admin/plan/{model}` | how well this machine could place the model now (peers ask this) |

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

## Several machines

There are two ways to use more than one machine, and they can be combined.

**Peers: whole models on other machines.** Run `gguf-stretch` on each machine with its own
config, and list the others under `[[peer]]` on the one your clients talk to (that one can
be a node itself, or a pure coordinator that hosts nothing). `/v1/models` and `/status`
cover the whole group.

For each request the coordinator asks every machine, in parallel, how busy it is with that
model and how well it could place it, then sends the request to the **least-loaded machine
that already has the model**, only falling back to one that must load it first when the
loaded machines are meaningfully busier (worth `LOAD_PENALTY` queued requests). This
spreads a burst across a swarm of equal nodes instead of piling it onto whichever one
loaded the model first; requests already sent but not yet reported are counted too, so a
sudden flood still fans out. A machine that is switched off or mid-crash simply isn't a
candidate, so the swarm keeps serving on the survivors with no configuration change. Speed
is the same as running on that machine directly; keep `speed` values comparable across the
configs, since they break ties.

**Workers: one model across machines.** A `[[backend.worker]]` is a llama.cpp `rpc-server`
whose cards are added to a backend, so a model larger than any one machine can span
several. Every token crosses the network, so this is the slow option, and it needs the
model file only on the machine running `llama-server`. `rpc-server` has no
authentication: use it on a trusted network only.

A card should be handed out by one `gguf-stretch` only. Do not list a machine's cards as
workers on one machine and as local devices in that machine's own config.

## Mixed generations in one rig

A worker can also be a second llama.cpp build on the same machine (give it `server =` and
it is started for you). That lets one model span, say, a CUDA card and an AMD card through
a Vulkan `rpc-server`. The limit is the operating system, which loads one NVIDIA driver
version: NVIDIA cards that need different driver generations cannot share one OS install.
Put the odd generation in another machine, or in a virtual machine with the card passed
through, and join it as a worker or a peer.

## Old cards

A card can only be used through a llama.cpp build that still supports it. For a Tesla K80
that means the 470-series NVIDIA driver and CUDA 11.4 at most, so try, in this order:

1. A Vulkan build of llama.cpp. There is no CUDA version to match, so it is the quickest test.
2. llama.cpp built from source against CUDA 11.4. Likely faster if it works, but current
   llama.cpp may no longer compile against it, in which case use an older release.

Neither has been tested on a K80 yet. Give the build that works its own `[[backend]]`. Different models can use different backends at the same time; to put one
model on cards from two builds, add the second build as a worker (above).

Models pulled with Ollama are GGUF files too: the large `sha256-...` blobs under its
`models/blobs` folder can be used as a model `path`.

## Limits

- Text models only (anything `llama-server` runs).
- Card memory comes from the config, not from live readings, so memory used by other
  programs is only covered by `reserve_mb`.
- Tested against stand-ins for `llama-server` and `rpc-server` and a real GGUF header;
  not yet run on real GPUs. The order in which llama.cpp lists worker cards is assumed
  (workers first) and can be flipped with `rpc_position`.
