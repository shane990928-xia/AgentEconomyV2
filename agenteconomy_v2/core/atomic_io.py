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
    temp_path: Path | None = None

    try:
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=str(target.parent),
            delete=False,
        ) as temp_file:
            temp_path = Path(temp_file.name)
            temp_file.write(text)
            temp_file.flush()
            os.fsync(temp_file.fileno())

        os.replace(temp_path, target)
    except BaseException:
        try:
            if temp_path is not None and temp_path.exists():
                temp_path.unlink()
        except OSError:
            pass
        raise
    else:
        if temp_path is not None and temp_path.exists():
            temp_path.unlink()


def atomic_write_json(path: str | Path, payload: dict[str, Any]) -> None:
    atomic_write_text(
        path,
        json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
            allow_nan=False,
        )
        + "\n",
    )


def append_jsonl_locked(
    path: str | Path,
    payload: dict[str, Any],
    lock_path: str | Path,
) -> None:
    target = Path(path)
    line = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        allow_nan=False,
    ) + "\n"
    target.parent.mkdir(parents=True, exist_ok=True)

    with FileLock(lock_path):
        with target.open("a", encoding="utf-8") as handle:
            handle.write(line)
            handle.flush()
            os.fsync(handle.fileno())
