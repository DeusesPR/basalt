# AI-SETUP.md — Autonomous Agent Setup Playbook

This playbook is written for AI coding agents (**T3 Code, Claude Code, Codex, OpenCode, Cursor, Gemini / Antigravity**). Follow these steps in order to set up **Basalt — 16 GB Blackwell Windows Edition** cleanly and safely on the user's machine.

---

## Hard Safety Rules for Agents
1. **Inspect first, ask before installing.** Check what hardware and tools the user already has before downloading or installing compilers, toolkits, or multi-GB model files.
2. **Never kill or overwrite running services unasked.** Pick a free port (default `18080` for direct mode, `19090` for the on-demand gate) and back up any existing config file (e.g. `opencode.json.bak`) before editing it.
3. **Verify before declaring done, and leave no orphan test processes.** Run a real health + chat smoke test, and if using the on-demand gate, leave the engine unloaded (`0 MB` GPU use) when finished.

---

## Step 1: Read-Only Hardware & Toolchain Check

Run a read-only check and report a short summary to the user:
1. **GPU & Driver:** `nvidia-smi --query-gpu=name,memory.total,memory.free,driver_version,compute_cap --format=csv,noheader`
   - Must be NVIDIA Blackwell (`compute_cap` `12.0` on desktop/laptop RTX 50-series, or `12.1` on integrated Arm64 Blackwell) with driver **R580+**.
2. **System RAM & Disk Free Space:** Check total/free physical RAM and free space on the target SSD (need ~30 GB free if downloading a `.basalt` pack + conversation cache).
3. **Toolchain:**
   - Python 3.12 (`python --version`)
   - Visual Studio 2022 x64 C++ compiler (`cl.exe` via `vswhere.exe` or VS Developer Command Prompt)
   - CUDA 13.x (`nvcc --version`, plus `cudart64_13.dll`, `cublas64_13.dll`, `cublasLt64_13.dll`)
   - `cmake --version` (3.24+) and `ninja --version` (note: if missing, `cmake` and `ninja` can be installed cleanly inside a Python venv via `pip install cmake ninja` with no admin rights).
   - Optional: `csc.exe` at `C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe` (built into Windows; compiles both `qwen-gate.cs` and `basalt-engine-msi4.cs` with zero installs) and `opencode --version`.

---

## Step 2: Confirm Two Choices With the User

Ask the user concisely (if they haven't already specified):
1. **Model File:**
   - Do they already have a `.basalt` file on disk?
   - If not, which pack should you download?
     - **Recommended — Uncensored Coding & Agent Flagship (`Qwen4 Unbound 1.4`, 4.5-bit `NVFP4`, `32.02 GiB`):** `Qwen4-35B-A3B-Unbound-NVFP4.basalt` (`--revision v1.4`) from `nokeepai/Qwen4-35B-A3B-Unbound-Basalt`. Uncensored and preference-trained for exact tool calls and coding. Holds ~5,890 hottest experts in 16 GB VRAM + ~4,350 colder experts and ~700 lendable prompt slots in DDR5 RAM (`--vram-reserve-mib 1200 --resident-budget-gib 8.75 --drafter dflash2`) with live GPU adaptive swaps (`235–397 tok/s`).
     - **Lightweight 100%-VRAM Uncensored STQ (2.25 bpw, `23.75 GiB`):** `svpak/Qwen4-35B-A3B-Abliterated-STQ-2.25bpw-8GB-Basalt` (`8.58 GiB` experts -> 100% GPU resident, `2.7 GiB` RAM working set).
     - **Standard Calibrated STQ (2.75 bpw, `25.62 GiB`):** `Qwen4-35B-A3B-STQ-2.750bpw-12GB.basalt` from `florian862-art/Qwen4-35B-A3B-STQ-Basalt` (`10.46 GiB` experts -> 100% GPU resident up to ~131k context).
     - *(For 12 GB GPUs: use a `2.25 bpw` or `2.50 bpw` pack; Basalt automatically places the experts that fit in VRAM and streams the remainder.)*
2. **Serving Mode:**
   - **Mode A — Direct Server:** Always up while running, simplest single command (`http://127.0.0.1:18080/v1`).
   - **Mode B — On-Demand 0-VRAM GPU-Sharing Gate (`tools/windows_16gb_gate/`):** Best if the user also plays games or runs ComfyUI / TTS / video editors on the same GPU. Uses `0 MB` VRAM until an API call arrives, saves active chats to SSD on unload, and yields the GPU automatically.
3. **Optional MP4 Video Input:** Ask if they want the ~90 MB BtbN FFmpeg 8.1 shared DLLs (`win64-gpl-shared`) placed in `bin\` to enable GPU-accelerated NVDEC video understanding.

---

## Step 3: Build `basalt.exe` & Prepare `bin\`

From an environment initialized with VS 2022 x64 (`vcvars64.bat`) and CUDA 13 on `PATH`:

```bat
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DBASALT_MODELS=qwen4exp
cmake --build build

python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
```

*(Note: if the user wants to run other Basalt architectures such as `gemma4`, `qwen35`, or `deepseek41` in addition to Qwen4-35B-A3B, pass `-DBASALT_MODELS=all` instead of `qwen4exp`.)*

Copy `cudart64_13.dll`, `cublas64_13.dll`, and `cublasLt64_13.dll` into `bin\` if CUDA's `bin` directory is not permanently on the user's system `PATH`. If the user opted into video input, extract `avcodec-62.dll`, `avformat-62.dll`, `avutil-60.dll`, `swscale-9.dll`, `swresample-6.dll`, `avfilter-11.dll`, and `avdevice-62.dll` from BtbN's `win64-gpl-shared` FFmpeg 8.x release into `bin\`.

---

## Step 4: Choose the Right Engine Flags for the User's Hardware

Create an NVMe conversation cache directory (e.g. `cache\qwen-conv`).

### 16 GB VRAM + 32 GB+ System RAM (Primary Target — RTX 5080 / RTX 5070 Ti with `Qwen4 Unbound 1.4 NVFP4`)
```text
--max-running 1 --max-context 262144 --kv nvfp4 --ple-io direct --drafter dflash2
--ram-reserve-mib 1536 --reasoning-effort low --temperature 0.2 --top-p 0.85 --vision dynamic
--vram-reserve-mib 1200 --resident-budget-gib 8.75 --checkpoint-pool-mib 384
--conversation-cache-mib 0 --conversation-cache-disk-mib 16384 --conversation-cache-disk-min-tokens 2048
--conversation-cache-dir <ABS_PATH_TO_CONV_CACHE> --conversation-cache-disk-queue-mib 3072
--expert-profile <ABS_PATH_TO_CONV_CACHE>\unbound14-expert.prof
--expert-profile-save <ABS_PATH_TO_CONV_CACHE>\unbound14-expert.prof
```
*(For 100%-VRAM STQ packs like `2.25 bpw` or `2.75 bpw`, set `--vram-reserve-mib 1000 --resident-budget-gib 1`; Basalt skips the host RAM complement automatically when all 10,240 experts fit in VRAM.)*

### Hardware Adjustments
- **16 GB System RAM (tight host RAM):** Keep the same flags above, lower `--conversation-cache-disk-queue-mib 512`, and ensure Windows pagefile is system-managed.
- **24 GB – 32 GB VRAM (e.g. RTX 5090):** You can upgrade `--kv nvfp4` to `--kv int8` (or run the full `Qwen4-35B-A3B-NVFP4.basalt` pack) while keeping 100% GPU residency.
- **12 GB VRAM:** Keep `--resident-budget-gib 2` (or `4` if 32+ GB RAM is available) so spilled experts stay cached in fast host RAM.

---

## Step 5: Configure Mode B (On-Demand Gate) & OpenCode (If Requested)

- **On-Demand Gate (`tools/windows_16gb_gate/`):**
  1. Compile both the native `nvml.dll` C# gate and persistence adapter using Windows's built-in compiler (zero extra installs):
     `C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe /nologo /optimize+ /out:qwen-gate.exe tools\windows_16gb_gate\qwen-gate.cs`
     `C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe /nologo /optimize+ /out:basalt-engine-msi4.exe tools\windows_16gb_gate\basalt-engine-msi4.cs`
  2. Set `BASALT_DIR` to the repo/bundle directory (or edit the default path in `basalt-engine-msi4.cs` before compiling).
  3. Copy `tools\windows_16gb_gate\qwen-gate.example.cfg` to `qwen-gate.cfg` beside `qwen-gate.exe`, update `engine=`, `model=`, `log_dir=`, and `--conversation-cache-dir` / `--expert-profile(-save)` to the user's real paths, and register a user logon Scheduled Task (or startup shortcut) if desired.
- **OpenCode / T3 Code Integration:**
  - Merge the `local` provider block from `tools\windows_16gb_gate\opencode.example.json` into `%USERPROFILE%\.config\opencode\opencode.json` (backing up any existing file first!). Keep **one single model entry** (`qwen4`) with `"reasoning": true` and `"variants"` (`none`, `low`, `high`, `max`) so T3 Code and OpenCode expose their native **Reasoning** effort selector cleanly.

---

## Step 6: Mandatory Verification Before Hand-Off

1. Start the configured server (or gate) and verify `GET /health` returns HTTP 200.
2. Check the server startup log for:
   - `10240 resident experts` (on 16 GB+ cards with 2.25–2.75 bpw packs) and `skipping pinned host cache complement`
   - `native embedding: kept 515 MiB in VRAM`
   - `video on, FFmpeg 8 ...` (if FFmpeg DLLs were installed)
3. Send one short `/v1/chat/completions` test prompt (and one `POST /unload` -> `POST /load` cycle if testing direct mode, or `POST /gate/unload` if testing the gate) to confirm `ple_row_cache.bin` and `.bcs` conversation snapshots write cleanly to the SSD cache folder.
4. If running Mode B (On-Demand Gate), finish with `POST /gate/unload` so `0 MB` of VRAM is held at rest, and report the live endpoint URL and how to use it in plain language.
