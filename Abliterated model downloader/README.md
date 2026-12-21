# Abliterated model downloader

Downloads abliterated and uncensored open-weight models from Hugging Face, on Windows or Linux. It needs only Python 3.9 or newer, with no extra packages.

By default it fetches one ~4-bit quantization per GGUF model, plus its vision projector if there is one, instead of the whole repository.

New to this? [GLOSSARY.md](GLOSSARY.md) explains the words you will see: GGUF, Q4_K_M, 35B-A3B, abliterated, gated, mmproj and more.

## The window (recommended)

Run `download-ui.bat` on Windows or `./download-ui.sh` on Linux. A page opens in your browser. Keep the console window open while downloading.

- **Catalog:** search, filter by family or size, tick models or a whole family, and see how much space the selection needs against what is free. Models already in the folder are marked "on disk".
- **Save to:** type a folder, pick a recent one, or use **Browse…**. The chooser lists your drives with free space, shortcuts (Home, Desktop, Documents, Downloads, recent folders), a clickable path and a box to paste one. It can create folders, marks folders that already hold models, and warns where you cannot write. **System folder picker…** opens Windows' own folder window instead. **Open** shows the folder in your file manager.
- **Quantization / Whole repository:** fetch a different GGUF size (for example Q5_K_M) or every file. Both apply to models queued after you change them.
- **Downloads:** progress for each model and each file, speed and time left, with Pause, Resume, Cancel, Retry and "Delete partial files". The overall progress shows in the header and the browser tab.
- **Find new models:** search Hugging Face for new uploads (newest first, or by downloads or likes). **Add…** reads the repository's files, lets you choose which quantization to keep, and puts the model in `custom-models.json`. It then shows in the catalog under "Custom". Search results are not checked by anyone: look at a model's page before you add it.
  - **Hugging Bay:** pick it in the first box to search [huggingbay.xyz](https://huggingbay.xyz) instead. It is an index of Hugging Face models run by one person. It adds a licence for each model and sometimes a file size, and is about a day behind Hugging Face. Its search is loose: "qwen4" also finds Qwen 3 models. **Uncensored label only** uses Hugging Bay's own label, which misses many models, so it is off by default. Only the search goes to Hugging Bay. No token or setting of yours is sent there, and files still download from Hugging Face.
- **Will it fit (Graphics memory / RAM):** the window finds your RAM, and your graphics memory on NVIDIA cards and Apple Silicon. Type a number to override it, for example for an AMD card. Each model is then marked **fits** (runs fast on the graphics card), **partly** (spills into RAM: runs, but slower), **RAM only** or **too big**, and **Only what fits** hides the ones that are too big. The rule is rough: the file plus about 1.5 GB must fit, counting 70% of RAM.
- **Checksums:** every large file is checked against the sha256 that Hugging Face lists for it, including a download resumed after a pause. A file that does not match is deleted and shows an error; press Retry. The Downloads tab marks checked files "✓ checksum matches". The command line checks the same way.
- **Notify when done:** a desktop notification when a model finishes or fails.
- **Hugging Face token:** only for gated models. It is kept in memory until the program closes and never written to disk. You can also set `HF_TOKEN` before starting.

Downloads go one at a time. A paused, cancelled or interrupted download resumes from where it stopped, also after a restart.

The page is served on `127.0.0.1` only. Every request must carry a random key that is part of the address the program prints, so other websites and other computers cannot use it.

## The command line

`download-models.bat` or `./download-models.sh`, with the same options as before:

```
python download_models.py                     interactive menu
python download_models.py --list              show the catalog
python download_models.py --select 1,5-8      download entries 1, 5, 6, 7, 8
python download_models.py --select heretic    download one whole group
python download_models.py --all --dry-run     show what would be downloaded
python download_models.py --select 3 --quant Q5_K_M
```

The command line uses the built-in catalog only, not `custom-models.json`.

## Files

| File | What it is |
| --- | --- |
| `download_models.py` | The catalog and the downloader |
| `download_ui.py`, `download_ui.html` | The browser window |
| `custom-models.json` | Models you added from "Find new models". Created when you add the first one. |
| `ui-settings.json` | The window's folder and options. Not committed. |

Set `HF_ENDPOINT` to use a Hugging Face mirror.
