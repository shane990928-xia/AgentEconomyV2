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
        atomic_write_json(
            self.root_dir / "snapshots" / f"month_{month:04d}.json",
            snapshot,
        )

    def write_metrics(self, month: int, metrics: dict) -> None:
        atomic_write_json(
            self.root_dir / "metrics" / f"month_{month:04d}.json",
            metrics,
        )
