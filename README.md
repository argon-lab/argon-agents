# argon-agents

[![PyPI](https://img.shields.io/pypi/v/argon-agents?logo=pypi&label=PyPI)](https://pypi.org/project/argon-agents/)
[![CI](https://github.com/argon-lab/argon-agents/actions/workflows/ci.yml/badge.svg)](https://github.com/argon-lab/argon-agents/actions/workflows/ci.yml)

**MongoDB sandboxes for AI agents.** This Python SDK provides the client and
adapters for LangGraph and Mem0.

[Argon](https://github.com/argon-lab/argon) provides **Git for MongoDB**
underneath: branch, time-travel, diff, merge and undo. This package gives
agent frameworks the two things plain MongoDB can't:

1. **A disposable copy of state to work against.** Fork a sandbox with a
   TTL, point the agent at an ordinary connection string, and production
   data stays isolated until you explicitly merge the reviewed changes.
   `merge_apply` updates the Argon branch; writing a reviewed plan back to
   an imported source (including MongoDB Atlas) is a CLI step,
   `argon merge apply <plan-id> --write-back --approve <digest>`, after an
   optional `argon merge check <plan-id>`. The SDK does not wrap it.
2. **An adopt-or-reject story for what the agent did.** Diff the sandbox,
   preview a merge and explicitly apply its reviewed plan, undo supported
   captured ranges within retained history, or let the running API reclaim
   the sandbox after its TTL.

## Install

The SDK requires Argon 2.1.1 or a compatible later release; 2.1.0 has a
shutdown bug. `credential=True` needs 2.10.0, the index report 2.11.0, and
`delete_project` and `list_snapshots` 2.14.0. We recommend
[Argon 2.14.1](https://github.com/argon-lab/argon/blob/v2.14.1/CHANGELOG.md);
from 2.11.1 a refused sandbox request returns 409 or 422 instead of 500.
Release wheels and source archives are also attached to
[GitHub Releases](https://github.com/argon-lab/argon-agents/releases); see the
[changelog](https://github.com/argon-lab/argon-agents/blob/main/CHANGELOG.md).

```bash
python3 -m pip install --upgrade argon-agents
python3 -m pip install --upgrade 'argon-agents[langgraph]'
```

These commands install or upgrade to the latest published SDK from PyPI. The
release workflow verifies the registry and installs its wheel in a fresh
environment before declaring a publication complete. See
[release operations](https://github.com/argon-lab/argon-agents/blob/main/RELEASING.md).

Requires a running [Argon API server](https://github.com/argon-lab/argon),
for example `argon console --no-browser` (port 1818), backed by a MongoDB 6.0,
7.0 or 8.0 replica set. The managed API waits for capture readiness,
synchronizes versioned operations and sweeps expired sandboxes every minute.
Stop native writers before release or discard. There is no hosted service; run
the engine yourself.

## The client

```python
from argon_agents import ArgonClient

argon = ArgonClient("http://localhost:1818")
argon.get_or_create_project("support-bot")

sandbox = argon.create_sandbox("support-bot", ttl_minutes=60, actor="agent:run-42")
db = sandbox.pymongo_database()        # plain pymongo, isolated copy
db.tickets.insert_one({"_id": "t1", "status": "resolved"})

print(sandbox.diff())                  # what the agent changed
plan = argon.merge_preview("support-bot", sandbox.branch)
print(plan)                            # inspect changes and conflicts
# After reviewing this exact plan, explicitly apply it:
# argon.merge_apply(plan["id"])
# Or reject the proposal with sandbox.discard().
```

A sandbox is also a context manager. Leaving the `with` block discards it,
even when the agent raises, so no `try/finally` is needed. Call
`sandbox.keep()` inside the block to keep it instead:

```python
with argon.create_sandbox("support-bot", ttl_minutes=60) as sandbox:
    db = sandbox.pymongo_database()
    run_agent(db)
# discarded here, unless sandbox.keep() was called
```

Only `sandbox.keep()` counts: the block does not see a sandbox kept by branch
name with `argon.keep_sandbox()`, and discards it.

A server that is not running, or that does not answer within the client timeout,
raises `ArgonConnectionError`. It is an `ArgonError` with `status == 0` because no
HTTP answer was read, and its message names the URL it tried, so a bare
`except ArgonError` covers it. A connection error usually means the request was not
sent; a read timeout, or a connection aborted after sending, means it may still
have been applied, so check the result before retrying.

`merge_preview` creates a plan without changing the target branch. Review that
plan before calling `merge_apply(plan["id"])`; a stale plan must be previewed
again. The convenience methods `sandbox.merge()` and `saver.merge()` preview
and apply immediately, with no pause or approval step. Use them only when
that automatic application is intentional in your own workflow.

The actor labels the entire branch/run, not individual MongoDB clients.
Use a separate sandbox for each agent. For a protected API, pass
`ArgonClient(api_url, token=...)`; never give an agent a production service
credential. Inspect `argon.capture_status()` if capture reports degraded.

`ArgonClient()` reads `ARGON_API_URL` and `ARGON_API_TOKEN` from the
environment, so no URL needs to be repeated in scripts:

```bash
export ARGON_API_URL=http://localhost:1818   # argon console's port
export ARGON_API_TOKEN=...                   # only for a protected API
```

```python
argon = ArgonClient()                        # uses both variables
```

Empty environment variables are ignored. The default URL is
`http://localhost:8080`. The client uses the environment token only for
the configured URL (or that default), ignoring trailing slashes. If you
pass a different URL, pass its own `token=` explicitly. Use `token=""` to
skip the environment token even for the configured URL.

From SDK 0.3.0 with Argon 2.10.0 or later, `create_sandbox(...,
credential=True)` and `ArgonCheckpointSaver.from_sandbox(...,
credential=True)` (which needs SDK 0.6.0) return a connection string for a
MongoDB user that can read and write only that sandbox's database. Argon
returns its password once and revokes the user when the sandbox is discarded
or swept. The deployment
must enforce authentication and the engine needs `userAdmin` on the sandbox
databases; otherwise the API refuses the request (HTTP 422 from Argon 2.11.1,
500 before). It is also refused when the engine's own deployment is MongoDB
Atlas, which does not allow `createUser`. An expired sandbox's
credential works until a sweep runs. The Mem0 helper does not take the option
because it runs `collMod`, which that user may not do.

With Argon 2.11.0 or later, a sandbox's checkout also builds the secondary
indexes recorded for its branch. `sandbox.indexes` is the number built and
`sandbox.index_notes` names TTL indexes built without expiry and indexes the
data violates. Older engines report `0` and an empty list. Indexes are not
versioned and a merge does not carry index changes; Atlas Search indexes are
not built in sandboxes.

With the recommended Argon 2.14.1 release, new application collections do
not need a manual `argon collections prepare` step when capture is managed
by the API. The LangGraph and Mem0 adapters also enable
`changeStreamPreAndPostImages` where supported. An update without exact
images or unsupported drop/rename stops capture with an explicit degraded
status. Retention limits history unless pinned.

## Run the complete review workflow

Use a disposable local replica set and the console above. The
[two-agent example](https://github.com/argon-lab/argon-agents/blob/8d0c53270ce705b587a38455179e89bd5a05f34c/examples/two_agent_review.py)
creates a fresh project with one synthetic order. Two agents propose prices
of 44 and 1 from the same pin. Only the first change merges into that
project’s `main`. No model key or external database is needed.

After installing the SDK, download the script into an empty directory,
inspect it and run it there with the same Python environment.

```bash
curl -fLO https://raw.githubusercontent.com/argon-lab/argon-agents/8d0c53270ce705b587a38455179e89bd5a05f34c/examples/two_agent_review.py
ARGON_API_URL=http://localhost:1818 ARGON_API_TOKEN='' python3 two_agent_review.py
```

Expect `reviewed_price: 44`, `conflicts: 1` and `restored_price: 49` after
undo. Each run uses a new project. On success the script discards its
sandboxes and deletes the pin. The project and history remain until you
remove the disposable test environment.

## LangGraph

```python
from argon_agents import ArgonClient, ArgonCheckpointSaver

argon = ArgonClient("http://localhost:1818")
argon.get_or_create_project("support-bot")
saver = ArgonCheckpointSaver.from_sandbox(argon, "support-bot", ttl_minutes=60)

graph = builder.compile(checkpointer=saver)   # any LangGraph graph
graph.invoke(input, {"configurable": {"thread_id": "user-42"}})

plan = argon.merge_preview("support-bot", saver.sandbox.branch)
print(plan)                           # review the checkpoint-store changes
# After review: argon.merge_apply(plan["id"])
# Or saver.discard() to reject, or saver.fork(argon) to try another branch.
```

`ArgonCheckpointSaver` *is* the official `langgraph-checkpoint-mongodb`
saver — same wire format, same semantics — running on an Argon branch.
LangGraph's checkpoint ids give step-level rewind within a thread; Argon
adds branch-level fork/merge/undo/audit across the whole store.

## Mem0

Mem0 speaks MongoDB natively; Argon supplies the versioned sandbox:

**Semantic search requires MongoDB Atlas Search or a compatible Search
deployment.** A plain replica set supports versioned document storage but
does not implement `$vectorSearch`. Argon builds secondary indexes in
sandboxes (2.11.0 and later) but not search indexes, and sandboxes live on the
engine's own deployment, so provision search indexes separately for each
branch.
Configure the LLM/embedder required by Mem0 before running `Memory`.

```python
from argon_agents import ArgonClient, sandboxed_mem0_config
from mem0 import Memory

argon = ArgonClient("http://localhost:1818")
argon.get_or_create_project("support-bot")
config, sandbox = sandboxed_mem0_config(argon, "support-bot")
memory = Memory.from_config({"vector_store": config})

# ... let the agent read/write memories ...
plan = argon.merge_preview("support-bot", sandbox.branch)
print(plan)                           # review the memory changes
# After review: argon.merge_apply(plan["id"])
# Or sandbox.discard(); the running API also sweeps expired sandboxes.
```

## Reproducible evals: dataset pins

A pin is a named, immutable reference to a branch state. While the pin exists,
it protects the history it references from garbage collection and resets.
Deleting the pin removes that protection; keep independent backups for loss
of the underlying deployment. Pin the eval dataset once, then fork a fresh
sandbox from the same retained pin for each run:

```python
argon.create_pin("my-project", "eval-v1", note="golden dataset")

run = argon.sandbox_from_pin("my-project", "eval-v1", ttl_minutes=30)
# ... run the eval against run.connection_string ...
run.discard()          # the pin remains; fork it again while it exists
```

## Managing projects and sandboxes

```python
argon.list_projects()                               # list of project dicts
argon.delete_project("old-project")                 # delete a project (Argon 2.14.0+; irreversible)
argon.list_sandboxes("my-project")                 # list of sandbox dicts
sandbox.extend(30)                                 # TTL becomes 30 minutes from now
sandbox.keep()                                     # remove the TTL; discard it yourself
# Or by branch name: argon.extend_sandbox(project, branch, 30), argon.keep_sandbox(project, branch)
```

To discard a sandbox from a fresh client, pass the branch name from
`list_sandboxes()` to `argon.discard_sandbox(project, branch)`. Check the name:
Argon 2.14.1 and earlier delete any branch except `main` through this call.
Stop native writers before discarding.

`list_sandboxes` omits `connection_string` for a sandbox created with
`credential=True`.

```python
argon.snapshot("my-project", "main")                # snapshot the branch now
argon.list_snapshots("my-project", "main")          # snapshot dicts, newest first
```

`list_snapshots` and `delete_project` need Argon 2.14.0 or later; older
engines answer 404.

## Branches from pins, time travel and merge plans

```python
argon.branch_from_pin("my-project", "eval-v1", "eval-fix")   # branch at the pinned state, no TTL
argon.time_travel_query("my-project", "main")                # {"lsn", "collections": {name: count}}
argon.time_travel_query("my-project", "main", "orders", lsn=120, skip=0, limit=25)
# -> {"lsn", "collection", "total", "documents": [...]}
argon.list_merge_plans("my-project")                         # list of plan dicts
argon.merge_plan(plan_id)                                    # one plan: status, changes, conflicts
```

`skip` and `limit` need a collection. Without `lsn` the parameter is omitted and the server decides; the console always sends one.

## Tests

```bash
pip install -e ".[dev]"
ARGON_REQUIRE_STACK=1 MEM0_TELEMETRY=false pytest
```

CI checks Python 3.10, 3.12 and 3.14 against Argon v2.14.1 and fails if the
stack is unavailable.
The dispatch input `engine_ref` accepts an exact engine commit or release tag;
the resolved SHA is logged. Tests exercise mandatory conflicts, actual undo,
LangGraph invoke/ainvoke and fork isolation, pinned input, and Mem0's real
MongoDB insert/get/update/delete methods. The Mem0 document test bypasses
Atlas index creation only; it does not claim semantic-search coverage on
plain MongoDB.
