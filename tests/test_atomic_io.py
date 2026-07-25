import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agenteconomy_v2.core.atomic_io import (
    append_jsonl_locked,
    atomic_write_json,
    atomic_write_text,
)


class AtomicIOTest(unittest.TestCase):
    def test_atomic_write_text_removes_temp_file_when_fsync_fails(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            parent = Path(temp_dir) / "nested"
            path = parent / "snapshot.json"

            with patch(
                "agenteconomy_v2.core.atomic_io.os.fsync",
                side_effect=OSError("fsync failed"),
            ):
                with self.assertRaisesRegex(OSError, "fsync failed"):
                    atomic_write_text(path, "contents")

            self.assertFalse(path.exists())
            self.assertEqual(list(parent.iterdir()), [])

    def test_atomic_write_text_preserves_fsync_error_when_cleanup_fails(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "snapshot.json"

            with (
                patch(
                    "agenteconomy_v2.core.atomic_io.os.fsync",
                    side_effect=OSError("fsync failed"),
                ),
                patch.object(Path, "unlink", side_effect=OSError("unlink failed")),
            ):
                with self.assertRaisesRegex(OSError, "^fsync failed$"):
                    atomic_write_text(path, "contents")

            self.assertFalse(path.exists())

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

    def test_atomic_write_json_rejects_nonfinite_numbers_without_creating_file(self):
        nonfinite_values = {
            "nan": float("nan"),
            "positive_infinity": float("inf"),
            "negative_infinity": float("-inf"),
        }

        with tempfile.TemporaryDirectory() as temp_dir:
            for name, value in nonfinite_values.items():
                with self.subTest(value=name):
                    path = Path(temp_dir) / f"{name}.json"

                    with self.assertRaises(ValueError):
                        atomic_write_json(path, {"value": value})

                    self.assertFalse(path.exists())

    def test_append_jsonl_locked_rejects_nonfinite_numbers_without_creating_file(self):
        nonfinite_values = {
            "nan": float("nan"),
            "positive_infinity": float("inf"),
            "negative_infinity": float("-inf"),
        }

        with tempfile.TemporaryDirectory() as temp_dir:
            for name, value in nonfinite_values.items():
                with self.subTest(value=name):
                    parent = Path(temp_dir) / name / "nested"
                    path = parent / "events.jsonl"
                    lock_path = Path(temp_dir) / f"{name}.lock"

                    with self.assertRaises(ValueError):
                        append_jsonl_locked(path, {"value": value}, lock_path)

                    self.assertFalse(path.exists())
                    self.assertFalse(parent.exists())


if __name__ == "__main__":
    unittest.main()
