# Third-party notices

OpenAmika's own code is MIT (`LICENSE`). These components are bundled in, or fetched by, this repository and
keep their own licenses.

## Bundled in this repository

| Component | Where | License |
|---|---|---|
| SenseVoice model code (FunAudioLLM / FunASR) | `speech/model.py`, `speech/utils/ctc_alignment.py` | MIT, see `speech/LICENSE-SenseVoice` |
| PixiJS 6.5.8 (legacy build) | `ui/vendor/pixi-legacy.min.js` | MIT, (c) 2013-2018 Mathew Groves, Chad Engler |
| pixi-live2d-display 0.4.0 (Cubism 4 build) | `ui/vendor/cubism4.min.js` | MIT, (c) 2020 guansss |
| Live2D Cubism Core for Web | `ui/vendor/live2dcubismcore.min.js` | **Live2D Proprietary Software License Agreement** (the file is marked "Redistributable Code"), (c) Live2D Inc. Not MIT. |
| Fonts Fraunces, Rajdhani and Plus Jakarta Sans (the WOFF2 files Google Fonts serves) | `ui/fonts/fraunces/`, `ui/fonts/rajdhani/`, `ui/fonts/plus-jakarta-sans/` | SIL Open Font License 1.1, (c) 2020 The Fraunces Project Authors, (c) 2014 Indian Type Foundry, (c) 2020 The Plus Jakarta Sans Project Authors; the license is `OFL.txt` in each folder |
| Font Noto Serif JP (the Google Fonts files that hold the pages' Japanese labels) | `ui/fonts/noto-serif-jp/` | SIL Open Font License 1.1, (c) 2017-2024 Adobe; `ui/fonts/noto-serif-jp/OFL.txt` |

The Live2D Cubism Core terms: https://www.live2d.com/eula/live2d-proprietary-software-license-agreement_en.html.
If you publish your own app or content built with the Cubism SDK, read Live2D's SDK release license
(https://www.live2d.com/en/sdk/license/) first; whether it applies depends on who you are and what you publish.

## Downloaded at setup or run time (not in this repository)

| What | Fetched by | License |
|---|---|---|
| SenseVoiceSmall model files (`iic/SenseVoiceSmall`) | `scripts/download_sensevoice.py` → `speech/models/` | FunASR Model Open Source License Agreement |
| Silero VAD | `pip install silero-vad` (speech env) | MIT |
| FunASR, ModelScope | pip (speech env) | MIT / Apache-2.0 |
| discord.py (Discord in "Text her") | pip (speech env, `speech/requirements.txt`) | MIT, (c) 2015-present Rapptz |
| BAAI/bge-m3 (memory embeddings) | `brain/embed_server.py`, Hugging Face cache | MIT |
| Qwen/Qwen3-VL-2B-Instruct, Qwen3-VL-4B-Instruct (optional vision) | `vision/vlm_service.py`, Hugging Face cache | Apache-2.0 |
| Qwen/Qwen2.5-VL-3B-Instruct (optional vision) | same | Qwen Research License (non-commercial); check the model card |
| HuggingFaceTB/SmolVLM2 (optional vision) | same | Apache-2.0 |
| Any LLM you pick (OpenRouter, Alibaba Model Studio, Ollama, a decision server of your own for "Text her") | at run time | the provider's / model's own terms |
| pywebview (her desktop pet window, Windows and Linux) | the Use page's **Install and open**, or `pip install -r brain/requirements-pet.txt` (brain env) | BSD-3-Clause |
| pythonnet (Windows, pulled in by pywebview) | same | MIT |
| PyQt6 and PyQt6-WebEngine (her desktop pet window on Linux) | same, Linux only | GPL-3.0-only (or Riverbank Computing's commercial license) |
| PyQt6-Qt6 and PyQt6-WebEngine-Qt6 (the Qt 6 and Qt WebEngine libraries that PyQt6 brings, with Chromium inside Qt WebEngine) | same, Linux only | LGPL-3.0 (Qt); Chromium and the components it bundles keep their own licenses, listed in Qt WebEngine's documentation |
| QtPy | same, Linux only | MIT |
| What pip installs with those (their own dependencies): bottle, proxy_tools and typing_extensions (pywebview); PyQt6-sip (PyQt6); packaging (QtPy); clr_loader, cffi and pycparser (pythonnet, Windows) | same | each under its own license, as its PyPI page names it (`python -m pip show <name>` in `envs/brain`); this table names the licenses of the packages above only |

Model licenses can change; the model card on Hugging Face (or ModelScope) is authoritative.

The desktop pet's packages are not in this repository and no setup installs them. They are downloaded from PyPI into
her brain environment (`envs/brain`) on the user's own computer only when that user presses **Install and open** or
runs the pip line, and `pet.py` uses them there. OpenAmika's own code stays MIT. Whoever redistributes OpenAmika
together with these packages (for example a bundle that ships `envs/brain` with them installed) passes them on, and
their licenses apply to that copy: GPL-3.0 for PyQt6 and PyQt6-WebEngine, LGPL-3.0 for the Qt libraries. This
paragraph names the licenses; it is not legal advice.

## Not included

- Amika's Live2D model, her voice and the paper doll that stands in for her helpers are not in this
  repository: `scripts/setup_tts.py` downloads them from the Hugging Face repository `MekaHime/MekaHime_Amika`
  after you accept their license, (c) MekaHime Inc., personal use only plus its creator rules (social media, fan
  merch up to US$1,000), 18+, no redistribution, no training other models on them. Any other Live2D model: see `avatar/models/README.md`.
- Hermes Agent and nanoMuse (task agents) are not part of OpenAmika either: you install them yourself under their
  own licenses (Hermes Agent: MIT; nanoMuse: GPL-3.0-or-later), and OpenAmika only talks to them over HTTP
  (`docs/TOOLS.md`).
- Her voice server's code is in `vendor/tts-engine/` (MIT). Upstream GPT-SoVITS and its pretrained models are
  downloaded by `scripts/setup_tts.py` under their own licenses (`vendor/tts-engine/THIRD_PARTY_NOTICES.md`).
