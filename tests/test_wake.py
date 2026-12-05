from heyagent.speech.wake import is_end_phrase, match_wake

WAKE = {"claude": ["claude", "cloud"], "codex": ["codex", "codecs"], "gemini": ["gemini"]}


def test_basic_wake_with_request():
    m = match_wake("Hey Claude, what's on my calendar?", WAKE)
    assert m and m.agent == "claude"
    assert m.remainder == "what's on my calendar"


def test_wake_only():
    m = match_wake("Hey Codex.", WAKE)
    assert m and m.agent == "codex" and m.remainder == ""


def test_misheard_variants_and_fuzzy():
    assert match_wake("hey cloud open the repo", WAKE).agent == "claude"
    assert match_wake("Okay Gemeni summarize this", WAKE).agent == "gemini"  # fuzzy


def test_requires_greeting():
    assert match_wake("I was talking to Claude yesterday", WAKE) is None
    assert match_wake("Claude do this", WAKE) is None
    assert match_wake("Claude do this", WAKE, require_greeting=False).agent == "claude"


def test_wake_must_be_near_start():
    assert match_wake("so anyway then I said hey claude", WAKE) is None


def test_end_phrases():
    phrases = ["bye", "that's all", "stop listening"]
    assert is_end_phrase("Bye!", phrases)
    assert is_end_phrase("okay that's all", phrases)
    assert not is_end_phrase("say bye to the old config file and rewrite it", phrases)
