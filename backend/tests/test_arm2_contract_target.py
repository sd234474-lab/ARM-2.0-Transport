"""The one-off import launcher fails closed outside its verified Compose target."""

from pathlib import Path
from runpy import run_path
from types import SimpleNamespace

import pytest

MODULE = Path(__file__).parents[2] / "ops" / "arm2_contract_foundation.py"


def test_requires_exact_project_and_both_build_labels(monkeypatch):
    namespace = run_path(str(MODULE))
    check = namespace["containers"]
    ctx = check.__globals__
    monkeypatch.setattr(ctx["socket"], "gethostname", lambda: namespace["HOSTNAME"])
    sha = "a" * 40
    service = {"1" * 64: "db", "2" * 64: "api", "3" * 64: "web"}
    revision = {"api": sha, "web": sha}

    def command(args):
        if "ps" in args:
            return next(container for container, name in service.items() if name == args[-1])
        if "image" in args:
            assert args[-2] == '{{index .Config.Labels "org.opencontainers.image.revision"}}'
            return revision[args[-1]]
        assert args[-2] == " | ".join([
            '{{index .Config.Labels "com.docker.compose.' + label + '"}}'
            for label in ("project", "service", "project.working_dir", "project.config_files")
        ] + ["{{.Image}}"])
        return " | ".join((namespace["PROJECT"], service[args[-1]], namespace["ROOT"],
                           namespace["COMPOSE"], service[args[-1]]))

    monkeypatch.setitem(ctx, "output", command)
    assert check(sha)[-1] == namespace["COMPOSE"]
    revision["web"] = "b" * 40
    with pytest.raises(RuntimeError, match="web"):
        check(sha)


def test_checks_private_paths_and_passes_guard_arguments(monkeypatch):
    namespace = run_path(str(MODULE))
    launch = namespace["main"]
    ctx = launch.__globals__
    calls = []
    sha = "0" * 40
    monkeypatch.setitem(ctx, "containers", lambda _: ["docker", "compose", "-p", ctx["PROJECT"]])

    def execute(args, **_):
        calls.append(args)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(ctx["subprocess"], "run", execute)
    with pytest.raises(SystemExit) as outside:
        launch(["--sha", sha, "--manifest", "/var/tmp/foreign.json", "--apply", "--principal", "1"])
    assert outside.value.code == 2 and not calls
    assert launch(["--sha", sha, "--manifest", "/data/private/manifest.json", "--apply", "--principal", "1"]) == 0
    assert calls[0][-9:] == ["--project", ctx["PROJECT"], "--image-sha", sha, "--expected-sha", sha,
                           "--apply", "--principal", "1"]
