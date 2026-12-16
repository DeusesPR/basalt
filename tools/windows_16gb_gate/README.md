# On-Demand GPU-Sharing Gate & Persistence Wrapper (`windows_16gb_gate`)

This folder contains the lightweight Windows on-demand gate and persistence wrapper used with the `msi-5080` fork so a 16 GB Blackwell GPU stays **completely free (0 MB VRAM)** until an OpenAI/Anthropic API client (such as OpenCode or T3 Code) sends a request—and automatically saves active conversations to NVMe SSD before unloading after idle timeout or when another GPU application needs VRAM.

## Components

1. **`qwen-gate.cs` (Recommended — Native `nvml.dll` C# Gate, zero installs required)** *(legacy Go source also preserved in `qwen-gate/`)* — Lightweight reverse proxy listening on `127.0.0.1:19090`.
   - Compiles out-of-the-box with Windows's built-in `.NET Framework 4.8` compiler (no Go installation needed):
     ```bat
     C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe /nologo /optimize+ /out:qwen-gate.exe qwen-gate.cs
     ```
   - Uses `<0.2 ms` direct `nvml.dll` VRAM + GPU compute utilization queries, `50 ms` health polling, and zero post-load sleep (`-3.5 to -4.0 s` cold wake-up overhead vs `nvidia-smi` polling).
   - Implements a true `"stopping"` state (`off -> loading -> ready -> stopping -> off`) synchronized with `Local\basalt-msi4-life-<innerPort>` and inner `/health` `"loaded":false`, so requests arriving mid-unload queue smoothly and reload with zero HTTP 503 races.
   - Answers `/v1/models`, `/health`, and `/gate/status` immediately without waking the GPU, streams SSE responses transparently, and automatically yields the GPU after `idle_minutes` (default 5 min), when another GPU app uses compute (`yield_load_percent`) or VRAM (`yield_extra_vram_mib` / `vram_ceiling_mib`), or on `POST /gate/unload`.
2. **`basalt-engine-msi4.cs`** — Zero-dependency C# persistence & coexistence adapter between `qwen-gate` and Basalt:
   ```bat
   C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe /nologo /optimize+ /out:basalt-engine-msi4.exe basalt-engine-msi4.cs
   ```
   - Serializes startup VRAM/RAM sampling and graceful `--guard` `/unload` behind `Local\basalt-msi4-life-<innerPort>` and verifies `pid|cfgSig|startTicksUtc` before terminating stale routers.
   - Uses direct `nvml.dll` and `GlobalMemoryStatusEx` calls at load time:
     - Smoothly ramps `--vram-reserve-mib` (`432 MiB/layer` for NVFP4) when sharing the GPU with another running app.
     - Keeps fractional `--resident-budget-gib 8.75` (`~680–720` RAM-backed lendable slots for 0-ms `async loan return` + page-locked DDR5 cold-expert complement, **~235–397 tok/s**) when `>= 9.6 GiB` RAM is free, or falls back automatically to buffered `--mmap-experts --prefill auto:16384` (`0 MiB` locked RAM) when heavy builds/WSL are using system memory.
   - Launches `.venv\Scripts\python.exe -m serve.server --lazy` directly and keeps the lightweight router warm at `0 MiB` VRAM across unloads.
   - Spawns an anonymous-pipe `--guard` buddy that detects `qwen-gate` unloads in `<1 ms` and triggers graceful `POST /unload` (`QUIT`), flushing active multi-turn conversations (`stale=1`), sparse `BSLTPLE2` `ple_row_cache.bin` (`~3 MB` in `~10 ms`), and learned `--expert-profile-save` profiles to NVMe SSD before releasing all VRAM.
   - Set environment variable `BASALT_DIR` to your Basalt root folder (defaults to `C:\LocalAI\bench\basalt-msi-20261215-4`) and `BASALT_LOG_DIR` for logs (defaults to `C:\LocalAI\logs` or `%TEMP%`).
3. **`qwen-gate.example.cfg`** — Tuned gate configuration for a 16 GB RTX 5080 / 5070 Ti + 32 GB RAM PC (`--drafter dflash2`, `--resident-budget-gib 8.75`, `--conversation-cache-disk-min-tokens 2048`, `--expert-profile-save`).
4. **`opencode.example.json`** — Drop-in `~/.config/opencode/opencode.json` configuring a single clean `Qwen4 35B Unbound 1.4 Uncensored (local)` entry (`32,768` output cap) with native `none` / `low` / `medium` / `high` / `max` Reasoning effort variants plus image and FFmpeg video modalities.
