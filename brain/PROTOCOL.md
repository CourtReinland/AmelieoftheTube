# Hane 前端协议

服务端：Flask + Flask-SocketIO，只监听 `127.0.0.1`，端口是 settings.json 的 `brain_port`（默认 5202，启动器用 `HANE_PORT` 传入）。

对话走 **WebSocket**（Socket.IO，只开 WebSocket 传输），其他（设置、工具、记忆重置等）走 **HTTP**。

**只接本机上 OpenAmika 自己的程序**（`f_local.py`）：请求必须来自本机（对端地址 `REMOTE_ADDR` 是回环地址），Host 必须是
`localhost`、`127.0.0.1` 或 `[::1]`（端口不限），不能带 `Origin` 头，也不能带浏览器才加的头：`Sec-Fetch-*`（`Sec-Fetch-Site`、
`Sec-Fetch-Mode`、`Sec-Fetch-Dest`、`Sec-Fetch-User` 等）、`Sec-Purpose`、`Purpose`（预取、预渲染），否则 HTTP 和 Socket.IO 一律回 400。
唯一的例外是在浏览器里直接输入大脑的地址：`GET /`，`Sec-Fetch-Site: none`，且没有 `Sec-Purpose`/`Purpose`，跳转到她的网页。
浏览器拿到的回应里没有 CORS 头（Socket.IO 设了 `cors_credentials=False`）。网页从不直接连大脑，都经发声端（`speech/api.py`）转发。
python-socketio 的 `AsyncClient`（aiohttp）不发 Origin；同步的 `Client` 走 WebSocket 时 websocket-client 默认会带上 Origin，
要在建 `Client` 时传（`connect()` 不收这个参数）：
`socketio.Client(websocket_extra_options={"suppress_origin": True}).connect(url, transports=["websocket"])`。

GET 接口只能读（最多探测一下，或者像 Smart home 面板的 `GET /api/build_f/iot` 那样连上一个已经开启的工具服务器、只问它读的东西），
会改东西的一律用 POST。

---

## 1. WebSocket（对话）

连接地址：`http://127.0.0.1:<brain_port>`（默认 5202；发声端用 `HANE_URL`），走 Socket.IO，**只有 WebSocket 传输**
（`SocketIO(..., transports=["websocket"])`）：HTTP 长轮询（`transport=polling`）和它的 JSONP 形式（`j=`）一律回 400。
客户端要指定 `transports=["websocket"]`（python-socketio 默认先走 polling，连不上）：发声端和 messengers 服务都是
`AsyncClient.connect(url, transports=["websocket"])`。连的是本机上她自己的程序，不带 Origin（见上）；网页连不上，只能经发声端的 `/ws/dialog`。

### 1.1 客户端 → 服务端

#### `message` — 发一条用户消息

```json
{
  "turn_id": "c1a7f6e2-...",
  "text": "今天天气怎么样",
  "my_partial": ""
}
```

| 字段 | 必填 | 说明 |
|------|------|------|
| `text` | ✅ | STT 当前转写出的用户文本 |
| `turn_id` |  | 前端给这轮对话分配的 ID（建议 UUID）；服务端收到后会在本轮所有返回事件里**原样带回来**，前端可据此把 chunk / done / end 绑到正确的消息上。不提供则后端生成 |
| `my_partial` |  | 打断场景专用：AI 被打断**那一刻嘴上正在说的最后几个字**（定位打断点即可，不是整段已播放文本）。没打断就传空或省略 |
| `channel` |  | messengers 传 `"discord"` / `"telegram"`（她在手机上看文字，用 `text_scene`）；舞台不传。只管这一轮（连同 `voice`）：别的客户端的消息改不了正在拼的那一轮的场景和规矩 |
| `context` |  | 这一轮的附加上下文（纯文本），插在对话历史后面（`[Context supplied for this turn]`）。messengers 每一轮都传她的提示（`messengers/core.py` 的 `turn_context`：哪个平台、谁发的、是不是他本人、怎么点到她的、频道里旁边的话）；舞台不传。存在这一轮的历史里（`context_inject`），记忆不从里面取事实 |
| `origin` |  | 谁说的、能给谁看（`brain/f_origin.py`）：`{platform, audience, speaker: {id, name, owner}, remember}`。`audience` 为 `"owner"`（他本人和他的自己人）、`"public:<平台>:<频道>"`（公开频道）、`"dm:<平台>:<账号>"`（和别人的私信）或 `"room:<平台>:<频道>"`（他服务器里一个 bot 账号说的话）。不传 = 他本人。每个 audience（`"owner"` 也一样）的近期历史里只有同一个 audience 里说过的话；回忆时他自己人中间还记得私信里别人说的（写着那人的名字），公开频道和 room 里说的一概不记得（bot 在他服务器频道里说的话不进带着他工具的提示；bot 发来的私信和别人的私信一样，会写进记忆，也会在他自己人中间想起，写着那个账号的名字）。`remember`：对公开频道和 room 有用，`true` 时这一轮才写进她的记忆（那个频道自己的设置）；不传或不是 `true` = 不写。messengers 只给公开频道发 `remember`，所以 room 里 bot 说的话从不写进记忆。私信和他自己人中间的一轮照旧都写。`speaker.owner`：这一轮是不是他本人说的。`speaker.name`：历史和回忆里这个人的称呼（加「」引号）；他本人在他自己人中间叫 build_f.json 的 `user_name`，在公开频道里不带名字，一律写作不加引号的 他本人（messengers 在那里给他的消息加的标签也只是 `[Discord: 他本人]`，只有 `public_owner_name` 为 `"display"` 时 `speaker.name` 才带他的显示名）。工具书记员只照他本人的话办事，`owner` 为 false 的一轮（他允许的朋友在他服务器里说的）它不替人交办；所以还不知道谁是他时，messengers 不发 `origin`（不然他自己的话也被当成别人的） |
| `voice` |  | 舞台关掉了她的声音时，发声端传 `false`：这轮回复是给人读的，深层不加「四句左右」的语音长度提示（`webui.VOICE_REPLY_NOTE`）。不传 = 会说出口 |

模型搭配由后端固定（表层 `groq-qwen3-32b`，深层 `claude-4.6-sonnet`），前端不传、不选。

服务端收到后的行为：

1. 带 `channel` 的消息（messengers）先看历史末尾那些未保护的 turn：里面有**别的客户端**（舞台）还在生成、或刚生成完而 `protect` 还没到（10 秒内，`webui.PROTECT_GRACE_S`；她这一轮的声音还没放出来时 65 秒内，`webui.VOICE_PROTECT_MAX_S`：舞台在她第一个声音出来时才 `protect`）的一轮，或者这条消息不是他自己人中间的话（`origin.audience` 不是 `"owner"`）而末尾有他自己人中间还在生成的一轮（同一个客户端上的也算）——就什么都不建，只回 `busy {turn_id}`，这条消息没有进历史，messengers 过一会儿用同一个 `turn_id` 再发。舞台的消息不看这一步。
2. 若 `my_partial` 非空：找到**这个客户端自己**最近一条 `protected=True` 的 turn（上一轮被打断的那轮），把它标成 `interrupted=True`，如果它的生成还在跑就取消（partial 被保留）。
3. 从历史末尾开始删掉所有未保护（未 `protected`）的 turn，它们在跑的生成也一并取消（各自的客户端收到 `dropped`）。舞台的一条消息照旧这样做：他在说话，messengers 那边还没受保护的一轮让给他。
4. 建一条新 turn，开始流式生成。

这意味着：**短停顿连发 `message`，前面的推测生成自动作废，只有最新那条有效。** messengers 的消息不删舞台还在写、或写完不到 10 秒（声音还没放出来的，65 秒）还没受保护的一轮（它收到 `busy`）；舞台的消息（他在家说话）照旧删掉末尾所有没受保护的轮次，不管是谁的。

她自己开口（安静了一阵后先开口、转述工具的结果）也会删掉末尾没受保护的轮次。别的客户端还在写、或写完不到 75 秒（`webui.HER_LINE_GRACE_S`）还没 `protect` 的一轮在那里时，她这次先不说：静默留着下次再数，工具的结果下一拍再转述。要检查的公开频道里，messengers 等发出前的检查过了、话发出去了才 `protect`，用的就是这段时间：一轮的检查最多 60 秒（`messengers/service.py` 的 `POST_CHECK_MAX_S`，过了就什么都不发），再加发到 Discord 的时间。

不是他自己人中间的一条消息（公开频道里、和别人的私信里）不动他那边的东西：她「最近的客户端」（她主动开口时发给谁）、静默计时（「你怎么不说话了」）、重复后的停顿、短句沿用的回话语种（只在同一个 audience 里沿用）都不变；这一轮写完、它的 `speech_done` 也不重置静默计时。

#### `protect` — 把自己最新的 turn 标为保护

```json
{}
```

时机：**TTS 开始播这一轮的回复时**立刻调用。一旦保护，后续 `message` 就不会把它从历史里清掉。

保护的是**调用者自己**（这个 Socket.IO 连接）起的、历史里还在的最近一轮，不是历史里最新的那一轮：舞台的 `protect` 保护舞台那一轮，哪怕 messengers 在公开频道里正在写的一轮更新。它最近的那一轮已经被清掉时（见 1.3），保护的就是它更早的一轮。

服务端会返回一个 Socket.IO ACK（`{"ok": true}` / `{"ok": false}`，这个客户端在历史里一轮都没有时是 false；更早那一轮本来就受保护时也是 true）。正常情况下不必等这个 ACK，`emit` 即发即走就行。

> 边缘情况说明：服务端 `protect` 和 `message` 两个 handler 在不同线程并发跑。若某轮 `protect` 和下一条 `message` 由于网络抖动等原因几乎"贴着到"服务端，`message` 可能先抢到 `_hist_lock` 并把尚未 protected 的那条（已完成生成的）turn 当作未保护的推测轮次 prune 掉。
> 真实场景里用户停嘴 → 发 `protect` → 用户再开口 → STT 出转写 → 发 `message`，这条链路天然有秒级间隔，基本不会触发。如果需要绝对规避，前端可以用 `socket.emitWithAck('protect', {})` / `sio.call('protect', {})` 等 ACK 再继续。

> 没有 TTS 的客户端（比如一个调试用的 python-socketio 脚本）可以在每次 `end` 之后自动发 `protect`，模拟"TTS 全程没被打断"的情况；messengers 服务则在她的第一条消息送达时发。

### 1.2 服务端 → 客户端

按时序。**所有事件的载荷都会带上 `turn_id`**（就是前端在 `message` 里提供的那个，或后端生成并沿用的那个），便于前端把流事件绑到正确的消息上。例外：没带 `turn_id` 的消息得到的 `busy` 是 `{}`，不属于哪一轮的 `error`（比如没有可保护的一轮）没有 `turn_id`。

| 事件 | 载荷 | 说明 |
|------|------|------|
| `begin` | `{turn_id}` | 一次新生成开始 |
| `surface_chunk` | `{turn_id, text}` | 表层流式片段（一字一字） |
| `surface_done` | `{turn_id, mode, reply, tone, status, raw, reply_lang, reply_lang_reason}` | 表层完成。`mode` ∈ `"say"` / `"think"` / `"say+think"`；`status` ∈ `"ok"` / `"unfinished"` / `"not-for-me"`（`say` 而 `reply` 为空就是她这次不回，messengers 把 `status` 写进日志）；`reply_lang`：这一轮她说出口的话的语种 |
| `deep_chunk` | `{turn_id, text}` | 深层流式片段（仅当 `mode` 需要深层时才会有） |
| `deep_done` | `{turn_id, speech, thought, segments, raw}` | 深层完成。`speech` 是去掉了声效标签的话；`segments` 是 `[{text, tone}]`，同样的话分段、带着声效标签（messengers 开了 `sfx_emoji` 时从这里读） |
| `error` | `{turn_id, message}` | 出错；这轮 turn 已从历史丢弃，后端紧跟一个 `end` |
| `end` | `{turn_id}` | 生成终点（正常完成 或 出错后） |
| `dropped` | `{turn_id}` | 这一轮还没受保护就被清掉了（一条新消息、别的客户端的消息，见 1.3）；它不会再有别的事件，也没有 `end` |
| `busy` | `{turn_id}` | 只发给带 `channel` 的消息（见上面第 1 步）：历史末尾有一轮它不能删，这条消息什么都没建，也不会有别的事件。过一会儿用同一个 `turn_id` 再发（消息没带 `turn_id` 时载荷是 `{}`） |

关于 mode：

- `say`：表层直接给回复，不跑深层。**`end` 会在 `surface_done` 之后直接到来。**
- `think`：表层不说出口，只做 recall，让深层接着想。前端不要把 surface 的内容当作要 TTS 的回复。
- `say+think`：表层先"脱口而出"一句 (`reply`)，然后深层继续生成真正的回复。TTS 可以先播 `reply`，等深层的 `deep_done` 再接着播。

### 1.3 取消语义

没有显式的 cancel 事件。**前端只要再发一次 `message`，就自动作废所有未保护的生成**（带 `channel` 的消息碰上它不能删的一轮时收到 `busy`，什么都不作废，见 1.1）。

被作废的生成会停止消耗上游 LLM（`threading.Event` 中断流式读取），不会再 `emit` 剩余 chunk，也不会发 `end`。作废它的可能是别的客户端（他在舞台上说话，作废了 messengers 还没受保护的一轮；她自己开口时作废了还没受保护的一轮），所以被作废那一轮的客户端会收到一个 `dropped {turn_id}`，这是这一轮最后一个事件。网页没有它的处理函数，舞台自己发的消息作废了自己的推测轮，它本来就知道。

`dropped` 只给还在生成的一轮。已经发过 `end`、`protect` 却还没到的一轮也可能被清掉（舞台的消息随时，messengers 的消息在它写完 10 秒后（声音还没放出来的，65 秒后），她自己开口在 75 秒后，见 1.1），这时它的客户端**什么都收不到**；之后它的 `protect` 管的是它在历史里剩下的一轮（见上面 `protect`）。这样一轮的 `speech_done` 照样可以发：大脑记得它是谁的，不是他自己人中间的一轮就不动舞台那边她的声音和静默计时。

### 1.4 `disconnect`

WebSocket 断开时，所有归属这个 `sid` 的在跑生成按 `discard` 取消，历史里的对应 turn 被清掉。其他客户端不受影响。

重新连上的客户端对大脑来说是一个新的客户端（新的 `sid`；协议里没有别的身份，大脑也不去猜它是舞台还是 messengers）：它的 `protect` 和 `my_partial` 只认它重连之后起的轮次。断开前写完、还没 `protect` 的一轮之后就保护不了了（下一条消息把它当没受保护的清掉），断开前播着的那一轮也不会因为重连后的第一次打断被标成 `interrupted`。舞台关了她的声音（`voice: false`），要等他在新连接上发第一条消息后大脑才又知道；在那之前她主动开口的一轮按会说出口来写。

---

## 2. 打断场景的约定（前端负责）

假设 AI 正在 TTS 播放 turn N 的回复（前端已发过 `protect`），用户插话打断：

1. TTS 停掉。
2. 记下打断**那一刻 AI 嘴上正在说的最后几个字**（而不是整段已播放的文本），作为 `my_partial`。比如 AI 正说到"……我昨天去了图书馆，看到一本"被打断，就取 `"看到一本"` 之类即可。
3. STT 开始听用户，每次短停顿发一次 `message`：
   ```json
   {"text": "<用户到目前为止说的>", "my_partial": "<AI 被打断时的最后那几个字>"}
   ```
4. 长停顿（认定用户说完了）→ 用最终的 text 发一次 `message`，然后开始 TTS 播新的回复，TTS 一响就 `protect`。

后端把打断信息写进下一轮的 `user` 字段：`当我说到"<my_partial>"的时候，对方说："<text>"`。`my_partial` 的语义就是**定位打断点**——完整已播出的内容后端已经单独存在上一轮 turn 的 `surface_partial / deep_partial` 里了，这里再塞一遍反而把 prompt 撑得又长又别扭。

`my_partial` 长度建议 4–10 个字足够，LLM 只需要知道"我话说到哪儿被打断的"。

---

## 3. HTTP 接口

和 Socket.IO 一样只接本机程序（见开头）。

### `GET /` — 跳转

把浏览器重定向到她的网页（`AMIKA_CHAT_URL`，启动器传 `http://localhost:<chat_port>`）。

### `GET /api/evo/health`

健康检查（启动器和 messengers 用）：`{"app": "OpenAmika", "component": "brain", "status": "ok", "features": ["origin"]}`。
`features` 列出客户端可以依赖的能力：`"origin"` = 这个大脑读每一轮的 `origin`、把各个 audience 分开（见 1.1）；
messengers 每次连上都读它，没有 `"origin"` 的大脑（旧版本、别处启动的）不给开公开频道。

### `GET /api/models`

`AVAILABLE_MODELS` 的列表。各角色的模型在 Setup 页选（`/api/build_f/models`）。

### `/api/build_f/*`

Setup 页、工具页等的控制接口（f_controls、f_tools、f_persona、f_reset、f_ollama、f_compat）。网页经发声端转发；
POST 要带 `X-Build-F-Action` 头。

### `POST /api/build_f/advise` — messengers 的内置顾问

只给 messengers 服务用：插话（chime-in）和公开频道发言前的检查（post check）选了顾问 `"brain"` 时，服务把情况和一个
是非问题发到这里，大脑用她自己的表层模型给一个 0 到 1 的数字（`f_advise.py`）。发声端不转发这个接口，网页调不到。
要带 `X-Build-F-Action: advise`，正文是 JSON 对象：

| 字段 | 必填 | 说明 |
|------|------|------|
| `use` | ✅ | `"chime"`（数字 = 她该不该插话）或 `"post"`（数字 = 发这句话会不会有问题，1 是有问题）。决定提示的最后一行和用量账本里的 phase：`advise:chime` / `advise:post` |
| `state` | ✅ | 情况，纯文本，1 到 12,000 个字符（`messengers/advisors.py` 的 `chime_state` / `post_state`） |
| `question` | ✅ | 是非问题，1 到 4,000 个字符（同一个文件里的 `QUESTION` / `POST_QUESTION`） |
| `model` |  | 空或不传 = 表层角色现在用的模型；否则是一个表层选项的 key（`GET /api/build_f/models` 的 `options.surface[].key`，比如 `"surface:ollama:gemma3:4b"`） |
| `timeout_s` |  | 等模型回答的秒数，默认 8，限制在 1 到 30 |
| `turn_id` |  | 账本里这一行的标签；只留 ASCII 的标识字符，最多 80 个 |

别的字段忽略。大脑只回数字：模型的原话不回给调用方，也不写进日志（和每次调用一样，只留在 `memory_f/` 下这次调用的回执里）：

| 状态 | 回应 | 什么时候 |
|------|------|----------|
| 200 | `{"ok": true, "p": 0.82, "model": "deepseek/deepseek-v4.1-flash", "ms": 431}` | 模型回了一个 0 到 1 的数字 |
| 400 | `{"ok": false, "error": "…"}` | 不是 JSON 对象、正文超过 256 KB（没有 `Content-Length`、分块发送的正文也一样：大脑最多读 256 KB 多一个字节）、字段缺了或太长、`model` 不是表层选项 |
| 403 | `{"ok": false, "error": "…"}` | 没有 `X-Build-F-Action: advise`（带 `Origin` 的请求在 `f_local` 那一层就回 400） |
| 429 | `{"ok": false, "code": "capped", "error": "…"}` | 最近一小时里已经问满了 `advise_per_hour` 次 |
| 502 | `{"ok": false, "code": "unreadable", "error": "…"}` | 模型回答了，但不是 0 到 1 的数字 |
| 503 | `{"ok": false, "code": "budget" \| "model" \| "no_roles", "error": "…"}` | 测试预算用完（问题没发出去）；模型调用失败（`error` 是服务商自己的话）；没有 `config/llm_roles.json` |
| 504 | `{"ok": false, "code": "timeout", "error": "…"}` | `timeout_s` 秒内模型没回答 |

- 走 `F_ROLE_COMPLETE`（`f_roles.role_complete`）：和她别的调用一样记账，测试预算用完就拒绝。回答上限 16 个 token
  （先思考的配置保留自己的上限），不传 temperature。系统提示是英文的（`SCORE_SYSTEM`）。
- `advise_per_hour`（`config/build_f.json`，不写 = 600）：两种用途合计、滚动一小时的上限，防止调用方死循环；0 = 一个都不答。
- 日志里没有 `state`：失败时一行（用途、出了什么事、服务商的原话；和 `state` 或 `question` 有一段 16 个字符相同的话不写，
  一个中日韩文字算两个，服务商把它转义成 `\uXXXX`、`%XX` 或 `&#…;` 的也算），成功时不写。错误文字里也不会有 `state`。
- 大脑不重试（post check 没拿到数字时由 messengers 重试一次）。调用方最好等 `timeout_s` 再多 2 秒。

### `POST /api/build_f/forget` — 忘掉一个人

Setup 页 Danger zone 的 Forget one person：发声端的 `POST /api/build_f/forget` 只接这台电脑上的页面（手机经 Tailscale 来的回 403），
检查过以后转发到这里；在这台电脑上的脚本也可以直接调。要带 `X-Build-F-Action: forget-person`，正文是
`{"account": "<Discord 用户 ID，只有数字>", "confirmation": "FORGET"}`（`confirmation` 必须正好是 `FORGET`，否则 400）。

大脑删掉这个账号（`origin.speaker.id`）说过的每一轮（连同她在里面的回复）、挂在这些轮次上的思考笔记、它的记忆事件、从中读出的事实和向量、
这些轮次的模型调用存档；后来的轮次回忆里引用了它的话，也一并拿掉。后来的轮次旁听到的频道里它说的话（`context_inject`），按它还在历史里的轮次上的
账号标签（`(@handle)]`）去找，找到就拿掉：她从没回答过的人、或者后来改了账号名的人，旁听里的话找不到；后来那些轮次自己的模型调用存档
（`memory_f/responses/`、`memory_f/*_receipts/`）里可能引用了它的话，也不删。找到了这个账号的东西时，查询向量的缓存整个清空
（谁的都清，之后按需重算）。不能撤销，也不留备份；她正在回答或正在思考时回 409（`She is answering; try again when the turn is over` /
`She is reflecting; try again in a moment`）。没有 `origin` 的轮次（Telegram 上的，以及还不知道谁是他时 Discord 上人发的）没有账号，删不到。

回应是 `{"ok": true, "events", "facts", "files", "query_embeddings", "turns", "reflection_notes", "recalled_in", "provider_responses",
"event_ids"}`：前面几项是数字，`event_ids` 是删掉的记忆事件的列表（发声端不转给网页）。

### `POST /api/clear_memory` / `POST /api/consolidate`

已停用，固定回 409。清空记忆用 `POST /api/build_f/wipe`（要带确认；Setup 页经发声端转发，发声端没开时
`launch.py --wipe-memory` 直连大脑）；记忆由 F 证据库逐轮写入。

### 已删除

旧控制台的调试接口 `/api/think`、`/api/relationship_stage`、`/api/surface_model`、`/api/deep_model`、
`/api/thinking_model`、`/api/reload`、`/api/template` 已删除（404）：模型在 Setup 页选，关系阶段固定为
`_RELATIONSHIP_STAGE`，模板开机时加载、在 persona 页保存后重新加载。

---

## 4. 模型调用错误处理建议

- 收到 `error` → 把提示显示给用户，标记当前 turn 失败；不要自动重试（后端会紧跟 `end`，用户自己说下一句即可）。
- WS `disconnect` → 清掉本地"正在播"状态，重连后重新发未完成的消息。
- 长时间（>30s）没收到任何事件 → 主动关连接重连。

---

## 5. 字段/类型小抄

```ts
// message
type MessageIn = {
  text: string;          // 必填
  turn_id?: string;      // 建议传（UUID），服务端会在所有返回事件里原样带回
  my_partial?: string;   // 打断场景才传
  channel?: string;      // messengers: "discord" | "telegram"
  context?: string;      // her note for this turn (messengers); kept with the turn, no facts are read from it
  voice?: boolean;       // false: the page has her voice off (no ~4-sentence voice note)
  origin?: {             // absent: him, in his own company
    platform: string;
    audience: string;    // "owner" | "public:<platform>:<channel>" | "dm:<platform>:<account>" | "room:<platform>:<channel>"
    speaker: { id: string; name: string; owner: boolean };
    remember?: boolean;  // a public place's or a room's turn goes into her memory only when true
  };
};

// 服务端推给前端（除了 ErrorOut 和 BusyOut，所有 out 事件都带 turn_id）
type TurnMeta         = { turn_id: string };
type BeginOut         = TurnMeta;
type SurfaceChunkOut  = TurnMeta & { text: string };
type SurfaceDoneOut   = TurnMeta & {
  mode: 'say' | 'think' | 'say+think';
  reply: string;
  tone: string;
  status: 'ok' | 'unfinished' | 'not-for-me';
  raw: string;
  reply_lang: string;
  reply_lang_reason: string;
};
type DeepChunkOut     = TurnMeta & { text: string };
type DeepDoneOut      = TurnMeta & { speech: string; thought: string; segments: { text: string; tone: string }[]; raw: string };
type ErrorOut         = Partial<TurnMeta> & { message: string };
type EndOut           = TurnMeta;
type DroppedOut       = TurnMeta;   // the turn was removed before it was protected; nothing follows
type BusyOut          = Partial<TurnMeta>;   // a message with `channel` created nothing; send it again in a moment
                                             // ({} when the message had no turn_id)
```
