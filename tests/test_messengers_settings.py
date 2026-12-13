"""messengers/core.py: the settings of config/messengers.json as the Setup page saves and sees them. A save is applied
whole or not at all and says what it did not read (apply_save); the page is shown the config with nothing secret in
it and the ranges it may offer (public_view, limits). No network, no Discord."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "messengers") not in sys.path:
    sys.path.insert(0, str(ROOT / "messengers"))

import core  # noqa: E402

TOKEN = "tok-1234567"


def configured(**discord):
    cfg = core.default_config()
    cfg["discord"].update({"enabled": True, "token": TOKEN, "allowed_users": [111], **discord})
    return cfg


def refusal(cfg, update):
    with pytest.raises(core.Refused) as caught:
        core.apply_save(cfg, update)
    return caught.value.code, caught.value.error


def listen_of(saved):
    return saved.cfg["discord"]["listen"]


# ───────────────────────────── the owner ─────────────────────────────
def test_the_owner_is_set_cleared_and_refused_when_it_is_not_digits():
    cfg = configured()
    saved = core.apply_save(cfg, {"discord": {"owner": " 111 "}})
    assert saved.cfg["discord"]["owner"] == "111" and saved.unread == []
    assert "owner" not in core.apply_update(saved.cfg, {"discord": {"owner": ""}})["discord"]
    assert "owner" not in core.apply_update(saved.cfg, {"discord": {"owner": None}})["discord"]
    for junk in ("sam", "@sam", "0", "-5", "1.5", "1" * 21, True, [111], {"id": 111}):
        assert refusal(saved.cfg, {"discord": {"owner": junk}}) == ("discord.owner", core.OWNER_REFUSED), junk
    assert cfg["discord"].get("owner") is None                       # the input is never changed


def test_an_owner_who_is_not_on_the_allow_list_is_put_on_it():
    out = core.apply_update(configured(), {"discord": {"owner": "222"}})
    assert out["discord"]["allowed_users"] == [111, 222]
    out = core.apply_update(out, {"discord": {"allowed_users": ["333"]}})            # he stays on it
    assert out["discord"]["allowed_users"] == [222, 333]
    # a save of something else does not touch the list, even where a hand edit left him off it
    hand = configured(owner="444")
    assert core.apply_update(hand, {"sfx_emoji": True})["discord"]["allowed_users"] == [111]


def test_a_second_account_added_to_a_list_of_one_keeps_the_first_as_the_owner():
    out = core.apply_update(configured(), {"discord": {"allowed_users": "111, 222"}})
    assert out["discord"]["owner"] == "111" and out["discord"]["allowed_users"] == [111, 222]
    # a list replaced by others is no addition, and a saved owner or an owner in the same save wins
    assert "owner" not in core.apply_update(configured(), {"discord": {"allowed_users": [222, 333]}})["discord"]
    assert core.apply_update(configured(owner="999"), {"discord": {"allowed_users": [111, 222]}})["discord"]["owner"] == "999"
    assert "owner" not in core.apply_update(configured(), {"discord": {"allowed_users": [111, 222], "owner": ""}})["discord"]


def test_a_companion_bot_is_never_kept_as_the_owner_when_a_person_is_added():
    """F01: the owner is the only allowed account that is not a bot. A list of a companion bot alone has none, so the
    person who adds himself to it is the owner she finds; the bot is never written as discord.owner."""
    out = core.apply_save(configured(allowed_users=[900]), {"discord": {"allowed_users": ["900", "111"]}}, bots=[900]).cfg
    assert "owner" not in out["discord"] and out["discord"]["allowed_users"] == [111, 900]
    assert core.owner_id(out, bots=[900]) == "111"
    # him and his companion bot, then a friend: the one she took for him is kept, the bot is not
    out = core.apply_save(configured(allowed_users=[111, 900]), {"discord": {"allowed_users": [111, 900, 222]}},
                          bots=[900]).cfg
    assert out["discord"]["owner"] == "111"
    # a bot added to him alone: he stays the one she finds, and nothing needs saving for it
    out = core.apply_save(configured(), {"discord": {"allowed_users": [111, 900]}}, bots=[900]).cfg
    assert "owner" not in out["discord"] and core.owner_id(out, bots=[900]) == "111"


def test_owner_id_is_the_saved_one_else_the_only_person_on_the_list():
    assert core.owner_id(configured(owner="222")) == "222"
    assert core.owner_id(configured()) == "111"
    assert core.owner_id(configured(allowed_users=[111, 222])) == ""                 # she cannot tell which is him
    assert core.owner_id(configured(allowed_users=[111, 900]), bots=[900]) == "111"  # a companion bot is never him
    assert core.owner_id(configured(allowed_users=[])) == ""
    states = [core.owner_state(cfg) for cfg in (configured(owner="222"), configured(), configured(allowed_users=[1, 2]))]
    assert states == ["set", "the only allowed account", "not set"]


# ───────────────────────────── what a save reads ─────────────────────────────
def test_flags_are_json_booleans_only_and_the_rest_is_named_unread():
    saved = core.apply_save(configured(), {"sfx_emoji": "true", "discord": {"enabled": "false", "listen": {
        "enabled": "yes", "public_enabled": 1, "chime": {"enabled": "on"}}}})
    assert saved.cfg["discord"]["enabled"] is True and saved.cfg["sfx_emoji"] is False
    assert listen_of(saved)["enabled"] is False and listen_of(saved)["public_enabled"] is False
    assert saved.unread == ["sfx_emoji", "discord.enabled", "discord.listen.enabled", "discord.listen.public_enabled",
                            "discord.listen.chime.enabled"]
    assert core.apply_save(configured(), {"sfx_emoji": True}).cfg["sfx_emoji"] is True


def test_a_number_that_cannot_be_read_keeps_the_saved_one_and_one_out_of_range_is_clamped_and_named():
    cfg = configured(listen=core.stored_listen({"continue_window_s": 600, "chime": {"eagerness": 0.9},
                                                "post_check": {"advisor": "decide", "caution": 0.9}}))
    for junk in ("", None, "soon", True, [], {}, float("nan")):
        saved = core.apply_save(cfg, {"discord": {"listen": {"continue_window_s": junk, "chime": {"eagerness": junk},
                                                             "post_check": {"caution": junk}}}})
        listen = listen_of(saved)
        assert (listen["continue_window_s"], listen["chime"]["eagerness"], listen["post_check"]["caution"]) == (600, 0.9, 0.9)
        assert saved.unread == ["discord.listen.continue_window_s", "discord.listen.chime.eagerness",
                                "discord.listen.post_check.caution"], junk
    saved = core.apply_save(cfg, {"discord": {"listen": {"continue_window_s": 99999, "context_messages": "20",
                                                         "chime": {"per_hour": 2.5}}}})
    assert (listen_of(saved)["continue_window_s"], listen_of(saved)["context_messages"]) == (3600, 20)
    assert saved.changed == {"discord.listen.continue_window_s": 3600.0, "discord.listen.chime.per_hour": 2}
    assert saved.unread == []


def test_a_number_given_as_text_is_read_as_python_reads_a_number_of_that_kind():
    """A hand-written file and a script may write "180"; the page sends JSON numbers. A whole number given as text must
    be digits: "2.5" is not one, while the number 2.5 is kept as 2."""
    saved = core.apply_save(configured(), {"discord": {"listen": {"continue_window_s": " 90 ", "context_messages": "20",
                                                                  "chime": {"per_hour": "2.5", "cooldown_s": "inf"}}}})
    listen = listen_of(saved)
    assert (listen["continue_window_s"], listen["context_messages"], listen["chime"]["cooldown_s"]) == (90.0, 20, 86400.0)
    assert listen["chime"]["per_hour"] == 2 and saved.unread == ["discord.listen.chime.per_hour"]
    assert saved.changed == {"discord.listen.chime.cooldown_s": 86400.0}


def test_advisor_timeout_s_null_makes_the_wait_follow_its_advisor_again():
    cfg = configured(listen=core.stored_listen({"chime": {"advisor": "brain", "advisor_timeout_s": 5},
                                                "post_check": {"advisor": "decide", "advisor_timeout_s": 3}}))
    saved = core.apply_save(cfg, {"discord": {"listen": {"chime": {"advisor_timeout_s": None},
                                                         "post_check": {"advisor_timeout_s": None}}}})
    assert (saved.unread, saved.changed) == ([], {})
    assert "advisor_timeout_s" not in listen_of(saved)["chime"] and "post_check" in listen_of(saved)
    assert "advisor_timeout_s" not in listen_of(saved)["post_check"]
    listen = core.listen_settings(listen_of(saved))
    assert (listen.chime.advisor_settings.timeout_s, listen.post_check.advisor_settings.timeout_s) == (8.0, 2.0)
    # a file that writes null says nothing in the log either
    assert core.unread_listen({"chime": {"advisor_timeout_s": None}, "post_check": {"advisor_timeout_s": None}}) == []


def test_a_stored_block_reads_the_same_when_it_is_stored_again():
    """A number clamped at a bound is the kind it always is (3600.0, never 3600): a value saved twice is the same JSON,
    so Service.apply sees no change and starts no bot for it."""
    raw = {"continue_window_s": 99999, "context_messages": 999, "chime": {"cooldown_s": -5, "per_hour": 600},
           "places": {"60": {"hear": "humans", "max_wait_s": 99999, "trip": {"window_s": 1}}}}
    once = core.stored_listen(raw)
    assert json.dumps(core.stored_listen(once), sort_keys=True) == json.dumps(once, sort_keys=True)
    assert isinstance(once["continue_window_s"], float) and isinstance(once["context_messages"], int)


def test_keys_that_are_not_known_are_named_also_the_mistyped_ones_of_listen_and_chime():
    saved = core.apply_save(configured(), {"discrod": {}, "discord": {"enabld": True, "listen": {
        "enabld": True, "chime": {"egerness": 0.9, "advisor": "decide"}, "post_check": {"adviser": "decide"},
        "public_budget": {"per_hour": 5, "per_week": 9}}}, "telegram": {"owner": "123"}})
    assert saved.unread == ["discrod", "discord.enabld", "discord.listen.enabld", "discord.listen.public_budget.per_week",
                            "discord.listen.chime.egerness", "discord.listen.post_check.adviser", "telegram.owner"]
    assert listen_of(saved)["chime"]["advisor"] == "decide" and listen_of(saved)["public_budget"]["per_hour"] == 5
    assert "owner" not in saved.cfg["telegram"]
    # loading names them too, by their paths
    assert core.unread_listen({"enabld": True, "chime": {"egerness": 1}, "public_owner_name": "always",
                               "nicknames": ["Ami", 5]}) == ["enabld", "public_owner_name", "nicknames.2",
                                                             "chime.egerness"]


def test_her_names_go_as_a_list_and_a_name_with_a_comma_stays_one_name():
    saved = core.apply_save(configured(), {"discord": {"listen": {"nicknames": ["Ami, the brave", " Amika ", 7]}}})
    assert listen_of(saved)["nicknames"] == ["Ami, the brave", "Amika"] and saved.unread == ["discord.listen.nicknames.3"]
    again = core.apply_update(saved.cfg, {"discord": {"listen": {"enabled": True}}})
    assert again["discord"]["listen"]["nicknames"] == ["Ami, the brave", "Amika"]
    many = core.apply_save(configured(), {"discord": {"listen": {"nicknames": [f"name {n}" for n in range(25)]}}})
    assert len(listen_of(many)["nicknames"]) == core.MAX_NICKNAMES
    assert many.unread == [f"discord.listen.nicknames (only the first {core.MAX_NICKNAMES} are read)"]
    assert listen_of(core.apply_save(configured(), {"discord": {"listen": {"nicknames": "Ami, Amika"}}}))["nicknames"] == [
        "Ami", "Amika"]                                                       # a script's string is still split


def test_the_public_settings_are_kept():
    saved = core.apply_save(configured(), {"discord": {"listen": {
        "public_enabled": True, "public_owner_name": "display", "public_budget": {"per_hour": 5000, "per_day": "50"},
        "context_max_age_s": 10}}})
    listen = listen_of(saved)
    assert (listen["public_enabled"], listen["public_owner_name"], listen["public_budget"], listen["context_max_age_s"]) == (
        True, "display", {"per_hour": 1200, "per_day": 50}, 60.0)
    assert saved.changed == {"discord.listen.context_max_age_s": 60.0, "discord.listen.public_budget.per_hour": 1200}
    assert core.apply_save(configured(), {"discord": {"listen": {"public_owner_name": "always"}}}).unread == [
        "discord.listen.public_owner_name"]


# ───────────────────────────── never say ─────────────────────────────
def test_typed_lines_are_added_to_the_saved_list_and_a_line_already_on_it_is_named_by_its_position():
    cfg = configured(listen=core.stored_listen({"never_say": ["Springfield", "Example Street"]}))
    saved = core.apply_save(cfg, {"discord": {"listen": {"never_say_add": ["Sam Example", "  ", "SPRINGFIELD",
                                                                          "李明", "sam example"]}}})
    assert listen_of(saved)["never_say"] == ["Springfield", "Example Street", "Sam Example", "李明"]
    assert saved.never_say == {"added": 2, "total": 4, "not_added": [3, 5]}
    assert core.public_view(saved.cfg)["discord"]["listen"]["never_say"] == 4
    assert "Springfield" not in json.dumps(core.public_view(saved.cfg))


def test_a_line_too_short_refuses_the_save_by_its_position_and_two_characters_of_chinese_japanese_or_korean_are_kept():
    cfg = configured(listen=core.stored_listen({"never_say": ["Springfield"]}))
    assert refusal(cfg, {"discord": {"listen": {"never_say_add": ["Sam Example", "Bo"]}}}) == (
        "discord.listen.never_say_add", "Line 2 is too short: at least 3 characters (2 in Chinese, Japanese or Korean).")
    assert refusal(cfg, {"discord": {"listen": {"never_say_add": ["Bo", "Li", "ok then"]}}})[1].startswith(
        "Lines 1 and 2 are too short:")
    for name in ("李明", "さく", "サク", "민수", "山田"):
        assert core.apply_update(cfg, {"discord": {"listen": {"never_say_add": [name]}}})["discord"]["listen"][
            "never_say"] == ["Springfield", name], name
    assert core.never_say_entries(["ab", "a b c", "李"]) == ("a b c",)


def test_a_line_with_a_comma_is_one_entry():
    saved = core.apply_save(configured(), {"discord": {"listen": {"never_say_add": ["Sam Example, Springfield"]}}})
    assert listen_of(saved)["never_say"] == ["Sam Example, Springfield"]


def test_the_list_holds_a_hundred_and_a_save_past_that_is_refused():
    cfg = configured(listen=core.stored_listen({"never_say": [f"entry number {n}" for n in range(98)]}))
    assert refusal(cfg, {"discord": {"listen": {"never_say_add": ["one more", "two more", "three more"]}}}) == (
        "discord.listen.never_say_add", "The list holds 100 entries. 98 are saved, so 2 more fit.")
    assert core.apply_save(cfg, {"discord": {"listen": {"never_say_add": ["one more", "two more"]}}}).never_say[
        "total"] == 100
    # the counts are words a person reads: one is one
    for kept, words in ((99, "99 are saved, so 1 more fits."), (1, "1 is saved, so 99 more fit."),
                        (100, "100 are saved, so no more fit.")):
        full = configured(listen=core.stored_listen({"never_say": [f"entry number {n}" for n in range(kept)]}))
        lines = [f"new line {n}" for n in range(101 - kept)]
        assert refusal(full, {"discord": {"listen": {"never_say_add": lines}}})[1] == f"The list holds 100 entries. {words}"


def test_a_typed_line_that_is_not_text_is_named_unread_by_its_position():
    saved = core.apply_save(configured(), {"discord": {"listen": {"never_say_add": ["Sam Example", 5, None, ""]}}})
    assert listen_of(saved)["never_say"] == ["Sam Example"] and saved.never_say["added"] == 1
    assert saved.unread == ["discord.listen.never_say_add.2", "discord.listen.never_say_add.3"]


def test_clear_empties_the_list_before_an_add_and_the_count_sent_back_changes_nothing():
    cfg = configured(listen=core.stored_listen({"never_say": ["Springfield", "Example Street"]}))
    saved = core.apply_save(cfg, {"discord": {"listen": {"clear_never_say": True}}})
    assert "never_say" not in listen_of(saved) and saved.never_say == {"added": 0, "total": 0, "not_added": []}
    saved = core.apply_save(cfg, {"discord": {"listen": {"clear_never_say": True, "never_say_add": ["Kiri Example"]}}})
    assert listen_of(saved)["never_say"] == ["Kiri Example"]
    saved = core.apply_save(cfg, {"discord": {"listen": {"never_say": 2}}})          # the count, as the page sees it
    assert listen_of(saved)["never_say"] == ["Springfield", "Example Street"]
    assert saved.unread == ["discord.listen.never_say"]
    assert core.apply_save(cfg, {"discord": {"listen": {"enabled": True}}}).never_say is None


def test_a_whole_list_from_a_script_replaces_it_and_one_with_nothing_to_keep_is_refused():
    cfg = configured(listen=core.stored_listen({"never_say": ["Springfield"]}))
    saved = core.apply_save(cfg, {"discord": {"listen": {"never_say": ["Kiri Example", "ab"]}}})
    assert listen_of(saved)["never_say"] == ["Kiri Example"] and saved.unread == ["discord.listen.never_say.2"]
    assert refusal(cfg, {"discord": {"listen": {"never_say": ["ab", "c"]}}}) == (
        "discord.listen.never_say", "None of the entries can be kept: entries 1 and 2 are too short (at least 3 "
                                    "characters, 2 in Chinese, Japanese or Korean).")
    assert "never_say" not in listen_of(core.apply_save(cfg, {"discord": {"listen": {"never_say": []}}}))


# ───────────────────────────── advisors ─────────────────────────────
def test_an_advisor_is_one_of_the_names_and_a_model_is_a_model_key():
    for name in core.ADVISORS:
        assert listen_of(core.apply_save(configured(), {"discord": {"listen": {"chime": {"advisor": name}}}}))[
            "chime"]["advisor"] == name
    assert refusal(configured(), {"discord": {"listen": {"post_check": {"advisor": "gpt"}}}}) == (
        "discord.listen.post_check.advisor", "Unknown advisor “gpt”. Choose never, brain or decide.")
    assert refusal(configured(), {"discord": {"listen": {"chime": {"advisor": None}}}})[0] == "discord.listen.chime.advisor"
    saved = core.apply_save(configured(), {"discord": {"listen": {"chime": {"advisor_model": "surface:ollama:gemma3:4b"}}}})
    assert listen_of(saved)["chime"]["advisor_model"] == "surface:ollama:gemma3:4b"
    for junk in ("a\nb", "x" * 201, 5):
        assert refusal(configured(), {"discord": {"listen": {"chime": {"advisor_model": junk}}}}) == (
            "discord.listen.chime.advisor_model", core.MODEL_REFUSED)


@pytest.mark.parametrize("url,error", [
    ("ftp://127.0.0.1/v1", core.ADDRESS_SHAPE), ("127.0.0.1:8610/v1", core.ADDRESS_SHAPE),
    ("http://", core.ADDRESS_SHAPE), ("http://host name/v1", core.ADDRESS_SHAPE),
    ("http://127.0.0.1:99999/v1", core.ADDRESS_SHAPE), (7, core.ADDRESS_SHAPE),
    ("http://user:pw@127.0.0.1:8610/v1", "Leave the user name and password out of the address.")])
def test_an_advisor_address_is_http_or_https_with_a_host_and_no_password(url, error):
    for block in ("chime", "post_check"):
        assert refusal(configured(), {"discord": {"listen": {block: {"advisor_url": url}}}}) == (
            f"discord.listen.{block}.advisor_url", error)


def test_an_address_on_another_computer_needs_advisor_remote():
    remote = "http://10.0.0.5:8610/v1"
    assert refusal(configured(), {"discord": {"listen": {"chime": {"advisor_url": remote}}}}) == (
        "discord.listen.chime.advisor_url", "10.0.0.5 is not this PC. Send advisor_remote: true with it to allow it.")
    saved = core.apply_save(configured(), {"discord": {"listen": {"chime": {"advisor_url": remote + "/",
                                                                             "advisor_remote": True}}}})
    chime = listen_of(saved)["chime"]
    assert (chime["advisor_url"], chime["advisor_remote"]) == (remote, True)
    # saved once, it may be saved again without the flag; switching the flag off refuses, a local address does not
    assert listen_of(core.apply_save(saved.cfg, {"discord": {"listen": {"chime": {"advisor_url": remote}}}}))["chime"][
        "advisor_url"] == remote
    assert refusal(saved.cfg, {"discord": {"listen": {"chime": {"advisor_remote": False}}}})[0] == \
        "discord.listen.chime.advisor_url"
    local = core.apply_save(saved.cfg, {"discord": {"listen": {"chime": {"advisor_url": "http://[::1]:8610/v1",
                                                                          "advisor_remote": False}}}})
    assert listen_of(local)["chime"]["advisor_remote"] is False
    for url in ("http://localhost:8610/v1", "https://127.0.0.1/v1", "http://[::1]/v1", ""):
        assert core.apply_save(configured(), {"discord": {"listen": {"post_check": {"advisor_url": url}}}}).unread == []
    # a file written by hand is loaded as it is; a save of another key is not refused for it
    hand = configured(listen=core.stored_listen({"chime": {"advisor": "decide", "advisor_url": remote}}))
    assert core.apply_save(hand, {"discord": {"listen": {"chime": {"eagerness": 0.4}}}}).unread == []
    assert core.on_this_pc("http://LOCALHOST:1/") and not core.on_this_pc("http://127.0.0.2/")


# ───────────────────────────── one channel, one server ─────────────────────────────
def test_one_channel_is_written_or_removed_by_its_id_and_the_others_stay():
    cfg = configured(listen=core.stored_listen({"places": {"60": {"hear": "humans", "muted": [7]}, "51": {}},
                                                "servers": {"700": {"only_places": True}}}))
    saved = core.apply_save(cfg, {"discord": {"listen": {"place": {"61": {"hear": "humans", "remember": True,
                                                                          "unchecked": True, "budget": {"per_hour": 5},
                                                                          "muted": ["333333333333333333"]}}}}})
    places = listen_of(saved)["places"]
    assert set(places) == {"60", "51", "61"} and places["60"] == {"hear": "humans", "muted": [7]}
    assert places["61"] == {"hear": "humans", "remember": True, "unchecked": True, "budget": {"per_hour": 5},
                            "muted": [333333333333333333]}
    out = core.apply_update(saved.cfg, {"discord": {"listen": {"place": {"60": None, "52": None},
                                                               "server": {"700": None, "701": {"only_places": True}}}}})
    assert set(out["discord"]["listen"]["places"]) == {"51", "61"}
    assert out["discord"]["listen"]["servers"] == {"701": {"only_places": True}}
    clamped = core.apply_save(cfg, {"discord": {"listen": {"place": {"62": {"hear": "humans", "max_chars": 5,
                                                                            "trip": {"sends": 99999, "held": 2}}}}}})
    assert clamped.changed == {"discord.listen.place.62.max_chars": 50, "discord.listen.place.62.trip.sends": 1000}


def test_a_written_channel_replaces_its_entry_and_a_key_that_cannot_be_read_keeps_its_saved_value():
    cfg = configured(listen=core.stored_listen({"places": {"60": {
        "hear": "humans", "max_chars": 300, "trip": {"held": 4, "sends": 9}, "per_person": {"turns": 5, "window_s": 90},
        "answer_bots": True}}}))
    saved = core.apply_save(cfg, {"discord": {"listen": {"place": {"60": {
        "hear": "humans", "max_chars": "lots", "trip": {"held": "many"}, "per_person": {"turns": "x", "window_s": 30},
        "colour": "red"}}}}})
    # answer_bots was left out, so it is gone; a block with nothing readable keeps the saved block
    assert listen_of(saved)["places"]["60"] == {"hear": "humans", "max_chars": 300, "trip": {"held": 4, "sends": 9},
                                                "per_person": {"window_s": 30.0, "turns": 5}}
    assert saved.unread == ["discord.listen.place.60.max_chars", "discord.listen.place.60.trip.held",
                            "discord.listen.place.60.per_person.turns", "discord.listen.place.60.colour"]
    # what only a public place has is dropped from one that is not public
    closed = core.apply_save(cfg, {"discord": {"listen": {"place": {"60": {"remember": True, "budget": {"per_hour": 3}}}}}})
    assert listen_of(closed)["places"]["60"] == {}
    assert closed.unread == ["discord.listen.place.60.remember", "discord.listen.place.60.budget"]


def test_an_id_is_kept_as_the_number_it_is_so_that_it_matches_the_one_discord_gives(tmp_path):
    """A leading zero or full-width digits (a Chinese or Japanese keyboard) would otherwise be stored as typed and never
    equal a speaker's or a channel's id; the allow list has always been read this way (parse_ids)."""
    path = tmp_path / "messengers.json"
    path.write_text(json.dumps({"discord": {"owner": "00111", "allowed_users": [111]}}), "utf-8")
    assert core.load_config(path)["discord"]["owner"] == "111"
    saved = core.apply_save(configured(), {"discord": {"owner": "１２３"}})
    assert saved.cfg["discord"]["owner"] == "123" and saved.cfg["discord"]["allowed_users"] == [111, 123]
    saved = core.apply_save(configured(), {"discord": {"owner": "0111"}})
    assert saved.cfg["discord"]["owner"] == "111" and saved.cfg["discord"]["allowed_users"] == [111]
    assert core.owner_id(saved.cfg) == "111" and core.owner_state(saved.cfg) == "set"
    places = listen_of(core.apply_save(configured(), {"discord": {"listen": {"place": {"0333": {}, "４４４": {}}}}}))["places"]
    assert set(places) == {"333", "444"}
    assert core.apply_save(configured(), {"discord": {"reopen": ["0060", "６０"]}}).reopen == ("60",)
    # a file written by hand reads the same way, and nothing is named unread for it
    assert core.stored_places({"0333": {"hear": "humans"}}) == {"333": {"hear": "humans"}}
    assert core.unread_places({"places": {"0333": {"hear": "humans"}, "333": {}}}) == ["places.333"]     # the second


def test_a_junk_entry_of_muted_is_named_by_its_position_and_a_key_of_a_block_by_the_block_and_the_key():
    saved = core.apply_save(configured(), {"discord": {"listen": {"place": {"5": {
        "hear": "humans", "muted": ["sam", 7, 1.5e17], "trip": {"x": 1}, "chime": {}}}}}})
    assert saved.unread == ["discord.listen.place.5.muted.1", "discord.listen.place.5.muted.3",
                            "discord.listen.place.5.trip.x"]
    assert listen_of(saved)["places"]["5"] == {"hear": "humans", "muted": [7]}
    assert core.unread_places({"places": {"5": {"muted": ["Sam Example"]}}}) == ["places.5.muted.1"]


def test_an_id_that_is_not_digits_and_too_many_entries_refuse_the_save():
    assert refusal(configured(), {"discord": {"listen": {"place": {"general": {}}}}}) == (
        "discord.listen.place.general", "A channel id is digits only.")
    assert refusal(configured(), {"discord": {"listen": {"server": {"-3": None}}}}) == (
        "discord.listen.server.-3", "A server id is digits only.")
    full = configured(listen=core.stored_listen({"places": {str(n): {} for n in range(1, 201)}}))
    assert refusal(full, {"discord": {"listen": {"place": {"999": {}}}}}) == (
        "discord.listen.place", "She keeps rules for at most 200 channels.")
    assert core.apply_save(full, {"discord": {"listen": {"place": {"5": {"hear": "allowlist"}}}}}).unread == []
    assert refusal(configured(), {"discord": {"listen": {"server": {str(n): {} for n in range(1, 52)}}}}) == (
        "discord.listen.server", "She keeps rules for at most 50 servers.")


def test_the_whole_maps_of_a_script_still_replace_and_null_is_not_read():
    cfg = configured(listen=core.stored_listen({"places": {"60": {"hear": "humans"}}, "servers": {"700": {}}}))
    saved = core.apply_save(cfg, {"discord": {"listen": {"places": None, "servers": None}}})
    assert set(listen_of(saved)["places"]) == {"60"} and set(listen_of(saved)["servers"]) == {"700"}
    assert saved.unread == ["discord.listen.places", "discord.listen.servers"]
    out = core.apply_update(cfg, {"discord": {"listen": {"places": {"51": {}}, "servers": {}}}})
    assert out["discord"]["listen"]["places"] == {"51": {}} and "servers" not in out["discord"]["listen"]


# ───────────────────────────── verbs ─────────────────────────────
def test_reopen_and_reconnect_are_acts_and_never_stored():
    saved = core.apply_save(configured(), {"discord": {"reopen": ["60", 61, "60"], "reconnect": True}})
    assert (saved.reopen, saved.reconnect) == (("60", "61"), True)
    assert "reopen" not in saved.cfg["discord"] and "reconnect" not in saved.cfg["discord"]
    for junk in ("60", ["general"], [True], [None]):
        assert refusal(configured(), {"discord": {"reopen": junk}}) == ("discord.reopen", "A channel id is digits only.")
    assert core.apply_save(configured(), {"discord": {"reconnect": "yes"}}).unread == ["discord.reconnect"]


def test_a_refused_save_changes_nothing_of_what_came_before_it_in_the_same_save():
    cfg = configured()
    before = json.dumps(cfg, sort_keys=True)
    refusal(cfg, {"sfx_emoji": True, "discord": {"allowed_users": [5], "listen": {"enabled": True,
                                                                                    "chime": {"advisor": "gpt"}}}})
    assert json.dumps(cfg, sort_keys=True) == before


# ───────────────────────────── what the page is shown ─────────────────────────────
def test_the_view_shows_the_owner_the_ids_as_strings_and_never_a_secret():
    cfg = configured(allowed_users=[111, 900], listen=core.stored_listen({
        "never_say": ["Springfield"], "places": {"60": {"hear": "humans", "muted": [333333333333333333]}}}))
    cfg["sfx_emoji"] = True
    view = core.public_view(cfg, bots=[900])
    assert (view["discord"]["owner"], view["discord"]["owner_effective"]) == ("", "111")
    assert view["discord"]["listen"]["places"]["60"]["muted"] == ["333333333333333333"]
    assert view["discord"]["listen"]["never_say"] == 1 and view["sfx_emoji"] is True
    assert view["limits"] == core.limits() and "owner" not in view["telegram"]
    text = json.dumps(view)
    assert TOKEN not in text and "Springfield" not in text
    assert cfg["discord"]["listen"]["places"]["60"]["muted"] == [333333333333333333]     # the config is not changed
    assert core.public_view(configured(owner="222"))["discord"]["owner"] == "222"


def test_the_limits_are_the_tables_the_reading_uses():
    limits = core.limits()
    assert json.loads(json.dumps(limits)) == limits
    for key, (low, high, _) in core.LISTEN_NUMBERS.items():
        assert limits["listen"][key][:2] == [low, high]
        assert limits["listen"][key][2] == getattr(core.ListenSettings(), key)
    assert limits["chime"]["asks_per_hour"] == [0, 600, 20] and limits["chime"]["advisor_timeout_s"] == [
        0.1, 30, {"never": 2.0, "brain": 8.0, "decide": 2.0}]
    assert set(limits["post_check"]["advisor_timeout_s"][2]) == set(limits["post_check"]["advisors"]) == set(core.ADVISORS)
    assert limits["public"]["budget"] == {"per_hour": [1, 1200, 40], "per_day": [1, 10000, 200]}
    assert limits["place"]["budget"] == {"per_hour": [1, 600, 20], "per_day": [1, 5000, 100]}
    assert limits["place"]["trip"]["sends"] == [5, 1000, 40] and limits["place"]["bot_turns"] == [1, 100, 3]
    assert limits["never_say"] == {"entries": 100, "min_chars": 3, "min_chars_cjk": 2}
    assert (limits["places"], limits["servers"]) == (200, 50)
    assert limits["post_check"]["default_advisor"] == core.PostCheckSettings().advisor
    # each range is the one a save clamps to
    for key, (low, high, kind) in {**core.CHIME_NUMBERS, **core.LISTEN_NUMBERS}.items():
        assert core._bounded(10 ** 9, None, low, high, kind) == high and core._bounded(-(10 ** 9), None, low, high, kind) == low


def test_the_limits_carry_what_each_switch_of_a_channel_is_while_its_entry_does_not_give_it():
    """The channel editor writes a switch only while it differs from this (setup_ui 6.5), so the page must not keep a
    copy of its own: the values come from place_for."""
    flags = core.limits()["place"]["flags"]
    assert flags == {"allowlist": {"name_wake": True, "reply_to": False},
                     "humans": {"name_wake": False, "reply_to": True, "chime.enabled": False, "post_check.enabled": True,
                                "trip.enabled": True, "answer_bots": False, "remember": False, "unchecked": False}}
    # each is a key a channel's entry keeps, and the other value written there is what place_for then holds
    home = {"chime": {"enabled": True}, "post_check": {"advisor": "brain"}}
    for hear, switches in flags.items():
        for key, value in switches.items():
            entry = {"hear": hear}
            block, _, name = key.rpartition(".")
            (entry.setdefault(block, {}) if block else entry)[name] = not value
            assert core.stored_places({"2": entry})["2"] == entry, key
            place = core.place_for(core.listen_settings({**home, "places": {"2": entry}}), 2)
            held = {"chime.enabled": place.listen.chime.enabled, "post_check.enabled": place.post_caution is not None,
                    "trip.enabled": place.trip is not None}.get(key, getattr(place, name, None))
            assert held is (not value), key


def test_a_public_place_carries_its_new_keys_and_other_places_none():
    listen = core.listen_settings({"places": {"60": {"hear": "humans", "remember": True, "budget": {"per_day": 7},
                                                     "context_max_age_s": 120, "chime": {"enabled": True, "asks_per_hour": 3}},
                                              "61": {"hear": "humans"}, "51": {"remember": True}}})
    lobby, plain, mine = (core.place_for(listen, channel) for channel in (60, 61, 51))
    assert (lobby.remember, lobby.unchecked, lobby.budget) == (True, False, core.BudgetSettings(20, 7))
    assert (lobby.listen.context_max_age_s, lobby.listen.chime.asks_per_hour) == (120.0, 3)
    assert (plain.remember, plain.budget) == (False, core.BudgetSettings(20, 100))
    assert (mine.remember, mine.budget) == (False, None)


# ───────────────────────────── the shipped files ─────────────────────────────
def test_the_example_config_loads_without_a_word_and_names_every_setting():
    path = ROOT / "config" / "messengers.example.json"
    example = json.loads(path.read_text("utf-8"))
    cfg = core.load_config(path)
    assert core.unread_listen(example["discord"]["listen"]) == []
    listen = example["discord"]["listen"]
    stored = core.stored_listen(listen)
    for key in core.LISTEN_KEYS:
        assert key in listen, key
    assert set(listen["chime"]) == set(core.CHIME_KINDS) - {"advisor_timeout_s"}
    assert set(listen["post_check"]) == set(core.POST_CHECK_KINDS) - {"advisor_timeout_s"}
    assert {k: v for k, v in stored.items() if k != "post_check"} == {
        k: v for k, v in core.stored_listen(None).items() if k != "post_check"}
    # it shows the default post check, her own model, which is left out of the file as every default is
    assert core.listen_settings(listen).post_check == core.PostCheckSettings() and "post_check" not in stored
    assert core.PostCheckSettings().advisor == "brain"
    assert set(example) == {"_readme", "discord", "telegram", "sfx_emoji", "state"}
    assert set(example["discord"]) == {"enabled", "token", "owner", "allowed_users", "listen"}
    assert cfg["discord"]["enabled"] is False and "owner" not in cfg["discord"]
    for word in ("discord.owner", "advisor_remote", "public_enabled", "never_say", "sfx_emoji", "list only yourself"):
        assert word in example["_readme"], word


def test_the_setup_pages_browser_test_has_the_limits_the_service_serves():
    """tests/browser/setup-page.test.cjs loads its limits from tests/browser/fixtures/limits.json. A hand copy in the
    test drifted once (post_check.default_advisor "never" while core served "brain"), so the copy is checked here."""
    fixture = json.loads((ROOT / "tests" / "browser" / "fixtures" / "limits.json").read_text("utf-8"))
    assert fixture == json.loads(json.dumps(core.limits()))


def test_build_f_json_has_the_new_keys_in_its_static_block():
    """config/build_f.json is tracked and pages rewrite some of its keys; a new key next to one of them makes the
    update's stash pop conflict for everyone who changed it (the series plan, decisions.md section 6). The same
    holds between the two new keys: the Setup page writes repeat_filter ("Skip what she just said", the brain's
    conversation route) and advise_per_hour is changed by hand, so neither may be the other's neighbour either."""
    path = ROOT / "config" / "build_f.json"
    doc = json.loads(path.read_text("utf-8"))
    assert doc["repeat_filter"] is True and doc["advise_per_hour"] == 600
    written_by_pages = ("user_name", "persona_name", "timezone", "city", "onboarded", "silence_remarks",
                        "tts_first_audio_timeout_ms", "tts_sentence_timeout_ms", "repeat_filter")
    assert "'repeat_filter'" in (ROOT / "brain" / "f_controls.py").read_text("utf-8")    # the page writes it
    edited = written_by_pages + ("advise_per_hour",)
    lines = [line.strip() for line in path.read_text("utf-8").splitlines()]
    for key in ("repeat_filter", "advise_per_hour"):
        at = next(i for i, line in enumerate(lines) if line.startswith(f'"{key}"'))
        for neighbour in (lines[at - 1], lines[at + 1]):
            assert not any(neighbour.startswith(f'"{name}"') for name in edited), (key, neighbour)
