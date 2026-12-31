"""原平台自定义 MCP 迁移后的配置契约测试。"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from bocomagent.manage.parsers import parse_mcp_configs

from bocomadp.adapters.bocomagent.mcp_env_config import (
    ENV_MCP_FILENAME,
    GUWP_TOKEN_PLACEHOLDER,
    build_env_mcp_servers,
    render_env_mcps,
)
from bocomadp.adapters.bocomagent.startup import EnvMcpConfigStartup

CONFIG_ROOT = Path(__file__).resolve().parents[1] / "runtime" / "agent_configs"


def _rows_by_code(root: Path) -> dict[str, dict]:
    rows = {}
    for row in parse_mcp_configs(root)["tool_config"]:
        row = dict(row)
        row["tool_config"] = json.loads(row["tool_config"] or "{}")
        rows[row["tool_code"]] = row
    return rows


class CustomMcpConfigTests(TestCase):
    def test_business_mcps_one_file_per_mcp(self) -> None:
        """7 个业务 MCP 一文件一条（原 custom_business_mcps.json 已删除）。"""
        rows = _rows_by_code(CONFIG_ROOT)
        expected = {
            "audit_report": "http://12.244.163.169:8089/mcp",
            "nfds-aiscene": (
                "http://12.244.108.141:4000/NFDS.NFDS-AISCENE.V-1.0/mcp"
            ),
            "nfds-aiscene-pam": (
                "http://12.244.108.141:4000/NFDS.NFDS-AISCENE.V-1.0/pam/mcp"
            ),
            "tpss-bmps": (
                "http://12.244.115.99:8096/TPSS.TPSS-BMPS.V-1.0/mcp"
            ),
        }
        for code, base_url in expected.items():
            self.assertIn(code, rows)
            row = rows[code]
            self.assertEqual(row["tool_type"], "mcp_http")
            self.assertEqual(row["status"], 1)
            self.assertEqual(row["tool_config"]["baseUrl"], base_url)
            self.assertEqual(row["tool_config"]["type"], "streamable_http")
        self.assertEqual(
            rows["tpss-bmps"]["tool_config"]["headers"],
            {"Jumpcloud-Env": "BASE"},
        )

    def test_gateway_mcps_use_placeholder_token(self) -> None:
        for code in ("in-line-tool-gateway", "zwbl-1", "MNITqueryCuslnfoOnline"):
            headers = _rows_by_code(CONFIG_ROOT)[code]["tool_config"]["headers"]
            self.assertIn("agent-key", headers)
            self.assertEqual(headers["guwp-token"], "__GUWP_TOKEN_DYNAMIC__")

    def test_browser_use_stdio_is_declared_but_inactive(self) -> None:
        row = _rows_by_code(CONFIG_ROOT)["browser-use"]
        self.assertEqual(row["tool_type"], "mcp_stdio")
        self.assertEqual(row["status"], 0)
        self.assertEqual(row["tool_config"]["command"], "npx")
        self.assertEqual(row["tool_config"]["args"], ["@playwright/mcp@latest"])


class EnvMcpConfigTests(TestCase):
    def test_memory_and_amap_use_sdk_gateway_contract(self) -> None:
        servers = build_env_mcp_servers(
            {
                "MEMORY_MCP_URL": "http://mem.local/EAGP.EAGP-AGENT.V-1.0/mcp?packageKey=k",
                "MEMORY_MCP_AGENT_KEY": "agent-key-value",
                "MEMORY_MCP_TIMEOUT_SECONDS": "45",
                "AMAP_API_KEY": "amap-key",
            }
        )
        self.assertEqual(set(servers), {"euvd-memory", "amap"})
        memory = servers["euvd-memory"]
        self.assertEqual(memory["type"], "streamableHttp")
        self.assertEqual(memory["timeout"], 45.0)
        self.assertEqual(
            memory["headers"],
            {
                "agent-key": "agent-key-value",
                "mcp-protocol-version": "2025-03-26",
                "guwp-token": GUWP_TOKEN_PLACEHOLDER,
            },
        )
        self.assertEqual(
            servers["amap"]["baseUrl"],
            "https://mcp.amap.com/mcp?key=amap-key",
        )

    def test_missing_env_produces_no_servers(self) -> None:
        self.assertEqual(
            build_env_mcp_servers({"MEMORY_MCP_URL": "http://mem.local/mcp"}),
            {},
        )
        self.assertEqual(
            build_env_mcp_servers({"MEMORY_MCP_AGENT_KEY": "key"}),
            {},
        )

    def test_render_is_idempotent_and_parsed_by_sdk(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "tool" / "mcp" / ENV_MCP_FILENAME
            env = {
                "MEMORY_MCP_URL": "http://mem.local/mcp?packageKey=k",
                "MEMORY_MCP_AGENT_KEY": "key",
                "MEMORY_MCP_PROTOCOL_VERSION": "",
                "MEMORY_MCP_TIMEOUT_SECONDS": "not-a-number",
                "AMAP_API_KEY": "amap-key",
            }
            render_env_mcps(env, root)
            self.assertTrue(target.is_file())
            written = json.loads(target.read_text(encoding="utf-8"))
            self.assertEqual(
                written["mcpServers"]["euvd-memory"]["headers"]["mcp-protocol-version"],
                "2025-03-26",
            )
            self.assertEqual(
                written["mcpServers"]["euvd-memory"]["timeout"], 30.0
            )
            rows = _rows_by_code(root)
            self.assertEqual(rows["euvd-memory"]["tool_type"], "mcp_http")
            self.assertEqual(rows["euvd-memory"]["status"], 1)
            self.assertEqual(rows["amap"]["tool_type"], "mcp_http")
            self.assertEqual(
                rows["euvd-memory"]["tool_config"]["headers"]["guwp-token"],
                GUWP_TOKEN_PLACEHOLDER,
            )

            render_env_mcps({}, root)
            self.assertFalse(target.exists())
            self.assertEqual(_rows_by_code(root), {})

    def test_render_reads_app_env_with_process_env_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app_env = {
                "MEMORY_MCP_URL": "http://mem.local/mcp",
                "MEMORY_MCP_AGENT_KEY": "from-app-env",
                "AMAP_API_KEY": "",
            }
            with patch(
                "bocomagent.common.config_source.app_env_values",
                return_value=app_env,
            ), patch.dict(
                os.environ,
                {"MEMORY_MCP_AGENT_KEY": "from-process-env"},
                clear=False,
            ):
                servers = render_env_mcps(root=root)
                self.assertEqual(
                    servers["euvd-memory"]["headers"]["agent-key"],
                    "from-process-env",
                )
                self.assertNotIn("amap", servers)

    def test_startup_step_runs_before_manage_seed(self) -> None:
        self.assertLess(EnvMcpConfigStartup().order(), 200)
        with patch(
            "bocomadp.adapters.bocomagent.mcp_env_config.render_env_mcps"
        ) as mocked:
            import asyncio

            asyncio.run(EnvMcpConfigStartup().init(None))  # type: ignore[arg-type]
            mocked.assert_called_once_with()
