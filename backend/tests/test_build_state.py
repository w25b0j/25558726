from unittest.mock import MagicMock
import pytest
from app import docker_runner

@pytest.mark.parametrize("status,code,logs,want", [
    ("running", 0, b"Collecting six", "building"),
    ("running", 0, b"[lofi] starting app", "running"),
    ("exited", 41, b"", "failed"), ("exited", 42, b"", "failed"), ("exited", 1, b"", "dead")])
def test_build_state(monkeypatch, status, code, logs, want):
    c = MagicMock(status=status, attrs={"State": {"ExitCode": code}}); c.logs.return_value = logs
    fake = MagicMock(); fake.containers.get.return_value = c
    monkeypatch.setattr(docker_runner, "client", fake)
    assert docker_runner.build_state("x" * 12) == want
