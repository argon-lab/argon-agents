"""Offline tests for scripts/verify_publication.py pip retry behavior."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import unittest
from unittest import mock

from scripts import verify_publication


class VerifyPublicationRetryTests(unittest.TestCase):
    def _fake_json_response(self, version: str = "0.6.0") -> io.BytesIO:
        payload = {
            "info": {"version": version},
            "urls": [{"packagetype": "bdist_wheel", "yanked": False}],
        }
        buf = io.BytesIO(json.dumps(payload).encode("utf-8"))
        buf.__enter__ = lambda s=buf: s  # type: ignore[assignment]
        buf.__exit__ = lambda *a: False  # type: ignore[assignment]
        return buf

    def test_retries_pip_install_until_simple_index_catches_up(self) -> None:
        calls = {"run": 0}

        def fake_run(cmd, cwd=None, check=False):
            calls["run"] += 1
            if calls["run"] == 1:
                raise subprocess.CalledProcessError(1, cmd)
            return subprocess.CompletedProcess(cmd, 0)

        with (
            mock.patch.object(verify_publication.urllib.request, "urlopen", return_value=self._fake_json_response()),
            mock.patch.object(verify_publication.venv.EnvBuilder, "create"),
            mock.patch.object(verify_publication.subprocess, "run", side_effect=fake_run),
            mock.patch.object(verify_publication.time, "sleep"),
            mock.patch.object(sys, "argv", ["verify_publication.py", "--version", "0.6.0", "--wait-seconds", "10"]),
        ):
            verify_publication.main()

        self.assertEqual(calls["run"], 3)

    def test_exits_when_pip_install_exceeds_deadline(self) -> None:
        def always_fail(cmd, cwd=None, check=False):
            raise subprocess.CalledProcessError(1, cmd)

        with (
            mock.patch.object(verify_publication.urllib.request, "urlopen", return_value=self._fake_json_response()),
            mock.patch.object(verify_publication.venv.EnvBuilder, "create"),
            mock.patch.object(verify_publication.subprocess, "run", side_effect=always_fail),
            mock.patch.object(sys, "argv", ["verify_publication.py", "--version", "0.6.0", "--wait-seconds", "0"]),
        ):
            with self.assertRaises(SystemExit):
                verify_publication.main()


if __name__ == "__main__":
    unittest.main()
