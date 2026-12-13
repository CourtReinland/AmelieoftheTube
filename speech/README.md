# speech/ — the speech gateway

`speech/api.py` (FastAPI) is the part of OpenAmika your browser talks to. It runs the local speech recognition
(**SenseVoiceSmall** with Silero VAD and barge-in), streams the brain's replies through the shared output parser,
splits them into sentences, sends each sentence to her voice server (`vendor/tts-engine`, or any server that
speaks `docs/TTS.md`), and serves every web page. `launch.py` starts
it in the speech environment; it binds to 127.0.0.1.

It answers only this PC's own pages, your devices over Tailscale Serve or a reverse proxy of your own, and programs
(`local_guard.py`). A `Host` of `localhost`, `127.0.0.1`, `::1` or an IP address listed in `OPENAMIKA_ALLOWED_HOSTS`
is answered at any port; a `*.ts.net` name, or a host name listed there, only through a proxy on a port other than
her chat port (below); any other `Host` gets 400, with what to set up. A WebSocket or a POST from a page of another
origin is refused (403; a program sends no `Origin`), and so is a GET under `/api/` that a browser sends for a page of
another site (`Sec-Fetch-Site` neither `same-origin` nor `none`, an `Origin` that is not the gateway's own, or a
prefetch of the address itself: `Sec-Purpose` or `Purpose` without `same-origin`); her pages themselves open from
anywhere, and a page of hers that the browser prerenders reads as it does when opened. No CORS headers, and no other
site may show her pages in a frame (`Content-Security-Policy: frame-ancestors 'self'`, `X-Frame-Options: SAMEORIGIN`
on every page and every 304).

A `*.ts.net` name is answered only as Tailscale Serve hands it on: over https (`Tailscale_Serve_OpenAmika.bat` maps
`--https=8447`; Serve sends `X-Forwarded-Proto: https` from 127.0.0.1, where uvicorn takes the scheme from it), and
with a port in `Host` that is not her chat port. Serve passes the browser's `Host` on with the Serve port, or none on
443, while a browser that reaches the gateway itself names the chat port; the `.bat` refuses to map a Serve port equal
to the chat port. A Serve mapping over plain http (`tailscale serve --http`) or for TCP (`--tcp`,
`--tls-terminated-tcp`) is not answered. Tailscale Funnel stays off for the Serve port: her pages are for your own
devices.

A reverse proxy of your own: list its names in `OPENAMIKA_ALLOWED_HOSTS`, an environment variable set in the window
before `Start_OpenAmika.bat`: comma-separated host names (a port written with one is ignored; a name in another script
is taken in its `xn--` form), `*.example.org` for every name under example.org, or IP addresses, each matching only
itself. An entry that is none of these (a URL, a path, a bare `*`, `.example.org`, names separated by `;`, a name with
a space or `user@`) is not used, and `logs/speech.log` says at start what to write instead. A host name there is
answered over http and https alike, but only on a port other than her chat port, so the proxy listens on a port of its
own. A gateway started by hand on 0.0.0.0 (`YUMEHA_HOST`; the launcher's listens on 127.0.0.1 only) is opened
straight at this PC's LAN address: list that IP address instead.

The proxy sets these headers itself, from 127.0.0.1: `Host` as the browser sent it, port included (nginx:
`proxy_set_header Host $http_host;`, as `$host` leaves the port out), `X-Forwarded-Proto` with the scheme the browser
used, never one that came with the request (`proxy_set_header X-Forwarded-Proto $scheme;`), and `X-Forwarded-For`
(`proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;`). Otherwise the page's origin is not the address the
gateway was reached at: her sockets (conversation and camera) and every change her pages send are refused
(403, `This page reached OpenAmika under another address than its own…`), and under a ts.net name her pages too
(400). A proxy that replaces the `Host` with `127.0.0.1` must at least send `X-Forwarded-For`: without it every
request through it counts as this PC's own. Never clear the `Origin` header to make a proxy work. A TCP forward
(`ssh -L`, `netsh interface portproxy`, `tailscale serve --tcp`) sets none of these headers and is no reverse proxy:
put an http reverse proxy in front of her instead. The gateway logs once when a request for one of this PC's names
carries the `Origin` of a page under another name; without a proxy in front of her, nothing needs to change.

| file | what |
|---|---|
| `api.py` | the gateway: pages, `/ws/dialog` (audio in, replies + audio out), STT, TTS client, control proxies to the brain and the messengers service |
| `local_guard.py` | who may use it: the `Host` names above, the page's own origin for sockets and POSTs, no read under `/api/` for another site's page, at most 64 MB per request, no page in another site's frame |
| `avatar_cache.py` | the files people drop in: Live2D models (only the types the Cubism runtime loads, cached) and sound packs; a name the system cannot hold answers 404 there and under `/ui/` |
| `model.py`, `utils/ctc_alignment.py` | the SenseVoice model code (FunAudioLLM, MIT, see `LICENSE-SenseVoice`) |
| `models/` | the SenseVoiceSmall files, not in git: `scripts/download_sensevoice.py` (see `models/DOWNLOAD.md`) |
| `hane_parser.py`, `po_contract.py` | streaming parsers for the surface/deep output (`po_contract.py` is identical to `brain/po_contract.py`) |
| `sentence_splitter.py`, `tts_emotion.py`, `tts_pause.py`, `tts_sfx.py` | sentence splitting, emotion tags, pauses, sound-effect tags |
| `voice_adapter.py` | maps her 69 emotion keys to old-style voice ids (see `docs/TTS.md`) |
| `stt_carry.py` | carries a force-committed STT segment into the next turn |
| `static/flow.html` | the interactive architecture map at `/flow` |

## Environment (set by launch.py from settings.json)

| variable | default | |
|---|---|---|
| `YUMEHA_HOST` / `YUMEHA_PORT` | `127.0.0.1` / `53000` | bind address and port (`chat_port`) |
| `YUMEHA_DEVICE` | `cuda:0` | STT device (`speech_device`); `cpu` works, slower |
| `YUMEHA_MODEL` | `speech/models` | SenseVoiceSmall folder |
| `HANE_URL` | `http://127.0.0.1:5202` | the brain |
| `AMIKA_TTS_URL` / `AMIKA_TTS_CHARACTER` | `http://127.0.0.1:8002` / `MekaHime_Amika` | the voice server and voice id |
| `AMIKA_VLM_URL` | empty (vision off) | the optional vision service |
| `AMIKA_MESSENGERS_URL` | `http://127.0.0.1:5215` | the Discord/Telegram service (the launcher sets it from `messengers_port`) |
| `OPENAMIKA_ALLOWED_HOSTS` | empty | more names to answer under, comma-separated: host names (`*.example.org`: every name under it) through a reverse proxy of your own on another port than `chat_port`, over http or https, or IP addresses at any port (above); not set by the launcher: set it in the window before `Start_OpenAmika.bat` |

## Endpoints

- Pages: `/use`, `/setup`, `/tools`, `/flow`; `GET /health` (device, GPU name, model state).
- `WS /ws/dialog`: the conversation (binary PCM + JSON both ways; see `brain/PROTOCOL.md` and `/flow`).
- `WS /ws/camera`, `WS /ws/vlm_feed`, `GET /api/vision`: the optional camera. `/ws/vlm_feed` (the frames and her
  spoken lines) opens only for a caller on this PC itself: a loopback caller, no forwarding header, a local `Host`.
  That is the vision service, and her own pages opened on this PC pass it too; never a device over Tailscale.
- `/api/build_f/*`: proxies to the brain (status, models, persona, tools, memory wipe/reset, the conversation
  settings: silence remarks, "Skip what she just said", her voice's timeouts); changes require the page's own origin.
  Saving the Tools page's settings, **Test** and **Start** (`tools/config`, `tools/test`,
  `tools/start`) answer a page on this PC only: 403 `Helpers can be set up and started only on the PC OpenAmika runs on.`
  So does `POST /api/build_f/forget` (Setup → Danger zone → Forget one person, action `forget-person`, `{"account",
  "confirmation": "FORGET"}`): 403 `Forgetting a person works only on the PC OpenAmika runs on.`
  A device over Tailscale can do everything else her pages offer, accepting the smart-home safety statement and
  approving a helper's request included, and either of those can start a helper already set up and switched on here.
- `/api/build_f/messengers` (`GET`: the Text her card's settings and live status; `POST`: its save, at most 65536
  bytes, forwarded as sent), `GET /api/build_f/messengers/channels` (her Discord bot's servers and channels, without
  the service's `people`) and `POST /api/build_f/messengers/advisor_test`: proxies to the messengers service
  (`AMIKA_MESSENGERS_URL`) with `X-Build-F-Action: messengers`. A save and a Test hold the card's own lock (409 while
  the other runs), not the gate of a wipe or a model switch, and work from a device over Tailscale too.
- `/api/avatar/*`, `/api/stage*`: Live2D models from `avatar/models/` and the stage backdrop. The backdrop is
  `avatar/stage/background.<png|jpg|webp|gif|avif>`, the types the upload takes, served as that type with the two
  headers below; any other `background.*` there is never served. `/avatar_models/<id>/…`
  serves only `.json`, `.moc3`, `.png`, `.jpg`/`.jpeg`, `.webp`, `.wav`, `.mp3`, `.ogg` (anything else in a model
  folder answers 404), and `/static/` only the sound packs' `.wav` files, all with `X-Content-Type-Options: nosniff`
  and `Content-Security-Policy: default-src 'none'; sandbox`. A model id or file path with a backslash, a colon or a
  leading `/` answers 400 before any lookup (Windows would read it as a drive, a stream or a folder on another
  computer); a model file's reference like that is passed on as written, unversioned.
- `/api/voice_map*`, `/api/tts_probe`, `/api/tts_say`, `/api/name_pronunciation`: voice settings (changes require the
  page's own origin; a voice name is at most 100 characters).

### Plain speech recognition: `POST /api/v1/asr`

The gateway also exposes SenseVoiceSmall as a simple API (multipart/form-data):

| field | required | default | |
|---|---|---|---|
| `files` | yes | | one or more audio files (wav, mp3, flac, ogg, …) |
| `lang` | no | `auto` | `auto`, `zh`, `en`, `yue`, `ja`, `ko` |
| `use_itn` | no | `true` | inverse text normalisation (punctuation) |
| `keys` | no | file names | comma-separated ids for the results |

```bash
curl -X POST http://127.0.0.1:53000/api/v1/asr -F "files=@audio.wav" -F "lang=auto"
```

```json
{
  "result": [{"key": "audio.wav", "text": "…", "clean_text": "…", "raw_text": "<|en|><|NEUTRAL|><|Speech|>…"}],
  "meta": {"inference_time": 0.058, "total_time": 0.072, "audio_duration": 10.24}
}
```

Tags in `raw_text`: language `<|zh|> <|en|> <|yue|> <|ja|> <|ko|>`; emotion `<|HAPPY|> <|SAD|> <|ANGRY|>
<|NEUTRAL|> <|FEARFUL|> <|DISGUSTED|> <|SURPRISED|>`; events `<|BGM|> <|Speech|> <|Applause|> <|Laughter|>
<|Cry|> <|Sneeze|> <|Breath|> <|Cough|>`. On a GPU a 10-second clip takes about 0.06 s.

A request is at most 64 MB, all files together (about 35 minutes of 16 kHz WAV): a larger one gets 413 before it is
read, since the files are read into memory whole. A program sends no `Origin` header (curl sends none) and gets
through; a web page of another origin gets 403.
