import pytest

from labs.failover import ZONES, distribute, replay


@pytest.mark.parametrize("lost", ZONES)
def test_correctly_sized_under_balanced_load(lost: str) -> None:
    baseline, loss, skew, retries = replay(8, lost)
    assert baseline.surviving == 24 and baseline.hottest_pod_rps == 50
    assert loss.offline == lost and loss.surviving == 16
    assert loss.hottest_pod_rps == 75
    assert loss.result == "within_budget"
    assert skew.hottest_pod_rps == 90 and skew.above_reserve_rps == 80
    assert retries.hottest_pod_rps == 83 and retries.above_reserve_rps == 40
    assert skew.result == retries.result == "reserve_breached"
    assert not skew.above_tested_rps and not retries.above_tested_rps


def test_inadequate_placement_and_integer_routing() -> None:
    baseline, loss, *_ = replay(5, "A")
    assert baseline.result == "within_budget"
    assert loss.result == "overload"
    assert loss.above_tested_rps == 200 and loss.above_reserve_rps == 400
    assert distribute(10, 3) == [4, 3, 3]
    with pytest.raises(ValueError):
        list(replay(5, "D"))
