from __future__ import annotations

from pathlib import Path

import pytest

from policy import Policy, PolicyError


def make(tmp_path: Path, *, mode: str = "autonomous", shell: bool = False,
         allow_secret: bool = False, extra_deny: list[str] | None = None) -> Policy:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    projects = home / "ArenaProjects"
    projects.mkdir(exist_ok=True)
    return Policy(mode=mode, home=home, projects_root=projects,
                  autonomous_roots=[home], shell_enabled=shell,
                  allow_secret_names=allow_secret, extra_deny=extra_deny or [])


def test_relative_path_resolves_inside_projects(tmp_path):
    p = make(tmp_path)
    out = p.check_path("demo/file.txt")
    assert out == (tmp_path / "home" / "ArenaProjects" / "demo" / "file.txt").resolve()


def test_absolute_path_inside_home_allowed(tmp_path):
    p = make(tmp_path)
    target = tmp_path / "home" / "notes.txt"
    assert p.check_path(str(target)) == target.resolve()


def test_path_outside_home_refused(tmp_path):
    p = make(tmp_path)
    with pytest.raises(PolicyError):
        p.check_path(str(tmp_path / "elsewhere.txt"))


def test_supervised_mode_limits_to_projects(tmp_path):
    p = make(tmp_path, mode="supervised")
    with pytest.raises(PolicyError):
        p.check_path(str(tmp_path / "home" / "outside.txt"))


@pytest.mark.parametrize("rel", [".ssh/id_rsa", ".aws/credentials", "AppData/Roaming/Bitwarden/x",
                                 "Library/Keychains/x", "AppData/Local/Google/Chrome/User Data/Default"])
def test_hard_deny_locations(tmp_path, rel):
    p = make(tmp_path)
    with pytest.raises(PolicyError):
        p.check_path(str(tmp_path / "home" / rel))


@pytest.mark.parametrize("name", [".env", ".env.local", "server.pem", "id_rsa", "vault.kdbx", ".netrc"])
def test_secret_names_blocked(tmp_path, name):
    p = make(tmp_path)
    with pytest.raises(PolicyError):
        p.check_path(str(tmp_path / "home" / "ArenaProjects" / name))


def test_secret_names_allowed_when_opted_in(tmp_path):
    p = make(tmp_path, allow_secret=True)
    assert p.check_path(str(tmp_path / "home" / "ArenaProjects" / ".env"))


def test_write_to_system_folders_refused(tmp_path):
    p = make(tmp_path)
    with pytest.raises(PolicyError):
        p.check_path("/etc/hosts", write=True)


def test_extra_deny(tmp_path):
    p = make(tmp_path, extra_deny=["private"])
    with pytest.raises(PolicyError):
        p.check_path(str(tmp_path / "home" / "private" / "x.txt"))


def test_empty_and_null_paths_refused(tmp_path):
    p = make(tmp_path)
    for bad in ["", "   ", "bad\x00path"]:
        with pytest.raises(PolicyError):
            p.check_path(bad)


def test_bad_mode_rejected(tmp_path):
    with pytest.raises(ValueError):
        make(tmp_path, mode="root")


def test_command_allowlist_in_supervised(tmp_path):
    p = make(tmp_path, mode="supervised")
    full, work = p.check_command(["python", "-c", "print(1)"], None)
    assert Path(full[0]).name.lower().startswith("python")
    assert work == p.projects_root.resolve()
    with pytest.raises(PolicyError):
        p.check_command(["cmd.exe", "/c", "dir"], None)


def test_autonomous_shell_allows_any_program(tmp_path):
    p = make(tmp_path, shell=True)
    full, _ = p.check_command(["python3", "-c", "print(1)"], None)
    assert full[0].endswith("python3")


def test_unknown_program_refused(tmp_path):
    p = make(tmp_path, shell=True)
    with pytest.raises(PolicyError):
        p.check_command(["definitely-not-a-program-xyz"], None)


def test_command_cwd_must_exist(tmp_path):
    p = make(tmp_path)
    with pytest.raises(PolicyError):
        p.check_command(["python"], str(tmp_path / "missing"))


@pytest.mark.parametrize("bad", ["argv must be a list", None, ["ok", 5]])
def test_bad_argv_refused(tmp_path, bad):
    p = make(tmp_path)
    with pytest.raises(PolicyError):
        p.check_command(bad, None)


def test_shell_requires_autonomous_and_enabled(tmp_path):
    p = make(tmp_path, mode="supervised", shell=True)
    with pytest.raises(PolicyError):
        p.check_shell("echo hi")
    p2 = make(tmp_path, mode="autonomous", shell=False)
    with pytest.raises(PolicyError):
        p2.check_shell("echo hi")


@pytest.mark.parametrize("cmd", ["format c:", "shutdown /s", "Remove-Item C:\\x -Recurse",
                                 "bcdedit /set", "cipher /w"])
def test_shell_deny_patterns(tmp_path, cmd):
    p = make(tmp_path, shell=True)
    with pytest.raises(PolicyError):
        p.check_shell(cmd)


def test_shell_allows_normal_command(tmp_path):
    p = make(tmp_path, shell=True)
    p.check_shell("echo hello")
