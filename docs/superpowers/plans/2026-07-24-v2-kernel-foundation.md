# AgentEconomyV2 Kernel Foundation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the minimal AgentEconomyV2 foundation: deterministic run manifests, process-safe file locking, atomic replay storage, typed proposals/events, and a tiny scheduler that can later host labor-market debate protocols.

**Architecture:** The kernel is ledger/replay-first. Policies produce typed proposals, decision protocols may transform multi-agent interactions into proposals, environment modules validate and clear proposals, and replay storage records events/snapshots using atomic writes and file locks.

**Tech Stack:** Python 3.10+, stdlib-only runtime, `unittest` for tests, `fcntl.flock` for POSIX file locks, JSON/JSONL for initial storage.

---

## File Structure

- Create: `pyproject.toml` — package metadata and test command compatibility.
- Create: `README.md` — purpose, first-run commands, concurrency guarantees.
- Create: `agenteconomy_v2/__init__.py` — package version.
- Create: `agenteconomy_v2/core/random.py` — deterministic stream seed derivation.
- Create: `agenteconomy_v2/core/locking.py` — process-safe file lock with timeout.
- Create: `agenteconomy_v2/core/atomic_io.py` — atomic text/JSON writes and locked JSONL append.
- Create: `agenteconomy_v2/core/manifest.py` — run manifest schema and hash helpers.
- Create: `agenteconomy_v2/actions/events.py` — event dataclass and serialization.
- Create: `agenteconomy_v2/actions/proposals.py` — proposal dataclasses and serialization.
- Create: `agenteconomy_v2/entities/base.py` — base entity state container.
- Create: `agenteconomy_v2/policies/base.py` — policy interface.
- Create: `agenteconomy_v2/protocols/base.py` — decision protocol interface.
- Create: `agenteconomy_v2/envs/base.py` — environment module interface.
- Create: `agenteconomy_v2/replay/event_store.py` — run directory, event append, snapshot writes.
- Create: `agenteconomy_v2/scheduler/scheduler.py` — minimal deterministic scheduler.
- Create: `tests/test_random.py` — deterministic seed derivation tests.
- Create: `tests/test_locking.py` — lock exclusivity and timeout tests.
- Create: `tests/test_atomic_io.py` — atomic JSON write and locked append tests.
- Create: `tests/test_event_store.py` — concurrent event append and snapshot tests.
- Create: `tests/test_scheduler.py` — policy/protocol/env flow tests.

---

## Tasks

### Task 1: Repository Skeleton

**Files:**
- Create: `pyproject.toml`
- Create: `README.md`
- Create: `agenteconomy_v2/__init__.py`

- [x] **Step 1: Write package metadata**

```toml
[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[project]
name = "agenteconomy-v2"
version = "0.1.0"
description = "Modular social-economic simulation kernel for AgentEconomyV2"
requires-python = ">=3.10"
dependencies = []

[tool.setuptools.packages.find]
include = ["agenteconomy_v2*"]
```

- [x] **Step 2: Write README**

```markdown
# AgentEconomyV2

AgentEconomyV2 is a modular social-economic simulation kernel.

The bottom layer is built around five guarantees:

1. Policies and decision protocols produce typed proposals.
2. Environment modules own validation, clearing, and state commits.
3. Replay storage records append-only events plus atomic snapshots.
4. File writes are process-safe through lock files and atomic replace.
5. Randomness is derived from named deterministic streams.

Run tests:

```bash
python -m unittest discover -s tests -v
```
```

- [x] **Step 3: Write package init**

```python
__all__ = ["__version__"]

__version__ = "0.1.0"
```

- [x] **Step 4: Verify package imports**

Run: `python -c "import agenteconomy_v2; print(agenteconomy_v2.__version__)"`

Expected output:

```text
0.1.0
```

---

### Task 2: Deterministic Random Streams

**Files:**
- Create: `tests/test_random.py`
- Create: `agenteconomy_v2/core/random.py`
- Create: `agenteconomy_v2/core/__init__.py`

- [x] **Step 1: Write failing tests**

```python
import random
import unittest

from agenteconomy_v2.core.random import SeedManager


class SeedManagerTest(unittest.TestCase):
    def test_same_root_and_stream_produce_same_seed(self):
        first = SeedManager(12345).derive_seed("labor", 1)
        second = SeedManager(12345).derive_seed("labor", 1)
        self.assertEqual(first, second)

    def test_different_streams_produce_different_seed(self):
        manager = SeedManager(12345)
        self.assertNotEqual(
            manager.derive_seed("labor", 1),
            manager.derive_seed("goods", 1),
        )

    def test_random_instances_are_reproducible(self):
        manager = SeedManager(12345)
        first_rng = manager.rng("labor", 1)
        second_rng = manager.rng("labor", 1)
        self.assertIsInstance(first_rng, random.Random)
        self.assertEqual(first_rng.random(), second_rng.random())


if __name__ == "__main__":
    unittest.main()
```

- [x] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_random -v`

Expected: FAIL or ERROR because `agenteconomy_v2.core.random` is not implemented.

- [x] **Step 3: Implement seed manager**

```python
from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass


@dataclass(frozen=True)
class SeedManager:
    root_seed: int

    def derive_seed(self, stream: str, step: int | str = 0) -> int:
        payload = f"{self.root_seed}:{stream}:{step}".encode("utf-8")
        digest = hashlib.blake2b(payload, digest_size=8).digest()
        return int.from_bytes(digest, "big", signed=False)

    def rng(self, stream: str, step: int | str = 0) -> random.Random:
        return random.Random(self.derive_seed(stream, step))
```

- [x] **Step 4: Add core package init**

```python
"""Core kernel utilities."""
```

- [x] **Step 5: Run test to verify it passes**

Run: `python -m unittest tests.test_random -v`

Expected: PASS.

---

### Task 3: File Locking

**Files:**
- Create: `tests/test_locking.py`
- Create: `agenteconomy_v2/core/locking.py`

- [x] **Step 1: Write failing tests**

```python
import tempfile
import unittest
from pathlib import Path

from agenteconomy_v2.core.locking import FileLock, FileLockTimeout


class FileLockTest(unittest.TestCase):
    def test_lock_file_is_created(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            lock_path = Path(temp_dir) / "run.lock"
            with FileLock(lock_path):
                self.assertTrue(lock_path.exists())

    def test_timeout_when_lock_is_held(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            lock_path = Path(temp_dir) / "run.lock"
            with FileLock(lock_path):
                with self.assertRaises(FileLockTimeout):
                    with FileLock(lock_path, timeout_seconds=0.05, poll_seconds=0.01):
                        pass


if __name__ == "__main__":
    unittest.main()
```

- [x] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_locking -v`

Expected: FAIL or ERROR because `FileLock` is not implemented.

- [x] **Step 3: Implement POSIX lock**

```python
from __future__ import annotations

import fcntl
import time
from pathlib import Path
from types import TracebackType


class FileLockTimeout(TimeoutError):
    pass


class FileLock:
    def __init__(
        self,
        path: str | Path,
        timeout_seconds: float = 10.0,
        poll_seconds: float = 0.05,
    ) -> None:
        self.path = Path(path)
        self.timeout_seconds = timeout_seconds
        self.poll_seconds = poll_seconds
        self._handle = None

    def __enter__(self) -> "FileLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._handle = self.path.open("a+")
        deadline = time.monotonic() + self.timeout_seconds
        while True:
            try:
                fcntl.flock(self._handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except BlockingIOError as exc:
                if time.monotonic() >= deadline:
                    self._handle.close()
                    self._handle = None
                    raise FileLockTimeout(f"timed out acquiring lock: {self.path}") from exc
                time.sleep(self.poll_seconds)

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if self._handle is None:
            return
        fcntl.flock(self._handle.fileno(), fcntl.LOCK_UN)
        self._handle.close()
        self._handle = None
```

- [x] **Step 4: Run test to verify it passes**

Run: `python -m unittest tests.test_locking -v`

Expected: PASS.

---

### Task 4: Atomic IO

**Files:**
- Create: `tests/test_atomic_io.py`
- Create: `agenteconomy_v2/core/atomic_io.py`

- [x] **Step 1: Write failing tests**

```python
import json
import tempfile
import unittest
from pathlib import Path

from agenteconomy_v2.core.atomic_io import atomic_write_json, append_jsonl_locked


class AtomicIOTest(unittest.TestCase):
    def test_atomic_write_json_creates_parent_and_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "nested" / "snapshot.json"
            atomic_write_json(path, {"month": 1, "gdp": 10.5})
            self.assertEqual(json.loads(path.read_text()), {"gdp": 10.5, "month": 1})

    def test_append_jsonl_locked_appends_records(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "events.jsonl"
            lock_path = Path(temp_dir) / "events.lock"
            append_jsonl_locked(path, {"event_id": "e1"}, lock_path)
            append_jsonl_locked(path, {"event_id": "e2"}, lock_path)
            rows = [json.loads(line) for line in path.read_text().splitlines()]
            self.assertEqual(rows, [{"event_id": "e1"}, {"event_id": "e2"}])


if __name__ == "__main__":
    unittest.main()
```

- [x] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_atomic_io -v`

Expected: FAIL or ERROR because `atomic_io` is not implemented.

- [x] **Step 3: Implement atomic JSON and locked append**

```python
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from agenteconomy_v2.core.locking import FileLock


def atomic_write_text(path: str | Path, text: str) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w",
        encoding="utf-8",
        dir=str(target.parent),
        delete=False,
    ) as temp_file:
        temp_file.write(text)
        temp_file.flush()
        os.fsync(temp_file.fileno())
        temp_path = Path(temp_file.name)
    os.replace(temp_path, target)


def atomic_write_json(path: str | Path, payload: dict[str, Any]) -> None:
    atomic_write_text(
        path,
        json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
    )


def append_jsonl_locked(
    path: str | Path,
    payload: dict[str, Any],
    lock_path: str | Path,
) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n"
    with FileLock(lock_path):
        with target.open("a", encoding="utf-8") as handle:
            handle.write(line)
            handle.flush()
            os.fsync(handle.fileno())
```

- [x] **Step 4: Run test to verify it passes**

Run: `python -m unittest tests.test_atomic_io -v`

Expected: PASS.

---

### Task 5: Events, Proposals, Manifest

**Files:**
- Create: `tests/test_event_store.py`
- Create: `agenteconomy_v2/actions/__init__.py`
- Create: `agenteconomy_v2/actions/events.py`
- Create: `agenteconomy_v2/actions/proposals.py`
- Create: `agenteconomy_v2/core/manifest.py`
- Create: `agenteconomy_v2/replay/__init__.py`
- Create: `agenteconomy_v2/replay/event_store.py`

- [x] **Step 1: Write failing tests**

```python
import json
import tempfile
import unittest
from pathlib import Path

from agenteconomy_v2.actions.events import Event
from agenteconomy_v2.actions.proposals import ActionProposal
from agenteconomy_v2.core.manifest import RunManifest
from agenteconomy_v2.replay.event_store import EventStore


class EventStoreTest(unittest.TestCase):
    def test_manifest_is_written_atomically(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            manifest = RunManifest(run_id="r1", root_seed=12345, experiment_hash="abc")
            store = EventStore(Path(temp_dir))
            store.write_manifest(manifest)
            data = json.loads((Path(temp_dir) / "manifest.json").read_text())
            self.assertEqual(data["run_id"], "r1")
            self.assertEqual(data["root_seed"], 12345)

    def test_event_append_uses_month_partition(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            store = EventStore(Path(temp_dir))
            store.append_event(Event(event_id="e1", month=1, event_type="wage_payment", payload={"amount": 12}))
            path = Path(temp_dir) / "events" / "month_0001.jsonl"
            rows = [json.loads(line) for line in path.read_text().splitlines()]
            self.assertEqual(rows[0]["event_id"], "e1")
            self.assertEqual(rows[0]["payload"]["amount"], 12)

    def test_snapshot_write_replaces_existing_snapshot(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            store = EventStore(Path(temp_dir))
            store.write_snapshot(1, {"gdp": 1})
            store.write_snapshot(1, {"gdp": 2})
            path = Path(temp_dir) / "snapshots" / "month_0001.json"
            self.assertEqual(json.loads(path.read_text()), {"gdp": 2})

    def test_action_proposal_round_trip(self):
        proposal = ActionProposal(
            proposal_id="p1",
            month=1,
            actor_id="household_1",
            action_type="consumption",
            payload={"budget": 100},
        )
        self.assertEqual(ActionProposal.from_dict(proposal.to_dict()), proposal)


if __name__ == "__main__":
    unittest.main()
```

- [x] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_event_store -v`

Expected: FAIL or ERROR because event/proposal/store classes are not implemented.

- [x] **Step 3: Implement actions and manifest**

```python
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class Event:
    event_id: str
    month: int
    event_type: str
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Event":
        return cls(
            event_id=str(data["event_id"]),
            month=int(data["month"]),
            event_type=str(data["event_type"]),
            payload=dict(data.get("payload", {})),
        )
```

```python
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class ActionProposal:
    proposal_id: str
    month: int
    actor_id: str
    action_type: str
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ActionProposal":
        return cls(
            proposal_id=str(data["proposal_id"]),
            month=int(data["month"]),
            actor_id=str(data["actor_id"]),
            action_type=str(data["action_type"]),
            payload=dict(data.get("payload", {})),
        )
```

```python
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class RunManifest:
    run_id: str
    root_seed: int
    experiment_hash: str
    code_hash: str = "unknown"
    data_hash: str = "unknown"
    policy_hash: str = "unknown"
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def content_hash(self) -> str:
        text = json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True)
        return hashlib.sha256(text.encode("utf-8")).hexdigest()
```

- [x] **Step 4: Implement event store**

```python
from __future__ import annotations

from pathlib import Path

from agenteconomy_v2.actions.events import Event
from agenteconomy_v2.core.atomic_io import append_jsonl_locked, atomic_write_json
from agenteconomy_v2.core.manifest import RunManifest


class EventStore:
    def __init__(self, root_dir: str | Path) -> None:
        self.root_dir = Path(root_dir)

    def write_manifest(self, manifest: RunManifest) -> None:
        atomic_write_json(self.root_dir / "manifest.json", manifest.to_dict())

    def append_event(self, event: Event) -> None:
        month_name = f"month_{event.month:04d}.jsonl"
        append_jsonl_locked(
            self.root_dir / "events" / month_name,
            event.to_dict(),
            self.root_dir / "locks" / f"{month_name}.lock",
        )

    def write_snapshot(self, month: int, snapshot: dict) -> None:
        atomic_write_json(self.root_dir / "snapshots" / f"month_{month:04d}.json", snapshot)
```

- [x] **Step 5: Add package init files**

```python
"""Action schemas."""
```

```python
"""Replay storage."""
```

- [x] **Step 6: Run test to verify it passes**

Run: `python -m unittest tests.test_event_store -v`

Expected: PASS.

---

### Task 6: Scheduler Interfaces

**Files:**
- Create: `tests/test_scheduler.py`
- Create: `agenteconomy_v2/entities/__init__.py`
- Create: `agenteconomy_v2/entities/base.py`
- Create: `agenteconomy_v2/policies/__init__.py`
- Create: `agenteconomy_v2/policies/base.py`
- Create: `agenteconomy_v2/protocols/__init__.py`
- Create: `agenteconomy_v2/protocols/base.py`
- Create: `agenteconomy_v2/envs/__init__.py`
- Create: `agenteconomy_v2/envs/base.py`
- Create: `agenteconomy_v2/scheduler/__init__.py`
- Create: `agenteconomy_v2/scheduler/scheduler.py`

- [x] **Step 1: Write failing scheduler flow test**

```python
import tempfile
import unittest
from pathlib import Path

from agenteconomy_v2.actions.events import Event
from agenteconomy_v2.actions.proposals import ActionProposal
from agenteconomy_v2.entities.base import Entity
from agenteconomy_v2.envs.base import ClearingResult, EnvModule
from agenteconomy_v2.policies.base import Policy
from agenteconomy_v2.protocols.base import DecisionProtocol
from agenteconomy_v2.replay.event_store import EventStore
from agenteconomy_v2.scheduler.scheduler import Scheduler


class FixedPolicy(Policy):
    def decide(self, entity, context):
        return [
            ActionProposal(
                proposal_id=f"p-{entity.entity_id}",
                month=context["month"],
                actor_id=entity.entity_id,
                action_type="test_action",
                payload={"value": 1},
            )
        ]


class PassThroughProtocol(DecisionProtocol):
    def run(self, proposals, context):
        return proposals


class CountingEnv(EnvModule):
    def clear(self, proposals, context):
        events = [
            Event(
                event_id=f"e-{proposal.proposal_id}",
                month=context["month"],
                event_type="accepted",
                payload={"actor_id": proposal.actor_id},
            )
            for proposal in proposals
        ]
        return ClearingResult(events=events, snapshot_delta={"accepted": len(events)})


class SchedulerTest(unittest.TestCase):
    def test_scheduler_records_events_and_snapshot(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            scheduler = Scheduler(
                entities=[Entity(entity_id="h1", entity_type="household", state={})],
                policies=[FixedPolicy()],
                protocols=[PassThroughProtocol()],
                env_modules=[CountingEnv()],
                event_store=EventStore(Path(temp_dir)),
            )
            result = scheduler.step(month=1)
            self.assertEqual(result.snapshot["accepted"], 1)
            self.assertTrue((Path(temp_dir) / "events" / "month_0001.jsonl").exists())
            self.assertTrue((Path(temp_dir) / "snapshots" / "month_0001.json").exists())


if __name__ == "__main__":
    unittest.main()
```

- [x] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_scheduler -v`

Expected: FAIL or ERROR because scheduler interfaces are not implemented.

- [x] **Step 3: Implement entity and interfaces**

```python
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Entity:
    entity_id: str
    entity_type: str
    state: dict[str, Any] = field(default_factory=dict)
```

```python
from __future__ import annotations

from abc import ABC, abstractmethod


class Policy(ABC):
    @abstractmethod
    def decide(self, entity, context):
        raise NotImplementedError
```

```python
from __future__ import annotations

from abc import ABC, abstractmethod


class DecisionProtocol(ABC):
    @abstractmethod
    def run(self, proposals, context):
        raise NotImplementedError
```

```python
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from agenteconomy_v2.actions.events import Event


@dataclass
class ClearingResult:
    events: list[Event] = field(default_factory=list)
    snapshot_delta: dict = field(default_factory=dict)


class EnvModule(ABC):
    @abstractmethod
    def clear(self, proposals, context) -> ClearingResult:
        raise NotImplementedError
```

- [x] **Step 4: Implement scheduler**

```python
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class StepResult:
    snapshot: dict


class Scheduler:
    def __init__(self, entities, policies, protocols, env_modules, event_store) -> None:
        self.entities = list(entities)
        self.policies = list(policies)
        self.protocols = list(protocols)
        self.env_modules = list(env_modules)
        self.event_store = event_store

    def step(self, month: int) -> StepResult:
        context = {"month": month}
        proposals = []
        for entity in self.entities:
            for policy in self.policies:
                proposals.extend(policy.decide(entity, context))

        for protocol in self.protocols:
            proposals = list(protocol.run(proposals, context))

        snapshot = {}
        for module in self.env_modules:
            result = module.clear(proposals, context)
            for event in result.events:
                self.event_store.append_event(event)
            snapshot.update(result.snapshot_delta)

        self.event_store.write_snapshot(month, snapshot)
        return StepResult(snapshot=snapshot)
```

- [x] **Step 5: Add package init files**

```python
"""Entity schemas."""
```

```python
"""Policy interfaces."""
```

```python
"""Decision protocol interfaces."""
```

```python
"""Environment module interfaces."""
```

```python
"""Simulation scheduler."""
```

- [x] **Step 6: Run test to verify it passes**

Run: `python -m unittest tests.test_scheduler -v`

Expected: PASS.

---

### Task 7: Full Verification

**Files:**
- No new files.

- [x] **Step 1: Run all tests**

Run: `python -m unittest discover -s tests -v`

Expected: all tests PASS.

- [x] **Step 2: Verify import from repo root**

Run: `python -c "from agenteconomy_v2.scheduler.scheduler import Scheduler; print(Scheduler.__name__)"`

Expected output:

```text
Scheduler
```

- [ ] **Step 3: Review git status**

Run: `git status --short`

Expected: only planned new files are listed.

---

## Self-Review

- Spec coverage: The plan covers the required bottom layer: deterministic randomness, file locks, atomic writes, replay store, proposal/event schemas, policy/protocol/env separation, and a minimal scheduler.
- Placeholder scan: The plan intentionally contains no unresolved placeholders, no vague “add tests later” steps, and no unspecified edge handling.
- Type consistency: `ActionProposal`, `Event`, `RunManifest`, `EventStore`, `Policy`, `DecisionProtocol`, `EnvModule`, and `Scheduler` names are consistent across tasks.
- Scope control: This plan does not implement economic markets, synthetic population generation, LLM calls, or debate behavior. It only creates the kernel needed to plug them in safely; typed ID normalization is deferred to the later `EntityRegistry`/Phase 1 specification.
