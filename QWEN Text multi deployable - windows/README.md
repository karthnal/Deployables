# QWEN Text (Windows)

Sets up a Qwen text model on your own PC, for chat or coding. It checks your hardware, recommends a model that fits, installs [Ollama](https://ollama.com) (the program that runs the model) and tests that it works.

## Use it

1. Keep `Install-Qwen.cmd` and `Install-Qwen.ps1` in the same folder.
2. Double-click `Install-Qwen.cmd`.
3. Press Enter to take the recommended model (marked `*`), or type other numbers from the list.

When it finishes:

- **Chat in a window:** open "Ollama" from the Start menu.
- **Chat in a terminal:** `ollama run qwen3.5:9b`, using the model you chose.
- **Use it from your own code:** `http://127.0.0.1:11434`, or `http://127.0.0.1:11434/v1` for OpenAI-style programs.

## What you need

- 64-bit Windows, ideally Windows 10 22H2 or newer.
- About 6 GB free on the system drive for Ollama, plus the size of the model.
- A graphics card helps but is not required. NVIDIA cards need driver 551.61 or newer. Without a usable card the model runs on the processor, more slowly.

Administrator rights are not needed.

## The models

| Model | Download | Good for |
| --- | --- | --- |
| `qwen3.5:0.8b` | 1.2 GB | Tiny, runs on anything |
| `qwen3.5:2b` | 2.7 GB | Small and quick |
| `qwen3.5:4b` | 3.4 GB | No graphics card, or a 6 GB one |
| `qwen3.5:9b` | 6.6 GB | 10 to 16 GB cards |
| `qwen3.6:35b-a3b` | 23 GB | Large but fast for its size, copes with being split between card and RAM |
| `qwen3.8:27b` | 18 GB | The highest ranked here, wants a 24 GB card |
| `qwen2.5-coder:7b` | 4.7 GB | Coding, small, older generation |
| `qwen3.6:27b-coding` | 18 GB | Coding, wants a 24 GB card |

The list was checked against Ollama's library on 30 November 2026. You can also type any other Ollama model name.

The **Fit** column on screen means: `GPU` fits on the graphics card (fastest), `GPU+CPU` is split (slower), `CPU` uses the processor and RAM only, `too big` will not run well or at all.

## Options

Add these after the launcher's name in a terminal, for example `Install-Qwen.cmd -CheckOnly`.

| Option | What it does |
| --- | --- |
| `-CheckOnly` | Shows the hardware report and model list. Installs nothing. |
| `-Model qwen3.5:9b,qwen2.5-coder:7b` | Installs these models without asking |
| `-ModelsDir D:\AI\models` | Stores models on another drive |
| `-Yes` | Asks nothing and takes the recommended model |
| `-SkipTest` | Skips the test message |
| `-Chat` | Opens a chat when finished |
| `-NoPause` | Does not wait for Enter at the end. The launcher already sets this and pauses itself. |

## Remove it

- One model: `ollama rm <model name>`
- Everything: uninstall Ollama in Settings > Apps, then delete `%USERPROFILE%\.ollama` and your `-ModelsDir` folder if you set one. That option also sets a user environment variable, `OLLAMA_MODELS`, which you can delete.

## Files

| File | What it is |
| --- | --- |
| `Install-Qwen.cmd` | The launcher to double-click |
| `Install-Qwen.ps1` | The installer |
| `Install-Qwen.log` | Record of the last run, replaced each time. It holds your Windows user name and PC name. |

The log in this folder is from a complete run on 30 November 2026: Windows 11, RTX 3060 12 GB, `qwen3.5:9b` at 54.3 tokens a second, fully on the graphics card.
