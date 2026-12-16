# What junk can be a node

`gguf-stretch` runs on anything that can run a Linux userland, reach the network, and
spare some RAM. This is a field guide to the kinds of hardware people have lying around,
honestly sorted into *usable node*, *standalone only*, and *not worth it* — with the
reason, so you can re-check as the various scenes move.

A quick orientation on the recurring wall: a device is a usable node when you can run your
own native code on it. Some let you do that out of the box or with a vendor-sanctioned
switch (great). Others lock it behind a signed secure-boot chain, and getting past that is
a per-device exploit lottery (consoles) or, on the most locked devices, not practical at
all. Where a device needs a secure-boot bypass to become a node, this project does not help
build one — it points you at the scene's published work if any exists, and otherwise says so.

## Summary

| Device | Usable node? | How |
| --- | --- | --- |
| Android phone/tablet | **Yes, easily** | Termux (no root), runs `gguf-stretch` as a peer |
| PS4 (firmware ≤ ~13.52) | **Yes** | Published jailbreak → Linux → peer (see main README) |
| PS4 (newer firmware) | Not yet | Park offline, re-check; or parts |
| x86 mini-PC / thin client / old laptop | **Yes, best of all** | Just install Linux; no tricks |
| Raspberry Pi / SBC | **Yes** | Linux already; small models only |
| iPhone / iPad | **No** (standalone only) | Run models as an app; can't join the Linux swarm |
| Xbox One / S / X | **No** | No practical path; use as console or parts |

## Android phones and tablets — the easy win

Android is the happiest case in the whole pile: **no root, no bootloader unlock, no
secure-boot fight.** Google leaves a legitimate door open.

**Termux** is a terminal app that gives you a full Linux userland on stock Android. Install
it (from F-Droid or the Play Store), then:

```bash
pkg update && pkg upgrade
pkg install git rust clang cmake
# build llama.cpp (its llama-server is the backend gguf-stretch drives)
# then build gguf-stretch:
cargo build --release
```

Point the phone's `stretch.toml` at the `llama-server` you built, set a small model, and
list it as a `[[peer]]` on your coordinator. It joins the swarm like any other node. The
busy-aware spreading already treats it as a first-class peer.

Why phones are actually *good* nodes:

- **Capable CPUs.** A modern-ish ARM64 phone core is often faster per-core than a PS4's,
  with NEON / i8mm SIMD that llama.cpp uses. 6–12 GB RAM on anything recent.
- **Built-in UPS.** The battery means a power blip doesn't drop the node.
- **Built-in telemetry.** Battery %, charge state and temperature are exactly what a
  control plane wants, already exposed by the OS.
- **Low power.** 5–10 W, versus 70–150 W for a console.

Limits and cautions:

- **CPU inference is the reliable path.** llama.cpp's OpenCL/Vulkan on phone GPUs is
  hit-or-miss, and the NPUs (Hexagon and friends) are not usable by llama.cpp. Plan on the
  CPU. That's fine — slow but useful is the whole point.
- **Heat and battery safety.** Phones were not built to run 100% CPU for hours. They
  throttle, and a tired lithium battery run hot 24/7 can swell or, rarely, catch fire. For
  always-on nodes: cap threads, keep them cool and spaced out, and where possible **run on
  USB power with the battery removed.** Watch for any swelling.
- **Optional full Linux.** Phones with an unlockable bootloader can run **postmarketOS** or
  **Ubuntu Touch** (the "Linux built for phones" projects). You don't need this — Termux is
  enough — but it's there if you want a cleaner server OS.

## iPhones and iPads — standalone only, not swarm nodes

Straight answer: **on stock iOS you cannot run a swarm node.** iOS sandboxes apps; there is
no Termux equivalent that runs real native compute at useful speed (iSH / a-Shell emulate
x86 in a sandbox — far too slow for inference).

Running Linux on an iPhone *is* a thing, but it goes through **checkm8**, a bootrom exploit,
and that is a secure-boot bypass — the category this project won't help build, the same line
as the PS4 boot ROM. Even where it boots, iPhone-Linux has almost no driver support (often
no GPU or WiFi), so the result is barely functional as a machine anyway. Not worth it.

What iPhones *can* do cleanly, no jailbreak:

- **Run small models as a native app.** Apple's Core ML / MLX frameworks run small models
  well on the A-series NPU. Several App Store apps do this. This is sanctioned and works.
- **Possibly serve the LAN.** If one of those apps exposes an OpenAI-style HTTP endpoint on
  your network, an iPhone could act as an API endpoint your tools call directly — though not
  as a `gguf-stretch` peer, since it won't speak the peer protocol (`/admin/plan`, etc.)
  without a shim. Which apps offer a LAN server changes often; check current apps.
- **Other reuse:** LAN dashboards, a wall display for cluster status, cameras.

If you want to look into the Linux-on-iPhone scene yourself, the search terms are
"checkm8", "checkra1n", and "Linux on iPhone" — but expect old, specific models and heavy
limitations. It's documented here so you know where the wall is, not as a route this
project pursues.

## Consoles

### PlayStation 4 — yes, on the right firmware

Covered in the main README. Short version: a console on jailbreakable firmware
(publicly up to roughly 13.52, some reports 14.02) → published exploit → Linux → peer.
Firmware too new = park it offline and re-check later; the ceiling only ever rises.

### Xbox One / One S / One X — no practical path

The honest finding (verified 2026): **there is no practical way to make an Xbox One-family
console a compute node.** Three dead ends:

- **Developer Mode** is the only sanctioned route to run your own code, and it's a tight
  sandbox: UWP apps only, roughly **1 GB RAM and a share of 2–4 CPU cores**, foreground-only,
  **no Linux**, no general VM host. Not enough to run a useful inference node.
- **Linux on Xbox One** exists only as **Debian inside QEMU emulation** within that sandbox —
  the projects' own notes say it's "much slower than a real PC." Useless for inference.
- **Bliss** (presented at RE//verse 2026) is a real *hardware* exploit, but it applies **only
  to the original first-revision Xbox One**, is not a consumer-ready package, and is a
  voltage-glitch secure-boot bypass — the category this project won't help build.

It stings, because the hardware is good — the **One X** is an 8-core AMD part with a strong
Polaris-class GPU and **12 GB GDDR5**, genuinely more capable than a PS4. But it's locked
tighter than the PS4 and, unlike the PS4, the scene has not opened it for native code. So:
use them as consoles, or harvest them. The One S and One X use a standard internal **2.5"
SATA drive** that pulls out for a cheap-PC build, plus the usual PSU/fans/heatsink.

(Note: the Xbox *360* is a different story — it has hypervisor exploits that boot Linux —
but that's not the One family.)

## The honest shape of the pile

- **Best nodes:** old x86 mini-PCs / laptops, then Android phones (efficient, battery-backed),
  then jailbroken PS4s and Raspberry Pis.
- **Standalone only:** iPhones (as model-running apps).
- **Parts or console use:** newer-firmware PS4s (pending), all Xbox One family.

A diverse swarm is a feature, not a bug: different hardware fails in different ways, so the
cluster degrades gracefully instead of all at once. Jank is resilience.
