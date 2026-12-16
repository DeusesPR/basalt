# AGENTS.md

Basalt (16 GB Blackwell Windows Edition, branch `msi-5080`) is a local inference engine for NVIDIA Blackwell GPUs (`sm_120`, and `sm_121` on integrated Arm64 Blackwell) on Windows and Linux, tuned specifically so 35B Mixture-of-Experts models (**Qwen4-35B-A3B**) run at 100% GPU residency up to 262k context on a single 16 GB card while holding ~2.7 GiB of host RAM (`0 MiB` locked) and persisting conversations to NVMe SSD across unloads.

## Which Guide Should You Read?

- **Helping a user install, build, or configure this repo on their PC?**
  Read and follow **[AI-SETUP.md](AI-SETUP.md)** step by step.
- **Modifying or improving the C++/CUDA engine (`src/`, `include/`), Python server (`serve/`), or Windows gate (`tools/windows_16gb_gate/`)?**
  Follow the engineering rules below.

## Codebase Map & Engineering Rules

- `src/` and `include/`: C++/CUDA engine (`src/models/qwen4exp/` holds Qwen4-35B-A3B load, decode, verify, and serve paths; `src/core/` holds the file-order `Loader`, `ExpertCache`, `ExpertSource`, and `ConversationStore`; `src/ngram/` holds `PleTable` and the persistent 2-bit Clock `RowCache`; `src/vision/` holds the CUDA vision encoder and runtime FFmpeg/NVDEC loader).
- `serve/`: OpenAI- and Anthropic-compatible Python HTTP/SSE server (`--lazy` lifecycle, disk-cached CLI probes in `serve/config.py` and `serve/engine/vision.py`, per-request reasoning effort routing in `serve/handler.py`).
- `tools/windows_16gb_gate/`: Optional Windows on-demand 0-VRAM GPU-sharing proxy (`qwen-gate/`) and C# graceful-unload persistence adapter (`basalt-engine-msi4.cs`).

### Rules for Code Changes
1. **Design and read first.** Read surrounding code and existing docs in `docs/` before changing behavior or stating facts about the engine.
2. **Test on a side port and check quality + numbers.** Never overwrite a user's live server without approval. Verify greedy output parity (or KLD on numeric changes), load time, RAM working set, and run-to-run variance (use ABBA ordering for speed claims), and flag any anomalous numbers with their cause.
3. **Clean git hygiene.** Use plain commit messages (`area: what changed`), make new commits (no `--amend` or force-push), never commit personal paths/secrets/binaries, and never push to any remote without the user's explicit approval.
