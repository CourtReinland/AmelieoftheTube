"""launch.py --diagnose leaves out what she heard, what she said and what people wrote her (2026-12). The log calls of
the gateway (speech/api.py) and the voice server (vendor/tts-engine/main.py) that put those words in a line are found
in their source by the names the services give them (text, mp, reply, sentence, text40; part, inputs) and written
with their own format strings and the service's own log format. Every log call of the messengers service
(messengers/*.py) is written that way, with a sample sender, a sample channel and sample words for whatever it
writes: in the zip a line keeps its time, service and event and loses only the words, the sender and the channel's
name, and every other line stays as it was.

A new log call of the messengers service is noticed when it writes a name this file has no sample for, and when it
writes one of the samples in a way launch.py has no pattern for. In the other two services a new call that writes
the words under another name is noticed when it writes them with repr(), as these services do: every call in their
modules that writes a value with repr() is one of those lines or is listed as carrying none (a call that writes them
bare under another name is not noticed). The launcher's report of a component that stopped (its last log line, on
the Setup page and in the zip) leaves all of it out too. Offline: nothing runs."""
import ast
import functools
import json
import logging
import re
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_launch_preflight import launch

ROOT = Path(__file__).resolve().parents[1]
GATEWAY, MESSENGERS = ROOT / 'speech' / 'api.py', ROOT / 'messengers' / 'service.py'
MESSENGER_FILES = sorted((ROOT / 'messengers').glob('*.py'))  # core.py and advisors.py write to service.py's log
VOICE = ROOT / 'vendor' / 'tts-engine' / 'main.py'
SAMPLES = ["Miso's vet visit is Friday at 3, ok?",           # repr() writes it in double quotes
           'She said "hi"\nand I\'m fine, 桜井',              # both quotes, a newline, non-ASCII: escapes in repr()
           'plain words']
NAME = 'Ada Example'
# An error a reply could not be sent with; one that holds ": " loses what comes before its last one, with the name
# (test_an_error_with_the_same_mark_after_a_name_loses_its_beginning_with_the_name)
ERROR = '403 Forbidden'
LEVELS = {'debug': logging.DEBUG, 'info': logging.INFO, 'warning': logging.WARNING, 'error': logging.ERROR,
          'exception': logging.ERROR}
LOGGERS = {'logger', '_log', 'log', 'LOG'}                        # how the services' modules name their logger
GATEWAY_WORDS = {'text', 'mp', 'reply', 'sentence', 'text40'}     # what she heard (text, mp) and said (the rest)


@functools.lru_cache(maxsize=None)
def tree(path):
    return ast.parse(path.read_text('utf-8'))


def log_calls(path, loggers):
    """(level, message arguments) of every <logger>.<level>(...) call in the file."""
    calls = []
    for node in ast.walk(tree(path)):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in LEVELS
                and isinstance(node.func.value, ast.Name) and node.func.value.id in loggers and node.args):
            calls.append((node.func.attr, node.args))
    return calls


def names_in(node):
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)} | \
           {n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute)}


def evaluate(node, namespace):
    """The value of one expression of the services' source (an f-string, a log argument) with sample names (as
    globals: a generator inside the expression reads them too)."""
    expression = ast.fix_missing_locations(ast.Expression(body=node))
    return eval(compile(expression, '<log call>', 'eval'), dict(namespace))  # noqa: S307 - the repo's own code


@functools.lru_cache(maxsize=None)
def formatter(path):
    """The service's log format: its logging.Formatter(...) or logging.basicConfig(format=..., datefmt=...)."""
    for node in ast.walk(tree(path)):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ('Formatter', 'basicConfig'):
            options = {k.arg: k.value.value for k in node.keywords if isinstance(k.value, ast.Constant)}
            fmt = node.args[0].value if node.func.attr == 'Formatter' else options.get('format')
            if fmt:
                return logging.Formatter(fmt, options.get('datefmt'))
    raise AssertionError(f'no log format in {path}')


def log_line(path, logger, level, message, args=None):
    return formatter(path).format(logging.LogRecord(logger, LEVELS[level], str(path), 1, message, args, None))


def left_out(words):
    return f'<{len(words)} characters left out>'


def gateway_with_words(level, args):
    """A gateway log call that writes what she heard (text, mp) or said (reply, sentence, text40)."""
    return level != 'debug' and isinstance(args[0], ast.JoinedStr) and \
        any(names_in(v.value) & GATEWAY_WORDS for v in args[0].values if isinstance(v, ast.FormattedValue))


def voice_with_words(level, args):
    """A voice server log call that writes the sentence it was given (part, inputs['text'])."""
    return isinstance(args[0], ast.Constant) and any({'part', 'inputs'} & names_in(a) for a in args[1:])


def gateway_word_calls():
    calls = [(level, args[0]) for level, args in log_calls(GATEWAY, {'logger'}) if gateway_with_words(level, args)]
    assert len(calls) >= 14, 'partials, commits, interruptions, her filler, her sentences and the [lang] lines'
    return calls


def gateway_names(words):
    return {'self': SimpleNamespace(_peer='127.0.0.1:61234', _surface_spoke=True, _pending_chunks=[1, 2],
                                    _turn_reply_lang_reason='history'),
            'text': words, 'mp': words, 'reply': words, 'sentence': words, 'text40': ' '.join(words[:40].split()),
            'seq': 3, 'dt': 0.41, 'now': 12.5, 'last': ('k', 10.0), 'reuse_id': 'p-7', 'expected': 'ENGLISH',
            'detected': 'JAPANESE', 'kanji_only': False, 'kana': 3, 'idx': 2, 'tts_turn_id': 't-9-2',
            'emotion_key': 'happy_soft', 'tts_language': 'English'}


@pytest.mark.parametrize('words', SAMPLES)
def test_gateway_lines_keep_everything_but_the_words(words):
    for level, message in gateway_word_calls():
        original = log_line(GATEWAY, 'yumeha', level, evaluate(message, gateway_names(words)))
        if 'text40' in names_in(message):          # [lang] ... text=<the sentence, unquoted, to the end of the line>
            text40 = ' '.join(words[:40].split())
            spoken, replacement = 'text=' + text40, 'text=' + left_out(text40)
        else:
            spoken, replacement = repr(words), left_out(words)
        assert original.count(spoken) == 1, original
        assert launch.words_left_out(original) == original.replace(spoken, replacement), original


def test_gateway_lines_with_no_words_stay_as_they_are():
    for level, message in gateway_word_calls():
        original = log_line(GATEWAY, 'yumeha', level, evaluate(message, gateway_names('')))
        assert launch.words_left_out(original) == original


# ── the messengers service: every log call, with sample values ──
HANDLE, CHANNEL = 'ada.example', 'Miso fans'              # a Discord handle; a channel (a thread's name is free text)
LABEL_KINDS = ('Telegram', 'Discord DM', 'Discord #')     # how the chat labels the service builds begin
# her sound tags line as an older service wrote it, whatever stood between 【 and 】 (still in a log from before an
# update); the service now writes only her nine sounds there, which stay (test_her_sound_tags_line_keeps_...)
TAGS = 'Vet visit dropped, Miso → \U0001F606'
UNREAD = [f'places.{CHANNEL}', f'places.60.muted.{HANDLE}']       # names typed into discord.listen in place of ids
SERVER_SAID = "no yes probability in {'echo': 'Miso is at the vet'}"   # a decision server's answer, in the error
REFUSED = 'Forbidden (error code: 50013): Missing Permissions'    # an error's text as Discord words it
NEW_LINE = ('{file}: the log call {call} {problem}. Every log line of the messengers service is written here with '
            'sample values, so that the diagnose zip is known to leave out who wrote her, in which channel and what '
            'was said. Write it as an f-string inside the log call; give each name it writes a sample value in '
            'messenger_names() (NAME, HANDLE, CHANNEL or the words where that is what it holds); write text with !r; '
            'and give a line that carries any of them a pattern in launch.py (WORDS_IN_LOGS, SENDER_IN_LOGS, '
            'CHANNEL_IN_LOGS, each part that runs over a name or text with a limit: _ONE) and its place in shown().')


class Refused(Exception):
    """An error as the service's log calls write it: its text, and the HTTP status a Discord refusal has."""
    status = 403


@functools.lru_cache(maxsize=None)
def chat_labels():
    """The chat labels the messengers service builds for a sender, from its own f-strings: {how it begins: label}."""
    sample = {'chat': {'type': 'private'}, 'name': NAME, 'where': '#' + CHANNEL,
              'message': SimpleNamespace(author=SimpleNamespace(name=NAME))}
    labels = {}
    for node in ast.walk(tree(MESSENGERS)):
        if (isinstance(node, ast.JoinedStr) and isinstance(node.values[0], ast.Constant)
                and str(node.values[0].value).startswith(('Telegram ', 'Discord ')) and ' with @' in ast.unparse(node)):
            label = evaluate(node, sample)
            labels[next(kind for kind in LABEL_KINDS if label.startswith(kind))] = label
    assert set(labels) == set(LABEL_KINDS), f'the chat labels of {MESSENGERS}: {labels}'
    return labels


def chat_label(kind):
    """"Telegram chat with @Ada Example", "Discord DM with @Ada Example" or "Discord #Miso fans with @Ada Example"."""
    return chat_labels()[kind]


@functools.lru_cache(maxsize=None)
def module_values(path):
    """The module-level names of a file that are plain values (MAX_YIELDING, INTENT_MISSING, ...)."""
    values = {}
    for node in tree(path).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            try:
                values[node.targets[0].id] = ast.literal_eval(node.value)
            except (ValueError, TypeError, SyntaxError):
                pass                             # not a plain value: a call, a path
    return values


def messenger_names(words, label, **other):
    """A sample value for every name the messengers service's log calls write: one sender (NAME in the chat label
    and typed as discord.owner, HANDLE where a line writes a Discord handle), one channel, the words, and something
    harmless for everything else. other: names to give another value."""
    chat = SimpleNamespace(label=label, max_wait_s=120.0)
    person = {'id': 7, 'handle': HANDLE, 'name': NAME}
    listen = SimpleNamespace(places={'60': {}}, chime=SimpleNamespace(advisor='decide'),
                             post_check=SimpleNamespace(advisor='decide'))
    config = ROOT / 'config' / 'messengers.json'
    names = {name: value for path in MESSENGER_FILES for name, value in module_values(path).items()}
    names.update({
        # who, where and what: the sender, the channel, the words
        'chat': chat, 'label': label, 'ref': {'label': label}, 'author': person, 'sender': person,
        'said': SimpleNamespace(author=person), 'owner': NAME, 'where': '#' + CHANNEL, 'text': words, 'tags': TAGS,
        'unread': UNREAD, 'listen_unread': UNREAD, 'unanswered': [f'ValueError: {SERVER_SAID}'],
        # an advisor's error, which can hold what a decision server answered (`failure`: the chime-in line's own name)
        'result': SimpleNamespace(error=f'ValueError: {SERVER_SAID}'), 'failure': f'ValueError: {SERVER_SAID}',
        # why an advisor cannot be asked as it is set, in the service's own words (advisors.unusable)
        'unasked': 'advisor_url is not set',
        # the rest: ids, counts, times, settings, an error as Discord words it
        'self': SimpleNamespace(label=label, channel_id=60, listening=True, listen=listen,
                                status={'name': '@amika_bot', 'error': ''}),
        'turn': SimpleNamespace(turn_id='msg-0123456789ab', sent=2, links=1, chat=chat),
        'turn_id': 'msg-0123456789ab', 'how': 'end', 'data': {'status': 'not-for-me'}, 'error': Refused(REFUSED),
        'code': 50013, 'waited': 128.2, 'entry': 3, 'name': 'decide', 'of': ' for 1 of 3 pieces', 'ms': 2003.4,
        'highest': 0.82, 'decider': SimpleNamespace(caution=0.7, settings=SimpleNamespace(asks_per_hour=20)),
        'problem': True, 'user_id': 1234567890, 'only': 1,
        'tools': ['hermes', 'smart_home'], 'client': SimpleNamespace(user=SimpleNamespace(name='amika_bot', id=900)),
        'bot_turns': 3, 'channel': SimpleNamespace(id=60), 'channel_id': 60,
        'settings': SimpleNamespace(held=2, window_s=600.0, quiet_s=1800.0),
        'trip': SimpleNamespace(reason='more than 40 messages sent within 60 s'),
        'place': SimpleNamespace(note=' (place: hear humans, replies)', public=True),
        'heard': SimpleNamespace(value='addressed'),
        'turns': SimpleNamespace(cap=SimpleNamespace(turns=2, window_s=60.0), times={1: [], 2: []}),
        'eagerness': 0.5, 'p_yes': 0.91, 'join': True, 'platform': 'discord', 'want': ('token', (1, 2), '{}'),
        'HANE_URL': 'http://127.0.0.1:5202', 'HOST': '127.0.0.1', 'PORT': 5215, 'CONFIG_PATH': config, 'path': config,
        'retired': {'judge': 'decide'}, 'advisor': 'bolt',
        # channels open to everyone: which are kept closed and why, a spent budget (words of the service's own;
        # an advisor's error is never written under this name)
        'public': ['60', '62'], 'why': 'she does not know which account is you; nothing checks her answers',
        'every': 60})       # how often a brain whose health answer could not be read is asked again, in seconds
    names.update(other)
    return names


def test_each_sample_name_is_given_once():
    """A name given twice in messenger_names() keeps only its later sample, without a word, and the lines that write
    it under the other meaning are then tested with a value they never hold (as happened with `why`: the service's
    own words in one line, an advisor's error in another). Two lines that write different things give them two
    names."""
    function = next(node for node in ast.walk(tree(Path(__file__)))
                    if isinstance(node, ast.FunctionDef) and node.name == 'messenger_names')
    for literal in (node for node in ast.walk(function) if isinstance(node, ast.Dict)):
        keys = [key.value for key in literal.keys if isinstance(key, ast.Constant)]
        assert len(keys) == len(set(keys)), sorted({key for key in keys if keys.count(key) > 1})


def messenger_lines(names, files=None):
    """Every log call of the messengers service, written with its own format string, the sample values and the
    service's own log format."""
    def new_line(problem):
        return NEW_LINE.format(file=f'messengers/{path.name}', call=ast.unparse(args[0]), problem=problem)

    lines = []
    for path in files or MESSENGER_FILES:
        for level, args in log_calls(path, LOGGERS):
            assert len(args) == 1 and isinstance(args[0], (ast.JoinedStr, ast.Constant, ast.Name)), \
                new_line('is not one f-string (or one text) that this test can write out')
            try:
                message = evaluate(args[0], names)
            except Exception as error:                   # noqa: BLE001 - whatever a missing or wrong sample raises
                raise AssertionError(new_line(f'has no sample value here ({error!r})')) from None
            lines.append(log_line(MESSENGERS, 'messengers', level, message))
    return lines


def shown(line, words, name=NAME):
    """A messengers log line as the zip and the launcher's stop reason show it: the words as their length, the
    sender and the channel's name left out, everything else as it was."""
    for text in (TAGS, ', '.join(map(repr, UNREAD)), SERVER_SAID):
        line = line.replace(text, left_out(text))
    for quoted in (words, NAME):                         # a message; what was typed for discord.owner
        line = line.replace(repr(quoted), left_out(quoted))
    for person in (name, HANDLE):
        line = line.replace('@' + person, '@<name left out>')
    # the name of a chat that a reply could not be sent to runs to the last ": " within its bound (launch.py
    # _SENDER_LINES): an error that holds one, as Discord words it, loses what comes before its last one with the name
    if ': could not send to ' in line:
        line = line.replace(f'@<name left out>: {REFUSED}', f'@<name left out>: {REFUSED.rpartition(": ")[2]}')
    return line.replace('#' + CHANNEL, '#<channel left out>')


def personal(words, name=NAME):
    """What no line may still hold after it: the people, the channel, the words (as they are, and as repr() writes
    them) and the other text."""
    return [name, NAME, HANDLE, CHANNEL, words, repr(words)[1:-1], TAGS, SERVER_SAID]


def kept_wrong(names, files=None, name=NAME):
    """[(a messengers log line, what words_left_out() keeps of it)] for each line that is not kept as shown() says,
    or that still holds one of the samples."""
    wrong = []
    for original in messenger_lines(names, files):
        kept = launch.words_left_out(original)
        if kept != shown(original, names['text'], name) or any(text in kept for text in personal(names['text'], name)):
            wrong.append((original, kept))
    return wrong


@pytest.mark.parametrize('kind', LABEL_KINDS)
@pytest.mark.parametrize('words', SAMPLES)
def test_messenger_lines_keep_everything_but_the_words_the_sender_and_the_channel(kind, words):
    changed = set()                                      # the lines that lose something, without their time
    for how in ('end', 'halted at deep_done'):           # how a turn ended: a brain event, or where it was halted
        names = messenger_names(words, chat_label(kind), how=how)
        assert kept_wrong(names) == []
        changed |= {line.split(' ', 1)[1] for line in messenger_lines(names) if launch.words_left_out(line) != line}
    assert len(changed) >= 27, ('the lines with the chat label, a Discord handle, a channel on its own, a message, a '
                                'brain error, her sound tags, entries that are not read, an advisor error')
    assert sum(' → her: ' in line for line in changed) == 1 and sum(' · @' in line for line in changed) == 1


def test_messenger_lines_without_a_sender_stay_as_they_are():
    for text in ('discord: online as @amika_bot (1234567890)', 'turn msg-0123456789ab: end · 1 message(s) to Telegram',
                 'last chat (Discord) is not reachable: 404 Not Found'):
        original = log_line(MESSENGERS, 'messengers', 'info', text)
        assert launch.words_left_out(original) == original


def messenger_call(fragment, path=MESSENGERS):
    """(level, message) of the one log call in path whose format string holds fragment."""
    [call] = [(level, args[0]) for level, args in log_calls(path, LOGGERS) if fragment in ast.unparse(args[0])]
    return call


def written(call, names):
    level, message = call
    return log_line(MESSENGERS, 'messengers', level, evaluate(message, names))


def test_her_brains_status_word_stays_and_any_other_text_in_its_place_is_left_out():
    """A turn she does not answer is logged with the status her brain sent. That is one of three words, which say
    why she stayed silent and stay in the zip; whatever else stands there is text, and goes."""
    status = next(node for node in ast.walk(tree(ROOT / 'brain' / 'po_contract.py'))
                  if isinstance(node, ast.FunctionDef) and node.name == 'norm_status')
    sent = {ast.literal_eval(node.value) for node in ast.walk(status) if isinstance(node, ast.Return)}
    assert sent == {'ok', 'unfinished', 'not-for-me'}, 'launch.py WORDS_IN_LOGS knows her status by these words'
    call, names = messenger_call('she chose not to answer'), messenger_names(SAMPLES[0], chat_label('Telegram'))
    for word in sorted(sent) + ['']:
        line = written(call, {**names, 'data': {'status': word}})
        assert line.endswith(f'she chose not to answer (status: {word})') and launch.words_left_out(line) == line
    for text in (SAMPLES[0], 'ok, Miso', 'not-for-me) and the vet'):
        line = written(call, {**names, 'data': {'status': text}})
        assert text in line and launch.words_left_out(line) == line.replace(text, left_out(text))


def test_an_advisor_that_gave_no_answer_keeps_the_kind_of_error_and_loses_its_text():
    """The two lines that say why an advisor gave no answer: the post check's and chime-in's. A reason in the service's
    own words stays; of an error the kind stays and the text goes: it names the decision server, and can hold what
    that server answered. Her brain's refusals are written as "<code>: <its words>" (advisors.ask_brain): the code
    stays, the words go (a model provider's own error is among them)."""
    names = messenger_names(SAMPLES[0], chat_label('Telegram'))
    for call, sample in ((messenger_call('post check {name} got no answer'), lambda why: {'unanswered': [why]}),
                         (messenger_call('chime-in advisor {name} got no answer ('), lambda why: {'failure': why})):
        for why in ('timeout', 'advisor_url is not set', "no outbound advisor named 'gpt-somewhere'",
                    '1.5 is not a probability', 'HTTP 503', 'HTTP 307 (a redirect, which is not followed)',
                    'advisor_url names a computer that is not this PC, and advisor_remote is not true'):
            line = written(call, {**names, **sample(why)})
            assert f'({why})' in line and launch.words_left_out(line) == line
        for kind, text in (('ClientConnectorError', 'Cannot connect to host decide.example:8610 ssl:default [refused]'),
                           ('ValueError', SERVER_SAID), ('model', 'OpenRouter (HTTP 402): Insufficient credits'),
                           ('capped', 'More than 600 questions in the last hour.'), ('400', 'state is required')):
            line = written(call, {**names, **sample(f'{kind}: {text}')})
            assert launch.words_left_out(line) == line.replace(text, left_out(text)) != line


def test_her_sound_tags_line_keeps_her_nine_sounds_and_loses_any_other_list():
    """messengers/core.py sound_tags writes only the nine sounds, as SFX_NAMES spells them, with their emoji or
    "dropped", and counts the other tags: such a line says nothing anyone wrote, and stays whole. A list of anything
    else is what an older service wrote (the words between 【 and 】), and goes, whole or cut short."""
    sounds = module_values(ROOT / 'messengers' / 'core.py')['SFX_NAMES']
    assert launch.SOUND_NAMES == sounds
    call, names = messenger_call('sound tags: {tags}'), messenger_names(SAMPLES[0], chat_label('Telegram'))
    lists = [', '.join(f'{sound} dropped' for sound in sounds), 'Sigh → \U0001F62E‍\U0001F4A8, Light_cough dropped',
             'Laugh → \U0001F606, 2 other tags dropped', '1 other tag dropped', 'Yawn → \U0001F971']
    for tags in lists:
        line = written(call, {**names, 'tags': tags})
        assert line.endswith(f': sound tags: {tags}') and launch.words_left_out(line) == line
    for tags in (TAGS, 'Sigh dropped, Miso dropped', 'Laugh → \U0001F606, Sigh dropped and the vet', 'Sighs dropped',
                 'Laugh → 😆 Miso'):
        line = written(call, {**names, 'tags': tags})
        assert launch.words_left_out(line) == line.replace(tags, left_out(tags)) != line, tags
    line = written(call, {**names, 'tags': lists[1]})                # cut short, it no longer reads as her sounds: it goes
    assert re.search(r': sound tags: <(?:\d+ characters|the rest) left out>$', launch.words_left_out(line[:-4]))


@pytest.mark.parametrize('call,noticed', [
    ('log.info(f"discord: {moderator[\'handle\']} muted an account")', 'has no sample value here'),
    ('log.info("discord: greeted %s", sender["name"])', 'is not one f-string'),
    ('log.info(f"discord: greeted {sender[\'name\']} (@{sender[\'handle\']})")', None),     # a person, in a new line
    ('log.info(f"discord {where}: quiet for now")', None),                                 # a channel, likewise
    ('log.info(f"discord: {text[:40]} was not for her")', None)],                          # words without quotes
    ids=['a new name', 'percent arguments', 'a person', 'a channel', 'words without quotes'])
def test_a_new_messengers_line_is_noticed(tmp_path, call, noticed):
    """A log call added to the service is noticed: one that writes a name this file has no sample for, one written
    with %-arguments, and one that writes a person, a channel or words in a line launch.py has no pattern for."""
    copy = tmp_path / 'service.py'
    copy.write_text(MESSENGERS.read_text('utf-8') + f'\n\ndef later(moderator, sender, where, text):\n    {call}\n',
                    'utf-8')
    names = messenger_names(SAMPLES[0], chat_label('Discord #'))
    if noticed:
        with pytest.raises(AssertionError, match=noticed):
            messenger_lines(names, [copy])
    else:
        [(line, kept)] = kept_wrong(names, [copy])      # that line, and none of the service's own
        assert line.split(' ', 1)[1] == written(('info', ast.parse(call).body[0].value.args[0]), names).split(' ', 1)[1]


def test_a_messengers_line_cut_short_anywhere_keeps_no_part_of_a_person_a_channel_or_the_words():
    """Wherever a line is cut (a log read while its line is being written), nothing that begins a name, a handle,
    the channel's name or one of the texts is left of it."""
    words = SAMPLES[0]
    begins = [NAME[:4], HANDLE[:4], CHANNEL[:4], TAGS[:4], SERVER_SAID[:6], UNREAD[0][:7], repr(words)[:5]]
    for kind in LABEL_KINDS:
        for line in messenger_lines(messenger_names(words, chat_label(kind), how='halted at deep_done')):
            if shown(line, words) == line:
                continue                                 # nobody and nothing in it
            for end in range(len(line) + 1):
                kept = launch.words_left_out(line[:end])
                assert not [text for text in begins if text in kept], (line[:end], kept)


def test_every_name_in_a_pattern_has_a_limit():
    """A name, a handle or a channel's name runs to the last of the line's own words after it. Without a limit a
    pattern tries that over the whole rest of the line, from every place where the line repeats its beginning."""
    groups = [re.search(r'\(\?P<(?:name|channel)>([^()]*)\)', p.pattern).group(1)
              for p in launch.SENDER_IN_LOGS + launch.CHANNEL_IN_LOGS]
    assert len(groups) >= 9 and all(re.fullmatch(r'\.\{1,\d+\}\??', group) for group in groups), groups
    # a longer one (no Discord or Telegram name is: a sender's name over launch.NAME_BOUND, a channel's over 120) is
    # left out with the rest of its line
    long_name, long_channel = 'Ada ' * 60, 'Miso ' * 30
    assert len(long_name) > launch.NAME_BOUND and len(long_channel) > 120
    for text, kept in ((f'Telegram chat with @{long_name} → her: {SAMPLES[0]!r}', 'Telegram chat with @<name left out>'),
                       (f'Discord #{long_channel} with @{NAME} → her: {SAMPLES[0]!r}', 'Discord #<channel left out>'),
                       (f'discord #{long_channel}: @{HANDLE} has started 2 turn(s) within 60 s; only overheard until '
                        'one of them is that old', 'discord #<channel left out>')):
        line = log_line(MESSENGERS, 'messengers', 'info', text)
        assert launch.words_left_out(line) == line[:line.index('] ') + 2] + kept


def test_no_line_keeps_the_patterns_busy_however_long_it_is():
    """Every line of every log in the zip goes through the patterns, and a log can hold a line of any length (someone
    typed it). A long line made of the beginning of one of the services' own lines, over and over or followed by
    filler, takes a moment; a pattern that ran over the rest of the line from each place it begins took seconds."""
    words = SAMPLES[1]
    lines = [log_line(GATEWAY, 'yumeha', level, evaluate(message, gateway_names(words)))
             for level, message in gateway_word_calls()]
    names = {'inputs': {'text': words}, 'part': words, 'sr': 32000, 'want': 1.2, 'k': 1, 'parts': [1, 2, 3],
             'first': 0.4, 'units': 12.0, 'DROPOUT_MIN_UNITS': 6.0, 'n': 2, 'got': 1.1}
    lines += [log_line(VOICE, 'voice', level, args[0].value, tuple(evaluate(a, names) for a in args[1:]))
              for level, args in log_calls(VOICE, {'LOG'}) if voice_with_words(level, args)]
    for kind in LABEL_KINDS:
        lines += messenger_lines(messenger_names(words, chat_label(kind), how='halted at deep_done'))
    tried = 0
    for line in sorted({line.split(' ', 1)[1] for line in lines}):                  # without its time
        for marker in (' with @', ' · @', ': @', ' #', ' (', ': ', "'", '"', ' text='):
            if marker in line:
                begins = line[:line.index(marker) + len(marker)]
                for long in (begins * (20000 // len(begins) + 1), begins + 'x' * 20000, begins + ' with @' * 3000):
                    started = time.perf_counter()
                    launch.words_left_out(long)
                    assert time.perf_counter() - started < 1, f'{begins!r} made {len(long)} characters long'
                    tried += 1
    assert tried >= 300


LONG = 'Miso ' * 50 + 'and so on'        # far longer than the 160 columns the launcher kept of a log line


def test_a_line_cut_short_keeps_only_what_comes_before_its_words():
    """A line that begins like one with words but does not end like one loses the rest: launchers before 2026-12 kept a
    stopped component's last log line in their report cut to 160 columns (the closing quote gone), and a log can be
    read while its service is in the middle of a line."""
    for level, message in gateway_word_calls():
        line = log_line(GATEWAY, 'yumeha', level, evaluate(message, gateway_names(LONG)))
        begins = line.index('text=') + len('text=') if 'text40' in names_in(message) else line.index("'Miso")
        for cut in (launch.fit(line, 160), line[:begins + 1], line[:begins + 8], line[:-1]):
            kept = launch.words_left_out(cut)
            assert kept.startswith(line[:begins]) and 'Miso' not in kept, kept


def test_a_messengers_line_cut_short_keeps_neither_the_message_nor_the_sender():
    for words in ('桜井さん' * 20, 'she wrote → her: ' + '桜井さん' * 20):
        line = log_line(MESSENGERS, 'messengers', 'info', f'{chat_label("Telegram")} → her: {words!r}')
        cut = launch.fit(line, 160)                       # inside the message (CJK counts double)
        assert launch.words_left_out(cut) == cut[:cut.index('@')] + '@<name left out> → her: <the rest left out>'
    for cut in (launch.fit(line, line.index(NAME) + 5), line[:line.index(' → her: ') + 6]):      # in the name; after it
        assert launch.words_left_out(cut) == cut[:cut.index('@')] + '@<name left out>'


def test_a_line_that_went_through_once_stays_as_it_is():
    """The start report goes through words_left_out() twice: when the launcher writes it, and again in the zip."""
    lines = [log_line(GATEWAY, 'yumeha', level, evaluate(message, gateway_names(words)))
             for level, message in gateway_word_calls() for words in SAMPLES + [LONG]]
    for kind in LABEL_KINDS:
        lines += messenger_lines(messenger_names(LONG, chat_label(kind), how='halted at deep_done'))
    for line in lines:
        for cut in [line, launch.fit(line, 160)] + [line[:end] for end in range(len(line) - 80, len(line))]:
            once = launch.words_left_out(cut)
            assert launch.words_left_out(once) == once, once


def test_words_that_read_like_one_of_her_log_lines_are_left_out_from_their_beginning():
    """Someone texts her a line of her own log, or she reads one out: the pattern found first in the line is the line's
    own, and the words go from where they begin, not from where they read like a log line."""
    words = "Miso's vet said: [lang] short-ja-interjection kana=2 text=come Friday at 3"
    texted = log_line(MESSENGERS, 'messengers', 'info', f'{chat_label("Telegram")} → her: {words[:80]!r}')
    assert launch.words_left_out(texted) == texted.replace('@' + NAME, '@<name left out>').replace(
        repr(words), left_out(words))
    level, args = next((level, args) for level, args in log_calls(VOICE, {'LOG'})
                       if voice_with_words(level, args) and args[0].value.startswith('GPT-SoVITS found nothing'))
    unspoken = log_line(VOICE, 'voice', level, args[0].value,
                        tuple(evaluate(a, {'inputs': {'text': words}}) for a in args[1:]))
    assert launch.words_left_out(unspoken) == unspoken.replace(repr(words), left_out(words))
    # cut short, the line's own beginning still comes first: nothing of the words is kept
    level, message = next(call for call in gateway_word_calls() if 'tts_turn_id' in names_in(call[1]))
    spoken = log_line(GATEWAY, 'yumeha', level, evaluate(message, gateway_names(words)))
    assert spoken.endswith(repr(words))
    for cut in (spoken[:-1], spoken[:-12], launch.fit(spoken, len(spoken) - 6)):
        assert ' text=' in cut and launch.words_left_out(cut) == spoken[:spoken.index('"Miso')] + '<the rest left out>'


def test_a_line_that_writes_none_where_its_words_would_be_stays_as_it_is():
    """The gateway writes a fragment that is no text as None: there is nothing to leave out, and the line is not one
    that was cut short (the words begin with a quote)."""
    names = {**gateway_names(''), 'sentence': None}
    lines = [log_line(GATEWAY, 'yumeha', level, evaluate(message, names)) for level, message in gateway_word_calls()
             if 'sentence' in names_in(message)]
    assert any(line.endswith(' skip empty/punct-only fragment: None') for line in lines)
    for original in lines:
        assert launch.words_left_out(original) == original


@pytest.mark.parametrize('words', SAMPLES)
def test_voice_server_lines_keep_everything_but_the_sentence(words):
    calls = [(level, args) for level, args in log_calls(VOICE, {'LOG'}) if voice_with_words(level, args)]
    assert len(calls) >= 3, 'nothing to speak, resampled, a short take retried'
    names = {'inputs': {'text': words}, 'part': words, 'sr': 32000, 'want': 1.2, 'k': 1, 'parts': [1, 2, 3],
             'first': 0.4, 'units': 12.0, 'DROPOUT_MIN_UNITS': 6.0, 'n': 2, 'got': 1.1}
    for level, args in calls:
        original = log_line(VOICE, 'voice', level, args[0].value, tuple(evaluate(a, names) for a in args[1:]))
        assert original.count(repr(words)) == 1, original
        assert launch.words_left_out(original) == original.replace(repr(words), left_out(words)), original


def stand_in(message):
    """A log call's message with each formatted value replaced by a stand-in: the shape of the line, no words."""
    if isinstance(message, ast.JoinedStr):
        return ''.join(str(v.value) if isinstance(v, ast.Constant) else '7' for v in message.values)
    if isinstance(message, ast.Constant) and isinstance(message.value, str):
        return re.sub(r'%[-#0 +]*\d*(?:\.\d+)?[sdrfgxi]', '7', message.value)
    return None


@pytest.mark.parametrize('path,logger,loggers', [(GATEWAY, 'yumeha', {'logger'}), (VOICE, 'voice', {'LOG'})])
def test_every_other_service_line_stays_as_it_is(path, logger, loggers):
    """The gateway's and the voice server's other lines (the messengers service's are all written out above)."""
    checked = 0
    for level, args in log_calls(path, loggers):
        message = stand_in(args[0])
        if message is None or names_in(args[0]) & GATEWAY_WORDS or any({'part', 'inputs'} & names_in(a) for a in args[1:]):
            continue                         # a line with the words: the tests above
        for text in message.splitlines():
            original = log_line(path, logger, level, text)
            assert launch.words_left_out(original) == original, original
            checked += 1
    assert checked >= 15


# The calls in those three services that write a value with repr() and carry no words, as stand_in() writes them.
REPR_WITHOUT_WORDS = {'unknown language 7; using auto-detect'}       # the voice server: the language it was asked for


def writes_a_repr(args):
    """Whether a log call writes a value with repr() (!r, %r or repr(...)): how these services write the words."""
    nodes = [n for a in args for n in ast.walk(a)]
    formats = [n.value for n in ast.walk(args[0]) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
    return any(isinstance(n, ast.FormattedValue) and n.conversion == ord('r') for n in nodes) \
        or any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == 'repr' for n in nodes) \
        or any(re.search(r'%[-#0 +]*\d*(?:\.\d+)?r', text) for text in formats)


def unknown_repr_lines(path, loggers, with_words):
    """The log calls in path that write a value with repr() but are neither written with words by the tests above
    (with_words) nor in REPR_WITHOUT_WORDS, as stand_in() writes them."""
    return [stand_in(args[0]) or ast.unparse(args[0]) for level, args in log_calls(path, loggers)
            if writes_a_repr(args) and not with_words(level, args) and stand_in(args[0]) not in REPR_WITHOUT_WORDS]


# Every module of the three services (hane_parser.py writes to the gateway's log too). Every line of the messengers
# service is written out above, with its words or without.
SERVICE_FILES = sorted((ROOT / 'speech').glob('*.py')) + MESSENGER_FILES + [VOICE]
WITH_WORDS = {GATEWAY: gateway_with_words, VOICE: voice_with_words,
              **{path: lambda level, args: True for path in MESSENGER_FILES}}


def test_every_line_that_writes_a_value_with_repr_is_known():
    assert {GATEWAY, MESSENGERS, VOICE, ROOT / 'speech' / 'hane_parser.py'} <= set(SERVICE_FILES)
    assert sum(len(log_calls(path, LOGGERS)) for path in SERVICE_FILES) >= 100, 'the log calls are found'
    unknown = {path.name: lines for path in SERVICE_FILES
               if (lines := unknown_repr_lines(path, LOGGERS, WITH_WORDS.get(path, lambda level, args: False)))}
    assert not unknown, ('These log lines write a value with repr(). One that writes what she heard, said or was sent '
                         'needs a pattern in launch.py WORDS_IN_LOGS (and its name in the tests above); one that does '
                         f'not goes in REPR_WITHOUT_WORDS: {unknown}')


def test_a_new_line_that_writes_the_words_under_another_name_is_noticed(tmp_path):
    copy = tmp_path / 'api.py'
    copy.write_text(GATEWAY.read_text('utf-8') + '\n\ndef heard_while_muted(self, utterance):\n'
                    '    logger.info(f"[dlg {self._peer}] heard while muted: {utterance!r}")\n', 'utf-8')
    assert unknown_repr_lines(copy, {'logger'}, gateway_with_words) == ['[dlg 7] heard while muted: 7']


@pytest.mark.parametrize('path', ['brain/webui.py', 'brain/f_tools.py', 'brain/f_bridge.py', 'brain/embed_server.py',
                                  'vision/vlm_service.py', 'pet.py'])
def test_lines_of_the_logs_without_words_stay_as_they_are(path):
    """The brain, the embedder, her eyes and the pet print their log lines; none of them carries her words."""
    checked = 0
    for node in ast.walk(ast.parse((ROOT / path).read_text('utf-8'))):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ('print', 'log') and node.args:
            message = stand_in(node.args[0])
            for text in (message or '').splitlines():
                assert launch.words_left_out(text) == text, text
                checked += 1
    assert checked >= 3


def test_the_voice_models_output_under_a_failed_sentence_is_left_out():
    """The voice server copies the voice model's own output (it repeats the sentence) under "synthesis failed"."""
    level, args = next((level, args) for level, args in log_calls(VOICE, {'LOG'})
                       if isinstance(args[0], ast.Constant) and args[0].value.startswith('synthesis failed'))
    chatter = f'############ 切分文本 ############\n实际输入的目标文本:\n{SAMPLES[0]}\n实际输入的目标文本(切句后):\n[{SAMPLES[0]!r}]\n'
    values = tuple(evaluate(a, {'e': RuntimeError('CUDA out of memory'), 'type': type,
                                'q': SimpleNamespace(tail=lambda: chatter)}) for a in args[1:])
    failed = log_line(VOICE, 'voice', level, args[0].value, values).splitlines()
    assert failed[0].endswith(' E voice: synthesis failed (RuntimeError: CUDA out of memory)') and len(failed) == 6
    restart = ['', '--- 2026-12-12 12:00:09 OpenAmika starting tts: main.py --port 8002']   # the launcher's start mark
    lines = ['12:00:00 I voice: warm-up done in 4.2 s'] + failed + restart + [log_line(VOICE, 'voice', 'info', 'stopped')]
    kept = launch.log_for_zip(lines)
    assert kept == lines[:2] + ["<6 lines of the voice model's output left out>"] + lines[-2:]
    assert not any('Miso' in x or '切分' in x for x in kept)


@pytest.fixture()
def install(tmp_path, monkeypatch):
    """launch.py looking at an empty OpenAmika folder with a logs/ folder."""
    for name, value in (('ROOT', tmp_path), ('LOGS', tmp_path / 'logs'), ('PREFLIGHT', tmp_path / 'logs' / 'preflight.json')):
        monkeypatch.setattr(launch, name, value)
    monkeypatch.setattr(launch, 'gpu_info', lambda: [])
    (tmp_path / 'logs').mkdir()
    return tmp_path / 'logs'


def test_voice_model_output_that_begins_above_the_last_200_lines_is_left_out_too(install):
    voice = ['12:00:00 E voice: synthesis failed (RuntimeError: x)'] + [f'{SAMPLES[2]} {i}' for i in range(30)]
    voice += [f'12:01:{i % 60:02d} I voice: task {i:08x} sentence happy lang=en chars=12' for i in range(190)]
    (install / 'tts.log').write_text('\n'.join(voice) + '\n', 'utf-8')     # the last 200 lines begin in its output
    with zipfile.ZipFile(launch.diagnose(None, out=lambda *a: None)) as bundle:
        kept = bundle.read('logs/tts.log').decode('utf-8').splitlines()
    assert kept == voice[:1] + ["<30 lines of the voice model's output left out>"] + voice[31:]


def test_diagnose_zip_has_no_words_and_its_readme_says_what_is_left_out(install):
    words = SAMPLES[0]
    heard = log_line(GATEWAY, 'yumeha', 'info', f'[dlg 127.0.0.1:61234] commit (fresh ASR 0.38s): {words!r}')
    ordinary = log_line(GATEWAY, 'yumeha', 'info', '[dlg 127.0.0.1:61234] protect turn t-9')
    (install / 'speech.log').write_text('\n'.join([heard, ordinary] * 3) + '\n', 'utf-8')
    texted = log_line(MESSENGERS, 'messengers', 'info', f'{chat_label("Telegram")} → her: {words!r}')
    (install / 'messengers.log').write_text(texted + '\n', 'utf-8')
    (install / 'brain.log').write_text('[Hane] protected turn t-9\n', 'utf-8')
    with zipfile.ZipFile(launch.diagnose(None, out=lambda *a: None)) as bundle:
        speech = bundle.read('logs/speech.log').decode('utf-8').splitlines()
        messengers = bundle.read('logs/messengers.log').decode('utf-8')
        brain = bundle.read('logs/brain.log').decode('utf-8')
        readme = bundle.read('README.txt').decode('utf-8')
    assert speech == [heard.replace(repr(words), left_out(words)), ordinary] * 3
    assert messengers == texted.replace('@' + NAME, '@<name left out>').replace(repr(words), left_out(words)) + '\n'
    assert brain == '[Hane] protected turn t-9\n'
    assert 'The logs leave out what she heard, what she said and what people wrote her' in readme
    assert 'a log can still hold personal details' in readme
    assert 'read this zip before you post it publicly, or send it privately' in readme


def stopped(install, name, line):
    """Core component name, stopped (it died, or stopped answering) after writing line, as the launcher's main loop
    sees it: explain() puts start_failure() in its row, and Report.core_states() in logs/preflight.json."""
    (install / f'{name}.log').write_text(f'--- 2026-12-12 12:00:00 OpenAmika starting {name}: python -u {name}.py\n'
                                         f'{line}\n', 'utf-8')
    svc = launch.Service(name, ['python'], kind='core')
    svc.state, svc.detail = 'exited', f'exited with code 1 — see logs/{name}.log'
    svc.why = launch.start_failure(svc, launch.Report())
    return svc


def test_a_component_that_stopped_after_a_line_with_words_shows_that_line_without_them(install):
    """Its row (on the console and the Setup page), logs/preflight.json and the zip's preflight-last-start.json say
    what its log ended with: the time, the service and the event, not the words or the sender."""
    words = SAMPLES[0]
    heard = log_line(GATEWAY, 'yumeha', 'info', f'[dlg 127.0.0.1:61234] commit (fresh ASR 0.38s): {words!r}')
    texted = log_line(MESSENGERS, 'messengers', 'info', f'{chat_label("Telegram")} → her: {words!r}')
    cores = [stopped(install, 'speech', heard), stopped(install, 'messengers', texted)]
    shown = [heard.replace(repr(words), left_out(words)),
             texted.replace('@' + NAME, '@<name left out>').replace(repr(words), left_out(words))]
    assert [svc.why for svc in cores] == [f'its log ends with: {line}' for line in shown]
    assert all(svc.why in svc.light(0)[2] for svc in cores)
    report = launch.Report()
    report.core_states(cores)
    report.save()
    with zipfile.ZipFile(launch.diagnose(None, out=lambda *a: None)) as bundle:
        last = bundle.read('preflight-last-start.json').decode('utf-8')
    assert [check['detail'] for check in json.loads(last)['checks']] == [svc.why for svc in cores]
    for text in (last, launch.PREFLIGHT.read_text('utf-8')):
        assert 'Miso' not in text and NAME not in text


def test_words_that_name_an_error_are_not_the_reason_a_component_stopped(install):
    """The launcher looks for a known error in the log (a missing module, no memory left). It looks after the words
    are gone: a sentence that names such an error is not taken for the reason, and is not quoted in it."""
    words = 'Miso said ImportError: DLL load failed, then CUDA out of memory'
    heard = log_line(GATEWAY, 'yumeha', 'info', f'[dlg 127.0.0.1:61234] commit (fresh ASR 0.38s): {words!r}')
    svc = stopped(install, 'speech', heard)
    assert svc.why == 'its log ends with: ' + heard.replace(repr(words), left_out(words))


def test_the_start_report_an_older_launcher_saved_loses_the_words_in_the_zip(install):
    """Launchers before 2026-12 kept that last line as it was, cut to 160 columns: the closing quote may be gone."""
    heard = log_line(GATEWAY, 'yumeha', 'info', f'[dlg 127.0.0.1:61234] commit (fresh ASR 0.38s): {LONG!r}')
    texted = log_line(MESSENGERS, 'messengers', 'info', f'{chat_label("Telegram")} → her: {SAMPLES[0]!r}')
    port = {'level': 'ok', 'name': 'brain port', 'detail': '5202 is free'}
    saved = {'at': '2026-12-01T10:00:00', 'summary': {'ok': 1, 'warn': 0, 'err': 2}, 'checks': [
        port, {'level': 'err', 'name': 'speech start', 'detail': 'its log ends with: ' + launch.fit(heard, 160)},
        {'level': 'err', 'name': 'messengers start', 'detail': 'its log ends with: ' + launch.fit(texted, 160)}]}
    launch.PREFLIGHT.write_text(json.dumps(saved, ensure_ascii=False, indent=2), 'utf-8')
    with zipfile.ZipFile(launch.diagnose(None, out=lambda *a: None)) as bundle:
        last = json.loads(bundle.read('preflight-last-start.json'))
    assert last == {**saved, 'checks': [
        port, {'level': 'err', 'name': 'speech start',
               'detail': 'its log ends with: ' + heard[:heard.index(repr(LONG))] + '<the rest left out>'},
        {'level': 'err', 'name': 'messengers start', 'detail': 'its log ends with: ' + texted.replace(
            '@' + NAME, '@<name left out>').replace(repr(SAMPLES[0]), left_out(SAMPLES[0]))}]}


def test_a_start_report_that_cannot_be_read_is_not_copied_into_the_zip(install):
    launch.PREFLIGHT.write_text('{"checks": [{"detail": "its log ends with: [dlg 127.0.0.1:61234] commit (fresh '
                                'ASR 0.38s): \'Miso', 'utf-8')                    # a write that was cut off
    with zipfile.ZipFile(launch.diagnose(None, out=lambda *a: None)) as bundle:
        last = bundle.read('preflight-last-start.json').decode('utf-8')
    assert last.startswith('unreadable: ') and 'Miso' not in last


@pytest.mark.parametrize('separator', ['\u2028', '\u2029', '\x85', '\x0b', '\x0c', '\x1c', '\x1d', '\x1e', '\r'])
def test_a_sender_whose_name_holds_another_kind_of_line_break_is_left_out_all_the_same(install, separator):
    """The services end a line with a newline (CR LF on Windows); str.splitlines() also breaks at these, and a sender's
    name can hold them: the part of the line after such a break would keep the message, and the name with it."""
    name, words = f'Ada{separator}Example', SAMPLES[0]
    written = []
    for kind in LABEL_KINDS:                             # every line that writes the chat label
        names = messenger_names(words, chat_label(kind).replace(NAME, name), how='halted at deep_done')
        written += [line for line in messenger_lines(names) if name in line]
    texted = next(line for line in written if ' → her: ' in line)
    written = [line for line in written if line != texted] + [texted]         # the message last: her log ends with it
    start = '--- 2026-12-12 12:00:00 OpenAmika starting messengers: python -u messengers/service.py'
    (install / 'messengers.log').write_bytes(''.join(f'{line}\r\n' for line in [start] + written).encode('utf-8'))
    kept = [shown(line, words, name) for line in written]
    assert len(kept) >= 20 and not any('Ada' in line or 'Example' in line or 'Miso' in line for line in kept)
    svc = launch.Service('messengers', ['python'], kind='core')
    svc.state = 'exited'
    assert launch.start_failure(svc) == f'its log ends with: {kept[-1]}'
    with zipfile.ZipFile(launch.diagnose(None, out=lambda *a: None)) as bundle:
        assert bundle.read('logs/messengers.log').decode('utf-8') == '\n'.join([start] + kept) + '\n'


def test_only_the_end_of_a_messengers_line_still_loses_the_message():
    """Launchers before 2026-12 broke a log line where a sender's name held one of those line breaks and kept only its
    end in their report: the message is left out all the same (the end of the name, which nothing marks, stays)."""
    end = f'Example → her: {SAMPLES[0]!r}'
    assert launch.without_words({'checks': [{'name': 'messengers start', 'detail': f'its log ends with: {end}'}]}) == {
        'checks': [{'name': 'messengers start', 'detail': f'its log ends with: Example → her: {left_out(SAMPLES[0])}'}]}


def test_a_log_read_from_inside_a_line_leaves_that_part_of_a_line_out(install):
    """The zip reads the last megabyte of a log. When that begins inside a line, the end of that line (here the end of
    what she heard, closing quote and all) is no line of its own and matches no pattern."""
    heard = log_line(GATEWAY, 'yumeha', 'info', f'[dlg 127.0.0.1:61234] commit (fresh ASR 0.38s): {LONG!r}')
    after = 'o' * (1048576 - 60 - 1)                    # one line: the megabyte begins 60 bytes before heard ends
    (install / 'speech.log').write_bytes(f'{heard}\n{after}\n'.encode('utf-8'))
    with zipfile.ZipFile(launch.diagnose(None, out=lambda *a: None)) as bundle:
        assert bundle.read('logs/speech.log').decode('utf-8') == f'{after}\n'


def test_a_line_its_service_is_still_writing_keeps_no_words(install):
    """A log read while its service is in the middle of a line: the line has no closing quote and no newline yet."""
    start = '--- 2026-12-12 12:00:00 OpenAmika starting speech: python -u speech/api.py'
    heard = log_line(GATEWAY, 'yumeha', 'info', f'[dlg 127.0.0.1:61234] commit (fresh ASR 0.38s): {LONG!r}')
    (install / 'speech.log').write_bytes(f'{start}\r\n{heard[:-40]}'.encode('utf-8'))
    shown = heard[:heard.index(repr(LONG))] + '<the rest left out>'
    svc = launch.Service('speech', ['python'], kind='core')
    svc.state = 'exited'
    assert launch.start_failure(svc) == f'its log ends with: {shown}'
    with zipfile.ZipFile(launch.diagnose(None, out=lambda *a: None)) as bundle:
        assert bundle.read('logs/speech.log').decode('utf-8') == f'{start}\n{shown}\n'


def test_a_progress_bar_redrawn_in_place_is_one_line_for_each_redraw(install):
    """A progress bar redraws itself after a carriage return, all on one line of the log (a line is read whole, for
    its words). A component that is late or stopped shows the last redraw, and the zip has a line for each."""
    start = '--- 2026-12-12 12:00:00 OpenAmika starting vision: python -u vision/vlm_service.py'
    redraws = [f'Loading checkpoint shards: {done * 50:3d}%|{"#" * done * 5:<10}| {done}/2 [00:0{done}<00:0{2 - done}]'
               for done in range(2)]
    log = f'{start}\r\nloading the model\r\n\r{redraws[0]}\r{redraws[1]}'              # the bar is not finished
    (install / 'vision.log').write_bytes(log.encode('utf-8'))
    svc = launch.Service('vision', ['python'], kind='core')
    svc.state = 'timeout'
    assert launch.start_failure(svc) == 'its log ends with: ' + ' '.join(redraws[1].split())
    with zipfile.ZipFile(launch.diagnose(None, out=lambda *a: None)) as bundle:
        kept = bundle.read('logs/vision.log').decode('utf-8')
    assert kept == '\n'.join([start, 'loading the model', ''] + redraws) + '\n'


def test_a_progress_bar_longer_than_what_is_read_still_shows_its_last_redraw(install):
    """A bar that redraws itself for a long download is one line of the log, longer than the 256 KB the launcher reads
    of it: what comes after its last carriage return is a redraw from its own beginning, and that is shown. A line
    without one, read from inside, is left out as before (its words cannot be found without its beginning)."""
    start = '--- 2026-12-12 12:00:00 OpenAmika starting embedder: python -u brain/embed_server.py'
    redraw = 'model.safetensors: {:3d}%|{:<40}| {:.2f}G/4.26G [00:{:02d}<05:00, 12.3MB/s]'
    bar = ''.join('\r' + redraw.format(i % 100, '#' * (i % 40), i / 250, i % 60) for i in range(4000))
    assert len(bar) > 262144 * 1.5
    svc = launch.Service('embedder', ['python'], kind='core')
    svc.state = 'timeout'
    for end in ('', '\r\n'):                               # still drawing, or done with its line
        (install / 'embedder.log').write_bytes(f'{start}\r\ndownloading it once\r\n{bar}{end}'.encode('utf-8'))
        assert launch.start_failure(svc) == 'its log ends with: ' + launch.fit(' '.join(redraw.format(
            99, '#' * 39, 3999 / 250, 39).split()), 160)
    (install / 'embedder.log').write_bytes(f'{start}\r\n{"o" * 300_000}'.encode('utf-8'))
    assert launch.log_end(install / 'embedder.log', 262144) == [] and launch.start_failure(svc) == ''


def crafted(beginning, size=200 * 1024):
    """One log line of size characters made of nothing but beginning."""
    return '2026-12-12 12:00:00,000 [INFO] ' + (beginning * (size // len(beginning) + 1))[:size]


@pytest.mark.parametrize('beginning', [
    '[messengers] Telegram chat with @Ada ', '[messengers] Discord #general with @Ada ',
    '[messengers] last chat (Telegram chat with @Ada', '[messengers] turn m: could not send to Discord DM with @',
    '[messengers] turn m: end · 1 message(s) to Telegram chat ', '[dlg ', "[dlg 1] partial #1 (0.1s): 'Ada",
    '[lang] expected=', '[lang] MISMATCH ', ' voice: sentence 1/2: ', " → her: 'Ada' ",
    '[messengers] discord #general: @Ada ', '[messengers] discord #general (place: x): addressed · @Ada ',
    '[messengers] discord: channel 1: 2 turn(s) answering @Ada ', '[messengers] discord: her last chat (Discord #Ada',
    '[messengers] discord: post check decide got no answer (ValueError: Ada'])
def test_a_line_made_of_the_beginnings_the_patterns_look_for_is_read_in_well_under_a_second(beginning):
    """The words in a line can be anything (what someone texts her, what she heard), and so can a sender's name. Each
    stretch a pattern skips has a bound, so a line of 200 KB made of nothing but such beginnings takes milliseconds
    (before the bounds, minutes), and loses its words and its sender all the same."""
    line = crafted(beginning)
    began = time.perf_counter()
    kept = launch.words_left_out(line)
    assert time.perf_counter() - began < 0.5, beginning
    if 'Ada' in beginning:
        assert 'Ada' not in kept, kept[:200]
    assert launch.words_left_out(kept) == kept


def test_a_messengers_line_with_twenty_thousand_with_at_is_read_at_once():
    line = '12:00:00 [messengers] Telegram chat' + ' with @a' * 20000 + f" with @{NAME} → her: 'Miso'"
    began = time.perf_counter()
    kept = launch.words_left_out(line)
    assert time.perf_counter() - began < 0.5
    assert kept == '12:00:00 [messengers] Telegram chat with @<name left out>'      # no name within 200: cut short
    assert 'Miso' not in kept and NAME not in kept


@pytest.mark.parametrize('length', [1, 64, 200, 201, 5000])
def test_a_sender_of_any_length_is_left_out(length):
    """A name of up to 200 characters is found whole; a longer one (no service writes one) is taken for a line cut
    short in the name, so everything after "with @" goes, the message with it."""
    name = ('Ada Example ' * (length // 12 + 1))[:length]
    label = chat_label('Telegram').replace(NAME, name)
    line = log_line(MESSENGERS, 'messengers', 'info', f'{label} → her: {SAMPLES[0]!r}')
    kept = launch.words_left_out(line)
    head = line[:line.index('@') + 1]
    if length <= 200:
        assert kept == f'{head}<name left out> → her: {left_out(SAMPLES[0])}'
    else:
        assert kept == f'{head}<name left out>'
    assert 'Ada' not in kept and 'Miso' not in kept


def lines_naming(name, channel='#' + CHANNEL, error=ERROR):
    """Every messengers line that names the chat (its label holds the sender's name, a Discord channel's label the
    channel's too) or a server channel on its own, for each kind of chat, written with the service's own f-strings
    (messenger_lines)."""
    lines = []
    for kind in LABEL_KINDS:
        label = chat_label(kind).replace(NAME, name).replace('#' + CHANNEL, channel)
        names = messenger_names(SAMPLES[0], label, how='halted at deep_done', error=Refused(error), where=channel)
        lines += [line for line in messenger_lines(names) if name in line or channel in line]
    assert len(lines) >= 20
    return lines


@pytest.mark.parametrize('name', ['Ada: SRNAME1', 'Ada: SRNAME1: and more', 'Ada) is not reachable: SRNAME1',
                                  'Ada → her: SRNAME1', 'Ada) is not reachable: SRNAME1: 403'])
def test_a_sender_name_that_holds_what_follows_it_in_a_line_is_left_out_whole(name):
    """A sender picks their own name, and it can hold the text that comes after the name in a line: ': ' before the
    error of a reply that could not be sent, ') is not reachable: ' in the line about the last chat. The name is
    taken up to the last such mark within its bound (200 characters), so no part of it stays; the error the service
    wrote after it stays when it holds no such mark itself."""
    checked = 0
    for line in lines_naming(name):
        kept = launch.words_left_out(line)
        assert 'SRNAME1' not in kept and 'Ada' not in kept and 'Miso' not in kept, kept
        assert launch.words_left_out(kept) == kept
        if '[messengers] turn msg-0123456789ab: could not send to ' in line:
            assert '@<name left out>: 403 Forbidden; ' in kept, kept
            checked += 1
        elif '[messengers] last chat (' in line:
            assert kept.endswith('@<name left out>) is not reachable: 403 Forbidden'), kept
            checked += 1
    assert checked == 9, 'two lines of a reply that could not be sent and one of the last chat, for each kind of chat'


def test_an_error_with_the_same_mark_after_a_name_loses_its_beginning_with_the_name():
    """The name goes up to the last ': ' within its bound: an error that holds one too keeps only what comes after
    its last one there."""
    for line in lines_naming(NAME, error='Forbidden: bot was blocked by the user'):
        if 'could not send to' in line:
            assert '@<name left out>: bot was blocked by the user; ' in launch.words_left_out(line)


def test_a_line_whose_error_holds_many_marks_keeps_what_it_kept_when_read_again():
    """The start report goes through the filter twice (when it is saved, and in the zip). '<name left out>' is shorter
    than the name it stands for, so the second reading could reach marks the first could not: the name is carried on
    over every mark that a name in its place could still reach, so the second reading changes nothing."""
    error = ': '.join(f'part{i} ' + 'x' * 60 for i in range(40))       # a mark every 68 characters, far past 200
    for name in ('Ada: ' + 'y' * 150, 'Ada'):
        for line in lines_naming(name, error=error):
            began = time.perf_counter()
            once = launch.words_left_out(line)
            assert time.perf_counter() - began < 0.5
            assert launch.words_left_out(once) == once and 'Ada' not in once and 'yyy' not in once, once
            if 'could not send to ' in line:
                assert '@<name left out>: part39 ' + 'x' * 60 + '; ' in once, once


@pytest.mark.parametrize('name, channel', [
    ('Ada: ImportError: SRNAME2', '#' + CHANNEL),
    ("Ada: ModuleNotFoundError: No module named 'SRNAME2'", '#' + CHANNEL),
    ('Ada: CUDA out of memory SRNAME2', '#' + CHANNEL),
    (NAME, '#ImportError: SRNAME2'),                        # whoever named the channel chose these words
    (NAME, "#ModuleNotFoundError: No module named 'SRNAME2'"),
])
def test_a_name_in_a_messengers_line_is_never_the_reason_a_component_stopped(install, name, channel):
    """The launcher looks for a known error (a missing module, no memory left) only in lines that name no chat and no
    channel: a sender's or a channel's name that reads like one is not the reason shown on the dashboard, her pages
    and in the zip. The line itself is still what the log ends with, without the sender and the channel's name."""
    for line in lines_naming(name, channel):
        svc = stopped(install, 'messengers', line)
        assert svc.why == f'its log ends with: {launch.fit(launch.words_left_out(line), 160)}', svc.why
        assert 'Ada' not in svc.why and 'SRNAME2' not in svc.why, svc.why


def test_a_known_error_of_the_messengers_service_itself_is_still_found(install):
    error = "ModuleNotFoundError: No module named 'discord'"
    (install / 'messengers.log').write_text('--- 2026-12-12 12:00:00 OpenAmika starting messengers: python -u '
                                            f'messengers/service.py\n{error}\n'
                                            + '\n'.join(lines_naming(NAME)[:2]) + '\n', 'utf-8')
    svc = launch.Service('messengers', ['python'], kind='core')
    svc.state = 'exited'
    assert launch.start_failure(svc).startswith('the environment is broken: the Python module discord is missing')
