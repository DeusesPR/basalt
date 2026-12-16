# AGENTS.md

This desktop branch runs Basalt 0.8.0 and Qwen4-35B-A3B on a single 16 GB Blackwell GPU. The Unbound 1.4 NVFP4 pack uses GPU, host memory and SSD. Older full-residency figures belong to smaller STQ packs.

## Which Guide Should You Read?

- **Helping a user install, build, or configure this repo on their PC?**
  Read and follow **[AI-SETUP.md](AI-SETUP.md)** step by step.
- **Modifying or improving the C++/CUDA engine (`src/`, `include/`), Python server (`serve/`), or Windows gate (`tools/windows_16gb_gate/`)?**
  Follow the engineering rules below.

## Codebase Map & Engineering Rules

- `src/` and `include/`: C++/CUDA engine (`src/models/qwen4exp/` holds Qwen4-35B-A3B load, decode, verify, and serve paths; `src/core/` holds the file-order `Loader`, `ExpertCache`, `ExpertSource`, and `ConversationStore`; `src/ngram/` holds `PleTable` and the persistent 2-bit Clock `RowCache`; `src/vision/` holds the CUDA vision encoder and runtime FFmpeg/NVDEC loader).
- `serve/`: OpenAI- and Anthropic-compatible Python HTTP/SSE server (`--lazy` lifecycle, disk-cached CLI probes in `serve/config.py` and `serve/engine/vision.py`, per-request reasoning effort routing in `serve/handler.py`).
- `tools/windows_16gb_gate/` contains the Windows desktop launcher (`qwen-gate.cs` plus `desktop.cs`), the optional local Qwen workflow and the legacy MSI4 adapter.

### Rules for Code Changes
1. **Design and read first.** Read surrounding code and existing docs in `docs/` before changing behavior or stating facts about the engine.
2. **Test on a side port and check quality + numbers.** Never overwrite a user's live server without approval. Verify greedy output parity (or KLD on numeric changes), load time, RAM working set, and run-to-run variance (use ABBA ordering for speed claims), and flag any anomalous numbers with their cause.
3. **Clean git hygiene.** Use plain commit messages (`area: what changed`), make new commits (no `--amend` or force-push), never commit personal paths/secrets/binaries, and never push to any remote without the user's explicit approval.
