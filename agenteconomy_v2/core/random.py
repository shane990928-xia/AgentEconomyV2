from __future__ import annotations

import hashlib
import json
import random
from dataclasses import dataclass


@dataclass(frozen=True)
class SeedManager:
    root_seed: int

    def derive_seed(self, stream: str, step: int | str = 0) -> int:
        payload = json.dumps(
            [self.root_seed, stream, step],
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
        digest = hashlib.blake2b(payload, digest_size=8).digest()
        return int.from_bytes(digest, "big", signed=False)

    def rng(self, stream: str, step: int | str = 0) -> random.Random:
        return random.Random(self.derive_seed(stream, step))
