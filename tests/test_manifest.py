from dataclasses import replace
import typing
import unittest

from agenteconomy_v2.core.experiment_spec import ExperimentSpec
from agenteconomy_v2.core.manifest import RunManifest


def _make_empty_experiment_spec():
    return ExperimentSpec.from_dict(
        {
            "schema_version": 1,
            "experiment": {"name": "empty", "seeds": [12345, 2026]},
            "timeline": {
                "initialization": {
                    "build_population": False,
                    "initial_matching": False,
                    "initial_accounting": False,
                },
                "preheat_months": 0,
                "recorded_months": 1,
                "analysis_burnin_months": 0,
                "measurement_months": 1,
            },
            "population": {
                "builder": {"component_id": "empty", "config": {}},
                "households": 0,
                "firms": 0,
            },
            "groups": {},
            "policy_bindings": [],
            "env_modules": [],
            "schedule": [],
            "metrics": [],
        }
    )


def _make_full_manifest(metadata=None):
    if metadata is None:
        metadata = {
            "scenario": "baseline",
            "parameters": {"tax_rate": 0.2, "transfer": 100},
            "tags": ["audit", "v2"],
        }
    return RunManifest(
        run_id="run-2026-07-25",
        root_seed=12345,
        experiment_hash="experiment-sha256",
        code_hash="code-sha256",
        data_hash="data-sha256",
        policy_hash="policy-sha256",
        metadata=metadata,
    )


class RunManifestTest(unittest.TestCase):
    def test_for_experiment_type_hints_are_resolvable(self):
        hints = typing.get_type_hints(RunManifest.for_experiment)

        self.assertIs(hints["spec"], ExperimentSpec)
        self.assertIs(hints["root_seed"], int)
        self.assertIs(hints["return"], RunManifest)

    def test_for_experiment_binds_spec_hash_and_serializes_existing_schema(self):
        spec = _make_empty_experiment_spec()

        manifest = RunManifest.for_experiment(
            spec,
            run_id="empty-12345",
            root_seed=12345,
            code_hash="code",
            data_hash="data",
            policy_hash="policy",
        )

        self.assertEqual(manifest.experiment_hash, spec.content_hash())
        self.assertEqual(manifest.experiment_spec_hash, spec.content_hash())
        self.assertEqual(manifest.root_seed, 12345)
        serialized = manifest.to_dict()
        self.assertEqual(serialized["experiment_hash"], spec.content_hash())
        self.assertNotIn("experiment_spec_hash", serialized)

    def test_for_experiment_requires_an_exact_declared_root_seed(self):
        spec = _make_empty_experiment_spec()

        with self.assertRaisesRegex(
            TypeError,
            "root_seed must be an exact integer",
        ):
            RunManifest.for_experiment(
                spec,
                run_id="empty-true",
                root_seed=True,
            )

        with self.assertRaisesRegex(
            ValueError,
            "root_seed is not declared",
        ):
            RunManifest.for_experiment(
                spec,
                run_id="empty-7777",
                root_seed=7777,
            )

    def test_for_experiment_requires_an_experiment_spec(self):
        with self.assertRaisesRegex(
            TypeError,
            "spec must be an ExperimentSpec",
        ):
            RunManifest.for_experiment(
                {},
                run_id="empty-12345",
                root_seed=12345,
            )

    def test_for_experiment_defensively_copies_metadata_mapping(self):
        metadata = {"scenario": "empty"}

        manifest = RunManifest.for_experiment(
            _make_empty_experiment_spec(),
            run_id="empty-12345",
            root_seed=12345,
            metadata=metadata,
        )
        metadata["scenario"] = "changed"

        self.assertEqual(manifest.metadata, {"scenario": "empty"})

    def test_for_experiment_requires_metadata_to_be_a_mapping(self):
        with self.assertRaisesRegex(
            TypeError,
            "metadata must be a mapping",
        ):
            RunManifest.for_experiment(
                _make_empty_experiment_spec(),
                run_id="empty-12345",
                root_seed=12345,
                metadata=[],
            )

    def test_content_hash_is_stable_and_metadata_order_independent(self):
        manifest = _make_full_manifest()
        same_content_with_reordered_metadata = _make_full_manifest(
            metadata={
                "tags": ["audit", "v2"],
                "parameters": {"transfer": 100, "tax_rate": 0.2},
                "scenario": "baseline",
            }
        )

        content_hash = manifest.content_hash()

        self.assertEqual(content_hash, manifest.content_hash())
        self.assertEqual(
            content_hash,
            same_content_with_reordered_metadata.content_hash(),
        )
        self.assertEqual(
            content_hash,
            "a27777cbec7743a3601d0f456ee872479467dc0436ec8b2db6ba6d5db9ebb443",
        )

    def test_content_hash_changes_when_any_manifest_content_changes(self):
        manifest = _make_full_manifest()
        changed_manifests = {
            "run_id": replace(manifest, run_id="run-2026-07-26"),
            "root_seed": replace(manifest, root_seed=54321),
            "experiment_hash": replace(manifest, experiment_hash="changed-experiment"),
            "code_hash": replace(manifest, code_hash="changed-code"),
            "data_hash": replace(manifest, data_hash="changed-data"),
            "policy_hash": replace(manifest, policy_hash="changed-policy"),
            "metadata": replace(
                manifest,
                metadata={
                    "scenario": "baseline",
                    "parameters": {"tax_rate": 0.2, "transfer": 101},
                    "tags": ["audit", "v2"],
                },
            ),
        }

        for field_name, changed_manifest in changed_manifests.items():
            with self.subTest(field=field_name):
                self.assertNotEqual(
                    manifest.content_hash(),
                    changed_manifest.content_hash(),
                )

    def test_content_hash_rejects_nonfinite_metadata_values(self):
        nonfinite_values = {
            "nan": float("nan"),
            "positive_infinity": float("inf"),
            "negative_infinity": float("-inf"),
        }

        for name, value in nonfinite_values.items():
            with self.subTest(value=name):
                manifest = RunManifest(
                    run_id="r1",
                    root_seed=12345,
                    experiment_hash="abc",
                    metadata={"value": value},
                )

                with self.assertRaises(ValueError):
                    manifest.content_hash()


if __name__ == "__main__":
    unittest.main()
