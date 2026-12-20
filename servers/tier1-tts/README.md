# Tier 1 Lightweight TTS Server (`servers/tier1-tts`)

Drop-in replacement for OpenAmika's 2.5 GB GPU GPT-SoVITS server, built for **Tier 1 Edge SBCs** (RK3588 / Raspberry Pi 5) and zero-download Mac prototyping.

## Supported Engines (`--engine`)
1. `kokoro` — `kokoro-onnx` (~80 MB ONNX, recommended for production English on ARM/x86 CPU). Set `KOKORO_MODEL` and `KOKORO_VOICES` (or pass `--kokoro-model` / `--kokoro-voices`).
2. `piper` — `piper` CLI (~60 MB ONNX). Set `PIPER_MODEL` (or pass `--piper-model`).
3. `say` — macOS built-in `say` (auto-selected on macOS when Kokoro/Piper models aren't present).
4. `espeak` — Linux `espeak-ng` fallback.
5. `silence` — Silent valid WAV for headless CI tests.

## Quick Run
```bash
envs/brain/bin/python servers/tier1-tts/server.py --port 8002
```
Health check: `curl http://127.0.0.1:8002/ping` → `ok`
