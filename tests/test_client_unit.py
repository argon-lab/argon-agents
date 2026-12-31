"""Unit tests that need no Argon stack."""

import datetime
import json
from urllib.parse import urlsplit

import pytest
import requests

from argon_agents import ArgonClient, ArgonConnectionError, ArgonError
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


def test_api_url_from_env_when_argument_omitted(monkeypatch):
    monkeypatch.setenv("ARGON_API_URL", "http://env.test/")
    assert ArgonClient().api_url == "http://env.test"


def test_explicit_api_url_wins_over_env(monkeypatch):
    monkeypatch.setenv("ARGON_API_URL", "http://env.test")
    assert ArgonClient("http://explicit.test").api_url == "http://explicit.test"


def test_empty_api_url_env_is_ignored(monkeypatch):
    monkeypatch.setenv("ARGON_API_URL", "")
    assert ArgonClient().api_url == "http://localhost:8080"


def test_default_api_url_when_env_unset(monkeypatch):
    monkeypatch.delenv("ARGON_API_URL", raising=False)
    assert ArgonClient().api_url == "http://localhost:8080"


def test_token_header_from_env(monkeypatch):
    monkeypatch.setenv("ARGON_API_TOKEN", "env-token")
    assert ArgonClient()._session.headers["Authorization"] == "Bearer env-token"


@pytest.mark.parametrize("configured, requested, expected", [
    (None, "http://localhost:8080/", True),
    ("", "http://localhost:1818", False),
    ("https://argon.test/team/", "https://argon.test/team", True),
    ("https://argon.test/team", "https://argon.test/other", False),
    ("https://argon.test", "http://argon.test", False),
    ("https://argon.test", "https://argon.test:8080", False),
    ("https://argon.test", "https://other.test", False),
])
def test_env_token_stays_with_configured_api(monkeypatch, configured, requested, expected):
    if configured is None:
        monkeypatch.delenv("ARGON_API_URL", raising=False)
    else:
        monkeypatch.setenv("ARGON_API_URL", configured)
    monkeypatch.setenv("ARGON_API_TOKEN", "env-token")
    client = ArgonClient(requested)
    assert client._session.headers.get("Authorization") == ("Bearer env-token" if expected else None)


def test_explicit_token_controls_other_api_and_can_disable_auth(monkeypatch):
    monkeypatch.setenv("ARGON_API_URL", "https://argon.test")
    monkeypatch.setenv("ARGON_API_TOKEN", "env-token")
    other = ArgonClient("https://other.test", token="other-token")
    assert other._session.headers["Authorization"] == "Bearer other-token"
    assert "Authorization" not in ArgonClient(token="")._session.headers


def test_explicit_token_wins_over_env(monkeypatch):
    monkeypatch.setenv("ARGON_API_TOKEN", "env-token")
    client = ArgonClient(token="explicit-token")
    assert client._session.headers["Authorization"] == "Bearer explicit-token"


def test_empty_token_env_is_ignored(monkeypatch):
    monkeypatch.setenv("ARGON_API_TOKEN", "")
    assert "Authorization" not in ArgonClient()._session.headers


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


def test_list_projects_sends_get_and_unwraps_list():
    projects = [{"name": "first"}, {"name": "second"}]
    client, sent = _client({"projects": projects})
    assert client.list_projects() == projects
    assert sent == [("GET", "http://argon.test/api/v1/projects", {})]


@pytest.mark.parametrize("projects", [[], None])
def test_list_projects_empty(projects):
    client, _ = _client({"projects": projects})
    assert client.list_projects() == []


def test_list_projects_propagates_api_error():
    client, _ = _client({})
    client._session.request = lambda *a, **kw: _Response({"error": "unauthorized"}, status=401)
    with pytest.raises(ArgonError, match="unauthorized") as exc:
        client.list_projects()
    assert exc.value.status == 401


def test_delete_project_sends_encoded_delete():
    client, sent = _client({})
    assert client.delete_project("demo#1") is None
    assert sent == [("DELETE", "http://argon.test/api/v1/projects/demo%231", {})]


def test_delete_project_409_raises_argon_error():
    client, _ = _client({})
    client._session.request = lambda *a, **kw: _Response(
        {"error": 'project has resources that prevent deletion: delete pin "v1"'},
        status=409,
    )
    with pytest.raises(ArgonError, match='delete pin "v1"') as exc:
        client.delete_project("demo")
    assert exc.value.status == 409


@pytest.mark.parametrize("bad", ["", ".", ".."])
def test_segments_reject_empty_dot_and_dotdot(bad):
    client = ArgonClient("http://argon.test")
    sent = []
    client._session.request = lambda *a, **kw: sent.append(a) or _Response({})
    with pytest.raises(ValueError, match="invalid API path segment"):
        client.delete_branch("demo", bad)
    assert sent == []


def test_list_sandboxes_sends_get_and_unwraps_list():
    client, sent = _client({"sandboxes": [{"branch": {"name": "sb"}}]})
    assert client.list_sandboxes("p") == [{"branch": {"name": "sb"}}]
    assert sent == [("GET", "http://argon.test/api/v1/projects/p/sandboxes", {})]


def test_list_sandboxes_treats_null_as_empty():
    client, _ = _client({"sandboxes": None})
    assert client.list_sandboxes("p") == []


def test_discard_sandbox_by_name_returned_from_list():
    client, sent = _client({"sandboxes": [{"branch": {"name": "run#2"}}]})
    project = "p 1"
    sandbox, = client.list_sandboxes(project)

    assert client.discard_sandbox(project, sandbox["branch"]["name"]) is None
    assert sent == [
        ("GET", "http://argon.test/api/v1/projects/p%201/sandboxes", {}),
        ("DELETE", "http://argon.test/api/v1/projects/p%201/sandboxes/run%232", {}),
    ]


def test_list_snapshots_sends_get_and_unwraps_list():
    snapshots = [{"collection": "orders", "lsn": 7, "doc_count": 3}]
    client, sent = _client({"snapshots": snapshots})
    assert client.list_snapshots("p", "exp#2") == snapshots
    assert sent == [("GET", "http://argon.test/api/v1/projects/p/branches/exp%232/snapshots", {})]


def test_list_snapshots_defaults_to_main():
    client, sent = _client({"snapshots": []})
    client.list_snapshots("p")
    assert urlsplit(sent[0][1]).path == "/api/v1/projects/p/branches/main/snapshots"


@pytest.mark.parametrize("reply", [{"snapshots": None}, {"snapshots": []}, {}])
def test_list_snapshots_empty(reply):
    client, _ = _client(reply)
    assert client.list_snapshots("p", "main") == []


def test_list_snapshots_raises_on_older_engines():
    client, _ = _client({})
    client._session.request = lambda *a, **kw: _Response({"error": "not found"}, status=404)
    with pytest.raises(ArgonError) as exc:
        client.list_snapshots("p", "main")
    assert exc.value.status == 404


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


@pytest.mark.parametrize("bad_to_lsn", [0, -1])
def test_entries_rejects_to_lsn_below_one(bad_to_lsn):
    client, urls = _paged_client(PAGES)
    with pytest.raises(ValueError, match="to_lsn must be >= 1"):
        client.entries("p", "b", to_lsn=bad_to_lsn)
    assert urls == []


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


def test_branch_from_pin_posts_name():
    client, sent = _client({"name": "b2", "head_lsn": 7})
    assert client.branch_from_pin("p", "eval-v1", "b2")["name"] == "b2"
    assert sent == [("POST", "http://argon.test/api/v1/projects/p/pins/eval-v1/branches", {"name": "b2"})]


def test_time_travel_query_sends_collection_page_and_lsn():
    reply = {"lsn": 9, "collection": "orders", "total": 3, "documents": [{"_id": 1}]}
    client, sent = _client(reply)
    assert client.time_travel_query("p", "b", "orders", lsn=9, skip=2, limit=1) == reply
    method, url, body = sent[0]
    base = "http://argon.test/api/v1/projects/p/branches/b/time-travel/query"
    assert method == "GET"
    assert url.startswith(base + "?")
    assert sorted(url.split("?", 1)[1].split("&")) == ["collection=orders", "limit=1", "lsn=9", "skip=2"]
    assert body == {}


def test_time_travel_query_without_collection_or_lsn_sends_no_query():
    client, sent = _client({"lsn": 4, "collections": {"orders": 2}})
    assert client.time_travel_query("p", "b")["collections"] == {"orders": 2}
    assert sent[0][1] == "http://argon.test/api/v1/projects/p/branches/b/time-travel/query"
    with pytest.raises(ValueError):
        client.time_travel_query("p", "b", limit=5)


def test_list_merge_plans_sends_project_query_and_unwraps():
    client, sent = _client({"plans": [{"id": "mp1"}]})
    assert client.list_merge_plans("my proj") == [{"id": "mp1"}]
    assert sent[0][:2] == ("GET", "http://argon.test/api/v1/merge-plans?project=my+proj")
    client, _ = _client({"plans": None})
    assert client.list_merge_plans("p") == []


def test_merge_plan_gets_one_plan():
    client, sent = _client({"id": "mp1", "status": "pending"})
    assert client.merge_plan("mp1")["status"] == "pending"
    assert sent == [("GET", "http://argon.test/api/v1/merge-plans/mp1", {})]


def test_branch_from_pin_encodes_path_segments():
    client, sent = _client({"name": "b2"})
    client.branch_from_pin("my/proj", "eval#1", "b2")
    client.branch_from_pin("my proj", "a b", "b2")
    assert sent[0][1] == "http://argon.test/api/v1/projects/my%2Fproj/pins/eval%231/branches"
    assert sent[1][1] == "http://argon.test/api/v1/projects/my%20proj/pins/a%20b/branches"


def test_time_travel_query_encodes_path_segments():
    client, sent = _client({"lsn": 4, "collections": {}})
    client.time_travel_query("p#1", "feat/x y")
    assert sent[0][1] == "http://argon.test/api/v1/projects/p%231/branches/feat%2Fx%20y/time-travel/query"


def test_merge_plan_encodes_plan_id():
    client, sent = _client({"id": "a/b", "status": "pending"})
    client.merge_plan("a/b#1")
    assert sent[0][1] == "http://argon.test/api/v1/merge-plans/a%2Fb%231"


def test_older_methods_encode_path_segments():
    client, sent = _client(
        {"entries": [], "has_more": False, "connection_string": "mongodb://h/db"}
    )
    client.delete_branch("my/proj", "exp#2")
    client.release("p", "a?b")
    client.diff("p 1", "feat/x y")
    client.entries("p", "exp#2")
    client.checkout("my/proj", "exp#2")
    assert sent[0][:2] == (
        "DELETE", "http://argon.test/api/v1/projects/my%2Fproj/branches/exp%232"
    )
    assert sent[1][:2] == (
        "POST", "http://argon.test/api/v1/projects/p/branches/a%3Fb/release"
    )
    assert sent[2][:2] == (
        "GET", "http://argon.test/api/v1/projects/p%201/branches/feat%2Fx%20y/diff"
    )
    assert sent[3][1].startswith(
        "http://argon.test/api/v1/projects/p/branches/exp%232/entries?"
    )
    assert sent[4][:2] == (
        "POST", "http://argon.test/api/v1/projects/my%2Fproj/branches/exp%232/checkout"
    )


def test_sandbox_keeps_the_raw_project_and_encodes_it_once():
    client, sent = _client(dict(REPLY_EVERYTHING))
    sandbox = client.create_sandbox("p 1")
    sandbox.discard()
    assert [urlsplit(url).path for _, url, _ in sent] == [
        "/api/v1/projects/p%201/sandboxes",
        "/api/v1/projects/p%201/sandboxes/sb",
    ]

    client, sent = _client(dict(REPLY_EVERYTHING))
    sandbox = client.sandbox_from_pin("p#1", "pin/2")
    sandbox.keep()
    assert [urlsplit(url).path for _, url, _ in sent] == [
        "/api/v1/projects/p%231/pins/pin%2F2/sandboxes",
        "/api/v1/projects/p%231/sandboxes/sb/keep",
    ]


REPLY_EVERYTHING = {
    "branch": "sb",
    "connection_string": "mongodb://u:p@h/argon_br_1?authSource=argon_br_1",
    "expires_at": None,
    "forked_from": "main",
    "branches": [],
    "pins": [],
    "sandboxes": [],
    "plans": [],
    "entries": [],
    "has_more": False,
    "kept": True,
}


def test_every_project_segment_method_encodes():
    calls = [
        ("list_branches", ("p#1",), "projects/p%231/branches"),
        ("branch_info", ("p#1", "b?2"), "projects/p%231/branches/b%3F2"),
        ("create_branch", ("p#1", "b2"), "projects/p%231/branches"),
        ("checkout", ("p#1", "b?2"), "projects/p%231/branches/b%3F2/checkout"),
        ("list_sandboxes", ("p#1",), "projects/p%231/sandboxes"),
        ("sandbox_from_pin", ("p#1", "pin#2"), "projects/p%231/pins/pin%232/sandboxes"),
        ("list_pins", ("p#1",), "projects/p%231/pins"),
        ("delete_pin", ("p#1", "a/b"), "projects/p%231/pins/a%2Fb"),
        ("merge_preview", ("p#1", "b?2"), "projects/p%231/branches/b%3F2/merge-preview"),
        ("merge_apply", ("a/b#1",), "merge-plans/a%2Fb%231/apply"),
        ("snapshot", ("p#1", "b?2"), "projects/p%231/branches/b%3F2/snapshots"),
        ("list_snapshots", ("p#1", "b?2"), "projects/p%231/branches/b%3F2/snapshots"),
        ("time_travel_info", ("p#1", "b?2"), "projects/p%231/branches/b%3F2/time-travel"),
        ("undo", ("p#1", "b?2", 5), "projects/p%231/branches/b%3F2/undo"),
        ("entries", ("p#1", "b?2"), "projects/p%231/branches/b%3F2/entries"),
        ("extend_sandbox", ("p#1", "b?2", 5), "projects/p%231/sandboxes/b%3F2/extend"),
        ("keep_sandbox", ("p#1", "b?2"), "projects/p%231/sandboxes/b%3F2/keep"),
    ]
    for name, args, expected in calls:
        client, sent = _client(dict(REPLY_EVERYTHING))
        getattr(client, name)(*args)
        url = sent[0][1]
        assert urlsplit(url).path == "/api/v1/" + expected, (name, url)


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

def test_undo_supports_merge_plan_id():
    client, sent = _client({"undone": True})
    assert client.undo("p", "b", merge_plan_id="mp1") == {"undone": True}
    client.undo("p", "b", dry_run=True, merge_plan_id="mp2")
    assert sent == [
        ("POST", "http://argon.test/api/v1/projects/p/branches/b/undo", {"merge_plan_id": "mp1", "dry_run": False}),
        ("POST", "http://argon.test/api/v1/projects/p/branches/b/undo", {"merge_plan_id": "mp2", "dry_run": True}),
    ]


def test_undo_preserves_positional_lsn_signature():
    client, sent = _client({"undone": True})
    client.undo("p", "b", 10, 12, "agent:x", True)
    assert sent == [
        (
            "POST",
            "http://argon.test/api/v1/projects/p/branches/b/undo",
            {"from_lsn": 10, "to_lsn": 12, "actor": "agent:x", "dry_run": True},
        )
    ]


@pytest.mark.parametrize("kwargs", [
    {"from_lsn": 5},
    {"to_lsn": 10},
    {"actor": "agent:x"},
])
def test_undo_rejects_merge_plan_id_combined_with_lsn_or_actor(kwargs):
    client, sent = _client({"undone": True})
    with pytest.raises(ValueError):
        client.undo("p", "b", merge_plan_id="mp1", **kwargs)
    assert sent == []


def test_undo_rejects_missing_target():
    client, sent = _client({"undone": True})
    with pytest.raises(ValueError):
        client.undo("p", "b")
    assert sent == []


def _sandbox(discard_error=None):
    client, sent = _client({})
    if discard_error is not None:
        def request(method, url, json=None, timeout=None):
            sent.append((method, url, json))
            raise discard_error

        client._session.request = request
    sandbox = Sandbox(
        project="p",
        branch="sb",
        connection_string="mongodb://host/db",
        expires_at="2027-01-01T00:00:00Z",
        forked_from="main",
        _client=client,
    )
    return sandbox, sent


def test_sandbox_with_block_discards_on_normal_exit():
    sandbox, sent = _sandbox()
    with sandbox as entered:
        assert entered is sandbox
        assert sent == []
    assert sent == [("DELETE", "http://argon.test/api/v1/projects/p/sandboxes/sb", {})]


def test_sandbox_with_block_discards_and_propagates_exception():
    sandbox, sent = _sandbox()
    with pytest.raises(ValueError, match="agent failed"):
        with sandbox:
            raise ValueError("agent failed")
    assert [method for method, _, _ in sent] == ["DELETE"]


def test_sandbox_keep_inside_block_prevents_discard(monkeypatch):
    sandbox, sent = _sandbox()
    monkeypatch.setattr(
        sandbox._client, "keep_sandbox", lambda p, b: {"kept": True}
    )
    with sandbox:
        sandbox.keep()
    assert sent == []


def test_sandbox_already_discarded_inside_block_is_not_discarded_twice():
    sandbox, sent = _sandbox()
    with sandbox:
        sandbox.discard()
    assert [method for method, _, _ in sent] == ["DELETE"]


def test_sandbox_failing_discard_does_not_replace_block_exception():
    sandbox, sent = _sandbox(ArgonError(500, "discard failed"))
    with pytest.raises(ValueError, match="agent failed"):
        with sandbox:
            raise ValueError("agent failed")
    assert [method for method, _, _ in sent] == ["DELETE"]


def test_sandbox_failing_discard_raises_on_normal_exit():
    sandbox, sent = _sandbox(ArgonError(500, "discard failed"))
    with pytest.raises(ArgonError, match="discard failed"):
        with sandbox:
            pass
    assert [method for method, _, _ in sent] == ["DELETE"]


def test_sandbox_already_gone_on_exit_counts_as_success():
    sandbox, sent = _sandbox(ArgonError(404, "branch not found"))
    with sandbox:
        pass
    assert [method for method, _, _ in sent] == ["DELETE"]
# ── #58: an unreachable server is an ArgonError, not a requests exception ──

def _client_that_raises(exc):
    client = ArgonClient("http://argon.test")

    def request(method, url, json=None, timeout=None):
        raise exc

    client._session.request = request
    return client


@pytest.mark.parametrize(
    "exc",
    [
        requests.ConnectionError("Max retries exceeded with url: /api/v1/projects"),
        requests.ConnectTimeout("connect timed out"),
    ],
)
def test_unreachable_server_raises_argon_connection_error(exc):
    client = _client_that_raises(exc)
    with pytest.raises(ArgonConnectionError) as caught:
        client.list_projects()
    err = caught.value
    assert isinstance(err, ArgonError)
    assert err.status == 0
    assert "http://argon.test" in str(err)
    assert "argon console" in str(err)
    assert "cannot reach" in str(err)
    assert "may still have been applied" not in str(err)
    assert err.__cause__ is exc


@pytest.mark.parametrize(
    "exc",
    [
        requests.ReadTimeout("read timed out"),
        requests.Timeout("read timed out"),
    ],
)
def test_read_timeout_warns_the_request_may_have_been_applied(exc):
    client = _client_that_raises(exc)
    with pytest.raises(ArgonConnectionError) as caught:
        client.list_projects()
    err = caught.value
    assert isinstance(err, ArgonError)
    assert err.status == 0
    assert "http://argon.test" in str(err)
    assert "did not answer within 30.0 s" in str(err)
    assert "may still have been applied" in str(err)
    assert "cannot reach" not in str(err)
    assert err.__cause__ is exc


def test_connection_error_exported_at_package_level():
    import argon_agents

    assert argon_agents.ArgonConnectionError is ArgonConnectionError
    assert "ArgonConnectionError" in argon_agents.__all__


def test_time_travel_query_bson_types_decodes_documents_and_keeps_counts():
    import datetime

    from bson import Binary, Decimal128, Int64, ObjectId

    oid_hex = "6b3220a7c9bd90ccb3d5c288"
    ejson_doc = {
        "_id": {"$oid": oid_hex},
        "when": {"$date": {"$numberLong": "1767225600000"}},
        "amt": {"$numberDecimal": "1.10"},
        "big": {"$numberLong": "9007199254740993"},
        "raw": {"$binary": {"base64": "AQID", "subType": "00"}},
    }
    reply = {
        "lsn": 42,
        "collection": "events",
        "total": 1,
        "documents": [ejson_doc],
    }
    client, sent = _client(reply)
    out = client.time_travel_query("p", "b", "events", lsn=42, bson_types=True)
    assert sent[0][0] == "GET"
    assert "format=ejson" in sent[0][1]
    assert type(out["lsn"]) is int and out["lsn"] == 42
    assert type(out["total"]) is int and out["total"] == 1
    doc = out["documents"][0]
    assert isinstance(doc["_id"], ObjectId) and str(doc["_id"]) == oid_hex
    assert isinstance(doc["when"], datetime.datetime)
    assert doc["when"] == datetime.datetime(2026, 1, 1, 0, 0)
    assert isinstance(doc["amt"], Decimal128) and doc["amt"] == Decimal128("1.10")
    assert isinstance(doc["big"], Int64) and doc["big"] == 9007199254740993
    assert isinstance(doc["raw"], (bytes, Binary)) and bytes(doc["raw"]) == b"\x01\x02\x03"


def test_diff_and_sandbox_diff_bson_types_decode_document_fields():
    import datetime

    from bson import Binary, Decimal128, Int64, ObjectId

    oid_hex = "6b3220a7c9bd90ccb3d5c288"
    ejson_doc = {
        "_id": {"$oid": oid_hex},
        "when": {"$date": {"$numberLong": "1767225600000"}},
        "amt": {"$numberDecimal": "2.50"},
        "big": {"$numberLong": "9007199254740995"},
        "raw": {"$binary": {"base64": "BAUG", "subType": "00"}},
    }
    diff_reply = {
        "lsn": 10,
        "total": 1,
        "changes": [
            {
                "collection": "events",
                "document_id": {"$oid": oid_hex},
                "document_key": {"$oid": oid_hex},
                "before": None,
                "document": ejson_doc,
            }
        ],
        "conflicts": [
            {
                "document_id": {"$oid": oid_hex},
                "base": {"_id": {"$oid": oid_hex}, "v": {"$numberLong": "1"}},
                "ours": {"_id": {"$oid": oid_hex}, "v": {"$numberLong": "2"}},
                "theirs": {"_id": {"$oid": oid_hex}, "v": {"$numberLong": "3"}},
            }
        ],
    }
    client, sent = _client(diff_reply)
    out = client.diff("p", "b", bson_types=True)
    assert sent[0][1] == "http://argon.test/api/v1/projects/p/branches/b/diff?format=ejson"
    assert type(out["lsn"]) is int and out["lsn"] == 10
    assert type(out["total"]) is int and out["total"] == 1
    change = out["changes"][0]
    assert isinstance(change["document_id"], ObjectId) and str(change["document_id"]) == oid_hex
    assert isinstance(change["document_key"], ObjectId) and str(change["document_key"]) == oid_hex
    doc = change["document"]
    assert isinstance(doc["_id"], ObjectId) and str(doc["_id"]) == oid_hex
    assert isinstance(doc["when"], datetime.datetime)
    assert isinstance(doc["amt"], Decimal128) and doc["amt"] == Decimal128("2.50")
    assert isinstance(doc["big"], Int64) and doc["big"] == 9007199254740995
    assert isinstance(doc["raw"], (bytes, Binary)) and bytes(doc["raw"]) == b"\x04\x05\x06"
    conflict = out["conflicts"][0]
    assert isinstance(conflict["document_id"], ObjectId) and str(conflict["document_id"]) == oid_hex
    assert conflict["base"]["v"] == Int64(1)
    assert conflict["ours"]["v"] == Int64(2)
    assert conflict["theirs"]["v"] == Int64(3)

    # Sandbox.diff(bson_types=True) delegates to ArgonClient.diff(..., bson_types=True)
    client2, sent2 = _client(dict(REPLY_EVERYTHING, **diff_reply))
    sandbox = client2.create_sandbox("p")
    sb_out = sandbox.diff(bson_types=True)
    assert sent2[-1][1] == "http://argon.test/api/v1/projects/p/branches/sb/diff?format=ejson"
    assert isinstance(sb_out["changes"][0]["document"]["_id"], ObjectId)


def test_bson_types_refuses_literal_dollar_paths_in_unit():
    diff_reply = {
        "lsn": 10,
        "changes": [{"document_id": 1, "document": {"_id": 1}, "literal_dollar_paths": ["details"]}],
    }
    client, _ = _client(diff_reply)
    with pytest.raises(ArgonError, match="details"):
        client.diff("p", "b", bson_types=True)

    tt_reply = {"lsn": 10, "documents": [{"_id": 1}], "literal_dollar_paths": ["details"]}
    client2, _ = _client(tt_reply)
    with pytest.raises(ArgonError, match="details"):
        client2.time_travel_query("p", "b", "lit", bson_types=True)
