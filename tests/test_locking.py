import math
import multiprocessing
import tempfile
import time
import unittest
from pathlib import Path

from agenteconomy_v2.core.locking import FileLock, FileLockTimeout


def _hold_file_lock(lock_path, lock_acquired, release_lock):
    with FileLock(lock_path):
        lock_acquired.set()
        release_lock.wait(timeout=5.0)


class FileLockTest(unittest.TestCase):
    def test_rejects_invalid_timeout_seconds_before_creating_lock_file(self):
        invalid_values = (-1.0, math.nan, math.inf, -math.inf)

        with tempfile.TemporaryDirectory() as temp_dir:
            for index, value in enumerate(invalid_values):
                lock_path = Path(temp_dir) / f"timeout-{index}.lock"

                with self.subTest(timeout_seconds=value):
                    with self.assertRaisesRegex(ValueError, "timeout_seconds"):
                        FileLock(lock_path, timeout_seconds=value)

                    self.assertFalse(lock_path.exists())

    def test_rejects_invalid_poll_seconds_before_creating_lock_file(self):
        invalid_values = (0.0, -1.0, math.nan, math.inf, -math.inf)

        with tempfile.TemporaryDirectory() as temp_dir:
            for index, value in enumerate(invalid_values):
                lock_path = Path(temp_dir) / f"poll-{index}.lock"

                with self.subTest(poll_seconds=value):
                    with self.assertRaisesRegex(ValueError, "poll_seconds"):
                        FileLock(lock_path, poll_seconds=value)

                    self.assertFalse(lock_path.exists())

    def test_lock_file_is_created(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            lock_path = Path(temp_dir) / "run.lock"

            with FileLock(lock_path):
                self.assertTrue(lock_path.exists())

    def test_zero_timeout_acquires_available_lock(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            lock_path = Path(temp_dir) / "run.lock"

            with FileLock(lock_path, timeout_seconds=0):
                self.assertTrue(lock_path.exists())

    def test_zero_timeout_immediately_times_out_when_lock_is_held(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            lock_path = Path(temp_dir) / "run.lock"

            with FileLock(lock_path):
                started_at = time.monotonic()
                with self.assertRaises(FileLockTimeout):
                    with FileLock(lock_path, timeout_seconds=0):
                        pass
                elapsed = time.monotonic() - started_at

            self.assertLess(elapsed, 0.25)

    def test_timeout_when_lock_is_held(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            lock_path = Path(temp_dir) / "run.lock"
            context = multiprocessing.get_context("spawn")
            lock_acquired = context.Event()
            release_lock = context.Event()
            process = context.Process(
                target=_hold_file_lock,
                args=(lock_path, lock_acquired, release_lock),
            )
            process.start()

            try:
                self.assertTrue(
                    lock_acquired.wait(timeout=2.0),
                    "child process did not acquire the lock",
                )
                with self.assertRaises(FileLockTimeout):
                    with FileLock(lock_path, timeout_seconds=0.05, poll_seconds=0.01):
                        pass
            finally:
                release_lock.set()
                process.join(timeout=2.0)
                if process.is_alive():
                    process.terminate()
                    process.join(timeout=2.0)

            self.assertFalse(process.is_alive())
            self.assertEqual(process.exitcode, 0)

    def test_timeout_respects_deadline_when_poll_is_longer(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            lock_path = Path(temp_dir) / "run.lock"
            context = multiprocessing.get_context("spawn")
            lock_acquired = context.Event()
            release_lock = context.Event()
            process = context.Process(
                target=_hold_file_lock,
                args=(lock_path, lock_acquired, release_lock),
            )
            process.start()

            try:
                self.assertTrue(
                    lock_acquired.wait(timeout=2.0),
                    "child process did not acquire the lock",
                )
                started_at = time.monotonic()
                with self.assertRaises(FileLockTimeout):
                    with FileLock(
                        lock_path,
                        timeout_seconds=0.05,
                        poll_seconds=0.50,
                    ):
                        pass
                elapsed = time.monotonic() - started_at
            finally:
                release_lock.set()
                process.join(timeout=2.0)
                if process.is_alive():
                    process.terminate()
                    process.join(timeout=2.0)

            self.assertFalse(process.is_alive())
            self.assertEqual(process.exitcode, 0)
            self.assertLess(elapsed, 0.25)


if __name__ == "__main__":
    unittest.main()
