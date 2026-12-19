# Basalt — 16 GB Blackwell Windows Edition

> **TL;DR:** Run **Qwen4-35B-A3B** (native `NVFP4`, **`PLE-Q8_0`**, **160K `INT8` KV**, vision, tools) on a single **16 GB RTX 5080 + 32 GB RAM** Windows PC at **522–664 tok/s Python / 546–625 tok/s Rust** (median **647.0 / 622.3 tok/s** with the monitor on the motherboard iGPU and `--vram-reserve-mib 1024`) on **Basalt 0.10.0** + direct NVFP4 `verify_attn`, scoring **`92/100` (`92/95` non-artifact)** with the zero-oracle `qwen_pro_solver.py` harness. It loads on demand in ~15 s, keeps zero experts on SSD in `fast`, runs at Normal Windows priority, and unloads cleanly to **~16.0 GiB free VRAM** (`0 MiB` desktop usage on iGPU).

### Quick Facts
- **Tested on:** RTX 5080 16 GB · Ryzen 9 9900X · 32 GB DDR5-5600 · NVMe SSD · Windows 11
- **Engine:** Basalt **0.10.0** + direct NVFP4 `verify_attn` (`msi-5080-desktop-08`) + `qwen-gate.exe` on-demand Windows launcher (`http://127.0.0.1:19090/v1`)
- **Recommended model:** `Qwen4-35B-A3B-Unbound-NVFP4-PLE-Q8_0.basalt` (v1.4, `41.55 GiB`, `--ple-row-cache 2097152`, `--drafter dflash2`; lighter `32.02 GiB` `IQ4_NL` pack also works)
- **Speed (`PLE-Q8_0`, `int8@163840`, DFlash 2, idle host):** **647.0 tok/s** median / **663.5 tok/s** peak Python · **622.3 tok/s** median / **624.5 tok/s** peak Rust (`fast`, `--resident-budget-gib 7.5`, display on iGPU, `--vram-reserve-mib 1024`, `10.5 GiB` / `62%` experts in VRAM, `0.0 GiB` on SSD, **`9.48 GiB` free RAM** post-load) · `nvfp4@262144` also hits **583.1 / 601.6 tok/s** median (peak **637.3 tok/s** on `IQ4_NL`)
- **Long prompt & cache:** **28.6K / 32.8K prefill at 15.8K–17.8K tok/s** (`1.7–2.1 s`) · `32 GiB` SSD conversation cache (`1 GiB` queue cap) + `1 GiB` in-RAM cache · `2.86 s` 250K cold-restore reference
- **Coding & agent quality (`high`, split-temp `0.6/0.2`):** **`87/100`** single-pass (`64,581` tok, `87.3%` draft acc) · **`92/100` (`92/95` non-artifact)** zero-oracle `qwen_pro_solver.py` · **`54/60`** vs `51/60` on held-out tasks · **`96/96` single-call (`95/96` exact)** tool calls · **`0/6` truncated** on historical 8,192-tok `<think>` loops
- **Desktop & safety:** Normal-priority gate (`qwen-gate.exe`), 4 auto-profiles (`2.75–7.5 GiB` host RAM), `--reasoning-budget-tokens 12288 --answer-room auto --thinking-loop-tokens 192 --thinking-max-codeblocks 8`, WSL2 `8 GB` cap guidance, prefix-safe OpenCode 2 / T3 Code plugin, **128K (`131,072`)** early-compaction target inside `163,840`, destructive-command deny-list, and offline HTML game playtester
- **The catch:** Requires a Blackwell GPU (`sm_120`, RTX 50-series) on Windows and a `.basalt` pack (not GGUF).

**Jump to:** [AI Setup](#option-1-let-your-ai-set-it-up-for-you-recommended) · [Manual Setup](#option-2-5-minute-manual-quick-guide) · [Benchmarks](#basalt-0100-benchmarks-rtx-5080-16-gb--ryzen-9-9900x--32-gb-ddr5-5600--nvme-ssd) · [Gate & Full Results](tools/windows_16gb_gate/README.md) · [Under the Hood](#what-changed-under-the-hood-and-ideas-to-push-further)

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

- **Recommended — Uncensored Coding & Agent Flagship (`Qwen4 Unbound 1.4`, `NVFP4` + `PLE-Q8_0`, `41.55 GiB`):**
  Download `Qwen4-35B-A3B-Unbound-NVFP4-PLE-Q8_0.basalt` (`--revision v1.4`, SHA-256 `c0021c45376a18fb489c5338aa91b1812fb34bcee4944a1811723d6fe47f5b75`) from [`nokeepai/Qwen4-35B-A3B-Unbound-Basalt`](https://huggingface.co/nokeepai/Qwen4-35B-A3B-Unbound-Basalt). Adds higher-precision `Q8_0` per-layer embeddings (`--ple-row-cache 2097152`, `~373 MiB`, zero VRAM cost) alongside `NVFP4` experts (`10.5 GiB` / `62%` in VRAM + `6.4 GiB` in DDR5 RAM at `--resident-budget-gib 7.5`), `--kv int8 --max-context 163840`, and `--drafter dflash2` (**647.0 / 622.3 tok/s** median idle). If disk space is tighter, use the lighter **`32.02 GiB` `IQ4_NL` pack** (`Qwen4-35B-A3B-Unbound-NVFP4.basalt`, same repo).
- **Lightweight 100%-VRAM Uncensored STQ (2.25 bpw, `8.58 GiB` experts — `2.7 GiB` RAM, 100% GPU resident):**
  Download from [`svpak/Qwen4-35B-A3B-Abliterated-STQ-2.25bpw-8GB-Basalt`](https://huggingface.co/svpak/Qwen4-35B-A3B-Abliterated-STQ-2.25bpw-8GB-Basalt).
- **Standard Calibrated STQ (2.75 bpw, `10.46 GiB` experts — 100% GPU resident up to ~131k context):**
  Download `Qwen4-35B-A3B-STQ-2.750bpw-12GB.basalt` from [`florian862-art/Qwen4-35B-A3B-STQ-Basalt`](https://huggingface.co/florian862-art/Qwen4-35B-A3B-STQ-Basalt).

### 4. Run the Server

#### Mode A — Direct Server (simplest, tuned for `Qwen4-35B-A3B-Unbound-NVFP4-PLE-Q8_0.basalt`)
```bat
mkdir cache\qwen-conv

.venv\Scripts\python.exe -m serve.server ^
  --engine-bin bin\basalt.exe ^
  --model C:\path\to\Qwen4-35B-A3B-Unbound-NVFP4-PLE-Q8_0.basalt ^
  --host 127.0.0.1 --port 18080 --alias qwen4 ^
  --max-running 1 --max-context 163840 --kv int8 --ple-io direct --ple-row-cache 2097152 --drafter dflash2 ^
  --ram-reserve-mib 3072 --reasoning-effort high --reasoning-budget-tokens 12288 --answer-room auto ^
  --thinking-loop-tokens 192 --thinking-max-codeblocks 8 ^
  --thinking-temperature 0.6 --temperature 0.2 --top-p 0.95 --vision dynamic ^
  --vram-reserve-mib 1536 --resident-budget-gib 7.5 --checkpoint-pool-mib 256 ^
  --conversation-cache-mib 1024 --conversation-cache-disk-mib 32768 --conversation-cache-disk-min-tokens 2048 ^
  --conversation-cache-dir cache\qwen-conv --conversation-cache-disk-queue-mib 1024 ^
  --expert-profile cache\qwen-conv\unbound14-v10-expert.prof --expert-profile-save cache\qwen-conv\unbound14-v10-expert.prof ^
  --exp file_backed_vram=1
```
*(With your monitor on the motherboard iGPU instead of the 5080, lower `--vram-reserve-mib 1536` to `1024`. For the smaller `32.02 GiB` `IQ4_NL` pack omit `--ple-row-cache 2097152`, and for 100%-VRAM 2.25/2.75 bpw STQ packs use `--vram-reserve-mib 1000 --resident-budget-gib 1`.)*
Your OpenAI- & Anthropic-compatible API is now live at `http://127.0.0.1:18080/v1` (web UI at `http://127.0.0.1:18080/`).

#### Mode B — Desktop gate

Follow [the gate instructions](tools/windows_16gb_gate/README.md). Compile `qwen-gate.cs` and `desktop.cs` together. This path starts the Python server directly and leaves the old MSI4 adapter available for legacy configurations.

### 5. Connect to T3 Code or OpenCode

Merge the local provider from [the example](tools/windows_16gb_gate/opencode.example.json) into your OpenCode configuration. Point it to `http://127.0.0.1:19090/v1` for the gate, or the actual port of a direct server. The example defaults to Medium, sets `limit.input: 131072` for earlier compaction inside the 256K window, and includes a destructive-command `permissions` deny-list for safety with uncensored models. On Qwen4, Medium and High both request the same [High reasoning level](docs/configuration/models.md). None, Low and Max are the other distinct options.

---

## Basalt 0.10.0 Benchmarks (RTX 5080 16 GB · Ryzen 9 9900X · 32 GB DDR5-5600 · NVMe SSD)

Measured on **`Qwen4-35B-A3B-Unbound-NVFP4-PLE-Q8_0.basalt`** (`41.55 GiB`, `--ple-row-cache 2097152`, `--drafter dflash2`, `--vram-reserve-mib 1024` with display on Radeon iGPU) and compared against `0.9.0` / `0.8.0` baselines. Full tables — including `--gpu-plan` matrix, `#2822` park/resume parity, `qwen_pro_solver.py`, and memory lifecycle — are in [tools/windows_16gb_gate/README.md](tools/windows_16gb_gate/README.md).

| Profile / Build | Python tok/s | Rust tok/s | Experts on SSD | Post-load free VRAM |
|---|---:|---:|---:|---:|
| **Basalt 0.10.0 `fast` (`PLE-Q8_0`, `int8@163840`, budget `7.5`, idle)** | **647.0** (peak **663.5**) | **622.3** (peak **624.5**) | **0.0 GiB** | 1,128 MiB |
| **Basalt 0.10.0 `fast` (`PLE-Q8_0`, `nvfp4@262144`, budget `7.5`, idle)** | 583.1 (peak 598.6) | 601.6 (peak 613.4) | **0.0 GiB** | 1,128 MiB |
| **Basalt 0.10.0 `fast` (`IQ4_NL`, `nvfp4@262144`, budget `8.5`, CPU busy)** | 307.7 (peak 374.1) | 560.0 (peak **637.3**) | **0.0 GiB** | 1,130 MiB |
| Basalt 0.9.0 `fast` (`IQ4_NL`, `nvfp4@262144`, iGPU, reserve `1024`) | 486.0–559.1 | 542.8–555.2 | **0.0 GiB** | 1,130 MiB |
| Basalt 0.9.0 `fast` (display on 5080, reserve `1536`, example default) | 419.8 | 492.3 | **0.0 GiB** | 1,667 MiB |
| Basalt 0.8.0 `fast` (`--pool-workers 9`, reserve `2048`) | 375.4 | 418.8 | 0.2 GiB | 2,172 MiB |

- **Long prompt, memory & live gate:** On `C_Q8` (`int8@163840`, budget `7.5`), cold gate load took **`14.99 s`** (`9.48 GiB` free RAM in engine log vs `6.14 GiB` at `budget=8.5`, `0.0 GiB` SSD, `1,128 MiB` free VRAM → `1,112 MiB` after `1024×1024` dynamic vision → **`0 MiB` used / `15,977 MiB` free** on unload). `28.6K / 32.8K` uncached prefill ran at **`15.8K–17.8K tok/s`** (`1.7–2.1 s`, `3/3` needles retrieved). `250K` reference: `2.86 s` follow-up after full cold reload from SSD cache.
- **Zero-oracle coding & agent suite (`Basalt 0.10.0`, `PLE-Q8_0`, `int8@163840`, split-temp `0.6/0.2`, `high`):**

| Benchmark | `0.9.0` Baseline | `0.10.0` Single-Pass | `0.10.0` + `qwen_pro_solver.py` | Notes |
|---|---:|---:|---:|---|
| **100-item `high` exam (raw)** | 86/100 (`67,175` tok) | **87/100** (`64,581` tok) | **92/100** (`114,110` tok) | `74/80` coding, `18/20` project, `0` truncated |
| **95 well-posed items (excl. 5 MBPP artifacts)** | 86/95 (90.5%) | 86/95 (90.5%) | **92/95 (96.8%)** | Only 3 real defects left; `59` early-exit, `3` repaired, `38` MBR-Exec |
| **60 held-out verified Python tasks** | — | 51/60 (`26,395` tok) | **54/60** (`52,760` tok) | `+5.0 pp` unseen generalization; `0` truncated |
| **96 tool-call regression (`high`)** | 94/96 (`0.8`) | **95/96** exact | — | `96/96` single-call (`parallel_tool_calls: false`) |
| **6 historical 8,192-tok `<think>` loops** | `6/6` truncated / empty | **`0/6` truncated / empty** | — | `3/6` solved; `--answer-room auto` closed cleanly at `6,144` |

- **Effort & model choice (earlier `--spec 0 --reproducible` baseline on 100 matched tasks):** Unbound 1.4 **Medium/High `87/100`** (`62,626` tok) vs Off `72/100`, Low `77/100`, Max `87/100` (`81,483` tok); `Swift-Qwen4-35B-A3B-Heretic` trailed at every level (`69/83/84`) using **+30.5% to +94.3%** more tokens; two rank-8 LoRA adapters tied coding (`290–292/320` vs `287/320`) but regressed on defect-identification reviews (`5/20` vs `12/20`).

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

### Implemented in `msi-5080` (on top of Basalt 0.10.0)
1. **Basalt 0.10.0 + Direct NVFP4 `verify_attn` & Tool Guards:** Merges upstream `v0.10.0` (DFlash 2 CUDA graphs + `candidate_path` pair scores, split-temperature `soft.set()`, `<think>` tool-call hold, orphan tool tail cleanup, union grammar, publish-after-copy regrow) with cherry-picked direct-decode NVFP4 `verify_attn` (`3e7984eca`/`499d22abb`), `ToolMarkupHold` logprobs alignment (`#3401`), and `parallel_tool_calls: false` enforcement (`9768c150d`), preserving `effective_reserve_mib()` and fork victim-quota guards.
2. **Zero-Oracle Verify-and-Repair + CodeT/MBR-Exec Solver ([`qwen_pro_solver.py`](tools/windows_16gb_gate/qwen_pro_solver.py)):** Standalone CLI and `--serve --port 19091` OpenAI-compatible loopback proxy combining scope-aware Python AST undefined-name checks, API-contract preservation, isolated Python/JS prompt-visible example runners (with Node `vm` Web globals), error-conditioned repair, high-confidence logprob early exit, and inputs-only 8-probe MBR-Exec consensus (passing `tools` requests straight through).
3. **Parallel File-Order Direct-Host Windows Loader & Reserve-Safe Park/Resume (`src/core/loader.cpp`, `src/models/qwen4exp/serve/`):** Multi-threaded ascending `(file, offset)` reads, unaligned NVFP4 bypass, own-first prompt buffers, full `xcache.restore()` across both bulk file reloads and regrow refills (`#2822`), and sparse `BSLTPLE3` LRU PLE persistence (`--ple-row-cache 2097152`).
4. **Calibrated 0.10.0 Gate & Prefix-Safe OpenCode Plugin (`tools/windows_16gb_gate/`):** `--resident-budget-gib 7.5` (`+1.2–3.3 GiB` free RAM headroom vs `8.5` with `0.0 GiB` SSD spill), `32 GiB` SSD disk cache (`1 GiB` queue cap), `balanced_args=--resident-budget-gib 6.75`, `yield_min_free_ram_mib=4096`, outer exception hardening in `qwen-gate.cs`, and prefix-preserving repeat-read guidance in `qwen-workflow/index.js` (no longer mutates `event.tools`).

### Open Ideas for Contributors
- **Unified Elastic VRAM "Soft-Park" (`POST /v1/vram` + Elastic KV):** Lend ~8 GiB of `xcache` back to other GPU apps in `<50 ms` without unloading, once capacity accounting across `128 MiB` head segments and dynamic vision own-VRAM fallback are unified.
- **Community ~2.65–2.75 bpw Uncensored STQ Pack:** Use the remaining ~2.0 GiB of free VRAM headroom at 131k context to cut routed-expert quantization rounding error by ~30% at 100% GPU residency.

---

## License & Credits

MIT License ([LICENSE](LICENSE), [THIRD_PARTY_LICENSES](THIRD_PARTY_LICENSES)). Built on top of Jesús Gulfo's [Basalt](https://github.com/jesdga95/basalt) inference engine; additional engine Reference docs remain in [`docs/`](docs/) and release notes in [docs/changelog/0.10.0.md](docs/changelog/0.10.0.md).
