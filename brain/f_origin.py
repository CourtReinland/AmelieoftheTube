"""Who said a turn, and who may be told what was said in it.

A turn the messengers send carries an origin (messengers/service.py, Chat.origin): the speaker's account and
an audience. A turn with no origin is his, in his own company: the stage, his DMs, the local API.

The audience decides what a turn may see. Every audience, his company ("owner") too, has only its own turns in
its recent history: what was said in his DMs or on the stage never reaches a public place or a DM with someone
else, and what strangers say in a public place never reaches his prompts. In recall his company also remembers
what was said to her in a DM with someone else (each speaker by name), never what was said in a public place or
by a bot in a room of his (recallable): a bot's words in a channel of his server must not reach a prompt that carries
his tools. A DM is that DM's own whoever writes it: a bot's DM is kept and recalled in his company as a guest's is,
under that account's name (messengers/service.py, DiscordChat.origin).
"""
import re
import unicodedata

OWNER = "owner"
# An origin that arrived but could not be read: its turn sees nothing but other turns as unreadable.
UNKNOWN = "unknown"


def parse(raw):
    """The origin a client sent, checked at the door. None when none was sent (the turn is his). `remember: true`
    (the public place's own setting) is kept as it came; anything else is left out, which is false."""
    if raw is None:
        return None
    speaker = raw.get("speaker") if isinstance(raw, dict) else None
    audience = raw.get("audience") if isinstance(raw, dict) else None
    ident = speaker.get("id") if isinstance(speaker, dict) else None
    if (not isinstance(audience, str) or not audience.strip()
            or not isinstance(ident, (str, int)) or isinstance(ident, bool) or not str(ident).strip()):
        return {"platform": "", "audience": UNKNOWN, "speaker": {"id": "", "name": "", "owner": False}}
    name = speaker.get("name") if isinstance(speaker.get("name"), str) else ""
    platform = raw.get("platform") if isinstance(raw.get("platform"), str) else ""
    origin = {"platform": platform.strip()[:32], "audience": audience.strip()[:200],
              "speaker": {"id": str(ident).strip()[:64], "name": re.sub(r"[\s\[\]:：]+", " ", name).strip()[:64],
                          "owner": speaker.get("owner") is True}}
    if raw.get("remember") is True:
        origin["remember"] = True
    return origin


def audience(turn):
    return ((turn or {}).get("origin") or {}).get("audience") or OWNER


def audience_of(turn_id, find):
    """The audience of the turn with this id, found with find(turn_id). No id is his company (the stage, the
    idle rhythm with nothing to look back on); an id that is no longer in her history (pruned, discarded,
    forgotten while its prompt was being built) is UNKNOWN, which sees nothing."""
    if not turn_id:
        return OWNER
    turn = find(turn_id)
    return UNKNOWN if turn is None else audience(turn)


def is_public(audience_):
    """A public place: a channel open to everyone ("public:<platform>:<channel>")."""
    return isinstance(audience_, str) and audience_.startswith("public:")


def is_room(audience_):
    """A room: a bot account speaking in a channel of his server ("room:<platform>:<channel>"). For her memory it
    is kept apart as a public place is (remembered, recallable)."""
    return isinstance(audience_, str) and audience_.startswith("room:")


def visible(turn, viewer):
    """A turn said in `turn`'s audience may be shown, in the recent history, to a turn in `viewer`: only a turn of
    the same audience. His company has only its own turns there too: a stranger's message in a public place, a
    DM with someone else or a room's turn never fills his recent history, his recall query or the prompt that
    carries his tools. A turn whose origin could not be read sees nothing and is shown to nobody."""
    return viewer != UNKNOWN and audience(turn) == viewer


def remembered(turn):
    """Whether what was said in a turn goes into her memory (f_bridge.archive_turn). A turn in a public place or a
    room (a bot speaking) only when its origin says `remember: true` (the place's own setting, off unless the owner
    turns it on; his own turns there follow it too; the messengers send it for a public place only, so a bot's
    turn in a channel of his server is never kept); a turn whose origin could not be read never; his company's and
    a DM with someone else always, as before."""
    place = audience(turn)
    if place == UNKNOWN:
        return False
    if is_public(place) or is_room(place):
        return ((turn or {}).get("origin") or {}).get("remember") is True
    return True


def recallable(event, viewer):
    """A memory (an archived turn, or a fact read from one: its event) may be recalled by a turn in `viewer`. Any
    audience but his company recalls only what was said in it. His company also recalls what someone else told
    her in a DM with them, by that person's name (a bot's DM too), but never what was said in a public place or by a
    bot in a room (a bot's words in a channel of his server must not reach a prompt that carries his tools), nor a
    turn whose origin could not be read."""
    if viewer != OWNER:
        return visible(event, viewer)
    place = audience(event)
    return place != UNKNOWN and not is_public(place) and not is_room(place)


def speaker(turn):
    """The account that said a turn: {"id", "name", "owner"}, or None for him with no origin."""
    return ((turn or {}).get("origin") or {}).get("speaker")


def by_owner(turn):
    who = speaker(turn)
    return who is None or who.get("owner") is True


# The character she plays (f_bridge.install sets it from build_f.json persona_name): nobody else goes by it.
PERSONA_NAME = "Amika"
# The most of a display name a label shows (as the messengers' note in a public place quotes one).
NAME_CHARS = 32
# The words her prompts use as labels for her and for him: a speaker who goes by one is someone else.
PROMPT_LABELS = ("她", "我", "我心想", "我说", "我准备说", "他", "他本人", "某人", "user", "the user", "用户")
# What he goes by outside his company (a public place): no name, whatever the room calls him (speaker_name).
HIMSELF = "他本人"
# Letters of other scripts that look like Latin ones, for comparing names only (Cyrillic, Greek).
_LOOKALIKES = str.maketrans("АВЕКМНОРСТХаеорсухіјѕԁԛԝІЈЅΑΒΕΖΗΙΚΜΝΟΡΤΥΧαοιν",
                            "ABEKMHOPCTXaeopcyxijsdqwIJSABEZHIKMNOPTYXaoiv")
_QUOTES = "「」『』[]"


def _shown(name):
    """A display name as a label shows it: control and format characters (line breaks too), the quote marks
    「」『』 and square brackets become spaces, and it is cut at NAME_CHARS. Anyone picks their own display name."""
    text = "".join(" " if unicodedata.category(ch)[0] == "C" or ch in _QUOTES else ch for ch in str(name or ""))
    return " ".join(text.split())[:NAME_CHARS].strip()


def _folded(text):
    """A name as it is compared: NFKD (full-width letters are letters, an accent is a mark of its own), look-alike
    letters of other scripts as Latin, and no format characters, combining marks (variation selectors, a grapheme
    joiner, accents), punctuation, symbols or spaces, case folded."""
    text = unicodedata.normalize("NFKD", str(text or "")).translate(_LOOKALIKES)
    return "".join(ch for ch in text if unicodedata.category(ch)[0] not in "CMPSZ").casefold()


def _passes_for_someone(name, owner_name):
    """A name that reads like his (owner_name), like hers (PERSONA_NAME) or like one of her prompt labels."""
    key = _folded(name)
    return bool(key) and key in {_folded(label) for label in (owner_name, PERSONA_NAME, *PROMPT_LABELS)}


def speaker_name(turn, owner_name):
    """The label a turn's speaker goes by in her history and in her recall. In his company he is owner_name, as
    written. Anyone else is quoted, 「name」, so no display name can read as one of her own labels, and a name that
    reads like his, like hers or like a label after folding (Sаm with a Cyrillic а, Ｓａｍ, Sam., a zero-width
    space) is marked as another person as well. Outside his company (a public place) he goes by HIMSELF, 他本人,
    with no name: the messengers tag his message there [Discord: 他本人] too, so neither his current turn nor the
    history a stranger's next turn is shown carries his display name or his handle (public_owner_name; her note
    says by which name, if any, she may call him there). A stranger who goes by 他本人 is quoted and marked."""
    who = speaker(turn)
    if who is None or (who.get("owner") and audience(turn) == OWNER):
        return owner_name
    if who.get("owner"):
        return HIMSELF
    name = _shown(who.get("name"))
    if not name:
        return "某人（另一个人）"
    # someone who goes by his name, hers or a label of hers is still someone else
    return f"「{name}」" + ("（另一个人）" if _passes_for_someone(name, owner_name) else "")
