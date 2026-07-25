import unittest

from agenteconomy_v2.runtime import (
    BoundEntity,
    BoundEnvModule,
    BoundPolicy,
    EntityRegistry,
    EnvModuleRegistration,
    EnvModuleRegistry,
    ExecutionPlan,
    ExecutionPlanCompiler,
    PolicyRegistration,
    PolicyRegistry,
    RuntimeAssemblyError,
    RuntimeContext,
    RuntimeExecutionError,
)
from agenteconomy_v2.scheduler import Scheduler, StepResult


class PublicApiTest(unittest.TestCase):
    def test_runtime_and_scheduler_public_exports_are_importable(self):
        exported = (
            BoundEntity,
            BoundEnvModule,
            BoundPolicy,
            EntityRegistry,
            EnvModuleRegistration,
            EnvModuleRegistry,
            ExecutionPlan,
            ExecutionPlanCompiler,
            PolicyRegistration,
            PolicyRegistry,
            RuntimeAssemblyError,
            RuntimeContext,
            RuntimeExecutionError,
            Scheduler,
            StepResult,
        )
        for value in exported:
            with self.subTest(value=value):
                self.assertIsNotNone(value)


if __name__ == "__main__":
    unittest.main()
