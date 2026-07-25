from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from typing import Any, TextIO

from . import (
    ManifestValidationError,
    load_v1_baseline,
    verify_analysis_root,
    verify_artifact_root,
)


class _UsageError(ValueError):
    pass


class _ArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        self._print_message(f"{self.prog}: error: {message}\n", sys.stderr)
        raise _UsageError(message)


def _write_json(value: dict[str, Any], stream: TextIO | None = None) -> None:
    if stream is None:
        stream = sys.stdout
    stream.write(
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            allow_nan=False,
        )
        + "\n"
    )


def _parser() -> argparse.ArgumentParser:
    parser = _ArgumentParser(prog="python -m agenteconomy_v2.baselines")
    subparsers = parser.add_subparsers(dest="command", required=True)
    verify = subparsers.add_parser("verify")
    verify.add_argument("--manifest", required=True)
    verify.add_argument("--artifact-root", required=True)
    verify.add_argument("--source-root")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    try:
        arguments = _parser().parse_args(argv)
    except _UsageError:
        _write_json(
            {
                "report_schema_version": 1,
                "overall_status": "invalid_request",
                "error_code": "usage_error",
            }
        )
        return 2

    try:
        manifest = load_v1_baseline(arguments.manifest)
    except ManifestValidationError as error:
        print(str(error), file=sys.stderr)
        _write_json(
            {
                "report_schema_version": 1,
                "overall_status": "invalid_request",
                "error_code": "invalid_manifest",
            }
        )
        return 2
    artifact_result = verify_artifact_root(manifest, arguments.artifact_root)
    analysis_result = None
    if arguments.source_root is not None:
        analysis_result = verify_analysis_root(manifest, arguments.source_root)

    complete = analysis_result is not None
    all_ok = artifact_result.ok and (
        analysis_result is None or analysis_result.ok
    )
    report = {
        "report_schema_version": 1,
        "baseline_id": manifest.baseline_id,
        "verification_scope": "complete" if complete else "artifact_only",
        "artifact_status": "ok" if artifact_result.ok else "failed",
        "analysis_status": (
            "not_requested"
            if analysis_result is None
            else "ok" if analysis_result.ok else "failed"
        ),
        "overall_status": (
            "complete_ok"
            if complete and all_ok
            else "artifact_only_ok" if all_ok else "failed"
        ),
        "artifact_result": artifact_result.to_dict(),
        "analysis_result": (
            None if analysis_result is None else analysis_result.to_dict()
        ),
    }
    _write_json(report)
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
