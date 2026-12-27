# QWEN Image (Windows)

Sets up Qwen-Image-2.1 on your own PC. The one model makes pictures from a written description and edits pictures you already have. It runs inside [ComfyUI](https://github.com/Comfy-Org/ComfyUI), which you use in your browser.

> **Licence:** the model is under the Qwen Research License, for research and evaluation. Commercial use needs a separate licence from Alibaba. ComfyUI itself is GPL-3.0.

## Use it

1. Keep `Install-QwenImage.cmd` and `Install-QwenImage.ps1` in the same folder.
2. Double-click `Install-QwenImage.cmd`.
3. Choose a version, or press Enter for the recommended one.

| Version | Download | Notes |
| --- | --- | --- |
| Turbo | about 17 GB | 8 steps, fast. Best with under 16 GB of graphics memory. |
| Base | about 17 GB | 25 steps, best quality, about three times slower for each picture |
| Both | about 25 GB | The two share some files |

ComfyUI is a further 2 GB or so to download. Interrupted downloads resume, and running the installer again picks up where it stopped.

When it finishes, open `http://127.0.0.1:8188` and press **W** for the Workflows panel:

- **Make a picture:** open the workflow ending in `_t2i`, type a description, press Run.
- **Edit a picture:** open the one ending in `_image_edit`, load your picture, describe the change, press Run.
- **Remove a background:** a ready-made workflow comes with Base and Both.

Start at 1024x1024. The first picture is slow because the model has to load. Pictures are saved in `ComfyUI\output` inside the install folder.

**Next time**, double-click `Start Qwen Image.cmd` in the install folder (`%USERPROFILE%\QwenImage` unless you chose another).

## What you need

- 64-bit Windows, ideally Windows 10 22H2 or newer.
- About 34 GB free for Turbo or Base, and about 42 GB for Both.
- 32 GB of RAM is comfortable. 16 GB works but is tight.
- A graphics card with at least 6 GB of memory. 12 GB is good, 20 GB or more is comfortable.

| Card | Support |
| --- | --- |
| NVIDIA RTX | Yes |
| Older NVIDIA (GTX 900, 10 and 16 series) | Yes, with a separate build |
| NVIDIA GTX 700 series and older, Tesla K series | No, falls back to the processor |
| AMD Radeon | Recent cards only |
| Intel Arc | Yes |
| Built-in graphics | No, falls back to the processor |

Without a usable card it still works, but expect many minutes for each picture.

## Options

Add these after the launcher's name in a terminal, for example `Install-QwenImage.cmd -CheckOnly`.

| Option | What it does |
| --- | --- |
| `-CheckOnly` | Shows the hardware report and verdict. Installs nothing. |
| `-InstallDir D:\QwenImage` | Installs somewhere else. Keep the path short. |
| `-Variant Turbo`, `Base` or `Both` | Chooses without asking |
| `-PromptEnhancer` | Also downloads two optional helpers that improve your descriptions (about 19 GB more) |
| `-ForceCpu` | Ignores the graphics card |
| `-Yes` | Asks nothing and takes the recommended version |
| `-NoLaunch` | Does not start ComfyUI at the end |
| `-NoPause` | Does not wait for Enter at the end. The launcher already sets this and pauses itself. |

## Remove it

Delete the install folder. Nothing is installed anywhere else. Copy out `ComfyUI\output` first if you want your pictures.

## Files

| File | What it is |
| --- | --- |
| `Install-QwenImage.cmd` | The launcher to double-click |
| `Install-QwenImage.ps1` | The installer |
| `Install-QwenImage.log` | Record of the last run, replaced each time. It holds your Windows user name and PC name. |

The log in this folder is from a complete Turbo install on 30 November 2026, on Windows 11 with an RTX 3060 12 GB. It took about 8 minutes on a fast connection. It ends with ComfyUI running on the graphics card; the installer does not make a test picture.
