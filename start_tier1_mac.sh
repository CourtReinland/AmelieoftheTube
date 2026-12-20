#!/usr/bin/env bash
# One-command launcher for Amelie of the Tube on macOS (all models & data on this drive)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"

export OLLAMA_MODELS="$ROOT/models/ollama"
export OLLAMA_FLASH_ATTENTION=1
export OLLAMA_KV_CACHE_TYPE=q8_0
export OLLAMA_MAX_LOADED_MODELS=1
export HF_HOME="$ROOT/models/hf"

mkdir -p "$OLLAMA_MODELS" "$HF_HOME" "$ROOT/logs"

echo "[Amelie] Root: $ROOT"
echo "[Amelie] OLLAMA_MODELS=$OLLAMA_MODELS"

if ! curl -sf http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
  echo "[Amelie] Starting Ollama..."
  /opt/homebrew/opt/ollama/bin/ollama serve >"$ROOT/logs/ollama.log" 2>&1 &
  sleep 2
fi

echo "[Amelie] Starting Tier 1 TTS (:8002)..."
"$ROOT/envs/brain/bin/python" "$ROOT/servers/tier1-tts/server.py" --host 127.0.0.1 --port 8002 --engine auto >"$ROOT/logs/tier1-tts.log" 2>&1 &

echo "[Amelie] Starting Tier 1 Sensor Bridge (:8016)..."
"$ROOT/envs/brain/bin/python" "$ROOT/servers/openamika-tube-sensors/server.py" --host 127.0.0.1 --port 8016 --simulate --brain-url http://127.0.0.1:5201 >"$ROOT/logs/tube-sensors.log" 2>&1 &

echo "[Amelie] Starting Tier 1 Stage Gateway (:53000)..."
"$ROOT/envs/brain/bin/python" "$ROOT/servers/tier1-gateway/server.py" --host 127.0.0.1 --port 53000 --model gemma3:4b >"$ROOT/logs/tier1-gateway.log" 2>&1 &

echo "[Amelie] Starting Tier 1 Voice Activation Daemon (:8017)..."
"$ROOT/envs/brain/bin/python" "$ROOT/servers/tier1-voice/server.py" --host 127.0.0.1 --port 8017 --gateway-url http://127.0.0.1:53000 >"$ROOT/logs/tier1-voice.log" 2>&1 &

echo "[Amelie] Starting Amelie Brain (:5201)..."
cd "$ROOT/brain"
exec "$ROOT/envs/brain/bin/python" webui.py
