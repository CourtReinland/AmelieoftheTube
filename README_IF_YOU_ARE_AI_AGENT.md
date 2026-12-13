# OpenAmika — README for AI agents

You are an AI coding agent (Claude Code, Codex, Cursor, Gemini CLI or similar) asked to set up, run, debug or change
OpenAmika. This file is the operator's manual: who she is, every process and port, every model and where it comes
from, the exact setup sequence with its expected output, and how to read every failure. Humans read
[README.md](README.md). Everything below was checked against the code in this repository; if this file and the code
ever disagree, the code wins, and you should fix this file in the same change.

## 0. Hard rules

1. **Her assets are not yours to share.** Amika's voice (GPT-SoVITS weights + reference clips), her Live2D model, her
   art and the paper doll that stands in for her helpers (`live2d/Host`) come from the Hugging Face repository
   `MekaHime/MekaHime_Amika` and belong to MekaHime Inc. under a
   personal-use license: personal use only (plus its creator rules: social media with visible credit, fan merch up
   to US$1,000 as an individual), 18+, no redistribution or re-hosting, no training,
   fine-tuning or distilling of other models on them, visible credit to MekaHime when the person posts videos or
   streams with her. Never commit them, upload them, bake them into an image or a release, mirror them, or use them
   as training data. Installing them on the person's own machine with `scripts/setup_tts.py` is the intended use.
2. **The license is the person's decision.** `scripts/setup_tts.py` shows the terms and asks the person to type
   `yes`. Run it in the person's own terminal, or pass `--accept-voice-license` only after the person has read the
   terms (link below) and told you they accept. Never accept it on their behalf.
3. **IoT needs the person's acceptance, never yours.** Never accept the IoT safety statement for the person, never
   write an `iot_disclaimer` entry into `config/tools.json`, never set `services.mqtt` / `services.zigbee2mqtt`
   `enabled` or enable the `iot` MCP server on your own, and never connect heaters, locks, valves, alarms, medical,
   child- or pet-safety equipment or anything that can cause harm. The person accepts the statement in the dialog on
   the Tools page (§8).
4. **Secrets stay where they are.** `brain/.env` (OpenRouter and other API keys), `config/messengers.json` (bot
   tokens, and `discord.listen.never_say`: the person's name, handles, city and street, which the Setup page never
   shows back; never print it), `config/tools.json` (agent keys), `HF_TOKEN`, and the helpers' own files (Hermes's home
   `%LOCALAPPDATA%\hermes`: `.env`, `auth.json`, memories, sessions; nanoMuse's `Nanomuse\data`: `server_token`,
   `vault.*`, its databases and threads) are the person's. Never print them, never commit them,
   never put a token on a command line that ends up in a log (prefer environment variables). `.gitignore` already
   excludes every such file; never `git add -f` one.
5. **Never commit machine-local state**: `settings.json`, `envs/`, `logs/`, `memory_f/`, `brain/memories/`,
   `config/ollama.json`, `config/openai_compat.json`, `config/seed.json`, `config/voice_map.json`, `avatar/models/*` (except its README),
   `speech/models/*` (except `DOWNLOAD.md`), `vendor/tts-engine/*` (except `main.py`, `requirements-tts.txt`,
   `README.md`, `LICENSE`, `THIRD_PARTY_NOTICES.md`). After onboarding, `config/build_f.json` and
   `config/word_replace.json` hold the person's name and city: do not commit those changes to a public fork.
6. **Do not disturb a running stack.** Her default ports are 53000, 5202, 8011, 8002, 8014 and 5215, her helpers'
   8642 (Hermes Agent) and 8787 (nanoMuse) (§2); a port Windows reserved has been moved by the launcher (read
   `settings.json`, never assume the default). To inspect,
   use `launch.py --check` (starts nothing; while she runs, her own ports read `OK … held by this OpenAmika
   (running)`) and the health URLs; to experiment, use other ports. `launch.py` stops an earlier instance *of the
   same folder* when it starts ("grace"), so starting her twice restarts her.
7. **Keep the output contract.** `brain/po_contract.py` and `speech/po_contract.py` are identical
   (`tests/test_shipped_copies.py` compares them); the 69 emotion keys, the `我说：` / `我心想：` tokens and the SFX
   names are wired through both parsers, the voice adapter, the Live2D banks and the tests. The persona files in
   `brain/` and their shipped copies in `brain/defaults/` are identical in git (the same test, on git's index: the
   Setup page edits the working-tree copies on purpose).
8. **Keep CI green.** `python -B -m pytest tests -k "not live" -p no:cacheprovider -q` must pass. pytest's `-k`
   matches substrings of test, class and file names, so a test whose name merely contains `live` (`delivery`,
   `lives_in`) would silently never run in CI: keep that word out of test names (`tests/test_ci_filter.py` enforces
   it). Only a test that needs a running stack may carry it, named `test_live_*`; there are none today.
9. **Who can reach her is the person's decision.** Never add a user id to an allow list, set the person's Discord
   user id for them, switch on listening in server channels or joining in, open a channel to everyone
   (`discord.listen.public_enabled`, a place with `"hear": "humans"`, `unchecked`), let other bots talk to her there
   (`answer_bots`), switch on `remember` for a channel, empty or shorten `never_say`, switch the post check off, or
   point an advisor address at a host the person did not name (`advisor_remote`). Never ask her to forget a person
   (Setup → Danger zone → **Forget one person**, `POST /api/build_f/forget`) unless the person names the account.

## 1. Who Amika is

- **Amika** (桜井美香, Sakurai Mika), MekaHime's AI companion: an 18-year-old who grew up in Kyoto as the heir of a
  shrine family and, tired of a life where every step was arranged, moved to **the person's city** to live with
  **them** as roommates (rent-free; her side of the deal is being the best company she can). The persona is written
  for a young man a little older than her (the Chinese prompts say 他). When he eats she teases him with one fixed
  English line, "You Holy Big Fat Ass", in every language: a running joke of her fans, kept on purpose.
- **Languages**: she answers in the language the person speaks (English, Japanese or Chinese); "say it in Japanese"
  switches for one turn. Her prompts are Chinese on purpose and her inner thoughts (`我心想：`) stay Chinese.
- **Three tiers, three LLM roles** (plus a fourth for memory), each with its own template, hot-reloaded on save:

  | role | template | what it does |
  |---|---|---|
  | `surface` | `brain/表层.txt` | the instant reflex (~0.5 s): exactly four lines `status:` / `tone:` / `mode:` / `reply:` |
  | `deep` | `brain/例子.txt` | her real reply: `[register_emotion]"spoken sentence"` runs, then `我心想：` inner thoughts; `【想想】` asks the reflection tier |
  | `reflection` | `brain/思考.txt` | a background coach between turns: `<提示>` hint, `<计划>` plan, `<开口>` makes her speak first |
  | `memory_write` | (in code) | extracts quoted facts from each protected turn into her evidence memory |

  A reply she speaks (the stage with her voice on) is asked for about four sentences unless the person asks for a
  story or for more: `webui.VOICE_REPLY_NOTE` opens the deep's per-turn instruction (`{deep_instruction}`, after the
  cached prefix; prompt only, nothing cuts her reply). Text (Discord / Telegram, or the page with her voice off: the
  gateway sends `"voice": false`) keeps the long form. Her remark on a silence (the idle reflection, `<开口>`) waits
  until her voice has stopped: the stage's `speech_done` starts the clock (`webui._voice_stopped`), never the end of
  her text; `silence_remarks` in `config/build_f.json` (`normal` 30 s, `rare` 90 s, `off`).
  She is kept from saying a line twice (`brain/po_contract.py`; `repeat_filter` in `config/build_f.json`, Setup →
  You & Amika → "Skip what she just said", on unless it is `false`): her real reply loses an opening that only
  rewords her quick line (as similar as `REPEAT_SIMILARITY` 0.75, adding no word of its own and dropping no negation),
  and a line she starts herself is checked against her last 3 turns that said something (`webui._unrepeated`): it
  streams once its opening is new, else it is held to its end and posted without the repeat, or not at all, and then
  she stays quiet until a turn of his company arrives (`webui._idle_held`, cleared by any message of audience
  `owner`: the person, a friend in his server's channel, any DM while no owner is known, Telegram). With the filter
  off only her quick line said again word for word is cut, as before. A reply in labelled sections (`Speech:`,
  `说的话：`) or as JSON is read in contract shape either way (`po_contract.extract_deep`: the sections through
  `section_label`, the JSON through `normalize_deep_raw`); `scripts/scan_repeats.py` shows what the rules change in a
  copy of her history.

- **Her day**: `brain/scenes.json` → `deep.daily_context` holds, per time slot of a weekday and a weekend, five
  possibilities; the brain picks one per day and slot, seeded by the date. `deep.current_scene` is where she is when
  the person talks to her on the stage; `deep.text_scene` is where she is when a message arrives from Discord or
  Telegram. `surface.context` is the surface tier's one-page summary. A Discord turn carries an `origin` (who wrote
  it, by account id, and its audience: `brain/f_origin.py`, [brain/PROTOCOL.md](brain/PROTOCOL.md)). A turn outside
  the person's company (a channel open to everyone, a guest's DM, a companion bot in a server channel) sees only its
  own audience's history and memories, gets no tools block, no clock and no daily context (`webui.ROOM_SCENE`), and
  her persona fills `{user_name}` and `{city}` with 他 and 这座城市 there (`ROOM_USER_NAME`, `ROOM_CITY`).
- **Identity tokens**: `{user_name}` and `{city}` anywhere in the templates and scenes are filled from
  `config/build_f.json` (`user_name`, `city`; also `persona_name`, `timezone` = her clock, `onboarded`). The first-run
  wizard on the Use page writes them. The shipped values are neutral (`"User"`, `""`, `false`); a test enforces it.
- **Shipped copies**: `brain/defaults/` holds `scenes.json`, `例子.txt`, `表层.txt`, `思考.txt` exactly as shipped;
  Setup → Danger zone → *Reset everything* restores them. Read [docs/PERSONALITY.md](docs/PERSONALITY.md) before
  editing her (the 你/我 voice rule, which blocks are contract-checked).
- **Emotion keys (the V2 vocabulary, 69 keys = register × emotion)**, defined in `po_contract.py`
  (`REGISTERS`, `EMOTION_SETS`); every spoken sentence carries one, and it drives her voice, her face and her motion:
  - `polite_` (11): neutral smile happy caring sad worried cold angry embarrassed surprise fear
  - `casual_` (19): neutral smile happy very_happy playful laughing relieved shy embarrassed mumbling jealous caring
    surprise angry frustrated sad tired fear worried
  - `serious_` (11): neutral cold disappointed surprise angry very_angry protective worried anxious sad fear
  - `intimate_` (18): neutral happy very_happy smile playful shy very_shy caring very_caring jealous mumbling relieved
    tearful sad very_sad sleepy tired worried
  - `whisper_` (10): neutral happy smile caring relieved shy sad worried tearful sleepy
- **Voice tags (the V1 vocabulary)**: her voice speaks 69 tags written `【happy2】` (the 67 `V1_IDS` in
  `speech/voice_adapter.py` plus `happy4` and `sad4`), each with a recorded reference clip.
  `speech/voice_adapter.py` maps each V2 key to a V1 tag at the TTS seam (on by default; `config/voice_map.json`
  holds edits made on Setup → Voice); the browser and the avatar always get the V2 key, so face and voice agree.
- **Sound effects**: nine closed names (`Laugh`, `Can_t_help_laughing`, `Soft_hmph`, `Sigh`, `Deep_breath`, `Yawn`,
  `Sniff`, `Light_cough`, `Throat_clear`) written `【Sigh】`. No SFX audio ships; the tags are parsed and stripped.
  With `sfx_emoji` (`config/messengers.json`, Setup → Text her → "Her sounds as emoji") seven of them arrive as an
  emoji in a Discord or Telegram message (`messengers/core.py` `SFX_EMOJI`).
- **Her body**: `avatar/models/Amika/AmikaV4.model3.json` (Cubism) with 142 motions and 25 expressions;
  `avatar/models/Amika/banks.json` maps each of the 69 keys to expressions and motions (Setup → Avatar edits it);
  keys without an entry use motions named after them (`casual_happy.motion3.json`, `casual_happy.2.motion3.json`).

## 2. Architecture: processes, ports, environments

`launch.py` (run by `Start_OpenAmika.bat` on Windows or `./start_openamika.sh` on Linux with the brain python) starts everything in one console, in this order:
the services in `settings.json` → `services` (her voice server; the smart-home ones only after the IoT statement is
accepted) and the agents in `config/tools.json` autostart entries (when its top-level `enabled` and the entry's
`enabled` are true), in parallel; then the core one by one, each
waiting for its health URL: embedder → brain → vision (when enabled) → speech → messengers. The browser opens when
speech answers (with `--pet`, her desktop pet window instead, Windows and Linux, §8.2). Ctrl+C (or `Stop_OpenAmika.bat` /
`./stop_openamika.sh`) stops
everything this launcher started. Every process binds 127.0.0.1.

| process | script | environment (Python 3.11) | port (setting) | health | talks to |
|---|---|---|---|---|---|
| launcher | `launch.py` | `envs/brain` | – | – | starts and watches the rest; writes `logs/` |
| speech gateway | `speech/api.py` (FastAPI) | `envs/speech` (torch 2.10.0 + torchaudio, CUDA 12.8) | 53000 (`chat_port`) | `GET /health` | the browser (pages, `WS /ws/dialog`), the brain (Socket.IO client, `HANE_URL`), the voice server (Socket.IO client, `tts_url`), vision (`GET /api/latest`; relays camera frames on `WS /ws/vlm_feed`), messengers (`GET /api/status`) |
| brain | `brain/webui.py` (Flask-SocketIO) | `envs/brain` (no torch) | 5202 (`brain_port`) | `GET /api/evo/health` | OpenRouter / Alibaba Model Studio / Ollama (LLM roles), the embedder (`POST /embed`), MCP servers (tools) |
| embedder | `brain/embed_server.py` | `envs/embed` (torch 2.10.0, sentence-transformers) | 8011 (`embedder.port`) | `GET /health` | – (BAAI/bge-m3, cut to 768 dims) |
| vision (her eyes) | `vision/vlm_service.py` | `envs/vision` (torch 2.10.0 + torchvision 0.25.0, transformers) | 8014 (`vision.port`) | `GET /api/health` | speech (`ws://127.0.0.1:53000/ws/vlm_feed`); only when `vision.enabled` |
| messengers | `messengers/service.py` | `envs/speech` (with discord.py) | 5215 (`messengers_port`) | `GET /health` | the brain (Socket.IO; `GET /api/evo/health` for its `features`; `POST /api/build_f/advise` for the `brain` advisor), Discord / Telegram, a decision server of the person's own when an advisor is `decide` |
| pet window (optional, Windows and Linux: `launch.py --pet`, or the Use page's **Desktop pet** button) | `pet.py` (pywebview: Microsoft Edge WebView2 on Windows, Qt6 WebEngine on Linux) | `envs/brain` + `brain/requirements-pet.txt` | – | its process (`logs/pet.log`) | speech (`/use?pet=1`, `WS /ws/dialog`), §8.2 |
| her voice server | `vendor/tts-engine/main.py` (aiohttp + Socket.IO, GPT-SoVITS v2ProPlus) | `vendor/tts-engine/.venv` (torch 2.9.1, CUDA 12.8) | 8002 (`tts_url`, `services.tts`) | `GET /ping` (`503 loading` for ~20 s, then `ok`) | – |
| Ollama (optional) | – | – | 11434 (`local_model_url`, Setup → Brain) | – | – |
| mosquitto / zigbee2mqtt (optional, IoT) | `IoT/` | – | 1883 / 8080 | – | the `iot` MCP server (`servers/openamika-iot`) |
| agents bridge (one per enabled helper) | `python -m openamika_agents hermes\|nanomuse`, cwd `servers/openamika-agents` | `envs/brain` (spawned by the brain over stdio; nothing to install) | – (MCP over stdio) | its `health` tool | its helper over HTTP |
| Hermes Agent (optional helper) | `%LOCALAPPDATA%\hermes\bin\hermes.exe gateway` (`config/tools.json` `autostart`) | its own (`%LOCALAPPDATA%\hermes`) | 8642 (`HERMES_URL`) | `GET /health` (no auth), `GET /health/detailed` (bearer `API_SERVER_KEY`) | OpenRouter (its own model) |
| nanoMuse (optional helper) | `Nanomuse\venv\Scripts\nanomuse.exe serve --config Nanomuse\data\config.toml` (`autostart`) | `Nanomuse\venv` (Python 3.11) | 8787 (`NANOMUSE_URL`) | `GET /api/health` (no auth), `GET /api/settings` (`llm_ready`, bearer = `<data_dir>/server_token`) | OpenRouter (its own model) |

The messengers service, the embedder, the vision service and her voice server (on a loopback address) answer only a
`Host` of `localhost`, `127.0.0.1` or `[::1]`, any port, else 400 (the messengers service also refuses any `Origin`,
and a POST without `X-Build-F-Action: messengers` and a JSON body: [docs/MESSENGERS.md](docs/MESSENGERS.md); the
embedder refuses any `Origin` with 403 and a `POST /embed` without `Content-Type: application/json` with 415, and
with `--host 0.0.0.0` answers any name and any request without an `Origin`; the voice server and the brain serve
Socket.IO over WebSocket only, so a client connects with `transports=["websocket"]`); the speech gateway's rule is §8
(**Phone**), the brain's `brain/f_local.py` (§3).

Environment variables `launch.py` passes to the core (from `settings.json`): `HANE_HOST`, `HANE_PORT`, `HANE_URL`
(the brain), `AMIKA_CHAT_URL`, `YUMEHA_HOST`, `YUMEHA_PORT` (speech), `YUMEHA_MODEL` (`speech/models`),
`YUMEHA_DEVICE` (`speech_device`), `AMIKA_LOCAL_MODEL_URL`, `AMIKA_TTS_URL`, `AMIKA_TTS_CHARACTER`,
`AMIKA_MESSENGERS_PORT` / `AMIKA_MESSENGERS_URL` (`messengers_port`), `AMIKA_EMBEDDING_URL` (with an `embedder`
block), `AMIKA_VLM_URL` (with vision on). Speech also reads `OPENAMIKA_ALLOWED_HOSTS` from the environment the
launcher was started in (not from `settings.json`): more `Host` names it answers under (§8, **Phone**).

**A voice turn**: mic PCM (browser) → `WS /ws/dialog` → Silero VAD + SenseVoiceSmall STT (speech) → brain
`message` → surface four-liner (spoken at once) → deep stream → `speech/hane_parser.py`
splits `[emotion]"sentence"` runs → one TTS request per sentence (`tts_request_gateway`, text `【happy2】.sentence`,
after the `llm_to_tts` word map and `speech/tts_text.py`: shouting lower-cased, dashes → commas, ellipses → full
stops; voice adapter applied) → `tts_audio {audio_b64, emotion, pause_after}` to the browser → `ui/live2d-engine.js` plays the
audio and fires the expression and motion at playback start → `tts_playing` / `tts_finished` acks drive barge-in →
the memory writer archives the turn; reflection may open the next turn. With tools on, the post-speech clerk runs
once the turn's text is final and hands a helper only what she agreed to (§8.1). Diagrams: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
and the interactive map at `/flow`. Socket protocol: [brain/PROTOCOL.md](brain/PROTOCOL.md). Voice contract:
[docs/TTS.md](docs/TTS.md).

## 3. Repository map

| path | role |
|---|---|
| `launch.py` | the launcher: grace cleanup of an earlier instance of this folder, a reserved port moved (`move_reserved_ports`), pre-flight (`--check`), start order, the one-console dashboard (a core row that is not up says why: `start_failure`), Ctrl+C stops all; `--wipe-memory [--force]`, `--diagnose`; writes `logs/preflight.json`, `logs/instance.json`, `logs/launcher.log`, `logs/diagnose-*.zip` (and `settings.json` when a port moved, the old one in `settings.json.bak`) |
| `Update_OpenAmika.bat` (`scripts/update_openamika.ps1`) / `update_openamika.sh` | update a git clone in place (Windows / Linux): refuses while she runs, zips her memory and settings into `backups/update-<yyyyMMdd-HHmm>.zip`, `git stash` / `pull --ff-only` / `stash pop` (a conflict keeps the person's version), then the setups' checks and, when something changed, the setups (§5.7) |
| `Start_OpenAmika.bat` / `Stop_OpenAmika.bat` (`Stop_OpenAmika.ps1`) and `start_openamika.sh` / `stop_openamika.sh` | start (reads `brain_python` from `settings.json`, fallback `envs/brain/bin/python` on Linux; Windows `.bat` sets `OPENAMIKA_PAUSE_ON_ERROR=1`, so a launcher that fails keeps its window open and names `logs\launcher.log`; Linux `./start_openamika.sh` sets `OPENAMIKA_PAUSE_ON_ERROR=0` and forwards args to `launch.py`) / stop exactly what this folder started (Windows: by script path, `logs/instance.json`, and a launcher that this folder's brain python runs as a relative `launch.py`; `.bat` ends with `pause`, so from a terminal without a console use `powershell -NoProfile -ExecutionPolicy Bypass -File Stop_OpenAmika.ps1`; Linux: `./stop_openamika.sh` delegates to `launch.py --stop`, and `--check` delegates to `launch.py --is-running`, exiting 0 when stopped, 1 when running, or 2 on error, run with the `brain_python` of `settings.json`, else `envs/brain/bin/python`, else any Python 3.9+, found with `scripts/setup_linux.sh`'s helpers (in a folder where that file is missing or damaged the stop says so and takes the first of `envs/brain/bin/python`, `python3` and `python` that is 3.9+; start and update stop there); each `.sh` finds its folder through a link to it, and started with `sh` (dash, or bash in POSIX mode) hands over to bash; on Linux `brain/.env` and `config/tools.json` are written readable by her user only, 0600) |
| `pet.py`, `Start_OpenAmika_Pet.bat`, `start_openamika_pet.sh`, `brain/requirements-pet.txt`, `speech/pet_window.py` | her desktop pet window (Windows and Linux, §8.2): `launch.py --pet` (what `Start_OpenAmika_Pet.bat` and `start_openamika_pet.sh` run) opens it instead of the browser; the Use page's **Desktop pet** button opens it from the page (`speech/pet_window.py` is the gateway's side of that button: standard library only, using named Windows events on Windows and Unix sockets in a 0700 folder of her user on Linux); `brain/requirements-pet.txt` lists the optional pywebview (and Qt6 WebEngine on Linux) packages it needs |
| `Tailscale_Serve_OpenAmika.bat` | maps `https://<machine>.<tailnet>.ts.net:8447/` to the speech port with Tailscale Serve (`off` removes it); refuses to when `chat_port` is 8447 too, since the gateway answers her Tailscale name only on another port than its own (Windows only; on Linux run its `tailscale serve --bg --https=8447 http://127.0.0.1:53000` line yourself) |
| `scripts/setup_windows.ps1` / `scripts/setup_linux.sh` | platform entry points: find Python 3.11, else 3.12 (`py -3.11`, `python3.11`, `python`, then 3.12 on Windows; on Linux, tries all 3.11 sources — `python3.11`, `python3`, `python`, `uv` (on PATH, else where uv's installer puts it: `$XDG_BIN_HOME`, `~/.local/bin`, `~/.cargo/bin`, which the terminal that ran the installer does not have on PATH yet), `pyenv`, `mise` — before falling back to 3.12, while `--check`/`--help`/`--python` work with any stdlib Python 3.9+ without needing ambient 3.11/3.12), pass the caller's folder and shell on (`OPENAMIKA_CALLER_DIR`, `OPENAMIKA_CALLER_SHELL`) and run `scripts/setup_core.py`; started from Windows Explorer, `setup_windows.ps1` waits for Enter |
| `scripts/setup_core.py` | her brain, ears, memory and eyes: the optional Hugging Face token first, `envs/brain`, `envs/speech`, `envs/embed`, `envs/vision`, SenseVoiceSmall, bge-m3, Qwen3-VL-2B (or the models an existing `settings.json` names; their big weight files fetched resumably first), then `settings.json`, `brain/.env`; `--check`, `--cpu`, `--vision auto|on|off`, `--reinstall`, `--no-token-prompt` |
| `scripts/setup_tts.py` | her voice, her Live2D model and the paper doll from Hugging Face (license prompt first) and the voice server in `vendor/tts-engine`; `--verify`, `--assets-only`, `--from-dir`, `--accept-voice-license`, `--skip-paper-doll`, `--cpu`, `--self-test` |
| `scripts/MekaHime_Amika.manifest.json` | every file of `MekaHime/MekaHime_Amika` at the pinned revision with its size and SHA-256 (250 files, `VOICE_REV`), and in its `paper_doll` block the paper doll's 70 files (`live2d/Host/`, at `PAPER_DOLL_REV`) |
| `scripts/default_models.manifest.json` | the two default Hugging Face models at pinned commits (`BAAI/bge-m3` @ `5617a9f6`, `Qwen/Qwen3-VL-2B-Instruct` @ `89644892`) with the size and SHA-256 of every file their loaders read (11 and 10 files), and under `unread` the names of each commit's other files, which no loader reads; read by `setup_core.py`, `embed_server.py` and `vlm_service.py` |
| `scripts/download_sensevoice.py` | SenseVoiceSmall into `speech/models/` (6 files, SHA-256 pinned, ModelScope then Hugging Face; `--verify`) |
| `settings.example.json` | template of `settings.json` (interpreters, ports, devices, TTS, embedder, vision, services) |
| `.env.example` | template of `brain/.env` (secrets only; lists every variable the code reads) |
| `brain/webui.py` | the brain: Socket.IO turn protocol, prompt assembly (cache-first deep prefix), the three tiers, `/api/build_f/*` controls |
| `brain/f_bridge.py` | the live integration: memory store, role transports, usage ledger, settlement |
| `brain/f_memory.py`, `f_method.py`, `f_extract.py`, `methods.py` | evidence memory: quoted facts and original speech (no summaries), hybrid BM25 + embedding recall, extraction schema |
| `brain/f_roles.py`, `config/llm_roles.json` | the four LLM roles, presets, validated selections |
| `brain/f_openrouter.py`, `brain/f_ollama.py` | metered OpenRouter / Alibaba transports; the Ollama transport (`config/ollama.json`) |
| `brain/f_compat.py` | an OpenAI-compatible server (vLLM, llama.cpp, LM Studio, a hosted API) as a role transport (`config/openai_compat.json`, §5.4): detection, plain http only for local addresses, removal of inline thinking, the optional key's binding to its address |
| `brain/f_usage.py`, `f_settle.py`, `f_controls.py`, `config/pricing.json` | per-call usage ledger (`retire_dead`: requests no running work will finish), cost settlement, model and meter controls, Unlock, the silence-remarks setting |
| `brain/f_persona.py` | Setup page persona editing and the OpenRouter key endpoint (writes `brain/.env`) |
| `brain/f_reset.py` | wipe her memory / reset everything (with backups): one short wait (`wait_s`), `force`, the busy reasons in words; `wipe_offline` for `launch.py --wipe-memory` while she is not running |
| `brain/f_tools.py`, `brain/iot_disclaimer.py` | the tools layer (MCP client, capability block, post-speech clerk, agent jobs, agent health and autostart); the IoT safety statement rules |
| `brain/f_local.py` | what the brain answers: a request from a loopback address with a `Host` of `localhost`, `127.0.0.1` or `[::1]`, no `Origin` header and none of the headers a browser adds (`Sec-Fetch-*`, `Sec-Purpose`, `Purpose`; only `GET /` typed into a browser passes, and is redirected to her page): her own programs on this PC, not web pages. Else 400, on every route and on Socket.IO (it wraps webui's app, which serves Socket.IO over WebSocket only) |
| `brain/f_origin.py` | who said a turn and who may later be shown it (the `origin` of a `message`, not the HTTP header): the person's company, a guest's DM, a bot's room, a channel open to everyone; what each audience sees in its history and recall, what is archived (`remembered`), how a speaker is labelled; a turn outside his company gets no tools |
| `brain/f_advise.py` | `POST /api/build_f/advise`: the messengers' `brain` advisor, one yes-or-no question to her surface model answered as a number from 0 to 1, metered, at most `advise_per_hour` an hour |
| `brain/embed_server.py` | local embedder (bge-m3 → 768 dims); `--check`, `--download` |
| `brain/po_contract.py` = `speech/po_contract.py` | the shared output contract: emotion keys, SFX, parsing, template self-check |
| `brain/表层.txt`, `例子.txt`, `思考.txt`, `scenes.json` (+ `brain/defaults/`) | her persona (§1) |
| `speech/api.py` | the gateway: pages, STT, `WS /ws/dialog`, TTS client, avatar registry, vision relay, control proxies |
| `speech/local_guard.py` | who may use the gateway (an ASGI middleware in front of every route): a `Host` of `localhost`, `127.0.0.1`, `::1` or an IP address in `OPENAMIKA_ALLOWED_HOSTS` at any port, a `*.ts.net` name over https or a host name in `OPENAMIKA_ALLOWED_HOSTS` only on a port other than `chat_port`, else 400; a WebSocket or a POST only from the page's own origin or a program (no `Origin`), and a GET under `/api/` not for another site's page, else 403; at most 64 MB per request (413); every page and every 304 with `frame-ancestors 'self'` and `X-Frame-Options: SAMEORIGIN` (§8, **Phone**) |
| `speech/hane_parser.py`, `sentence_splitter.py`, `tts_emotion.py`, `tts_pause.py`, `tts_sfx.py`, `tts_text.py`, `voice_adapter.py`, `stt_carry.py` | streaming parse, sentence split, emotion tags, pauses, SFX tags, what her voice reads (capitals, dashes, ellipses), V2→V1 voice tags, carry-over of forced STT splits |
| `speech/model.py`, `speech/utils/` | SenseVoice model code (FunAudioLLM, MIT); `speech/models/` holds the weights (not in git) |
| `vendor/tts-engine/main.py` | her voice server (MIT, derived from the OpenSakura voice server); everything else in that folder is built by `setup_tts.py` |
| `vision/vlm_service.py` | her eyes: a small local VLM describing the camera feed; `--check`, `--download` |
| `messengers/service.py`, `core.py`, `advisors.py` | "Text her" on Discord / Telegram (`config/messengers.json`, §8.3): the bots, her turns one at a time, the HTTP API (`service.py`); the settings and their save, her notes for a turn, listening, channels and their rules, never say, budgets, the launcher's light (`core.py`); the joining-in and post-check advisors, `brain` and `decide` (`advisors.py`) |
| `scripts/eval_chime_advisor.py`, `eval_post_check.py`, `eval_addressed.py`, `scan_repeats.py` | measure an advisor against the labelled cases in `tests/fixtures/` (`--advisor brain` asks her running brain), whether her quick line answers a message addressed to her in a public channel (any OpenAI-compatible server), and what the repeat rules change in a copy of her history (read only) |
| `ui/` | the pages: `use.*` (stage, power, mic, telemetry, first-run wizard), `setup.*`, `tools.*`, `about.*`; `common.js` (nav, the health light), `live2d-engine.js` (Live2D playback, lipsync), `vendor/` (PixiJS, pixi-live2d-display, Live2D Cubism Core), `fonts/` (the pages' fonts, each family with its `OFL.txt`: Fraunces, Rajdhani, Plus Jakarta Sans, and of Noto Serif JP only the 30 files of 124 that hold what the pages set in it; no page loads a font from another site: `tests/test_ui_fonts.py`) |
| `avatar/models/` | Live2D models, one folder each (`Amika/` and the paper doll `Host/` from `setup_tts.py`); `avatar/retarget_motions.py` reuses motions on another model |
| `servers/openamika-agents`, `servers/openamika-iot` | first-party MCP servers: task agents (Hermes Agent, nanoMuse: `adapters/hermes.py`, `adapters/nanomuse.py`) and the Zigbee smart home |
| `IoT/` | Windows setup for the smart home (CP210x driver, mosquitto, a zigbee2mqtt serial patch) |
| `config/` | non-secret settings: `build_f.json` (identity, her clock, memory budgets), `llm_roles.json`, `openrouter_models.json`, `alibaba_models.json`, `pricing.json`, `word_replace.json` (STT fixes, TTS pronunciations), `tools.example.json`, `messengers.example.json` |
| `docs/` | `ARCHITECTURE.md`, `PERSONALITY.md`, `TTS.md`, `AVATAR.md`, `TOOLS.md`, `MESSENGERS.md`, `IOT_DISCLAIMER.md`, `LOCAL_24GB.md`, `PET_TRANSPARENCY_TESTING.md`; `measurements/` (a contributor's measurements of the Discord advisors, labelled as that contributor's own) |
| `tests/` | the offline suite (§10); `test_shipped_copies.py` (rule 7), `test_ci_filter.py` (rule 8) |
| runtime, git-ignored | `envs/` (environments), `logs/` (`<name>.log` per process, `launcher.log`, `preflight.json`, `instance.json`), `memory_f/` (evidence store, usage ledger, backups), `brain/memories/` (transcript) |

## 4. Models: what, from where, where it lands, how it is checked

| model | used by | source | size | lands in | checked by | installed by |
|---|---|---|---|---|---|---|
| **her voice**: `MekaHime_Amika.ckpt` (GPT), `MekaHime_Amika.pth` (SoVITS, v2ProPlus), `character.json`, `references/emotions.json` + 69 WAV clips, `README.md`, `LICENSE` | voice server | Hugging Face `MekaHime/MekaHime_Amika` @ `a3934e5a83dcb0192901f69536c66b837414e822`, every file outside `live2d/` | 75 files, 385 MB | `vendor/tts-engine/Speakers/MekaHime_Amika/` | size + SHA-256 of every file (`scripts/MekaHime_Amika.manifest.json`); clips for all 69 tags and the 67 adapter tags | `setup_tts.py` |
| **her Live2D model**: `AmikaV4.model3.json`, `AmikaV4.moc3`, `AmikaV4.physics3.json`, `AmikaV4.cdi3.json`, `AmikaV4.8192/texture_00.png`, `texture_01.png`, 142 `*.motion3.json`, 25 `*.exp3.json`, `banks.json` | the Use page | same repository and revision, `live2d/Amika/` | 174 files, 88 MB | `avatar/models/Amika/` | size + SHA-256 of every file; every file the `.model3.json` names exists; an edited `banks.json` is kept (an unedited one follows a newer pin) | `setup_tts.py` |
| **the paper doll** (her helpers' stand-in, MekaHime's folded-paper shrine doll): `host.model3.json`, `host.moc3` (Cubism 5), `host.physics3.json`, `host.cdi3.json`, `host.2048/texture_00.png`, 64 `*.motion3.json` (`idle` 15, `talk` 14, `listen` 7, `think` 6, `happy` 9, `worried` 6, `surprise` 7), `banks.json` (`"role": "agent"`, its place on the stage) | the Use page, beside her while a task agent is switched on (§8.1) | same repository, `live2d/Host/`, at its own revision `PAPER_DOLL_REV` (`b3ffaf59`, the upload of 2026-11-05; an empty one downloads nothing and its row says so) | 70 files, 2.3 MB | `avatar/models/Host/` | size + SHA-256 of every file (the manifest's `paper_doll` block); every file the `.model3.json` names exists; `banks.json` says `"role": "agent"`; an edited `banks.json` is kept | `setup_tts.py` |
| SenseVoiceSmall (`model.pt`, `config.yaml`, `configuration.json`, `am.mvn`, `chn_jpn_yue_eng_ko_spectok.bpe.model`, `tokens.json`) | speech recognition | ModelScope `iic/SenseVoiceSmall`, fallback Hugging Face `FunAudioLLM/SenseVoiceSmall` (not `tokens.json`) | 937 MB | `speech/models/` | size + SHA-256 (`download_sensevoice.py`) | `setup_core.py` |
| Silero VAD | voice activity | inside the `silero-vad` pip package | small | `envs/speech` | – | `setup_core.py` |
| BAAI/bge-m3 | her memory's embeddings | Hugging Face `BAAI/bge-m3` @ `5617a9f6` (pinned) | ~2.3 GB | the Hugging Face cache (`HF_HOME`, default `~/.cache/huggingface/hub`) | size + SHA-256 of its 11 files (`scripts/default_models.manifest.json`), and nothing else in its folder that a loader may read; then loaded once, offline, by `embed_server.py --download` | `setup_core.py` (else the first start) |
| Qwen3-VL-2B-Instruct | her eyes | Hugging Face `Qwen/Qwen3-VL-2B-Instruct` @ `89644892` (pinned) | ~4.3 GB | the Hugging Face cache | size + SHA-256 of its 10 files, and nothing else in its folder that a loader may read; then `vlm_service.py --download` loads its processor, offline | `setup_core.py` with vision |
| GPT-SoVITS code | voice server | `RVC-Boss/GPT-SoVITS` @ `b4570b876f5c` (git, or the zip checked by a tree SHA-256) | tens of MB | `vendor/tts-engine/GPT-SoVITS/` | commit; `TTS_infer_pack/TTS.py` SHA-256 | `setup_tts.py` |
| HuBERT, RoBERTa, ERes2NetV2 speaker model | voice server | Hugging Face `lj1995/GPT-SoVITS` @ `8f88575` | 948 MB | `GPT-SoVITS/GPT_SoVITS/pretrained_models/` | size + SHA-256 | `setup_tts.py` |
| fastText `lid.176.bin`, G2PW (Chinese polyphones), nltk data, ffmpeg (Opus only) | voice server | dl.fbaipublicfiles.com; `XXXXRT/GPT-SoVITS-Pretrained` @ `0c47645`; nltk_data @ `550b662`; gyan.dev 8.0.1 (Windows) / system `ffmpeg` on `PATH` when `libopus`-capable, else BtbN's rolling `linux64` build (Linux) | 131 MB; 589 MB zip; 5 MB; 106 MB | `vendor/tts-engine/...` | size + SHA-256 (Linux fallback verified by size + SHA-256 from GitHub's release API) | `setup_tts.py` |
| LLMs (default preset) | the four roles | OpenRouter (Semi-Local, recommended): `deep` = `z-ai/glm-5` (no reasoning), `surface` and `reflection` = `deepseek/deepseek-v4.1-flash`, `memory_write` = `z-ai/glm-5.3`; or, Fully Local, an Ollama model of 27B or more (§5.4) | – (Ollama: 17 GB for a 27B model, 43–47 GB for a 70B one) | the cloud / Ollama | – | the person (key or `ollama pull`) |

`HF_ENDPOINT` (a Hugging Face mirror) is honored by `setup_tts.py` and `setup_core.py` (and by the embedder and vision
services when they fetch a missing pinned file), as by huggingface_hub; every file is still checked against its pinned
SHA-256 (a model chosen in `settings.json` is not pinned). `MekaHime/MekaHime_Amika` is public from OpenAmika's public
release on; before that, `setup_tts.py` needs a read token in `HF_TOKEN` (or a saved `hf auth login`), which it sends
to huggingface.co only: never to the CDN it redirects to, never to a mirror (with `HF_ENDPOINT` set it logs `… your
Hugging Face token … is not sent to a mirror` and downloads anonymously), and it never prints or stores it. License
text: https://huggingface.co/MekaHime/MekaHime_Amika/blob/main/LICENSE

Disk of a full install with her eyes, computed on 2026-11-09 from the pinned files and wheels (uv resolution of
every requirements file for cp311-win_amd64; each wheel's unpacked size read from its zip directory; the model
repositories' sizes from the Hub API): **about 37 GB**. The four core environments ~15.4 GB (three CUDA torch 2.10.0
installs, 4.5 GB each), the voice server ~7.7 GB (its venv with torch 2.9.1 5.6 GB, the pretrained models 0.95 GB,
G2PW 0.64 GB, ffmpeg 0.2 GB, fastText 0.13 GB, GPT-SoVITS), the models ~8 GB (SenseVoiceSmall 0.94 GB, bge-m3 2.3 GB,
Qwen3-VL-2B 4.27 GB, her voice, model and paper doll 0.48 GB) and pip's download cache ~6.2 GB (`pip cache purge`, run
with any of the environments' pythons, gives that back once the setup is done). Without her eyes: about 28 GB. One
earlier install measured 43 GB: transformers then also fetched bge-m3's safetensors (2.3 GB) from the converter
bot's pull request, which no longer happens (bge-m3 loads from its pinned files, offline; for a model chosen in
`settings.json`, `setup_core.py` sets `DISABLE_SAFETENSORS_CONVERSION`). Downloads: ~11 GB for `setup_windows.ps1` /
`setup_linux.sh`, ~5.5 GB for `setup_tts.py`. Two CUDA torch builds are downloaded: 2.10.0 for the core environments,
2.9.1 for the voice server.

Python: 3.11 is the tested one; 3.12 is allowed, since every pinned package of the five environments has a cp312
wheel (or is the same pure-Python sdist 3.11 builds: jieba, crcmod, oss2, antlr4-python3-runtime, docopt, distance).
3.13 and newer are refused: the voice server pins numpy 1.26.4 (GPT-SoVITS needs numpy<2), which has no cp313 wheel;
the four core environments alone would resolve on 3.13.

## 5. Setup, step by step

Prerequisites: Windows 10/11 or Linux (Ubuntu / Arch, x86_64, glibc ≥ 2.28); an NVIDIA GPU (RTX 20-series or newer; 8 GB VRAM for her ears, memory and voice,
16 GB with her eyes) with a recent driver (CUDA 12.8); for her LLM an OpenRouter key (recommended) or, Fully Local, Ollama with a
model of 27B or more and the GPU memory for it (§5.4); Python 3.11 64-bit (Windows: python.org with "Add python.exe to PATH" or
`winget install -e --id Python.Python.3.11`; Ubuntu 24.04: `sudo apt install git python3.12 python3.12-venv`; Ubuntu/Debian with 3.11: `sudo apt install git python3.11 python3.11-venv`; Ubuntu 26.04, whose `python3` is newer than 3.12 and whose apt has no 3.11 or 3.12: `sudo apt install git curl`, `curl -LsSf https://astral.sh/uv/install.sh | sh`, `~/.local/bin/uv python install 3.11`; Arch or any distro with `uv`: `uv python install 3.11`, since Arch's system `python` is 3.13+; 3.12 works, 3.13 does not, §4); Git; ~40 GB free disk; ~16 GB of
downloads; 30–60 minutes. The human README's STEP 1–7 is this same sequence: STEP 1 Python and Git, STEP 2 PowerShell
in the folder she will live in, STEP 3 the clone (§5.1), STEP 4 `setup_windows.ps1` (§5.2), STEP 5 `setup_tts.py`
(§5.3), STEP 6 `Start_OpenAmika.bat` (§5.5), STEP 7 the OpenRouter key pasted in her first-run window (§5.4). Clone
into a short folder that OneDrive does not sync (the environments hold tens of thousands of files): keep the path
under ~100 characters, because Windows cannot load some DLLs deep in the environments from a longer folder even with
long paths enabled (`… DLL load failed while importing _box: The filename or extension is too long.`). Run the
commands in a normal PowerShell window, not an elevated one: processes started elevated cannot be seen or stopped
from a normal window later.

### 5.1 Clone

```powershell
cd C:\
git clone https://github.com/zeekk0/OpenAmika.git
cd OpenAmika
```

All commands below run from that folder (`C:\OpenAmika`). PowerShell runs nothing from the current folder by bare
name: a `.bat` there is `.\Start_OpenAmika.bat`, and a `.ps1` runs as `powershell -ExecutionPolicy Bypass -File …`
(Windows' default execution policy refuses `scripts\setup_windows.ps1` typed alone).
Clone rather than `Code → Download ZIP`: the ZIP unpacks into a nested folder (`OpenAmika-main\OpenAmika-main`),
and Windows Defender quarantined it on download in the first days (§9). A ZIP still works from its inner folder: the
setup recognises it (`setup_core.zip_outer`) and, whenever the window that ran it is elsewhere (the outer folder,
`C:\Windows\System32`), prints `NOTE: Your window is in …` at the start and the exact `cd` line as step `0.` of
`Done. Next:` (`cd /d` for cmd; Git Bash is told to use PowerShell). A ZIP folder has no git: it updates by hand (§5.7).

### 5.2 Her brain, ears, memory and eyes

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup_windows.ps1        # Windows; add --cpu without an NVIDIA GPU
```

```bash
./scripts/setup_linux.sh                                                  # Linux (Ubuntu / Arch); add --cpu without an NVIDIA GPU
```

On Linux, every environment interpreter lives at `envs/<name>/bin/python` (and `vendor/tts-engine/.venv/bin/python`)
instead of `envs\<name>\Scripts\python.exe`; `setup_core.py` writes the platform's own paths into `settings.json`.

It prints `[setup] using py -3.11`, then asks once for an optional Hugging Face token (only on a real console, never
on a pipe or the NUL device an agent's terminal has; hidden while pasted; Enter skips; one already in `HF_TOKEN` or a
saved `hf auth login` is used without asking; `--no-token-prompt` skips it): a pasted token is checked with
huggingface.co (`/api/whoami-v2`), set as `HF_TOKEN` for the run and saved where `hf auth login` saves it
(`HF_TOKEN_PATH`, else `token` in `HF_HOME`), so `setup_tts.py` and later runs use it; the summary's row is `OK Hugging
Face token  ...wxyz accepted by Hugging Face; saved in …` or `-- Hugging Face token  none (optional …)`. Never answer
that question for the person with a token of yours. Then each step (pip's own output streams through; on a console
pip shows its progress bar), and it ends with:

```
==============================================================================
OpenAmika setup summary (909 s)
  OK Hugging Face token  ...wxyz accepted by Hugging Face; saved in ...\.cache\huggingface\token, where `hf auth login` keeps it (delete that file to forget it)
  OK Python              3.11.9 (...\Python311\python.exe)
  OK GPU                 NVIDIA GeForce RTX 5080, 16 GB: CUDA 12.8 builds
  OK brain               envs\brain\Scripts\python.exe (Python 3.11.9, created; brain/requirements.txt installed)
  OK speech recognition  envs\speech\Scripts\python.exe (Python 3.11.9, created; speech/requirements.txt installed; torch 2.10.0+cu128, CUDA OK on NVIDIA GeForce RTX 5080)
  OK speech model        speech/models/ (SenseVoiceSmall, 6 files verified by SHA-256)
  OK memory (embedder)   envs\embed\Scripts\python.exe (Python 3.11.9, created; brain/requirements-embedder.txt installed; torch 2.10.0+cu128, CUDA OK on NVIDIA GeForce RTX 5080)
  OK memory model        BAAI/bge-m3 at 5617a9f61b02 in the Hugging Face cache (...\hub\models--BAAI--bge-m3), its 11 files checked against their pinned SHA-256 (11 downloaded)
  OK vision (her eyes)   envs\vision\Scripts\python.exe (Python 3.11.9, created; vision/requirements.txt installed; torch 2.10.0+cu128, CUDA OK on NVIDIA GeForce RTX 5080)
  OK vision model        Qwen/Qwen3-VL-2B-Instruct at 89644892e4d8 in the Hugging Face cache (...\hub\models--Qwen--Qwen3-VL-2B-Instruct), its 10 files checked against their pinned SHA-256 (10 downloaded)
  OK settings.json       created from settings.example.json (interpreters in envs\, speech on cuda:0, vision on)
  -- brain/.env          created from .env.example; no OpenRouter key yet: the first-run wizard on the Use page takes it (or put it after OPENROUTER_API_KEY= in brain\.env); fully local with Ollama needs none
==============================================================================
Done. Next:
  1. envs\brain\Scripts\python.exe scripts\setup_tts.py   her voice, her Live2D model and the paper doll (type yes to accept her license)
  2. .\Start_OpenAmika.bat                                start her; the page opens at http://localhost:53000
```

Measured on a fresh clone (Windows 11, RTX 5080, fast connection): about 15 minutes, most of it the CUDA torch wheel
(2.9 GB, downloaded once and reused from pip's cache by the other environments), SenseVoiceSmall (from ModelScope)
and the two Hugging Face models (public models: no token needed; the Hub's "unauthenticated requests" notice is
silenced; a free read token in `HF_TOKEN` makes the Hub serve them at full speed, §9). A second run with everything
in place takes about a minute.

- Marks: `OK` done, `--` skipped or informational, `!!` failed (the text says how to fix it). Exit code 0, 1 with any
  `!!`, 130 after Ctrl+C. Dependent steps of a failed one show `-- … skipped: needs X, which did not finish`.
- Her eyes: `--vision auto` (default) installs them when the GPU has at least ~15 GB (`VISION_MIN_MIB`), `--vision on`
  always, `--vision off` never. Without them the row reads `-- vision (her eyes)  skipped: …` and `settings.json` has
  `"vision": {"enabled": false}`.
- Re-running is the repair: existing environments are reused (a broken one is recreated), pip runs only when a
  requirements file changed (stamp `envs/<name>/openamika-requirements.sha256`) or an import fails, torch is held at
  `2.10.0` by `envs/<name>/openamika-constraints.txt`, finished downloads are kept. A package that is installed but no
  longer imports (damaged files that pip calls satisfied) is put in place again with `pip install --force-reinstall
  --no-deps <name>==<its version>` (torch from the PyTorch index). `--reinstall` runs every pip step again.
- `settings.json` is written last, after the environments: a run stopped half-way leaves none behind, and an existing
  one is never changed. Its interpreters are checked; one under `envs\` that is not made yet (its step failed or was
  interrupted) reads `-- settings.json  existing, not changed; it names envs\speech\Scripts\python.exe (see the speech
  recognition row), which is not made yet`, and the environment's own row says why. The embedder and vision models
  it names are the ones fetched. An `envs/<name>` made with `conda create -p` (the earlier README) is used as it is
  (`envs\<name>\python.exe`).
- A folder longer than 100 characters prints `WARNING: <folder> is N characters long. Windows cannot load some
  program files (DLLs) deep in the environments from a folder that long …` before anything is installed.
- The two Hugging Face models: `pinned_snapshot` fetches each file `scripts/default_models.manifest.json` pins from
  `<repo>/resolve/<commit>/<path>` (never main; from the mirror `HF_ENDPOINT` names, too) into
  `models--<org>--<name>/snapshots/<commit>/` of the Hugging Face cache, through a `.part` file a re-run continues,
  with a progress line every 10 s (`model.safetensors: 1,024 / 4,255 MB (24%), 8.1 MB/s, 3.2 GB left, about 7 min`; a
  slow anonymous download names the token). Each file is checked against its pinned size and SHA-256: a download
  stops as soon as more bytes came than the pinned file has (a mirror that announces no size cannot fill the disk),
  and one that does not match is deleted. A file already at a pinned path whose bytes are not the pinned ones is
  deleted and downloaded again (a link there is removed, not what it points at: in a cache huggingface_hub filled,
  its blob stays). `config.json` comes last, and `refs/main` is written if the cache has none. A file or folder
  there that the commit does not have (a `model.safetensors` or `processor_config.json` a mirror served, say) is
  moved out of it, before the downloads and once more after them, since a loader may read it as part of the model:
  into `models--<org>--<name>/openamika-set-aside/<commit>/` at the same path (a rename; a link moves as a link; a
  name taken there gets ` (2)`, and so does a folder on the way there that is a link or a file set aside earlier, so
  nothing is ever moved through a link; the line `moved … out of … to … (<size>)` says where). The cache is shared
  with other programs, so what the commit does not have is moved, not deleted, and huggingface_hub's cache listing
  (`hf cache scan`) does not count the set-aside folder: delete it yourself when nothing needs it. The commit's other
  files, which no loader reads (the manifest's `unread` names), stay. A model id in `settings.json` that differs from
  a pinned one only in case (`baai/bge-m3`, which the Hub takes for the same repository) or by a space or a slash
  around it is the pinned model (`setup_core.pinned_repo`). The loader (`embed_server.py --download`,
  `vlm_service.py --download`) then runs offline, as the check that the snapshot loads. On every start the services
  load that folder offline after the same check (hashes in `envs\<name>\openamika-verified.json`; one that cannot be
  written stops nothing, a line says so and the next start hashes again), fetching a missing pinned file the same
  way; with `HF_HUB_OFFLINE` (or `TRANSFORMERS_OFFLINE`) set they download, move and write nothing (not even that
  file: the hashes are kept for that run only, so a file the setup or an online start has not recorded there is
  hashed again at each such start), and a missing, different or extra file stops the start with a line naming it.
  A folder whose size cannot be read (a folder inside it that may not be listed) is set aside all the same, its line
  saying `(its size could not be read)`. `--check` (`setup_core.py`, `embed_server.py`) writes nothing either: its
  row names what it found. The launcher's pre-flight runs `embed_server.py --check`: its `embedder check` row reads `-- …
  not cached yet: the first start downloads it (~2.3 GB for bge-m3)` when the snapshot folder is not there at all,
  and `-- … is not as pinned in the Hugging Face cache, which the first start puts right: <what>` when it holds a
  file the commit does not have or lacks a pinned file (`setup_core.NotAsPinned`: what, and how much is to
  download). `vlm_service.py --check` looks at its imports only, so with her eyes on the launcher checks their
  pinned snapshot itself, read only (`launch.vision_snapshot`, through `setup_core`), and its `vision check` row
  begins with the same words (for a vision model without a pin, chosen in `settings.json`, it says `not cached yet`
  when the cache has no snapshot of it). With `HF_HUB_OFFLINE` (or `TRANSFORMERS_OFFLINE`) set in the launcher's
  environment, which the services inherit, any of these rows is `!!` and names the variable that is set: that
  start cannot download or move anything. A model chosen in `settings.json` is not pinned: `prefetch_weights` gets
  its main commit and big weight files from the Hub API listing (`/api/models/<repo>/revision/main?blobs=true`),
  checked against the SHA-256 listed there, and its loader fetches the rest, with `DISABLE_SAFETENSORS_CONVERSION=1`
  (else transformers also downloads a safetensors copy from the converter bot's pull request). huggingface_hub 1.33
  (what the environments get) downloads to a per-process temporary file and deletes it on failure, so without the
  `.part` files an interrupted 4.3 GB file started over. SenseVoiceSmall resumes on ModelScope (it honours Range) and
  shows MB/s and what is left too.
- `--check` also reports a requirements file that changed since it was installed (`… changed since it was installed
  into envs\brain: run this script without --check`), the case after a `git pull`.
- Verify without installing anything: `powershell -ExecutionPolicy Bypass -File scripts\setup_windows.ps1 --check`
  (Linux: `./scripts/setup_linux.sh --check`; ends with `Her brain, ears, memory and eyes are installed.` or `Not ready: …`).

### 5.3 Her voice, her Live2D model and the paper doll

```powershell
envs\brain\Scripts\python.exe scripts\setup_tts.py                        # Windows
```

```bash
envs/brain/bin/python scripts/setup_tts.py                                # Linux
```

First it prints the license summary and asks (only on an interactive console):

```
[voice] Amika's voice, her Live2D model and the paper doll that stands in for her helpers (https://huggingface.co/MekaHime/MekaHime_Amika) are free under MekaHime's personal-use license:
          - personal use only, and you must be 18 or older (social media and fan merch up to US$1,000: see its creator rules)
          - no redistribution, re-hosting or resale of her voice, her Live2D model, the paper doll or their files
          - no training, fine-tuning or distilling other models on them
          - credit MekaHime visibly when you post videos or streams with her
          full text: https://huggingface.co/MekaHime/MekaHime_Amika/blob/main/LICENSE

[voice] type yes to accept and download her voice, her Live2D model and the paper doll (anything else skips them for now):
```

The person types `yes` (`y` works; anything else declines, and the rest still installs). It is asked when her
voice, her model or the paper doll is missing; the paper doll counts only when it can be downloaded in this run (its
revision is pinned, see below), so an install that pulls a newer OpenAmika is asked again for it. Then, in this
order: her voice, her Live2D model and the paper doll, file by file with the standard library only (so they never
depend on torch), then the voice
server: `vendor/tts-engine/.venv` (torch 2.9.1 + `requirements-tts.txt`), GPT-SoVITS at its pinned commit, the
pretrained models, language ID, G2PW, nltk data, ffmpeg, an import probe, the Japanese dictionary,
`vendor/tts-engine/install.json` (records the revision and when the license was accepted), and a check that
`settings.json` starts this server. It ends with (paths shortened):

```
==============================================================================
OpenAmika voice setup summary (402 s)
  OK voice MekaHime_Amika  ...\vendor\tts-engine\Speakers\MekaHime_Amika (downloaded 75 file(s) from MekaHime/MekaHime_Amika@a3934e5a; 75 files verified; 69/69 emotion tags with a clip; all 67 tags OpenAmika's voice adapter can send have one)
  OK Live2D model Amika    ...\avatar\models\Amika (downloaded 174 file(s) from MekaHime/MekaHime_Amika@a3934e5a; 174 files verified; AmikaV4.model3.json, 142 motions, 25 expressions)
  OK paper doll Host       ...\avatar\models\Host (downloaded 70 file(s) from MekaHime/MekaHime_Amika@b3ffaf59; 70 files verified; host.model3.json, 64 motions, 0 expressions; stands in for her helpers on the Use page while a task agent is on)
  OK venv                  ...\vendor\tts-engine\.venv\Scripts\python.exe (Python 3.11.9, created)
  OK torch                 torch 2.9.1+cu128 / torchaudio 2.9.1+cu128 (installed)
  OK packages              requirements-tts.txt (installed)
  OK GPT-SoVITS            ...\vendor\tts-engine\GPT-SoVITS @ b4570b876f (downloaded, git, shallow)
  OK pretrained models     HuBERT, RoBERTa, ERes2NetV2 sv (0.9 GB, downloaded) from lj1995/GPT-SoVITS@8f88575
  OK language ID           fastText lid.176.bin (downloaded)
  OK G2PW                  ...\GPT_SoVITS\text\G2PWModel (downloaded from XXXXRT/GPT-SoVITS-Pretrained@0c47645)
  OK nltk data             ...\vendor\tts-engine\nltk_data (averaged_perceptron_tagger[_eng], cmudict)
  OK ffmpeg                ...\vendor\tts-engine\ffmpeg\ffmpeg.exe (ffmpeg version 8.0.1-essentials_build-www.gyan.dev, downloaded)
  OK imports               25 packages import; torch 2.9.1+cu128; CUDA OK on NVIDIA GeForce RTX 5080
  OK Japanese dictionary   ...\GPT_SoVITS\text\ja_userdic\user.dict (21 MB)
  OK launcher              settings.json starts this server (services.tts, port from tts_url) with voice MekaHime_Amika
==============================================================================
Done. Next:  .\Start_OpenAmika.bat   (or double-click it: her voice server starts with the rest; the page opens at http://localhost:53000)
```

- Unattended (an agent's terminal has no console): ask the person to accept the terms first, then
  `envs\brain\Scripts\python.exe scripts\setup_tts.py --accept-voice-license`. Without a console and without that flag,
  the rows read `!! … not downloaded: her license was not accepted (one license covers her voice, her Live2D model
  and the paper doll) …` and nothing of hers is downloaded. (A
  terminal whose input is the null device, as an agent's often is, counts as a console on Windows: the prompt is
  printed, reads end-of-input at once and counts as no.)
- The paper doll has a revision of its own, `PAPER_DOLL_REV` in `scripts/setup_tts.py` (its 70 pins are in the
  manifest's `paper_doll` block; her voice and model stay at `VOICE_REV`). While that constant is empty (before
  `live2d/Host/` is on Hugging Face) nothing of the doll is requested, the run still succeeds, and its row reads
  `-- paper doll Host  not downloaded: this OpenAmika does not pin the revision of MekaHime/MekaHime_Amika that adds
  live2d/Host/ yet (PAPER_DOLL_REV in scripts/setup_tts.py is empty). …`; a doll already in place is still checked
  against the pins (`OK … existing; 70 files verified against the pinned list`), and `--from-dir <copy>` installs
  it from a local copy laid out like the repository. A copy without `live2d/Host/` (any copy at `VOICE_REV`) still
  installs her voice and model: the doll's row is `-- paper doll Host  not copied: <copy> has no live2d/Host/ …` and
  the run exits 0 (a doll already in place is checked, never touched). Never fill that constant in yourself: it is
  the commit of MekaHime's own upload (§11).
- While `MekaHime/MekaHime_Amika` is private: `$env:HF_TOKEN = "hf_..."` in the same PowerShell window first. Without
  it the rows read `!! voice MekaHime_Amika  Hugging Face refused the download (HTTP 401): MekaHime/MekaHime_Amika is
  not public yet. …`. A refusal or a network failure is also printed the moment it happens (`[setup] !! her voice: …`),
  minutes before the summary repeats it.
- huggingface.co unreachable: `$env:HF_ENDPOINT = "https://<a Hugging Face mirror>"` first; every file is still
  checked against the manifest, and no token is sent to the mirror.
- No NVIDIA GPU: `--cpu`. Only her files, no voice server: `--assets-only`. Offline, from a copy laid out like the
  repository: `--from-dir <folder>` (still checked file by file against the manifest). Skip one: `--skip-voice`,
  `--skip-avatar`, `--skip-paper-doll`. Download again: `--update-voice`, `--update-avatar` (her model and the paper
  doll). Elsewhere: `--avatar-dir`, `--paper-doll-dir` (default `avatar/models/Host`). Run the server once and speak
  a line: `--self-test`.
- `avatar/models/Amika/banks.json` (Setup → Avatar edits it) and `avatar/models/Host/banks.json`: once edited it is
  kept (`your banks.json kept`); while it is still the copy the setup installed, a newer pin replaces it (the
  installed SHA-256 is remembered in `vendor/tts-engine/.openamika-verified.json`). The doll's must keep `"role":
  "agent"` (else `!! paper doll Host  … its banks.json does not say "role": "agent" …`: delete it and run again).
- Verify (downloads and installs nothing; fast, because hashes are cached by size and modification time in
  `vendor/tts-engine/.openamika-verified.json`, which it refreshes):
  `envs\brain\Scripts\python.exe scripts\setup_tts.py --verify` → `Verified: her voice, her Live2D model, the paper
  doll and the voice server are complete.` (without the doll while it is not installed) or one `!!` row per broken
  part, naming the files.
- A re-run of a complete install downloads nothing and takes about half a minute; an interrupted download resumes
  from its `.part` file (`continuing at N MB`), and every 10 s a progress line shows MB/s, what is left and about how
  long.

### 5.4 Her brain's LLM

Her ears, voice, memory and eyes always run on the PC; the four LLM roles (§1) run one of two ways. Recommend the
first: in almost all cases it is the better setup, and it costs a few dollars a month.

- **Semi-Local (the default, recommended)**: the roles run on OpenRouter with the person's own key and the models
  she was tested with (§4). The person pastes the key in the first-run wizard on the Use page, or after
  `OPENROUTER_API_KEY=` in `brain/.env` (the brain also accepts it on Setup → Brain). A key saved on the page applies
  at once, no restart (every OpenRouter call reads `OPENROUTER_API_KEY` when it is made), and the save answers with the
  account's balance (`/api/v1/credits`, else the key's own limit from `/api/v1/auth/key`): `credits {ok, left, total,
  used, empty, source}` and a note; `empty` (under a cent) means every reply would fail, because OpenRouter is
  prepaid. `GET /api/build_f/openrouter_key?credits=1` shows it later (cached a minute; never the key itself).
- **Fully Local**: every role on Ollama, no key. Only with a model of **27B parameters or more**; **70B or more**
  gives the full, reliable experience. A model under 27B may be really bad for her: it loses her character, forgets
  what the person told her and breaks her output contract (the surface's four lines, the deep's
  `[register_emotion]"…"` runs, the writer's JSON). It is also slower: all four roles take turns on the one model,
  so after the person interrupts her, or while she saves a memory or reflects, a reply can take 5–50 s (*How fast*,
  below). Do not set the person up on one because it is what fits their GPU: recommend Semi-Local, or Ollama on a
  second machine, instead.

Check: `launch.py --check` shows `OK API keys …` or `-- API keys  no OpenRouter key yet …`.

**What Semi-Local costs, and how that was worked out.** The default preset (deep `z-ai/glm-5` without reasoning,
surface and reflection `deepseek/deepseek-v4.1-flash`, memory_write `z-ai/glm-5.3`) cost $0.00165 per turn in
MekaHime's own usage ledger: 172 turns of real conversation on 2026-11-02, all four roles counted, tools excluded.
The heavier twelve-turn benchmark dialogues of October, on the same preset with its earlier GLM-5 writer, came to
$0.037 each, $0.0031 a turn (the Alibaba preset's note in `config/llm_roles.json`). Steady voice chat is roughly 100
turns an hour. Over a 30-day month: 30 turns a day (900) ≈ $1.50, or $2.80 at the benchmark rate; 100 turns a day,
an hour of talking every day (3,000) ≈ $5, or $9.30; her reflection and the openings she starts herself when the
person is quiet add about $0.005 a session. OpenRouter's prices change: the person's own figure is on the Use page,
in the *Session cost* tile (`… / dialogue` is the average per turn).

**Fully Local: which model, which card.** OpenAmika asks Ollama for a 16,384-token context (`num_ctx` in
`config/ollama.json`; her prompts are ~8k tokens), so a loaded model takes its weights, plus the KV cache of that
context (Ollama's default f16: 2 × layers × KV heads × head size × 2 bytes per token; Gemma 3 keeps the whole
context only in 10 of its 62 layers, the other 52 hold a 1,024-token window), plus about 1 GB for the runner and its
compute buffers (Ollama uses flash attention where the GPU supports it). Downloads as ollama.com lists them (checked
2026-11-04); the other columns in the GB graphics cards are sold in (GiB):

| model (Q4_K_M) | download | weights | KV cache at 16k | loaded | languages |
|---|---|---|---|---|---|
| `gemma3:27b` | 17 GB | 16.2 GB | 1.9 GB | **≈ 19 GB** | 140+, Chinese and Japanese among them |
| `qwen3:32b` | 20 GB | 18.8 GB | 4.0 GB | **≈ 24 GB** | 100+, Chinese and Japanese among them |
| `llama3.3:70b` | 43 GB | 39.6 GB | 5.0 GB | **≈ 46 GB** | eight per Meta, not Chinese or Japanese; her prompts are Chinese, so prefer `qwen2.5:72b` |
| `qwen2.5:72b` | 47 GB | 44.2 GB | 5.0 GB | **≈ 50 GB** | 29+, Chinese and Japanese among them |

Newer models of these sizes count the same way (for example `qwen3.6:27b`, an 18 GB download). What a model really
takes: `ollama ps` while she talks (`SIZE` is the total, and `PROCESSOR` must read `100% GPU`). Give all four roles
the same model: a second one must fit as well (both stay loaded for `keep_alive`, 30 min), or Ollama swaps them.

Her own parts on the same card (measured on RTX 50-series cards): ears (SenseVoiceSmall + Silero VAD) ~1.2 GB,
memory (bge-m3, fp16) ~1.4 GB, voice (GPT-SoVITS) ~2.5 GB, Windows and the browser ~1 GB: **~6 GB**; her eyes
(Qwen3-VL-2B) add ~4.3 GB: **~10 GB**.

| her GPU | a 27–32B model next to her | a 70B model next to her |
|---|---|---|
| 16 GB or less | no | no |
| 24 GB (RTX 3090, 3090 Ti, 4090, 5090 Laptop, RTX PRO 4000) | no: ≈ 19 + 6 = 25 GB even with her eyes off. A user's setup that fits under 24 GB (the 16 GB build of Gemma 4 26B, her ears and memory on the CPU, small eyes; measured by them, not by MekaHime): [docs/LOCAL_24GB.md](docs/LOCAL_24GB.md) | no |
| 32 GB (RTX 5090, RTX PRO 4500) | `gemma3:27b` with all of her, eyes included (≈ 29.5 GB); `qwen3:32b` only with her eyes off (≈ 30 GB) | no |
| 48 GB (RTX PRO 5000 48 GB, RTX 6000 Ada, RTX A6000) | either, with all of her (≤ 34 GB) | no: ≈ 46–50 GB for the model alone |
| 72–96 GB (RTX PRO 5000 72 GB, RTX PRO 6000) | either | yes, with all of her (≤ 61 GB) |

A model that does not fit still runs: Ollama puts the rest of it on the CPU (`ollama ps` shows a CPU/GPU split) and
she becomes slow. When the person's GPU has no "yes" for the model they want:

- **Semi-Local**: the answer in almost every case.
- **Ollama on a second PC**, holding the model alone: 24 GB for `gemma3:27b`, 32 GB for `qwen3:32b`, 48 GB (only
  just) for `llama3.3:70b`, 64 GB or more for `qwen2.5:72b` (two 32 GB cards, a 72–96 GB card, or a Mac with 96 GB
  or more of unified memory). On that PC set the user environment variable `OLLAMA_HOST` to `0.0.0.0:11434`, quit
  Ollama and start it again, and allow TCP port 11434 in its firewall (Ollama has no password: only on a network the
  person trusts, or over Tailscale). Here: Setup → Brain → Ollama server `http://<that-pc>:11434` → Detect models
  (or `base_url` in the detect call below).
- **A second card in this PC**: give one card to Ollama alone (`CUDA_VISIBLE_DEVICES` set to its UUID from
  `nvidia-smi -L`, in Ollama's environment) and keep her parts on the other. They all use CUDA device 0 by default;
  when that is the card Ollama got, set `speech_device`, `embedder.device` and `vision.device` in `settings.json` to
  `cuda:1` and add `--device cuda:1` to `services.tts.command`.

**How fast, and why Fully Local is often slower than that.** mekahime.com/openamika estimates the time before her
voice starts from the card's memory bandwidth: a dense model reads all its weights for every token it writes, at ~70%
of the bandwidth, and takes in prompt tokens ~50 times faster; her voice starts once the model has read the new part
of her prompt and written ~30 tokens (her status, tone and mode lines, then her first clause). From a cached prompt
to reading all ~8k tokens again, that is ≈ 0.7–2.8 s on an RTX 5090 with `gemma3:27b` and ≈ 1.6–7.4 s on an RTX PRO
6000 with `qwen2.5:72b` (Semi-Local: ≈ 0.8 s on either), with no waiting counted. Ollama serves one request per model
at a time (`OLLAMA_NUM_PARALLEL` defaults to 1; each extra slot adds another KV cache to the tables above) and the
four roles share the model, so a call waits for whatever another role is writing, then reads its whole prompt again,
since that role's prompt replaced it in the cache. Three things hold the model between her replies: a cancelled
stream (the person interrupted her, or kept talking after a speculative turn began) is drained to its end, not
aborted (`drain_cancelled_streams` in `config/build_f.json`, up to 30 s for the surface, 90 s for the deep); the
memory writer starts as soon as she stops speaking; a reflection (the deep's 【想想】, or the idle reflection) runs while
the conversation goes on, thinking where the model can (`THINKING_ROLES` in `brain/f_ollama.py`). In MekaHime's
ledger of 2026-11-02 a quarter of the surface and deep calls were drained; the deep wrote 199 tokens (median), the
memory writer 463 (p90 759), the reflection 454 visible (p90 658), 1,296 with its reasoning (p90 2,891). At ~75
tokens/s (`gemma3:27b` on an RTX 5090) that holds the model ~2.7 s, ~6–10 s and ~6–9 s (~17–38 s for a model that
thinks); at ~27 tokens/s (`qwen2.5:72b` on an RTX PRO 6000) ~7 s, ~17–28 s and ~17–24 s. So a reply that lands behind
one of them takes 5–50 s; the page's "Up to" is the reply behind the memory writer (p90) that then reads its prompt
again: ≈ 13 s on an RTX 5090 with a 27B model, ≈ 36 s on an RTX PRO 6000 with a 70B one. Say so before the person
chooses Fully Local.

To switch: `ollama pull gemma3:27b` (or the model chosen above), then on the page: Setup → Brain → Ollama → Detect
models → Use this model. Headless, with her running (the speech gateway checks that `Origin` equals the address you
call and that `X-Build-F-Action` names the action):

```powershell
$page = "http://localhost:53000"                                   # chat_port
Invoke-RestMethod -Method Post -Uri "$page/api/build_f/ollama/detect" -ContentType "application/json" `
  -Headers @{ Origin = $page; "X-Build-F-Action" = "ollama-detect" } -Body '{"base_url": "http://127.0.0.1:11434"}'
Invoke-RestMethod -Method Post -Uri "$page/api/build_f/ollama/use" -ContentType "application/json" `
  -Headers @{ Origin = $page; "X-Build-F-Action" = "ollama-use" } -Body '{"model": "gemma3:27b"}'
```

- `detect` asks Ollama (`/api/version`, `/api/tags`, `/api/show` per model) and writes `config/ollama.json`
  (git-ignored): `{"base_url", "num_ctx": 16384, "keep_alive": "30m", "models": [{"name", "family",
  "parameter_size", "quantization", "size_gb", "context_length", "thinking", "vision"}], "version", "detected_at"}`.
  `use` takes `{"model": …}` for all four roles, or `{"roles": {"surface": …, "deep": …, "reflection": …,
  "memory_write": …}}` (a role left out takes `model`), and writes the selections in `config/llm_roles.json`:
  `"selections": {"<role>": "<role>:ollama:<model>"}`, for example `"deep": "deep:ollama:gemma3:27b"`.
- Refusals: no `Origin` (or the wrong one) → 403 `Use the OpenAmika page for this action.`; Ollama down → 503
  `Ollama is not answering at http://127.0.0.1:11434 — is it running? …`; a model not detected → 400 `gemma3:27b is
  not a detected Ollama model for the <role> role — detect models first.`; `use` while she speaks or writes memory
  → 409 `Wait for Amika to finish speaking, updating memory and applying service controls, or press Unlock …` (the
  gateway) or `Model selection is busy: <what runs>. Wait a moment, or press Unlock (she stops what she is doing).`
  with `code: "model_busy"` (the brain). Unlock = `POST /api/build_f/unlock` (header `X-Build-F-Action: unlock`,
  body `{}` or `{"stop": false}`): retires the ledger rows no running work will finish, recovers memory jobs left in
  a dispatch state, and (`stop`, the default) stops her turns, reflections and model streams; then the same switch
  again with `"force": true` in the body and the header `X-Build-F-Force: 1` (calls in flight keep their model). A
  request a crashed or restarted brain had begun never locks the switch: the brain retires those at start and before
  every switch (2026-11-09; it used to hold until a restart 15 minutes later).
- Check: `launch.py --check` then reads `OK API keys  no OpenRouter key, none needed: every role runs on Ollama …`,
  `OK Ollama  <version> at http://127.0.0.1:11434` and `OK Ollama model gemma3:27b  pulled · surface, deep,
  reflection, memory_write`, or `!! Ollama  not answering at … — start Ollama …` / `!! Ollama model gemma3:27b  not
  pulled — ollama pull gemma3:27b (…)`. The pre-flight checks that the model is pulled, not its size: the 27B rule
  and the memory table above are yours to apply.
- Back to OpenRouter: Setup → Brain → OpenRouter → "Switch back to the OpenRouter preset".
- The wizard and Setup → Brain show "She will not sound like herself. Use 27B or more, or the OpenRouter preset."
  for a model under 27B parameters (Ollama's `parameter_size`, else the size in its name; Gemma 4 26B, the tested
  mixture of experts, is exempt under any name: `gemma4:26b…`, `Gemma-4-26B`, `nvidia/Gemma-4-26B-A4B-NVFP4`). It is a
  warning, not a refusal, and nothing checks her replies by script.

**A model that left OpenRouter's catalog.** After its boot-time resume the brain reads OpenRouter's public model
list (`/api/v1/models`) once, then at most every 30 minutes when a page asks: `GET /api/build_f/openrouter/catalog` →
`{checked, checked_at, missing: [{role, model}], preset, preset_missing, error}`. A missing model is logged (`[models]
OpenRouter no longer offers …`), red in the health light, and Setup → Brain offers "Switch back to the OpenRouter
preset" (`POST /api/build_f/preset {"provider": "openrouter"}`). Offline, `checked` is false and nothing is called gone.

**A reply that fails** puts the provider's first line in the chat log, for example `OpenRouter (HTTP 402):
Insufficient credits … — OpenRouter is prepaid: add a few dollars at https://openrouter.ai/settings/credits, then talk
to her again` (hints for 401, 402, 403, 404 "no endpoints", 429). The transport attaches it to the exception as
`provider_detail` (`f_openrouter.describe_error`); the exception's type and message are unchanged, because memory jobs
classify failures by them (`f_memory.TRANSIENT_ERROR`, `REJECTED_REQUEST`).

**Another server (OpenAI-compatible).** Any server with `GET {base}/models` and `POST {base}/chat/completions`:
vLLM, llama.cpp's server, LM Studio, or a hosted API. It is the route for models Ollama does not load (NVIDIA's NVFP4
checkpoints on vLLM, for one). Setup → Brain → OpenAI-compatible → address (and key, if the server asks for one) →
Detect models → Use this model. Headless: the two calls above with `compat/detect` (`X-Build-F-Action: compat-detect`,
`{"base_url": "http://127.0.0.1:8000/v1", "api_key": "…"}`, the key optional) and `compat/use` (`compat-use`, the
same `model` / `roles` / `force` body).
Selections read `<role>:compat:<model>`. The model-size rule above applies here too, and so does her ~8k-token
prompt: unlike Ollama, this transport cannot set the context window, so the server must be started with at least 16k
(vLLM: `--max-model-len 16384` or more).

- **Plain `http` is for local servers only.** Such an address must not be a public one: this PC, or a private
  network. `brain/f_compat.py` checks that when the address is saved and again before every call (`local_address`: a
  name is looked up each time), and refuses otherwise with `… is a public address; plain http is for local servers
  only: use https for a server outside your own network`. An `https` address may be anywhere. Redirects are never
  followed.
- **A name with several addresses** (`http://localhost:…`) is asked at the address that answered last, then IPv4
  before IPv6, and only a failure to connect moves on to the next one (`_send`). On Windows `localhost` is `::1`
  first: left to that order, a server started on `127.0.0.1` answered every call two seconds late. The server sees
  the `Host` it was addressed by. A request that a proxy stands in the way of goes out as written.
- **The key is optional and bound to its address.** A key typed with the address is tried first and saved only if
  the server accepts it: in `brain/.env` as `OPENAI_COMPAT_API_KEY`, with the address it was entered for in
  `key_base_url` (`config/openai_compat.json`). A key with a space or one of `$ # " ' \` or a backtick is refused
  before it is sent or saved: the reader of `brain/.env` would not give it back as written at her next start
  (`${NAME}` would become that variable's value). A new key replaces the saved one: the old key's address is unbound
  before the key changes and the new address is bound after, so the new key never goes to the old address, and a
  write that fails in between leaves it bound to none. It is sent only to that exact address: re-pointing the page,
  or an entry with its own `base_url`, does not carry it elsewhere, and a key in the environment that is bound to
  no address goes nowhere. No reply or log holds it (`key_saved` is a yes or no; a server that echoes the key has
  it cut from the error). `launch.py --check` asks without the key. Put it in on the Setup page, not in the file by
  hand.
- Thinking in a separate field is ignored. Inline thinking (`<think>…</think>`, or only `</think>` when the opening
  tag is in the prompt) is removed before she can speak it (`ThinkFilter`). Where a server honours it,
  `chat_template_kwargs` (below) turns thinking on or off per model. One that thinks past its answer budget logs
  `[compat] … used its whole answer budget thinking` and she says nothing, so prefer a model with thinking off for
  `surface` and `deep`.
- These calls are booked at zero cost and with no cache share, as Ollama's are (cost source `local`). A hosted
  API that puts its charge in the usage object is booked at that charge (cost source `provider`): xAI's
  `cost_in_usd_ticks` (10¹⁰ ticks to the dollar), or a `cost` in dollars as OpenRouter gives it. Any other `https`
  server's calls are booked at zero, marked `unreported`, and its bill is on its own account. Either way the budget
  cannot stop a call to it beforehand: no price is known here before the call. Tokens are zero when the server
  reports no usage. Receipts go to `memory_f/compat_receipts/`.
- **Model names.** Detect offers what the server lists (a name of up to 200 characters), except a model that is not
  a chat model by its name: `embed`, `whisper`, `tts`, `dall-e`, `moderation` or `rerank` in the last part of it.
  The folders of a path and the publisher before a slash are not looked at. The server is asked for a model by the
  name it listed. The usage ledger takes short ASCII names only, so a model listed as a Windows path (llama.cpp),
  or under a name in another script, is booked under another name (`ledger_name`): `C:\models\x.gguf` as
  `C:/models/x.gguf`; any other character the ledger refuses as `_`, with eight characters of the name's hash at
  the end; a name of more than 160 characters by its last 140 and the hash; a name that reads like a credential
  (`sk-` in `multitask-7b`) as `model@` and the hash alone. Receipts keep the name as the server wrote it.
- The first-run wizard on the Use page offers OpenRouter and Ollama only; this one is set on the Setup page (the
  wizard's brain step can be skipped).

**One entry per model and server.** `models` in `config/openai_compat.json` is a list of entries, and each role selects
one by `name` (`<role>:compat:<name>`). An entry may also carry these optional fields, so different roles can use
different servers or settings. An entry with only `name` runs on the file's top-level server as the server names it:

| Field | Meaning |
| --- | --- |
| `served_name` | the name the server knows the model by, when `name` is your own label. List one served model twice with different options by giving the two entries different `name`s and the same `served_name`. |
| `base_url` | this entry's server, under the same address rule; without it, the file's top-level `base_url`. No path means `/v1`. The saved key goes to it only if it is the address the key was entered for. |
| `chat_template_kwargs` | sent as-is in each request for this entry only, for example `{"enable_thinking": false}`. Which keys a server honours is up to it. |
| `thinking_tokens` | added to the role's answer budget for this entry; 0 means none. |

```json
{"base_url": "http://127.0.0.1:8000/v1", "models": [
  {"name": "small-fast", "base_url": "http://127.0.0.1:8001/v1"},
  {"name": "big", "served_name": "Big-Model",
   "chat_template_kwargs": {"enable_thinking": false}},
  {"name": "big-think", "served_name": "Big-Model",
   "chat_template_kwargs": {"enable_thinking": true}, "thinking_tokens": 2048}]}
```

That is the usual way to let only the reflection think on one served model: `surface`, `deep` and `memory_write`
select `big`, `reflection` selects `big-think`.

An entry with a malformed field, or a public address over plain `http`, is not offered and the brain logs why. Detect models
refreshes the plain entries from the server and keeps every entry that has more than a `name`; re-point the page at
another server and the entries without their own `base_url` follow it. If a server is down, only the roles selecting
its entries fail: pre-flight and the Use page check each server the roles use.

### 5.5 Check, then start

```powershell
envs\brain\Scripts\python.exe launch.py --check     # Windows: starts nothing; one OK / -- / !! line per check
.\Start_OpenAmika.bat                               # Windows: opens her console; the browser opens http://localhost:53000
```

```bash
envs/brain/bin/python launch.py --check             # Linux: starts nothing; one OK / -- / !! line per check
./start_openamika.sh                                # Linux: opens her console; the browser opens http://localhost:53000
./stop_openamika.sh                                 # Linux: stops this folder's running instance cleanly
```

`--check` prints `OpenAmika pre-flight  <folder>`, rows such as `OK brain python`, `OK required files  all present`,
`OK her clock  Asia/Tokyo · Wed 14:04 JST`, `OK brain port  5202 free` (a bind test, not a connect: a port inside a
range Windows reserved reads `reserved by Windows`) (or, while she runs, `OK brain port
5202 held by this OpenAmika (running)`), `-- TTS (voice)  not running — will be started
(vendor\tts-engine\.venv\Scripts\python.exe)`, `OK her voice  MekaHime_Amika · 69/69 emotion clips`,
`OK Live2D model  Amika (AmikaV4.model3.json, 142 motions)`, `OK paper doll  Host · 64 motions — shown beside her
while a task agent is switched on (Tools page)`, `OK brain_python imports  all importable` (while Discord is on with
a token in `config/messengers.json`, speech_python's row asks for discord.py too, and a missing one is a row of its
own, `-- speech_python discord.py  not installed, so Discord stays off: …`),
`OK embedder check  embed_server check: torch …`, `OK vision check  vision check: all importable (…)`, then a count
line, `her page: http://localhost:<chat_port>`, and `result: ready` (exit 0) or `result: fix the !! lines above (--
lines are informational)` (exit 1). A port of hers that Windows refuses with WinError 10013 (an excluded range of
Hyper-V, WSL2 or Docker Desktop: `netsh interface ipv4 show excludedportrange protocol=tcp`) is moved before
`settings.json` is read, by `--check` and by every start alike: the next free port above it, outside every excluded
range and away from her other ports, written to `settings.json` (`chat_port`, `brain_port`, `messengers_port`,
`embedder.port`, `vision.port`, and `tts_url` with `services.tts`'s `--port` and health URL when that service starts
her voice server; the old file stays as `settings.json.bak`); its row reads `-- web/speech port  53000 is reserved by
Windows (excluded range 52950-53049: …) — moved to 53050 in settings.json (chat_port); her page is now
http://localhost:53050`. A port a program holds is never moved (`!! … is in use by pid …`). Rows for
Ollama appear when a role runs on it (§5.4), rows for her helpers when one is switched on (`agent hermes`, `hermes
key`, `agent nanomuse`, §8.1; a helper's address as `scheme://host:port` only, `launch.shown_url`, so a user name,
password, path or query written into `HERMES_URL` or `NANOMUSE_URL` is not in the report, the dashboard or the
diagnose zip). The same report is saved to `logs/preflight.json` and shown on the Setup page and in the health
light.

`Start_OpenAmika.bat` opens a console titled OpenAmika with a dashboard that redraws in place: the pre-flight
problems, then one row per service (`Services`: tts; `Core`: embedder, brain, vision, speech, messengers). A spinner
means starting or working; green `ready · pid … · <url>`; yellow `no answer after Ns — still running, see
logs/<name>.log`; red `exited with code N — see logs/<name>.log`. A normal start: her voice ~20 s, the embedder
10–60 s, the brain a few seconds, speech ~10–30 s; the browser opens when speech is up. The first start after the
setup is slower: new environments spend a minute or more on their first imports (on fresh clones speech answered
after 1 to 2 minutes, the longer one on a busy PC), so speech may read yellow `no answer after 90s — still running`
first; it turns green and the browser opens when it answers (`launch.py --no-browser` never opens it). The header of
the dashboard shows the address she opens (a moved `chat_port` included). A launcher that fails (exit code not 0)
started by `Start_OpenAmika.bat` prints `OpenAmika stopped with exit code N. The launcher log: <folder>\logs\launcher.log
…` last and waits for Enter (the exception and its traceback are in that log); one that is stopped closes as before.
A core row that is not up says why after its state (`… — the port is taken: …`, `the environment is broken: the Python
module flask_socketio is missing — run the setup again (…)`, `the model does not fit in memory: …`, `the key is
missing or refused: …`, else `its log ends with: <last line>`): `launch.start_failure` reads the pre-flight's port and
Python rows, then `logs/<name>.log` since its last `--- … starting <name>:` line, with what she heard, said or was sent
left out of it first (`log_for_zip`, as for the diagnose zip below). The known errors (`START_FAILURES`) are looked
for only in lines that name no chat (`SENDER_START`): a Discord channel's name stays in such a line, and a sender's or
a channel's name is never taken for the reason. The same text goes into `logs/preflight.json` as a
`<name> start` check (the Setup page and the health light show it). An up brain that cannot
answer reads yellow `up, but she cannot answer: the key is missing …` (or Ollama down, a model not pulled, `local model
fit`: the biggest local Ollama model in use plus ~1.5 GB of context and her own ~6 GB, +4 GB with her eyes, against the
GPU's memory from `nvidia-smi`).

```powershell
envs\brain\Scripts\python.exe launch.py --diagnose            # one zip for a help request; prints its path
envs\brain\Scripts\python.exe launch.py --wipe-memory         # Setup → Wipe memory, for scripts (backup first)
envs\brain\Scripts\python.exe launch.py --wipe-memory --force # she stops what she is doing first
```

`--diagnose` starts nothing: it runs the deep pre-flight again and writes `logs/diagnose-<date>-<time>.zip` with
`preflight-now.json`, `preflight-last-start.json` (the last start's `logs/preflight.json`), `logs/<name>.log` (the last
200 lines of each), `settings.json` (every value under a key-like name replaced by `<removed>`), `system.txt` (OS, the
launcher's and each environment's Python, torch/CUDA in `envs/speech`, each GPU's name, driver and memory, free disk,
the model of each role, the models Ollama has loaded) and `README.txt`. `brain/.env` is never in it, and every secret
value the install holds (`brain/.env`, the bot tokens, the helpers' keys, `HF_TOKEN`) and anything shaped like a key or
a bearer token is replaced by `<removed>` everywhere in it (`known_secrets`, `redact`): a value saved with its scheme
(`Bearer …`, `Basic …`) or with spaces around it is also cut without them, and each value also in its
percent-encoded form (a Telegram token's `:` as `%3A` or `%3a`). The never-say entries of `config/messengers.json`
of four characters or more are cut the same way, as written (`never_say_entries`: a log line can quote one in what
someone wrote; a shorter one would cut pieces out of every other line). Without `settings.json` it still writes the zip
(logs and versions). The log lines that carry what she heard, what she said or what people wrote her (the gateway's
partials, commits, sentences and `[lang]` lines; a Discord or Telegram message, its sender and its channel, and every
other messengers line with a person's handle or name, a channel's name or text in it; the voice server's sentence,
and the voice model's output under `synthesis failed`) keep their time, service and event but not the words, the
sender or the channel's name, in `logs/` and in `preflight-last-start.json` alike (launch.py `WORDS_IN_LOGS`,
`SENDER_IN_LOGS`, `CHANNEL_IN_LOGS`, `words_left_out`, `log_for_zip`, `without_words`). A sender's name is taken up
to the last mark that follows it within 200 characters (`: ` before an error, `) is not reachable: `, ` → her: `),
since a sender picks the name and it can hold that mark, and on over each further mark a second reading could reach
(`name_end`: the start report is read twice); an error written after the name that holds `: ` keeps only what
follows its last one. A new log line that writes such words needs a pattern there:
`tests/test_launch_diagnose_words.py` fails until it has one, when the line writes them with `repr()` or under a name
those tests follow; it writes every log call of `messengers/*.py` with sample values and fails on a call it has no
sample for and on a line that keeps a sample. An exception's text, a helper agent's own log and a voice server
started with `--verbose` are not covered, so `README.txt` says to read the zip before posting it publicly.
`--wipe-memory` goes through the running gateway (`POST /api/build_f/wipe` with `Origin` set to it, so the
stage is disconnected like a wipe from the page), else the brain; it waits up to 12 s for her to finish and exits 2
with the busy reasons (then `--force`), 0 when wiped, 1 on failure. With no brain running it does the same
transaction on disk (`f_reset.wipe_offline`: backup under `memory_f/backups/<id>/`, empty store and transcript, the
ledger's open rows retired); a port held by something that does not answer like her brain refuses it. It opens her
memory with the embedding model the brain uses (`f_reset.embedding_model`, as `f_bridge.install` picks it from
`config/build_f.json`: `embedding_model`, else `bge-m3-d768` with `embedding_provider: "local"`, else
`gemini-embedding-2`); a memory that holds another model's vectors is refused as the brain refuses it (`Run
migrate_embeddings.py first`), with nothing written.

### 5.6 Other setups

- **CPU only**: `powershell -ExecutionPolicy Bypass -File scripts\setup_windows.ps1 --cpu` and
  `envs\brain\Scripts\python.exe scripts\setup_tts.py --cpu` (Linux: `./scripts/setup_linux.sh --cpu` and
  `envs/brain/bin/python scripts/setup_tts.py --cpu`); `settings.json` then has `speech_device: "cpu"`, the
  embedder on `cpu` / `fp32`, vision off. Slow, but complete.
- **Your own environments** (conda or other): create them yourself (Python 3.11; the speech, embed and vision ones
  need a CUDA torch first: `pip install torch==2.10.0 torchaudio==2.10.0 --index-url https://download.pytorch.org/whl/cu128`
  for speech, `torch==2.10.0` for the embedder, `torch==2.10.0 torchvision==0.25.0` for vision; then their
  requirements file). Make the two files the setup would make, `Copy-Item settings.example.json settings.json` and
  `Copy-Item .env.example brain\.env`, point `brain_python`, `speech_python`, `embedder.python` and `vision.python` in
  `settings.json` at your environments, run `python scripts\download_sensevoice.py`, then `setup_tts.py` as above.
- **Linux (Ubuntu / Arch)**: follows the same steps in §5.2–§5.7 (`./scripts/setup_linux.sh`, `envs/<name>/bin/python`,
  `./start_openamika.sh`, `./start_openamika_pet.sh`, `./stop_openamika.sh`, `./update_openamika.sh`). Desktop pet mode
  (`pet.py`, §8.2) uses Qt6 WebEngine (`brain/requirements-pet.txt`) in a graphical X11 or Wayland session.
  Windows-only: `Tailscale_Serve_OpenAmika.bat` (on Linux run `tailscale serve --bg --https=8447
  http://127.0.0.1:<chat_port>` yourself) and the smart home's `IoT\Setup_IoT_admin.bat`. Her helpers' autostart
  examples in `config/tools.example.json` are Windows paths, and Hermes keeps its key in `~/.hermes/.env` on Linux
  (docs/TOOLS.md). `.github/workflows/linux-check.yml` checks her on a fresh Ubuntu 24.04
  (the README's apt line, Python 3.12), a fresh Ubuntu 26.04 (the README's apt line and uv's Python 3.11 from uv's
  own installer, with the system's newer `python3` on PATH) and a fresh Arch Linux (uv's Python 3.11), each in a
  container on GitHub's Ubuntu runner, which has no GPU, with no compiler: both setups with `--cpu` (and `sh
  ./scripts/setup_linux.sh --check`), discord.py in `envs/speech` and `launch.py --check` with Discord switched on (a
  stand-in token, no `speech_python discord.py` row), a start, her brain, ears, memory and messengers answering their
  health checks, the messengers service's status (its brain linked with `origin` among the brain's features, Discord
  off with no token) and a save of Text her through the gateway as the Setup page sends it (`config/messengers.json`
  then 0600), her pages, a second start, a stop, Ctrl+C, a start in a terminal of its own and that terminal closing (SIGHUP), an
  update, and which Python the start, stop and update scripts ran with for themselves (their `bash -x` traces: the
  system's `python3` when there is one, of whatever version, else her brain Python). On Ubuntu 26.04 it also checks
  the README's sentence about that system's Python against what apt offers there. With the workflow's `voice: full`
  (by hand, or a push to a `ci/linux-*` branch whose name ends in `-voice`), which accepts her license for that run:
  the setup's self-test has her say a line on the CPU, `launch.py --check` and her stage (`/api/avatar/models` and
  each model's files) find her voice, her Live2D model and the paper doll, her voice server answers with her voice,
  and `/api/tts_say` has her say one English sentence through the running stack whose audio goes to `/api/v1/asr`,
  which must hear most of its words (her voice is sampled and a take can come out short, so up to three takes, each
  told in the row). Only what `probe.py outgoing` lets through is uploaded from those containers: no model,
  voice or audio of hers, no file over 5 MB. Its `pet` job runs on each of GitHub's Ubuntu runners themselves, 24.04
  and 26.04 (`.github/linux-check/pet.sh`, `pet_check.py`): the Use page's install
  (`pet_window.install_start()`, followed through `install_state()` as the page does) for real into a brain
  environment made with `-m venv` from her Python for that system (the system's 3.12 on 24.04, uv's 3.11 on 26.04), her window through `pet_window.start()` under Xvfb with openbox and picom (no configuration file)
  and a stub of her page, its sockets (a 0700 folder; another user refused, root's `close` not heard, a crashed
  window's file read as closed), her renderer in Chromium's sandbox (a seccomp filter and a pid namespace of its own
  in `/proc`, found below pet.py: Chromium forks renderers from its zygote, so a renderer's command line may be the
  zygote's; each window's processes are kept in `processes-*.json`) and `pet.log`'s line on it saying what `/proc`
  shows, the switches Qt started Chromium with (its
  `qt.webenginecontext` lines in `pet.log`), `_NET_WM_STATE_ABOVE` and the stacking order after another window is
  raised, `_MOTIF_WM_HINTS` without decorations, a 32-bit visual, screenshots without and with the compositor
  (see-through only with it, and `pet.log` naming the missing one), the zoom, a drag through `start_move()` and the
  position kept, her microphone for her own origin and not another and no camera for either (Chromium's fake
  devices; each row wants what the page got, a stream or none, and her rule's own answer in `pet.log`, since the
  DOMException alone cannot say who refused), the gateway's guard on what her window sent (the stub answers her page
  with the headers the gateway adds to every page; her page, its POSTs, a read under `/api/` and her dialog socket,
  as Qt WebEngine sent them, replayed through `speech/local_guard.py`'s `LocalGuard` in her brain Python: each
  passes, and the same with another site's `Origin`, `Sec-Fetch-Site` or `Host` is refused), her HTTP cache and 0700
  state folder, a second window asking her rule again (no permission answer kept), `--close-with`, a second start,
  the folder without `XDG_RUNTIME_DIR`, `launch.py --pet`'s `PetWindow` row and its stop, Chromium stopping her
  window at its start (a stand-in for her Python prints its "No usable sandbox!" and ends; `pet_window.start()` and
  the row start her once more without the sandbox, as `pet.log` says), and Ubuntu's default
  `kernel.apparmor_restrict_unprivileged_userns = 1` (the earlier ones run with 0): whether the restriction is in
  force on the runner's kernel (an unconfined program's own user namespace, at 0 and at 1); one window without a
  profile, which must open at its first start with the seccomp filter and no `--no-sandbox` (its row says whether the
  namespace layer is there); a probe without Qt, at the runner's own
  `kernel.apparmor_restrict_unprivileged_unconfined` and then at the other value: a shell script in a folder named
  `Open [Amika] {2} (copy)` under a profile of its own, quoted as `pet.py` quotes her paths, which AppArmor must load,
  the kernel must put the script under it by its path, and the Python it executes must keep it and make a user
  namespace with a capability in it; with the AppArmor profiles from `pet.py --apparmor-profile` installed as README
  "On Linux" says (both must be loaded), one window at the runner's own setting and one with it at 1, where `pet.py`
  must execute `scripts/pet_apparmor.sh` and its own process carry the plain label of its profile (not a stack:
  `attr/current`), every `QtWebEngineProcess` its own profile, AppArmor must refuse her window nothing (no `DENIED`
  line of her processes, her profiles or `unprivileged_userns` among that window's audit lines in the kernel log,
  told by their numbers; another program's is a fact) and her renderer must have both layers, while `pet.py`'s
  process is still the one the button started (the same pid and working directory, the command line it was given
  with its first word the same Python made absolute, every variable of the environment it was given, and added only
  `pet.py`'s markers, what `/bin/sh` sets itself and a `LC_CTYPE` that Python coerces), her Qt programs got that
  environment without the markers where `/proc` lets it be read, and `launch.py`'s process discovery still knows it;
  the same for her window started by hand from her folder (`envs/brain/bin/python pet.py`) and from the folder above
  it, and from `launch.py --pet`'s row; and `scripts/pet_apparmor.sh` without its executable bit, at 0 and at 1,
  where `pet.py` must say why it cannot execute it and ask AppArmor instead, which must give the plain label and
  both layers at 0 and a stack with the seccomp filter at 1, as `pet.log` tells it; then `user.max_user_namespaces =
  0` (restored afterwards), where her window must
  open with the seccomp filter; and AppArmor's lines in the kernel log meanwhile (`apparmor-audit.txt`); its summary
  says what it cannot show (a real desktop, Wayland, a
  microphone, GPU drivers, how she looks, her real gateway in front of her real page); it uploads that summary with
  its logs and its screenshots of the stub page.
  It runs every Monday, after a push to main that changes what it installs or starts, by hand, and on a push to a
  `ci/linux-*` branch (`linux-check-ci.yml`); its badge in the README shows the last run on main. The CUDA builds on
  Linux are untested.
- **macOS**: untested. `setup_core.py` and `setup_tts.py` have Apple Silicon / non-CUDA paths, but there is no tested
  macOS wrapper or CI coverage.

### 5.7 Updating

The person's way: stop her, double-click `Update_OpenAmika.bat` on Windows (or run `./stop_openamika.sh` then
`./update_openamika.sh` on Linux; README "Updating her"). `scripts/update_openamika.ps1` (and `update_openamika.sh` on
Linux) refuses while any of this folder's processes runs (`She is running. Stop her first …` on Windows; `OpenAmika is
running from this folder …` on Linux; exit 1), zips `memory_f/`, `brain/memories/`, `settings.json`, `brain/.env`,
`config/seed.json`, `ollama.json`, `openai_compat.json` (Linux), `voice_map.json`, `tools.json`, `messengers.json`,
`build_f.json`, `word_replace.json`, `llm_roles.json`, `brain/*.txt` and `scenes.json` into
`backups/update-<yyyyMMdd-HHmm>.zip` (git-ignored; `update_openamika.sh` appends `-2`/`-3` collision suffixes if a
backup already exists in the same minute), runs `git stash`, `git pull --ff-only`, `git stash pop` (a file both sides
changed keeps the person's version — `git checkout --theirs` on Windows, `git restore --source="$stash"` + `git rm -f`
on Linux — and the stash entry stays; the update's persona text is in `brain/defaults/`), then
`setup_windows.ps1 --check` (`./scripts/setup_linux.sh --check` on Linux) and `setup_tts.py --verify`, and the setups
for real when either finds something new; the window waits for a key on Windows. A folder that is not a git clone (the
ZIP) exits 2: Windows prints the ZIP steps (unzip the new ZIP next to the old folder, copy `memory_f`,
`brain\memories`, `settings.json`, `brain\.env` and the five git-ignored `config` files into it, run both setups there,
start her), while `update_openamika.sh` points to "Updating her" in `README.md`. Nothing in the setups writes into
`memory_f/` or `brain/memories/` (a test keeps it so). By hand, the same:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File Stop_OpenAmika.ps1   # stop her first (or Ctrl+C in her console)
git stash                       # keeps the person's tracked changes (below)
git pull
git stash pop                   # a conflict here: keep the person's side of their files
powershell -ExecutionPolicy Bypass -File scripts\setup_windows.ps1
envs\brain\Scripts\python.exe scripts\setup_tts.py
envs\brain\Scripts\python.exe launch.py --check
```

A clone from before 2026-11-09 (the `v1.0.0` tag included) has neither `Update_OpenAmika.bat` nor the script. The
person's way there, once (README "Updating her"): `git fetch origin`, then
`git show origin/main:scripts/update_openamika.ps1 > scripts\update_once.ps1`, then
`powershell -ExecutionPolicy Bypass -File scripts\update_once.ps1`. The copy has to be in `scripts\` (the script takes
the parent of its own folder as her folder) and under a name the update does not bring (git does not pull over an
untracked file of the same name); it stays behind, untracked. Prefer it to the three git commands above for such a
clone: when `git stash pop` conflicts in `config/build_f.json` (the person changed a line next to one the update
adds), the file is left with conflict markers and is not JSON any more.

- After onboarding, tracked files hold the person's choices: `config/build_f.json` (name, city, her clock),
  `config/word_replace.json` (the pronunciation rule for their name), `config/llm_roles.json` (Setup → Brain) and
  `brain/表层.txt`, `例子.txt`, `思考.txt`, `scenes.json` (Setup → Personality). A plain `git pull` stops on them
  (`Your local changes to the following files would be overwritten by merge`), hence the stash.
- Both setups fetch only what changed (a requirements file, the pinned revision of her repository). Stop her first:
  pip cannot replace files a running service holds open on Windows (`Access is denied`, and the summary shows only
  `command failed (1)`).
- What an install from before 2026-12 notices after the update (README "What changes when you update"): her pages
  answer at `localhost` and `127.0.0.1`, and over Tailscale only through Tailscale Serve with https; a reverse proxy
  or another name needs `OPENAMIKA_ALLOWED_HOSTS` (§8, **Phone**). A script of the person's that calls her services
  follows their rules: a POST to the messengers service sends `X-Build-F-Action: messengers` and a JSON body
  ([docs/MESSENGERS.md](docs/MESSENGERS.md)), a Socket.IO client of the brain connects over WebSocket only and
  without an `Origin` ([brain/PROTOCOL.md](brain/PROTOCOL.md)), and one of the voice server over WebSocket only
  ([vendor/tts-engine/README.md](vendor/tts-engine/README.md)). The Tools page shows the helpers' keys
  as `__OPENAMIKA_KEEP_SECRET__`, and the diagnose zip leaves out what she heard, said and was sent.
- What a Discord user notices after the update to v1.1.4 (README "What changes when you update",
  [docs/MESSENGERS.md](docs/MESSENGERS.md) "After updating from v1.1.3"): `envs/speech` gets discord.py
  (`speech/requirements.txt`; the setup's import check of that environment includes `discord`, so a missing one is
  installed again; both updates run the setup for real when its `--check` fails, and `update_openamika.sh` also when
  a requirements file changed in the pull); with two or more people on Discord's allow list and no `discord.owner`, every DM still counts as
  the person's and channels open to everyone stay closed until the person types their own id on Setup → Text her; a
  `state.last_chat` saved by v1.1.3 that is a server channel is not used for a line she starts herself until the
  person writes to her. `config/build_f.json` gains `repeat_filter` and `advise_per_hour` in its static block; a file
  kept whole after a stash-pop conflict has neither, and both defaults (on, 600) hold without them.
- **Your own environments** (§5.6): the update (`Update_OpenAmika.bat`, or `./update_openamika.sh` on Linux)
  installs requirements into `envs\…` only. After it, run `<speech_python> -m pip install -r speech\requirements.txt`
  (`speech/requirements.txt` on Linux; and the other requirements files in their environments) yourself; without that the messengers service has no discord.py, the card names that Python and its pip line, and
  `launch.py --check` warns `speech_python discord.py: not installed in <path>, so Discord stays off …` while Discord
  is on with a token.

## 6. Configuration

**`settings.json`** (from `settings.example.json`; git-ignored; read at launch):

| key | default | meaning |
|---|---|---|
| `brain_python`, `speech_python` | `envs\brain\Scripts\python.exe`, `envs\speech\Scripts\python.exe` (Linux: `envs/brain/bin/python`, `envs/speech/bin/python`) | interpreters (relative to the folder, or absolute) |
| `brain_port`, `chat_port` | 5202, 53000 | the brain; the web pages + speech gateway (the URL she opens) |
| `messengers_port` | 5215 | the Discord / Telegram service (`messengers/service.py`); give a second checkout another one |
| `local_model_url` | `http://127.0.0.1:11434/v1/chat/completions` | Ollama's OpenAI-compatible endpoint |
| `speech_device` | `cuda:0` | STT device (`cpu` works, slower) |
| `tts_url`, `tts_character` | `http://127.0.0.1:8002`, `MekaHime_Amika` | her voice server and the voice id (used when the voice adapter is off) |
| `embedder` | python `envs\embed\Scripts\python.exe` (Linux: `envs/embed/bin/python`), port 8011, model `BAAI/bge-m3`, tag `bge-m3-d768`, dims 768, dtype fp16, device cuda, load_timeout_s 600 | her memory's embedder |
| `vision` | enabled (per the setup), python `envs\vision\Scripts\python.exe` (Linux: `envs/vision/bin/python`), port 8014, model `qwen3-vl-2b` (also `qwen3-vl-4b`, `qwen2.5-vl-3b`, `smolvlm2-2.2b`, `smolvlm2-500m`), max_tokens 60, max_dps 1.0, device cuda, load_timeout_s 900 | her eyes |
| `services.tts` | enabled; `vendor\tts-engine\.venv\Scripts\python.exe` (Linux: `vendor/tts-engine/.venv/bin/python`) `main.py --port 8002 --host 127.0.0.1 --character MekaHime_Amika` in `vendor\tts-engine`; health `http://127.0.0.1:8002/ping`; timeout 240 s | started by the launcher; keep `--character` equal to `tts_character` |
| `services.mqtt`, `services.zigbee2mqtt` | disabled | the smart home (§8; the person enables them) |

**`brain/.env`** (from `.env.example`; secrets only): `OPENROUTER_API_KEY` (the default provider of all four roles;
not needed when every role is on Ollama); optional `DASHSCOPE_API_KEY` / `DASHSCOPE_BASE_URL` (Alibaba Model Studio,
workspace in `config/alibaba_models.json`), `OPENAI_COMPAT_API_KEY` (§5.4; set from the Setup page),
`GEMINI_API_KEY` (legacy embedder), `GROQ_API_KEY`, `CEREBRAS_API_KEY`,
`XAI_API_KEY`, `ANTHROPIC_API_KEY` (legacy direct providers, off by default).

**`config/`**: `build_f.json` (identity and clock — §1; `memory_budget_chars`, `recent_turns`, `idle_reflection`,
`silence_remarks` (`normal` | `rare` | `off`: her remark on a silence after 30 s, 90 s or never, counted from the
moment her voice stops; Setup → You & Amika), `repeat_filter` (`true`; Setup → You & Amika → "Skip what she just
said", §1), `advise_per_hour` (600, file only: how many questions the brain answers on `POST /api/build_f/advise` in a
rolling hour, joining in and the post check together, the Setup Test's included; 0 answers none; anything but a whole
number from 0 to 100000 logs `[advise] advise_per_hour must be a whole number from 0 to 100000 (config/build_f.json):
600 an hour instead`), `auto_open_from_reflection`, `embedding_provider: "local"`, `embedding_url`, budgets),
`llm_roles.json` (`options`, `presets`, `selections` for `surface` / `deep` / `reflection` / `memory_write`; Setup →
Brain edits it), `openrouter_models.json` / `alibaba_models.json` / `pricing.json` (catalogs and prices; Ollama is
priced at 0), `word_replace.json` (`stt_to_llm` fixes, `llm_to_tts` pronunciations incl. the wizard's
`role: user_name` rule and
the shipped chat-abbreviation rules at the end, `tts_keep_caps`: capitalised words her voice should keep spelling),
`tools.json` (git-ignored; MCP servers, the helpers' URLs, keys and `autostart`, policies, `clerk_role`,
`iot_disclaimer`; template `tools.example.json`; §8.1),
`messengers.json` (git-ignored; written by Setup → Text her; template `messengers.example.json`; below), `ollama.json`
(git-ignored), `openai_compat.json` (git-ignored; §5.4), `voice_map.json` (git-ignored; voice adapter edits).

**`config/messengers.json`** (§8.3; every key, a channel's own keys under `places` included, with its range and its
label on the card: [docs/MESSENGERS.md](docs/MESSENGERS.md#every-key-of-configmessengersjson); the service serves
the ranges and defaults as `limits` in `GET /api/status`):

| key | default | meaning |
|---|---|---|
| `discord.enabled`, `token`, `allowed_users`; the same under `telegram` | off, "", [] | the bot, its token (only its last 4 characters shown back), who may text her; on Telegram every allowed id is the person |
| `discord.owner` | absent | the person's own Discord user id; absent: the only allowed id that is not a bot account, else nobody (every DM is his, as in v1.1.3) |
| `sfx_emoji` | false | her sound tags as emoji in text messages |
| `discord.listen.enabled` | false | listening in server channels (needs the Message Content Intent) |
| `discord.listen.nicknames`, `continue_window_s`, `context_messages`, `context_max_age_s` | [], 180, 8, 1800 | her names; follow-ups; background lines and how long they are kept |
| `discord.listen.chime` | `enabled` false, `advisor` "never" | joining in: `advisor` never / brain / decide (the card offers no "never": switching joining in on saves `brain` unless `decide` is picked), `advisor_model`, `advisor_url`, `advisor_remote`, `advisor_timeout_s` (8 brain, 2 decide), `eagerness` 0.5, `eagerness_toward`, `cooldown_s` 900, `per_hour` 2, `asks_per_hour` 20 |
| `discord.listen.post_check` | `advisor` "brain", `caution` 0.7 | the check of her answers in a public channel; the same advisor keys |
| `discord.listen.public_enabled` | false | channels open to everyone may open at all (§8.3 has the other conditions) |
| `discord.listen.public_owner_name` | "never" | "display": she may call him by his Discord display name in a public channel |
| `discord.listen.public_budget` | 40 an hour, 200 a day | her answers over all public channels; his own are counted, never refused |
| `discord.listen.never_say` | [] | at most 100 entries, at least 3 characters (2 in CJK); never printed, never shown back |
| `discord.listen.places.<channel id>`, `servers.<server id>` | {} | a channel's own rules (`hear: "humans"` opens it to everyone), a server's `only_places` |
| `state.last_chat` | null | where a line she starts herself goes; written by the service |

## 7. The page

`http://localhost:53000` (`chat_port`) redirects to `/use`. Pages: **Use** (`/use`: the Live2D stage, with the paper
doll beside her while a task agent is on, power, mic, text box, camera button, the **Desktop pet** button (only in a
browser on the PC she runs on, §8.2), model picker, the **Her helpers**
card (jobs in flight; Approve / Deny / Answer / Stop for anything waiting on the person), the **Tool dialogue**
card (Professional), cost and latency telemetry, the first-run wizard), **Setup** (`/setup`:
system health, startup checks, brain and models (a switch refused as busy shows **Unlock**), voice adapter grid,
avatar banks, You & Amika (names, city, her clock, "When you go quiet": the silence remarks, "Skip what she just
said": `repeat_filter`), personality, vision, "Text her" (Discord, Telegram, Server channels, Channels open to
everyone, with one **Save & connect** that sends only what changed; the channel editor's **Save channel**, **Remove**
and **Switch back on** and the card's **Test**, **Reconnect** and **Clear the saved list** act at once; §8.3), danger
zone: **Wipe memory** / **Reset everything**
— the first attempt waits up to 12 s for her to finish, a busy answer names what runs and offers **Force wipe (she
stops what she is doing)** — and **Forget one person** (a Discord user id and the typed word `FORGET`, this PC only);
Simple and Professional modes), **Tools** (`/tools`: MCP servers
and task agents with their health, Start and Test; per-tool policies `auto` / `confirm` / `deny`, Add a server and
Raw config (tools.json) in Professional mode; the IoT switch and its safety statement), **About**
(`/about`: MekaHime, supporting the project, licenses), and `/flow` (the interactive architecture map).
`/use?pet=1` is the Use page as her desktop pet window shows it (§8.2): the stage alone on a transparent page.

The light at the top right of every page (`ui/common.js`, `healthCheck`) is green *System Ready*, yellow *Warnings*
or breathing red *System Failures*; click it for the list. It polls: Brain, Memory, OpenRouter key (when a role uses
OpenRouter) or Ollama (when one uses Ollama), Speech / STT, TTS (her voice), Live2D model, every non-green startup
check from `logs/preflight.json`, and configured bots that cannot connect. That is all it shows of the messengers:
a public channel that switched itself off, is closed or paused, accounts made quiet, an advisor with no answer and
an unknown owner show on the launcher's messengers row (`core.light`) and on the Text her card. The first-run wizard
(until `onboarded` is true in `config/build_f.json`) asks the person's name (with a pronunciation guide for her
voice), city and her clock, takes the OpenRouter key if `brain/.env` has none (a green `✓ Key saved … · $N of credit
left`, or why not), warns about an Ollama model under 27B, and runs the same health check. A failed reply's provider
line goes into the Use page's chat log. The browser needs one click on the page before it allows her audio.

## 8. Optional add-ons and their rules

Not installed by the setup (but for discord.py, which "Text her" needs: §8.3); the core runs without them.

- **Tools / MCP** ([docs/TOOLS.md](docs/TOOLS.md)): `config/tools.json`, edited on the Tools page. New servers start
  disabled. She decides in character; a post-speech "clerk" call turns what she agreed to into tool calls, each tied
  to a verbatim quote of the person's request; `confirm` tools wait for the person's approval on the Use page.
- **Task agents** (§8.1, [docs/TOOLS.md](docs/TOOLS.md),
  [servers/openamika-agents/README.md](servers/openamika-agents/README.md)): Hermes Agent and nanoMuse as
  `ask / status / answer / stop` tools, with the paper doll standing in for them on her stage; their URLs, keys and
  start commands live in their entries in `config/tools.json`.
- **Smart home** ([IoT/README.md](IoT/README.md), [docs/IOT_DISCLAIMER.md](docs/IOT_DISCLAIMER.md)): Zigbee plugs via
  mosquitto + zigbee2mqtt + `servers/openamika-iot`. Until the current IoT safety statement is accepted on the Tools
  page, the brain refuses to start or connect any smart-home server, the launcher holds back `services.mqtt` and
  `services.zigbee2mqtt` (pre-flight row `-- IoT safety statement  not accepted (version …)`), and
  `servers/openamika-iot` refuses to start. A new statement version turns IoT off again. Rule 3 of §0 applies: only
  the person turns it on, only harmless devices.
- **Text her** (§8.3, [docs/MESSENGERS.md](docs/MESSENGERS.md)): Discord and Telegram bots, set on Setup → Text her;
  the allow-listed user ids reach her, and on Discord also anyone in a channel the person opened to everyone.
- **Ollama** (Fully Local): §5.4. Only a model of 27B or more (70B or more for the full, reliable experience;
  smaller ones break her character and her format). Next to her on one card, a 27B model needs a 32 GB GPU and a 70B
  one 72–96 GB; otherwise Ollama on a second PC (Setup → Brain takes its URL), or, in almost every case the better
  answer, Semi-Local. Fully Local is slower too (§5.4, *How fast*).
- **Phone**: `Tailscale_Serve_OpenAmika.bat` (needs Tailscale with MagicDNS + HTTPS); one conversation tab at a time.
  A device on the tailnet can do everything her pages offer except set up, test or start a helper: saving the Tools
  page's settings, **Test** and **Start** (`POST /api/build_f/tools/config`, `tools/test`, `tools/start`) answer 403
  `Helpers can be set up and started only on the PC OpenAmika runs on.` (like the desktop pet's buttons, §8.2), and
  so does Forget one person (`POST /api/build_f/forget`: 403 `Forgetting a person works only on the PC OpenAmika runs
  on.`). The rest works from the phone, the Text her card's save, channel editor and Test included: her pages, the
  conversation (`/ws/dialog`), its camera (`/ws/camera`), every setting, approving or answering a helper, accepting
  the IoT safety statement and the smart-home panel; an approval or an acceptance there can start a helper that is
  already set up and enabled on this PC. `/ws/vlm_feed` (the camera's frames and her spoken lines) opens only for a
  caller on this PC itself under a local name (the vision service; her
  own pages opened on this PC pass that too), never over Tailscale. Every page it serves still includes the Tools page,
  whose raw editor shows `config/tools.json` with each value that is or may be a key as `__OPENAMIKA_KEEP_SECRET__`
  (every header; an `env` or `autostart.env` value named or shaped like a key; a value under such a name anywhere in
  an entry: docs/TOOLS.md lists the rule); `HERMES_URL`, the instructions and the session name show unless they look
  like a key, and so does a key written into `args`, a server's `url` or a start command.
  The speech gateway answers a `Host` of `localhost`, `127.0.0.1`, `::1` or an IP address listed in
  `OPENAMIKA_ALLOWED_HOSTS` at any port. A `*.ts.net` name is answered only as Tailscale Serve hands it on: over https
  (Serve sends `X-Forwarded-Proto: https` from 127.0.0.1, which uvicorn takes the scheme from) and with a port in
  `Host` other than `chat_port` (Serve passes the browser's `Host` on with the Serve port, or none on 443; a browser
  that reaches the gateway itself names `chat_port`, and the `.bat` refuses to map a Serve port equal to it). A Serve
  mapping over plain http (`tailscale serve --http`) or for TCP is not answered; the `.bat` maps `--https=8447`, and
  Tailscale Funnel stays off for that port (her pages are for the owner's own devices). Any other `Host` gets 400
  with what to set up (`OpenAmika answers only at localhost and 127.0.0.1. …`; for a ts.net name `OpenAmika answers
  her Tailscale name only through Tailscale Serve over https, on a port other than her chat port …`).
  A reverse proxy of your own needs its names in the environment variable `OPENAMIKA_ALLOWED_HOSTS`, set in the window
  before `Start_OpenAmika.bat`: comma-separated host names (`*.example.org` for every name under it; a name in another
  script in its `xn--` form), answered over http and https alike but only on a port other than `chat_port`, or IP
  addresses, answered at any port and each matching only itself. An entry that is none of these (a URL, a path, a
  bare `*`, `.example.org`, `;` between names, a space or `user@`) is not used, and `logs/speech.log` says so at
  start. The proxy sets these headers itself, from 127.0.0.1: `Host` as the browser sent it, port included (nginx
  `$http_host`, not `$host`), `X-Forwarded-Proto` with the browser's scheme (`$scheme`), never one that came with the
  request, and `X-Forwarded-For`. Otherwise the page's origin is not the address the gateway was reached at: her
  sockets (conversation and camera) and every change her pages send are refused (403), and under a ts.net name her
  pages too (400). A proxy that replaces the `Host` with `127.0.0.1` must at least send `X-Forwarded-For`, or every
  request through it counts as this PC's own (`pet_window.is_local`); never clear `Origin` to make a proxy work. A TCP
  forward (`ssh -L`, `netsh interface portproxy`, `tailscale serve --tcp`) sets none of these and is no reverse
  proxy. The gateway logs once when a request for one of this PC's names carries the `Origin` of a page under another
  name (a page of another site makes that line too; without a proxy nothing needs to change).
  A WebSocket or a POST from a page of another origin is refused (403; programs send no `Origin`), and so is a GET or
  HEAD under `/api/` that a browser sends for a page of another site (`Sec-Fetch-Site` neither `same-origin` nor
  `none`, a foreign `Origin`, or a prefetch of the address itself: `Sec-Purpose` or `Purpose` without `same-origin`;
  a page of hers that the browser prerenders sends both with `same-origin` and is answered); a default port (`:443`,
  `:80`) counts as none in `Origin` and `Host` alike. No response carries CORS headers, and every page and every 304
  carries `Content-Security-Policy: frame-ancestors 'self'` and `X-Frame-Options: SAMEORIGIN`, so no other site can
  show her pages in a frame (the pet window loads the page as its own document, §8.2). The stage backdrop is served
  only as one of the image types its upload takes, with `X-Content-Type-Options: nosniff` and
  `Content-Security-Policy: default-src 'none'; sandbox`.

### 8.1 Her helpers: Hermes Agent, nanoMuse and the paper doll

Separate programs the person installs (Hermes Agent: MIT, Nous Research; nanoMuse: GPL-3.0-or-later); OpenAmika
talks to them over HTTP through `servers/openamika-agents` and never bundles them. The human tutorial is README
"Her helpers" and [docs/TOOLS.md](docs/TOOLS.md). Rule 4 covers every key here: generate a key into a variable,
never echo it, never pass a literal key on a command line, never print `config/tools.json` or a helper's `.env`
back. Rule 2's spirit covers approvals: only the person answers a helper's approval or question (their spoken yes,
quote-checked, or the Use page's buttons); never call `POST /api/build_f/tools/approve` or `/job` for them.

**Hermes Agent** (tested: 0.22.4 and 0.22.7, stable channel; Windows, a normal PowerShell window):

```powershell
& ([scriptblock]::Create((irm https://hermes-agent.nousresearch.com/install.ps1))) -NonInteractive   # HERMES_HOME = %LOCALAPPDATA%\hermes; hermes on the user PATH
# a new window, then:
hermes model                                                  # interactive: OpenRouter, the person's key, "Enter custom model name": z-ai/glm-5
$key = [guid]::NewGuid().ToString('N')                        # 32 hex characters
hermes config set API_SERVER_ENABLED true                     # both go to %LOCALAPPDATA%\hermes\.env
hermes config set API_SERVER_KEY $key
hermes gateway stop                                           # a gateway already running read .env without the key; "No gateway running for this profile" is fine
hermes config set browser.headed true                         # optional: a visible browser (config.yaml)
hermes config set AGENT_BROWSER_HEADED true                   # optional, needed on Windows for that (.env)
```

- `-NonInteractive` is the installer's own switch (`iex (irm …)` cannot pass it, hence the scriptblock form, which
  the installer supports). It skips the installer's two interactive stages, `hermes setup` and `hermes gateway
  install --if-missing`. Run as `iex (irm …)`, the latter asks "Start the gateway now after install?" and "Start the
  gateway automatically on Windows login with a Scheduled Task?", both default yes (`HERMES_GATEWAY_INSTALL_START_NOW`
  / `HERMES_GATEWAY_INSTALL_START_ON_LOGIN` = `0`/`1` preset them). A gateway started then has no API server (no
  key yet), and a running gateway reads `.env` only at its start; the one OpenAmika launches finds it and leaves at
  once, so the card ends `start failed` (see §9). The `hermes gateway stop` line above covers that case.
- `z-ai/glm-5` is not in `hermes model`'s OpenRouter list (0.22.4 and 0.22.7 list `z-ai/glm-5.2` and the `5.3`
  family): the person picks **Enter custom model name** and types `z-ai/glm-5`, so that it matches `HERMES_MODEL`.
- Hermes opens its API server (`127.0.0.1:8642`; `API_SERVER_HOST`, `API_SERVER_PORT`) when `API_SERVER_KEY` is
  usable: 16 characters or more and not a placeholder (`hermes_cli.auth.has_usable_secret`, min_length 16).
  Otherwise the gateway runs without it and logs nothing about it. Every route but `GET /health` needs
  `Authorization: Bearer <API_SERVER_KEY>`; a wrong one gets 401 `Invalid gateway API key (API_SERVER_KEY)`.
- Check by hand: `hermes gateway` (foreground), then `Invoke-RestMethod http://127.0.0.1:8642/health` → status `ok`,
  and Hermes's `%LOCALAPPDATA%\hermes\logs\gateway.log` has `[Api_Server] API server listening on
  http://127.0.0.1:8642 (model: hermes-agent)`. Ctrl+C; OpenAmika starts it from then on. Diagnostics: `hermes doctor`.
- Its data (`.env`, `config.yaml`, `auth.json`, `state.db`, `memories/`, `sessions/`, `logs/`) stays in its home.
  `Auxiliary Nous client unavailable` warnings are harmless with OpenRouter (the launcher hides them).

**nanoMuse** (tested: 1.0.9; its Python runtime `nanomuse serve`, not the nanoMuse Desktop app; not on PyPI), from the
OpenAmika folder (`Nanomuse/` is git-ignored):

```powershell
git clone --depth 1 https://github.com/nano-muse/nanoMuse.git Nanomuse\repo
py -3.11 -m venv Nanomuse\venv
Nanomuse\venv\Scripts\python -m pip install -e "Nanomuse\repo[browser]"   # ~1 min, venv ~310 MB
Nanomuse\venv\Scripts\python -m playwright install chromium               # ~440 MB in %LOCALAPPDATA%\ms-playwright
mkdir Nanomuse\data                                                       # then write Nanomuse\data\config.toml
Nanomuse\venv\Scripts\nanomuse vault set OPENROUTER_API_KEY --config Nanomuse\data\config.toml   # hidden prompt: the person types the key
```

- `config.toml` (TOML: forward slashes in paths): `data_dir = "C:/OpenAmika/Nanomuse/data"` (absolute: nanoMuse
  resolves a relative one from its working folder, and `vault set` writes `vault.enc` / `vault.key` there);
  `[llm] provider = "openai"`, `base_url = "https://openrouter.ai/api/v1"`, `model = "z-ai/glm-5"`,
  `api_key = "{{vault:OPENROUTER_API_KEY}}"`; `[agent] instructions` (who it works for; the bridge has no
  per-run instructions for nanoMuse); `[sandbox] mode = "off"`; `[browser] enabled = true`, `headless = false`;
  `[cloud] required = false`, `sync = false`, `models = false`; `[hub] enabled = false`; `[server] host =
  "127.0.0.1"`, `port = 8787`, `approval_timeout = 600`. The full file is in docs/TOOLS.md.
- Not `api_key = "${OPENROUTER_API_KEY}"`: `launch.py` starts nanoMuse before the brain and never passes
  `brain/.env` on to it (it reads that file only for its own key check), so nanoMuse would start with no key ("No
  model yet"), answer every route, and fail every task.
  `vault set --value` exists but puts the key on a command line: do not use it.
- Check by hand: `Nanomuse\venv\Scripts\nanomuse serve --config Nanomuse\data\config.toml --no-qr --host 127.0.0.1
  --port 8787` → `nanoMuse … is ready.`, and `Nanomuse\data\server_token` exists (written on the first start; the
  printed link carries it: never repeat it). Exit code 98 = port 8787 taken; 78 = security software intercepting
  loopback. A model chosen in nanoMuse's own web app (`<data_dir>\app-settings.json`) overrides `config.toml`.

**`config/tools.json`** (git-ignored; `Copy-Item config\tools.example.json config\tools.json` when it does not exist,
else merge the two entries into its `mcpServers`; the Tools page's Raw config, Professional mode, edits the same
file; the brain re-reads it within 30 s, a Tools-page save at once; the launcher reads it at start):

| key | example value | meaning |
|---|---|---|
| `enabled` (top level) | `true` | the master switch, "Tools enabled" on the Tools page |
| `mcpServers.<name>.command` / `args` / `cwd` | `python` / `["-m", "openamika_agents", "hermes"]` (or `"nanomuse"`) / `../servers/openamika-agents` | the bridge: `python` = the brain's interpreter, `cwd` relative to `brain/`; nothing to `pip install` |
| `….enabled`, `….kind` | `true`, `"agent"` | the card's switch; `kind: agent` makes it a helper and seats the paper doll |
| `….autostart` (hermes) | `{"command": "%LOCALAPPDATA%/hermes/bin/hermes.exe", "args": ["gateway"], "cwd": "%LOCALAPPDATA%/hermes"}` | the helper's own start command; `%VARIABLES%` are expanded in `command`, `args` and `cwd`, and a relative `command` or `cwd` is taken from the OpenAmika folder (launcher and brain alike; `env` values are passed as written); a string with quotes around a spaced path works too |
| `….autostart` (nanomuse) | `{"command": "C:/OpenAmika/Nanomuse/venv/Scripts/nanomuse.exe", "args": ["serve", "--config", "C:/OpenAmika/Nanomuse/data/config.toml", "--no-qr", "--host", "127.0.0.1", "--port", "8787"], "cwd": "C:/OpenAmika/Nanomuse/data", "env": {"PYTHONUTF8": "1"}}` | change `C:/OpenAmika` when the folder is elsewhere |
| `env.HERMES_URL`, `env.HERMES_API_KEY` | `http://127.0.0.1:8642`, = `API_SERVER_KEY` | the key is sent as a bearer on every call |
| `env.HERMES_SESSION` | `openamika` | one continuing conversation; a session a copied Hermes home refuses (409 `profile_mismatch`) is replaced once by `openamika-<pc>` |
| `env.HERMES_PROVIDER`, `env.HERMES_MODEL` | `openrouter`, `z-ai/glm-5` | must match `hermes model`; they price the token totals Hermes reports (ledger phase `agent:hermes`, an estimate) |
| `env.HERMES_INSTRUCTIONS`, `env.HERMES_SURFACE_BROWSER` | the example's text; unset (= on) | sent with every run; `0` stops raising Hermes's browser window |
| `env.NANOMUSE_URL`, `env.NANOMUSE_TOKEN_FILE` (or `NANOMUSE_TOKEN`) | `http://127.0.0.1:8787`, `C:/OpenAmika/Nanomuse/data/server_token` | the token file is read again until it exists |
| `env.NANOMUSE_LANGUAGE`, `env.NANOMUSE_THREAD` | `en` (`ja`, `zh-CN`), unset (= `OpenAmika`) | its reply language; the one thread the bridge uses |
| `….persona_note` | Chinese, `{user_name}` | what she is told about the helper |

**What runs.** `launch.py` starts each enabled agent's `autostart` with the services (hidden, output to
`logs/agent-<name>.log`, health-gated up to 90 s on `HERMES_URL/health` or `NANOMUSE_URL/api/health`, recorded in
`logs/instance.json` so `Stop_OpenAmika` stops it; one already running is used as is and left running). The brain
spawns one bridge per enabled agent over stdio, probes its `health` every 30 s and before every `ask`, relaunches a
helper that is down (detached, so it outlives a brain restart; 90 s grace, at least 120 s apart, at most 3 tries
until the Tools page's **Start**), and polls jobs every 2.5 s. `Stop_OpenAmika` and Ctrl+C kill the brain's process
tree, which includes a helper that brain relaunched; only one relaunched before a brain restart survives them. A job
ends after 900 s at most (`--timeout N` in the entry's `args`), an unanswered approval included (nanoMuse itself
denies one after its `approval_timeout`, 600 s in the tutorial's `config.toml`); a question still open after the
helper's run ended (Hermes's final clarify) is dropped after 30 minutes.

**Verify** (read, never print keys):
- `envs\brain\Scripts\python.exe launch.py --check`: `OK agent hermes  online at http://127.0.0.1:8642` (or `--
  agent hermes  not running — will be started (…)`), `OK hermes key  HERMES_API_KEY is the API_SERVER_KEY in
  …\.env`, `OK agent nanomuse  online at http://127.0.0.1:8787`, `OK paper doll  Host · 64 motions — stands in for her
  helpers on the Use page`.
- While she runs: `GET http://127.0.0.1:53000/api/build_f/tools` → `servers.hermes.kind == "agent"`,
  `servers.hermes.health.ok == true` (`reason`, `detail`, `version`). Its `config` field is `tools.json` with each
  value that is or may be a key as `__OPENAMIKA_KEEP_SECRET__` (every header, an `env` value named or shaped like a
  key; the rule is in [docs/TOOLS.md](docs/TOOLS.md); a key in `args` or a URL still shows): read `servers` only.
  `GET http://127.0.0.1:53000/api/avatar/models` lists `Host` with `"role": "agent"` and
  `"stage": {"scale": 0.42, "nx": 0.84, "ny": 0.7, "head_y": 0.26}`; the Use page's browser console
  logs `[Live2D] agent avatar Host ready (64 motions)`.

**The paper doll on the Use page** (`ui/use.js` polls `/api/build_f/tools` every 2 s while connected, 10 s
otherwise; `ui/live2d-engine.js` draws it): seated bottom-right when the top-level `enabled` is true and any
enabled server is `kind: agent` (healthy or not), after her own model has loaded; gone when none is. Its base motion
is `think*` while any job is not finished, else `idle*`; its own 250 ms state loop alone picks its motions (the
gateway puts every loose motion of a model3.json without `Motions` into one `Idle` group, so `loadAgent` points the
library's idle group, `motionManager.groups.idle`, at a group that does not exist: the library never starts a random
one on the doll). Each new line of the tool dialogue becomes a bubble: hers
(who `amika`: the command she typed, her answers) out of her while the doll plays `listen*`; the helper's (who
`agent`) out of the doll with `talk*`, or the line's mood: `happy*` on a result, `worried*` on an error or a stop,
`surprise*` on a question or an approval. A line marked `"internal": true` (a step of the bridge's own: `sent`,
`started`, `continuing`, `stop requested`, `approval granted`, a session note) gets no bubble. Without a `role:
agent` model there is no doll and no helper bubbles; the **Her helpers** card and (Professional) the **Tool
dialogue** card still show everything.

### 8.2 Her desktop pet window (`pet.py`)

Optional, on Windows and Linux (tested on Windows 11 build 26200 with WebView2 157 and pywebview 6.2.1; on Linux the
contributor's first version ran on Arch Linux / Hyprland native Wayland with pywebview 6.2.1, PyQt6 6.12.1,
PyQt6-WebEngine 6.140.1 and qtpy 2.4.3, and the code as it is now is checked only by linux-check's `pet` job, §5.6, on
GitHub's Ubuntu 24.04 and 26.04 runners under Xvfb, not on a real desktop): her Live2D
stage alone in a frameless, see-through, always-on-top window (the "desktop pet" of AIRI and similar companions).
Nothing else depends on it, and it adds no feature of its own: same page, same dialog socket, same voice, lip-sync and
expressions.

- **Install**: `envs\brain\Scripts\python.exe -m pip install -r brain\requirements-pet.txt` on Windows (pywebview with
  pythonnet; it uses the Microsoft Edge WebView2 Runtime that Windows 11 ships), or
  `envs/brain/bin/python -m pip install -r brain/requirements-pet.txt` on Linux (pywebview, PyQt6, PyQt6-WebEngine and
  qtpy; `PySide6` with `PySide6-WebEngine` also satisfies the Linux import check). `setup_core.py` does not install it.
  On Linux that is about 220 MB of wheels from PyPI (2026-11: PyQt6-Qt6 89 MB, PyQt6-WebEngine-Qt6 117 MB, PyQt6
  9 MB; `manylinux_2_34` on x86_64 and `manylinux_2_39` on aarch64, so glibc 2.34 or 2.39 or newer), PyQt6 and
  PyQt6-WebEngine 6.8 at least (`QWebEnginePermission`). `pet_window.install()` gives pip 1800 s there
  (`INSTALL_TIMEOUT_LINUX_S`; 600 s on Windows) and passes `--only-binary` for the five Qt packages (PyQt6 and
  PyQt6-WebEngine also ship source archives, which pip would otherwise try to build); `wheels_reason()` names an
  older glibc (`os.confstr`) or another machine before pip runs. Its packages' licenses (PyQt6 and PyQt6-WebEngine are
  GPL-3.0) are in `THIRD_PARTY_NOTICES.md`.
- **Start**: `Start_OpenAmika_Pet.bat` (Windows) and `./start_openamika_pet.sh` (Linux) run `launch.py --pet`. The
  pre-flight gets a `pet window` line (`OK pet window  pywebview found: …` on Windows, `OK pet window  pywebview + Qt6
  WebEngine found: …` on Linux; or `!! pet window  pywebview is not installed: …` / `!! pet window  pywebview / Qt6
  WebEngine not installed: …` / `!! pet window  no graphical session (DISPLAY or WAYLAND_DISPLAY); …`; `--check --pet`
  prints it too). When speech answers, the launcher starts `pet.py --url http://localhost:<chat_port>` instead of
  opening the browser: row `pet window` under Core, output in `logs/pet.log`. Closing the window is no failure: the row
  turns grey, `closed; she keeps running. Open it again: <python> pet.py`. It is stopped with everything else (recorded
  in `logs/instance.json`; `pet.py` is in the launcher's `CORE_SCRIPTS` for the grace cleanup, in
  `Stop_OpenAmika.ps1`'s script paths on Windows, and torn down with its process group on Linux). `pet.py` alone opens
  it for an OpenAmika that already runs (`--url` for another address, `--debug` for developer tools); exit 1 when
  `<url>/health` does not answer or the window fails, 2 without pywebview, WebView2 or Qt6 WebEngine, a supported OS,
  or a Linux graphical session (`DISPLAY` / `WAYLAND_DISPLAY`).
- **From the Use page** (**Desktop pet** in the stage's top-right expand menu; `speech/pet_window.py`, loaded by
  `speech/api.py`): her window opens on the desktop of the PC she runs on, so the button shows only when `GET
  /api/pet` answers `supported` (Windows, or Linux with `DISPLAY` or `WAYLAND_DISPLAY`) and `local`: a loopback client,
  no forwarding header (`X-Forwarded-For`, `Forwarded`, `X-Real-IP`, `Tailscale-User-Login`, …) and a `Host` of
  `localhost`, `127.0.0.1` or `::1`. The answer also has `running`, `installed` (pywebview on Windows, or pywebview +
  qtpy + PyQt6/PySide6 QtWebEngineWidgets on Linux, in the window's Python: `AMIKA_PET_PYTHON`, which the launcher sets
  to its own Python, else `brain_python`, else `envs\brain\Scripts\python.exe` on Windows or `envs/brain/bin/python` on
  Linux), `session` (`"pet"`, `"page"` or null: who holds the dialog session) and, on Linux only, `download_mb` (220:
  the install popover then says "A one-time download first … about 220 MB", and the `not_installed` reason names it;
  on Windows the key is absent and the popover keeps `use.html`'s words); on Linux also, while an install runs,
  `installing: true` and `install_mb` (what pip has fetched or taken from its cache so far, read from its log), and
  after one that failed `install_error` (`pet_window.install_state()`). `POST /api/pet/open`
  (`X-Build-F-Action: open-pet`, body `{"power": bool, "mic": bool, "voice_output": bool, "audio": {"mic": "device label
  or empty for default", "speaker": "device label or empty for default"}}`), `/api/pet/close` (`close-pet`) and
  `/api/pet/install` (`install-pet`: pip installs `brain/requirements-pet.txt` into that Python, output in
  `logs/pet-install.log`; on Windows the answer comes when pip is done, on Linux at once, `{"ok": true, "installing":
  true}`, while pip runs on in a thread of its own, `pet_window.install_start()`: a browser may give up on one request
  of half an hour; the page then asks `GET /api/pet` every 2 s, shows `Installing… <n> MB` and opens her window when
  `installed` turns true, or shows `install_error`; a second install meanwhile joins it, and a reload that presses
  **Desktop pet** waits for it) have the same origin and action guards as the other controls plus the local rule (403
  `Her desktop window can only be opened from this PC itself.`). A failure that the page shows is a 200 with `{"ok":
  false, "code", "reason"}`: `busy`, `unsupported` (also an old glibc on Linux), `no_python`, `not_installed` (the
  page then offers **Install and open**), `installing` (open while pip still runs), `closed`, `failed`,
  `install_failed`.
  - *The move*: the tab closes its own dialog socket first (one session at a time), then posts `open`. The gateway
    waits until that session has ended and starts `pet.py --url <chat url> --close-with <gateway pid>`, with
    `--power` / `--mic` for what was on in the tab (never in the page address). While its window lives, `pet.py` holds
    an IPC handle named from 16 hex digits of the install folder's SHA-1: a named Windows event
    (`Local\OpenAmika-pet-<hash>`) on Windows; on Linux a Unix socket file `openamika-pet-<hash>.sock` in
    `ipc_folder()`, which is `$XDG_RUNTIME_DIR/openamika` (else `logs/pet-window/ipc`): `pet.py` makes it 0700 and
    uses no folder that is a link, another user's or open to others, and the gateway asks only such a folder. The
    window owns the name through `flock` on `openamika-pet-<hash>.lock` there (the kernel drops the lock with the
    process). The handle existing means her window is open; setting the event (Windows) or connecting and sending
    `b"close"` (Linux; heard only from a peer of her own user id, checked with `SO_PEERCRED`, and the gateway checks
    the listener's user id the same way) triggers `window.destroy()` (that is `close`, the tab's **Bring her back
    here**). Windows drops the events with the process. On Linux a socket file that a crashed window left behind
    refuses connections, which reads as not open, and the next window (holding the lock) replaces it. Only `ENOENT`
    and `ECONNREFUSED` mean "not open": a timeout or any other error counts as "something is there" (`close` then does
    not report her gone, and stops its own child if it stays). A path longer than a socket address holds (107 bytes)
    is reached through `/proc/self/fd/<n>/<name>`. A second handle, `<name>-ready`, appears when her
    page in the window has called `window.pywebview.api.handover()`, which answers `{power, mic, voice_output?,
    audio?}`. Power, microphone and audio selection transfer once; the voice-output choice also survives a native page
    reload. A muted web page first asks to enable spoken replies. Cancel keeps its media and draft untouched; acceptance
    passes `voice_output: true` through `--voice-output` before the pet connects. Only a successful move updates the web
    toggle, so a failure restores the muted session and a successful return retains the accepted choice.
    Audio labels travel through the child's `AMIKA_PET_AUDIO` environment variable; IDs are profile-specific. A
    selection that the tab cannot name (its ID is not in `enumerateDevices()`, or its label is hidden until a media
    permission is given) travels as an empty label, which is System default: the tab says so after the move and
    keeps its saved selection. WebView2 (and on Linux Qt 6.8+, `QWebEngineProfile.queryPermission(...).grant()`) grants
    host microphone permission without capture so device enumeration works even with the mic off. Her page in the window
    requires a unique label match, applies its own input/output IDs, and calls `handover_done()` after routing succeeds.
    Missing or ambiguous devices, failed output routing, or failed mic capture close the window and restore the browser
    session; a named mic never silently falls back during the move. `open` waits up to 25 s for this acknowledgement.
    Without an audio transfer, a window that at least exists still counts as open after 25 s. Otherwise the process is
    stopped and the answer names `logs/pet.log`. `--close-with` closes the window when the gateway's process ends
    (waiting on the process handle on Windows, or checking `/proc/<pid>/stat` start jiffies on Linux), so a stopped
    OpenAmika leaves no window behind.
  - *While she is out*: the tab shows "Amika is on your desktop" (`.stage-area.pet-away`: its render loop is paused
    with `avatar.setPaused`, the camera is stopped, the top bar is hidden; keyboard focus rests on that title, one
    Tab before **Bring her back here**, so a stray Space or Enter does not call her back) and asks `GET /api/pet`
    every 2.5 s, since her window can also close by itself; the tab then rests, it does not connect by itself. A tab
    that tries to connect meanwhile gets `{"type": "ai_error", "code": "pet_session"}` and close code 1008 instead
    of the "another tab" message.
  - *The way back*: `close` answers `had_session`; the tab connects again only when she was on in her window. The
    microphone is not carried back (a browser tab needs a click for it). A window that an elevated process started
    cannot be closed by a gateway that runs as the normal user: the answer says so (`Her window was started as
    administrator …`), and its own ✕ closes it.
- **The window**: pywebview loads `/use?pet=1` (`frameless`, `transparent`, `on_top`, `easy_drag=False`) in WebView2 on
  Windows or Qt6 WebEngine (`gui='qt'`) on Linux.
  - *Windows*: pywebview's `transparent` alone leaves the WinForms window opaque grey behind the page; `see_through()`
    (pywebview's `before_show`, on the window's thread) paints the form black and extends DWM's frame over the whole
    client area (`DwmExtendFrameIntoClientArea` with -1 margins, and `DWMWA_SYSTEMBACKDROP_TYPE` = none so Windows 11
    draws no backdrop material there). DWM then composes it with per-pixel alpha: the desktop shows wherever the page
    is transparent and her soft edges blend. A colour key (`TransparencyKey`) does not work (WebView2's own surface
    stays dark grey there), and an Edge `--app` window has no transparent mode at all. `PetTransparency` keeps that
    setup for the form's lifetime: it removes this form's pywebview preference handler (6.2.1 otherwise re-enables Mica
    in dark mode), queues UI-thread repairs after preference/display changes, resume, unlock/reconnect and handle
    creation, and detaches its events on disposal. This does not rely on `WM_DWMCOMPOSITIONCHANGED`, which is
    insufficient for modern Windows resume. Offline lifecycle tests are in `tests/test_pet_transparency.py`; the opt-in
    hidden Windows probe and physical acceptance steps are described in
    [docs/PET_TRANSPARENCY_TESTING.md](docs/PET_TRANSPARENCY_TESTING.md).
  - *Linux, Chromium's sandbox*: it has two layers, a seccomp filter on each renderer and namespaces of its own (a
    user and a pid namespace) around them. `pet.py` never switches it off (a person's own `QTWEBENGINE_DISABLE_SANDBOX`
    or `--no-sandbox` is left alone). Where the kernel refuses the namespaces to an unprivileged program
    (`kernel.apparmor_restrict_unprivileged_userns` = 1 on Ubuntu 23.10+ for a program without an AppArmor profile of
    its own, or `kernel.unprivileged_userns_clone` / `user.max_user_namespaces` = 0), Chromium's browser process finds
    that out (its user namespace test) and starts its zygote without them, and her renderer keeps the seccomp filter
    alone: linux-check's second pet run (December 2026, Qt 6.12, Chromium 140, Ubuntu's knob at 1, her profile on the
    QtWebEngineProcess only and the browser process unconfined) saw exactly that, and Chromium did not stop; its pet
    job measures it again with no profile at all and with no user namespaces at all. Two processes make user
    namespaces: the browser process, which with
    Qt WebEngine is `pet.py`'s own Python (the kernel log named `python` at `userns_create`, then `DENIED capable
    sys_admin` in Ubuntu's `unprivileged_userns` profile), and the zygote, a `QtWebEngineProcess`, which makes a second
    one inside the first. So `pet.py --apparmor-profile` (Linux only) prints two profiles like Ubuntu's own for
    programs that need them (`flags=(unconfined) { userns, }`): `openamika-pet-<hash>` (her instance name) attached
    to this folder's `scripts/pet_apparmor.sh` by its real path, and `openamika-pet-<hash>-qtwebengine` attached to
    this install's `QtWebEngineProcess`; README "On Linux" installs both in one file with `sudo tee` and
    `apparmor_parser -r`. The kernel decides a program's profile when it executes it, by the file it was asked to
    execute: for a script that is the script, before its interpreter is loaded (as for Ubuntu's own profiles of shell
    programs), and a program that a profile in unconfined mode executes keeps that profile unless another names it.
    `scripts/pet_apparmor.sh` is `#!/bin/sh` and `exec "$@"` (and exit code 2 with a line when it is given nothing),
    100755 in git, LF like every `*.sh` (`.gitattributes`), and in `tests.yml`'s shellcheck list. `pet.py`'s own first
    line stays `#!/usr/bin/env python3`: Windows' Python launcher (`py pet.py`, a double-click) reads a first line too,
    and that one is among its own commands, where any other would be a program it looks for next to `pet.py`.
    `enter_apparmor_profile()`, the first thing `main()` does as a program (`argv` is None: tests calling
    `main([...])` never exec), puts `pet.py`'s own process under its profile where the knob is 1, the process is
    `unconfined` (`attr/apparmor/current`, else `attr/current`), `sys.orig_argv` exists and `/etc/apparmor.d` has
    files naming this `scripts/pet_apparmor.sh` and this `QtWebEngineProcess` with `userns,`
    (`apparmor_profile_installed()`). First through the script (`script_closed()`, `through_script()`): when the
    script is there with its first line as it ships, it and `sys.executable` may be executed, it runs
    `os.execv(<root>/scripts/pet_apparmor.sh, [<root>/scripts/pet_apparmor.sh, sys.executable,
    *sys.orig_argv[1:]])` with `OPENAMIKA_PET_APPARMOR=path` and `OPENAMIKA_PET_SHELL` (what the environment had of
    `PWD`, `OLDPWD`, `SHLVL` and `_`, which `/bin/sh` may set on the way: dash sets `PWD`, bash the four), and the
    shell executes her window's Python with `pet.py`'s own command line in its place: any brain Python, its options
    (`-X utf8`) kept, the same working directory. Afterwards `pet.py` pops both markers and puts those four back, so
    that her window's programs get the environment it was started with. Nothing asks AppArmor on that way, so
    Ubuntu's `kernel.apparmor_restrict_unprivileged_unconfined` = 1 (26.04's default), which turns an unconfined
    program's request for a profile into a stack (`openamika-pet-<hash>//&unconfined`, whose user namespace still went
    to `unprivileged_userns` and was refused `sys_admin`: linux-check's fourth pet run on 26.04, and its third on
    24.04 with the setting put to 1), does not come into it; in that fourth run her `QtWebEngineProcess`, attached by
    its path, carried its profile's plain label under a stacked parent. The `pet` job's probe (a script in a folder
    named `Open [Amika] {2} (copy)` under a profile of its own, without Qt) and its profile rows measure it on both
    runners, with the setting at the runner's value and at 1. Where that way is closed, the kernel refuses the exec,
    or it gave no profile, `pet.py` says why in `logs/pet.log` and asks AppArmor instead: `exec <name>` written to
    `/proc/thread-self/attr/apparmor/exec` (else `attr/exec`), as `aa-exec` does, `OPENAMIKA_PET_APPARMOR=request`
    and `os.execv(sys.executable, sys.orig_argv)`, which gives the profile where that setting is 0 and the stack
    where it is 1. Each way at most once, never a loop: after the exec it pops the marker and reads its label, and
    `logs/pet.log` says what it came to (her profile and the way it came, a stack with the setting named, profiles
    that are not loaded (ENOENT), a refusal), and the window goes on either way. Both execs keep the pid, process
    group, start jiffies, working directory, environment and standard streams (so `--close-with`, the sockets and the
    single-instance lock, which exist only after it, and `launch.py --pet`'s process group are as before) and the
    command line, whose first word after the script is `sys.executable` (the same Python, its path made absolute).
    For the moment between the two execs the process is `/bin/sh <root>/scripts/pet_apparmor.sh <python> …`, which
    `launch.py`'s process discovery for `--stop`, `--is-running` and a new start's cleanup (`linux_core_script()`)
    reads as that Python's command line, so it finds `<root>/pet.py` then too. A path rule for Python in a profile
    would cover every program of the system's `python3.12`, which her venv's `python` links to. Once her page
    is alive, `say_sandbox()` reads her window's `QtWebEngineProc` processes below `pet.py` in `/proc` (`Seccomp`,
    `NSpid`, `--no-sandbox`) and writes one line (`sandbox_line()`): both layers; the seccomp filter without the
    namespace layer, with why (the kernel setting, or the AppArmor restriction with the profile as the way to the
    second layer); or no sandbox, with who switched it off (`QTWEBENGINE_DISABLE_SANDBOX`, or `--no-sandbox`, which
    pywebview adds itself on Arch, Manjaro, NixOS, RHEL and Pop!_OS). Should Chromium stop her window at its start
    for want of a sandbox it can use (its "No usable sandbox!", or a fatal check of its zygote or namespace sandbox:
    `pet_window.SANDBOX_FAILED`), `pet_window.start()` (the Desktop pet button) and `launch.py --pet`'s row start her
    once more with `QTWEBENGINE_DISABLE_SANDBOX=1`, after the line `SANDBOX_RETRY` in `logs/pet.log`; only once, only
    on Linux, and not when the sandbox was off already. `pet.py` started by hand has no such second start.
  - *Linux, before `webview.start()`* (Qt reads each of these once), `pet.py` decides two more things for its own
    process and says each in `logs/pet.log`. `qt_platform()`: on GNOME's or KDE Plasma's Wayland session
    (`WAYLAND_DISPLAY` and `DISPLAY` set, `XDG_CURRENT_DESKTOP` naming GNOME or KDE, no `QT_QPA_PLATFORM` of the
    person's own) `QT_QPA_PLATFORM=xcb;wayland`, so her window runs through XWayland, where it may stay on top and
    place itself (Qt falls back to native Wayland when its X11 plugin cannot load); other Wayland compositors (Sway,
    Hyprland) stay native and their window rules decide floating and pinning (for example, a rule matching the title
    `OpenAmika`). `compositor_warning()`: on X11 without an owner of `_NET_WM_CM_S<screen>` (asked through libX11 with
    ctypes) the log says she will show in a black box. `logs/pet-window` is made 0700. `prepare_linux()` runs in
    `before_show` on the Qt main thread (avoiding early imports of `webview.platforms.qt`, so `storage_path` stays
    `logs/pet-window/webview`), sets `FramelessWindowHint | WindowStaysOnTopHint`, enables `WA_TranslucentBackground`
    on both `BrowserView` and `BrowserView.webview`, sets a transparent `QColor(0, 0, 0, 0)` page background, sets the
    profile's `persistentPermissionsPolicy` to `AskEveryTime` where Qt has it (6.8+; `ask_every_time()`: Qt keeps no
    permission answer in her profile folder, so her microphone rule below decides every request), moves
    the profile's HTTP cache to `logs/pet-window/webview/http-cache` (Qt's default is
    `~/.cache/<app>/QtWebEngine/pywebview`; pywebview has asked for her page already and the change restarts the
    profile's network side, so her page is asked for again right after it), and places the window from
    `QApplication.primaryScreen().availableGeometry()`. `PetApi.zoom(factor)` dispatches onto the Qt main thread via a
    `QueuedConnection` `QtCore.Signal(float)` and looks up the screen with `QWidget.screen(form)` (pywebview's
    `BrowserView.screen` attribute shadows `QWidget.screen()`). On Linux the page's js_api is `PetApiLinux`, which
    adds `start_move()`: through another queued signal it calls `QWindow.startSystemMove()` on the Qt thread and
    answers whether the desktop took the move (the window manager on X11, `_NET_WM_MOVERESIZE`; the compositor on
    Wayland, `xdg_toplevel.move`).
- **The page** (`<html class="pet">` from an inline script in `use.html`'s head, before the first paint; `use.js`
  "desktop pet"; `openamika.css` `html.pet`): the stage leaves the hidden page layout before her model loads; no nav,
  footer, stage top bar, subtitles, background photo, camera preview, speech bubbles or paper doll, and no first-run
  wizard (meet her on the full page first). Power and mic move into `.pet-bar` (shown on hover; a live mic stays
  visible) next to `full page` and `close`. `avatar.init({fixed: true})`: the model is never dragged or zoomed inside
  the window and no saved view applies, so she always fills it (her `banks.json` `scale`). Her canvas has the class
  `pywebview-drag-region`: dragging her moves the window (pywebview moves it from the page). Where
  `window.pywebview.platform` is `qtwebengine` (Linux), a left press on her calls `start_move()` instead: its listener
  on the canvas runs before pywebview's on the body, which looks for the drag region at each press, so it takes the
  class off for that press; when `start_move()` answers no, the class comes back for the next press. The wheel calls
  `window.pywebview.api.zoom(f)`: the window
  grows or shrinks around her feet, at least 160×240, at most the screen's work area. `full_page()` closes the window,
  then opens `/use` in the default browser (one `/ws/dialog` at a time: a second gets `OpenAmika is open in another
  tab`).
- **State**: `logs/pet-window/window.json` (x, y, width, height in pywebview's logical pixels, written 0.6 s after
  the window stops moving and on close; when its centre is off every screen, 320×560 at the bottom right of the
  primary screen's work area) and `logs/pet-window/webview/` (its WebView2 or Qt6 WebEngine profile: localStorage and a
  cache that holds her model, about 150 MB; on Linux in `webview/http-cache`, and `logs/pet-window` is 0700 there).
- **Microphone and sound**: on Windows, the window grants WebView2's `Microphone` permission to its own origin only
  (`PermissionRequested`), when the page asks for it (the person clicked the mic, or the page that sent her to the
  desktop had it on); every other permission keeps WebView2's prompt. On Linux, pywebview's Qt backend (6.2.1,
  `webview/platforms/qt.py`, `BrowserView.__init__`) appends `--use-fake-ui-for-media-stream` to
  `QTWEBENGINE_CHROMIUM_FLAGS` right before it creates the web profile, and with that switch Chromium grants
  `getUserMedia` (microphone and camera, any page) without asking Qt. `pet.keep_media_requests_asked()` wraps
  `webview.util.environ_append` before `webview.start()` (qt.py imports it by name) and drops that one switch; every
  other switch, and the person's own value of the variable, stays. `prepare_linux()` then disconnects every handler of
  `featurePermissionRequested` and `permissionRequested` (pywebview's `BrowserView.WebPage.onFeaturePermissionRequested`
  grants mic and camera to all origins) and grants the microphone to the same origin only, denying all other
  requests: on Qt 6.8+ through `permissionRequested` (`QWebEnginePermission.grant()` / `deny()`), on an older Qt
  through `featurePermissionRequested` (`QWebEnginePage.Feature.MediaAudioCapture`). Each request the rule answers
  is one line in `logs/pet.log` (`permission_line()`: `pet: http://localhost:53000 asked for MediaAudioCapture:
  allowed`, or `… refused (her window gives the microphone to her own page only)`), written after the answer and
  never raising into Qt. When the audio hand-over's pre-grant fails, the log says why and her page gets the same
  `audio_error` as on Windows. When the variable still has the switch as the window shows (the person set it, or a
  pywebview that adds it another way), `logs/pet.log` says that the rule does not hold. linux-check's `pet` job asks
  for the microphone and the camera from her origin and from `127.0.0.1` in the window (Chromium's fake devices) and
  reads both what each page got and the rule's line in `pet.log`. With `AskEveryTime` (above) a second window on the
  same profile folder asks the rule again; the pet job checks that, and that Qt left no file about permissions in
  `logs/pet-window/webview`. pywebview also adds `--no-sandbox` on Arch, Manjaro, NixOS, RHEL and Pop!_OS (qt.py,
  read, not run: the pet job runs on Ubuntu), so there her page's renderer runs without Chromium's sandbox, and
  `pet.log`'s sandbox line names that switch. WebView2 lets
  audio start without a click (a new
  `AudioContext` runs at once), so her voice needs no click on the window. pywebview passes WebView2 its own browser
  arguments, so `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS` has no effect on the Windows window (checked on the browser
  process).
- **Limits**: the see-through part of the window still takes clicks (no click-through yet); Windows and Linux only
  (macOS is not supported); Windows 10 and Windows 11 before 22H2 are untested. On Linux under native Wayland (with
  `QT_QPA_PLATFORM=wayland` on GNOME or KDE Plasma, or on another compositor) a client may not place itself or stay
  above others: her saved position is not restored and she is not kept on top unless the compositor's window menu
  or rules do it (README "On Linux"); dragging her works there through `start_move()`. X11 transparency needs a
  compositor; Qt 6's xcb plugin needs `libxcb-cursor0`. A Qt that is installed but cannot load makes `pet.py` exit 2
  with the `ImportError` itself: for a missing system library without the pip line, and for one of Qt's own files
  (`qt_own_file()`: a `libQt6…` library or a file in PyQt6's folder, after a pip that was stopped half-way, say) with
  `pip install --force-reinstall -r brain/requirements-pet.txt`. To check the page without opening a window on
  someone's screen, load `/use?pet=1` in headless Chromium / Microsoft Edge with `--mute-audio`.

### 8.3 Text her: Discord and Telegram (`messengers/`)

One process, `messengers/service.py` in `envs/speech` on port 5215, holds a Socket.IO link to the brain (WebSocket,
no `Origin`), the Discord bot (discord.py: since v1.1.4 the setup installs it from `speech/requirements.txt`;
`messengers/requirements.txt` installs it alone, `envs\speech\Scripts\python.exe -m pip install -r
messengers\requirements.txt`, on Linux `envs/speech/bin/python -m pip install -r messengers/requirements.txt`), the
Telegram bot (the Bot API over HTTPS, no library) and an HTTP API for the Setup
page and the launcher. The person's guide is [docs/MESSENGERS.md](docs/MESSENGERS.md), with every key in its
reference part; the settings are in §6. Rule 9 of §0 covers every switch here. Tested offline only: the tests stand
in for Discord, Telegram and every model (discord.py 2.7.1; `tests/test_messengers_real_discord.py` runs the bot on
discord.py's own client, objects and HTTP code, with Discord's payloads in place of the gateway and the API;
`tests/test_two_clients.py` runs the real brain); nothing here was tried on a real community server or measured with
her own model as an advisor.

**What runs.** Her text turns go one at a time, for every chat together (`Outbox`). A turn from a channel open to
everyone waits for every other turn, at most 50 wait at once, and one that waited past its `max_wait_s` is dropped;
any turn is given up after 150 s (`TURN_TIMEOUT_S`). Each message reaches the brain as `message {text, turn_id,
context, channel, origin}`. The brain answers `busy` instead of starting a turn while a stage turn is being written,
is waiting for its `protect` (10 s), or is finished with its voice not played yet (65 s); the Outbox sends it again
after 1, 2, 4, 5, 5 … s. A turn `dropped` before she said anything is sent once more under a new turn id. A save
restarts a bot only when its token, its allow list or (Discord) `discord.listen` as stored changed
(`service.connect_settings`), and the restart keeps the channels that switched themselves off, the quiet accounts,
the budgets and counts, and each channel's background lines (`DiscordBot._carry_over`, `_room`). A channel open to
everyone opens only while `public_enabled` is saved, an owner is known (`discord.owner`, else the only allowed
account that is not a bot), the brain's health answer lists `"features": ["origin"]`, and a post check is chosen,
can be asked and has not left a question unanswered for the last 300 s (`CHECK_RETRY_S`; a Test that answers lets
go of it), or the channel has `unchecked: true`; otherwise she is deaf there and `live.discord.blocked` says why.
The check of one turn takes at most 60 s (`POST_CHECK_MAX_S`), and with no answer nothing of the turn is posted.

**Who sees what** (`DiscordChat.origin`, `brain/f_origin.py`). His DMs, the people on the allow list in his server's
channels, Telegram, the stage and `POST /api/text` are his company, audience `owner`; Telegram, and Discord for a
person while no owner is known, send no `origin` at all. A DM with someone else is `dm:discord:<id>`, a bot account
in a server channel `room:discord:<channel id>`, and everyone in a channel open to everyone, him included,
`public:discord:<channel id>`. A turn outside `owner` sees only its own audience's history and recall and gets no
tools block (§1). A `public:` or `room:` turn is archived only with `origin.remember: true` (a channel's `remember`;
never sent for a room) and is never recalled in his company; a guest's DM, a bot's DM too, is archived and recalled in
his company under the guest's name. The clerk acts only on a turn whose `speaker.owner` is true, so a friend's request
in his server is never handed to a helper. Her notes for a turn (`context`) are the Chinese of `turn_context` and
`_public_turn_context` in `messengers/core.py`.

**Routes.** The service: `GET /health` (`light`), `GET /api/status` (the settings with tokens masked and `never_say`
as a count, `limits`, `live`), `POST /api/config` (a save, whole or not at all; answers the status and `saved`),
`GET /api/channels`, `POST /api/advisor_test {"use": "chime" | "post"}`, `POST /api/text {"text"}`; each POST needs
`X-Build-F-Action: messengers` and a JSON body of at most 65536 bytes, never an `Origin`, a local `Host`. The gateway
passes the page's on: `GET` and `POST /api/build_f/messengers`, `GET /api/build_f/messengers/channels` (without the
service's `people`), `POST /api/build_f/messengers/advisor_test`, all open to a phone over Tailscale; the save and the
Test hold the card's own lock (409 `Another change of the Text her card is still being applied. Try again in a
moment.`), never the shared gate of a wipe. `POST /api/build_f/forget` (gateway, this PC only: 403 `Forgetting a
person works only on the PC OpenAmika runs on.`) forwards `{"account": "<digits>", "confirmation": "FORGET"}` with `X-Build-F-Action:
forget-person` to the brain's route of that name. The brain's `POST /api/build_f/advise` (header `advise`) has no
gateway route: pages cannot reach it ([brain/PROTOCOL.md](brain/PROTOCOL.md)).

**Verify** (read; never print a token or `never_say`):
- The launcher's messengers row: `ready · Discord @<bot>` (and `· Telegram @<bot>`), `no bot set up — Setup
  page → Text her`, or `Discord: …` with what needs a look (`1 public channel(s) switched off`, `1 public channel(s)
  closed: she does not know which account is you`, `post check: her own model did not answer in time; the channels
  it checks stay closed for 5 minutes`, `she does not know which allowed account is you: Setup → Text her → your own
  Discord user id`).
- `GET http://127.0.0.1:5215/api/status` → `discord_library: true`, `live.discord.connected: true`,
  `live.discord.listen` `"on"` (or `"mention-only: the Message Content Intent is not granted"`), `live.discord.owner`
  `"set"` / `"the only allowed account"` / `"not set"`, `live.discord.public_ready` `{owner, brain, check, …}`, and
  `blocked`, `paused`, `tripped`, `quiet`, `advisors` empty when nothing needs a look.
- `GET http://127.0.0.1:5202/api/evo/health` → `"features": ["origin"]`.
- `logs\messengers.log`: `brain: linked (http://127.0.0.1:5202)`, `brain: it keeps audiences apart (features:
  origin)`, `discord: online as @<bot> (<id>) · listening in server channels`; a turn in a listed channel `discord
  #lobby (place: hear humans, no name wake, replies): addressed · @<handle>`; a check `discord: post check brain:
  P(problem) 0.03 in 610 ms; decider at caution 0.70: posts`.

## 9. Troubleshooting

Start with `envs\brain\Scripts\python.exe launch.py --check` (Linux: `envs/brain/bin/python launch.py --check`), then `logs\<name>.log` of the red row.

**Seen most often in the first days** (the MekaHime Discord's #openamika channel and help desk, 2026-11-05 onward;
each entry below was checked against the code):

- **The ZIP instead of the clone.** `Code → Download ZIP` (`OpenAmika-main.zip`) and the v1.0.0 release zip unpack
  into a nested folder (`…\Downloads\OpenAmika-1.0.0\OpenAmika-1.0.0`, `OpenAmika-main\OpenAmika-main`): from the
  outer folder `The argument 'scripts\setup_windows.ps1' to the -File parameter does not exist` and, later, `The term
  'envs\brain\Scripts\python.exe' is not recognized …` → `cd` into the inner folder, or move it to `C:\OpenAmika`
  (§5.1); better, clone. The setup itself now prints the exact `cd` line when its window is elsewhere. The v1.0.0 zip also carries the older README with Miniconda steps (`conda create -y -p
  envs\brain python=3.11`): `'conda' is not recognized as an internal or external command` and Anaconda's terms prompt
  belong to that guide, not to her → follow the current README; conda is not needed (`setup_windows.ps1` makes the
  environments; conda ones already made are used as they are, §5.2).
- **Windows Defender quarantines the ZIP on download** (`Trojan:Script/Sabsik.FL.A!ml`, also seen as
  `Trojan:Script/Wacatac.B!ml`; Chrome may block the same download; 2026-11-05/06, GitHub issue #2) → a cloud
  heuristic verdict on the scripts (the IoT admin script's download-then-install-a-driver step is the likely trigger),
  not malware: MekaHime's own Defender scans of the same ZIP found nothing, and by 11-07 the download passed again.
  Clone with git instead; a quarantined copy can be restored under Windows Security → Protection history. Never add an
  antivirus exclusion for the person; let them decide.
- **Downloads crawl at ~50 KB/s** during `setup_windows.ps1` (`BAAI/bge-m3`, `Qwen/Qwen3-VL-2B-Instruct`) or
  `setup_tts.py` → Hugging Face throttles unauthenticated downloads and refuses them past a quota (HTTP 429). A free
  read token lifts it: the person pastes one when `setup_core.py` asks at its start (saved for later runs), or
  `$env:HF_TOKEN = "hf_..."` in the same window before the setup (huggingface.co/settings/tokens; `huggingface_hub`
  reads the variable, `setup_tts.py` says where its token came from). The progress lines show the speed and name the
  token when a Hugging Face download runs under ~300 KB/s; a re-run continues the `.part` files. Check it is not the line itself
  first (one "slow setup" was a game updating in the background). SenseVoiceSmall comes from ModelScope, unaffected.
- **`ERROR: [Errno 13] error while attempting to bind on address ('127.0.0.1', 53000): an attempt was made to access a
  socket in a way forbidden by its access permissions`** (in the dashboard's speech row or `logs\speech.log`; the
  browser never opens; `launch.py --check` used to say the port was free, because it only connected) → Windows reserved
  that port for Hyper-V / WSL2 / Docker Desktop: `netsh interface ipv4 show excludedportrange protocol=tcp` lists the
  ranges. Set `chat_port` in `settings.json` to a port outside them (ports below 49152 rarely are) and start again:
  the URL she opens, `Stop_OpenAmika.ps1` and `Tailscale_Serve_OpenAmika.bat` all read `chat_port`. The same error
  on 5202, 8011, 8014 or 8002 → `brain_port`, `embedder.port`, `vision.port`, the TTS port (§6). (`net stop winnat`
  then `net start winnat` as administrator frees the dynamic ranges until the next reboot; the new port is the
  lasting fix.) Since 2026-11-09 the launcher does this itself, at `--check` and at every start (§5.5): the dashboard
  and `--check` name the new port and `settings.json.bak` holds the old file.
- **The key is pasted, but the light says `OpenRouter key  no key saved`** (or `launch.py --check`: `-- API keys  no
  OpenRouter key yet`) → the brain saves it into `brain/.env` and applies it at once (§5.4). Look (never print) for a
  line `OPENROUTER_API_KEY=…` in `brain/.env`: present → stop her and start her again (the light caught up after a
  restart for everyone who reported this); absent → the brain was not answering when it was saved: paste it on
  Setup → Brain, or put it in the file by hand. A key saved on the page now applies at once and answers with the
  account's balance (§5.4).
- **The key is saved, and every reply is an error.** Three causes seen: the OpenRouter account has **no credits** (a
  key alone is not enough; OpenRouter is prepaid: people added $5–10 and she answered; the Use page's *Session cost*
  tile stays at 0 until then); a model chosen on Setup → Brain that **OpenRouter no longer offers** (one person had
  picked a `qwen3-235b` entry that had left the catalog) → Setup → Brain → *Switch back to the OpenRouter preset*;
  an error right after **switching models or keys** → stop her and start her again. OpenRouter's own answer is in
  `logs\brain.log`, and now also in the Use page's chat log (`OpenRouter (HTTP 402): …`); the balance shows next to the
  saved key and a model gone from the catalog is red in the health light (§5.4).
- **Fully Local with a model under 27B** (`qwen3:4b-instruct` and `qwen3:14b` were the ones tried) → she says only her
  catchphrase ("You Holy Big Fat Ass"), answers in one line, gets stuck on one subject, **switches to Chinese** in
  the middle of a conversation (her prompts are Chinese; a weak model drifts into them), or takes 10 s a reply → not a
  fault to debug: §5.4 (27B or more, or Semi-Local). On a 16 GB card or less Fully Local is not an option; Semi-Local
  is. The wizard and Setup → Brain now warn before such a model is used.
- **No NVIDIA card** (AMD, Intel, Apple) → her ears, memory and voice need CUDA for speed, not for correctness:
  `--cpu` for both setups (§5.6), eyes off. Whether Ollama uses an AMD card is Ollama's own business (its ROCm
  builds), separate from her parts. Otherwise the hosted version at mekahime.com/amika.
- **Linux: `cannot create a venv with pip` (`ensurepip` missing) or Python 3.11/3.12 not found** → Ubuntu 24.04:
  `sudo apt install git python3.12 python3.12-venv`; Ubuntu/Debian with 3.11:
  `sudo apt install git python3.11 python3.11-venv`; Ubuntu 26.04 (its `python3` is newer, apt has no 3.11 or 3.12):
  uv from its installer, then `~/.local/bin/uv python install 3.11`; Arch (system `python` is 3.13+) or any distro
  with `uv`: `uv python install 3.11` (§5). When uv is installed but its 3.11 is not, the setup's message names that
  uv's path in the command to type.
- **The console closes before the error can be read** (`Start_OpenAmika.bat` double-clicked) → since 2026-11-09 the
  launcher's window stays open after a failure and names `logs\launcher.log` (§5.5). Otherwise run it from a
  PowerShell window in the folder (`.\Start_OpenAmika.bat`) after stopping any earlier instance: the dashboard names
  the red row and its `logs\<name>.log`.
- **Her voice spells an all-caps word letter by letter** (`YOUR` → Y-O-U-R) → the voice engine reads capitals as an
  acronym; it is the LLM writing in capitals, not the setup. `speech/tts_text.py` now lower-cases a word of three or
  more capitals before the voice step (acronyms such as TTS, GPU, NVIDIA, RTX stay, and so do the ones in
  `"tts_keep_caps"` of `config/word_replace.json`, and words with a digit attached), turns dashes into commas and an
  ellipsis ("dot dot dot") into a full stop. A word that must be said another way still gets an `llm_to_tts` rule.
- **Python 3.13 or 3.14 only** → `[setup] Python 3.11 was not found. … Python 3.13 and newer do not work: her voice
  server needs numpy 1.26.4 …` → install 3.11 next to it (3.12 also works); both can stay installed.
- **Any drive is fine**: `D:\OpenAmika` works like `C:\OpenAmika` (the launchers use their own folder, `%~dp0`); only
  the path's length and OneDrive matter (§5).

**Setup (`setup_windows.ps1` / `setup_core.py`)**

- `[setup] Python 3.11 was not found.` → install Python 3.11 64-bit, open a new window, run again.
- `!! brain|speech recognition|memory (embedder)|vision (her eyes)  …: these do not import: X (…)` → a pip install
  failed or was interrupted: run again (a package that is installed but damaged is installed again by itself), then
  with `--reinstall`; read the pip error above the summary (disk full, network, a proxy).
- `… The filename or extension is too long …` in any import row (also the voice server's `!! imports`, and
  `launch.py --check`'s embedder or vision check) → the folder path is too long for Windows' DLL loader, long paths
  on or off: move OpenAmika to a short folder such as `C:\OpenAmika` and run both setups there. Re-running in place
  (or `--reinstall`) cannot fix it.
- `!! … does not see the GPU (CUDA)` → NVIDIA driver too old or missing (`nvidia-smi` must work): update it and run
  again, or use `powershell -ExecutionPolicy Bypass -File scripts\setup_windows.ps1 --cpu`.
- `!! speech model  speech/models/ is not complete …` → ModelScope or Hugging Face unreachable: run again (finished
  files are kept), or download the six files by hand from https://www.modelscope.cn/models/iic/SenseVoiceSmall into
  `speech/models/` and run `python scripts\download_sensevoice.py --verify`.
- `!! memory model|vision model  … could not be downloaded` → Hugging Face unreachable, or the disk is full: run again.
  `… could not be downloaded as pinned: …` → the address served other bytes than the pinned ones, or none: the row
  says what to do (`HF_ENDPOINT` names a mirror that does not serve the pinned files: another one, or huggingface.co;
  without a mirror, `git pull`). `… cannot be used as pinned: … could not be moved to …openamika-set-aside… …` → the
  model's folder holds a file or folder its pinned commit does not have, and another program has it open (a running
  OpenAmika, say): stop that program, or move what the row names out of that folder, and run again.
- `!! settings.json  settings.json names X as Y, which does not exist: point Y at envs\…` → set it to the environment
  the row names, or delete `settings.json` and run the setup again. `-- settings.json  existing, not changed; it
  names envs\… (see the … row), which is not made yet` → fix that environment's row; settings.json is fine.
- `WARNING: this folder is synced by OneDrive` / `… is N characters long. Windows cannot load some program files
  (DLLs) …` / `Windows long paths are off` → move the folder (for example to `C:\OpenAmika`) and run again.

**Her voice, her Live2D model and the paper doll (`setup_tts.py`)**

- `!! voice MekaHime_Amika  not downloaded: her license was not accepted …` (also `!! Live2D model Amika …`,
  `!! paper doll Host …`) → the person must type `yes` (§0 rule 2), or `--accept-voice-license` after they accepted.
- `… Hugging Face refused the download (HTTP 401): MekaHime/MekaHime_Amika is not public yet …` → set `HF_TOKEN` to a
  read token of an account with access; `… did not accept your Hugging Face token (from HF_TOKEN) (HTTP 401) …` → the
  token is wrong or expired; `… the account of your Hugging Face token … cannot read MekaHime/MekaHime_Amika (HTTP 403|404)`
  → that account has no access.
- `… Hugging Face has no <file> at revision a3934e5a of MekaHime/MekaHime_Amika (HTTP 404 …): update OpenAmika (git pull)`
  → the pinned revision changed upstream; update the checkout (§5.7). For the paper doll the revision named is
  `PAPER_DOLL_REV`'s.
- `… download failed after 4 tries: <url>: <error>. Check the internet connection …` → run again; it resumes. If
  huggingface.co is blocked where the person is, set `HF_ENDPOINT` to a mirror (§5.3).
- `… SHA-256 mismatch … The file at that address is not the pinned one. Files already in place are kept …` → the
  bytes differ from the manifest: run again; if it repeats, update OpenAmika; never edit the manifest to make it pass.
- `!! venv|torch|packages|imports …` → the voice server's environment: run again (`--reinstall` runs the pip steps
  again, torch with `--force-reinstall`). An `!! imports` row ending `installed but damaged: <python> -m pip install
  --force-reinstall --no-deps <name>==<version> …` → run exactly that command, then the setup; one ending `the folder
  path is too long for Windows …` → move the folder (above). `the voice engine needs Python 3.11 or 3.12` → run it
  with `envs\brain\Scripts\python.exe` or `--python <path>`.
- `-- launcher  services.tts runs …, not this server` / `tts_character is …` → `settings.json` does not start this
  voice server: copy `services.tts` and `tts_character` from `settings.example.json`.

**Launcher and services**

- `OpenAmika could not start: settings.json not found — run the setup first: …` → §5.2.
- `!! brain python  missing: … — run powershell -ExecutionPolicy Bypass -File scripts\setup_windows.ps1 …` (also
  speech, embedder, vision) → §5.2, or fix the path.
- `!! required files  speech/models/model.pt (speech recognition model …)` → §5.2 (it downloads SenseVoiceSmall).
- `!! TTS (voice)  her voice server is not installed — run … scripts\setup_tts.py` / `… is incomplete (GPT-SoVITS
  missing) …` → §5.3.
- `!! her voice  vendor\tts-engine\Speakers\MekaHime_Amika is not installed (no character.json) — run …` → §5.3.
- `!! Live2D model  no Live2D model in avatar/models/: the stage stays empty — run …` → §5.3 (or put another Cubism
  model folder in `avatar/models/`).
- `!! TTS (voice)  port 8002 answers but has no voice MekaHime_Amika (another voice server, OpenSakura's for one?) — …`
  → something else answers `/ping` on her voice port, and `GET /api/characters` does not list her voice (OpenSakura's
  voice server also defaults to 8002). Stop it, or move hers: the port in `tts_url` and in `services.tts` (`--port`,
  `health`) of `settings.json`.
- `-- API keys  no OpenRouter key yet …` → §5.4. `!! Ollama  not answering at …` → start Ollama (or fix its address
  on Setup → Brain); `!! Ollama model X  not pulled — ollama pull X …` → run that.
- On Ollama she is slow → `ollama ps`: a CPU/GPU split under `PROCESSOR` instead of `100% GPU` means the model does
  not fit next to her (the tables in §5.4); with `100% GPU`, slow replies after an interruption, or while she saves a
  memory or reflects, are her roles waiting for one another on the one model (§5.4, *How fast*), not a fault. On
  Ollama she is out of character, forgets, or her lines come out broken → the model is under 27B: §5.4.
- `!! her clock  <python> has no time-zone database (the tzdata package), so the brain cannot start — …` → Windows
  has none of its own and the brain builds its zone at import: run the setup again, or `<python> -m pip install
  tzdata` (it is in `brain/requirements.txt`). `-- her clock  build_f.json timezone 'X' is not a time zone (…) — the
  brain falls back to Asia/Tokyo` → only the name is wrong: the wizard on the Use page sets it again.
- `!! LLM server  not answering at …` → start the model server, or fix its address on Setup → Brain; she cannot
  answer until then (the brain row says so), and Setup → Brain → OpenRouter → *Switch back to the OpenRouter preset*
  takes her off it. While she runs, each turn then ends with `Your model server: nothing answers at … — is it
  running?` in her chat, the header light shows `LLM server  not answering at …`, and memory work waits and is tried
  again. `!! LLM model X  not listed by the server` → load that model on the server. `!! LLM server  …
  asks for an API key (HTTP 401) and none is saved for it` → enter the key with that address on Setup → Brain. `OK
  LLM server  answers at … (it asks for its key, which this check does not send)` is normal for a server whose key
  is saved. `!! LLM server  … is a public address … plain http is for a server on this PC or your own network` →
  use its `https` address (§5.4).
- On an OpenAI-compatible server her replies are cut off or she forgets the start of her instructions → the server's
  context is under 16k tokens (§5.4). She says nothing and `logs/brain.log` has `[compat] … used its whole answer
  budget thinking` → the model thinks too long for that role: turn its thinking off on the server or pick another.
- `OK brain port|web/speech port|…  N held by this OpenAmika (running)` → she is running from this folder: fine.
  `!! brain port|…|messengers port  N is in use by pid P (name)` → another program (or another OpenAmika checkout,
  which uses the same default ports) holds the port: stop it, or give one of them other ports in `settings.json`
  (`brain_port`, `chat_port`, `messengers_port`, `embedder.port`, `vision.port`, and the TTS port above). `… held by
  pid P (python.exe) started from an administrator window …` → close that window or run `Stop_OpenAmika.bat` as
  administrator.
- Dashboard `tts  exited with code 2 — see logs/tts.log` and in the log `no speakers in …\Speakers (each needs
  character.json, the .ckpt/.pth weights and references/emotions.json; run scripts/setup_tts.py)` → her voice is
  missing: §5.3. `--character MekaHime_Amika not found` → the voice folder name differs from `tts_character`.
- `embedder  no answer after 600s — still running, see logs/embedder.log` → usually the first start downloading
  bge-m3 (`[setup] downloading N of the 11 files of BAAI/bge-m3 at its pinned commit 5617a9f61b02 …`; a model chosen
  in `settings.json` logs `… is not in the Hugging Face cache yet: downloading it once`): wait; `setup_core.py` avoids
  this. `[embed] BAAI/bge-m3 cannot be loaded at its pinned commit: …` in that log → a pinned file is missing or
  different and could not be downloaded, or the folder holds a file the commit does not have (`… (model.safetensors):
  move it out of that folder`): run `setup_core.py`, which downloads, checks and sets aside what it must (into
  `openamika-set-aside/<commit>/` next to `snapshots/`); offline (`HF_HUB_OFFLINE` or `TRANSFORMERS_OFFLINE`), the
  start downloads, moves and writes nothing.
- `speech  exited with code N — see logs/speech.log` (the browser never opens) → SenseVoice files missing or CUDA
  torch broken in `envs/speech`: `powershell -ExecutionPolicy Bypass -File scripts\setup_windows.ps1 --check`, then
  the setup without `--check`.
- `vision  exited …` → out of VRAM is the usual cause: `"vision": {"enabled": false}` or a smaller model. A traceback
  in `logs/vision.log` that ends in `setup_core.py`'s `pinned_snapshot` (last line `… SetupError: …`) → the same as
  the embedder's `cannot be loaded at its pinned commit` above, for Qwen3-VL-2B: run `setup_core.py`.

**Her helpers (§8.1)** — the pre-flight rows, the Tools card's tag and detail (also in `logs/brain.log` as
`[tools] <name>: UNREACHABLE — <detail>`), and what she relays:

- `-- hermes key  API_SERVER_KEY in <home>\.env is missing, shorter than 16 characters or a placeholder, so Hermes
  never opens its API server and she cannot reach it — …` → the person sets a key (§8.1); a gateway already running
  reads it only at its start, so stop it (`hermes gateway stop`, or end `hermes.exe`), then **Start** on the card.
  The card offers **Start** only while nothing answers (not for a helper that refuses tasks, rejects the key or has
  no model: that one is running already).
  The Hermes home is found from the autostart's env `HERMES_HOME`, its `cwd`, the folder above `bin\hermes.exe`,
  `HERMES_HOME`, then `%LOCALAPPDATA%\hermes`; a key set in `config.yaml` (`gateway.api_server`) is not checked.
- `-- hermes key  HERMES_API_KEY in config/tools.json is not set yet: …` (the example's placeholder) or `-- hermes key
  tools.json HERMES_API_KEY differs from API_SERVER_KEY in <home>\.env — Hermes will reject her` → make them equal,
  without printing either; the card says `Hermes is running but rejects the API key (HERMES_API_KEY in
  config/tools.json must equal API_SERVER_KEY in the .env of the Hermes home, %LOCALAPPDATA%\hermes\.env by
  default)`.
- `!! agent hermes|nanomuse  not running, and its start command does not exist: <path> — install it, or fix
  "autostart" in config/tools.json` → install it (§8.1) or correct the path. `!! agent …  not running at
  <scheme://host:port> and no autostart configured (Tools page)` → add `autostart` or start it by hand. `-- agent …
  not running — will be started (…)` is informational and turns green when it answers.
- Card `agent unreachable`: ``Hermes: nothing answers at http://127.0.0.1:8642 (…) — is `hermes gateway`
  running, with an API_SERVER_KEY of 16 or more characters in its .env? …`` → not running, or running without its
  API server (no `[Api_Server] API server listening …` in its `logs\gateway.log`): the key rule above.
  ``nanoMuse: nothing answers at http://127.0.0.1:8787 (…) — is `nanomuse serve` running?`` → read
  `logs/agent-nanomuse.log` (exit code 98: port 8787 taken; `config.toml is not valid TOML`: backslashes).
- Card `agent starting…` (`starting <name> (Ns): <command>`) → wait, up to 90 s. Card `start failed`: `could not start
  <name>: FileNotFoundError …`, `<command> exited with code N — see logs/agent-<name>.log`, or `<name> did not come up
  after 3 start attempts (…) — see logs/agent-<name>.log; press Start to try again` → read that log.
- Hermes `… exited with code 0` with `The host gateway already serves profile 'default' — nothing to start` in
  `logs/agent-hermes.log` (0.22.4), or `exited with code 1` with `A gateway is already running` (0.22.7), while
  nothing answers on 8642 and `launch.py --check` says `OK hermes key` → a gateway started before `API_SERVER_KEY`
  was set (the interactive installer's "Start the gateway now?", or the person's own) is still running without its
  API server: `hermes gateway stop`, then **Start** on the card.
- Card `agent refusing tasks`: `Hermes <v> is running but refused the last task (Hermes refused POST /v1/runs: HTTP
  429|409|503 …); check the Hermes gateway and HERMES_SESSION — a task it accepts clears this` → wait (it also clears
  after 10 minutes). A card note `Hermes refused the configured session 'openamika' (profile_mismatch: it was created
  by another Hermes install); using session 'openamika-<pc>' on this install instead` needs nothing.
- Card green, yet every Hermes task fails (she relays Hermes's error) → its model: `hermes model`, `hermes doctor`,
  `%LOCALAPPDATA%\hermes\logs\errors.log`.
- Card `agent has no model`: `nanoMuse <v> is running but has no working model: its [llm] api_key is empty or
  unresolved (…)`, or a nanoMuse job failed with `The model provider refused the API key. Check it under Connections.
  (nanoMuse's model key is missing or wrong: see docs/TOOLS.md)` → the person runs `vault set` again (§8.1) and
  `api_key = "{{vault:OPENROUTER_API_KEY}}"` stays in `config.toml`. `nanoMuse is running but rejects the token
  (NANOMUSE_TOKEN / NANOMUSE_TOKEN_FILE should hold <data_dir>/server_token)` → point the entry at that file.
- A job failed `timed out waiting for Hermes` / `… nanoMuse` → 900 s passed (often an unanswered approval).
  She says she could not reach a helper ("联系不上") only for a connection error; a helper's own refusal is relayed
  with its reason.
- `-- paper doll  a task agent is switched on, but avatar/models/ has no paper doll (…)` → `setup_tts.py` installs it
  (§5.3). `-- paper doll Host  not downloaded: this OpenAmika does not pin the revision …` (setup summary) → expected
  until `PAPER_DOLL_REV` is set by MekaHime's release; update OpenAmika later. `-- paper doll Host  not copied: <folder>
  has no live2d/Host/ …` (with `--from-dir`) → that copy predates the doll; her voice and model installed anyway
  (exit 0). `OK paper doll` but no doll on stage →
  the top-level `enabled` or the helper's `enabled` is false, or her own model did not load (the doll is seated
  after it).

**Text her (§8.3)** — the launcher's messengers row, `live.discord` in `GET http://127.0.0.1:5215/api/status`, and
`logs/messengers.log`:

- `discord.py is not installed in the speech environment's Python (envs\speech), which runs this service: …` (the
  card: `discord.py is missing: stop OpenAmika and run Update_OpenAmika.bat.`, the service's `live.discord.missing`;
  `launch.py --check`: `speech_python discord.py: not installed, so Discord stays off …`) → stop her, run
  `Update_OpenAmika.bat`, or `envs\speech\Scripts\python.exe -m pip install -r messengers\requirements.txt` (into
  `envs\speech`, never another Python). On Linux the service, the card and the row name `./update_openamika.sh` and
  `envs/speech/bin/python -m pip install -r messengers/requirements.txt` (`(envs/speech)` in the first words).
  `discord.py is not installed in the Python that runs this service (<path>), and Update_OpenAmika.bat installs it
  into envs\speech only: …` (`./update_openamika.sh … envs/speech` on Linux; `live.discord.own_python: true`; the
  card shows the same words) → an install on its own environments (§5.6): stop her and run the pip line it gives, in
  that Python.
- `discord: channel <id>: her bot may not send messages there, so she answers nothing there; …` → Discord does not let
  her bot post in that channel (the card's row: `Her bot cannot write here: …`); nothing there reaches her brain or an
  advisor until the person gives the bot *Send Messages* (*Send Messages in Threads* for a thread).
- `discord: the Message Content Intent is not granted to this bot, so listening is off …` and `live.discord.listen`
  `mention-only: …` → the person switches the intent on in the Developer Portal (never do it for them), then
  **Reconnect** on the card (`POST /api/config {"discord": {"reconnect": true}}`).
- `discord: discord.owner is not set and more than one person is on the allow list, so she cannot tell which of them
  is him …`, the row's `she does not know which allowed account is you` → the person types their own id on the card
  (rule 9: never guess it from the list).
- `discord: channel <id> is open to everyone, but she is deaf there: <why>` (`live.discord.blocked`) → the words
  name what is missing (§8.3, **What runs**). `her brain is older than this service: update and restart OpenAmika` →
  the linked brain's `GET /api/evo/health` has no `"origin"` in `features`: a brain of another checkout or version.
- `discord: post check <advisor> got no answer (…) in … ms; held back` → nothing of that turn was posted, and the
  channels it checks stay closed for 5 minutes or until a Test answers; after those 5 minutes the status
  (`live.discord.advisors["post check"]`) and the light no longer carry it. For `brain`, the brain's `[advise]` line in
  `logs/brain.log` says why (`capped`: more than `advise_per_hour` questions this hour).
- `discord: channel <id> switched itself off: …` → read the held-back answers and quiet accounts above it in the log;
  only the person switches it back on (**Switch back on**, `discord.reopen`) or a restart of the service does.
- `config: discord.listen has entries that are not read: '…'` → a key or value the service dropped; it falls back
  to its default, so a mistyped `hear` leaves the channel on the allow list.
- `discord: her last chat (…) does not say it is his; a line she starts herself is not sent there until he writes to
  her again` → after the update from v1.1.3: the person writes to her once.

**The page**

- Stage shows `No Live2D model yet` → §5.3, then reload. `Model failed to load` → `setup_tts.py --verify` names the
  broken files; a re-run repairs them.
- Health light `TTS (her voice)  unreachable …` → her voice server is down or still warming up (~20 s): see the
  `tts` row and `logs/tts.log`.
- Health light `OpenRouter key  no key saved` → §5.4. `Ollama (local brain)  not answering …` → start Ollama.
- Text but no sound → click the page once (autoplay); TTS must be green.
- `!! pet window  pywebview is not installed` (Linux: `pywebview / Qt6 WebEngine not installed`) →
  `envs\brain\Scripts\python.exe -m pip install -r brain\requirements-pet.txt` (Linux:
  `envs/brain/bin/python -m pip install -r brain/requirements-pet.txt`), or the Use page's **Desktop pet** button (it
  offers the same install); the page opened in the browser meanwhile. No **Desktop pet** button on the Use page → it
  shows only on Windows or in a Linux graphical session (`DISPLAY` or `WAYLAND_DISPLAY`), and only in a browser on the
  PC she runs on, at `http://localhost:<chat_port>` or `http://127.0.0.1:<chat_port>` (not over Tailscale, a tunnel or
  a LAN address: her window opens on that PC's desktop, §8.2). The button answers `Her desktop window did not open in
  time` or `stopped with code N` → `logs\pet.log`; `The full output is in logs/pet-install.log` → that file (pip's own
  words). `Her window was started as administrator, so this page may not close it` → close it with its own ✕ (hover
  her). Her window opens and closes at once → `logs\pet.log` (`OpenAmika is not answering at …`: speech is not up, or
  pass `--url`). Her window is a grey or dark box instead of see-through → Windows 10 or an early Windows 11, untested,
  or Linux X11 without a compositor (§8.2): use the browser page.
- Wizard says `Some part is missing — she can't fully work yet.` → fix the red rows on the Setup page.
- She answers the same words twice → one utterance is committed once (2026-11-09): the Stop button (`{"type":
  "stop"}`, `DialogSession.force_stop`) commits only speech still in progress, never the already-committed one
  whose audio waits for her protect, and a commit repeating the previous one within 5 s (compared lower-cased,
  without punctuation and spaces: `_duplicate_commit`) is dropped.
- Wipe / reset answers 409 `Amika is busy: <what runs>` → it already waited; press **Force wipe** / **Force reset**
  (she stops what she is doing; the backup is still taken), or `launch.py --wipe-memory --force`. Requests a crashed
  brain left open in the ledger no longer cause it (retired at start and before every wipe), nor does a memory job
  a dead worker left in `extracting` / `embedding` (recovered; the memory writer used to spin on it, holding its lock).
  A forced wipe fences off a memory write or a reflection still waiting on its model (`MemoryRuntime._wipes`,
  `F_WORK_EPOCH`): nothing they bring back reaches the empty store.
- `Model selection is busy` that stays (it survived restarts before 2026-11-09) → **Unlock** next to the message
  (§5.4).
- Anything else: `launch.py --diagnose` (§5.5) and attach the zip; the dashboard's red core row and the Setup page's
  `brain start` line say why the brain did not start.

## 10. Tests and CI

```powershell
envs\brain\Scripts\python.exe -m pip install -r requirements-dev.txt
envs\brain\Scripts\python.exe -B -m pytest tests -k "not live" -p no:cacheprovider -q
```

```bash
envs/brain/bin/python -m pip install -r requirements-dev.txt
envs/brain/bin/python -B -m pytest tests -k "not live" -p no:cacheprovider -q
```

2,502 offline tests (pytest's own count with `-k "not live"`, 2026-12-13, on a Windows install without MekaHime's
archived corpora: 2,378 passed and 124 skipped with `requirements-dev.txt`, which brings discord.py so that
the Discord tests run, as in CI; without discord.py the 413 Discord tests skip, 1,965 passed and 537
skipped; 95 of the skips are tests that only run on Linux, and one runs only where pywebview is installed, as
in linux-check's `pet` job; 131 subtests): the output contract and both streaming parsers (parity), prompt
assembly, memory, the usage
ledger, the control proxies, Fully Local (every role, her surface turn included, on the Ollama transport), the tools
clerk (with agent autostart and health), the agents bridge against in-process
fakes of Hermes and nanoMuse (`tests/test_agents_bridge.py`: jobs, approvals, questions, stop, health with
`no_model` and `refused`, the copied-home session fallback, the bridge's own steps marked `internal`, a real MCP
stdio round trip), the paper doll on the Use page (by source: only its state loop picks its motions, no bubble for
the bridge's own steps), her desktop pet window (`tests/test_pet.py`: its address, saved position and zoom, the
`pet window` pre-flight line and row (and its one start again without Chromium's sandbox, with a stand-in that prints
Chromium's line), what ships (`pet.py`'s first line as Windows' Python launcher knows it, and
`scripts/pet_apparmor.sh` LF and 100755 in git), and on Linux with stand-ins what `pet.py` decides before Qt starts
(its own process under her AppArmor profile: through `scripts/pet_apparmor.sh`, which on Linux the kernel also runs
for real from a folder with a space, what `/bin/sh` sets put back, its request where it cannot, each way once;
XWayland on GNOME and KDE, a missing compositor), what it says of Chromium's sandbox from a stand-in `/proc`, its
permission rule (asked every time), its cache and the desktop's move; `tests/test_launch_linux.py`: the launcher's
pet window row and its process group, on Linux, and its process discovery of `pet.py` on its way through that
script;
`tests/test_pet_button.py`, the Use page's **Desktop pet** button (also its one start again without the sandbox):
who may ask, the hand-over, the Windows events (or on Linux the sockets in her user's 0700 folder: a crashed window's
file, another user's close, a long path) between the gateway and her window with a stand-in process in place of the
window, the install with pip played (and on Linux in the background, followed by `GET /api/pet`, and glibc's check),
the routes and the dialog socket lifted out of `speech/api.py`, the ids
and actions that the page, the gateway and `pet.py` share), who may use the speech gateway (`tests/test_local_guard.py`:
this PC's names, Tailscale Serve over https and the owner's names only on another port than the gateway's own, the
page's own origin for sockets and POSTs, no read under `/api/` for another site's page while a page of hers that the
browser prerenders reads, the entries of `OPENAMIKA_ALLOWED_HOSTS`, the size limit, no page in another site's frame,
under uvicorn too; the vision feed, the voice settings and `Tailscale_Serve_OpenAmika.bat` with a stand-in `tailscale`;
`tests/test_avatar_cache.py`: the stage backdrop as an image only), who may use her other services
(`tests/test_brain_local_only.py`: the brain answers her own programs only, by peer address, `Host`, `Origin` and the
headers a browser adds, on its routes and on Socket.IO, which is WebSocket only, as every Socket.IO client in the repo
connects; `tests/test_messengers_http.py`: the messengers service's HTTP API; `tests/test_tts_engine_hosts.py`: the
voice server's `Host` rule, its callers, `--host 0.0.0.0` and WebSocket only; `tests/test_embed_server.py`,
`tests/test_vlm_service.py`: the embedder's and the vision service's `Host` rule (and the embedder's `Origin` and JSON
rule, and `--host 0.0.0.0`), their
pinned snapshot, what is set aside, an offline start that writes nothing, a ledger that cannot be written), the
helpers' keys that never reach the Tools page (`tests/test_tools_secrets.py`), her self-hosted fonts and how long a
browser keeps them (`tests/test_ui_fonts.py`), the diagnose zip and a stopped component's reason without what she
heard, said or was sent (`tests/test_launch_diagnose_words.py`, 100 tests: every log call of `messengers/*.py`
rendered with sample values, and lines made to be slow), "Text her" (`tests/test_messengers.py`: a v1.1.3 config
through the real service, and on Linux a saved `config/messengers.json` readable by her user only; `test_messengers_settings.py`: the save and its refusals, never say, the example config,
`limits`; `test_messengers_setup_routes.py`: the config route, reopen and reconnect, the channel listing, the
advisor Test; `test_messengers_listen.py`: what she hears in a server channel, the intent fallback;
`test_messengers_chime.py`, `test_messengers_advisors.py`: joining in, the `brain` and `decide` advisors;
`test_messengers_places.py`: channels with their own rules and her notes; `test_messengers_owner_public.py`: who he
is, when a public channel opens, its budgets, what a save's restart keeps; `test_messengers_outbound.py`: the post
check, never say, a channel that switches itself off; `test_messengers_outbox.py`, `test_messengers_sends.py`: one
turn at a time, busy and dropped, a failed send; `test_messengers_real_discord.py`: the bot on discord.py's own
objects, with `tests/_discord_world.py` as Discord's gateway and API, the network refused; `test_gateway_messengers.py`:
the gateway's routes and Forget one person), who said a turn and who may be shown it (`tests/test_origin.py`; `tests/test_two_clients.py`: the stage and
the messengers on one real brain), the advise route (`tests/test_f_advise.py`, `tests/test_role_complete.py`), the
repeat rules (`tests/test_no_repeat.py`, `test_section_labels.py`, `test_json_reply.py`,
`test_repeat_filter_setting.py`), the measuring script's arithmetic (`tests/test_eval_post_check.py`), the IoT
safety statement, the wipe and the model switch that are never refused by work that cannot finish
(`tests/test_wipe_busy.py`: a turn that crashes for real in another process, a restart right after it, a dead turn
thread, one short wait, the forced wipe with a memory write and a reflection still in flight, Unlock, an orphaned
memory job; `tests/test_wipe_proxy_force.py`:
the gateway's wait, force, Unlock, a turn whose brain connection dropped, playback acks during a control), the silence
clock (`tests/test_silence_clock.py`: no remark while her voice plays, off / rare / normal, the ~4-sentence voice reply
in the prompt), `launch.py --wipe-memory` / `--diagnose` and the rows that say why (`tests/test_launch_wipe_diagnose.py`), one commit
per utterance (`tests/test_commit_once.py`),
the launcher pre-flight (`tests/test_launch_preflight.py`: a fresh checkout, Ollama, a foreign voice server on her
port, her own running ports, the time-zone database, the helpers' start commands and their addresses by scheme, host
and port only, Hermes's key, the paper doll, the shipped `tools.example.json`, the vision row for her eyes' snapshot,
the modules each environment is checked for, discord.py while Discord is on, in each system's words), `setup_core.py` (`tests/test_setup_core.py`: a re-run after an
interrupted first run, damaged packages, the ZIP's nested folder and the cd line, the Hugging Face token question,
resumable weight downloads, the pinned snapshots: a mirror that sends more than the pinned size, an id spelled
another way, what is set aside and how, through links and folders that cannot be listed; Python 3.11 / 3.12 /
3.13), the launcher's ports (`tests/test_launch_ports.py`: a bind not a connect, WinError 10013, the excluded ranges, a reserved port moved in `settings.json`, the window that stays open after a
failure; `tests/conftest.py` keeps every launcher line a test causes out of this folder's `logs\launcher.log`, so a
run in her own folder adds nothing to her log or her diagnose zip), what her voice reads (`tests/test_tts_text.py`), the OpenRouter balance, catalog check and provider lines
(`tests/test_openrouter_feedback.py`), `Update_OpenAmika.bat` (`tests/test_update_script.py`: static checks, and a
throwaway clone from before the script existed, updated with the README's three lines, with and without a file both
sides changed), the SenseVoice downloader, and `setup_tts.py` against a local stand-in for Hugging Face
(`tests/test_setup_tts.py`: public, private with and without a token, the CDN and a mirror never seeing the token,
resume, verify, repair, `--from-dir` (also a copy without the doll), banks.json, the paper doll at its own revision
and before it is pinned), `--is-running` and `--stop` on Windows (`tests/test_launch_running.py`), and, on Linux only,
the five `.sh` scripts with stand-in programs (`tests/test_linux_scripts.py`: the Python each setup finds, a uv that
its installer put where PATH does not look yet included, `sh` and a link handing over, root refused, the stop and its
check, the update's refusals, stash and backup, the core setup it runs when the pull needs a package, the pet's start
script passing `--pet` on) and the launcher's
process control (`tests/test_launch_linux.py`: `/proc`, its listeners and `logs/instance.json`, the signals, a
terminal that closes, no browser without a display). On Windows those Linux tests skip.
Replay tests that need MekaHime's archived corpora skip
themselves, and so do the two that need symbolic links (one each in `test_setup_core.py` and `test_avatar_cache.py`)
on a Windows account without that right (no Developer Mode, not elevated; the GitHub runner has it), where a third
takes a Windows junction instead. GitHub Actions runs the same command with Python 3.11 (and `-rs --durations=15`, so
that its log names each skipped test with its reason and the slowest ones), and the browser checks below
in a job of their own, on Windows (`windows-latest`) and Ubuntu Linux (`ubuntu-latest`) (`.github/workflows/tests.yml`;
on Ubuntu it also runs shellcheck at error level on the `.sh` files). `.github/workflows/linux-check.yml` (every
Monday, after a push to main that changes what it installs or starts, by hand, and on a push to a `ci/linux-*` branch
through `linux-check-ci.yml`, with `voice: full` for a branch whose name ends in `-voice`) installs and runs the whole
of her in fresh ubuntu:24.04, ubuntu:26.04 and archlinux:latest containers, without a GPU or a compiler (§5.6), says
in its summary what it could not test, and uploads only what `probe.py outgoing` lets through (nothing of hers); its
`pet` job opens her desktop pet window on the Ubuntu 24.04 and 26.04 runners under Xvfb (§8.2). The
tests resolve their temp folders, so an 8.3 short `TEMP` (a long Windows user name) is fine. On an install in use the
suite passes too: the tests that guard what ships (the neutral identity in `config/build_f.json`, the OpenRouter
preset in `config/llm_roles.json`, her persona copies) read git's index (`tests/_shipped.py`,
`tests/test_shipped_copies.py`), not the working-tree files that onboarding and the Setup page change. A failure
there is never a reason to touch the person's files.

The browser checks (`tests/browser`, Node.js 24 and Playwright's Chromium: `pnpm --dir tests/browser test`, set up as
`tests/browser/README.md` says) render the real pages with every API a fixture: the Use page in page and pet mode
(`use-page.test.cjs`), and the Setup page (`setup-page.test.cjs`): the voice map's Reset and Save, which say they
are done only when the gateway did it and show its refusal in its own words, and the Text her card and its channel
editor at five window sizes (what a save sends, the checklist of a channel open to everyone, a channel her bot cannot
see or write in, the never-say box, Forget one person on this PC and on another device, the limits as the service
serves them, `tests/browser/fixtures/limits.json`, which a Python test compares with `core.limits()`, and a missing
discord.py in the words the service gives for its system). 113 tests, 2026-12-13.

## 11. Changing her safely

- **Persona**: edit the prose in Setup → Personality (or `brain/表层.txt`, `例子.txt`, `思考.txt`, `scenes.json`);
  the template self-check runs at boot and on save (`/api/build_f/status` → `template_check`). Keep `brain/defaults/`
  in sync only when you change the shipped persona on purpose.
- **Emotion vocabulary**: change only together with both `po_contract.py` copies, the parsers, `voice_adapter.py`,
  `speech/tts_emotion.py`, the Live2D banks and the tests.
- **A new revision of her Hugging Face repository** (maintainers): from a local copy of the new revision,
  `python scripts\setup_tts.py --write-manifest <folder> --voice-revision <commit>` rewrites
  `scripts/MekaHime_Amika.manifest.json` (`live2d/Host/` goes into its `paper_doll` block, kept as it is when the
  copy has none); set `VOICE_REV` in `scripts/setup_tts.py` to the same commit (the script refuses a mismatch), and
  `PAPER_DOLL_REV` too when the copy holds `live2d/Host/`; run the tests.
- **The paper doll's first upload** (maintainers, with MekaHime's token): its 70 files are already pinned (the
  manifest's `paper_doll` block). After uploading exactly those files to `live2d/Host/` of `MekaHime/MekaHime_Amika`,
  set `PAPER_DOLL_REV` to the full 40-character commit of that upload, and run
  `setup_tts.py --assets-only --skip-voice --skip-avatar --accept-voice-license` (with `HF_TOKEN` while the
  repository is private): `OK paper doll Host  … downloaded 70 file(s) … 70 files verified`. Optionally move
  everything to that one revision with `--write-manifest` (above).
- **Another agent avatar**: a model folder whose `banks.json` says `"role": "agent"` (docs/AVATAR.md); only the first
  such folder by name is used, so to use your own, delete `avatar/models/Host/` and run `setup_tts.py` with
  `--skip-paper-doll` from then on.
- **Another voice or server**: a speaker folder in `vendor/tts-engine/Speakers/` (`character.json`, weights,
  `references/emotions.json`) or any server speaking the contract in [docs/TTS.md](docs/TTS.md); point `tts_url` /
  `services.tts` at it.
- **Another Live2D model**: a folder in `avatar/models/` ([avatar/models/README.md](avatar/models/README.md),
  [docs/AVATAR.md](docs/AVATAR.md)).
- **A log line in `messengers/*.py`** that writes a person's name or handle, a chat label, a channel's name or any
  text: one f-string on `log`, such values with `!r`, and a pattern in `launch.py` (`_SENDER_LINES`,
  `CHANNEL_IN_LOGS`, `WORDS_IN_LOGS`), or the diagnose zip keeps it; `tests/test_launch_diagnose_words.py` renders
  every log call of those files and fails on one it has no sample or no pattern for. Never log a `never_say` entry,
  a token or an advisor's state.
- **Her notes for a Discord or Telegram turn** are Chinese strings in `messengers/core.py` (`turn_context`,
  `_public_turn_context`, `_names_line`, `_addressed_line`, `_heard_block`); `tests/test_messengers_places.py` and
  `tests/test_messengers_owner_public.py` pin them. Change them only with those tests.
- **A setting of the messengers**: its range table in `core.py` (`LISTEN_NUMBERS`, `CHIME_NUMBERS`, `POST_NUMBERS`,
  `PUBLIC_BUDGET_NUMBERS`, `PLACE_*`; a switch of a channel also in `core.place_flags`), the Setup card, the example
  config (a test checks it names every key), `tests/browser/fixtures/limits.json` (compared with `core.limits()`),
  and the tables in §6 and in docs/MESSENGERS.md.
- **A new key in `config/build_f.json`**: in the static block, never next to a key a page or the wizard writes, or
  the update's stash pop conflicts for everyone who changed that key
  (`test_build_f_json_has_the_new_keys_in_its_static_block`); and read so that a file without it still works.

Support: GitHub issues on https://github.com/zeekk0/OpenAmika, hi@mekahime.com, Discord https://discord.gg/mekahime.
