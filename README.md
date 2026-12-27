# deployables

Ready-to-run tools and model setups, mostly for running AI on your own computer. Each folder stands alone: take the one you need and ignore the rest.

## What is here

| Item | What it does | Runs on | Start with |
| --- | --- | --- | --- |
| [Abliterated model downloader](Abliterated%20model%20downloader/README.md) | Finds and downloads abliterated and uncensored AI models from Hugging Face, in a browser window or from the command line | Windows, Linux | `download-ui.bat` or `./download-ui.sh` |
| [QWEN Text](QWEN%20Text%20multi%20deployable%20-%20windows/README.md) | Installs a Qwen chat or coding model that suits your PC, using Ollama | Windows | `Install-Qwen.cmd` |
| [QWEN Image](QWEN%20Image/README.md) | Installs Qwen-Image-2.1, which makes pictures from text and edits existing ones, using ComfyUI | Windows | `Install-QwenImage.cmd` |
| [W-okads voice changer](W-okads%20voice%20changer/README.md) | Installs w-okada's Realtime Voice Changer, which changes your voice live as you speak | Windows, Linux | `install-voice-changer.bat` or `bash install-voice-changer.sh` |
| [gguf-stretch](gguf-stretch/README.md) | Runs AI models too big for one graphics card by spreading them over several cards, system RAM or several machines | Windows, Linux, Android (Termux) | `cargo build --release` |
| [loopValve](#loopvalve) | Rust library that stops an AI agent from getting stuck repeating itself | Any Rust project | Unpack `loopValve.zip` |

## Which one do I want?

- **Chat with an AI on my own PC, with the least effort:** QWEN Text.
- **Make or edit pictures:** QWEN Image.
- **Change my voice in Discord or a game:** W-okads voice changer.
- **Choose from many uncensored models:** Abliterated model downloader. It only downloads. You then need a program to run the models, such as llama.cpp or gguf-stretch.
- **Run big models on old or mixed hardware:** gguf-stretch. It needs a `llama-server` build and model files, which the downloader can fetch.
- **I am writing my own AI agent and it loops:** loopValve.

## A little more on each

### Abliterated model downloader

A built-in catalog of 183 models, with search, a "will it fit on my PC" mark, downloads that pause and resume, and a checksum on every large file. By default it fetches one compact (about 4-bit) version of each model rather than the whole repository. Needs Python 3.9 or newer and nothing else. New to the words? See the [glossary](Abliterated%20model%20downloader/GLOSSARY.md).

### QWEN Text

Checks your PC, marks which of eight Qwen models fit, recommends one, installs Ollama, downloads the model and sends it a test message. You can then chat in a window or a terminal, or call it from your own code.

### QWEN Image

Checks your PC, sets up its own copy of ComfyUI, downloads the model (about 17 to 25 GB) and starts it in your browser. **The model's licence covers research and evaluation. Commercial use needs a separate licence from Alibaba.**

### W-okads voice changer

Picks the right build for your graphics card, installs it and makes a launcher. On Windows it also installs a virtual audio cable, so that Discord and games can use the changed voice as a microphone.

### gguf-stretch

A small server that sits in front of llama.cpp's `llama-server`. It works out where each part of a model should go, loads models when they are first asked for, and offers them all at one OpenAI-style address. It is slower than one modern card that fits everything. It has been tested against stand-ins, **not yet on real graphics cards**. [Which devices can join in](gguf-stretch/docs/nodes.md) covers phones, consoles and small PCs.

### loopValve

Stop LLM agents looping: detect repetition and collapse it before it re-enters the prompt. One Rust file, standard library only, no dependencies.

An agent's past replies become part of its next prompt. If it starts repeating itself, it reads its own repetition back and repeats even more. loopValve breaks that circle with five small pieces:

| Piece | What it does |
| --- | --- |
| `Rounds` | Spots the same line written 12 times in a row, as text streams in |
| `Blocks` | Spots the same paragraph restated with mostly the same words, as text streams in |
| `times` | Counts how often the last passage appears in a finished piece of text |
| `once` | Cuts a repeated ending down to one copy |
| `unlooped` | Runs over past messages before they go back in the prompt. It only changes text with a clear repeated-line loop at the end. |

It is a library for programmers, not a program you run. Unpack `loopValve.zip`, then add it to your `Cargo.toml`:

```toml
[dependencies]
loop_valve = { path = "loopValve" }
```

The full guide, with an example of wiring it into an agent, is the `README.md` inside the zip. Licence: MIT or Apache-2.0, whichever you prefer.

## Good to know

- **Read before you run.** The installers download and install software from other people. The folder pages say what each one adds and how to remove it.
- **Windows launchers** (`.cmd` and `.bat`) must stay in the same folder as the `.ps1` file beside them.
- **Safe to run again.** The three installers skip or reuse what is already in place.
- **Logs hold personal details.** The two QWEN installers write a `.log` file into their own folder, including your Windows user name, PC name and folder paths. Check it before you share or commit it.
