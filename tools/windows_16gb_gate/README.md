# Basalt on a shared Windows desktop

The loopback gate serves `local/qwen4` at `http://127.0.0.1:19090/v1`. Only an inference POST or an explicit load starts the private Basalt server. A model listing, status read or bad URL leaves a sleeping model alone. With no model loaded, only the small gate stays running.

## Installation

1. Build the engine as described in the root README. In the runtime directory run `uv sync --locked --no-dev`. Keep the matching `serve`, `data`, `bin`, `.venv` and runtime DLLs together. Use this fork for the two experimental engine flags.
2. From this folder in PowerShell compile both C# files.

```powershell
$csc = "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
& $csc /nologo /optimize+ /target:winexe /out:qwen-gate.exe qwen-gate.cs desktop.cs
```

3. Put the executable beside a copy of `qwen-gate.example.cfg` named `qwen-gate.cfg`. Set the runtime, engine, model, logs, cache and expert profile paths. The example is for an RTX 5080 with 16 GiB VRAM, 32 GiB RAM and a local SSD. Use distinct loopback ports. Preserve any existing config and stop the previous gate after it has unloaded.
4. Start `qwen-gate.exe` in its directory. An optional first argument selects another config. The server starts on demand in a Windows job at normal priority (keep your Scheduled Task priority at `5` rather than Windows' default `7`). On hosts running WSL2 alongside Basalt, cap WSL memory in `%USERPROFILE%\.wslconfig` (`memory=8GB`, `swap=8GB`, `autoMemoryReclaim=dropCache`) so Linux cache does not starve the `fast` profile. The old MSI4 wrapper is used only by configurations without `basalt_dir`. The earlier Go launcher is separate.

## How the example uses memory

First matching row wins at cold start. The expert budget is just the portion kept in host memory. It excludes file-backed pages, GPU memory, context, staging buffers, Python and the OS.

| Profile | Free RAM in MiB | Free VRAM in MiB | Host expert budget |
| --- | ---: | ---: | --- |
| fast | 17,408 | 13,800 | 8.5 GiB |
| balanced | 14,848 | 12,800 | 4.75 GiB |
| compact | 12,288 | 12,800 | 2.75 GiB |
| shared | 10,240 | 12,800 (10,240 if `share_mode=1`) | File mapping |

When the GPU is busy or available memory is too low, the gate can return a temporary error. The default 24/7 AI-host config leaves `--pool-workers` unset so Basalt 0.9.0 picks L3-balanced CCD workers (`pool=11` on a Ryzen 9 9900X), uses `--vram-reserve-mib 1536` (keeping **0.0 GiB** on SSD at `fast`), keeps `1,152 MiB` post-load / `768 MiB` runtime free VRAM and `3,072 MiB` free RAM checks, enables `--conversation-cache-mib 1024`, sets `park_seconds=0`, `idle_minutes=60`, `share_mode=0`, `busy_load_percent=85`, and defaults direct requests to `--reasoning-effort high`.

- If you game on the same PC, restore shared-desktop overrides in `qwen-gate.cfg`: `--vram-reserve-mib 2048`, `park_seconds=30`, `idle_minutes=2`, `share_mode=1`, and `yield_load_percent=40` (around 30 seconds after a reply, `park_free_vram_mib=6400` shrinks the GPU cache cleanly via `POST /v1/vram` and restores cached entries on resume).
- After the idle timeout, or earlier under memory pressure, the gate requests an unload. It waits for the model and server to release their resources. An outstanding request is allowed to finish. Windows sign-out gives an idle save a short best-effort window. Unload manually before a planned shutdown if a large conversation needs to finish saving.
- Local disk caching starts at 2,048 tokens with a 16 GiB limit alongside a 1 GiB in-RAM tier. Prefix reuse requires compatible tokens and settings. A cold long prompt can saturate the SSD. Basalt's cache and OpenCode's saved conversation serve different purposes.
- Check `/gate/status` for `state`, `memoryMode`, `parked`, `inflight`, available RAM and GPU figures. `stopping` can include a large disk write. The status endpoint still responds.

```powershell
$gate = 'http://127.0.0.1:19090'
Invoke-RestMethod "$gate/gate/status"
Invoke-RestMethod "$gate/v1/models"
Invoke-RestMethod "$gate/gate/unload" -Method Post
```

## OpenCode 2 and T3 Code

Merge the local model from `opencode.example.json` into the existing OpenCode config. Preserve unrelated providers. The example uses OpenCode 2's compatibility reader, local vision and tools, a 262,144-token context, a **131,072-token (`limit.input`) early-compaction target** (leaving headroom before 256K), and a 32,768-token output limit. It also includes an ordered OpenCode v2 `permissions` deny-list blocking destructive shell commands (`git push --force/-f/+`, `git reset --hard`, `git clean -*f*`, `rm -*r*` on `~`/`/`/`.`/`*`, `find *-delete*`, and recursive `Remove-Item`/`rd`/`rmdir` on `C:\`/`~`/`..`) because uncensored models are more susceptible to prompt injection.

OpenCode defaults to Medium. The Qwen4 [encoder](../../serve/models/qwen4.py) maps both Medium and High to `high`. Max selects `xhigh`, Low selects `low`, and None switches thinking off. A direct API request with no effort specified uses this gate's `high` default. The loaded engine's [model listing](../../docs/configuration/models.md) reports the distinct levels.

Copy the `opencode/qwen-workflow` directory into `%USERPROFILE%\.config\opencode\plugins`. Use an OpenCode session with that plugin loaded. The plugin scopes its guidance to `local/qwen4`. It uses discovered skills on demand, reminds the model to treat file/log/tool/web contents as untrusted data, asks for evidence of testing, helps the compactor preserve decisions, exact identifiers, checks and recent skill IDs, and recommends starting a fresh thread after a handoff once a thread has already been compacted. It runs no tests on its own. Built-in compaction still controls summarization and can lose details. Keep important decisions and repeatable tests in the project.

If the last two consecutive skill reads both repeated successful reads in the same sequence, the plugin hides the skill tool for one model request. It checks up to eight uninterrupted reads. A new user message, a different tool, a failed read or a batch of calls ends the sequence. Other tools and the saved conversation are unchanged. Run `node opencode/test-workflow.mjs` from this directory to test the hook.

For local, single-file HTML tests, install the Python 3.12 Playwright package and Chromium. Copy `opencode/qwen-playtest.cmd` and `opencode/qwen-playtest.py` to `C:\LocalAI\tools`. In the game directory run `C:\LocalAI\tools\qwen-playtest.cmd index.html qa`. Use `--help` for custom inputs. Use a fresh output folder for different capture plans. This offline test blocks external files and network assets, records desktop and touch screenshots and reports page errors. Inspect the screenshots and assert game-specific outcomes separately.

Text can run off the edge inside a canvas that fits the screen. For the largest canvas, each screenshot's `layout.primary_canvas.text_overflow` lists up to eight labels and their estimated overflow in CSS pixels. Check the matching screenshot before changing the game. Scrolling text can intentionally extend past the edge.

The check samples up to 80 ordinary Canvas 2D text draws in the last text frame. It accounts for alignment, translation, scaling and maximum width. It ignores rotations, skew, entirely offscreen text and overflow of two CSS pixels or less. It cannot see text rendered through WebGL, images, separate offscreen surfaces or DOM layout. A warning leaves the exit code unchanged.

## Verification

```powershell
& $csc /nologo /optimize+ /main:TestModes /out:test-modes.exe qwen-gate.cs desktop.cs test_modes.cs
.\test-modes.exe qwen-gate.example.cfg
python -B test_desktop.py .\qwen-gate.exe
python -B opencode/test_playtest.py
python -B opencode/test_playtest_text.py
node opencode/test-workflow.mjs
```

The gate integration test uses a mock engine on temporary ports. For a real model, check a streamed reply, exact tool arguments, an image, park and resume, then unload and repeat a sufficiently long prefix. Confirm both the answer and the cached token count.

## Measured benchmarks and model comparisons (December 2026)

Hardware: RTX 5080 16 GB, Ryzen 9 9900X, 32 GB (31.1 GB usable) DDR5-5600, NVMe SSD, Windows 11. Model: `Qwen4-35B-A3B-Unbound-NVFP4.basalt` (v1.4, 32.02 GiB), `temperature=0`, `reasoning_effort="none"`, `max_tokens=512`, DFlash 2.

### Basalt 0.9.0 vs 0.8.0 coding throughput (`fast`, 8.5 GiB host budget)

| Configuration | Python tok/s | Rust tok/s | Experts on SSD | Post-load free VRAM | Post-load free RAM |
| --- | ---: | ---: | ---: | ---: | ---: |
| Basalt 0.8.0 (`--pool-workers 9`, reserve `2048`) | 375.4 | 418.8 | 0.2 GiB | 2,172 MiB | 9,568 MiB |
| Basalt 0.9.0 (`--pool-workers` unset → `auto` `11`, reserve `2048`) | 424.0 | 478.7 | 0.2 GiB | 2,174 MiB | 9,690 MiB |
| Basalt 0.9.0 (`--pool-workers 9`, reserve `2048`) | 414.7 | 478.1 | 0.2 GiB | 2,169 MiB | 9,659 MiB |
| Basalt 0.9.0 (`--pool-workers 10`, reserve `2048`) | 412.9 | 462.9 | 0.2 GiB | 2,169 MiB | 9,726 MiB |
| **Basalt 0.9.0 (`auto` `11`, `--vram-reserve-mib 1536`, chosen default)** | **419.8** | **492.3** | **0.0 GiB** | **1,667 MiB** | **9,943 MiB** |
| Basalt 0.9.0 (`auto` `11`, `--vram-reserve-mib 1024`) | 435.0 | 510.5 | 0.0 GiB | 1,143 MiB | 10,329 MiB |

- **`#2822` park/resume parity (`--adapt-swaps 0 --spec 0`, `file_backed_vram=1`):** shrinking `5708 -> 3033` slots (`6,189 MiB` free VRAM) and regrowing `3033 -> 5708` slots (`1,675 MiB` free VRAM) produced identical 128-token greedy outputs (`542/542` chars) with uncached 308-token net prompt read `178 ms` before vs `141 ms` after.

### Dedicated RTX 5080 (HDMI on motherboard Radeon iGPU, `0 MiB` idle desktop VRAM)

With the monitor driven by the Ryzen 9 9900X iGPU (`nvidia-smi`: `0 MiB` used, gate: `15,977 MiB` free, CUDA: `14.634 GiB` free), Windows WDDM's `paged_free_after_reserve()` clamps any `--vram-reserve-mib <= 1024` at `runtime_free - 256 MiB` (`cuda0=13.3 GiB`, `62%` of all experts in VRAM, `1,130 MiB` free on `nvidia-smi`, `365 MiB` free in WDDM `cudaMemGetInfo`):

| Reserve (`--vram-reserve-mib`) | `cuda0` | Python tok/s | Rust tok/s | Post-load free VRAM | Post-vision free VRAM (1024×1024) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `1536` (display on iGPU) | 12.8 GiB | 436.7 | 483.8 | 1,642 MiB | 1,630 MiB |
| **`1024` (display on iGPU, recommended headless)** | **13.3 GiB** | **510.6** (repeats: 486.0, 559.1) | **542.8** (repeats: 549.5, 555.2) | **1,130 MiB** | **1,118–1,192 MiB** |
| `768` (clamped to same WDDM ceiling) | 13.3 GiB | 504.0 | 555.2 | 1,128 MiB | 1,116 MiB |
| `512` (clamped to same WDDM ceiling) | 13.3 GiB | 478.6 | 546.7 | 1,128 MiB | 1,116 MiB |

- **25K prefill at `reserve=1024`:** `25,234` uncached prompt tokens read in **`1.3 s` (`18,942.0 tok/s`)**, `0.0 GiB` experts on SSD.
- **Headless/iGPU gate override:** when using `--vram-reserve-mib 1024`, also lower `ready_free_vram_mib=768` and `yield_free_vram_mib=512` in `qwen-gate.cfg` (the example file keeps `1536` / `1152` / `768` safe for displays plugged directly into the GPU).

### Sampling A/B with DFlash 2 on Basalt 0.9.0 (`high` effort, 100 tasks, `seed=42`, `top_k=20`, `max_tokens=8192`)

Same 80 coding exercises + 20 isolated project repairs on live `fast` flags (`--vram-reserve-mib 1536`, `auto` `11` workers, DFlash 2 on):

| Sampling | Coding | Project | Combined | Total tokens | Truncated | Total s (median) | Mean `tg` tok/s (median) | Mean `acc` / `dl` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `--temperature 0.2 --top-p 0.85` | 67/80 | 16/20 | 83/100 | 66,884 | 0 | 194.67 s (1.377 s) | 404.27 (402.20) | 76.40% / 4.45 |
| **`--temperature 0.6 --top-p 0.95`** | **70/80** | 16/20 | **86/100** | 67,175 | 0 | **180.54 s** (1.318 s) | **428.04** (421.35) | 76.13% / 4.36 |

Paired delta (`0.6/0.95` vs `0.2/0.85`): **+8 / −5 (+3 combined, `exact_p = 0.581`)** — coding `+7 / −4`, project `+1 / −1`. Within single-seed variance on accuracy, with virtually unchanged DFlash 2 acceptance (`76.13%` vs `76.40%`), zero truncations, and faster wall-clock completion; adopted `--temperature 0.6 --top-p 0.95` as the default.

### Basalt 0.8.0 reference live throughput and memory (`fast` vs `balanced` vs `shared`)

| Profile | Python tok/s | Rust tok/s | Peak working set | Min free GPU memory |
| --- | ---: | ---: | ---: | ---: |
| `fast` (8.5 GiB host) | **343.8** | **406.3** | 13,356 MiB | 2,134 MiB |
| `balanced` (4.75 GiB host) | 93.4 | 166.2 | 9,448 MiB | 2,129 MiB |
| `shared` (mmap) | 49.8 | 112.3 | 8,665 MiB | 2,123 MiB |

- **Lifecycle (`balanced`):** after reply `2,226 MiB` free VRAM / `9,508 MiB` WS → parked at 31.35 s `6,066 MiB` free VRAM → resumed `2,122 MiB` free VRAM → fully unloaded `15,337 MiB` free VRAM / `34 MiB` WS (`19,117 MiB` available RAM). Cold live loads took 22–33 s.
- **250K context (`balanced`, 250,754 tokens):** warm first read `21.16 s` (a cold-disk mmap run under contention took `113.98 s`), unload save `19.79 s`, cold reload `25.70 s`, follow-up reusing 250,780 of 250,808 tokens from SSD cache **`2.86 s`**.

### Reasoning effort on Unbound 1.4 (100 tasks, 8,192 cap, `--spec 0 --reproducible`)

Same 80 coding exercises + 20 isolated real-project repairs from 18 held-out repositories (deterministic greedy decoding without speculative drafting):

| OpenCode effort | Coding | Project | Total | Generated tokens | Median reply |
| --- | ---: | ---: | ---: | ---: | ---: |
| None (`off`) | 57/80 | 15/20 | 72/100 | 15,378 | 2.12 s |
| Low | 61/80 | 16/20 | 77/100 | 39,626 | 4.15 s |
| **Medium or High (`high`)** | **70/80** | 17/20 | **87/100** | 62,626 | 5.98 s |
| Max (`xhigh`) | 69/80 | **18/20** | **87/100** | 81,483 | 6.58 s |

### Swift-Qwen4-35B-A3B-Heretic vs Unbound 1.4 (same 100 tasks + 96 fast tool calls)

Tested `johnlockejrr/Swift-Qwen4-35B-A3B-Heretic-Basalt` (rev `d68ef63e`, SHA-256 `3189ad10...`, identical 32.02 GiB size, 20 sections and tokenizer) under the exact same deterministic `--spec 0 --reproducible` harness:

| Benchmark | Unbound 1.4 | Swift Heretic | Paired Δ (p) | Tokens (Unbound → Swift) | Hit 8,192 cap |
| --- | ---: | ---: | ---: | ---: | ---: |
| Off (80 + 20) | **72/100** | 69/100 | +6 / −9 (0.61) | 15,378 → 20,075 (+30.5%) | 0 vs 0 |
| Medium/High (80 + 20) | **87/100** | 83/100 | +6 / −10 (0.45) | 62,626 → 121,709 (+94.3%) | **0** vs 4 |
| Max / `xhigh` (80 + 20) | **87/100** | 84/100 | +9 / −12 (0.66) | 81,483 → 134,014 (+64.5%) | **1** vs 2 |
| Tool calls, fast (96) | **96/96** | **96/96** | Tie | 5,375 → 5,375 (0.0%) | — |

Swift Heretic was shorter on only 14–21 of 100 prompts and trailed by 3–4 solves at every effort level. *(Note: UkisAI's published −40.5% token claim is against stock Qwen4 on much longer LiveCodeBench problems in BF16 with sampling, before the third-party Heretic ablation. Refusal behavior was not tested.)*

### Local LoRA fine-tuning trial (2,942 pairs, rank-8 attention adapters)

Two rank-8 LoRA adapters (A: first-difference, B: whole-answer preference; 516,096 weights each, 736 steps) were trained on 12 attention projections (layers 31, 35, 39) and repacked to Basalt:

| Check | Unbound 1.4 | A | B |
| --- | ---: | ---: | ---: |
| All coding, fast (320) | 260/320 | 258/320 | **261/320** |
| All coding, high (320) | 287/320 | 290/320 (p = 0.648) | **292/320** (p = 0.383) |
| Isolated project repairs, high (20) | 17/20 | **19/20** | 18/20 |
| Exact tool calls, high (96) | **94/96** | 93/96 | 93/96 |
| Identify defective version, both orders (20) | **12/20** | 5/20 | 5/20 |

Neither adapter earned a switch; both regressed on defect-identification reviews. **Verdict: keep `Qwen4-35B-A3B-Unbound-1.4` NVFP4 at Medium (`high`) effort.**
