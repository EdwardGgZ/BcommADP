"""SDK 装配自检测试（mock SDK，不依赖真实 whl）。"""

from types import ModuleType
from unittest import TestCase
from unittest.mock import MagicMock, patch

from bocomadp.bootstrap import assert_agent_factories, ensure_patch_ready


def _sdk_modules_with_pool(pool: MagicMock) -> dict[str, ModuleType]:
    agent_pool_module = ModuleType("bocomagent.executor.factory.agent_pool")
    agent_pool_module.get_agent_pool = lambda: pool  # type: ignore[attr-defined]
    factory = ModuleType("bocomagent.executor.factory")
    factory.agent_pool = agent_pool_module  # type: ignore[attr-defined]
    executor = ModuleType("bocomagent.executor")
    executor.factory = factory  # type: ignore[attr-defined]
    sdk = ModuleType("bocomagent")
    sdk.executor = executor  # type: ignore[attr-defined]
    return {
        "bocomagent": sdk,
        "bocomagent.executor": executor,
        "bocomagent.executor.factory": factory,
        "bocomagent.executor.factory.agent_pool": agent_pool_module,
    }


class BootstrapTests(TestCase):
    def test_ensure_patch_ready_calls_patch_toolkit(self):
        fake = MagicMock()
        toolkit_compat = ModuleType("bocomagent.common.toolkit_compat")
        toolkit_compat.patch_toolkit = fake  # type: ignore[attr-defined]
        common = ModuleType("bocomagent.common")
        common.toolkit_compat = toolkit_compat  # type: ignore[attr-defined]
        sdk = ModuleType("bocomagent")
        sdk.common = common  # type: ignore[attr-defined]

        with patch.dict(
            "sys.modules",
            {
                "bocomagent": sdk,
                "bocomagent.common": common,
                "bocomagent.common.toolkit_compat": toolkit_compat,
            },
        ):
            ensure_patch_ready()

        fake.assert_called_once()

    def test_assert_agent_factories_ok(self):
        pool = MagicMock()
        pool.size.return_value = 3
        with patch.dict("sys.modules", _sdk_modules_with_pool(pool)):
            self.assertEqual(assert_agent_factories(), 3)

    def test_assert_agent_factories_empty(self):
        pool = MagicMock()
        pool.size.return_value = 0
        with patch.dict("sys.modules", _sdk_modules_with_pool(pool)):
            with self.assertRaisesRegex(RuntimeError, "agent_factories"):
                assert_agent_factories()
