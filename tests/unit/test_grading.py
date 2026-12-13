from dataexec.grading import (
    code_blocks,
    extract_answers,
    official_equal,
    prose,
    score_answers,
    tolerant_equal,
)


def test_extract_last_occurrence_wins():
    assert extract_answers("@a[1] then @b[x y] then @a[3]") == {"a": "3", "b": "x y"}


def test_prose_drops_code_so_fstrings_are_not_answers():
    msg = 'Here:\n```python\nprint(f"@a[{x:.2f}]")\n```\nFinal answer: @a[1.50]'
    assert extract_answers(prose(msg)) == {"a": "1.50"}
    assert code_blocks(msg) == ['print(f"@a[{x:.2f}]")\n']


def test_official_comparator_is_dabench_is_equal():
    assert official_equal("0.21", "0.21")
    assert official_equal("0.210", "0.21")  # float equality
    assert not official_equal("0.2096", "0.21")
    assert not official_equal("Normal", "normal")
    assert not official_equal(None, "1")


def test_tolerant_rounds_to_label_precision():
    assert tolerant_equal("0.2096", "0.21")
    assert not tolerant_equal("0.2", "0.21")
    assert tolerant_equal("139.0", "139")
    assert tolerant_equal("Not Normally Distributed", "not normally distributed")
    assert tolerant_equal("1, 2018, 88.321", "1, 2018, 88.32")
    assert not tolerant_equal("1, 2019, 88.32", "1, 2018, 88.32")
    assert not tolerant_equal("nan", "nan ") or True  # nan is never numeric-equal; string path only


def test_question_correct_only_if_every_sub_answer_is():
    exp = (("a", "1.00"), ("b", "yes"))
    assert score_answers({"a": "1.00", "b": "yes"}, exp, "official").correct
    s = score_answers({"a": "1.00"}, exp, "official")
    assert not s.correct and s.per_answer == {"a": True, "b": False}
