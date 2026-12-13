from dataexec.evaluate import deterministic_votes, parse_verdict, stated_for_judge


def test_parse_verdict_json_and_fallback():
    assert parse_verdict('{"reasoning": "ok", "verdict": "correct"}') == (True, "ok")
    assert parse_verdict('blah {"verdict": "incorrect", "reasoning": "bug"} tail')[0] is False
    assert parse_verdict('reasoning... "verdict": "Correct"')[0] is True
    assert parse_verdict("no idea")[0] is None


def test_votes_separate_stated_from_executed(toy_task):
    v = deterministic_votes(toy_task, {"mean_fare": "30.10"}, "")
    assert v["read_string"]["correct"] and not v["exec_string"]["correct"]
    v = deterministic_votes(toy_task, {"mean_fare": "30.1"}, "@mean_fare[30.10]\n")
    assert v["read_string"]["correct"]  # float-equal under the official rule
    assert v["exec_string"]["correct"]
    v = deterministic_votes(toy_task, {"mean_fare": "30"}, "@mean_fare[30.1]\n")
    assert not v["read_tolerant"]["correct"] and v["exec_tolerant"]["correct"]


def test_stated_for_judge_prefers_final_line():
    assert stated_for_judge({"stated_line": "@a[1]", "stated": {"a": "2"}}) == "@a[1]"
    assert stated_for_judge({"stated_line": "", "stated": {"a": "2"}}) == "@a[2]"
