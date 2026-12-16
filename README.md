# Basalt — 16 GB Blackwell Windows Edition

Run **Qwen4-35B-A3B** (35B Mixture-of-Experts, 3B active, standard or uncensored/abliterated) **100% on a single 16 GB NVIDIA Blackwell GPU (RTX 5080 / RTX 5070 Ti)** on Windows 11 at **340–660 tokens/s** up to **262,144 tokens of context**, while holding only **2.7 GiB of system RAM (`0 MiB` locked)**.

Includes an optional **On-Demand 0-VRAM GPU Gate** so the model uses **0 MB of graphics memory while idle**, steps aside automatically for games, ComfyUI, or audio/TTS tools, saves your live conversation to NVMe SSD before unloading, and **restores 40,000+ token coding chats in 0.36 seconds** when you come back.

---

## Option 1: Let Your AI Set It Up For You (Recommended)

Copy and paste this prompt into **T3 Code, Claude Code, Codex, OpenCode, Cursor, or Gemini**:

```text
Clone https://github.com/DeusesPR/basalt (branch msi-5080), read AI-SETUP.md, and inspect my GPU, RAM, and installed Windows build tools.
Before installing anything, show me what is already present vs. missing and ask me:
1) Which Qwen4-35B-A3B .basalt model file I want (or use one I already have), and
2) Whether I want the simple direct server or the On-Demand 0-VRAM GPU-Sharing Gate.
Then build and configure everything, enable FFmpeg video if requested, wire it into OpenCode/my client, verify it with a quick test, and leave it clean and ready.
```

The agent playbook in **[AI-SETUP.md](AI-SETUP.md)** walks any coding AI through hardware sizing, building, GPU sharing, SSD conversation persistence, and verification step by step.

---

## Option 2: 5-Minute Manual Quick Guide

### 1. Requirements
- **OS & Hardware:** Windows 11 x64 (or Windows 10 1903+), an NVIDIA Blackwell GPU (`sm_120`, e.g. **RTX 5080 16 GB** or **RTX 5070 Ti 16 GB**) with driver **R580+**, **32 GB RAM** recommended, and an **NVMe SSD**.
- **Build Tools:** Visual Studio 2022 C++ x64 tools (`cl.exe`), **CUDA 13.x Toolkit**, **CMake 3.24+**, **Ninja**, and **Python 3.12**.

### 2. Clone & Build (`qwen4exp` Fast Target)
Open an **x64 Native Tools Command Prompt for VS 2022**:

```bat
git clone -b msi-5080 https://github.com/DeusesPR/basalt.git
cd basalt

cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DBASALT_MODELS=qwen4exp
cmake --build build

python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
```

- Make sure `cudart64_13.dll`, `cublas64_13.dll`, and `cublasLt64_13.dll` from your CUDA 13 `bin` folder are either on `PATH` or copied next to `bin\basalt.exe`.
- **Optional — Enable MP4 Video Input (GPU NVDEC):** Download the latest `win64-gpl-shared` zip from [BtbN FFmpeg-Builds](https://github.com/BtbN/FFmpeg-Builds/releases) and copy its `bin\*.dll` files (`avformat-62.dll`, `avcodec-62.dll`, `avutil-60.dll`, `swscale-9.dll`, etc.) into `bin\` beside `basalt.exe`.

### 3. Download a 16 GB-Ready Qwen4-35B-A3B Model Pack

Pick **one** `.basalt` pack depending on whether you want **maximum coding & agent tool-call intelligence** (full 4.5-bit Blackwell `NVFP4`, recommended for 16 GB VRAM + 32 GB RAM) or **minimum RAM footprint** (100% VRAM-only STQ packs):

- **Recommended — Uncensored Coding & Agent Flagship (`Qwen4 Unbound 1.4`, 4.5-bit `NVFP4`, `32.02 GiB`):**
  Download `Qwen4-35B-A3B-Unbound-NVFP4.basalt` (`--revision v1.4`) from [`nokeepai/Qwen4-35B-A3B-Unbound-Basalt`](https://huggingface.co/nokeepai/Qwen4-35B-A3B-Unbound-Basalt). Uncensored and preference-trained for exact tool calls, coding, and concise thinking. Holds ~5,890 hottest experts (`9.7 GiB`) in VRAM + ~4,350 colder experts (`7.2 GiB`) and ~700 lendable prompt slots (`--resident-budget-gib 8.75`) in DDR5 RAM with live GPU adaptive swaps, 0-ms async loan returns, and `--drafter dflash2` (**235–397 tok/s** on coding & agent tool calls, falling back automatically to `0 MiB` locked RAM via `--mmap-experts` during heavy builds).
- **Lightweight 100%-VRAM Uncensored STQ (2.25 bpw, `8.58 GiB` experts — `2.7 GiB` RAM, 100% GPU resident):**
  Download from [`svpak/Qwen4-35B-A3B-Abliterated-STQ-2.25bpw-8GB-Basalt`](https://huggingface.co/svpak/Qwen4-35B-A3B-Abliterated-STQ-2.25bpw-8GB-Basalt).
- **Standard Calibrated STQ (2.75 bpw, `10.46 GiB` experts — 100% GPU resident up to ~131k context):**
  Download `Qwen4-35B-A3B-STQ-2.750bpw-12GB.basalt` from [`florian862-art/Qwen4-35B-A3B-STQ-Basalt`](https://huggingface.co/florian862-art/Qwen4-35B-A3B-STQ-Basalt).

### 4. Run the Server

#### Mode A — Direct Server (simplest, tuned for `Qwen4-35B-A3B-Unbound-NVFP4.basalt`)
```bat
mkdir cache\qwen-conv

.venv\Scripts\python.exe -m serve.server ^
  --engine-bin bin\basalt.exe ^
  --model C:\path\to\Qwen4-35B-A3B-Unbound-NVFP4.basalt ^
  --host 127.0.0.1 --port 18080 --alias qwen4 ^
  --max-running 1 --max-context 262144 --kv nvfp4 --ple-io direct --drafter dflash2 ^
  --ram-reserve-mib 1536 --reasoning-effort low --temperature 0.2 --top-p 0.85 --vision dynamic ^
  --vram-reserve-mib 1200 --resident-budget-gib 8.75 --checkpoint-pool-mib 384 ^
  --conversation-cache-mib 0 --conversation-cache-disk-mib 16384 --conversation-cache-disk-min-tokens 2048 ^
  --conversation-cache-dir cache\qwen-conv --conversation-cache-disk-queue-mib 3072 ^
  --expert-profile cache\qwen-conv\unbound14-expert.prof --expert-profile-save cache\qwen-conv\unbound14-expert.prof
```
*(For the smaller 2.25/2.75 bpw 100%-VRAM STQ packs, use `--vram-reserve-mib 1000 --resident-budget-gib 1` — Basalt automatically skips the host RAM copy when all 10,240 experts fit in VRAM.)*
Your OpenAI- & Anthropic-compatible API is now live at `http://127.0.0.1:18080/v1` (web UI at `http://127.0.0.1:18080/`).

#### Mode B — On-Demand 0-VRAM GPU-Sharing Gate (best for daily desktop / gaming / audio / ComfyUI PCs)
Keeps **0 MB of VRAM** in use until a request arrives, automatically yields the GPU when another app needs it, and flushes your active chat to SSD before unloading so long sessions resume in `<0.4 s`:
- Follow **[tools/windows_16gb_gate/README.md](tools/windows_16gb_gate/README.md)** (both `qwen-gate.cs` and `basalt-engine-msi4.cs` compile out-of-the-box with Windows's built-in `csc.exe` using direct `nvml.dll` calls — zero extra runtime installs needed).

### 5. Connect to T3 Code / OpenCode
Copy **[tools/windows_16gb_gate/opencode.example.json](tools/windows_16gb_gate/opencode.example.json)** into `%USERPROFILE%\.config\opencode\opencode.json` (adjust `baseURL` to `:18080/v1` for Mode A or `:19090/v1` for Mode B).
- Gives you **one clean `Qwen4 35B Uncensored (local)`** entry with T3 Code / OpenCode's native **Reasoning** dropdown (`Default`, `None`, `Low`, `High`, `Max`), tool calls, images, and MP4 video input.

---

## Measured Benchmarks (RTX 5080 16 GB @ 360 W · Ryzen 9 9900X · 32 GB DDR5 · NVMe SSD)

Tested on `Qwen4-35B-A3B` STQ 2.25 bpw (`23.75 GiB` pack, `262,144` max context, `--kv nvfp4`, greedy parity verified across all prompt, tool, vision, and video checks):

| Metric | `llama.cpp` (`UD-IQ2_XS`) | Stock Basalt v0.7.3 (8 GB cap) | This Edition (`msi-5080`) |
|---|---:|---:|---:|
| **Python / Rust coding speed** | 123 tok/s | 223 tok/s | **340–490 tok/s** |
| **Reasoning & tool-call speed** | ~120 tok/s | ~260–380 tok/s | **454–660 tok/s** |
| **26,000-token code file read (TTFT)** | ~35 s | ~7.8 s | **4.7 s** |
| **System RAM held (`basalt.exe` working set)** | 17.1 GiB | 12.8 GiB (~8.8 GiB locked) | **2.7 GiB** (`2.4 GiB` private, **`0 MiB` locked**) |
| **Under 10 GiB extra RAM pressure** | Severe paging slowdown | Stops requests (`RAM low` guard) | **Keeps answering at 226–319 tok/s** |
| **Cold start to ready** | 94.0 s | 27–40 s | **11.3–13.0 s** |
| **Resume 40,616-token chat after full GPU unload** | ~50.3 s (lost chat) | ~11.3 s (lost chat) | **0.36 s** (**24× faster**, lossless SSD restore) |
| **First picture read (`vision` / 2048×2048)** | — | ~10.1 s | **1.45 s / 1.85 s** (0 MB VRAM held at rest) |
| **MP4 Video analysis (FFmpeg 8.1 NVDEC)** | No | Off without DLLs | **On (~2.0 s)** |

---

## What Changed Under the Hood (and Ideas to Push Further)

### Implemented in `msi-5080`
1. **Parallel File-Order Direct-Host Windows Loader (`src/core/loader.cpp`):** Replaces serialized NTFS unbuffered mapped reads with multi-threaded file-order buffered reads, sorting host reads in ascending `(file, offset)` order and bypassing double-staged GPU host copies on unaligned `1,769,488 B` NVFP4 expert blobs (cutting `19.9 GiB` GPU+RAM load time from `19.9 s -> 10.7 s`).
2. **Zero Pinned Host Complement at 100% GPU Residency & 0-ms Async Loan Return (`src/models/qwen4exp/load/`, `serve/`):** Moves the `515 MiB` Q8_0 token embedding to VRAM, streams the `864 MiB` vision tower per image instead of pinning it in RAM, trims the checkpoint ring (`--checkpoint-pool-mib 384`), skips the `1.00 GiB` CUDA-pinned host backup whenever all `10,240` experts fit in VRAM, and backs ~700 lendable prompt slots in DDR5 RAM under `--resident-budget-gib 8.75` for non-blocking `async loan return`.
3. **Exclusive Own-First Prompt Buffers & Sync-Free `Loader` Refills (`src/models/qwen4exp/serve/`):** Allocates short/medium prompt buffers directly in free VRAM when room allows, refills large loans via the multi-threaded file-order `Loader` (`10.1 s -> 1.45 s` image latency), and avoids full-device `cudaFreeHost` staging syncs on routine `<512`-slot refills.
4. **Fast Start-Up, Native `nvml.dll` Gate & Warm Lazy Router:** Disk-caches `--list-flags` and `--gpu-plan` in `~/.cache/basalt/`, defers startup dummy 2048×2048 vision encode (`stage_meta`), drops duplicate home-session `1..8` solo CUDA graphs (`+48 MiB` VRAM), replaces `nvidia-smi` gate sleeps with `<0.2 ms` `nvml.dll` queries + race-free `"stopping"` mutex synchronization (`qwen-gate.cs`), and fixes `Service.run()` think-close token parsing (`serve/service.py`).
5. **Lossless Exit Conversation Flush, Learned Expert Profile & Sparse V2 PLE Cache (`src/ngram/ple_reader.cpp`):** Flushes trailing conversation tokens (`stale = 1`, `--conversation-cache-disk-min-tokens 2048`) and learned `--expert-profile-save` rankings on clean unload, and persists the 2-bit Clock PLE `RowCache` in sparse `BSLTPLE2` format with FNV-1a checksum + 64 KiB pack-header fingerprint (`80.9 MB / 520 ms -> ~3 MB / 10 ms` per unload).

### Open Ideas for Contributors
- **Unified Elastic VRAM "Soft-Park" (`POST /v1/vram` + Elastic KV):** Lend ~8 GiB of `xcache` back to other GPU apps in `<50 ms` without unloading, once capacity accounting across `128 MiB` head segments and dynamic vision own-VRAM fallback are unified.
- **Community ~2.65–2.75 bpw Uncensored STQ Pack:** Use the remaining ~2.0 GiB of free VRAM headroom at 131k context to cut routed-expert quantization rounding error by ~30% at 100% GPU residency.

---

## License & Credits

MIT License ([LICENSE](LICENSE), [THIRD_PARTY_LICENSES](THIRD_PARTY_LICENSES)). Built on top of Jesús Gulfo's [Basalt](https://github.com/jesdga95/basalt) inference engine; additional engine Reference docs remain in [`docs/`](docs/).
