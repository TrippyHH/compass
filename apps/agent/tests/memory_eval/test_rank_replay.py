import pytest

from .rank_replay import coverage, experiment, metrics, replay


def test_full_labels_only():
    assert coverage(["entity: Ａ１", "tag:a1", "region: 北 区", "topic:"], "a1 北  区") == 1
    assert coverage(["entity:a1"], "A10") == 0
    assert coverage(["东南", "西区"], "东区") == coverage([], "东区") == 0
    assert coverage(["scene:月报", "tag:订单"], "重看月报") == 0.5


def test_ranked_metrics():
    values = metrics(["a", "b"], ["z", "a", "b"], 5)
    assert values["all"] == values["recall"] == 1
    assert values["precision"] == 0.4 and values["rr"] == 0.5
    assert 0 < values["ndcg"] < 1
    assert not metrics(["a", "b"], ["a"], 3)["all"]
    with pytest.raises(ValueError):
        metrics([], [], 5)


def test_replay_respects_eligibility_and_freezes_weight():
    candidates = [{"id": str(i), "score": 1, "coverage": 0} for i in range(5)]
    candidates.append({"id": "t", "score": 0.9, "coverage": 1})
    heldout = candidates[:-1] + [dict(candidates[-1], id="h", score=0.6)]
    assert replay(candidates, 0) == ["0", "1", "2", "3", "4", "t"]
    assert replay(candidates, 0.25) == ["t", "0", "1", "2", "3", "4"]
    tune = {"candidates": candidates, "required": ["t"]}
    test = {"candidates": heldout, "required": ["h"], "heldout": True}
    result = experiment([tune, test])
    assert result["after"]["weight"] == 0.25 and not result["eligible"]
    with pytest.raises(ValueError):
        experiment([tune, dict(tune, heldout=True)])
    with pytest.raises(ValueError):
        replay(candidates * 2, 1)
