from dataexec.stats import cluster_ci, paired_diff, wilson


def test_wilson_bounds():
    lo, hi = wilson(5, 10)
    assert 0.2 < lo < 0.5 < hi < 0.8


def test_cluster_ci_and_paired():
    a = {f"q{i}": [1, 1, 1] for i in range(20)}
    b = {f"q{i}": [0, 0, 1] if i % 2 else [1, 1, 1] for i in range(20)}
    m, lo, hi = cluster_ci(a)
    assert m == 1.0 and lo == 1.0
    d = paired_diff(a, b)
    assert d["n"] == 20 and d["diff"] > 0 and d["lo"] > 0
