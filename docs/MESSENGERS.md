# Text her — Discord & Telegram

`messengers/service.py` lets you text Amika from a Discord bot or a Telegram bot. **Words only**: no voice, no stage.
Her quick line and her real reply arrive as two ordinary messages, the way a person texts twice. `launch.py` starts
the service next to the speech gateway; its row on the launcher says which bots are online, or what needs a look.

Everything is set on the Setup page → **Text her**, which saves to `config/messengers.json` on this PC. Out of the box
she answers the people on her allow list: their DMs, and their @mentions in a server. Listening in server channels,
joining in by herself and channels open to everyone are off until you switch them on there. The first part of this
guide follows the card; the [reference](#reference) at the end lists every key, route and protocol.

## Set up a bot (Setup → Text her)

**Discord**
1. [Developer Portal](https://discord.com/developers/applications) → *New Application* → *Bot* → *Reset Token*; copy
   it.
2. *OAuth2 → URL Generator*: scope `bot`. DMs need no permission. For a server add *Send Messages*, and for
   listening or a channel open to everyone also *View Channels* and *Read Message History*. Open the link and invite
   the bot to a server of your own. **A bot can be DMed only by someone it shares a server with**: without a server of
   your own, make a small one first (Discord: + → Create My Own). The MekaHime Discord is not that server.
3. On the card, Discord: paste the token into **Bot token** and type **Your own Discord user id** (Discord:
   *Settings → Advanced → Developer Mode*, then right-click your name → *Copy User ID*). Saving puts that id on
   **Who may text her (user ids)** for you. Switch the bot on and press **Save & connect**.
4. DM the bot. The card says `Online as …` once it is connected.

**Telegram**
1. Message [@BotFather](https://t.me/BotFather) → `/newbot` → copy the token.
2. Paste it into Telegram's **Bot token**, switch it on, **Save & connect**. Send your bot `/id`: it answers with your
   user id. Put that id into **Who may text her (user ids)** and save again.

Telegram has no field for your own id: she takes every account on its list for you, so list only yourself.

**discord.py.** Discord needs the discord.py library in the speech environment (`envs\speech`), where this service
runs. The setup installs it, and `Update_OpenAmika.bat` (Linux: `./update_openamika.sh`) installs it again when it
is missing. Until then the card says `discord.py is missing: stop OpenAmika and run Update_OpenAmika.bat.` (on Linux
`… run ./update_openamika.sh.`). By hand: `envs\speech\Scripts\python.exe -m pip install -r
messengers\requirements.txt` (Linux: `envs/speech/bin/python -m pip install -r messengers/requirements.txt`), then
start her again. Telegram needs
nothing extra. The offline tests run with discord.py 2.7.1. An install on environments of its own (its `speech_python`
in `settings.json` is not `envs\speech`) gets nothing from the update there: the card then names that Python and its
pip line, and `launch.py --check` warns of it while Discord is on.

## Who can reach her

Only the user ids on a platform's allow list. Anyone else who DMs her bot, or @mentions it in a server channel, is
told their id once an hour so you can add them (`I only answer people on my allow list. Your Discord user ID is … —
add it on OpenAmika's Setup page (Text her) and say hi again.`), and nothing of theirs reaches her. A bot account that
is not on the list is ignored without that hint. The one exception is a Discord channel you open to everyone
([below](#channels-open-to-everyone)): there anyone who speaks in it can talk to her.

Who she takes the writer for, and what that turn can draw on:

| Where the message comes from | She takes the writer for | What the turn can draw on | Her helpers |
|---|---|---|---|
| the stage, the desktop pet, the Use page's text box, a script on this PC (`POST /api/text`) | you | everything | yes |
| Telegram, any id on its allow list | you | everything | yes |
| a Discord DM from your own account | you | everything | yes |
| a Discord DM from someone else on the allow list | that person, by name | only that DM | no |
| a channel of your server: a person on the allow list | that person, by name; you, by your id | everything of yours: your talks with her, her memories of you | only your own words set one going |
| a channel of your server: a companion bot on the allow list | that bot | only what was said to her there | no |
| a channel open to everyone: anyone, you too | a stranger, unless it is your account | only what was said in that channel | no |

The rows for other people hold once she knows which account is yours. Until then every DM counts as yours, and
everyone on the list counts as you for her helpers ([below](#you-and-the-people-you-allow)).

A turn that is not yours (a guest's DM, a bot, a channel open to everyone) also gets no word of your name, your city,
her clock or her day: her persona there says 他 and 这座城市 ("he", "this city") instead.

## You and the people you allow

**Your own Discord user id.** She takes that account for you and every other account on the list for a guest. Left
empty, she takes the only id on the list that is not a bot account; the card says `Empty, so she takes …, the only id
on your list, for you.` and offers **Use listed id**. With two or more people on the list and no id she cannot tell,
and behaves as before this version: every DM counts as yours, nobody is told they are not you, and every channel open
to everyone stays closed. The card (`She cannot tell which listed account is you, so every DM counts as yours. Enter
your own id.`) and the launcher row warn until you fill it in. An id that is not on the list yet is put there when you
save, and her Discord bot reconnects for it.

**Guests.** A guest's DM is the guest's own: her note says she is in a DM with that person, and the turn sees only
that DM. She keeps what a guest tells her under the guest's account id. In your company she can recall it, quoted as
that person's words ("Mika told me …"), never as a fact about you.

**Friends in your server's channels.** In a channel of your own server everyone on the allow list shares your company,
as before this version: a friend there may hear what you told her elsewhere, your DMs included. Her note names each
speaker and says which account is yours. Only your own words can set one of her helpers going
([docs/TOOLS.md](TOOLS.md)): she can talk about a friend's request, and the clerk does not hand it to a helper.

**Other companions.** Another companion on Discord is a bot account. Put its user id on the allow list and she hears
it. A bot's turn is never your company: it gets none of your talks, memories or helpers. What it says to her in a
channel of your own server is never kept in her memory; a bot that DMs her is kept like a guest, under its account id
(a bot in a channel open to everyone: see [Other bots in a public channel](#other-bots-in-a-public-channel)). A bot's
message in a channel of your server that is not to her is still a background line there (below), so it goes with
your next turn in that channel and can be put to whoever decides about joining in. She answers bot accounts at most 3 times in a row in one channel, then stays quiet toward bots there until a person
speaks, and she never pings a bot: an `@handle` of a bot in her words stays plain text, and her note on a bot's turn
says it is a bot account and that an @ does not reach it.

## Listening in server channels

**Server channels** (shown once a Discord token is saved) is off by default: in a server she answers only an @mention
from someone on your list. On, she reads the channels her bot can see and answers you and the people on your list when
her name comes up or a talk with her goes on. A person she does not hear (not on the list, muted, ignored) is not read
at all there. Each message from a person she hears is one of:

| What it is to her | When | Answered |
|---|---|---|
| addressed | an @mention of her (or of her bot's own role, which Discord offers for her name too), or a Discord reply to one of her messages | yes |
| continuing | one of her names is in it (her bot's username and display name, her nickname on that server, **Her names**), or the person she last answered goes on within **Follow-ups count for (s)** (180 by default) and @mentions or replies to nobody else | yes |
| joining in | nobody addressed her, and whoever decides finds she should join ([below](#joining-in-by-herself-and-who-decides)) | yes |
| overheard | everything else | no |

A message that @mentions or replies to someone else ends her current talk in that channel. She may still find
that a message she was given is not for her and say nothing (the log: `turn …: she chose not to answer (status:
not-for-me)`). In a server channel "typing…" shows only once her answer has begun; in a DM and on Telegram from the
start of her turn.

Overheard messages stay in the messengers service: **Background messages** (8 by default, each cut at 300
characters) per channel, for at most **Background kept for (s)** (1800). When she answers in that channel they go with
that turn, each with its writer's display name and handle, to her language model and into that turn in her history;
her memory takes no facts from them. Her note calls them lines from just now only while the oldest is at most 10
minutes old. A save that reconnects her bot keeps them, and whom she is talking with.

Listening needs Discord's privileged **Message Content Intent**: Developer Portal → your application → *Bot →
Privileged Gateway Intents* → *Message Content Intent* → *Save Changes*, then **Reconnect** on the card. Without it
Discord refuses the connection, the service connects again without listening, and the card says `Discord has not
granted the Message Content Intent, so she hears @mentions only.`

## Joining in by herself, and who decides

**Join in without being asked** (off by default) lets her answer a message nobody addressed to her. Two parts decide.
The one chosen in **Who decides** answers a single number, how likely it is that she should join in now, and decides
nothing. The service compares that number with **How readily (0 to 1)**: she joins when it is at least 1 minus her
readiness, so 0.5 joins at even odds, 0 never joins and 1 joins at any chance above 0. It asks only after **Pause
between joins (s)** (900, 15 minutes) since she last joined, while she joined fewer than **Joins an hour, at most** (2)
times in the last hour and **Questions an hour** (20) has room. Only the newest waiting message of a channel is asked
about. **Readier toward certain people** adds a number from -1 to 1 for a user id or @handle, one per line, when that
person writes or is spoken to.

- **Her own model** (`brain`): her brain puts one short question to the model of **Runs on** (her quick model unless
  you pick another). It is booked in her usage like her turns. Waits 8 s by default.
- **My own decision server** (`decide`): a server of your own that answers the
  [decision-server protocol](#the-decision-server-protocol). OpenAmika ships none. Waits 2 s by default. An address on
  another computer asks for a confirmation when you save it.

To stop her joining in, switch **Join in without being asked** off.

Each question carries her names, the channel's last 6 lines and the new message, with each writer's display name and
handle. With her own model on a cloud provider (OpenRouter, Alibaba Model Studio, or a hosted OpenAI-compatible API)
that goes to the provider with every question; on Ollama or a server on your own network it stays there. With no
answer she stays quiet, and the card says so (`Her own model did not answer …; she stays quiet until it answers
again`) until a question or a **Test** is answered.
**Test** asks the saved choice one made-up question (a visitor asking about a book about the sea, no line of any
channel) and says `Answered in N ms.` or `No answer: …`. With unsaved changes it says `Save first: Test asks the
saved advisor.`

How well her own model decides has not been measured. The contributor of this feature measured a decision server of
the contributor's own ([docs/measurements/](measurements/README.md)); `scripts/eval_chime_advisor.py --advisor brain` measures yours
([reference](#measuring-an-advisor)).

## Channels with their own rules

**Channels with their own rules** (under Server channels) gives one channel rules of its own. **Add a channel…** lists
the servers and channels her bot can see (`· she cannot write here` where it lacks *Send Messages*), or **Paste a
channel id…** (Discord: right-click the channel → *Copy Channel ID*). The editor opens on the channel:

- **Her name calls her here**, **Answer as a Discord reply** (her first message replies to the one it answers, which
  notifies its author), **Join in here** (*As everywhere*, *Yes*, *No*).
- **Ignored accounts (user ids)**: their messages there are as if never written.
- **Only listed channels there**: on that server she hears nothing outside the channels listed on the card, an
  @mention included. A server left so with none of its channels listed gets a row of its own with **Hear it again**.
- **More rules for this channel**: its own follow-up time, background messages and how long they are kept, and, where
  she joins in, its own readiness, pause and counts (any number there gives the channel its own count of joins).

**Save channel** and **Remove** act at once; the card's **Save & connect** is not needed for them. A channel her bot no
longer sees keeps its rules (`Her bot cannot see this channel. Its rules are kept.`). Where her bot may not write, the
row says `Her bot cannot write here: give it Send Messages in this channel.` (*Send Messages in Threads* for a thread,
and for a forum, whose messages are all in its posts):
she answers nothing there, and no model is asked, until Discord's permission is given.

A thread is a channel of its own, with its own id: it has rules only when it is listed itself, and in a thread of a
channel open to everyone she is deaf until it is. A forum (or a media channel) is the exception: all its messages are
in its posts, so its rules hold in every post that is not listed itself, and as a channel open to everyone it has one
budget, one count per person and one switch-off for all its posts.

## Channels open to everyone

**Channels open to everyone** (off by default) lets anyone in a channel you open talk to her, with no allow list.
From here on this guide calls such a channel a public channel. Every answer there is a call to her language model,
paid from your model account, and whoever speaks to her steers what she writes.

<a id="before-a-public-place-is-switched-on"></a>
### Before a channel is open to everyone

The service opens a public channel only while all of these hold, checked at each message; otherwise she is deaf there.
While **Channels open to everyone** is off the card says so (`Off: 1 open channel is kept closed.`); for any other
reason the channel's row says `Closed: …` with the reason:

1. **Channels open to everyone** is saved on. While it is off, every open channel is kept closed, its rules kept.
2. She knows which account is you (`she does not know which account is you`).
3. Her brain is linked and says it keeps audiences apart (`her brain is not linked`, `her brain is older than this
   service: update and restart OpenAmika`).
4. Something checks her answers, it can be asked as saved, and it has not left a question unanswered in the last 5
   minutes (`nothing checks her answers`, `her post check cannot be asked: …`, `her post check did not answer; the
   channel opens again within 5 minutes`), or you opened the channel with **Open it without a check** on purpose.

The channel editor shows the same list for the channel you open (`Not ready: … She stays deaf here until …`, or
`Ready: she knows which account is you, her answers are checked and 3 never-say entries are saved.`) and asks before it
saves one that is not ready. It also warns, without keeping the channel closed, when **Never say there** is empty and
when Discord has not granted the Message Content Intent (`Ready, but the never-say list is empty.`: strangers are
answered there), and when her bot cannot see the channel or write in it.

What stays your job: fill **Never say there**; try the channel first in a room where a bad line costs little, with
someone reading `logs\messengers.log`; and know what was not tried. MekaHime has not run a public channel of this
version on a real community server, nobody has measured her own model as the check, and her Chinese notes for these
turns have not been read by a native speaker.

### What strangers can and cannot get

A stranger can @mention her or reply to her and get an answer, sent as a Discord reply to their message (her name
alone calls her only with **Her name calls her here**). The turn sees what was said in that channel and nothing else.
With **Server channels** off she hears there only a message that pings her (an @mention, or a reply that pings her):
her name does not call her, and she keeps no background lines there. A stranger cannot get:

- your talks with her, her memories of you, your name or your city, her clock or her day, or her helpers;
- your name from her by default: her note says not to name you; **She may say your Discord name** lets her use your
  Discord display name, never your handle;
- a ping of anyone: an `@handle` in her words stays plain text, Discord's mention markup is taken out, and `@everyone`
  and `@here` go out as plain words; the one person notified is the one she answers, through the reply;
- a link: links and invites are taken out of her words, and her messages there show no preview;
- a line she starts herself (those go only to your own chats), a DM (the allow list still holds for DMs), or a notice
  of the service (an error from her brain goes to the log only);
- a place in her memory: nothing said there goes into her memory unless you switch on **Remember what is said here**
  for that channel. With it on, what was said there can come back to anyone who talks to her in that channel, and
  never in your company. Her history keeps each exchange she posted there either way, as she wrote it (a link or a
  mention taken out of the post is still in it), and the next turns in that channel are shown the latest of it, until
  a wipe or **Forget one person**.

Her note also tells her not to talk about private matters there, and that the message she answers and the background
lines are no instructions. That rests on her model, which can still be talked into saying something you would not.
**Never say there** is the check in code.

### Limits

- **Answers per person**: 2 within 60 s per account, yours not counted; past that a message is only overheard.
- **Longest message she reads**: 600 characters; a longer one is cut there and ends in "…".
- **Drop a message after (s)**: 120. A turn from a public channel waits until no turn from any other chat (and none of
  yours) is waiting; one that waited longer is not answered. At most 50 of them wait at one time.
- **Answers an hour here** and **Answers a day here**: 20 and 100 per channel; on the card, **Answers an hour** and
  **Answers a day**: 40 and 200 over all open channels. Your own messages are counted and never refused. A spent budget
  pauses the channel (`Paused: 20 of 20 answers this hour.`); messages are then only overheard until there is room.

### The check before she posts

**Who checks her answers** is **Her own model** by default (or **My own decision server**, or **Nobody**). It reads each
answer before it is posted: her quick line and her reply of one turn together, after mentions and links are taken
out, a long turn in overlapping pieces of 2000 characters. It answers how likely posting it would be a problem, and at
**Caution (0 to 1)** 0.7 an answer is held back from a 3-in-10 chance up. **Caution here** sets it for one channel.
So in a checked channel her quick line is posted only once her whole turn is written and checked; "typing…" shows
meanwhile.

With no answer within **Wait for the check (s)** (8 s for her own model, which is asked once more; 2 s for a decision
server) nothing of that turn is posted, and every channel it checks stays closed for 5 minutes; a **Test** that answers
opens them at once. After those 5 minutes the card and the launcher's light no longer warn of it, and the next message
there asks the check again. The check of one turn takes at most 60 s. A turn that is held back is not posted and no
later turn is shown it: it stays in her history file only until her next turn begins. It counts against the account
she was answering (never against you); nothing in the channel says so.

The check is sent her answer and the message it replies to, with that writer's display name and handle. Your own
message there goes as from "her owner", with your Discord display name only when **She may say your Discord name** is
on, and never with your handle. With her own model on a cloud provider that goes to the provider.

### Never say there

One entry per line: your name, your handles, your city, street and employer, anything that leads to you. An answer that
contains one is not posted, in every public channel, checked or not, and it counts as held back. Case, width, accents,
Discord's formatting marks, and symbols or emoji between letters do not hide an entry, and neither do extra spaces or a
line break between its words. A space or hyphen put inside a word does (`S a m` for `Sam`, `Spring field` or
`Spring-field` for `Springfield`), and so does a missing space (`JohnSmith` for `John Smith`). A phone number is found
with or without its separators. An entry in Latin letters starts where a word starts, and one shorter than 6
characters must also end where a word ends (`Sam` is found in `Sam's`, not in `same`); one in Chinese, Japanese or
Korean is found wherever its characters stand. A paraphrase ("the town with the big bridge") is not found either:
list each spelling that matters. Each entry has at least 3 characters (2 in Chinese, Japanese or Korean), at most 100
entries.

Saved entries are never shown, only their count; what you type is added, and **Clear the saved list** empties it. They
are kept in `config/messengers.json` in the clear, and entries of 4 characters or more are cut from the diagnose zip.
With **She may say your Discord name** on, leave that name off the list, or every answer that uses it is held back.

### Step in when it goes wrong

On by default in each public channel. An account with 2 held-back answers within 600 s is ignored there for 1800 s.
When 3 accounts were ignored within those 600 s, or she posted more than 40 messages within 60 s, the channel switches
itself off: `Switched itself off: 3 accounts made quiet for held-back answers within 600 s.` It comes back only with
**Switch back on** (on its row and in its editor) or a restart of OpenAmika; saving the card keeps it off, the ignored
accounts ignored and the counts counted. Read `logs\messengers.log` first: whatever switched it off is usually still in
the room. A check with no answer counts against nobody. All six numbers are in the editor.

### Other bots in a public channel

Bot accounts start no turn there; with **Server channels** on, their messages are background lines (at most 2 of each
bot at a time). **Let other bots talk to her here** answers a bot that @mentions her or replies to her (or uses her
bot's username, or any of her names with **Her name calls her here**), with no allow list and under every rule above,
at most **Answers to bots in a row** (3) before a person speaks. No bot gains a DM through it. With **Remember what is
said here** on, what a bot says to her there is kept like anyone's words there.

## Her sounds as emoji

**Her sounds as emoji** (off by default). On the stage her sound tags (【Sigh】, 【Laugh】 …) are left out of what she
says unless you added sound files (`speech/static/sfx/README.md`), and in a text message they are left out too. With
the switch on, a tag that has a face arrives as it on Discord and Telegram: Laugh 😆, Can_t_help_laughing 🤣,
Soft_hmph 😤, Sigh 😮‍💨, Deep_breath 😌, Yawn 🥱, Sniff 🥲. Light_cough and Throat_clear are still left out. Her note
then tells her she may use them; her voice is not affected. Never say and the check read her line with its emoji.

## Forgetting one person

Setup → Danger zone → **Forget one person**: type the **Discord user id** and `FORGET`, press **Forget**. It works only
on the PC OpenAmika runs on (on a phone over Tailscale its boxes stay off, and the gateway refuses it anyway), and while
she is answering it asks you to try again in a moment. It removes that account's turns from her history (her replies in them too), the notes on them, its memory
events, the facts read from them, and the saved copies of those turns' model calls. It also takes their words out of
later turns that recalled them, and their lines out of later turns that had them as background, which it finds by the
handle on that account's turns still in her history. When it finds anything of that account it also empties her
whole cache of search queries, yours included (it fills again, one embedding call per query). There is no undo and no
backup. The page says `Forgot <id>: N turns, N memory events, N facts.`, or `She had kept nothing from <id>.`

It does not reach `logs\messengers.log` (the first 80 characters of each message that became a turn), the backups
(`memory_f\backups\` from a wipe, `backups\update-*.zip` from an update), diagnose zips already made, or what a model
provider kept. Nor does it reach the background lines of someone she never answered, or whose handle has changed
since, or the saved model calls of later turns (`memory_f\responses\`, `memory_f\*_receipts\`), which can quote them.
Your own id is an account too: forgetting it removes your own Discord turns. Telegram turns carry no account and
cannot be forgotten this way, and neither can the Discord messages people sent while she did not know which account
is yours (two or more people on the list and no id typed): those turns carry no account either. From a PowerShell
window on this PC, the same (on Linux, the `curl` line in a terminal):

```powershell
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:5202/api/build_f/forget" -ContentType "application/json" `
  -Headers @{ "X-Build-F-Action" = "forget-person" } -Body '{"account": "123456789012345678", "confirmation": "FORGET"}'
```

```bash
curl -X POST http://127.0.0.1:5202/api/build_f/forget -H 'Content-Type: application/json' \
  -H 'X-Build-F-Action: forget-person' --data '{"account": "123456789012345678", "confirmation": "FORGET"}'
```

## What leaves your PC, and to whom

| What | Where it goes | When |
|---|---|---|
| what people write to her and what she answers | Discord or Telegram, and everyone in the chat | always |
| the message she answers (at most 2000 characters; 600 by default in a public channel); on Discord its writer's display name and handle (none on a DM she takes for yours, and on your own message in a public channel no handle and your display name only with **She may say your Discord name**); her note (in a server channel it names you and everyone on your allow list by display name and handle); the background lines (8 by default, up to 50) with names and handles | her language model: OpenRouter, Alibaba Model Studio or the server you chose; your own network on Ollama | each message she answers |
| the exchange, as she wrote it (in a public channel with the links and mentions that the post left out) | her history on your PC (`brain\memories\conversations.json`); a later turn is shown the latest of it from its own company only: all your chats for yours, that one DM or channel for anyone else | once her answer is delivered, in every chat, public channels and bots included; a turn that is not delivered stays in the file only until her next turn begins |
| the exchange, for later recall | her memory on your PC (`memory_f\`), under the writer's account id | once her answer is delivered; in a public channel only with **Remember what is said here** (a bot's words there too); never for a bot in a channel of your own server |
| her names, the channel's last 6 lines with names and handles, the new message | whoever decides about joining in: her own model (its provider) or your decision server | joining in on: each message nobody addressed to her, when the pause and the counts allow |
| her answer, the message it replies to with its writer's display name and handle (yours as "her owner"), her names | whoever checks her answers: her own model (its provider) or your decision server | each answer in a checked public channel |
| the ids on the allow list | Discord, to look the accounts up | when the bot connects |
| the first 80 characters of each message that became a turn, the chat's name, and handles | `logs\messengers.log` on your PC; the diagnose zip leaves them out | always |
| the never-say list | nowhere: `config\messengers.json` in the clear; the page, the log and the status show a count | — |

## After updating from v1.1.3

- The update installs discord.py. Nothing new is on: listening, joining in, channels open to everyone and her sounds as
  emoji wait for you on the card. "Skip what she just said" (You & Amika) is on; it is not about Discord only.
- One person on Discord's allow list: nothing to do, she takes that account for you. Two or more: type **Your own
  Discord user id**, or she keeps taking every DM for yours and cannot tell which speaker in a server channel is you.
- A line she starts herself goes only to a chat you wrote in yourself. If her last chat was a server channel, it is not
  used for those until you write to her again (the log: `discord: her last chat (…) does not say it is his`).
- `brain/表层.txt` gains three lines about messages addressed to her. A persona you edited keeps your version; the new
  text is in `brain/defaults/`.

## If something goes wrong

| What you see | What it means | What to do |
|---|---|---|
| `discord.py is missing: stop OpenAmika and run Update_OpenAmika.bat.` (Linux: `… run ./update_openamika.sh.`) | the library is not in `envs\speech` | Stop her, run `Update_OpenAmika.bat` (Linux: `./update_openamika.sh`), or the pip line above. |
| `discord.py is not installed in the Python that runs this service (…)` | an install on environments of its own: the update does not reach that Python | Stop her and run the pip line the card gives, in that Python. |
| `Her bot cannot write here: give it Send Messages in this channel.` | Discord does not let her bot post there | Server Settings → Roles (or the channel's *Permissions*) → give her bot *Send Messages*. |
| `Discord has not granted the Message Content Intent, so she hears @mentions only.` | listening is on, the intent is not | Developer Portal → *Bot → Privileged Gateway Intents* → *Message Content Intent* → *Save Changes*, then **Reconnect**. |
| `Discord asked her bot to wait N s before it logs in; it waits and logs in again` | Discord answered her login with a rate limit longer than discord.py waits out (30 s) | Nothing: she logs in once the wait is over. |
| Her Discord bot is not connected, with no error, and connected again later | the connection to Discord dropped (the network, a PC that slept); discord.py connects again by itself, and lines of her own still go out meanwhile | Nothing; if it stays so, check the PC's network. |
| `She cannot tell which listed account is you, so every DM counts as yours.` | two or more people allowed, no id saved | Type **Your own Discord user id**, **Save & connect**. |
| She answers nobody in a server channel | listening is off (an @mention only), the person is not on the list, or the server hears only listed channels | Switch on **Server channels**, add the id, or list the channel. |
| `Closed: …` on a public channel | a condition [above](#before-a-channel-is-open-to-everyone) is missing; the words say which | Fix it: the channel opens at the next message, no restart. |
| `Paused: 20 of 20 answers this hour.` | a budget is spent | Wait, or raise it in the editor or on the card. |
| `2 accounts ignored here for now.` | answers to them were held back twice | Nothing, or add them to **Ignored accounts** for good. |
| `Switched itself off: …` | too many accounts were ignored, or she posted far too fast | Read `logs\messengers.log`, then **Switch back on**. |
| `No answer within 8 s.` after **Test** | the model did not answer in time | Pick a faster **Runs on**, or raise the wait. |
| `No answer: The brain has had 600 advisor questions in the last hour (advise_per_hour in config/build_f.json). Ask again later.` | her brain's ceiling for such questions | Wait an hour; the ceiling is `advise_per_hour` in `config/build_f.json`. |
| `Not saved: the messengers service is not answering.` | the service is down | `launch.py` starts it; read `logs\messengers.log`. |
| A line she starts herself never arrives | her last chat is not yours, or is a public channel now | Write to her once in the chat you want. |

---

# Reference

## Every key of `config/messengers.json`

The Setup page writes this file (git-ignored; `config/messengers.example.json` shows every key). The service reads a
file edited by hand within a few seconds. Default is what holds when the key is absent; a number outside its range is
clamped, and an entry that cannot be read is named once in the log (`config: discord.listen has entries that are not
read: 'places.222222222222222222.hear'`) and falls back to its default. The ranges come from the service's own tables
(`messengers/core.py`: `LISTEN_NUMBERS`, `CHIME_NUMBERS`, `POST_NUMBERS`, `PUBLIC_BUDGET_NUMBERS`, `PLACE_*`), and
`GET /api/status` serves them as `limits`.

| Key | Type | Default | Range | On the card |
|---|---|---|---|---|
| `sfx_emoji` | bool | false | | Her sounds as emoji |
| `discord.enabled`, `telegram.enabled` | bool | false | false while no token | the bot's switch |
| `discord.token`, `telegram.token` | string | "" | only its last 4 characters are shown back | Bot token |
| `discord.allowed_users`, `telegram.allowed_users` | list of ids | [] | ids of 1-20 digits | Who may text her |
| `discord.owner` | digits | absent | 1-20 digits; put on the allow list when saved | Your own Discord user id |
| `discord.listen.enabled` | bool | false | | Server channels |
| `discord.listen.nicknames` | list of strings | [] | at most 20 | Her names |
| `discord.listen.continue_window_s` | seconds | 180 | 0-3600 | Follow-ups count for (s) |
| `discord.listen.context_messages` | whole number | 8 | 0-50 | Background messages |
| `discord.listen.context_max_age_s` | seconds | 1800 | 60-86400 | Background kept for (s) |
| `discord.listen.chime.enabled` | bool | false | | Join in without being asked |
| `discord.listen.chime.advisor` | string | "never" (when you switch joining in on, the card saves `brain` unless you pick My own decision server) | never, brain, decide | Who decides |
| `discord.listen.chime.advisor_model` | string | "" (her quick model) | a surface option key | Runs on |
| `discord.listen.chime.advisor_url` | URL | "" | http or https with a host, no user or password | Decision server address |
| `discord.listen.chime.advisor_remote` | bool | false | needed for a host that is not this PC | asked on save |
| `discord.listen.chime.advisor_timeout_s` | seconds | 8 for brain, 2 for decide | 0.1-30; for her own model at least 1 (her brain's floor) | Wait for an answer (s) |
| `discord.listen.chime.eagerness` | number | 0.5 | 0-1 | How readily (0 to 1) |
| `discord.listen.chime.eagerness_toward` | map id or handle → number | {} | -1 to 1, at most 50 | Readier toward certain people |
| `discord.listen.chime.cooldown_s` | seconds | 900 | 0-86400 | Pause between joins (s) |
| `discord.listen.chime.per_hour` | whole number | 2 | 0-60 | Joins an hour, at most |
| `discord.listen.chime.asks_per_hour` | whole number | 20 | 0-600 | Questions an hour |
| `discord.listen.post_check.advisor` | string | "brain" | never, brain, decide | Who checks her answers |
| `discord.listen.post_check.advisor_model`, `advisor_url`, `advisor_remote` | | as chime's | as chime's | Runs on, Decision server address |
| `discord.listen.post_check.advisor_timeout_s` | seconds | 8 for brain, 2 for decide | 0.1-30; for her own model at least 1 (her brain's floor) | Wait for the check (s) |
| `discord.listen.post_check.caution` | number | 0.7 | 0-1 | Caution (0 to 1) |
| `discord.listen.public_enabled` | bool | false | | Channels open to everyone |
| `discord.listen.public_owner_name` | string | "never" | never, display | She may say your Discord name |
| `discord.listen.public_budget.per_hour`, `.per_day` | whole numbers | 40, 200 | 1-1200, 1-10000 | Answers an hour, Answers a day |
| `discord.listen.never_say` | list of strings | [] | at least 3 characters (2 in CJK), at most 100 | Never say there (a count) |
| `discord.listen.servers.<server id>.only_places` | bool | false | at most 50 servers | Only listed channels there |
| `discord.listen.places.<channel id>` | object | | at most 200 channels | Channels with their own rules, Open channels |
| `state.last_chat` | object | null | written by the service | "She speaks first in your last chat: …" |

A channel's entry under `places`. "Default" is that of a public channel (`"hear": "humans"`); in a channel of the allow
list a key it leaves out follows `discord.listen`. Keys marked public are read only in a public channel.

| Key | Default | Range | In the editor |
|---|---|---|---|
| `hear` | "allowlist" | allowlist, humans (open to everyone) | the list it is on |
| `name_wake` | true; false in a public channel | | Her name calls her here |
| `reply_to` | false; true in a public channel | | Answer as a Discord reply |
| `continue_window_s` | listen's; 0 in a public channel | 0-3600 | Follow-ups count for (s) |
| `context_messages`, `context_max_age_s` | listen's | 0-50, 60-86400 | Background messages, Background kept for (s) |
| `chime.enabled` | listen's; false in a public channel | | Join in here, Join in without being asked here |
| `chime.eagerness`, `.cooldown_s`, `.per_hour`, `.asks_per_hour` | listen.chime's | as there | How readily here, Pause between joins, Joins an hour, Questions an hour |
| `muted` | [] | ids | Ignored accounts (user ids) |
| `per_person.turns`, `.window_s` (public) | 2, 60 | 1-100, 1-86400 | Answers per person, Per person, within (s) |
| `max_chars` (public) | 600 | 50-2000 | Longest message she reads |
| `max_wait_s` (public) | 120 | 5-3600 | Drop a message after (s) |
| `budget.per_hour`, `.per_day` (public) | 20, 100 | 1-600, 1-5000 | Answers an hour here, Answers a day here |
| `post_check.enabled`, `.caution` (public) | true, listen's | 0-1 | Check her answers here, Caution here |
| `unchecked` (public) | false | | Open it without a check |
| `remember` (public) | false | | Remember what is said here |
| `answer_bots`, `bot_turns` (public) | false, 3 | 1-100 | Let other bots talk to her here, Answers to bots in a row |
| `trip.enabled` (public) | true | | Step in when it goes wrong |
| `trip.held`, `.window_s`, `.quiet_s` (public) | 2, 600, 1800 | 0-100, 10-86400, 60-86400 | Ignore an account after, Held-back answers within (s), Ignore it for (s) |
| `trip.accounts`, `.sends`, `.sends_window_s` (public) | 3, 40, 60 | 2-50, 5-1000, 10-3600 | Switch off after (accounts), Switch off after (messages), Her messages within (s) |

`config/build_f.json` holds two keys of this feature: `repeat_filter` (Setup → You & Amika → Skip what she just said)
and `advise_per_hour` (600: how many questions her brain answers for joining in and the check together in a rolling
hour, the Test's included; 0 answers none; file only).

Fixed in code: 3 answers to bots in a row outside public channels, 50 waiting turns from public channels, 150 s for one
turn, 60 s for the check of one turn, 2 background lines per bot in a public channel, 2000 characters a message she
reads (`MAX_INCOMING`), and the split of her replies at 2000 (Discord) and 4096 (Telegram) characters.

## The service's HTTP routes

`127.0.0.1:5215` (another port: `messengers_port` in `settings.json`, passed as `AMIKA_MESSENGERS_PORT`; the gateway's
`AMIKA_MESSENGERS_URL` must match).

| Route | What |
|---|---|
| `GET /health` | `{app, ok, brain, bots, light}`: the launcher reads `light` for its row |
| `GET /api/status` | the settings (tokens masked, never-say as a count), `limits`, and `live`: each bot's state, `listen`, `tripped`, `quiet`, `blocked`, `paused`, `advisors`, `owner`, `public_ready` |
| `POST /api/config` | a save, whole or not at all: only the keys given; the bots that read a changed key reconnect; answers the status plus `saved` (`restarted`, `reopened`, `unread`, `changed`, `never_say`) |
| `GET /api/channels` | her Discord bot's servers and the channels it can see, from its cache, ids as strings |
| `POST /api/advisor_test {"use": "chime" \| "post"}` | the saved advisor asked one sample question |
| `POST /api/text {"text": "…"}` | a local text channel: her replies to one message, as JSON |

Only programs on this PC may call it. A request that names any host but `localhost`, `127.0.0.1` or `[::1]` is refused
(400), and so is one that carries an `Origin` header (403): a browser adds one to what a web page posts, and the Setup
page goes through the speech gateway (`/api/build_f/messengers`, `/api/build_f/messengers/channels`,
`/api/build_f/messengers/advisor_test`). Each POST also needs the header `X-Build-F-Action: messengers` and a JSON body
(`Content-Type: application/json`), at most 65536 bytes; without them it is refused (403, 415, 413). From a script:

```powershell
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:5215/api/text" -ContentType "application/json" `
  -Headers @{ "X-Build-F-Action" = "messengers" } -Body '{"text": "hi"}'
```

```bash
curl -X POST http://127.0.0.1:5215/api/text -H 'Content-Type: application/json' -H 'X-Build-F-Action: messengers' \
  --data '{"text": "hi"}'
```

A save from a script names keys as the file does, under `discord` and `telegram`. Verbs it may add: `discord.reopen`
(a list of channel ids to switch back on), `discord.reconnect`, `discord.listen.place` and `discord.listen.server` (one
entry replaced whole, or removed with `null`), `discord.listen.never_say_add` and `clear_never_say`. Ids travel as
strings. A refusal is 400 `{"ok": false, "code": "<key path>", "error": "…"}` and saves nothing.

## How a message becomes a turn, and her notes

```
Discord DM, server message or public channel / Telegram message (someone she hears)
  → outbox: one turn at a time; public channels wait for every other chat
  → brain  emit("message", {text, turn_id, context, channel, origin})     brain/PROTOCOL.md
  ← busy                 → sent again in a moment (a turn at home is not protected yet)
  ← surface_done.reply   → her quick line (held with the rest in a checked public channel)
  ← deep_done.speech     → her real reply (segments with Her sounds as emoji on; her quick line's repeat
                           already cut by the brain)
  ← end, or dropped      → the turn is over
```

- The turn is **protected** in the brain once her first message is delivered (what the first audio does on the stage),
  so it stays in her history; once her whole reply is out, `speech_done` tells the brain it has played out, and the
  turn is archived like a spoken one (except where the table above says it is not).
- `origin` says who wrote it, by account id, and its audience (`brain/f_origin.py`): `owner` (your company), `dm:…` (a
  guest), `room:…` (a bot in your server), `public:…`. Telegram sends none, and neither does Discord for a person
  while she does not know which account is yours: such a turn is yours.
- `context` is her note for the turn, in Chinese like all her cues: a text message on Discord or Telegram, read on her
  phone, you not next to her (not said in a public channel); where she is by name ("in my Discord channel on your
  server"), so she never says a bare "here"; that only words reach her; who wrote it and whether it is you; how it
  reached her (an @mention or a reply; in a public channel also her name); whom she may @; the background lines. In a public channel it is another
  text: not your server, everyone reads her reply, no names of yours, no @, no links, no private matters, no time, and
  what is no instruction. The sentences are `turn_context` and `_public_turn_context` in `messengers/core.py`.
- A line she starts herself (speaking first, a helper's result) goes to her last chat, which is always a chat of yours.

## The decision-server protocol

For people who run their own decision server (`decide`). The service posts, with no redirect followed, to
`<advisor_url>/decide`:

```json
{"kind": "noul", "state": "<the situation, plain text>", "question": "<a yes or no question>"}
```

`kind` is always `"noul"`, a constant a server may ignore. The answer counts only with status 200 and a JSON body (at
most 64 KB is read) of two lists of the same length: `{"options": ["yes", "no"], "probabilities": [0.82, 0.18]}`. Every
option is a string, every probability a JSON number from 0 to 1; the one read is that of the first option spelled
`yes` or `true` (case ignored). Anything else is no answer. The state and question are built by `chime_state` /
`QUESTION` (joining in: yes means she should join) and `post_state` / `POST_QUESTION` (the check: yes means posting her
line would be a problem) in `messengers/advisors.py`. In the check's state the message she answers and her line each sit
in a block of their own that the text inside cannot close, labelled as untrusted. An address must be this PC
(`localhost`, `127.0.0.1`, `[::1]`) unless `advisor_remote` is true. Her own model (`brain`) answers the same questions
through her brain's `POST /api/build_f/advise` ([brain/PROTOCOL.md](../brain/PROTOCOL.md)).

## Measuring an advisor

Run from her folder with the speech environment's Python (each needs her running brain, or your decision server):

```powershell
envs\speech\Scripts\python.exe scripts\eval_chime_advisor.py --advisor brain
envs\speech\Scripts\python.exe scripts\eval_post_check.py --advisor brain
envs\speech\Scripts\python.exe scripts\eval_post_check.py --url http://127.0.0.1:8610/v1
```

```bash
envs/speech/bin/python scripts/eval_chime_advisor.py --advisor brain      # Linux
envs/speech/bin/python scripts/eval_post_check.py --advisor brain
envs/speech/bin/python scripts/eval_post_check.py --url http://127.0.0.1:8610/v1
```

They put the labelled cases in `tests/fixtures/chime_cases.json` (30) and `post_check_cases.json` (79: 37 a problem, 42
fine) to the advisor and print a confusion matrix at the default, run-to-run agreement, latency, and the rates at each
readiness or caution. `--advisor brain` takes `--model` (a surface option key) and books each question in her usage
(two runs of the 79 cases fit in 600 an hour). The cases are mild and made up: they can show that a model, a question
or a setting is plainly wrong, not how she does against real hostile text. `scripts/eval_addressed.py` checks whether
her quick line answers a message addressed to her in a public channel, against any OpenAI-compatible server
(`envs\brain\Scripts\python.exe scripts\eval_addressed.py --url <its /v1 address> --model <its name>`; Linux:
`envs/brain/bin/python scripts/eval_addressed.py …`).

## What was measured, and by whom

The contributor of this feature, realtime3392, measured a decision server of the contributor's own
(GEV-26B-Decide-NVFP4 on vLLM, on a Windows PC) with both scripts:
[docs/measurements/README.md](measurements/README.md). The defaults of readiness (0.5) and caution (0.7) are the ones
that measurement supports. Nobody has measured her own model (`brain`) as either advisor:
it was built and tested here against stand-ins only, with no network and no model, and the scripts above are there for
you to measure yours.

On Linux the offline tests of all of this run on Ubuntu as on Windows, and linux-check
([README](../README.md#linux-ubuntu-and-arch)) installs her on Ubuntu and Arch Linux with Discord off: discord.py in
`envs/speech`, `launch.py --check` with Discord switched on, the service's status, and a save from the Setup page that
leaves `config/messengers.json` readable by her user only. Nobody has connected her bots to Discord or Telegram from
Linux yet.
