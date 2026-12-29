"""Offline tests for the pip retry in scripts/verify_publication.py (#75)."""

import importlib.util
import pathlib
import subprocess

import pytest

SCRIPT = pathlib.Path(__file__).parents[1] / "scripts" / "verify_publication.py"
SPEC = importlib.util.spec_from_file_location("verify_publication", SCRIPT)
verify_publication = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(verify_publication)


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


def fake_run(returncodes, calls):
    def run(command, cwd=None, check=False):
        calls.append(command)
        return subprocess.CompletedProcess(command, returncodes.pop(0))

    return run


def test_first_pip_failure_then_success_passes(capsys):
    clock = FakeClock()
    calls = []
    verify_publication.install_exact(
        "python", pathlib.Path("."), "0.6.0", deadline=180,
        run=fake_run([1, 0], calls), sleep=clock.sleep, monotonic=clock.monotonic,
    )
    assert len(calls) == 2
    assert "--no-cache-dir" in calls[0]
    assert "argon-agents==0.6.0" in calls[0]
    assert clock.sleeps == [5]
    assert "retrying" in capsys.readouterr().out


def test_pip_failure_until_deadline_still_exits_with_error():
    clock = FakeClock()
    calls = []
    with pytest.raises(SystemExit, match="could not install argon-agents==0.6.0"):
        verify_publication.install_exact(
            "python", pathlib.Path("."), "0.6.0", deadline=12,
            run=fake_run([1, 1, 1, 1], calls),
            sleep=clock.sleep, monotonic=clock.monotonic,
        )
    # Attempts at t=0, 5, 10 and 12; the last one is past no deadline extension.
    assert len(calls) == 4
    assert clock.sleeps == [5, 5, 2]


def test_immediate_success_does_not_sleep(capsys):
    clock = FakeClock()
    calls = []
    verify_publication.install_exact(
        "python", pathlib.Path("."), "0.6.0", deadline=0,
        run=fake_run([0], calls), sleep=clock.sleep, monotonic=clock.monotonic,
    )
    assert len(calls) == 1
    assert clock.sleeps == []
    assert capsys.readouterr().out == ""
