# On-Demand GPU-Sharing Gate & Persistence Wrapper (`windows_16gb_gate`)

This folder contains the lightweight Windows on-demand gate and persistence wrapper used with the `msi-5080` fork so a 16 GB Blackwell GPU stays **completely free (0 MB VRAM)** until an OpenAI/Anthropic API client (such as OpenCode or T3 Code) sends a request—and automatically saves active conversations to NVMe SSD before unloading after idle timeout or when another GPU application needs VRAM.

## Components

1. **`qwen-gate/` (`main.go`, `proc_windows.go`)** — Lightweight Go reverse proxy listening on `127.0.0.1:19090`.
   - Answers `/v1/models` and `/health` immediately without loading the GPU.
   - Starts the engine wrapper on the first `/v1/chat/completions` (or `POST /gate/load`) request if the GPU and RAM meet configured thresholds.
   - Unloads automatically after `idle_minutes` (default 5 min), when `POST /gate/unload` is called, or when another GPU program pushes VRAM above `yield_extra_vram_mib` / `vram_ceiling_mib`.
   - Build with Go 1.22+: `cd qwen-gate && go build -o ..\qwen-gate.exe .`
2. **`basalt-engine-msi4.cs`** — Zero-dependency C# adapter between `qwen-gate` and Basalt (compiles out-of-the-box with Windows's built-in `.NET Framework 4.8` compiler, zero installs required):
   ```bat
   C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe /nologo /out:basalt-engine-msi4.exe basalt-engine-msi4.cs
   ```
   - Uses direct `nvml.dll` (`<1 ms`) and `GlobalMemoryStatusEx` calls to inspect both free VRAM and free physical RAM at load time:
     - Adjusts `--vram-reserve-mib` (and honors `--n-cpu-moe`) when sharing the GPU with another running app.
     - Keeps full `--resident-budget-gib 8` (page-locked DDR5 cold-expert complement + live GPU adaptive swaps, ~215–380 tok/s) when `>= 13.5 GiB` RAM is free, or switches automatically to buffered `--mmap-experts --prefill auto:16384` (`0 MiB` locked RAM, ~82–94 tok/s) when heavy builds/WSL are using system memory.
   - Launches `.venv\Scripts\python.exe -m serve.server --lazy` directly and keeps the lightweight router warm at `0 MiB` VRAM across unloads.
   - Spawns an anonymous-pipe `--guard` buddy that detects `qwen-gate`'s `TerminateProcess` unload in `<1 ms` and triggers graceful `POST /unload` (`QUIT`), flushing active multi-turn conversations (`stale=1`) and `ple_row_cache.bin` to SSD before releasing all VRAM.
   - Set environment variable `BASALT_DIR` to your Basalt root folder (defaults to `C:\LocalAI\bench\basalt-msi-20261215-4`) and `BASALT_LOG_DIR` for logs (defaults to `C:\LocalAI\logs` or `%TEMP%`).
3. **`qwen-gate.example.cfg`** — Tuned gate configuration for a 16 GB RTX 5080 / 5070 Ti + 32 GB RAM PC.
4. **`opencode.example.json`** — Drop-in `~/.config/opencode/opencode.json` configuring **Fast**, **Deep Think (`high`)**, and **Max Think (`max`)** local aliases with image and FFmpeg video modalities enabled.
