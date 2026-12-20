# Tier 1 Edge Hardware & Pepper's Ghost Tube Blueprint (< $500 Retail)

This repo (`CourtReinland/AmelieoftheTube`) adapts **OpenAmika** for a standalone, all-local companion living inside a 45° Pepper's Ghost glass cylinder.

## 1. Target Hardware BOM (Est. $135–$175)

| Subsystem | Recommended Part | Est. BOM | Notes |
|---|---|---|---|
| **Compute SBC** | **RK3588 (16 GB RAM, 6 TOPS NPU)** (Radxa Rock 5B / Orange Pi 5 Plus) *or* **Raspberry Pi 5 (8 GB) + Hailo-10H** | $80–$110 | Runs Linux ARM64, Chromium WebGL kiosk for Live2D, local 3B–4B LLM, lightweight TTS/STT/embeddings |
| **Display & Optics** | 7"–8" high-contrast OLED panel + 45° AR-coated acrylic/glass beam-splitter inside a smoked acrylic cylinder | $35–$55 | Pure `#000000` OLED blacks become completely invisible in Pepper's Ghost reflection |
| **Presence & Gaze** | **HLK-LD2450** 24 GHz mmWave radar (UART) | $4–$6 | Tracks stationary presence + `(x, y)` coordinates up to 6 m to drive Live2D eye/head gaze and proactive greetings without a camera |
| **Voice / Audio** | Far-field 2-mic/4-mic array with hardware AEC (**XMOS XVF3800** / ReSpeaker) + 3W–5W base speaker | $12–$20 | Hardware AEC prevents Amelie's own voice from triggering false barge-in |
| **Ambient Sensing** | **VEML7700** (lux) + **BME280** (temp/humidity) over I2C | $2–$3 | Auto-dims the tube at night so the glass disappears in the dark |

## 2. Tier 1 Edge Model Stack (Fitting in 8–16 GB RAM, No Cloud Required)

| Role | Upstream Desktop Default | Tier 1 Edge Replacement | Footprint |
|---|---|---|---|
| **Brain LLM** (Surface/Deep/Reflection) | `gemma4:26b` (~16 GB) | **Qwen3-4B** or **Gemma-3-4B** (Q4_K_M via `llama.cpp` / Ollama / RKLLM) | ~2.5–3.0 GB |
| **Embeddings** (`embed_server.py`) | `BAAI/bge-m3` (~2.3 GB) | **`BAAI/bge-small-en-v1.5`** or **`all-MiniLM-L6-v2`** (384-dim, CPU) | ~90–130 MB |
| **TTS** (Socket.IO `:8002`) | GPT-SoVITS (~2.5 GB VRAM) | **Kokoro-82M** or **Piper** wrapped in OpenAmika's `tts_request_gateway` contract | ~80–150 MB |
| **STT + Wake Word** | SenseVoiceSmall GPU | **Sherpa-ONNX (SenseVoice int8)** + **openWakeWord** (CPU) | ~200 MB |
| **Avatar** | Live2D Cubism (`ui/live2d-engine.js`) | Same Live2D Cubism renderer in Chromium kiosk (WebGL) | <150 MB |

## 3. Pepper's Ghost Tube Kiosk Mode

Open the stage URL in fullscreen kiosk mode with query flags:

- Standard pure-black tube mode:
  `http://127.0.0.1:53000/?tube=1`
- 45° Pepper's Ghost reflection (horizontally mirrored):
  `http://127.0.0.1:53000/?tube=1&mirror=1`
- Top-mounted upside-down OLED panel:
  `http://127.0.0.1:53000/?tube=1&mirror=1&flip=v`
- Show subtitles while testing:
  `http://127.0.0.1:53000/?tube=1&mirror=1&subtitles=1`
