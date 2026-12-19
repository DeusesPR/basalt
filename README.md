# Basalt — 16 GB Blackwell Windows Edition

> **TL;DR:** Run **Qwen4-35B-A3B** (native `NVFP4`, 256K context, vision, tools) on a single **16 GB RTX 5080 + 32 GB RAM** Windows PC at **420–492 tok/s** (or **486–559 tok/s** with the monitor moved to the motherboard iGPU and `--vram-reserve-mib 1024`) on **Basalt 0.10.0**. It loads on demand, keeps zero experts on SSD in `fast`, runs at Normal Windows priority, and unloads cleanly to **~16.0 GiB free VRAM** (`0 MiB` desktop usage on iGPU).

### Quick Facts
- **Tested on:** RTX 5080 16 GB · Ryzen 9 9900X · 32 GB DDR5-5600 · NVMe SSD · Windows 11
- **Engine:** Basalt **0.9.0** (`msi-5080-desktop-08`) + `qwen-gate.exe` on-demand Windows launcher (`http://127.0.0.1:19090/v1`)
- **Recommended model:** `Qwen4-35B-A3B-Unbound-NVFP4.basalt` (v1.4, 32.02 GiB, `--drafter dflash2`)
- **Speed (`NVFP4`, DFlash 2):** **486.0–559.1 tok/s** Python / **542.8–555.2 tok/s** Rust (`fast`, display on iGPU, `--vram-reserve-mib 1024`, `13.3 GiB` / `62%` experts in VRAM, `0.0 GiB` on SSD) · **419.8–492.3 tok/s** (display on 5080, `--vram-reserve-mib 1536`) · **93–166 tok/s** (`balanced`) · **50–112 tok/s** (`shared`)
- **Long prompt & 250K context:** **25,234-token prefill in 1.3 s (18,942 tok/s)** on `reserve=1024` · **2.86 s** 250K follow-up from the 16 GiB SSD cache (even after a full cold reload) + **1 GiB** in-RAM conversation cache
- **Best setting:** **Medium** reasoning (maps to `high` — **87/100** vs `77/100` on `low`; `Swift-Qwen4-35B-A3B-Heretic` trailed at every level and used **31–94% more tokens**)
- **Desktop & safety:** Normal-priority gate (`qwen-gate.exe`), 4 auto-profiles (2.75–8.5 GiB host RAM), WSL2 `8 GB` cap guidance, OpenCode 2 / T3 Code plugin, **128K (`131,072`)** early-compaction target, destructive-command deny-list, and offline HTML game playtester
- **The catch:** Requires a Blackwell GPU (`sm_120`, RTX 50-series) on Windows and a `.basalt` pack (not GGUF).

**Jump to:** [AI Setup](#option-1-let-your-ai-set-it-up-for-you-recommended) · [Manual Setup](#option-2-5-minute-manual-quick-guide) · [Benchmarks](#basalt-090-benchmarks-rtx-5080-16-gb--ryzen-9-9900x--32-gb-ddr5-5600--nvme-ssd) · [Gate & Full Results](tools/windows_16gb_gate/README.md) · [Under the Hood](#what-changed-under-the-hood-and-ideas-to-push-further)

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
rem From the root of this desktop checkout
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DBASALT_MODELS=qwen4exp
cmake --build build

uv sync --locked --inexact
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
  --ram-reserve-mib 3072 --reasoning-effort high --temperature 0.6 --top-p 0.95 --vision dynamic ^
  --vram-reserve-mib 1536 --resident-budget-gib 8.5 --checkpoint-pool-mib 256 ^
  --conversation-cache-mib 1024 --conversation-cache-disk-mib 16384 --conversation-cache-disk-min-tokens 2048 ^
  --conversation-cache-dir cache\qwen-conv --conversation-cache-disk-queue-mib 2176 ^
  --expert-profile cache\qwen-conv\unbound14-expert.prof --expert-profile-save cache\qwen-conv\unbound14-expert.prof ^
  --exp file_backed_vram=1
```
*(For the smaller 2.25/2.75 bpw 100%-VRAM STQ packs, use `--vram-reserve-mib 1000 --resident-budget-gib 1` — Basalt automatically skips the host RAM copy when all 10,240 experts fit in VRAM.)*
Your OpenAI- & Anthropic-compatible API is now live at `http://127.0.0.1:18080/v1` (web UI at `http://127.0.0.1:18080/`).

#### Mode B — Desktop gate

Follow [the gate instructions](tools/windows_16gb_gate/README.md). Compile `qwen-gate.cs` and `desktop.cs` together. This path starts the Python server directly and leaves the old MSI4 adapter available for legacy configurations.

### 5. Connect to T3 Code or OpenCode

Merge the local provider from [the example](tools/windows_16gb_gate/opencode.example.json) into your OpenCode configuration. Point it to `http://127.0.0.1:19090/v1` for the gate, or the actual port of a direct server. The example defaults to Medium, sets `limit.input: 131072` for earlier compaction inside the 256K window, and includes a destructive-command `permissions` deny-list for safety with uncensored models. On Qwen4, Medium and High both request the same [High reasoning level](docs/configuration/models.md). None, Low and Max are the other distinct options.

---

## Basalt 0.9.0 Benchmarks (RTX 5080 16 GB · Ryzen 9 9900X · 32 GB DDR5-5600 · NVMe SSD)

Measured on **`Qwen4-35B-A3B-Unbound-NVFP4.basalt`** (v1.4, `32.02 GiB`, `262,144` max context, `--kv nvfp4`, `--drafter dflash2`, greedy, `reasoning_effort="none"`, 512 tokens). Full tables — including `--pool-workers` sweeps, `#2822` park/resume parity, memory lifecycle, and verification — are in [tools/windows_16gb_gate/README.md](tools/windows_16gb_gate/README.md).

| Profile / Build | Python tok/s | Rust tok/s | Experts on SSD | Post-load free VRAM |
|---|---:|---:|---:|---:|
| **Basalt 0.9.0 `fast` (display on iGPU, reserve `1024`, `cuda0=13.3 GiB`)** | **486.0–559.1** | **542.8–555.2** | **0.0 GiB** | 1,130 MiB |
| **Basalt 0.9.0 `fast`** (display on iGPU, reserve `1536`, `cuda0=12.8 GiB`) | 436.7 | 483.8 | **0.0 GiB** | 1,642 MiB |
| **Basalt 0.9.0 `fast`** (display on 5080, reserve `1536`, example default) | **419.8** | **492.3** | **0.0 GiB** | 1,667 MiB |
| **Basalt 0.9.0 `fast`** (display on 5080, reserve `2048`) | **424.0** | **478.7** | 0.2 GiB | 2,174 MiB |
| Basalt 0.8.0 `fast` (`--pool-workers 9`, reserve `2048`) | 375.4 | 418.8 | 0.2 GiB | 2,172 MiB |
| Basalt 0.8.0 `balanced` (`4.75 GiB` host, `--pool-workers 8`, reserve `2048`) | 190.9 | 302.4 | 3.4 GiB | 2,157 MiB |

- **Long prompt & 250K context:** At `reserve=1024` (display on iGPU), **25,234** uncached prompt tokens read in **1.3 s (18,942 tok/s)** (`1024×1024` dynamic vision `200 OK`, `1,192 MiB` free VRAM afterward). `balanced` 0.8.0 250K reference (`250,754` tok): warm first read **`21.16 s`**; follow-up after full cold reload reusing 250,780/250,808 tokens from 16 GiB SSD cache: **`2.86 s`**.
- **Why Medium (`high`) reasoning & Unbound 1.4?** On 100 matched tasks (80 coding + 20 real-project repairs, 8,192 cap, `--spec 0 --reproducible`):
  - **Unbound 1.4 by effort:** Off `72/100` (`15,378` tok) · Low `77/100` (`39,626` tok) · **Medium/High `87/100` (`62,626` tok, 5.98 s median)** · Max `87/100` (`81,483` tok).
  - **vs. Swift-Qwen4-35B-A3B-Heretic (NVFP4, rev `d68ef63e`):** Swift trailed at every effort (`69/100` off, `83/100` high, `84/100` xhigh) and used **+30.5% to +94.3% more tokens** (`121,709` vs `62,626` at high, hitting the 8,192 cap 4× vs 0×). Fast tool calls tied `96/96`.
  - **vs. two local rank-8 LoRA adapters (320 coding tasks):** `287/320` vs `290/320` (p=0.648) and `292/320` (p=0.383) at high; both adapters regressed on defect-identification reviews (`5/20` vs `12/20`).

---

## Historical STQ benchmarks (RTX 5080 16 GB @ 360 W · Ryzen 9 9900X · 32 GB DDR5 · NVMe SSD)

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

### Implemented in `msi-5080` (on top of Basalt 0.9.0)
1. **Parallel File-Order Direct-Host Windows Loader (`src/core/loader.cpp`):** Replaces serialized NTFS unbuffered mapped reads with multi-threaded file-order buffered reads, sorting host reads in ascending `(file, offset)` order and bypassing double-staged GPU host copies on unaligned `1,769,488 B` NVFP4 expert blobs (cutting `19.9 GiB` GPU+RAM load time from `19.9 s -> 10.7 s`).
2. **Basalt 0.9.0 + Reserve-Safe Park/Resume (`#2822` & `#3068`):** Combines upstream 0.9.0's L3-aware CCD `--pool-workers auto` (`pool=11` on 9900X) and Zen 5 AVX-512 kernels with full `xcache.restore()` across both bulk file reloads and regrow refills (eliminating post-park CPU prompt fallbacks), plus `effective_reserve_mib()` across KV ceiling/regrow/fit/graph room sizing.
3. **Exclusive Own-First Prompt Buffers & Sync-Free `Loader` Refills (`src/models/qwen4exp/serve/`):** Allocates short/medium prompt buffers directly in free VRAM when room allows, refills large loans via the multi-threaded file-order `Loader`, and avoids full-device `cudaFreeHost` staging syncs on routine `<512`-slot refills.
4. **Normal-Priority Windows Gate & 1 GiB In-RAM Cache (`tools/windows_16gb_gate/`):** Removes `CREATE_BELOW_NORMAL_PRIORITY` in `desktop.cs` and pairs NVML GPU checks with `--conversation-cache-mib 1024 --conversation-cache-disk-mib 16384`.
5. **Lossless Exit Conversation Flush, Learned Expert Profile & Sparse V3 LRU PLE Cache (`src/ngram/ple_reader.cpp`):** Flushes trailing conversation tokens (`stale = 1`, `--conversation-cache-disk-min-tokens 2048`) and learned `--expert-profile-save` rankings on clean unload, and persists the 8-way LRU PLE `RowCache` in exact recency order using sparse `BSLTPLE3` format with FNV-1a checksum + 64 KiB pack-header fingerprint (`~629 KB` on disk).

### Open Ideas for Contributors
- **Unified Elastic VRAM "Soft-Park" (`POST /v1/vram` + Elastic KV):** Lend ~8 GiB of `xcache` back to other GPU apps in `<50 ms` without unloading, once capacity accounting across `128 MiB` head segments and dynamic vision own-VRAM fallback are unified.
- **Community ~2.65–2.75 bpw Uncensored STQ Pack:** Use the remaining ~2.0 GiB of free VRAM headroom at 131k context to cut routed-expert quantization rounding error by ~30% at 100% GPU residency.

---

## License & Credits

MIT License ([LICENSE](LICENSE), [THIRD_PARTY_LICENSES](THIRD_PARTY_LICENSES)). Built on top of Jesús Gulfo's [Basalt](https://github.com/jesdga95/basalt) inference engine; additional engine Reference docs remain in [`docs/`](docs/) and release notes in [docs/changelog/0.10.0.md](docs/changelog/0.10.0.md).
