from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from typing import Any

from agenteconomy_v2.core.experiment_spec import ExperimentSpec


@dataclass(frozen=True)
class RunManifest:
    run_id: str
    root_seed: int
    experiment_hash: str
    code_hash: str = "unknown"
    data_hash: str = "unknown"
    policy_hash: str = "unknown"
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def for_experiment(
        cls,
        spec: ExperimentSpec,
        *,
        run_id: str,
        root_seed: int,
        code_hash: str = "unknown",
        data_hash: str = "unknown",
        policy_hash: str = "unknown",
        metadata: Mapping[str, Any] | None = None,
    ) -> RunManifest:
        if not isinstance(spec, ExperimentSpec):
            raise TypeError("spec must be an ExperimentSpec")
        if type(root_seed) is not int:
            raise TypeError("root_seed must be an exact integer")
        if root_seed not in spec.seeds:
            raise ValueError("root_seed is not declared by the experiment spec")
        if metadata is None:
            manifest_metadata: dict[str, Any] = {}
        elif isinstance(metadata, Mapping):
            manifest_metadata = dict(metadata)
        else:
            raise TypeError("metadata must be a mapping")

        return cls(
            run_id=run_id,
            root_seed=root_seed,
            experiment_hash=spec.content_hash(),
            code_hash=code_hash,
            data_hash=data_hash,
            policy_hash=policy_hash,
            metadata=manifest_metadata,
        )

    @property
    def experiment_spec_hash(self) -> str:
        return self.experiment_hash

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def content_hash(self) -> str:
        text = json.dumps(
            self.to_dict(),
            ensure_ascii=False,
            sort_keys=True,
            allow_nan=False,
        )
        return hashlib.sha256(text.encode("utf-8")).hexdigest()
