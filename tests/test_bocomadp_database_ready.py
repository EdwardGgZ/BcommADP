"""启动期数据库就绪等待的单元测试（不连真实 DB）。"""

from __future__ import annotations

import asyncio
import unittest
from unittest.mock import patch

from bocomadp.adapters.bocomagent import database_ready as dr


class DatabaseReadyTests(unittest.TestCase):
    def test_waits_until_both_targets_ready(self) -> None:
        attempts: dict[str, int] = {}

        async def fake_probe(dsn: str) -> None:
            label = "sdk" if "sdk" in dsn else "adp"
            attempts[label] = attempts.get(label, 0) + 1
            # SDK 库第 2 次才就绪，平台库第 1 次就绪。
            if label == "sdk" and attempts[label] < 2:
                raise RuntimeError("Server is initializing")

        with patch.object(dr, "_probe", side_effect=fake_probe), patch.object(
            dr, "_sdk_dsn", return_value="sdk-dsn"
        ), patch.object(
            dr.PlatformSettings, "from_env", return_value=type("S", (), {"dsn": lambda self: "adp-dsn"})()
        ), patch.object(
            dr, "_timeout_seconds", return_value=5.0
        ), patch.object(
            dr, "_interval_seconds", return_value=0.01
        ):
            asyncio.run(dr.wait_until_database_ready())

        self.assertEqual(attempts["sdk"], 2)
        self.assertEqual(attempts["adp"], 1)

    def test_raises_on_timeout(self) -> None:
        async def always_fail(dsn: str) -> None:
            raise RuntimeError("Server is initializing")

        with patch.object(dr, "_probe", side_effect=always_fail), patch.object(
            dr, "_sdk_dsn", return_value="sdk-dsn"
        ), patch.object(
            dr, "_timeout_seconds", return_value=0.05
        ), patch.object(
            dr, "_interval_seconds", return_value=0.01
        ):
            with self.assertRaisesRegex(RuntimeError, "未就绪"):
                asyncio.run(dr.wait_until_database_ready())

    def test_interval_has_floor(self) -> None:
        with patch.dict("os.environ", {"ADP_DB_READY_INTERVAL": "0"}):
            self.assertGreaterEqual(dr._interval_seconds(), 0.2)


if __name__ == "__main__":
    unittest.main()
