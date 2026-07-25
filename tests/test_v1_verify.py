import errno
import hashlib
import importlib
import inspect
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import FrozenInstanceError, fields, is_dataclass
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from agenteconomy_v2 import baselines
from agenteconomy_v2.baselines import (
    DeclaredFile,
    V1BaselineManifest,
    VerificationIssue,
    VerificationResult,
    verify_analysis_root,
    verify_artifact_root,
)
from agenteconomy_v2.baselines import v1_verify


REPO_ROOT = Path(__file__).parents[1]
BASELINE_PATH = REPO_ROOT / "v1_regression_baseline" / "manifest.json"


class V1VerificationPublicApiTest(unittest.TestCase):
    def test_exports_verification_api(self):
        for name in (
            "VerificationIssue",
            "VerificationResult",
            "verify_artifact_root",
            "verify_analysis_root",
        ):
            with self.subTest(name=name):
                self.assertTrue(hasattr(baselines, name))


class V1VerificationValueObjectTest(unittest.TestCase):
    def test_value_objects_are_frozen_dataclasses_with_stable_fields(self):
        expected_fields = {
            VerificationIssue: (
                "code",
                "path",
                "operation",
                "error_kind",
                "expected_size_bytes",
                "actual_size_bytes",
                "expected_sha256",
                "actual_sha256",
            ),
            VerificationResult: (
                "declared_count",
                "checked_count",
                "matching_count",
                "issues",
            ),
        }
        for value_type, expected in expected_fields.items():
            with self.subTest(value_type=value_type.__name__):
                self.assertTrue(is_dataclass(value_type))
                self.assertTrue(value_type.__dataclass_params__.frozen)
                self.assertEqual(tuple(field.name for field in fields(value_type)), expected)

    def test_value_objects_are_immutable(self):
        issue = VerificationIssue(code="missing_file", path="fixture/file.bin")
        result = VerificationResult(1, 0, 0, (issue,))

        with self.assertRaises(FrozenInstanceError):
            issue.code = "read_error"
        with self.assertRaises(FrozenInstanceError):
            result.checked_count = 1

    def test_serialization_and_ok_have_stable_shapes(self):
        issue = VerificationIssue(
            code="size_mismatch",
            path="fixture/file.bin",
            expected_size_bytes=10,
            actual_size_bytes=9,
        )
        result = VerificationResult(1, 1, 0, (issue,))

        self.assertTrue(hasattr(issue, "to_dict"))
        self.assertEqual(
            issue.to_dict(),
            {
                "code": "size_mismatch",
                "path": "fixture/file.bin",
                "expected_size_bytes": 10,
                "actual_size_bytes": 9,
            },
        )
        self.assertTrue(hasattr(result, "ok"))
        self.assertFalse(result.ok)
        self.assertEqual(
            result.to_dict(),
            {
                "declared_count": 1,
                "checked_count": 1,
                "matching_count": 0,
                "issues": [issue.to_dict()],
            },
        )
        self.assertEqual(set(result.to_dict()), {
            "declared_count",
            "checked_count",
            "matching_count",
            "issues",
        })

    def test_ok_requires_no_issues_and_equal_counts(self):
        matching = VerificationResult(1, 1, 1, ())
        self.assertTrue(hasattr(matching, "ok"))
        self.assertTrue(matching.ok)
        self.assertFalse(
            VerificationResult(
                1,
                1,
                1,
                (VerificationIssue("missing_file", "fixture/file.bin"),),
            ).ok
        )

    def test_result_rejects_invalid_count_ordering(self):
        for counts in ((-1, 0, 0), (0, 1, 0), (1, -1, 0), (1, 0, 1)):
            with self.subTest(counts=counts), self.assertRaises(ValueError):
                VerificationResult(*counts, ())

    def test_result_rejects_bool_and_float_counts(self):
        for field_index in range(3):
            for invalid_count in (True, 1.0):
                counts = [1, 1, 1]
                counts[field_index] = invalid_count
                with (
                    self.subTest(
                        field_index=field_index,
                        invalid_count=invalid_count,
                    ),
                    self.assertRaises(ValueError),
                ):
                    VerificationResult(*counts, ())

    def test_result_requires_exact_tuple_issues(self):
        class TupleSubclass(tuple):
            pass

        issue = VerificationIssue("missing_file", "fixture/file.bin")
        for issues in ([issue], TupleSubclass((issue,))):
            with self.subTest(issues_type=type(issues)), self.assertRaises(ValueError):
                VerificationResult(1, 0, 0, issues)

    def test_result_requires_verification_issue_elements(self):
        for invalid_issue in (None, object(), "missing_file"):
            with self.subTest(invalid_issue=invalid_issue), self.assertRaises(ValueError):
                VerificationResult(1, 0, 0, (invalid_issue,))


class V1VerificationIssuePublicConstructionTest(unittest.TestCase):
    def test_rejects_unknown_code(self):
        with self.assertRaises(ValueError):
            VerificationIssue("unknown", "fixture/file.bin")

    def test_enforces_root_and_file_path_tags(self):
        file_codes = (
            "path_escape",
            "missing_file",
            "not_regular_file",
            "file_changed_during_read",
            "size_mismatch",
            "hash_mismatch",
        )
        for code in ("root_missing", "root_not_directory"):
            with self.subTest(code=code), self.assertRaises(ValueError):
                VerificationIssue(code, "fixture/file.bin")
        for code in file_codes:
            details = {}
            if code == "size_mismatch":
                details = {"expected_size_bytes": 1, "actual_size_bytes": 0}
            elif code == "hash_mismatch":
                details = {
                    "expected_sha256": "a" * 64,
                    "actual_sha256": "b" * 64,
                }
            with self.subTest(code=code), self.assertRaises(ValueError):
                VerificationIssue(code, None, **details)

    def test_rejects_invalid_file_paths(self):
        invalid_paths = (
            "",
            "/absolute/file.bin",
            "fixture\\file.bin",
            "fixture//file.bin",
            "fixture/./file.bin",
            "fixture/../file.bin",
            ".",
            "..",
            1,
        )
        for path in invalid_paths:
            with self.subTest(path=path), self.assertRaises(ValueError):
                VerificationIssue("missing_file", path)

    def test_read_error_accepts_root_or_valid_file_path(self):
        for path in (None, "fixture/file.bin"):
            with self.subTest(path=path):
                issue = VerificationIssue(
                    "read_error",
                    path,
                    operation="read",
                    error_kind="permission_denied",
                )
                self.assertEqual(issue.path, path)

    def test_rejects_missing_or_wrong_tag_details(self):
        invalid = (
            ("root_missing", None, {"operation": "read"}),
            ("read_error", None, {}),
            ("read_error", None, {"operation": "read"}),
            (
                "read_error",
                None,
                {
                    "operation": "read",
                    "error_kind": "OSError",
                    "actual_size_bytes": 1,
                },
            ),
            ("size_mismatch", "fixture/file.bin", {"expected_size_bytes": 1}),
            (
                "size_mismatch",
                "fixture/file.bin",
                {
                    "expected_size_bytes": 1,
                    "actual_size_bytes": 0,
                    "actual_sha256": "a" * 64,
                },
            ),
            ("hash_mismatch", "fixture/file.bin", {"expected_sha256": "a" * 64}),
            (
                "hash_mismatch",
                "fixture/file.bin",
                {
                    "expected_sha256": "a" * 64,
                    "actual_sha256": "b" * 64,
                    "actual_size_bytes": 1,
                },
            ),
        )
        for code, path, details in invalid:
            with self.subTest(code=code, details=details), self.assertRaises(ValueError):
                VerificationIssue(code, path, **details)

    def test_rejects_invalid_read_error_detail_types(self):
        invalid = (
            ("", "io_error"),
            ("read", ""),
            (1, "io_error"),
            ("read", 1),
            ([], "io_error"),
            ("read", []),
            ("resolve", "io_error"),
            ("read", "OSError"),
        )
        for operation, error_kind in invalid:
            with (
                self.subTest(operation=operation, error_kind=error_kind),
                self.assertRaises(ValueError),
            ):
                VerificationIssue(
                    "read_error",
                    None,
                    operation=operation,
                    error_kind=error_kind,
                )

    def test_rejects_bool_negative_or_non_integer_sizes(self):
        invalid_sizes = (True, False, -1, 1.0, "1")
        for field_name in ("expected_size_bytes", "actual_size_bytes"):
            for invalid_size in invalid_sizes:
                details = {"expected_size_bytes": 1, "actual_size_bytes": 0}
                details[field_name] = invalid_size
                with (
                    self.subTest(field_name=field_name, invalid_size=invalid_size),
                    self.assertRaises(ValueError),
                ):
                    VerificationIssue("size_mismatch", "fixture/file.bin", **details)

    def test_rejects_invalid_sha256_details(self):
        invalid_hashes = (
            "a" * 63,
            "a" * 65,
            "A" * 64,
            "g" * 64,
            1,
        )
        for field_name in ("expected_sha256", "actual_sha256"):
            for invalid_hash in invalid_hashes:
                details = {
                    "expected_sha256": "a" * 64,
                    "actual_sha256": "b" * 64,
                }
                details[field_name] = invalid_hash
                with (
                    self.subTest(field_name=field_name, invalid_hash=invalid_hash),
                    self.assertRaises(ValueError),
                ):
                    VerificationIssue("hash_mismatch", "fixture/file.bin", **details)


class V1VerificationIssueFactoryTest(unittest.TestCase):
    def test_issue_code_ranks_are_closed_and_stable(self):
        self.assertEqual(
            getattr(v1_verify, "ISSUE_CODE_RANK", None),
            {
                "root_missing": 0,
                "root_not_directory": 1,
                "path_escape": 2,
                "missing_file": 3,
                "not_regular_file": 4,
                "read_error": 5,
                "file_changed_during_read": 6,
                "size_mismatch": 7,
                "hash_mismatch": 8,
            },
        )

    def test_factory_constructs_only_tag_appropriate_details(self):
        factory = getattr(v1_verify, "_make_issue", None)
        self.assertTrue(callable(factory))

        self.assertEqual(
            factory("root_missing", None).to_dict(),
            {"code": "root_missing", "path": None},
        )
        self.assertEqual(
            factory(
                "read_error",
                "fixture/file.bin",
                operation="read",
                error_kind="permission_denied",
            ).to_dict(),
            {
                "code": "read_error",
                "path": "fixture/file.bin",
                "operation": "read",
                "error_kind": "permission_denied",
            },
        )
        self.assertEqual(
            factory(
                "size_mismatch",
                "fixture/file.bin",
                expected_size_bytes=10,
                actual_size_bytes=9,
            ).to_dict(),
            {
                "code": "size_mismatch",
                "path": "fixture/file.bin",
                "expected_size_bytes": 10,
                "actual_size_bytes": 9,
            },
        )
        self.assertEqual(
            factory(
                "hash_mismatch",
                "fixture/file.bin",
                expected_sha256="a" * 64,
                actual_sha256="b" * 64,
            ).to_dict(),
            {
                "code": "hash_mismatch",
                "path": "fixture/file.bin",
                "expected_sha256": "a" * 64,
                "actual_sha256": "b" * 64,
            },
        )

    def test_factory_rejects_unknown_code_and_wrong_or_incomplete_details(self):
        factory = getattr(v1_verify, "_make_issue", None)
        self.assertTrue(callable(factory))
        invalid = (
            ("unknown", {}),
            ("missing_file", {"operation": "read"}),
            ("read_error", {}),
            ("read_error", {"operation": "read"}),
            (
                "read_error",
                {
                    "operation": "read",
                    "error_kind": "io_error",
                    "actual_size_bytes": 1,
                },
            ),
            ("size_mismatch", {"expected_size_bytes": 1}),
            (
                "size_mismatch",
                {
                    "expected_size_bytes": 1,
                    "actual_size_bytes": 0,
                    "actual_sha256": "a" * 64,
                },
            ),
            ("hash_mismatch", {"expected_sha256": "a" * 64}),
            (
                "hash_mismatch",
                {
                    "expected_sha256": "a" * 64,
                    "actual_sha256": "b" * 64,
                    "actual_size_bytes": 1,
                },
            ),
        )
        for code, details in invalid:
            with self.subTest(code=code, details=details), self.assertRaises(ValueError):
                factory(code, "fixture/file.bin", **details)

    def test_result_sorts_deliberately_unordered_multi_file_issues(self):
        issues = [
            v1_verify._make_issue("missing_file", "z/file.bin"),
            v1_verify._make_issue(
                "hash_mismatch",
                "a/file.bin",
                expected_sha256="a" * 64,
                actual_sha256="b" * 64,
            ),
            v1_verify._make_issue(
                "read_error",
                None,
                operation="stat_root",
                error_kind="io_error",
            ),
            v1_verify._make_issue(
                "size_mismatch",
                "a/file.bin",
                expected_size_bytes=2,
                actual_size_bytes=1,
            ),
            v1_verify._make_issue("path_escape", "m/file.bin"),
        ]

        result = v1_verify._result(3, 1, 0, issues)

        self.assertEqual(
            [(issue.path, issue.code) for issue in result.issues],
            [
                (None, "read_error"),
                ("a/file.bin", "size_mismatch"),
                ("a/file.bin", "hash_mismatch"),
                ("m/file.bin", "path_escape"),
                ("z/file.bin", "missing_file"),
            ],
        )

    def test_read_error_operation_and_error_kind_enums_are_closed(self):
        operations = (
            "resolve_root",
            "stat_root",
            "resolve_path",
            "stat_before",
            "open",
            "read",
            "stat_after",
        )
        error_kinds = ("permission_denied", "symlink_loop", "io_error")

        for operation in operations:
            for error_kind in error_kinds:
                with self.subTest(operation=operation, error_kind=error_kind):
                    issue = VerificationIssue(
                        "read_error",
                        None,
                        operation=operation,
                        error_kind=error_kind,
                    )
                    self.assertEqual(issue.operation, operation)
                    self.assertEqual(issue.error_kind, error_kind)

        for operation, error_kind in (
            ("resolve", "io_error"),
            ("stat", "io_error"),
            ("read", "PermissionError"),
            ("read", "OSError"),
            ("other", "other"),
        ):
            with (
                self.subTest(operation=operation, error_kind=error_kind),
                self.assertRaises(ValueError),
            ):
                v1_verify._make_issue(
                    "read_error",
                    None,
                    operation=operation,
                    error_kind=error_kind,
                )

    def test_error_kind_maps_errno_without_exposing_exception_details(self):
        secret = "/absolute/secret/root"
        cases = (
            (PermissionError(errno.EACCES, secret), "permission_denied"),
            (OSError(errno.EPERM, secret), "permission_denied"),
            (OSError(errno.ELOOP, secret), "symlink_loop"),
            (OSError(errno.EIO, secret), "io_error"),
            (RuntimeError(secret), "symlink_loop"),
            (ValueError(secret), "io_error"),
        )
        for error, expected in cases:
            with self.subTest(error=type(error).__name__):
                self.assertEqual(v1_verify._error_kind(error), expected)

    def test_fingerprint_is_frozen_and_uses_stable_stat_fields(self):
        stat_result = SimpleNamespace(
            st_dev=11,
            st_ino=22,
            st_mode=stat.S_IFREG | 0o640,
            st_size=33,
            st_mtime_ns=44,
            st_ctime_ns=55,
        )

        fingerprint = v1_verify._Fingerprint.from_stat(stat_result)

        self.assertTrue(is_dataclass(v1_verify._Fingerprint))
        self.assertTrue(v1_verify._Fingerprint.__dataclass_params__.frozen)
        self.assertEqual(
            fingerprint,
            v1_verify._Fingerprint(11, 22, stat.S_IFREG, 33, 44, 55),
        )


class V1FileVerificationTest(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.temporary_path = Path(self.temporary_directory.name)
        self.root = self.temporary_path / "artifacts"
        self.root.mkdir()
        self.contents = b"frozen fixture contents\n"
        self.declared = DeclaredFile(
            path="fixture/file.bin",
            size_bytes=len(self.contents),
            sha256=hashlib.sha256(self.contents).hexdigest(),
        )
        self.manifest = V1BaselineManifest(
            data={"baseline_id": "fixture"},
            artifact_files=(self.declared,),
            analysis_files=(),
        )
        self.file = self.root / self.declared.path
        self.file.parent.mkdir()
        self.file.write_bytes(self.contents)

    def verify_artifacts(self, root=None):
        try:
            return verify_artifact_root(self.manifest, self.root if root is None else root)
        except NotImplementedError:
            self.fail("verify_artifact_root is not implemented")

    def assert_result(self, result, checked, matching, issues):
        self.assertEqual(result.declared_count, 1)
        self.assertEqual(result.checked_count, checked)
        self.assertEqual(result.matching_count, matching)
        self.assertEqual([issue.to_dict() for issue in result.issues], issues)
        self.assertEqual(
            result.to_dict(),
            {
                "declared_count": 1,
                "checked_count": checked,
                "matching_count": matching,
                "issues": issues,
            },
        )
        self.assertEqual(result.ok, not issues and checked == matching == 1)

    def verify_fault(self):
        try:
            return self.verify_artifacts()
        except ValueError as error:
            self.fail(f"verifier leaked an invalid read-error tag: {error}")

    def assert_read_error(self, result, operation, error_kind, *, path):
        self.assertEqual(
            result.to_dict(),
            {
                "declared_count": 1,
                "checked_count": 0,
                "matching_count": 0,
                "issues": [
                    {
                        "code": "read_error",
                        "path": path,
                        "operation": operation,
                        "error_kind": error_kind,
                    }
                ],
            },
        )

    def assert_file_changed(self, result):
        self.assert_result(
            result,
            0,
            0,
            [
                {
                    "code": "file_changed_during_read",
                    "path": self.declared.path,
                }
            ],
        )

    @staticmethod
    def changed_stat(result, **changes):
        values = {
            "st_dev": result.st_dev,
            "st_ino": result.st_ino,
            "st_mode": result.st_mode,
            "st_size": result.st_size,
            "st_mtime_ns": result.st_mtime_ns,
            "st_ctime_ns": result.st_ctime_ns,
        }
        values.update(changes)
        return SimpleNamespace(**values)

    @staticmethod
    def recording_open():
        original_open = Path.open
        read_sizes = []

        class RecordingReader:
            def __init__(reader, source):
                reader.source = source

            def __enter__(reader):
                reader.source.__enter__()
                return reader

            def __exit__(reader, *args):
                return reader.source.__exit__(*args)

            def fileno(reader):
                return reader.source.fileno()

            def read(reader, size):
                read_sizes.append(size)
                return reader.source.read(size)

        def open_recording_reads(path, *args, **kwargs):
            return RecordingReader(original_open(path, *args, **kwargs))

        return read_sizes, open_recording_reads

    def test_exact_match(self):
        self.assert_result(self.verify_artifacts(), 1, 1, [])

    def test_same_size_edit_reports_only_hash_mismatch(self):
        edited = b"changed fixture content\n"
        self.assertEqual(len(edited), len(self.contents))
        self.file.write_bytes(edited)

        self.assert_result(
            self.verify_artifacts(),
            1,
            0,
            [
                {
                    "code": "hash_mismatch",
                    "path": self.declared.path,
                    "expected_sha256": self.declared.sha256,
                    "actual_sha256": hashlib.sha256(edited).hexdigest(),
                }
            ],
        )

    def test_stable_truncation_is_checked_and_orders_size_before_hash(self):
        truncated = self.contents[:-4]
        self.file.write_bytes(truncated)

        self.assert_result(
            self.verify_artifacts(),
            1,
            0,
            [
                {
                    "code": "size_mismatch",
                    "path": self.declared.path,
                    "expected_size_bytes": self.declared.size_bytes,
                    "actual_size_bytes": len(truncated),
                },
                {
                    "code": "hash_mismatch",
                    "path": self.declared.path,
                    "expected_sha256": self.declared.sha256,
                    "actual_sha256": hashlib.sha256(truncated).hexdigest(),
                },
            ],
        )

    def test_missing_and_dangling_roots_report_root_missing(self):
        missing = self.temporary_path / "missing"
        dangling = self.temporary_path / "dangling"
        dangling.symlink_to(missing, target_is_directory=True)

        for root in (missing, dangling):
            with self.subTest(root=root):
                self.assert_result(
                    self.verify_artifacts(root),
                    0,
                    0,
                    [{"code": "root_missing", "path": None}],
                )

    def test_real_root_symlink_loop_is_normalized(self):
        loop = self.temporary_path / "root-loop"
        loop.symlink_to(loop, target_is_directory=True)

        result = self.verify_artifacts(loop)

        self.assert_read_error(result, "resolve_root", "symlink_loop", path=None)

    def test_nul_root_is_normalized_without_path_leakage(self):
        secret = "secret\0root"

        result = self.verify_artifacts(secret)

        self.assert_read_error(result, "resolve_root", "io_error", path=None)
        self.assertNotIn("secret", repr(result.to_dict()))
        self.assertNotIn("\0", repr(result.to_dict()))

    def test_real_file_symlink_loop_is_normalized(self):
        self.file.unlink()
        self.file.symlink_to(self.file)

        result = self.verify_artifacts()

        self.assert_read_error(
            result, "resolve_path", "symlink_loop", path=self.declared.path
        )

    def test_file_as_root_reports_root_not_directory(self):
        root_file = self.temporary_path / "root.bin"
        root_file.write_bytes(b"not a directory")

        self.assert_result(
            self.verify_artifacts(root_file),
            0,
            0,
            [{"code": "root_not_directory", "path": None}],
        )

    def test_missing_file(self):
        self.file.unlink()

        self.assert_result(
            self.verify_artifacts(),
            0,
            0,
            [{"code": "missing_file", "path": self.declared.path}],
        )

    def test_directory_as_file(self):
        self.file.unlink()
        self.file.mkdir()

        self.assert_result(
            self.verify_artifacts(),
            0,
            0,
            [{"code": "not_regular_file", "path": self.declared.path}],
        )

    def test_inside_root_symlink_to_regular_file_is_accepted(self):
        target = self.root / "inside.bin"
        self.file.replace(target)
        self.file.symlink_to(target)

        self.assert_result(self.verify_artifacts(), 1, 1, [])

    def test_escaping_symlink_reports_path_escape(self):
        outside = self.temporary_path / "outside.bin"
        self.file.replace(outside)
        self.file.symlink_to(outside)

        self.assert_result(
            self.verify_artifacts(),
            0,
            0,
            [{"code": "path_escape", "path": self.declared.path}],
        )

    def test_dangling_escaping_symlink_reports_path_escape(self):
        outside = self.temporary_path / "missing" / "outside.bin"
        self.file.unlink()
        self.file.symlink_to(outside)

        self.assert_result(
            self.verify_artifacts(),
            0,
            0,
            [{"code": "path_escape", "path": self.declared.path}],
        )

    def test_file_replaced_by_escaping_symlink_after_resolve_is_file_changed(self):
        self.file.write_bytes(b"inside mismatch")
        outside = self.temporary_path / "outside-match.bin"
        outside.write_bytes(self.contents)
        logical_target = self.file
        original_resolve = Path.resolve
        replaced = False
        read_sizes, open_recording_reads = self.recording_open()

        def resolve_then_replace(path, *args, **kwargs):
            nonlocal replaced
            resolved = original_resolve(path, *args, **kwargs)
            if path == logical_target and not replaced:
                logical_target.unlink()
                logical_target.symlink_to(outside)
                replaced = True
            return resolved

        with (
            mock.patch.object(
                Path,
                "resolve",
                autospec=True,
                side_effect=resolve_then_replace,
            ),
            mock.patch.object(
                Path,
                "open",
                autospec=True,
                side_effect=open_recording_reads,
            ),
        ):
            result = self.verify_artifacts()

        self.assertTrue(replaced)
        self.assertEqual(read_sizes, [])
        self.assert_file_changed(result)

    def test_parent_replaced_by_escaping_symlink_after_resolve_is_file_changed(self):
        self.file.write_bytes(b"inside mismatch")
        outside_directory = self.temporary_path / "outside-directory"
        outside_file = outside_directory / self.file.name
        outside_directory.mkdir()
        outside_file.write_bytes(self.contents)
        logical_target = self.file
        logical_parent = self.file.parent
        original_resolve = Path.resolve
        replaced = False
        read_sizes, open_recording_reads = self.recording_open()

        def resolve_then_replace(path, *args, **kwargs):
            nonlocal replaced
            resolved = original_resolve(path, *args, **kwargs)
            if path == logical_target and not replaced:
                logical_target.unlink()
                logical_parent.rmdir()
                logical_parent.symlink_to(outside_directory, target_is_directory=True)
                replaced = True
            return resolved

        with (
            mock.patch.object(
                Path,
                "resolve",
                autospec=True,
                side_effect=resolve_then_replace,
            ),
            mock.patch.object(
                Path,
                "open",
                autospec=True,
                side_effect=open_recording_reads,
            ),
        ):
            result = self.verify_artifacts()

        self.assertTrue(replaced)
        self.assertEqual(read_sizes, [])
        self.assert_file_changed(result)

    def test_inside_redirect_after_resolve_is_file_changed_before_read(self):
        alternate = self.root / "alternate.bin"
        alternate.write_bytes(self.contents)
        logical_target = self.file
        original_resolve = Path.resolve
        replaced = False
        read_sizes, open_recording_reads = self.recording_open()

        def resolve_then_replace(path, *args, **kwargs):
            nonlocal replaced
            resolved = original_resolve(path, *args, **kwargs)
            if path == logical_target and not replaced:
                logical_target.unlink()
                logical_target.symlink_to(alternate)
                replaced = True
            return resolved

        with (
            mock.patch.object(
                Path,
                "resolve",
                autospec=True,
                side_effect=resolve_then_replace,
            ),
            mock.patch.object(
                Path,
                "open",
                autospec=True,
                side_effect=open_recording_reads,
            ),
        ):
            result = self.verify_artifacts()

        self.assertTrue(replaced)
        self.assertEqual(read_sizes, [])
        self.assert_file_changed(result)

    def test_file_replaced_by_escaping_symlink_after_read_is_file_changed(self):
        outside = self.temporary_path / "outside-match.bin"
        outside.write_bytes(self.contents)
        logical_target = self.file
        original_resolve = Path.resolve
        target_resolves = 0
        replaced = False

        def resolve_then_replace(path, *args, **kwargs):
            nonlocal replaced, target_resolves
            if path == logical_target:
                target_resolves += 1
                if target_resolves == 3:
                    logical_target.unlink()
                    logical_target.symlink_to(outside)
                    replaced = True
            return original_resolve(path, *args, **kwargs)

        with mock.patch.object(
            Path,
            "resolve",
            autospec=True,
            side_effect=resolve_then_replace,
        ):
            result = self.verify_artifacts()

        self.assertTrue(replaced)
        self.assert_file_changed(result)

    def test_parent_replaced_by_escaping_symlink_after_read_is_file_changed(self):
        outside_directory = self.temporary_path / "outside-directory"
        outside_file = outside_directory / self.file.name
        outside_directory.mkdir()
        outside_file.write_bytes(self.contents)
        logical_target = self.file
        logical_parent = self.file.parent
        original_resolve = Path.resolve
        target_resolves = 0
        replaced = False

        def resolve_then_replace(path, *args, **kwargs):
            nonlocal replaced, target_resolves
            if path == logical_target:
                target_resolves += 1
                if target_resolves == 3:
                    logical_target.unlink()
                    logical_parent.rmdir()
                    logical_parent.symlink_to(
                        outside_directory, target_is_directory=True
                    )
                    replaced = True
            return original_resolve(path, *args, **kwargs)

        with mock.patch.object(
            Path,
            "resolve",
            autospec=True,
            side_effect=resolve_then_replace,
        ):
            result = self.verify_artifacts()

        self.assertTrue(replaced)
        self.assert_file_changed(result)

    def test_pre_read_reresolve_disappearance_is_file_changed(self):
        logical_target = self.file
        original_resolve = Path.resolve
        target_resolves = 0
        removed = False

        def resolve_then_remove(path, *args, **kwargs):
            nonlocal removed, target_resolves
            if path == logical_target:
                target_resolves += 1
                if target_resolves == 2:
                    logical_target.unlink()
                    removed = True
            return original_resolve(path, *args, **kwargs)

        with mock.patch.object(
            Path,
            "resolve",
            autospec=True,
            side_effect=resolve_then_remove,
        ):
            result = self.verify_artifacts()

        self.assertTrue(removed)
        self.assert_file_changed(result)

    def test_post_read_reresolve_disappearance_is_file_changed(self):
        logical_target = self.file
        original_resolve = Path.resolve
        target_resolves = 0
        removed = False

        def resolve_then_remove(path, *args, **kwargs):
            nonlocal removed, target_resolves
            if path == logical_target:
                target_resolves += 1
                if target_resolves == 3:
                    logical_target.unlink()
                    removed = True
            return original_resolve(path, *args, **kwargs)

        with mock.patch.object(
            Path,
            "resolve",
            autospec=True,
            side_effect=resolve_then_remove,
        ):
            result = self.verify_artifacts()

        self.assertTrue(removed)
        self.assert_file_changed(result)

    def test_pre_read_reresolve_permission_error_is_stat_before(self):
        logical_target = self.file
        original_resolve = Path.resolve
        target_resolves = 0
        secret = str(self.temporary_path / "secret-target")

        def resolve_with_pre_read_error(path, *args, **kwargs):
            nonlocal target_resolves
            if path == logical_target:
                target_resolves += 1
                if target_resolves == 2:
                    raise PermissionError(errno.EACCES, f"denied {secret}")
            return original_resolve(path, *args, **kwargs)

        with mock.patch.object(
            Path,
            "resolve",
            autospec=True,
            side_effect=resolve_with_pre_read_error,
        ):
            result = self.verify_artifacts()

        self.assert_read_error(
            result, "stat_before", "permission_denied", path=self.declared.path
        )
        self.assertNotIn(secret, repr(result.to_dict()))

    def test_post_read_reresolve_generic_error_is_stat_after(self):
        logical_target = self.file
        original_resolve = Path.resolve
        target_resolves = 0
        secret = str(self.temporary_path / "secret-target")

        def resolve_with_post_read_error(path, *args, **kwargs):
            nonlocal target_resolves
            if path == logical_target:
                target_resolves += 1
                if target_resolves == 3:
                    raise OSError(errno.EIO, f"failure at {secret}")
            return original_resolve(path, *args, **kwargs)

        with mock.patch.object(
            Path,
            "resolve",
            autospec=True,
            side_effect=resolve_with_post_read_error,
        ):
            result = self.verify_artifacts()

        self.assert_read_error(
            result, "stat_after", "io_error", path=self.declared.path
        )
        self.assertNotIn(secret, repr(result.to_dict()))

    def test_post_read_reresolve_symlink_loop_is_file_changed(self):
        logical_target = self.file
        original_resolve = Path.resolve
        target_resolves = 0

        def resolve_with_post_read_loop(path, *args, **kwargs):
            nonlocal target_resolves
            if path == logical_target:
                target_resolves += 1
                if target_resolves == 3:
                    logical_target.unlink()
                    logical_target.symlink_to(logical_target)
            return original_resolve(path, *args, **kwargs)

        with mock.patch.object(
            Path,
            "resolve",
            autospec=True,
            side_effect=resolve_with_post_read_loop,
        ):
            result = self.verify_artifacts()

        self.assert_file_changed(result)

    def test_extra_file_is_ignored(self):
        extra = self.root / "unlisted.bin"
        extra.write_bytes(b"not declared")

        self.assert_result(self.verify_artifacts(), 1, 1, [])

    def test_root_resolve_permission_error_is_normalized(self):
        secret = str(self.temporary_path / "secret-root")
        error = PermissionError(errno.EACCES, f"denied {secret}")
        with mock.patch.object(Path, "resolve", side_effect=error):
            result = self.verify_fault()

        self.assert_read_error(
            result, "resolve_root", "permission_denied", path=None
        )
        self.assertNotIn(secret, repr(result.to_dict()))

    def test_root_stat_symlink_loop_is_normalized(self):
        secret = str(self.temporary_path / "secret-root")
        error = OSError(errno.ELOOP, f"loop at {secret}")
        with mock.patch.object(Path, "stat", side_effect=error):
            result = self.verify_fault()

        self.assert_read_error(result, "stat_root", "symlink_loop", path=None)
        self.assertNotIn(secret, repr(result.to_dict()))

    def test_target_resolve_generic_os_error_is_normalized(self):
        resolved_root = self.root.resolve()
        secret = str(self.temporary_path / "secret-target")
        error = OSError(errno.EIO, f"failure at {secret}")
        with mock.patch.object(
            Path,
            "resolve",
            autospec=True,
            side_effect=(resolved_root, error),
        ):
            result = self.verify_fault()

        self.assert_read_error(
            result, "resolve_path", "io_error", path=self.declared.path
        )
        self.assertNotIn(secret, repr(result.to_dict()))

    def test_target_resolve_value_error_is_normalized_and_continues(self):
        stable_contents = b"stable second fixture\n"
        stable = DeclaredFile(
            "stable.bin",
            len(stable_contents),
            hashlib.sha256(stable_contents).hexdigest(),
        )
        (self.root / stable.path).write_bytes(stable_contents)
        invalid_path = "bad\0file"
        invalid = DeclaredFile(
            invalid_path,
            0,
            hashlib.sha256(b"").hexdigest(),
        )
        manifest = V1BaselineManifest(
            data={"baseline_id": "fixture"},
            artifact_files=(invalid, stable),
            analysis_files=(),
        )

        result = verify_artifact_root(manifest, self.root)

        self.assertEqual(
            result.to_dict(),
            {
                "declared_count": 2,
                "checked_count": 1,
                "matching_count": 1,
                "issues": [
                    {
                        "code": "read_error",
                        "path": invalid_path,
                        "operation": "resolve_path",
                        "error_kind": "io_error",
                    }
                ],
            },
        )

    def test_pre_read_reresolve_value_error_is_normalized(self):
        resolved_root = self.root.resolve()
        resolved_target = self.file.resolve()
        secret = str(self.temporary_path / "secret-target")
        with mock.patch.object(
            Path,
            "resolve",
            autospec=True,
            side_effect=(resolved_root, resolved_target, ValueError(secret)),
        ):
            result = self.verify_fault()

        self.assert_read_error(
            result, "stat_before", "io_error", path=self.declared.path
        )
        self.assertNotIn(secret, repr(result.to_dict()))

    def test_target_path_stat_permission_error_is_stat_before(self):
        target = self.file.resolve()
        original_stat = Path.stat
        secret = str(self.temporary_path / "secret-target")
        error = PermissionError(errno.EPERM, f"denied {secret}")

        def stat_with_fault(path, *args, **kwargs):
            if path == target:
                raise error
            return original_stat(path, *args, **kwargs)

        with mock.patch.object(Path, "stat", autospec=True, side_effect=stat_with_fault):
            result = self.verify_fault()

        self.assert_read_error(
            result, "stat_before", "permission_denied", path=self.declared.path
        )
        self.assertNotIn(secret, repr(result.to_dict()))

    def test_opened_descriptor_stat_symlink_loop_is_stat_before(self):
        secret = str(self.temporary_path / "secret-target")
        error = OSError(errno.ELOOP, f"loop at {secret}")
        with mock.patch("os.fstat", side_effect=error):
            result = self.verify_fault()

        self.assert_read_error(
            result, "stat_before", "symlink_loop", path=self.declared.path
        )
        self.assertNotIn(secret, repr(result.to_dict()))

    def test_pre_fileno_error_is_normalized_and_continues(self):
        second_contents = b"second stable fixture\n"
        second = DeclaredFile(
            "second.bin",
            len(second_contents),
            hashlib.sha256(second_contents).hexdigest(),
        )
        (self.root / second.path).write_bytes(second_contents)
        manifest = V1BaselineManifest(
            data={"baseline_id": "fixture"},
            artifact_files=(self.declared, second),
            analysis_files=(),
        )
        source = open(self.file, "rb")
        original_open = Path.open
        secret = str(self.temporary_path / "secret-target")

        class PreFilenoFailingReader:
            def __enter__(reader):
                return reader

            def __exit__(reader, *args):
                source.close()

            def fileno(reader):
                raise PermissionError(errno.EACCES, f"denied {secret}")

            def read(reader, size):
                return source.read(size)

        def open_with_fileno_failure(path, *args, **kwargs):
            if path == self.file.resolve():
                return PreFilenoFailingReader()
            return original_open(path, *args, **kwargs)

        with mock.patch.object(
            Path,
            "open",
            autospec=True,
            side_effect=open_with_fileno_failure,
        ):
            result = verify_artifact_root(manifest, self.root)

        self.assertEqual(
            result.to_dict(),
            {
                "declared_count": 2,
                "checked_count": 1,
                "matching_count": 1,
                "issues": [
                    {
                        "code": "read_error",
                        "path": self.declared.path,
                        "operation": "stat_before",
                        "error_kind": "permission_denied",
                    }
                ],
            },
        )
        self.assertNotIn(secret, repr(result.to_dict()))

    def test_open_generic_os_error_is_normalized(self):
        secret = str(self.temporary_path / "secret-target")
        error = OSError(errno.EIO, f"failure at {secret}")
        with mock.patch.object(Path, "open", side_effect=error):
            result = self.verify_fault()

        self.assert_read_error(result, "open", "io_error", path=self.declared.path)
        self.assertNotIn(secret, repr(result.to_dict()))

    def test_file_disappearance_during_open_is_file_changed(self):
        error = FileNotFoundError(errno.ENOENT, "removed after stat")
        with mock.patch.object(Path, "open", side_effect=error):
            result = self.verify_artifacts()

        self.assert_file_changed(result)

    def test_reader_enter_error_is_open_error(self):
        secret = str(self.temporary_path / "secret-target")

        class EnterFailingReader:
            def __enter__(reader):
                raise PermissionError(errno.EACCES, f"denied {secret}")

            def __exit__(reader, *args):
                return None

        with mock.patch.object(Path, "open", return_value=EnterFailingReader()):
            try:
                result = self.verify_artifacts()
            except OSError as error:
                self.fail(f"reader enter error escaped normalization: {error}")

        self.assert_read_error(
            result, "open", "permission_denied", path=self.declared.path
        )
        self.assertNotIn(secret, repr(result.to_dict()))

    def test_handle_read_permission_error_is_normalized(self):
        secret = str(self.temporary_path / "secret-target")
        error = PermissionError(errno.EACCES, f"denied {secret}")
        source = open(self.file, "rb")
        source.read = mock.Mock(side_effect=error)
        with mock.patch.object(Path, "open", return_value=source):
            result = self.verify_fault()

        self.assert_read_error(
            result, "read", "permission_denied", path=self.declared.path
        )
        self.assertNotIn(secret, repr(result.to_dict()))

    def test_opened_descriptor_post_stat_symlink_loop_is_stat_after(self):
        before = os.stat(self.file)
        secret = str(self.temporary_path / "secret-target")
        error = OSError(errno.ELOOP, f"loop at {secret}")
        with mock.patch("os.fstat", side_effect=(before, error)):
            result = self.verify_fault()

        self.assert_read_error(
            result, "stat_after", "symlink_loop", path=self.declared.path
        )
        self.assertNotIn(secret, repr(result.to_dict()))

    def test_post_fileno_error_is_normalized_and_continues(self):
        second_contents = b"second stable fixture\n"
        second = DeclaredFile(
            "second.bin",
            len(second_contents),
            hashlib.sha256(second_contents).hexdigest(),
        )
        (self.root / second.path).write_bytes(second_contents)
        manifest = V1BaselineManifest(
            data={"baseline_id": "fixture"},
            artifact_files=(self.declared, second),
            analysis_files=(),
        )
        source = open(self.file, "rb")
        original_open = Path.open
        secret = str(self.temporary_path / "secret-target")
        fileno_calls = 0

        class PostFilenoFailingReader:
            def __enter__(reader):
                return reader

            def __exit__(reader, *args):
                source.close()

            def fileno(reader):
                nonlocal fileno_calls
                fileno_calls += 1
                if fileno_calls == 2:
                    raise OSError(errno.ELOOP, f"loop at {secret}")
                return source.fileno()

            def read(reader, size):
                return source.read(size)

        def open_with_fileno_failure(path, *args, **kwargs):
            if path == self.file.resolve():
                return PostFilenoFailingReader()
            return original_open(path, *args, **kwargs)

        with mock.patch.object(
            Path,
            "open",
            autospec=True,
            side_effect=open_with_fileno_failure,
        ):
            result = verify_artifact_root(manifest, self.root)

        self.assertEqual(
            result.to_dict(),
            {
                "declared_count": 2,
                "checked_count": 1,
                "matching_count": 1,
                "issues": [
                    {
                        "code": "read_error",
                        "path": self.declared.path,
                        "operation": "stat_after",
                        "error_kind": "symlink_loop",
                    }
                ],
            },
        )
        self.assertNotIn(secret, repr(result.to_dict()))

    def test_final_path_stat_generic_os_error_is_stat_after(self):
        target = self.file.resolve()
        original_stat = Path.stat
        secret = str(self.temporary_path / "secret-target")
        error = OSError(errno.EIO, f"failure at {secret}")
        target_stat_calls = 0

        def stat_with_fault(path, *args, **kwargs):
            nonlocal target_stat_calls
            if path == target:
                target_stat_calls += 1
                if target_stat_calls == 3:
                    raise error
            return original_stat(path, *args, **kwargs)

        with mock.patch.object(Path, "stat", autospec=True, side_effect=stat_with_fault):
            result = self.verify_fault()

        self.assert_read_error(
            result, "stat_after", "io_error", path=self.declared.path
        )
        self.assertNotIn(secret, repr(result.to_dict()))

    def test_opened_descriptor_inode_replacement_is_file_changed(self):
        before = os.stat(self.file)
        replacement = self.changed_stat(before, st_ino=before.st_ino + 1)
        with mock.patch("os.fstat", side_effect=(replacement, replacement)):
            result = self.verify_artifacts()

        self.assert_file_changed(result)

    def test_opened_descriptor_device_replacement_is_file_changed(self):
        before = os.stat(self.file)
        replacement = self.changed_stat(before, st_dev=before.st_dev + 1)
        with mock.patch("os.fstat", side_effect=(replacement, replacement)):
            result = self.verify_artifacts()

        self.assert_file_changed(result)

    def test_opened_descriptor_file_type_change_is_file_changed(self):
        before = os.stat(self.file)
        changed = self.changed_stat(before, st_mode=stat.S_IFDIR | 0o755)
        with mock.patch("os.fstat", side_effect=(before, changed)):
            result = self.verify_artifacts()

        self.assert_file_changed(result)

    def test_opened_descriptor_size_change_is_file_changed(self):
        before = os.stat(self.file)
        changed = self.changed_stat(before, st_size=before.st_size + 1)
        with mock.patch("os.fstat", side_effect=(before, changed)):
            result = self.verify_artifacts()

        self.assert_file_changed(result)

    def test_opened_descriptor_mtime_change_is_file_changed(self):
        before = os.stat(self.file)
        changed = self.changed_stat(before, st_mtime_ns=before.st_mtime_ns + 1)
        with mock.patch("os.fstat", side_effect=(before, changed)):
            result = self.verify_artifacts()

        self.assert_file_changed(result)

    def test_opened_descriptor_ctime_change_is_file_changed(self):
        before = os.stat(self.file)
        changed = self.changed_stat(before, st_ctime_ns=before.st_ctime_ns + 1)
        with mock.patch("os.fstat", side_effect=(before, changed)):
            result = self.verify_artifacts()

        self.assert_file_changed(result)

    def test_final_path_disappearance_is_file_changed(self):
        resolved_root = self.root.resolve()
        resolved_target = self.file.resolve()
        original_stat = Path.stat
        target_calls = 0

        def stat_with_disappearance(path, *args, **kwargs):
            nonlocal target_calls
            if path == resolved_target:
                target_calls += 1
                if target_calls == 2:
                    raise FileNotFoundError(errno.ENOENT, "removed")
            return original_stat(path, *args, **kwargs)

        with (
            mock.patch.object(
                Path,
                "resolve",
                autospec=True,
                side_effect=(
                    resolved_root,
                    resolved_target,
                    resolved_target,
                    resolved_target,
                ),
            ),
            mock.patch.object(
                Path,
                "stat",
                autospec=True,
                side_effect=stat_with_disappearance,
            ),
        ):
            result = self.verify_artifacts()

        self.assert_file_changed(result)

    def test_final_path_replacement_is_file_changed(self):
        resolved_root = self.root.resolve()
        resolved_target = self.file.resolve()
        original_stat = Path.stat
        before = self.file.stat()
        replacement = self.changed_stat(before, st_ino=before.st_ino + 1)
        target_calls = 0

        def stat_with_replacement(path, *args, **kwargs):
            nonlocal target_calls
            if path == resolved_target:
                target_calls += 1
                if target_calls == 2:
                    return replacement
            return original_stat(path, *args, **kwargs)

        with (
            mock.patch.object(
                Path,
                "resolve",
                autospec=True,
                side_effect=(
                    resolved_root,
                    resolved_target,
                    resolved_target,
                    resolved_target,
                ),
            ),
            mock.patch.object(
                Path,
                "stat",
                autospec=True,
                side_effect=stat_with_replacement,
            ),
        ):
            result = self.verify_artifacts()

        self.assert_file_changed(result)

    def test_byte_count_mismatch_with_stable_stats_is_file_changed(self):
        source = open(self.file, "rb")
        source.read = mock.Mock(return_value=b"")
        with mock.patch.object(Path, "open", return_value=source):
            result = self.verify_artifacts()

        self.assert_file_changed(result)

    def test_root_failure_stops_multi_file_component_with_declared_count(self):
        second = DeclaredFile("second.bin", 0, hashlib.sha256(b"").hexdigest())
        manifest = V1BaselineManifest(
            data={"baseline_id": "fixture"},
            artifact_files=(self.declared, second),
            analysis_files=(),
        )
        error = PermissionError(errno.EACCES, "denied")

        with mock.patch.object(Path, "resolve", side_effect=error):
            result = verify_artifact_root(manifest, self.root)

        self.assertEqual(
            result.to_dict(),
            {
                "declared_count": 2,
                "checked_count": 0,
                "matching_count": 0,
                "issues": [
                    {
                        "code": "read_error",
                        "path": None,
                        "operation": "resolve_root",
                        "error_kind": "permission_denied",
                    }
                ],
            },
        )

    def test_file_read_failure_continues_with_other_declared_files(self):
        second_contents = b"second stable fixture\n"
        second = DeclaredFile(
            "second.bin",
            len(second_contents),
            hashlib.sha256(second_contents).hexdigest(),
        )
        (self.root / second.path).write_bytes(second_contents)
        manifest = V1BaselineManifest(
            data={"baseline_id": "fixture"},
            artifact_files=(self.declared, second),
            analysis_files=(),
        )
        original_open = Path.open

        def open_with_one_failure(path, *args, **kwargs):
            if path == self.file.resolve():
                raise PermissionError(errno.EACCES, "denied")
            return original_open(path, *args, **kwargs)

        with mock.patch.object(
            Path,
            "open",
            autospec=True,
            side_effect=open_with_one_failure,
        ):
            result = verify_artifact_root(manifest, self.root)

        self.assertEqual(
            result.to_dict(),
            {
                "declared_count": 2,
                "checked_count": 1,
                "matching_count": 1,
                "issues": [
                    {
                        "code": "read_error",
                        "path": self.declared.path,
                        "operation": "open",
                        "error_kind": "permission_denied",
                    }
                ],
            },
        )

    def test_file_disappearance_during_open_continues_with_other_files(self):
        second_contents = b"second stable fixture\n"
        second = DeclaredFile(
            "second.bin",
            len(second_contents),
            hashlib.sha256(second_contents).hexdigest(),
        )
        (self.root / second.path).write_bytes(second_contents)
        manifest = V1BaselineManifest(
            data={"baseline_id": "fixture"},
            artifact_files=(self.declared, second),
            analysis_files=(),
        )
        original_open = Path.open

        def open_with_disappearance(path, *args, **kwargs):
            if path == self.file.resolve():
                raise FileNotFoundError(errno.ENOENT, "removed after stat")
            return original_open(path, *args, **kwargs)

        with mock.patch.object(
            Path,
            "open",
            autospec=True,
            side_effect=open_with_disappearance,
        ):
            result = verify_artifact_root(manifest, self.root)

        self.assertEqual(
            result.to_dict(),
            {
                "declared_count": 2,
                "checked_count": 1,
                "matching_count": 1,
                "issues": [
                    {
                        "code": "file_changed_during_read",
                        "path": self.declared.path,
                    }
                ],
            },
        )

    def test_reader_close_error_is_normalized_and_continues(self):
        second_contents = b"second stable fixture\n"
        second = DeclaredFile(
            "second.bin",
            len(second_contents),
            hashlib.sha256(second_contents).hexdigest(),
        )
        (self.root / second.path).write_bytes(second_contents)
        manifest = V1BaselineManifest(
            data={"baseline_id": "fixture"},
            artifact_files=(self.declared, second),
            analysis_files=(),
        )
        source = open(self.file, "rb")
        original_open = Path.open
        secret = str(self.temporary_path / "secret-target")

        class CloseFailingReader:
            def __enter__(reader):
                return reader

            def __exit__(reader, *args):
                source.close()
                raise OSError(errno.EIO, f"close failure at {secret}")

            def fileno(reader):
                return source.fileno()

            def read(reader, size):
                return source.read(size)

        def open_with_close_failure(path, *args, **kwargs):
            if path == self.file.resolve():
                return CloseFailingReader()
            return original_open(path, *args, **kwargs)

        with mock.patch.object(
            Path,
            "open",
            autospec=True,
            side_effect=open_with_close_failure,
        ):
            try:
                result = verify_artifact_root(manifest, self.root)
            except OSError as error:
                self.fail(f"reader close error escaped normalization: {error}")

        self.assertEqual(
            result.to_dict(),
            {
                "declared_count": 2,
                "checked_count": 1,
                "matching_count": 1,
                "issues": [
                    {
                        "code": "read_error",
                        "path": self.declared.path,
                        "operation": "read",
                        "error_kind": "io_error",
                    }
                ],
            },
        )
        self.assertNotIn(secret, repr(result.to_dict()))

    def test_file_change_continues_with_other_declared_files(self):
        second_contents = b"second stable fixture\n"
        second = DeclaredFile(
            "second.bin",
            len(second_contents),
            hashlib.sha256(second_contents).hexdigest(),
        )
        (self.root / second.path).write_bytes(second_contents)
        manifest = V1BaselineManifest(
            data={"baseline_id": "fixture"},
            artifact_files=(self.declared, second),
            analysis_files=(),
        )
        original_fstat = os.fstat
        fstat_calls = 0

        def fstat_with_first_file_change(fd):
            nonlocal fstat_calls
            fstat_calls += 1
            result = original_fstat(fd)
            if fstat_calls == 2:
                return self.changed_stat(result, st_ctime_ns=result.st_ctime_ns + 1)
            return result

        with mock.patch("os.fstat", side_effect=fstat_with_first_file_change):
            result = verify_artifact_root(manifest, self.root)

        self.assertEqual(
            result.to_dict(),
            {
                "declared_count": 2,
                "checked_count": 1,
                "matching_count": 1,
                "issues": [
                    {
                        "code": "file_changed_during_read",
                        "path": self.declared.path,
                    }
                ],
            },
        )

    def test_artifact_and_analysis_verification_are_completely_read_only(self):
        analysis_root = self.temporary_path / "analysis"
        analysis_file = analysis_root / "source" / "analysis.py"
        analysis_file.parent.mkdir(parents=True)
        analysis_contents = b"print('stable analysis')\n"
        analysis_file.write_bytes(analysis_contents)
        analysis_declared = DeclaredFile(
            "source/analysis.py",
            len(analysis_contents),
            hashlib.sha256(analysis_contents).hexdigest(),
        )
        manifest = V1BaselineManifest(
            data={"baseline_id": "fixture"},
            artifact_files=(self.declared,),
            analysis_files=(analysis_declared,),
        )

        def snapshot(path):
            result = path.stat()
            return (
                path.read_bytes(),
                result.st_mode,
                result.st_size,
                result.st_mtime_ns,
            )

        before_artifact = snapshot(self.file)
        before_analysis = snapshot(analysis_file)

        artifact_result = verify_artifact_root(manifest, self.root)
        analysis_result = verify_analysis_root(manifest, analysis_root)

        self.assertTrue(artifact_result.ok)
        self.assertTrue(analysis_result.ok)
        self.assertEqual(snapshot(self.file), before_artifact)
        self.assertEqual(snapshot(analysis_file), before_analysis)

    def test_large_file_reads_always_request_fixed_chunk_size(self):
        contents = b"x" * (v1_verify._READ_CHUNK_SIZE + 17)
        self.file.write_bytes(contents)
        declared = DeclaredFile(
            self.declared.path,
            len(contents),
            hashlib.sha256(contents).hexdigest(),
        )
        manifest = V1BaselineManifest(
            data={"baseline_id": "fixture"},
            artifact_files=(declared,),
            analysis_files=(),
        )
        source = open(self.file, "rb")
        read_sizes = []

        class RecordingReader:
            def __enter__(reader):
                return reader

            def __exit__(reader, *args):
                source.close()

            def fileno(reader):
                return source.fileno()

            def read(reader, size):
                read_sizes.append(size)
                return source.read(size)

        with mock.patch.object(Path, "open", return_value=RecordingReader()):
            result = verify_artifact_root(manifest, self.root)

        self.assertTrue(result.ok)
        self.assertGreaterEqual(len(read_sizes), 3)
        self.assertEqual(
            read_sizes,
            [v1_verify._READ_CHUNK_SIZE] * len(read_sizes),
        )

    def test_read_error_is_fail_closed_without_absolute_path_leakage(self):
        secret = str(self.temporary_path / "secret")
        with mock.patch.object(
            Path,
            "open",
            side_effect=PermissionError(f"denied: {secret}"),
        ):
            result = self.verify_artifacts()

        self.assertEqual((result.declared_count, result.checked_count, result.matching_count), (1, 0, 0))
        self.assertEqual(len(result.issues), 1)
        issue = result.issues[0]
        self.assertEqual(issue.code, "read_error")
        self.assertEqual(issue.path, self.declared.path)
        self.assertEqual(
            set(issue.to_dict()),
            {"code", "path", "operation", "error_kind"},
        )
        self.assertNotIn(secret, repr(result.to_dict()))

    def test_analysis_verifier_uses_analysis_declarations(self):
        manifest = V1BaselineManifest(
            data={"baseline_id": "fixture"},
            artifact_files=(DeclaredFile("missing.bin", 1, "0" * 64),),
            analysis_files=(self.declared,),
        )
        try:
            result = verify_analysis_root(manifest, self.root)
        except NotImplementedError:
            self.fail("verify_analysis_root is not implemented")

        self.assertEqual(result.to_dict(), {
            "declared_count": 1,
            "checked_count": 1,
            "matching_count": 1,
            "issues": [],
        })


class V1VerificationCliTest(unittest.TestCase):
    REPORT_KEYS = {
        "report_schema_version",
        "baseline_id",
        "verification_scope",
        "artifact_status",
        "analysis_status",
        "overall_status",
        "artifact_result",
        "analysis_result",
    }

    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.temporary_path = Path(self.temporary_directory.name)
        self.artifact_root = self.temporary_path / "artifacts"
        self.source_root = self.temporary_path / "source"
        self.artifact_root.mkdir()
        self.source_root.mkdir()

        artifact_contents = b"frozen artifact\n"
        source_contents = b"frozen source\n"
        self.artifact_declared = self.write_declared(
            self.artifact_root,
            "run/artifact.bin",
            artifact_contents,
        )
        self.analysis_declared = self.write_declared(
            self.source_root,
            "tools/analysis.py",
            source_contents,
        )
        self.manifest = V1BaselineManifest(
            data={"baseline_id": "cli-fixture"},
            artifact_files=(self.artifact_declared,),
            analysis_files=(self.analysis_declared,),
        )

    @staticmethod
    def write_declared(root, relative_path, contents):
        target = root / relative_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(contents)
        return DeclaredFile(
            relative_path,
            len(contents),
            hashlib.sha256(contents).hexdigest(),
        )

    def invoke(self, *arguments):
        cli = importlib.import_module("agenteconomy_v2.baselines.__main__")
        stdout = io.StringIO()
        stderr = io.StringIO()
        with (
            mock.patch.object(cli, "load_v1_baseline", return_value=self.manifest),
            redirect_stdout(stdout),
            redirect_stderr(stderr),
        ):
            exit_code = cli.main(list(arguments))
        return exit_code, stdout.getvalue(), stderr.getvalue()

    @staticmethod
    def invoke_without_loader_patch(*arguments):
        cli = importlib.import_module("agenteconomy_v2.baselines.__main__")
        stdout = io.StringIO()
        stderr = io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            exit_code = cli.main(list(arguments))
        return exit_code, stdout.getvalue(), stderr.getvalue()

    def assert_canonical_report(self, raw, expected):
        self.assertEqual(raw.count("\n"), 1)
        self.assertTrue(raw.endswith("\n"))
        self.assertEqual(
            raw,
            json.dumps(
                expected,
                ensure_ascii=False,
                sort_keys=True,
                allow_nan=False,
            )
            + "\n",
        )
        self.assertEqual(json.loads(raw), expected)

    def test_artifact_only_success_emits_closed_canonical_report(self):
        exit_code, stdout, stderr = self.invoke(
            "verify",
            "--manifest",
            "unused.json",
            "--artifact-root",
            str(self.artifact_root),
        )

        expected = {
            "report_schema_version": 1,
            "baseline_id": "cli-fixture",
            "verification_scope": "artifact_only",
            "artifact_status": "ok",
            "analysis_status": "not_requested",
            "overall_status": "artifact_only_ok",
            "artifact_result": {
                "declared_count": 1,
                "checked_count": 1,
                "matching_count": 1,
                "issues": [],
            },
            "analysis_result": None,
        }
        self.assertEqual(exit_code, 0)
        self.assertEqual(stderr, "")
        self.assertEqual(set(expected), self.REPORT_KEYS)
        self.assert_canonical_report(stdout, expected)

    def test_complete_success_runs_both_requested_checks(self):
        cli = importlib.import_module("agenteconomy_v2.baselines.__main__")
        with (
            mock.patch.object(
                cli,
                "verify_artifact_root",
                wraps=verify_artifact_root,
            ) as artifact_verify,
            mock.patch.object(
                cli,
                "verify_analysis_root",
                wraps=verify_analysis_root,
            ) as analysis_verify,
        ):
            exit_code, stdout, stderr = self.invoke(
                "verify",
                "--manifest",
                "unused.json",
                "--artifact-root",
                str(self.artifact_root),
                "--source-root",
                str(self.source_root),
            )

        expected_result = {
            "declared_count": 1,
            "checked_count": 1,
            "matching_count": 1,
            "issues": [],
        }
        expected = {
            "report_schema_version": 1,
            "baseline_id": "cli-fixture",
            "verification_scope": "complete",
            "artifact_status": "ok",
            "analysis_status": "ok",
            "overall_status": "complete_ok",
            "artifact_result": expected_result,
            "analysis_result": expected_result,
        }
        self.assertEqual(exit_code, 0)
        self.assertEqual(stderr, "")
        artifact_verify.assert_called_once_with(self.manifest, str(self.artifact_root))
        analysis_verify.assert_called_once_with(self.manifest, str(self.source_root))
        self.assertEqual(set(expected), self.REPORT_KEYS)
        self.assert_canonical_report(stdout, expected)

    def test_artifact_failure_does_not_short_circuit_successful_analysis(self):
        artifact_path = self.artifact_root / self.artifact_declared.path
        changed = b"x" * self.artifact_declared.size_bytes
        artifact_path.write_bytes(changed)
        cli = importlib.import_module("agenteconomy_v2.baselines.__main__")
        with (
            mock.patch.object(
                cli,
                "verify_artifact_root",
                wraps=verify_artifact_root,
            ) as artifact_verify,
            mock.patch.object(
                cli,
                "verify_analysis_root",
                wraps=verify_analysis_root,
            ) as analysis_verify,
        ):
            exit_code, stdout, stderr = self.invoke(
                "verify",
                "--manifest",
                "unused.json",
                "--artifact-root",
                str(self.artifact_root),
                "--source-root",
                str(self.source_root),
            )

        expected = {
            "report_schema_version": 1,
            "baseline_id": "cli-fixture",
            "verification_scope": "complete",
            "artifact_status": "failed",
            "analysis_status": "ok",
            "overall_status": "failed",
            "artifact_result": {
                "declared_count": 1,
                "checked_count": 1,
                "matching_count": 0,
                "issues": [
                    {
                        "code": "hash_mismatch",
                        "path": self.artifact_declared.path,
                        "expected_sha256": self.artifact_declared.sha256,
                        "actual_sha256": hashlib.sha256(changed).hexdigest(),
                    }
                ],
            },
            "analysis_result": {
                "declared_count": 1,
                "checked_count": 1,
                "matching_count": 1,
                "issues": [],
            },
        }
        self.assertEqual(exit_code, 1)
        self.assertEqual(stderr, "")
        artifact_verify.assert_called_once_with(self.manifest, str(self.artifact_root))
        analysis_verify.assert_called_once_with(self.manifest, str(self.source_root))
        self.assert_canonical_report(stdout, expected)

    def test_artifact_success_and_analysis_failure_exit_one(self):
        source_path = self.source_root / self.analysis_declared.path
        changed = b"x" * self.analysis_declared.size_bytes
        source_path.write_bytes(changed)

        exit_code, stdout, stderr = self.invoke(
            "verify",
            "--manifest",
            "unused.json",
            "--artifact-root",
            str(self.artifact_root),
            "--source-root",
            str(self.source_root),
        )

        report = json.loads(stdout)
        self.assertEqual(exit_code, 1)
        self.assertEqual(stderr, "")
        self.assertEqual(set(report), self.REPORT_KEYS)
        self.assertEqual(report["verification_scope"], "complete")
        self.assertEqual(report["artifact_status"], "ok")
        self.assertEqual(report["analysis_status"], "failed")
        self.assertEqual(report["overall_status"], "failed")
        self.assertEqual(
            report["artifact_result"],
            {
                "declared_count": 1,
                "checked_count": 1,
                "matching_count": 1,
                "issues": [],
            },
        )
        self.assertEqual(
            report["analysis_result"],
            {
                "declared_count": 1,
                "checked_count": 1,
                "matching_count": 0,
                "issues": [
                    {
                        "code": "hash_mismatch",
                        "path": self.analysis_declared.path,
                        "expected_sha256": self.analysis_declared.sha256,
                        "actual_sha256": hashlib.sha256(changed).hexdigest(),
                    }
                ],
            },
        )
        self.assert_canonical_report(stdout, report)

    def test_both_requested_checks_can_fail_in_one_report(self):
        (self.artifact_root / self.artifact_declared.path).unlink()
        (self.source_root / self.analysis_declared.path).unlink()

        exit_code, stdout, stderr = self.invoke(
            "verify",
            "--manifest",
            "unused.json",
            "--artifact-root",
            str(self.artifact_root),
            "--source-root",
            str(self.source_root),
        )

        report = json.loads(stdout)
        self.assertEqual(exit_code, 1)
        self.assertEqual(stderr, "")
        self.assertEqual(set(report), self.REPORT_KEYS)
        self.assertEqual(report["artifact_status"], "failed")
        self.assertEqual(report["analysis_status"], "failed")
        self.assertEqual(report["overall_status"], "failed")
        self.assertEqual(
            report["artifact_result"]["issues"],
            [{"code": "missing_file", "path": self.artifact_declared.path}],
        )
        self.assertEqual(
            report["analysis_result"]["issues"],
            [{"code": "missing_file", "path": self.analysis_declared.path}],
        )
        self.assert_canonical_report(stdout, report)

    def test_invalid_manifest_is_a_closed_exit_two_error(self):
        manifest_path = self.temporary_path / "invalid-manifest.json"
        manifest_path.write_text('{"secret":"manifest contents"}', encoding="utf-8")

        exit_code, stdout, stderr = self.invoke_without_loader_patch(
            "verify",
            "--manifest",
            str(manifest_path),
            "--artifact-root",
            str(self.artifact_root),
        )

        expected = {
            "report_schema_version": 1,
            "overall_status": "invalid_request",
            "error_code": "invalid_manifest",
        }
        self.assertEqual(exit_code, 2)
        self.assert_canonical_report(stdout, expected)
        self.assertNotEqual(stderr, "")
        self.assertNotIn("manifest contents", stderr)
        self.assertNotIn(str(manifest_path), stderr)
        self.assertNotIn(str(self.artifact_root), stderr)

    def test_nul_manifest_path_is_a_closed_exit_two_error(self):
        manifest_path = "secret\0manifest.json"

        exit_code, stdout, stderr = self.invoke_without_loader_patch(
            "verify",
            "--manifest",
            manifest_path,
            "--artifact-root",
            str(self.artifact_root),
        )

        expected = {
            "report_schema_version": 1,
            "overall_status": "invalid_request",
            "error_code": "invalid_manifest",
        }
        self.assertEqual(exit_code, 2)
        self.assert_canonical_report(stdout, expected)
        self.assertEqual(stderr, "invalid manifest: ValueError\n")
        self.assertNotIn("secret", stderr)
        self.assertNotIn("\0", stderr)
        self.assertNotIn(str(self.artifact_root), stderr)

    def test_usage_errors_are_closed_exit_two_errors(self):
        expected = {
            "report_schema_version": 1,
            "overall_status": "invalid_request",
            "error_code": "usage_error",
        }
        cases = (
            ("verify", "--manifest", "unused.json"),
            (
                "verify",
                "--manifest",
                "unused.json",
                "--artifact-root",
                str(self.artifact_root),
                "--unknown-option",
            ),
            ("mutation",),
            ("regenerate",),
            ("refresh",),
        )

        for arguments in cases:
            with self.subTest(arguments=arguments):
                exit_code, stdout, stderr = self.invoke_without_loader_patch(
                    *arguments
                )
                self.assertEqual(exit_code, 2)
                self.assert_canonical_report(stdout, expected)
                self.assertNotEqual(stderr, "")


class V1VerificationCliSubprocessTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        started = time.perf_counter()
        cls.temporary_directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temporary_directory.cleanup)
        cls.temporary_path = Path(cls.temporary_directory.name)
        cls.artifact_root = cls.temporary_path / "artifacts"
        cls.artifact_root.mkdir()
        cls.manifest_path = cls.temporary_path / "manifest.json"
        cls.invalid_manifest_path = cls.temporary_path / "invalid.json"
        cls.invalid_manifest_path.write_text("{}", encoding="utf-8")

        manifest = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
        empty_digest = hashlib.sha256(b"").hexdigest()
        for run in manifest["runs"]:
            artifacts = run["artifacts"]
            run_size = sum(item["size_bytes"] for item in artifacts)
            sparse_digest = cls.zero_digest(run_size)
            for index, artifact in enumerate(artifacts):
                is_sparse_carrier = index == len(artifacts) - 1
                artifact["size_bytes"] = run_size if is_sparse_carrier else 0
                artifact["sha256"] = (
                    sparse_digest if is_sparse_carrier else empty_digest
                )
                target = cls.artifact_root / artifact["path"]
                target.parent.mkdir(parents=True, exist_ok=True)
                if is_sparse_carrier:
                    with target.open("wb") as destination:
                        destination.truncate(run_size)
                else:
                    target.touch()

        cls.manifest_path.write_text(
            json.dumps(
                manifest,
                ensure_ascii=False,
                sort_keys=True,
                allow_nan=False,
            ),
            encoding="utf-8",
        )
        cls.fixture_seconds = time.perf_counter() - started

    @staticmethod
    def zero_digest(size):
        digest = hashlib.sha256()
        block = b"\0" * (1024 * 1024)
        full_blocks, remainder = divmod(size, len(block))
        for _ in range(full_blocks):
            digest.update(block)
        digest.update(block[:remainder])
        return digest.hexdigest()

    def run_cli(self, *arguments, timeout=30):
        return subprocess.run(
            [sys.executable, "-m", "agenteconomy_v2.baselines", *arguments],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )

    def test_real_subprocess_helper_has_lenient_timeout(self):
        timeout = inspect.signature(self.run_cli).parameters["timeout"].default

        self.assertEqual(timeout, 30)

    def test_artifact_only_success_is_one_machine_readable_line(self):
        completed = self.run_cli(
            "verify",
            "--manifest",
            str(self.manifest_path),
            "--artifact-root",
            str(self.artifact_root),
        )

        self.assertEqual(completed.returncode, 0)
        self.assertEqual(completed.stderr, "")
        self.assertEqual(completed.stdout.count("\n"), 1)
        report = json.loads(completed.stdout)
        self.assertEqual(
            set(report),
            V1VerificationCliTest.REPORT_KEYS,
        )
        self.assertEqual(report["baseline_id"], "v1-calibgrid-ls035-20260627")
        self.assertEqual(report["verification_scope"], "artifact_only")
        self.assertEqual(report["artifact_status"], "ok")
        self.assertEqual(report["analysis_status"], "not_requested")
        self.assertEqual(report["overall_status"], "artifact_only_ok")
        self.assertEqual(
            report["artifact_result"],
            {
                "declared_count": 325,
                "checked_count": 325,
                "matching_count": 325,
                "issues": [],
            },
        )
        self.assertIsNone(report["analysis_result"])
        self.assertEqual(
            completed.stdout,
            json.dumps(
                report,
                ensure_ascii=False,
                sort_keys=True,
                allow_nan=False,
            )
            + "\n",
        )

    def test_verification_failure_exits_one_without_stderr(self):
        completed = self.run_cli(
            "verify",
            "--manifest",
            str(self.manifest_path),
            "--artifact-root",
            str(self.temporary_path / "missing-artifacts"),
        )

        self.assertEqual(completed.returncode, 1)
        self.assertEqual(completed.stderr, "")
        report = json.loads(completed.stdout)
        self.assertEqual(report["overall_status"], "failed")
        self.assertEqual(report["artifact_status"], "failed")
        self.assertEqual(
            report["artifact_result"],
            {
                "declared_count": 325,
                "checked_count": 0,
                "matching_count": 0,
                "issues": [{"code": "root_missing", "path": None}],
            },
        )

    def test_invalid_manifest_exits_two_with_closed_json(self):
        completed = self.run_cli(
            "verify",
            "--manifest",
            str(self.invalid_manifest_path),
            "--artifact-root",
            str(self.artifact_root),
        )

        expected = {
            "report_schema_version": 1,
            "overall_status": "invalid_request",
            "error_code": "invalid_manifest",
        }
        self.assertEqual(completed.returncode, 2)
        self.assertEqual(
            completed.stdout,
            json.dumps(
                expected,
                ensure_ascii=False,
                sort_keys=True,
                allow_nan=False,
            )
            + "\n",
        )
        self.assertNotEqual(completed.stderr, "")
        self.assertNotIn(str(self.invalid_manifest_path), completed.stderr)
