from __future__ import annotations

from pathlib import Path

import pytest

from policy import PolicyError
from tools import MAX_OUTPUT, TIERS, Jobs, Tools, cut, dispatch, preflight


def make_tools(projects: Path, data_dir: Path, tmp_path: Path, shell: bool = True) -> Tools:
    from policy import Policy
    policy = Policy(mode="autonomous", home=tmp_path, projects_root=projects,
                    autonomous_roots=[tmp_path], shell_enabled=shell)
    return Tools(policy, Jobs(data_dir / "jobs"))


def test_list_projects_empty(projects, data_dir, tmp_path):
    t = make_tools(projects, data_dir, tmp_path)
    out = t.list_projects()
    assert out["projects"] == []
    assert Path(out["projects_root"]).is_dir()


def test_list_projects_shows_folders(projects, data_dir, tmp_path):
    (projects / "alpha").mkdir()
    (projects / ".hidden").mkdir()
    (projects / "file.txt").write_text("x")
    t = make_tools(projects, data_dir, tmp_path)
    assert t.list_projects()["projects"] == ["alpha"]


def test_write_read_roundtrip(projects, data_dir, tmp_path):
    t = make_tools(projects, data_dir, tmp_path)
    w = t.write_file("demo/a.txt", "مرحبا\nsecond")
    assert w["created"] is True and w["bytes"] > 0
    r = t.read_file("demo/a.txt")
    assert "مرحبا" in r["content"] and r["truncated"] is False


def test_write_outside_root_refused(projects, data_dir, tmp_path):
    import tempfile
    t = make_tools(projects, data_dir, tmp_path)
    outside = Path(tempfile.mkdtemp()) / "nope.txt"
    with pytest.raises(PolicyError):
        t.write_file(str(outside), "x")


def test_write_requires_string_content(projects, data_dir, tmp_path):
    t = make_tools(projects, data_dir, tmp_path)
    with pytest.raises(PolicyError):
        t.write_file("a.txt", 123)


def test_read_missing_file(projects, data_dir, tmp_path):
    t = make_tools(projects, data_dir, tmp_path)
    with pytest.raises(PolicyError):
        t.read_file("missing.txt")


def test_list_dir(projects, data_dir, tmp_path):
    (projects / "d").mkdir()
    (projects / "d" / "x.txt").write_text("x")
    t = make_tools(projects, data_dir, tmp_path)
    names = [e["name"] for e in t.list_dir("d")["entries"]]
    assert names == ["x.txt"]


def test_run_command_echo(projects, data_dir, tmp_path):
    t = make_tools(projects, data_dir, tmp_path)
    out = t.run_command(["python3", "-c", "print('ok')"])
    assert out["exit_code"] == 0 and "ok" in out["stdout"]


def test_run_command_unknown_program(projects, data_dir, tmp_path):
    t = make_tools(projects, data_dir, tmp_path)
    with pytest.raises(PolicyError):
        t.run_command(["no-such-program-xyz"])


def test_run_command_timeout(projects, data_dir, tmp_path):
    t = make_tools(projects, data_dir, tmp_path)
    out = t.run_command(["python3", "-c", "import time; time.sleep(5)"], timeout_s=1)
    assert out["timed_out"] is True and out["exit_code"] is None


def test_run_shell_echo(projects, data_dir, tmp_path):
    t = make_tools(projects, data_dir, tmp_path, shell=True)
    out = t.run_shell("echo hello")
    assert out["exit_code"] == 0 and "hello" in out["stdout"]


def test_run_shell_off(projects, data_dir, tmp_path):
    t = make_tools(projects, data_dir, tmp_path, shell=False)
    with pytest.raises(PolicyError):
        t.run_shell("echo hello")


def test_job_lifecycle(projects, data_dir, tmp_path):
    t = make_tools(projects, data_dir, tmp_path)
    job = t.start_job(["python3", "-c", "import time; time.sleep(3)"])
    assert job["job_id"] and job["pid"] > 0
    st = t.job_status(job["job_id"])
    assert st["running"] is True
    stopped = t.stop_job(job["job_id"])
    assert stopped["stopped"] is True
    assert t.job_status(job["job_id"])["running"] is False


def test_unknown_job(projects, data_dir, tmp_path):
    t = make_tools(projects, data_dir, tmp_path)
    with pytest.raises(PolicyError):
        t.job_status("nope")


def test_dispatch_and_preflight(projects, data_dir, tmp_path):
    t = make_tools(projects, data_dir, tmp_path)
    preflight(t, "list_projects", {})
    assert dispatch(t, "list_projects", {})["projects"] == []
    with pytest.raises(PolicyError):
        dispatch(t, "unknown_tool", {})
    with pytest.raises(PolicyError):
        preflight(t, "read_file", {"path": "/etc/passwd"})


def test_cut_truncates():
    text, truncated = cut("a" * (MAX_OUTPUT + 10))
    assert truncated is True and len(text) < MAX_OUTPUT + 100


def test_tiers_cover_every_tool(projects, data_dir, tmp_path):
    t = make_tools(projects, data_dir, tmp_path)
    for name in TIERS:
        assert hasattr(t, name), name
    assert TIERS["read_file"] == "T0"
    assert TIERS["run_shell"] == "T3"
    assert TIERS["desktop_click"] == "T3"


def test_kill_tree_unknown_pid_is_quiet():
    from tools import kill_tree
    kill_tree(99999999)  # must not raise
