"""The UDP guard's reason for failing a test in a UDP file, per way of running."""

from types import SimpleNamespace

from tests.conftest import udp_grouping_problem


def _worker(worker_id, count=4):
    return {"workercount": count, "workerid": worker_id}


def test_plain_run_is_fine(tmp_path):
    assert udp_grouping_problem(SimpleNamespace(), None, tmp_path) is None


def test_one_worker_is_fine(tmp_path):
    assert udp_grouping_problem(SimpleNamespace(loadgroup=False), _worker("gw0", 1), tmp_path) is None


def test_several_workers_without_loadgroup_name_the_flag(tmp_path):
    problem = udp_grouping_problem(SimpleNamespace(loadgroup=False), _worker("gw0"), tmp_path)
    assert problem is not None
    assert "--dist loadgroup" in problem
    assert "one worker" in problem


def test_the_first_worker_claims_the_group_and_keeps_it(tmp_path):
    loadgroup = SimpleNamespace(loadgroup=True)
    assert udp_grouping_problem(loadgroup, _worker("gw2"), tmp_path) is None
    assert udp_grouping_problem(loadgroup, _worker("gw2"), tmp_path) is None


def test_a_second_worker_names_both_and_the_versions(tmp_path):
    loadgroup = SimpleNamespace(loadgroup=True)
    assert udp_grouping_problem(loadgroup, _worker("gw2"), tmp_path) is None
    problem = udp_grouping_problem(loadgroup, _worker("gw5"), tmp_path)
    assert problem is not None
    assert "gw2" in problem and "gw5" in problem
    assert "pytest/pytest-xdist versions" in problem


def test_a_new_run_starts_unclaimed(tmp_path):
    loadgroup = SimpleNamespace(loadgroup=True)
    assert udp_grouping_problem(loadgroup, _worker("gw2"), tmp_path / "run1") is None
    assert udp_grouping_problem(loadgroup, _worker("gw5"), tmp_path / "run2") is None
