"""Unit tests that need no Argon stack."""

import datetime
import json

import pytest

from argon_agents import ArgonClient, ArgonError
from argon_agents.client import Sandbox


class _Response:
    def __init__(self, body: dict, status: int = 201):
        self.status_code = status
        self.content = json.dumps(body).encode()
        self.text = self.content.decode()
        self._body = body

    def json(self):
        return self._body


def _client(reply: dict):
    sent = []
    client = ArgonClient("http://argon.test")

    def request(method, url, json=None, timeout=None):
        sent.append((method, url, json))
        return _Response(reply)

    client._session.request = request
    return client, sent


REPLY = {
    "branch": "sb", "connection_string": "mongodb://u:p@h/argon_br_1?authSource=argon_br_1",
    "expires_at": "2026-11-21T00:00:00Z", "forked_from": "main",
    "indexes": 2, "index_notes": ["index at_1 on orders was built without its TTL expiry"],
}


def test_credential_is_sent_only_when_asked():
    client, sent = _client(REPLY)
    client.create_sandbox("p")
    client.create_sandbox("p", credential=True)
    assert "credential" not in sent[0][2]
    assert sent[1][2]["credential"] is True


def test_sandbox_carries_index_report():
    client, _ = _client(REPLY)
    sandbox = client.create_sandbox("p")
    assert sandbox.indexes == 2
    assert sandbox.index_notes == REPLY["index_notes"]
    assert sandbox.database_name == "argon_br_1"


def test_older_engines_report_no_indexes():
    client, _ = _client({k: v for k, v in REPLY.items() if not k.startswith("index")})
    sandbox = client.sandbox_from_pin("p", "pin")
    assert sandbox.indexes == 0
    assert sandbox.index_notes == []


def test_list_sandboxes_sends_get_and_unwraps_list():
    client, sent = _client({"sandboxes": [{"branch": {"name": "sb"}}]})
    assert client.list_sandboxes("p") == [{"branch": {"name": "sb"}}]
    assert sent == [("GET", "http://argon.test/api/v1/projects/p/sandboxes", {})]


def test_list_sandboxes_treats_null_as_empty():
    client, _ = _client({"sandboxes": None})
    assert client.list_sandboxes("p") == []


def test_extend_sandbox_sends_ttl_minutes():
    client, sent = _client({"expires_at": "2026-12-01T00:00:00Z"})
    assert client.extend_sandbox("p", "sb", 30) == {"expires_at": "2026-12-01T00:00:00Z"}
    assert sent == [
        ("POST", "http://argon.test/api/v1/projects/p/sandboxes/sb/extend", {"ttl_minutes": 30})
    ]


def test_keep_sandbox_posts_to_keep():
    client, sent = _client({"kept": True})
    assert client.keep_sandbox("p", "sb") == {"kept": True}
    assert sent == [("POST", "http://argon.test/api/v1/projects/p/sandboxes/sb/keep", {})]


def test_sandbox_extend_updates_expiry_and_keep_calls_client():
    client, sent = _client(REPLY)
    sandbox = client.create_sandbox("p")
    sent.clear()
    client._session.request = lambda method, url, json=None, timeout=None: (
        sent.append((method, url, json)) or _Response({"expires_at": "2027-01-01T00:00:00Z", "kept": True})
    )
    sandbox.extend(15)
    assert sandbox.expires_at == "2027-01-01T00:00:00Z"
    assert sandbox.keep() == {"expires_at": "2027-01-01T00:00:00Z", "kept": True}
    assert [(m, u.rsplit("/", 1)[1], j) for m, u, j in sent] == [
        ("POST", "extend", {"ttl_minutes": 15}),
        ("POST", "keep", {}),
    ]


def _paged_client(pages):
    client = ArgonClient("http://argon.test")
    urls = []

    def request(method, url, json=None, timeout=None):
        urls.append(url)
        return _Response(pages[len(urls) - 1], 200)

    client._session.request = request
    return client, urls


PAGES = [
    {"entries": [{"lsn": n} for n in range(700, 200, -1)], "has_more": True},
    {"entries": [{"lsn": n} for n in range(200, 0, -1)], "has_more": False},
]


def test_entries_follows_has_more():
    client, urls = _paged_client(PAGES)
    got = client.entries("p", "b")
    assert [e["lsn"] for e in got] == list(range(700, 0, -1))
    assert len(urls) == 2
    assert "to_lsn" not in urls[0]
    assert "to_lsn=200" in urls[1]


def test_entries_passes_filters_on_every_page():
    client, urls = _paged_client(PAGES)
    client.entries("p", "b", from_lsn=5, actor="agent:x", collection="orders")
    assert len(urls) == 2
    for url in urls:
        assert "from_lsn=5" in url
        assert "actor=agent%3Ax" in url
        assert "collection=orders" in url
    assert "to_lsn=200" in urls[1]


def test_entries_honours_explicit_to_lsn():
    client, urls = _paged_client([{"entries": [{"lsn": 9}], "has_more": False}])
    client.entries("p", "b", to_lsn=9)
    assert "to_lsn=9" in urls[0]


def test_entries_rejects_a_page_that_does_not_advance():
    page = {"entries": [{"lsn": 9}, {"lsn": 8}], "has_more": True}
    client = ArgonClient("http://argon.test")
    urls = []

    def request(method, url, json=None, timeout=None):
        urls.append(url)
        if len(urls) > 10:  # bound so a regression fails instead of hanging
            raise AssertionError("entries() kept paging a repeated page")
        return _Response(page, 200)

    client._session.request = request
    with pytest.raises(ArgonError, match="did not advance"):
        client.entries("p", "b")
    assert len(urls) == 2


def test_sandbox_keep_clears_expiry_only_when_kept(monkeypatch):
    client = ArgonClient("http://argon.test")
    sandbox = Sandbox._from_response(client, "p", REPLY)
    monkeypatch.setattr(client, "keep_sandbox", lambda p, b: {"kept": False})
    sandbox.keep()
    assert sandbox.expires_at == "2026-11-21T00:00:00Z"
    assert sandbox.expires is not None

    def boom(p, b):
        raise RuntimeError("x")

    monkeypatch.setattr(client, "keep_sandbox", boom)
    with pytest.raises(RuntimeError):
        sandbox.keep()
    assert sandbox.expires_at == "2026-11-21T00:00:00Z"

    monkeypatch.setattr(client, "keep_sandbox", lambda p, b: {"kept": True})
    sandbox.keep()
    assert sandbox.expires_at is None
    assert sandbox.expires is None
    assert "no expiry" in sandbox.keep_days_note()


@pytest.mark.parametrize(("timestamp", "microsecond", "offset_hours"), [
    ("2026-12-03T22:25:59.003670843Z", 3670, 0),
    ("2026-12-03T22:25:59.003670Z", 3670, 0),
    ("2026-12-03T22:25:59.0036Z", 3600, 0),
    ("2026-12-03T22:25:59.1Z", 100000, 0),
    ("2026-12-03T22:25:59Z", 0, 0),
    ("2026-12-03T22:25:59.999999999-05:00", 999999, -5),
])
def test_sandbox_expires_parses_server_timestamp(timestamp, microsecond, offset_hours):
    client, _ = _client({**REPLY, "expires_at": timestamp})
    sandbox = client.create_sandbox("p")
    expires = sandbox.expires
    assert expires is not None
    assert expires.isoformat() == datetime.datetime(
        2026, 12, 3, 22, 25, 59, microsecond,
        tzinfo=datetime.timezone(datetime.timedelta(hours=offset_hours)),
    ).isoformat()
    assert sandbox.expires_at == timestamp
