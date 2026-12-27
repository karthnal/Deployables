# W-okads voice changer

Installs [w-okada's Realtime Voice Changer](https://github.com/w-okada/voice-changer), which changes your voice live as you speak, using AI voice models. The voice changer is w-okada's work. This folder holds only installers for it.

Use a real person's voice only with their permission.

## Windows

1. Keep `install-voice-changer.bat` and `install-voice-changer.ps1` in the same folder.
2. Double-click `install-voice-changer.bat` and accept the administrator prompts.
3. Restart the PC if it installed the virtual cable.
4. Start it from the **Voice Changer** shortcut on the desktop, then open `http://localhost:18888` in Chrome or Edge.

It needs 64-bit Windows 10 or 11 and about 12 GB free (a 3.3 GB download, about 8 GB unpacked). It installs:

- the voice changer, in `C:\VoiceChanger`. The download's checksum is verified when Hugging Face supplies one;
- the Microsoft Visual C++ runtime, if missing;
- VB-Audio Virtual Cable, if missing.

**To use it in Discord or a game:** in the voice changer, choose **CABLE Input** as the output device. In Discord or the game, choose **CABLE Output** as the microphone.

| Option | What it does |
| --- | --- |
| `-InstallDir C:\VC` | Installs somewhere else. Keep it short, with no spaces. |
| `-Backend auto`, `cuda` or `dml` | Forces a build: `cuda` for NVIDIA, `dml` for AMD, Intel or no card |
| `-Version 1.5.3.18a` | Installs that version instead of the latest |
| `-SkipVBCable` | Leaves out the virtual cable |
| `-NoShortcut` | Makes no desktop shortcut |
| `-KeepZip` | Keeps the downloaded zip |
| `-AddDefenderExclusion` | Tells Windows Defender to skip the install folder. Faster, but files there are no longer scanned. |
| `-NoPause` | Does not wait for Enter at the end |

## Linux

```bash
bash install-voice-changer.sh
```

When it finishes:

```bash
~/voice-changer/start.sh
```

Then open `https://localhost:18888` in a Chromium-based browser. The certificate is self-signed, so the browser shows a warning that you need to accept.

It works on systems with apt, dnf or pacman, WSL2 included, and needs `sudo`. Allow 5 GB free without a graphics card and 12 GB with NVIDIA. It installs system packages (build tools, audio libraries, ffmpeg), the `uv` Python tool, and the voice changer from source with its own Python 3.10. One step compiles code and can take 10 to 30 minutes. It does not set up a virtual cable.

| Option | What it does |
| --- | --- |
| `--dir PATH` | Installs somewhere else (default `~/voice-changer`) |
| `--port N` | Uses another port (default 18888) |
| `--cpu`, `--cuda`, `--rocm` | Forces processor only, NVIDIA, or AMD (experimental) |
| `--ref REF` | Uses a particular git branch, tag or commit |
| `--http` | Serves plain HTTP instead of HTTPS |
| `--service` | Runs it in the background as a system service, started at boot |
| `--no-pause` | Does not wait for Enter at the end |

## Which graphics cards

| Card | Windows | Linux |
| --- | --- | --- |
| NVIDIA, GTX 900 series up to RTX 40 series | NVIDIA build | NVIDIA build |
| NVIDIA RTX 50 series | DirectML build | Processor only |
| NVIDIA GTX 600 and most 700 series, Tesla K series | DirectML build | Processor only |
| AMD | DirectML build | ROCm if it is installed (experimental), otherwise processor only |
| Intel, or no card | DirectML build | Processor only |

The installer checks the card itself and picks. On the DirectML build or the processor, expect more delay. ONNX voice models, the `rmvpe_onnx` or `crepe_tiny` pitch detector and a larger chunk size all help.

## If something goes wrong

- **The first start is slow:** it downloads extra model files. Give it a few minutes.
- **The install stopped:** run it again. It keeps what it already has.
- **Logs** are in `voice-changer-logs` in your user folder.

## Remove it

- **Windows:** delete `C:\VoiceChanger` and the desktop shortcut. Remove VB-Audio Virtual Cable separately if you no longer want it.
- **Linux:** delete `~/voice-changer`. If you used `--service`, first run `sudo systemctl disable --now voice-changer` and delete `/etc/systemd/system/voice-changer.service`.

Your own voice models are in a `model_dir` folder inside the install. Copy it first if you want to keep them.

## Files

| File | What it is |
| --- | --- |
| `install-voice-changer.bat` | The Windows launcher to double-click |
| `install-voice-changer.ps1` | The Windows installer |
| `install-voice-changer.sh` | The Linux installer |
