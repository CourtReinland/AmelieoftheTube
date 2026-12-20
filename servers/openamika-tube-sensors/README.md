# Tier 1 Sensor Bridge (`servers/openamika-tube-sensors`)

Reads real-time presence & `(x, y)` coordinates from an **HLK-LD2450** 24 GHz mmWave radar (or runs in `--simulate` mode on your Mac/PC) and streams normalized Live2D gaze + auto-dimming brightness over WebSocket to the Tube UI.

## Quick Run (Simulator on Mac/PC)
```bash
envs/brain/bin/python servers/openamika-tube-sensors/server.py --port 8016 --simulate
```

## Hardware Run (RK3588 / Raspberry Pi 5 UART)
```bash
# Requires pyserial: pip install pyserial
envs/brain/bin/python servers/openamika-tube-sensors/server.py \
  --port 8016 --serial /dev/ttyAMA0 --brain-url http://127.0.0.1:5202
```

## Endpoints
- `GET /health` / `GET /api/state` — current radar & brightness JSON
- `WS /ws/gaze` — 15 Hz stream consumed by `ui/use.js` in Tube mode (`?tube=1&sensors=8016`)
- `POST /api/simulate` — inject manual test position or room lux, e.g.:
  ```bash
  curl -X POST http://127.0.0.1:8016/api/simulate \
    -H "Content-Type: application/json" \
    -d '{"present": true, "x_mm": -450, "y_mm": 1100, "lux": 15}'
  ```
