"""REST client for the Argon control plane.

The control plane (this client) manages projects, branches, sandboxes,
merges and undos over the Argon API server. The data plane is native
MongoDB: sandboxes and checked-out branches hand back ordinary connection
strings, and the API server captures every write into versioned history
through the branch's change stream.
"""

from __future__ import annotations

import datetime
import json
import os
import re
from dataclasses import dataclass, field
from typing import Any, Optional
from urllib.parse import quote, urlencode

import requests


class ArgonError(RuntimeError):
    """An Argon control-plane call failed."""

    def __init__(self, status: int, message: str):
        super().__init__(f"{message} (HTTP {status})")
        self.status = status


class ArgonConnectionError(ArgonError):
    """The API server could not be reached, or did not answer in time.

    ``status`` is ``0``: no HTTP answer was read, unlike the other
    ``ArgonError`` subclasses whose ``status`` is the response code.

    A connection error usually means nothing was sent. If the connection
    dropped after the request went out (the reason says `Connection aborted`),
    the request may have been applied, as with a read timeout. A read timeout
    means the request may still have been applied, so check the result (for
    example the branch or merge plan) before retrying.
    """

    def __init__(
        self,
        api_url: str,
        reason: str,
        *,
        timed_out: bool = False,
        timeout: Optional[float] = None,
    ):
        if timed_out:
            message = (
                f"the Argon API server at {api_url} did not answer within {timeout} s; "
                "the request may still have been applied, so check its result "
                "(for example the branch or merge plan) before retrying."
            )
        else:
            message = (
                f"cannot reach the Argon API server at {api_url}: {reason}. "
                "Check that `argon console` (or the API server) is running there, "
                "or pass the right URL to `ArgonClient(api_url)` or `ARGON_API_URL`."
            )
        RuntimeError.__init__(self, message)
        self.status = 0
        self.api_url = api_url


class ArgonClient:
    """Client for the Argon REST API.

    ``api_url`` and ``token`` fall back to the ``ARGON_API_URL`` and
    ``ARGON_API_TOKEN`` environment variables (default URL
    http://localhost:8080). The environment token applies only to that
    configured base URL. Pass a token explicitly for another API.
    """

    def __init__(self, api_url: Optional[str] = None, timeout: float = 30.0, *, token: Optional[str] = None):
        configured_url = (os.environ.get("ARGON_API_URL") or "http://localhost:8080").rstrip("/")
        self.api_url = configured_url if api_url is None else api_url.rstrip("/")
        if token is None and self.api_url == configured_url:
            token = os.environ.get("ARGON_API_TOKEN")
        self.timeout = timeout
        self._session = requests.Session()
        if token:
            self._session.headers["Authorization"] = f"Bearer {token}"

    # -- plumbing ---------------------------------------------------------

    @staticmethod
    def _seg(*segments: str) -> tuple[str, ...]:
        """Percent-encode URL path segments so names holding ``#``, ``/``,
        ``?`` or spaces stay inside their own segment."""
        for segment in segments:
            if segment in ("", ".", ".."):
                raise ValueError(f"invalid API path segment: {segment!r}")
        return tuple(quote(segment, safe="") for segment in segments)

    @classmethod
    def _path(cls, *segments: str) -> str:
        """Build a request path from raw segments, encoding each one."""
        return "/" + "/".join(cls._seg(*segments))

    def _call(self, method: str, path: str, json: Optional[dict] = None) -> dict:
        try:
            response = self._session.request(
                method, f"{self.api_url}/api/v1{path}", json=json or {}, timeout=self.timeout
            )
        except requests.ConnectionError as exc:
            # Nothing is listening, or no connection was made. Check this first:
            # requests.ConnectTimeout subclasses both ConnectionError and Timeout.
            raise ArgonConnectionError(self.api_url, str(exc)) from exc
        except requests.Timeout as exc:
            # The request was sent and no answer came back in time, so a
            # merge or undo may still have been applied. Same type as above
            # (#58), but the message must not invite a blind retry.
            raise ArgonConnectionError(
                self.api_url, str(exc), timed_out=True, timeout=self.timeout
            ) from exc
        body: dict[str, Any] = {}
        if response.content:
            try:
                body = response.json()
            except ValueError:
                pass
        if response.status_code >= 400:
            raise ArgonError(response.status_code, body.get("error", response.text))
        return body

    # -- projects & branches ----------------------------------------------

    def list_projects(self) -> list[dict]:
        return self._call("GET", "/projects").get("projects") or []

    def create_project(self, name: str) -> dict:
        return self._call("POST", "/projects", {"name": name})

    def delete_project(self, project: str) -> None:
        """Delete a project and its resources.

        Needs Argon 2.14.0 or later; older engines answer 404 for this
        route. Deletion cannot be undone. A project with checked-out
        branches, sandboxes or pins is refused with HTTP 409.
        """
        self._call("DELETE", self._path("projects", project))

    def get_or_create_project(self, name: str) -> None:
        try:
            self.create_project(name)
        except ArgonError as exc:
            if exc.status != 409:
                raise

    def list_branches(self, project: str) -> list[dict]:
        return self._call("GET", self._path("projects", project, "branches"))["branches"]

    def branch_info(self, project: str, branch: str) -> dict:
        return self._call("GET", self._path("projects", project, "branches", branch))

    def create_branch(self, project: str, name: str, from_branch: str = "main") -> dict:
        return self._call(
            "POST",
            self._path("projects", project, "branches"),
            {"name": name, "from": from_branch},
        )

    def delete_branch(self, project: str, branch: str) -> None:
        self._call("DELETE", self._path("projects", project, "branches", branch))

    def checkout(self, project: str, branch: str, *, actor: Optional[str] = None) -> str:
        """Materialize a branch and return its MongoDB connection string."""
        return self._call(
            "POST",
            self._path("projects", project, "branches", branch, "checkout"),
            {"actor": actor} if actor else {},
        )["connection_string"]

    # -- sandboxes ----------------------------------------------------------

    def create_sandbox(
        self,
        project: str,
        from_branch: str = "main",
        name: Optional[str] = None,
        ttl_minutes: int = 60,
        actor: Optional[str] = None,
        *,
        credential: bool = False,
    ) -> "Sandbox":
        """Fork a TTL sandbox from a branch and return a :class:`Sandbox`.

        The sandbox carries its connection string and expiry and, from Argon
        2.11.0, ``indexes`` and ``index_notes`` for the secondary indexes its
        checkout built.

        With ``credential=True`` (Argon 2.10.0 or later, on a deployment that
        enforces authentication) the connection string carries a MongoDB user
        that can read and write only this sandbox's database. It is returned
        once and revoked when the sandbox is discarded or swept. Argon refuses
        it (HTTP 422 from 2.11.1) on an unauthenticated deployment or when the
        engine's deployment is MongoDB Atlas. Without it the connection string
        uses the engine's own credentials.
        """
        body: dict[str, Any] = {"from": from_branch, "ttl_minutes": ttl_minutes}
        if actor:
            body["actor"] = actor
        if name:
            body["name"] = name
        if credential:
            body["credential"] = True
        resp = self._call("POST", self._path("projects", project, "sandboxes"), body)
        return Sandbox._from_response(self, project, resp)

    def list_sandboxes(self, project: str) -> list[dict]:
        """Sandboxes of a project. Each item has a ``branch`` and, unless the
        sandbox was created with ``credential=True``, a ``connection_string``.
        Returns an empty list when there are none."""
        return self._call("GET", self._path("projects", project, "sandboxes")).get("sandboxes") or []

    def extend_sandbox(self, project: str, branch: str, ttl_minutes: int) -> dict:
        """Set a sandbox's TTL to ``ttl_minutes`` from now. Returns
        ``{"expires_at": ...}``."""
        return self._call(
            "POST",
            self._path("projects", project, "sandboxes", branch, "extend"),
            {"ttl_minutes": ttl_minutes},
        )

    def keep_sandbox(self, project: str, branch: str) -> dict:
        """Remove a sandbox's TTL so it is no longer swept. Returns
        ``{"kept": True}``."""
        return self._call("POST", self._path("projects", project, "sandboxes", branch, "keep"))

    def discard_sandbox(self, project: str, branch: str) -> None:
        """Discard an existing sandbox by branch name, without a Sandbox object.

        Pass a name from ``list_sandboxes()``: Argon 2.14.1 and earlier delete
        any branch except ``main`` through this route.
        """
        self._call("DELETE", self._path("projects", project, "sandboxes", branch))

    # -- pins (reproducible eval datasets) -----------------------------------

    def create_pin(
        self,
        project: str,
        name: str,
        branch: str = "main",
        lsn: Optional[int] = None,
        note: Optional[str] = None,
    ) -> dict:
        """Pin a branch state under a name: a named, immutable dataset
        reference that protects its retained history while the pin exists.
        Deleting the pin removes that protection; keep independent backups.
        Defaults to the branch's current head."""
        body: dict[str, Any] = {"name": name, "branch": branch}
        if lsn is not None:
            body["lsn"] = lsn
        if note:
            body["note"] = note
        return self._call("POST", self._path("projects", project, "pins"), body)

    def list_pins(self, project: str) -> list[dict]:
        return self._call("GET", self._path("projects", project, "pins"))["pins"]

    def delete_pin(self, project: str, name: str) -> None:
        self._call("DELETE", self._path("projects", project, "pins", name))

    def sandbox_from_pin(
        self,
        project: str,
        pin: str,
        name: Optional[str] = None,
        ttl_minutes: int = 60,
        actor: Optional[str] = None,
    ) -> "Sandbox":
        """Fork a TTL sandbox that starts at exactly the pinned state —
        the reproducible-eval workflow: pin the dataset once, fork a fresh
        sandbox from it for every run."""
        body: dict[str, Any] = {"ttl_minutes": ttl_minutes}
        if actor:
            body["actor"] = actor
        if name:
            body["name"] = name
        resp = self._call("POST", self._path("projects", project, "pins", pin, "sandboxes"), body)
        return Sandbox._from_response(self, project, resp)

    def branch_from_pin(self, project: str, pin: str, name: str) -> dict:
        """Create a branch that starts at exactly the pinned state. Unlike
        :meth:`sandbox_from_pin` it has no TTL. Returns the branch."""
        return self._call(
            "POST", self._path("projects", project, "pins", pin, "branches"), {"name": name}
        )

    # -- diff / merge / undo ------------------------------------------------

    @staticmethod
    def _decode_ejson(value: Any) -> Any:
        """Decode canonical Extended JSON values using ``bson.json_util``."""
        from bson import json_util

        return json_util.loads(json.dumps(value))

    @classmethod
    def _decode_diff_documents(cls, resp: dict) -> dict:
        """Decode only document fields in a diff response, leaving counts/LSNs as plain ints."""
        out = dict(resp)
        if isinstance(out.get("documents"), list):
            out["documents"] = [cls._decode_ejson(doc) for doc in out["documents"]]
        if isinstance(out.get("changes"), list):
            decoded_changes = []
            for change in out["changes"]:
                if isinstance(change, dict):
                    item = dict(change)
                    for key in ("before", "after", "document", "doc"):
                        if item.get(key) is not None:
                            item[key] = cls._decode_ejson(item[key])
                    decoded_changes.append(item)
                else:
                    decoded_changes.append(change)
            out["changes"] = decoded_changes
        return out

    def diff(self, project: str, branch: str, *, bson_types: bool = False) -> dict:
        """Return branch diff.

        When ``bson_types=True``, requests ``format=ejson`` and decodes document
        fields with ``bson.json_util`` while leaving counts and LSNs as plain
        integers. Requires an Argon engine newer than 2.13.3 (``argon#325``);
        older engines ignore ``format=ejson`` and return plain JSON.
        """
        path = self._path("projects", project, "branches", branch, "diff")
        if not bson_types:
            return self._call("GET", path)
        resp = self._call("GET", f"{path}?{urlencode({'format': 'ejson'})}")
        return self._decode_diff_documents(resp)

    def merge_preview(self, project: str, branch: str) -> dict:
        return self._call("POST", self._path("projects", project, "branches", branch, "merge-preview"))

    def list_merge_plans(self, project: str) -> list[dict]:
        """Merge plans of a project. Returns an empty list when there are none."""
        query = urlencode({"project": project})
        return self._call("GET", f"/merge-plans?{query}").get("plans") or []

    def merge_plan(self, plan_id: str) -> dict:
        """One merge plan, including its ``status``, ``changes`` and ``conflicts``."""
        return self._call("GET", self._path("merge-plans", plan_id))

    def merge_apply(self, plan_id: str, strategy: Optional[str] = None) -> dict:
        body = {"strategy": strategy} if strategy else {}
        return self._call("POST", self._path("merge-plans", plan_id, "apply"), body)

    def merge(self, project: str, branch: str, strategy: Optional[str] = None) -> dict:
        """Preview and apply immediately, without pausing for review.

        For an explicit review step, call merge_preview(), inspect the returned
        plan, then call merge_apply() with that plan's ID.
        """
        plan = self.merge_preview(project, branch)
        return self.merge_apply(plan["id"], strategy)

    def undo(
        self,
        project: str,
        branch: str,
        from_lsn: Optional[int] = None,
        to_lsn: Optional[int] = None,
        actor: Optional[str] = None,
        dry_run: bool = False,
        *,
        merge_plan_id: Optional[str] = None,
    ) -> dict:
        """Revert a range of LSNs or an applied merge plan.

        ``merge_plan_id`` cannot be combined with ``from_lsn``, ``to_lsn``, or ``actor``.
        """
        if merge_plan_id is not None:
            if from_lsn is not None or to_lsn is not None or actor is not None:
                raise ValueError(
                    "merge_plan_id cannot be combined with from_lsn, to_lsn, or actor"
                )
            body: dict[str, Any] = {
                "merge_plan_id": merge_plan_id,
                "dry_run": dry_run,
            }
        else:
            if from_lsn is None:
                raise ValueError("Either from_lsn or merge_plan_id must be provided")
            body = {"from_lsn": from_lsn, "dry_run": dry_run}
            if to_lsn is not None:
                body["to_lsn"] = to_lsn
            if actor:
                body["actor"] = actor

        return self._call(
            "POST",
            self._path("projects", project, "branches", branch, "undo"),
            body,
        )
    
    def snapshot(self, project: str, branch: str) -> dict:
        return self._call("POST", self._path("projects", project, "branches", branch, "snapshots"))

    def list_snapshots(self, project: str, branch: str = "main") -> list[dict]:
        """Every snapshot of a branch, newest ``lsn`` first; each one covers
        one collection and has its ``lsn``, ``collection``, ``doc_count`` and
        ``created_at``. Returns an empty list when there are none.

        The route needs Argon 2.14.0 or later (argon-lab/argon#262); older
        engines answer 404, which raises ``ArgonError``. An unknown
        project or branch is also a 404.
        """
        path = self._path("projects", project, "branches", branch, "snapshots")
        return self._call("GET", path).get("snapshots") or []

    def time_travel_info(self, project: str, branch: str) -> dict:
        return self._call("GET", self._path("projects", project, "branches", branch, "time-travel"))

    def time_travel_query(
        self,
        project: str,
        branch: str,
        collection: Optional[str] = None,
        lsn: Optional[int] = None,
        *,
        skip: Optional[int] = None,
        limit: Optional[int] = None,
        bson_types: bool = False,
    ) -> dict:
        """Read a branch as it was at ``lsn``.

        With a ``collection`` it returns ``{"lsn", "collection", "total",
        "documents"}``; ``skip`` and ``limit`` page through the documents. The
        API takes ``skip`` and ``limit`` only with a collection, so passing
        either without one raises ``ValueError``. Without a collection it
        returns ``{"lsn", "collections"}``, a map of collection name to
        document count. Without ``lsn`` the parameter is omitted and the server decides (the console always sends one).

        When ``bson_types=True``, requests ``format=ejson`` and decodes
        ``documents`` entries with ``bson.json_util`` while leaving ``total``
        and ``lsn`` as plain integers. Requires an Argon engine newer than
        2.13.3 (``argon#325``); older engines ignore ``format=ejson`` and
        return plain JSON."""
        if collection is None and (skip is not None or limit is not None):
            raise ValueError("skip and limit need a collection")
        params = {
            "lsn": lsn,
            "collection": collection,
            "skip": skip,
            "limit": limit,
            "format": "ejson" if bson_types else None,
        }
        query = urlencode({k: v for k, v in params.items() if v is not None})
        path = self._path("projects", project, "branches", branch, "time-travel", "query")
        resp = self._call("GET", f"{path}?{query}" if query else path)
        if bson_types and isinstance(resp.get("documents"), list):
            resp = dict(resp)
            resp["documents"] = [self._decode_ejson(doc) for doc in resp["documents"]]
        return resp

    def entries(
        self,
        project: str,
        branch: str,
        *,
        from_lsn: Optional[int] = None,
        to_lsn: Optional[int] = None,
        actor: Optional[str] = None,
        collection: Optional[str] = None,
    ) -> list[dict]:
        """History entries of a branch, newest first.

        Follows the server's pages (it caps each at 500 entries) until
        `has_more` is false, so the whole history, or the whole filtered
        range, is returned.

        ``to_lsn`` must be ``None`` (no upper bound) or ``>= 1``; passing a
        value below 1 raises ``ValueError`` before sending any request."""
        if to_lsn is not None and to_lsn < 1:
            raise ValueError("to_lsn must be >= 1")
        base = {"from_lsn": from_lsn, "actor": actor, "collection": collection}
        upper = to_lsn
        out: list[dict] = []
        while True:
            params = {k: v for k, v in base.items() if v is not None}
            if upper is not None:
                params["to_lsn"] = upper
            params["limit"] = 500
            body = self._call(
                "GET",
                self._path("projects", project, "branches", branch, "entries")
                + f"?{urlencode(params)}",
            )
            page = body.get("entries") or []
            out.extend(page)
            if not body.get("has_more") or not page:
                return out
            next_upper = min(e["lsn"] for e in page) - 1
            if upper is not None and next_upper >= upper:
                raise ArgonError(
                    200, f"entries pagination did not advance past to_lsn={upper}"
                )
            upper = next_upper

    def release(self, project: str, branch: str) -> None:
        """Stop writers before calling: capture is drained before release."""
        self._call("POST", self._path("projects", project, "branches", branch, "release"))

    def capture_status(self) -> list[dict]:
        return self._call("GET", "/status/ingesters").get("capture", [])


@dataclass
class Sandbox:
    """A disposable, versioned copy of a branch, with a TTL.

    Point any MongoDB client at ``connection_string``; every write becomes
    versioned history. ``merge()`` previews and applies at once (use
    ``ArgonClient.merge_preview``/``merge_apply`` to review first),
    ``discard()`` throws it away, the TTL reclaims whatever is left.
    """

    project: str
    branch: str
    connection_string: str
    #: ``None`` once the sandbox has been kept (no TTL).
    expires_at: Optional[str]
    forked_from: str
    _client: ArgonClient = field(repr=False, default=None)  # type: ignore[assignment]
    #: Secondary indexes the checkout built (Argon 2.11.0 or later).
    indexes: int = 0
    #: Indexes built without their TTL expiry, or not built because the
    #: sandbox's data violates them (Argon 2.11.0 or later).
    index_notes: list[str] = field(default_factory=list)
    _discarded: bool = field(default=False, repr=False, compare=False)

    @classmethod
    def _from_response(cls, client: ArgonClient, project: str, resp: dict) -> "Sandbox":
        return cls(
            _client=client,
            project=project,
            branch=resp["branch"],
            connection_string=resp["connection_string"],
            expires_at=resp["expires_at"],
            forked_from=resp["forked_from"],
            indexes=resp.get("indexes") or 0,
            index_notes=list(resp.get("index_notes") or []),
        )

    @property
    def database_name(self) -> str:
        """The physical database name inside the connection string."""
        path = self.connection_string.split("://", 1)[1]
        db = path.split("/", 1)[1] if "/" in path else ""
        return db.split("?", 1)[0]

    def pymongo_database(self):
        """A pymongo Database handle for the sandbox (lazy import)."""
        from pymongo import MongoClient

        return MongoClient(self.connection_string).get_default_database()

    def diff(self, *, bson_types: bool = False) -> dict:
        return self._client.diff(self.project, self.branch, bson_types=bson_types)

    def merge(self, strategy: Optional[str] = None) -> dict:
        """Preview and apply immediately; this method does not request approval.

        Use ArgonClient.merge_preview() and merge_apply() for separate review.
        """
        return self._client.merge(self.project, self.branch, strategy)

    def extend(self, ttl_minutes: int) -> dict:
        """Extend the TTL and update ``expires_at``. Returns the response."""
        resp = self._client.extend_sandbox(self.project, self.branch, ttl_minutes)
        if resp.get("expires_at"):
            self.expires_at = resp["expires_at"]
        return resp

    def keep(self) -> dict:
        """Remove the TTL so the sandbox is no longer swept."""
        resp = self._client.keep_sandbox(self.project, self.branch)
        if resp.get("kept"):
            self.expires_at = None
        return resp

    def keep_days_note(self) -> str:  # pragma: no cover - convenience only
        if self.expires_at is None:
            return "kept (no expiry)"
        return f"expires {self.expires_at}"

    def discard(self) -> None:
        self._client.discard_sandbox(self.project, self.branch)
        self._discarded = True

    def __enter__(self) -> "Sandbox":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        # A kept sandbox has no expiry and stays. One already discarded,
        # for example after a merge inside the block, is already gone.
        if self._discarded or self.expires_at is None:
            return False
        try:
            self.discard()
        except ArgonError as err:
            if err.status == 404:
                # Already gone counts as success.
                self._discarded = True
                return False
            if exc_type is None:
                raise
            # Do not hide the exception already leaving the block.
        except Exception:
            if exc_type is None:
                raise
        return False

    @property
    def expires(self) -> Optional[datetime.datetime]:
        """Expiry time, or ``None`` if the sandbox was kept."""
        if self.expires_at is None:
            return None
        # Go's RFC3339 timestamps can have one to nine fractional digits.
        # Python 3.10 needs three or six; datetime stores only microseconds.
        timestamp = re.sub(
            r"(?<=:\d{2})\.(\d+)(?=Z$|[+-]\d{2}:\d{2}$)",
            lambda match: "." + match[1][:6].ljust(6, "0"),
            self.expires_at,
        )
        return datetime.datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
