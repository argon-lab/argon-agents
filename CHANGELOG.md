# Changelog

All notable changes to `argon-agents` are recorded here. Versions follow
[Semantic Versioning](https://semver.org/). Releases before 0.3.0 are
described on [GitHub Releases](https://github.com/argon-lab/argon-agents/releases).

## [Unreleased]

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
