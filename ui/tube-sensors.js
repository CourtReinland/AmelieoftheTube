/* Amelie of the Tube — Tier 1 Sensor WebSocket Client
 * Connects to servers/openamika-tube-sensors (/ws/gaze) when running in Tube mode
 * (?tube=1 / ?mode=tube) or when ?sensors=<port> is explicitly passed.
 * Drives smooth Live2D eye/head gaze tracking and nighttime Pepper's Ghost dimming.
 */
(function () {
  "use strict";

  const params = new URLSearchParams(location.search);
  const isTube = params.has("tube") || params.get("mode") === "tube";
  const sensorParam = params.get("sensors");
  if (!isTube && !sensorParam) return;
  if (sensorParam === "0" || sensorParam === "off") return;

  const port = /^\d+$/.test(sensorParam || "") ? sensorParam : "8016";
  const host = params.get("sensors_host") || location.hostname || "127.0.0.1";
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  const wsUrl = `${proto}//${host}:${port}/ws/gaze`;

  let ws = null;
  let retryMs = 1500;
  let lastBrightness = null;

  function applyBrightness(b) {
    const val = Math.max(0.15, Math.min(1.0, Number(b) || 1.0));
    if (lastBrightness !== null && Math.abs(val - lastBrightness) < 0.01) return;
    lastBrightness = val;
    const canvas = document.getElementById("stageCanvas");
    if (canvas) {
      canvas.style.filter = val < 0.99 ? `brightness(${val.toFixed(3)})` : "";
    }
  }

  function connect() {
    try {
      ws = new WebSocket(wsUrl);
    } catch (_) {
      scheduleReconnect();
      return;
    }

    ws.onopen = () => {
      retryMs = 1500;
    };

    ws.onmessage = (ev) => {
      let msg;
      try { msg = JSON.parse(ev.data); } catch (_) { return; }
      const avatar = window.OpenAmikaAvatar;
      if (avatar && avatar.hasModel) {
        if (msg.present) {
          avatar.setGaze(msg.gaze_x, msg.gaze_y);
        } else {
          avatar.releaseGaze();
        }
      }
      if (typeof msg.brightness === "number") {
        applyBrightness(msg.brightness);
      }
    };

    ws.onclose = () => scheduleReconnect();
    ws.onerror = () => {
      try { ws.close(); } catch (_) {}
    };
  }

  function scheduleReconnect() {
    setTimeout(connect, retryMs);
    retryMs = Math.min(10000, Math.round(retryMs * 1.5));
  }

  connect();
})();
