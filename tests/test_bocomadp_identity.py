"""智能体身份与存储契约单元测试。"""

from __future__ import annotations

import asyncio
from unittest import TestCase

from bocomadp.identity import (
    AgentIdentity,
    InvalidAgentCodeError,
    InvalidSdkAgentIdError,
    validate_agent_code,
    validate_sdk_agent_id,
)
from bocomadp.ids import normalize_agent_code, to_agent_code
from bocomadp.storage import (
    InMemoryRepository,
    PlatformRepository,
    get_repository,
    new_repository,
    reset_repository,
)


class IdentityTests(TestCase):
    SDK_ID = "20261202120000" + "a" * 18

    def test_agent_code_validation(self) -> None:
        self.assertEqual(validate_agent_code(" research_qa "), "research_qa")
        self.assertEqual(to_agent_code("research_qa"), "research_qa")
        self.assertEqual(normalize_agent_code("research_qa"), "research_qa")
        with self.assertRaises(InvalidAgentCodeError):
            validate_agent_code("bad code")

    def test_sdk_agent_id_validation(self) -> None:
        self.assertEqual(validate_sdk_agent_id(self.SDK_ID), self.SDK_ID)
        with self.assertRaises(InvalidSdkAgentIdError):
            validate_sdk_agent_id("research_qa")

    def test_agent_identity_roundtrip(self) -> None:
        identity = AgentIdentity.create("research_qa", self.SDK_ID, "问答")
        self.assertEqual(
            AgentIdentity.from_record(identity.to_record()), identity
        )
        with self.assertRaises(InvalidSdkAgentIdError):
            AgentIdentity.create("research_qa", "short", "问答")


class RepositoryTests(TestCase):
    def test_memory_repository_contract(self) -> None:
        self.assertIsInstance(new_repository("memory"), PlatformRepository)

    def test_unknown_backend(self) -> None:
        with self.assertRaises(ValueError):
            new_repository("unknown")

    def test_repository_is_process_singleton(self) -> None:
        # 版本服务每次请求都取仓储，必须复用同一连接/会话，避免连接靠 GC 回收
        reset_repository()
        try:
            self.assertIs(get_repository(), get_repository())
        finally:
            reset_repository()

    def test_identity_and_binding_upsert(self) -> None:
        async def scenario() -> tuple[dict, dict]:
            repository = InMemoryRepository()
            await repository.upsert_identity(
                "research_qa", "20261202120000" + "a" * 18, "问答"
            )
            binding = await repository.bind_scene("research", "research_qa", "v20261202.1")
            await repository.commit()
            return await repository.get_identity("research_qa"), binding

        identity, binding = asyncio.run(scenario())
        self.assertEqual(identity["agent_code"], "research_qa")
        self.assertEqual(binding["scene_code"], "research")
