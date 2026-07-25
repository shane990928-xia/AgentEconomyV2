from __future__ import annotations

import errno
import hashlib
import os
import re
import stat
from dataclasses import dataclass
from os import PathLike
from pathlib import Path

from .v1_manifest import DeclaredFile, V1BaselineManifest


ISSUE_CODE_RANK = {
    "root_missing": 0,
    "root_not_directory": 1,
    "path_escape": 2,
    "missing_file": 3,
    "not_regular_file": 4,
    "read_error": 5,
    "file_changed_during_read": 6,
    "size_mismatch": 7,
    "hash_mismatch": 8,
}

_DETAIL_NAMES = (
    "operation",
    "error_kind",
    "expected_size_bytes",
    "actual_size_bytes",
    "expected_sha256",
    "actual_sha256",
)
_DETAIL_NAMES_BY_CODE = {
    "root_missing": frozenset(),
    "root_not_directory": frozenset(),
    "path_escape": frozenset(),
    "missing_file": frozenset(),
    "not_regular_file": frozenset(),
    "read_error": frozenset(("operation", "error_kind")),
    "file_changed_during_read": frozenset(),
    "size_mismatch": frozenset(("expected_size_bytes", "actual_size_bytes")),
    "hash_mismatch": frozenset(("expected_sha256", "actual_sha256")),
}
_ROOT_ISSUE_CODES = frozenset(("root_missing", "root_not_directory"))
_READ_ERROR_OPERATIONS = frozenset(
    (
        "resolve_root",
        "stat_root",
        "resolve_path",
        "stat_before",
        "open",
        "read",
        "stat_after",
    )
)
_READ_ERROR_KINDS = frozenset(
    ("permission_denied", "symlink_loop", "io_error")
)
_SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")
_READ_CHUNK_SIZE = 1024 * 1024


@dataclass(frozen=True)
class _Fingerprint:
    device: int
    inode: int
    mode: int
    size: int
    mtime_ns: int
    ctime_ns: int

    @classmethod
    def from_stat(cls, result: object) -> _Fingerprint:
        return cls(
            device=result.st_dev,
            inode=result.st_ino,
            mode=stat.S_IFMT(result.st_mode),
            size=result.st_size,
            mtime_ns=result.st_mtime_ns,
            ctime_ns=result.st_ctime_ns,
        )


def _validate_relative_posix_path(path: object) -> None:
    if not isinstance(path, str):
        raise ValueError("verification issue path must be a relative POSIX path")
    parts = path.split("/")
    if path.startswith("/") or "\\" in path or any(
        part in ("", ".", "..") for part in parts
    ):
        raise ValueError("verification issue path must be a relative POSIX path")


def _validate_issue_fields(
    code: object,
    path: object,
    *,
    operation: object,
    error_kind: object,
    expected_size_bytes: object,
    actual_size_bytes: object,
    expected_sha256: object,
    actual_sha256: object,
) -> None:
    if not isinstance(code, str) or code not in ISSUE_CODE_RANK:
        raise ValueError(f"unknown verification issue code: {code!r}")

    if code in _ROOT_ISSUE_CODES:
        if path is not None:
            raise ValueError(f"{code!r} requires path=None")
    elif code == "read_error":
        if path is not None:
            _validate_relative_posix_path(path)
    else:
        _validate_relative_posix_path(path)

    details = {
        "operation": operation,
        "error_kind": error_kind,
        "expected_size_bytes": expected_size_bytes,
        "actual_size_bytes": actual_size_bytes,
        "expected_sha256": expected_sha256,
        "actual_sha256": actual_sha256,
    }
    supplied_names = frozenset(name for name, value in details.items() if value is not None)
    expected_names = _DETAIL_NAMES_BY_CODE[code]
    if supplied_names != expected_names:
        raise ValueError(
            f"invalid detail fields for {code!r}: expected "
            f"{sorted(expected_names)!r}, got {sorted(supplied_names)!r}"
        )

    if code == "read_error":
        if not isinstance(operation, str) or operation not in _READ_ERROR_OPERATIONS:
            raise ValueError(f"unknown read error operation: {operation!r}")
        if not isinstance(error_kind, str) or error_kind not in _READ_ERROR_KINDS:
            raise ValueError(f"unknown read error kind: {error_kind!r}")
    elif code == "size_mismatch":
        for name in ("expected_size_bytes", "actual_size_bytes"):
            value = details[name]
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise ValueError(f"{name} must be a non-negative integer")
    elif code == "hash_mismatch":
        for name in ("expected_sha256", "actual_sha256"):
            value = details[name]
            if not isinstance(value, str) or _SHA256_PATTERN.fullmatch(value) is None:
                raise ValueError(f"{name} must be a lowercase SHA-256")


@dataclass(frozen=True)
class VerificationIssue:
    code: str
    path: str | None
    operation: str | None = None
    error_kind: str | None = None
    expected_size_bytes: int | None = None
    actual_size_bytes: int | None = None
    expected_sha256: str | None = None
    actual_sha256: str | None = None

    def __post_init__(self) -> None:
        _validate_issue_fields(
            self.code,
            self.path,
            operation=self.operation,
            error_kind=self.error_kind,
            expected_size_bytes=self.expected_size_bytes,
            actual_size_bytes=self.actual_size_bytes,
            expected_sha256=self.expected_sha256,
            actual_sha256=self.actual_sha256,
        )

    def to_dict(self) -> dict[str, object]:
        result: dict[str, object] = {"code": self.code, "path": self.path}
        for name in _DETAIL_NAMES:
            value = getattr(self, name)
            if value is not None:
                result[name] = value
        return result


@dataclass(frozen=True)
class VerificationResult:
    declared_count: int
    checked_count: int
    matching_count: int
    issues: tuple[VerificationIssue, ...]

    def __post_init__(self) -> None:
        counts = (self.declared_count, self.checked_count, self.matching_count)
        if any(isinstance(value, bool) or not isinstance(value, int) for value in counts):
            raise ValueError("verification counts must be integers")
        if type(self.issues) is not tuple:
            raise ValueError("verification issues must be an exact tuple")
        if any(not isinstance(issue, VerificationIssue) for issue in self.issues):
            raise ValueError("verification issues must contain VerificationIssue values")
        if not 0 <= self.matching_count <= self.checked_count <= self.declared_count:
            raise ValueError(
                "verification counts must satisfy "
                "0 <= matching_count <= checked_count <= declared_count"
            )

    @property
    def ok(self) -> bool:
        return (
            not self.issues
            and self.declared_count == self.checked_count == self.matching_count
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "declared_count": self.declared_count,
            "checked_count": self.checked_count,
            "matching_count": self.matching_count,
            "issues": [issue.to_dict() for issue in self.issues],
        }


def _make_issue(
    code: str,
    path: str | None,
    *,
    operation: str | None = None,
    error_kind: str | None = None,
    expected_size_bytes: int | None = None,
    actual_size_bytes: int | None = None,
    expected_sha256: str | None = None,
    actual_sha256: str | None = None,
) -> VerificationIssue:
    details = {
        "operation": operation,
        "error_kind": error_kind,
        "expected_size_bytes": expected_size_bytes,
        "actual_size_bytes": actual_size_bytes,
        "expected_sha256": expected_sha256,
        "actual_sha256": actual_sha256,
    }
    return VerificationIssue(code=code, path=path, **details)


def _issue_sort_key(issue: VerificationIssue) -> tuple[bool, str, int]:
    return (issue.path is not None, issue.path or "", ISSUE_CODE_RANK[issue.code])


def _result(
    declared_count: int,
    checked_count: int,
    matching_count: int,
    issues: list[VerificationIssue],
) -> VerificationResult:
    return VerificationResult(
        declared_count=declared_count,
        checked_count=checked_count,
        matching_count=matching_count,
        issues=tuple(sorted(issues, key=_issue_sort_key)),
    )


def _read_error(path: str | None, operation: str, error: BaseException) -> VerificationIssue:
    return _make_issue(
        "read_error",
        path,
        operation=operation,
        error_kind=_error_kind(error),
    )


def _error_kind(error: BaseException) -> str:
    if isinstance(error, RuntimeError):
        return "symlink_loop"
    if isinstance(error, OSError):
        if error.errno in (errno.EACCES, errno.EPERM):
            return "permission_denied"
        if error.errno == errno.ELOOP:
            return "symlink_loop"
    return "io_error"


def _recheck_target(
    logical_target: Path,
    resolved_target: Path,
    resolved_root: Path,
    declared_path: str,
    operation: str,
) -> tuple[Path | None, VerificationIssue | None]:
    try:
        observed_target = logical_target.resolve(strict=True)
    except (FileNotFoundError, RuntimeError):
        return None, _make_issue("file_changed_during_read", declared_path)
    except (OSError, ValueError) as error:
        if _error_kind(error) == "symlink_loop":
            return None, _make_issue("file_changed_during_read", declared_path)
        return None, _read_error(declared_path, operation, error)

    try:
        observed_target.relative_to(resolved_root)
    except ValueError:
        return None, _make_issue("file_changed_during_read", declared_path)
    if observed_target != resolved_target:
        return None, _make_issue("file_changed_during_read", declared_path)
    return observed_target, None


def _verify_files(
    root: str | PathLike[str],
    declared_files: tuple[DeclaredFile, ...],
) -> VerificationResult:
    declared_count = len(declared_files)
    issues: list[VerificationIssue] = []

    try:
        resolved_root = Path(root).resolve(strict=True)
    except FileNotFoundError:
        issues.append(_make_issue("root_missing", None))
        return _result(declared_count, 0, 0, issues)
    except (OSError, RuntimeError, ValueError) as error:
        issues.append(_read_error(None, "resolve_root", error))
        return _result(declared_count, 0, 0, issues)

    try:
        root_stat = resolved_root.stat()
    except FileNotFoundError:
        issues.append(_make_issue("root_missing", None))
        return _result(declared_count, 0, 0, issues)
    except OSError as error:
        issues.append(_read_error(None, "stat_root", error))
        return _result(declared_count, 0, 0, issues)

    if not stat.S_ISDIR(root_stat.st_mode):
        issues.append(_make_issue("root_not_directory", None))
        return _result(declared_count, 0, 0, issues)

    checked_count = 0
    matching_count = 0
    for declared in declared_files:
        logical_target = resolved_root / declared.path
        try:
            resolved_target = logical_target.resolve(strict=False)
        except FileNotFoundError:
            issues.append(_make_issue("missing_file", declared.path))
            continue
        except (OSError, RuntimeError, ValueError) as error:
            issues.append(_read_error(declared.path, "resolve_path", error))
            continue

        try:
            resolved_target.relative_to(resolved_root)
        except ValueError:
            issues.append(_make_issue("path_escape", declared.path))
            continue

        try:
            target_stat = resolved_target.stat()
        except FileNotFoundError:
            issues.append(_make_issue("missing_file", declared.path))
            continue
        except OSError as error:
            issues.append(_read_error(declared.path, "stat_before", error))
            continue

        if not stat.S_ISREG(target_stat.st_mode):
            issues.append(_make_issue("not_regular_file", declared.path))
            continue
        path_before = _Fingerprint.from_stat(target_stat)

        digest = hashlib.sha256()
        actual_size_bytes = 0
        try:
            source = resolved_target.open("rb")
        except FileNotFoundError:
            issues.append(_make_issue("file_changed_during_read", declared.path))
            continue
        except OSError as error:
            issues.append(_read_error(declared.path, "open", error))
            continue

        pending_issue: VerificationIssue | None = None
        entered_source = False
        try:
            with source as opened_source:
                entered_source = True
                _, pending_issue = _recheck_target(
                    logical_target,
                    resolved_target,
                    resolved_root,
                    declared.path,
                    "stat_before",
                )

                if pending_issue is None:
                    try:
                        opened_before = _Fingerprint.from_stat(
                            os.fstat(opened_source.fileno())
                        )
                    except OSError as error:
                        pending_issue = _read_error(
                            declared.path, "stat_before", error
                        )

                if pending_issue is None:
                    try:
                        while True:
                            chunk = opened_source.read(_READ_CHUNK_SIZE)
                            if not chunk:
                                break
                            actual_size_bytes += len(chunk)
                            digest.update(chunk)
                    except OSError as error:
                        pending_issue = _read_error(declared.path, "read", error)

                if pending_issue is None:
                    try:
                        opened_after = _Fingerprint.from_stat(
                            os.fstat(opened_source.fileno())
                        )
                    except OSError as error:
                        pending_issue = _read_error(
                            declared.path, "stat_after", error
                        )
        except OSError as error:
            if pending_issue is None:
                operation = "read" if entered_source else "open"
                pending_issue = _read_error(declared.path, operation, error)

        if pending_issue is not None:
            issues.append(pending_issue)
            continue

        resolved_after, path_issue = _recheck_target(
            logical_target,
            resolved_target,
            resolved_root,
            declared.path,
            "stat_after",
        )
        if path_issue is not None:
            issues.append(path_issue)
            continue

        try:
            path_after = _Fingerprint.from_stat(resolved_after.stat())
        except FileNotFoundError:
            issues.append(_make_issue("file_changed_during_read", declared.path))
            continue
        except OSError as error:
            issues.append(_read_error(declared.path, "stat_after", error))
            continue

        if not (
            path_before == opened_before == opened_after == path_after
            and actual_size_bytes == path_before.size
        ):
            issues.append(_make_issue("file_changed_during_read", declared.path))
            continue

        checked_count += 1
        actual_sha256 = digest.hexdigest()
        size_matches = actual_size_bytes == declared.size_bytes
        hash_matches = actual_sha256 == declared.sha256
        if not size_matches:
            issues.append(
                _make_issue(
                    "size_mismatch",
                    declared.path,
                    expected_size_bytes=declared.size_bytes,
                    actual_size_bytes=actual_size_bytes,
                )
            )
        if not hash_matches:
            issues.append(
                _make_issue(
                    "hash_mismatch",
                    declared.path,
                    expected_sha256=declared.sha256,
                    actual_sha256=actual_sha256,
                )
            )
        if size_matches and hash_matches:
            matching_count += 1

    return _result(declared_count, checked_count, matching_count, issues)


def verify_artifact_root(
    manifest: V1BaselineManifest,
    root: str | PathLike[str],
) -> VerificationResult:
    return _verify_files(root, manifest.artifact_files)


def verify_analysis_root(
    manifest: V1BaselineManifest,
    root: str | PathLike[str],
) -> VerificationResult:
    return _verify_files(root, manifest.analysis_files)
