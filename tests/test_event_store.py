import json
import multiprocessing
import tempfile
import unittest
from pathlib import Path

from agenteconomy_v2.actions.events import Event
from agenteconomy_v2.actions.proposals import ActionProposal
from agenteconomy_v2.core.manifest import RunManifest
from agenteconomy_v2.replay.event_store import EventStore


def _append_events(root_dir: str, worker_id: int, count: int) -> None:
    store = EventStore(Path(root_dir))
    for index in range(count):
        store.append_event(
            Event(
                event_id=f"worker-{worker_id}-{index}",
                month=1,
                event_type="concurrent_append",
                payload={"worker_id": worker_id, "index": index},
            )
        )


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

            store.append_event(
                Event(
                    event_id="e1",
                    month=1,
                    event_type="wage_payment",
                    payload={"amount": 12},
                )
            )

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

    def test_concurrent_event_append_keeps_all_records(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            process_count = 4
            events_per_process = 20
            processes = [
                multiprocessing.Process(
                    target=_append_events,
                    args=(temp_dir, worker_id, events_per_process),
                )
                for worker_id in range(process_count)
            ]

            try:
                for process in processes:
                    process.start()
                for process in processes:
                    process.join(timeout=5)

                self.assertTrue(all(process.exitcode == 0 for process in processes))
                path = Path(temp_dir) / "events" / "month_0001.jsonl"
                rows = [json.loads(line) for line in path.read_text().splitlines()]
                event_ids = {row["event_id"] for row in rows}
                self.assertEqual(len(rows), process_count * events_per_process)
                self.assertEqual(len(event_ids), process_count * events_per_process)
            finally:
                for process in processes:
                    if process.is_alive():
                        process.terminate()
                for process in processes:
                    if process.pid is not None:
                        process.join()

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
