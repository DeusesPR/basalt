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
4. Start `qwen-gate.exe` in its directory. An optional first argument selects another config. The server starts on demand in a Windows job at below-normal priority. The old MSI4 wrapper is used only by configurations without `basalt_dir`. The earlier Go launcher is separate.

## How the example uses memory

First matching row wins at cold start. The expert budget is just the portion kept in host memory. It excludes file-backed pages, GPU memory, context, staging buffers, Python and the OS.

| Profile | Free RAM in MiB | Free VRAM in MiB | Host expert budget |
| --- | ---: | ---: | --- |
| fast | 19,456 | 14,900 | 8.5 GiB |
| balanced | 16,896 | 13,800 | 4.75 GiB |
| compact | 14,336 | 13,800 | 2.75 GiB |
| shared | 11,264 | 10,240 | File mapping |

When the GPU is busy or available memory is too low, the gate can return a temporary error. The load checks require 1,536 MiB of VRAM and 3,584 MiB of RAM still available after loading. The engine's normal VRAM reserve is 2,048 MiB. Other programs, file-backed pages and request buffers can move these numbers during a reply.

- Around 30 seconds after a reply, the gate asks Basalt to leave 6,400 MiB free by evicting reloadable GPU experts. The exact result depends on context and other apps. A new request must have room for the refill.
- After two idle minutes, or earlier under pressure, the gate requests an unload. It waits for the model and server to release their resources. An outstanding request is allowed to finish. Windows sign-out gives an idle save a short best-effort window. Unload manually before a planned shutdown if a large conversation needs to finish saving.
- Local disk caching starts at 2,048 tokens with a 16 GiB limit. Prefix reuse requires compatible tokens and settings. A cold long prompt can saturate the SSD. Basalt's cache and OpenCode's saved conversation serve different purposes.
- Check `/gate/status` for `state`, `memoryMode`, `parked`, `inflight`, available RAM and GPU figures. `stopping` can include a large disk write. The status endpoint still responds.

```powershell
$gate = 'http://127.0.0.1:19090'
Invoke-RestMethod "$gate/gate/status"
Invoke-RestMethod "$gate/v1/models"
Invoke-RestMethod "$gate/gate/unload" -Method Post
```

## OpenCode 2 and T3 Code

Merge the local model from `opencode.example.json` into the existing OpenCode config. Preserve unrelated providers. The example uses OpenCode 2.5.1's compatibility reader, local vision and tools, a 262,144-token context and a 32,768-token output limit.

OpenCode defaults to Medium. The Qwen4 [encoder](../../serve/models/qwen4.py) maps both Medium and High to `high`. Max selects `xhigh`, Low selects `low`, and None switches thinking off. A direct API request with no effort specified uses this gate's Low default. The loaded engine's [model listing](../../docs/configuration/models.md) reports the distinct levels.

Copy the `opencode/qwen-workflow` directory into `%USERPROFILE%\.config\opencode\plugins`. Use an OpenCode session with that plugin loaded. The plugin scopes its guidance to `local/qwen4`. It uses discovered skills on demand, asks for evidence of testing and helps the compactor preserve decisions, exact identifiers, checks and recent skill IDs. It runs no tests on its own. Built-in compaction still controls summarization and can lose details. Keep important decisions and repeatable tests in the project.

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
