# Words you will meet when downloading models

Plain explanations of the terms in this downloader, on Hugging Face, and on sites that list Hugging Face models. Written 21 December 2026. Where a term belongs to one site and could not be checked, it says so.

## What a model is

- **Model.** One file (or a few) holding a trained network. You load it into a program such as llama.cpp, LM Studio, Ollama or Jan, and then chat with it.
- **Parameters, "B".** The size of the model in billions of numbers. 4B is small and quick. 35B is large and better at hard tasks. More parameters need more memory.
- **35B-A3B (Mixture of Experts, MoE).** The model holds 35B parameters in total but only uses about 3B for each word it writes. It needs the memory for all 35B, but it runs almost as fast as a 3B model.
- **Base, Instruct, Chat.** A base model only continues text. An instruct or chat model has been trained to follow requests. You almost always want instruct or chat.
- **Reasoning, "Thinking".** The model writes out its working before the answer. Better at maths and logic, slower to reply.
- **Distill.** A smaller model trained to copy a bigger one. "DeepSeek Distill Qwen 9B" is a 9B Qwen model taught by DeepSeek.
- **Fine-tune.** An existing model trained a bit more for a style or a job. Most names on these sites are fine-tunes of a few base families (Qwen, Gemma, Llama, Mistral, DeepSeek).

## The uncensored family names

- **Abliterated.** The model's habit of refusing has been removed by editing its weights directly, with no retraining. It answers more, but can get a little less sharp.
- **Uncensored.** The general word for any model with refusals taken out. It says nothing about the method.
- **Heretic.** A tool that does abliteration automatically and tries to keep the model's quality. Models made with it carry "Heretic" in the name.
- **Obliterated, OBLITERATUS.** Another abliteration tool and the models made with it.
- These models will do what you ask. That includes writing things that are wrong or harmful, so check what they say.

## File types

- **GGUF.** One file that holds a model ready to run on an ordinary PC, on CPU and GPU. Used by llama.cpp, LM Studio, Ollama and Jan. This downloader fetches GGUF.
- **safetensors.** The original full-size files that models are published in. Used for training and for Python tools. Large: about 2 GB for each billion parameters.
- **ONNX.** A format for running models inside other apps, often on phones or with Windows tools.
- **MLX.** A format for Apple Silicon Macs only.
- **nvfp4.** A 4-bit format for the newest NVIDIA cards (the 50 series and data-centre cards). Not for an ordinary PC setup.
- **STQ, Basalt, Strata.** Newer formats that llama.cpp could not load when this was written. The downloader leaves them out. Not checked further.
- **Split files** (`-00001-of-00003.gguf`). A big model cut into parts. Download all parts into one folder and open the first one.

## Quantization (the Q codes)

A full model stores each number in 16 bits. Quantization squeezes them into fewer bits, so the file is smaller and faster, at some cost in quality.

| Code | Bits, roughly | Use it when |
| --- | --- | --- |
| Q8_0 | 8 | You have memory to spare and want the best quality. |
| Q6_K | 6 | Almost as good as Q8, smaller. |
| Q5_K_M | 5 | A good balance. |
| **Q4_K_M** | 4.5 | **The usual choice.** Small, still good. This downloader's default. |
| IQ4_XS | 4.3 | A little smaller than Q4_K_M, about as good. |
| Q3_K_M, IQ3 | 3 | Only to make a big model fit. Quality drops. |
| Q2_K, IQ2 | 2 | Last resort. Often noticeably worse. |
| MXFP4 | 4 | A newer 4-bit format some models ship in from the start. |

- **K, _S, _M, _L.** Variants of the method. S is small, M is medium, L is large. M is the usual pick.
- **IQ, "i1", "imatrix".** Quantized with an extra pass that measures which numbers matter most. Usually better quality at the same size. mradermacher publishes both a plain repo and an "i1" repo for most models.
- **mradermacher, bartowski, unsloth.** People and groups who convert other people's models to GGUF. A repo named `mradermacher/Something-GGUF` is a GGUF copy of someone else's model `Something`.

## Will it fit my computer

- A model needs its file size in memory, plus 1 to 4 GB more for the conversation (the "context").
- On a PC, memory means your graphics card's memory (VRAM) first. What does not fit there spills into normal RAM, and runs much slower.
- Rough guide: a 4B model at Q4 is about 2.5 GB. 9B is about 6 GB. 35B is about 20 GB. 70B is about 40 GB.
- **"Fits my computer: 64 GB memory",** **"About 4 GB memory",** **"Fit not confirmed yet".** These are Hugging Bay's estimates from the file size. "Not confirmed" probably means it has not measured that file yet. That last one is a reading, not checked.

## Other things you will see

- **Gated.** The author wants you to accept terms on Hugging Face first. Log in, click accept on the model page, then give the downloader a Hugging Face token (Settings, Access Tokens, "Read").
- **Token.** A password-like key for your Hugging Face account. The downloader keeps it in memory only. Never share it.
- **Licence.** What you are allowed to do with the model. **Apache-2.0** and **MIT** let you do nearly anything, business use included. **"No license stated"** means you have no clear permission: fine to try at home, risky for anything you sell.
- **mmproj.** A small extra file that lets a model see pictures. Only needed for vision models. The downloader fetches it with the model.
- **Context length (8K, 128K).** How much text the model can hold in mind at once, counted in tokens (about three quarters of a word each).
- **Downloads count (↓91).** How many times the repo was downloaded. A rough sign of how much it has been tried by others.

## Hugging Bay's own labels

These were seen in a screenshot only. The site could not be opened from this session, so the meanings are readings.

- **Tasks.** "Chat & write" is a normal chat model. "Understand images" is a vision model (needs mmproj). "Search my documents" is a model for RAG: it turns text into numbers so a program can find matching passages in your files. "Code & tools" is a model trained to write code and call tools. "Transcribe speech" turns audio into text (Whisper-type models).
- **Ready only.** Probably shows only models with a file you can download and run now.
- **Medium, Learn by trial.** Probably a size tier and a note that the site has not tested this model. Not checked.
