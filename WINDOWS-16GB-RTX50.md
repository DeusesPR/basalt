# Basalt for 16 GB Blackwell GPUs on Windows (`msi-5080` Fork)

This fork optimizes [Basalt v0.7.3](https://github.com/jesdga95/basalt) to run **Qwen4-35B-A3B** (35B MoE, 3B active, vision + video + tools + thinking, including community STQ packs such as `svpak/Qwen4-35B-A3B-Abliterated-STQ-2.25bpw-8GB-Basalt` and `florian862-art/Qwen4-35B-A3B-STQ-Basalt`) on a **single 16 GB NVIDIA Blackwell GPU (RTX 5080 / RTX 5070 Ti) with 32 GB of system RAM on Windows 11**—coexisting peacefully alongside heavy desktop apps, IDEs, and GPU workloads (TTS, ComfyUI, games).

---

## Measured Benchmarks (RTX 5080 16 GB @ 360 W · Ryzen 9 9900X · 32 GB DDR5 · NVMe SSD)

Model tested: `Qwen4-35B-A3B` STQ 2.25 bpw (`23.75 GiB` pack: `8.58 GiB` routed experts + `10.73 GiB` IQ4_NL PLE n-gram table on NVMe + `int8` dense/head + MTP drafter + dynamic vision/video), `262,144` max context, `--kv nvfp4`.

| Metric | `llama.cpp` (`UD-IQ2_XS`) | Stock Basalt v0.7.3 (8 GB cap) | This Fork (`MSI4`) |
|---|---:|---:|---:|
| **Python / Rust coding decode** | 123 tok/s | 223 tok/s | **340–490 tok/s** |
| **Reasoning & tool-call decode** | ~120 tok/s | ~260–380 tok/s | **454–660 tok/s** |
| **Long prompt prefill (17k–134k tokens)** | ~800 tok/s | ~3,600–4,700 tok/s | **3,600–9,800 tok/s** (26k code read in **4.7 s**) |
| **Host RAM working set (`basalt.exe`)** | 17.1 GiB | 12.8 GiB (~8.8 GiB locked) | **2.7 GiB** (`2.4 GiB` private, **`0 MiB` locked**) |
| **10 GiB extra RAM-hog stress test** | Heavy paging slowdown | Stops requests (`RAM low` guard) | **Keeps answering at 226–319 tok/s** |
| **Cold start to ready** | 94.0 s | 27–40 s | **11.3–13.0 s** |
| **Resume 40,616-token chat after full GPU unload** | ~50.3 s (lost state) | ~11.3 s (lost state) | **0.36 s** (**24× faster**, lossless NVMe restore) |
| **First image (`vision` / 2048×2048 `vision_big`)** | — | ~10.1 s (cold refill) | **1.45 s / 1.85 s** (0 MB VRAM held at rest) |
| **MP4 Video understanding (FFmpeg 8.1 NVDEC)** | No | Off without DLLs | **On (~2.0 s clip analysis)** |
| **Max 100%-GPU-resident context** | Spills layers | 36% resident at 8 GB cap | **100% (`10,240/10,240` experts) through ~250k tokens** |

---

## Key Engine & Server Improvements in This Fork

1. **Windows Cached File-Order Pack Loader (`src/core/loader.cpp`):**
   - Stock unbuffered mapped reads serialize on NTFS (`queue depth = 1`, taking 27–40 s). Parallel file-order buffered reads load all 11.6 GiB of GPU weights in **~6.3 s** while letting Windows reclaim file-cache pages freely under memory pressure.
2. **Zero Pinned Host Complement at 100% GPU Residency (`src/models/qwen4exp/load/`):**
   - Keeps the `515 MiB` Q8_0 token embedding in VRAM (`load/model.cpp`), trims the page-locked checkpoint ring (`--checkpoint-pool-mib 384`), reads the `864 MiB` vision tower on demand per image instead of pinning it in RAM, and automatically skips the `1.00 GiB` CUDA-pinned host expert complement whenever all `10,240` experts fit in VRAM (`load/resident_load.cpp`).
3. **Exclusive "Own-First" Prompt Buffers & Parallel `Loader` Loan Refills (`src/models/qwen4exp/serve/`):**
   - Because `admit_room()` backs elastic KV cells *before* `PromptRead::lend()` inspects free VRAM, exclusive single-card reads lower the free-VRAM buffer floor from `reserve + 1024 MiB` to `reserve + 240 MiB` (`prompt_read.cpp`). Short/medium turns and startup warm-up allocate prompt buffers in free VRAM with **0 borrowed expert slots** (`2×` faster short-prompt TTFT).
   - Larger loans (26k+ prompts and 3.53 GiB 2048×2048 vision loans) refill borrowed file-backed slots through the multi-threaded file-order `Loader` (`Engine::refill_slots_bulk` in `memory.cpp`) instead of single-threaded page-faulting `cudaMemcpyAsync`, cutting first-image latency from **10.1 s to 1.45 s**.
4. **Faster Cold Start & Reload:**
   - Disk-caches `--list-flags` and `--gpu-plan` in `~/.cache/basalt/` (`serve/config.py`, `serve/engine/vision.py`), eliminating two redundant `186 MiB` `basalt.exe` process spawns on Windows.
   - Defers the vision encoder's startup dummy 2048×2048 pass until the first real image (`src/vision/encoder_cuda.cu` `stage_meta`, `-1.4 s`).
   - Skips duplicate home-session `1..8` solo CUDA graph capture when serve slots exist (`serve/verify.cpp`, `load/cache_size.cpp`, `-0.6 s` and `+48 MiB` free VRAM).
   - Replaces the 6,402-token pseudo-random startup warm-up (which triggered ~100k random 4 KiB PLE SSD reads) with a single 1,025-token repeating cycle bypassing `RowCache` insertion (`serve/serve.cpp`, `-1.4 s`).
5. **Lossless Conversation Persistence & Persistent 2-Bit Clock PLE `RowCache`:**
   - Fixes `at_exit` disk conversation flush to use `stale = 1` instead of `kDiskStaleTokens = 4096` (`src/program/serve/session_engine.cpp`), ensuring trailing turns under 4,096 tokens are never dropped on graceful unload (`QUIT` / `POST /unload`).
   - Persists the `77.1 MiB` hot PLE `RowCache` (`ple_row_cache.bin`) across unloads with 8-way 2-bit Clock replacement (`src/ngram/ple_reader.cpp`), restoring in `~80 ms`.
6. **Zero-VRAM Per-Request Thinking Aliases (`serve/handler.py`):**
   - Requests sent to `<alias>-think` / `<alias>-high`, `<alias>-max` / `<alias>-xhigh`, `<alias>-fast` / `<alias>-low`, or `<alias>-instant` / `<alias>-nothink` automatically route to the single loaded engine with the corresponding `reasoning_effort`, letting tools like OpenCode and T3 Code expose **Fast**, **Deep Think**, and **Max Think** side by side with zero extra VRAM or reloads.

---

## Quick Setup on Windows (16 GB RTX 5080 / 5070 Ti + 32 GB RAM)

### 1. Build (or use your built `bin\basalt.exe`)
From an x64 VS 2022 Developer Prompt with CUDA 13+, CMake 3.24+, Ninja, and Python 3.12:
```bat
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DBASALT_MODELS=qwen4exp
cmake --build build
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
```
Ensure `cudart64_13.dll`, `cublas64_13.dll`, and `cublasLt64_13.dll` are in `bin\` (or on `PATH`).
For **MP4 Video input** (with NVDEC GPU decode), drop the shared `*.dll` files from [BtbN FFmpeg 8.1 (`win64-gpl-shared`)](https://github.com/BtbN/FFmpeg-Builds/releases) into `bin\` beside `basalt.exe`.

### 2. Recommended Direct Launch Command
```bat
.venv\Scripts\python.exe -m serve.server ^
  --engine-bin bin\basalt.exe ^
  --model C:\path\to\Qwen4-35B-A3B-STQ-2.25bpw.basalt ^
  --host 127.0.0.1 --port 18080 --alias qwen4 ^
  --max-running 1 --max-context 262144 --kv nvfp4 --ple-io direct --drafter mtp ^
  --ram-reserve-mib 2048 --reasoning-effort low --vision dynamic ^
  --vram-reserve-mib 1000 --resident-budget-gib 1 --checkpoint-pool-mib 384 ^
  --conversation-cache-mib 0 --conversation-cache-disk-mib 16384 ^
  --conversation-cache-dir C:\LocalAI\cache\qwen-conv --conversation-cache-disk-queue-mib 1024
```

### 3. Optional On-Demand GPU-Sharing Gate (`tools/windows_16gb_gate/`)
If you use your GPU for games, ComfyUI, or TTS/audio tools and want Qwen4 to **stay at 0 MB VRAM until an API request arrives, save your conversation to SSD, and automatically unload after 5 idle minutes or when another GPU app starts up**, see **[tools/windows_16gb_gate/README.md](tools/windows_16gb_gate/README.md)**.

---

## Ideas & Next Frontiers for Contributors

- **Unified Elastic VRAM "Soft-Park" (`--vram-elastic` + Elastic KV):** Allowing `POST /v1/vram` to lend 8 GiB of `xcache` back to desktop GPU apps in `<50 ms` without unloading, once capacity accounting across `128 MiB` head segments and dynamic vision own-VRAM fallback are unified.
- **Native `nvml.dll` On-Demand Gate:** Removing `qwen-gate`'s `nvidia-smi` polling sleeps to shave ~3.5 s off cold gate wake-ups (`~11.7 s -> ~8.2 s`).
- **2.65–2.75 bpw Abliterated STQ Pack:** Using the ~2.0 GiB of spare VRAM headroom at 131k context to cut routed-expert quantization KLD by ~30% while preserving 100% GPU residency on 16 GB cards.
