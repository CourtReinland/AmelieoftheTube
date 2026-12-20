# Tier 1 Voice Activation & STT Daemon (`servers/tier1-voice`)

Lightweight wake-word gate (`"Hey Amelie"` / `"Amelie"` + 25s active conversation window) and optional hardware mic RMS-VAD loop for RK3588 / Raspberry Pi 5 / macOS.

## Quick Run
```bash
envs/brain/bin/python servers/tier1-voice/server.py --port 8017 --gateway-url http://127.0.0.1:53000
```

## Hardware Mic Mode (Edge SBC with `sounddevice` + `whisper-cli`)
```bash
envs/brain/bin/python servers/tier1-voice/server.py \
  --port 8017 --mic --stt-engine whisper-cli --whisper-model models/ggml-tiny.en.bin
```

## Browser Hands-Free Mode (macOS / Chrome / Safari)
Open `http://127.0.0.1:53000/?voice=1` (or `/?tube=1&voice=1&subtitles=1`).
Click once to unlock audio, then say **"Hey Amelie, how's it looking inside the Tube?"** — `ui/tube-voice.js` uses the browser's SpeechRecognition API, routes through `tier1-voice` (`:8017`) for wake-word gating, and streams Amelie's spoken reply + Live2D lip-sync!
