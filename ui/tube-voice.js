/* Amelie of the Tube — Tier 1 Hands-Free Voice Activation (Browser Bridge)
 * Uses the browser's Web Speech API (Chrome/Safari/Edge) to listen continuously,
 * routes recognized speech through servers/tier1-voice (:8017) for "Hey Amelie"
 * wake-word gating + 25s active conversation window, and automatically connects
 * a lightweight /ws/dialog listener in Tube mode so Amelie speaks & lip-syncs
 * even without clicking the Power button.
 *
 * Enable via ?voice=1 (or ?tube=1&voice=1&subtitles=1) or click the "Hey Amelie" badge.
 */
(function () {
  "use strict";

  const params = new URLSearchParams(location.search);
  const isTube = params.has("tube") || params.get("mode") === "tube";
  const autoVoice = params.get("voice") === "1" || params.get("voice") === "on";
  const voicePort = /^\d+$/.test(params.get("voice_port") || "") ? params.get("voice_port") : "8017";
  const voiceHost = params.get("voice_host") || location.hostname || "127.0.0.1";
  const voiceApi = `${location.protocol}//${voiceHost}:${voicePort}/api/voice/text`;

  const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
  let rec = null;
  let listening = false;
  let speakingNow = false;
  let tubeWs = null;

  // In chromeless Tube mode, keep a direct /ws/dialog link alive so voice utterances
  // play immediately through OpenAmikaAvatar.playChunk with lip-sync and subtitles.
  function ensureTubeDialogSocket() {
    if (!isTube || tubeWs) return;
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(`${proto}//${location.host}/ws/dialog?tube=1`);
    tubeWs = ws;
    ws.onmessage = (ev) => {
      let msg;
      try { msg = JSON.parse(ev.data); } catch (_) { return; }
      if (msg.type === "tts_audio" && msg.audio_b64 && window.OpenAmikaAvatar) {
        speakingNow = true;
        window.OpenAmikaAvatar.ensureAudio && window.OpenAmikaAvatar.ensureAudio();
        window.OpenAmikaAvatar.playChunk(msg.audio_b64, msg.emotion || null, msg.pause_after || 0, {
          text: msg.text || "",
        });
        const bubble = document.getElementById("bubbleHer");
        if (bubble && msg.text) {
          const t = bubble.querySelector(".text");
          if (t) t.textContent = msg.text;
          bubble.classList.add("show");
        }
        setTimeout(() => { speakingNow = false; }, Math.max(800, (Number(msg.duration) || 1.5) * 1000 + 350));
      }
    };
    ws.onclose = () => {
      tubeWs = null;
      setTimeout(ensureTubeDialogSocket, 2000);
    };
  }

  async function submitTranscript(text) {
    if (!text || speakingNow) return;
    try {
      const r = await fetch(voiceApi, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text, source: "browser" }),
      });
      if (r.ok) {
        const res = await r.json();
        updateBadge(res.accepted ? "Listening (active)" : 'Say "Hey Amelie"');
        return;
      }
    } catch (_) {}

    // Fallback if :8017 isn't running: simple client-side wake check -> /api/voice/utterance
    if (/\b(amelie|ameli|emily)\b/i.test(text)) {
      fetch("/api/voice/utterance", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text, source: "browser-fallback" }),
      }).catch(() => {});
    }
  }

  let badge = null;
  function updateBadge(label) {
    if (!badge) return;
    badge.textContent = label;
  }

  function startListening() {
    if (listening || !SpeechRec) return;
    if (window.OpenAmikaAvatar && window.OpenAmikaAvatar.ensureAudio) {
      window.OpenAmikaAvatar.ensureAudio();
    }
    ensureTubeDialogSocket();
    rec = new SpeechRec();
    rec.continuous = true;
    rec.interimResults = false;
    rec.lang = "en-US";

    rec.onresult = (ev) => {
      for (let i = ev.resultIndex; i < ev.results.length; i++) {
        if (ev.results[i].isFinal) {
          const transcript = (ev.results[i][0] && ev.results[i][0].transcript || "").trim();
          if (transcript) submitTranscript(transcript);
        }
      }
    };
    rec.onerror = () => {};
    rec.onend = () => {
      if (listening) {
        try { rec.start(); } catch (_) {}
      }
    };

    try {
      rec.start();
      listening = true;
      updateBadge('Voice On · Say "Hey Amelie"');
    } catch (_) {}
  }

  function stopListening() {
    listening = false;
    if (rec) {
      try { rec.stop(); } catch (_) {}
      rec = null;
    }
    updateBadge("Enable Voice Activation");
  }

  // Create a subtle toggle button on the standard stage (hidden in pure Tube mode)
  if (!isTube && SpeechRec) {
    badge = document.createElement("button");
    badge.type = "button";
    badge.textContent = "Enable Voice Activation";
    badge.style.cssText =
      "position:fixed;right:16px;bottom:16px;z-index:10000;padding:8px 14px;border-radius:999px;" +
      "border:1px solid rgba(216,180,226,.45);background:rgba(14,10,18,.82);color:#f3e8ff;" +
      "font:500 13px/1 system-ui,sans-serif;cursor:pointer;backdrop-filter:blur(8px);";
    badge.addEventListener("click", () => (listening ? stopListening() : startListening()));
    document.addEventListener("DOMContentLoaded", () => document.body.appendChild(badge));
  }

  if (isTube) {
    ensureTubeDialogSocket();
  }
  if (autoVoice) {
    // Browsers require a user gesture to unlock audio/mic; start immediately if allowed,
    // otherwise arm on first click/tap anywhere on the stage.
    document.addEventListener("DOMContentLoaded", () => {
      startListening();
      if (!listening) {
        const arm = () => {
          startListening();
          window.removeEventListener("pointerdown", arm);
        };
        window.addEventListener("pointerdown", arm, { once: true });
      }
    });
  }
})();
