from georest.agentkit.suggest import did_you_mean, unknown


def test_close_match():
    assert did_you_mean("chta", ["chat", "login"]) == ["chat"]


def test_case_insensitive_keeps_original_spelling():
    assert did_you_mean("CHAT", ["chat", "login"]) == ["chat"]


def test_unknown_with_suggestion():
    assert unknown("command", "chta", ["chat"]) == 'unknown command "chta". Did you mean "chat"?'


def test_unknown_lists_choices_when_nothing_is_close():
    msg = unknown("command", "zzzz", ["chat", "login"])
    assert msg == 'unknown command "zzzz". Choices: chat, login.'


def test_several_suggestions():
    msg = unknown("skill", "fire", ["fire-weather", "firex", "flood"])
    assert msg.startswith('unknown skill "fire". Did you mean ')
    assert '"firex"' in msg
