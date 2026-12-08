"""Regression tests for the swarm_client.py --key argparse collision (Wave 3C).

Top-level ``--key`` is the SSH private-key path; ``context-*`` subcommands
also take ``--key`` (the blackboard key). They must land in different dests
(``ssh_key`` vs ``context_key``) so a context key can never be passed to
ssh as ``-i <context-key>`` under password auth.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "skills" / "swarm-teamwork" / "scripts" / "swarm_client.py"
)


def _load():
    spec = importlib.util.spec_from_file_location("swarm_client_cli", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


swarm_client = _load()


@pytest.mark.parametrize(
    "argv,expected_context_key",
    [
        (["context-set", "--key", "wave0.foo", "--value", "bar"], "wave0.foo"),
        (["context-get", "--key", "wave0.foo"], "wave0.foo"),
        (["context-delete", "--key", "wave0.foo"], "wave0.foo"),
    ],
)
def test_context_key_does_not_clobber_ssh_key_password_auth(argv, expected_context_key):
    args = swarm_client.build_parser().parse_args(argv)
    assert args.context_key == expected_context_key
    assert args.ssh_key is None  # password auth: no identity file


@pytest.mark.parametrize(
    "argv",
    [
        ["context-set", "--key", "k", "--value", "v"],
        ["context-get", "--key", "k"],
        ["context-delete", "--key", "k"],
    ],
)
def test_explicit_ssh_key_and_context_key_coexist(argv):
    args = swarm_client.build_parser().parse_args(
        ["--key", "/path/to/id_ed25519", *argv]
    )
    assert args.ssh_key == "/path/to/id_ed25519"
    assert args.context_key == "k"


class _FakeClient:
    """Records constructor kwargs and invoke() calls; never touches network."""

    instances: list["_FakeClient"] = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.calls = []
        _FakeClient.instances.append(self)

    def invoke(self, argv, method, path, body=None):
        self.calls.append((argv, method, path, body))
        return {"ok": True}


@pytest.fixture
def fake_client(monkeypatch):
    _FakeClient.instances.clear()
    monkeypatch.setattr(swarm_client, "SwarmClient", _FakeClient)
    return _FakeClient


@pytest.mark.parametrize(
    "argv,method,path",
    [
        (["context-set", "--key", "wave0.foo", "--value", "bar"], "PUT", "/api/context/wave0.foo"),
        (["context-get", "--key", "wave0.foo"], "GET", "/api/context/wave0.foo"),
        (["context-delete", "--key", "wave0.foo"], "DELETE", "/api/context/wave0.foo"),
    ],
)
def test_main_context_commands_password_auth(fake_client, argv, method, path, capsys):
    assert swarm_client.main(argv) == 0
    client = fake_client.instances[-1]
    # The bug: ssh_key used to become "wave0.foo" here.
    assert client.kwargs["ssh_key"] is None
    call_argv, call_method, call_path, _body = client.calls[-1]
    assert call_method == method
    assert call_path == path
    assert call_argv[call_argv.index("--key") + 1] == "wave0.foo"


def test_main_context_set_with_explicit_ssh_key(fake_client, capsys):
    argv = [
        "--key", "/path/to/id_ed25519",
        "context-set", "--key", "wave0.foo", "--value", "bar", "--sender", "muse-1",
    ]
    assert swarm_client.main(argv) == 0
    client = fake_client.instances[-1]
    assert client.kwargs["ssh_key"] == "/path/to/id_ed25519"
    _argv, method, path, body = client.calls[-1]
    assert (method, path) == ("PUT", "/api/context/wave0.foo")
    assert body == {"value": "bar", "updated_by": "muse-1"}


def test_context_key_is_url_quoted(fake_client, capsys):
    assert swarm_client.main(["context-get", "--key", "a/b c"]) == 0
    _argv, _method, path, _body = fake_client.instances[-1].calls[-1]
    # urllib.parse.quote default safe='/' is preserved behaviour.
    assert path == "/api/context/a/b%20c"
