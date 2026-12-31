# Changelog

All notable changes to `argon-agents` are recorded here. Versions follow
[Semantic Versioning](https://semver.org/). Releases before 0.3.0 are
described on [GitHub Releases](https://github.com/argon-lab/argon-agents/releases).

## [Unreleased]

### Added

- `bson_types: bool = False` on `ArgonClient.time_travel_query()`, `ArgonClient.diff()`,
  and `Sandbox.diff()` to request `format=ejson` and decode BSON types (documents,
  ids, and diff conflicts) while rejecting documents with `literal_dollar_paths`.

## [0.6.0] - 2026-12-29

Recommended engine: Argon 2.14.1. The minimum stays 2.1.1.

**Upgrading from 0.5.0**

- Code that catches `requests.ConnectionError` or `requests.Timeout` around
  SDK calls must catch `ArgonConnectionError` (or `ArgonError`) instead. The
  original `requests` error is its `__cause__`.
- A project, branch, pin or merge-plan id that is empty, `.` or `..` raises
  `ValueError` before any request is sent.

### Added

- `ArgonConnectionError`, raised (chained from the `requests` error) when the
  API server cannot be reached or does not answer in time. It subclasses
  `ArgonError`, so code that catches `ArgonError` catches it, and its message
  names the URL. A connection error usually means the request was not sent,
  and suggests checking that `argon console` runs there; a read timeout, or
  a connection aborted after sending, means it may still have been applied,
  so check the result before retrying. Its `status` is `0`.
- `ArgonClient.delete_project(project)` wraps `DELETE /projects/:p` and needs
  Argon 2.14.0 or later; older engines answer 404. Deletion cannot be undone.
  A project with checked-out branches, sandboxes or pins is refused with 409.
- `Sandbox` is a context manager. Leaving a `with` block discards the
  sandbox, even when the block raises, unless `sandbox.keep()` was called or
  it was already discarded. A sandbox that is already gone counts as
  success, and a discard failure never replaces an exception already
  leaving the block.
- `ArgonClient.discard_sandbox(project, branch)` discards a sandbox by
  branch name, including one found through `list_sandboxes()`.
  `Sandbox.discard()` uses the same sandbox endpoint. Argon 2.14.1 and
  earlier delete any branch except `main` through it, so check the name.

### Fixed

- `ArgonCheckpointSaver.from_sandbox(..., credential=True)` works. In 0.5.0
  and earlier it failed with `not authorized ... collMod` and left the new
  sandbox behind, because the saver ran `collMod` on collections that already
  had exact images enabled. A setup failure now discards the new sandbox
  where possible; an unprepared collection still fails if it cannot be
  prepared.

## [0.5.0] - 2026-12-14

### Added

- `ArgonClient()` now reads `ARGON_API_URL` and `ARGON_API_TOKEN` from the
  environment. The token applies only to the configured base URL
  (default `http://localhost:8080`), ignoring trailing slashes. Explicit
  arguments take precedence and empty variables count as unset.
- `undo()` accepts `merge_plan_id=` to revert exactly the changes an applied
  merge made; `from_lsn` is now optional.
- `ArgonClient.list_snapshots(project, branch="main")` wraps
  `GET /projects/:p/branches/:b/snapshots` and returns `[]` when the branch
  has none. The route needs Argon 2.14.0 or later; older engines answer 404.
- `ArgonClient.list_projects()` wraps `GET /projects` and returns the list of
  projects, or `[]` when there are none.
- The package now ships a `py.typed` marker and the `Typing :: Typed`
  classifier, so mypy and pyright use its type annotations instead of
  treating it as untyped.

### Fixed

- The older `ArgonClient` methods now percent-encode the project, branch,
  pin and merge-plan ids they put in a URL, so a name containing `#` or `?`
  can no longer target a different resource. `delete_branch("demo", "exp#2")`
  now sends `DELETE /projects/demo/branches/exp%232` instead of deleting
  `exp`. `release`, `undo`, `diff`, `checkout` and the pin, sandbox and
  merge-plan calls are fixed the same way.
- `ArgonClient.entries()` raises `ValueError` for a `to_lsn` below 1, before
  sending any request, instead of failing with a pagination error on long
  histories. This changes behaviour for callers: `to_lsn=0` now raises.

## [0.4.1] - 2026-12-07

### Fixed

- The LangGraph and Mem0 README examples now explicitly connect to
  `http://localhost:1818`, matching the documented `argon console` startup.
  The SDK's default URL remains `http://localhost:8080` for the standalone API.
  This documentation patch includes the corrected README in the package.
- The collection-capture documentation now states that the recommended
  engine's managed API handles new collections without manual preparation.
  Exact-image, unsupported drop/rename and retention limits still apply.

## [0.4.0] - 2026-12-07

### Added

- `ArgonClient.list_sandboxes()`, `extend_sandbox()` and `keep_sandbox()` wrap
  `GET /sandboxes`, `POST /sandboxes/:b/extend` and `POST /sandboxes/:b/keep`.
  `Sandbox.extend(ttl_minutes)` and `Sandbox.keep()` call them for one sandbox.

- `ArgonClient.branch_from_pin()`, `time_travel_query()`, `list_merge_plans()`
  and `merge_plan()` wrap `POST /pins/:name/branches`,
  `GET /branches/:b/time-travel/query`, `GET /merge-plans?project=` and
  `GET /merge-plans/:id`. This completes the REST methods requested in
  [#35](https://github.com/argon-lab/argon-agents/issues/35).

### Fixed

- `Sandbox.expires` parses fractional-second timestamps from the server on
  Python 3.10, preserving the offset and truncating to microseconds.

- `ArgonClient.entries()` returned only the newest 500 entries of a branch
  and ignored `has_more`. It now follows the pages and returns the whole
  history, newest first. It also accepts `from_lsn`, `to_lsn`, `actor` and
  `collection` to filter on the server.

### Changed

- Documentation: write-back to an imported source (including MongoDB Atlas)
  is a CLI step the SDK does not wrap; `credential=True` is refused on an
  unauthenticated deployment and when the engine runs on Atlas; indexes are
  not versioned and Atlas Search indexes are not built in sandboxes; the
  Mem0 example reviews a plan before applying it. No hosted service is
  referenced any more.
- CI tests against Argon v2.13.3.

## [0.3.0] - 2026-11-21

### Added

- `ArgonClient.create_sandbox(..., credential=True)`, and the `credential`
  keyword on `ArgonCheckpointSaver.from_sandbox()` and `.fork()`. With Argon
  2.10.0 or later, on a deployment that enforces authentication, the
  sandbox's connection string carries a MongoDB user that can read and write
  only that sandbox's database; Argon returns it once and revokes it when the
  sandbox is discarded or swept.
- `Sandbox.indexes` (secondary indexes the checkout built) and
  `Sandbox.index_notes` (TTL indexes built without expiry, and indexes the
  data violates), from Argon 2.11.0. Older engines report `0` and `[]`.

### Unchanged

- `sandboxed_mem0_config` keeps the engine's credentials because it runs
  `collMod`.

### Compatibility

- Minimum engine: Argon 2.1.1. Recommended and tested: Argon 2.12.0.
  Python 3.10 or later.

Install: `python3 -m pip install 'argon-agents==0.3.0'` (add `[langgraph]`
for the LangGraph checkpointer).
