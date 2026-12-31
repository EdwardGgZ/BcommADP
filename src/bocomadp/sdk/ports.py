"""平台访问 SDK 能力的端口协议。

平台业务层只依赖本模块的 ``Protocol``，不直接 import 任何 ``bocomagent``
模块。更换框架时，只需在 ``bocomadp.adapters`` 下替换实现，业务代码不动。

端口分两类：
- 远程能力（manage API 等）：已有 HTTP 实现，见 ``bocomadp.sdk.manage_client``；
- 框架模型能力（配置策略校验、HITL 状态等）：依赖框架类型定义，实现放在
  ``bocomadp.adapters.bocomagent``；配置数据本身一律经 manage API 读写。
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class AgentDirectoryPort(Protocol):
    """Agent 配置的读取与写入（含 profile 聚合配置）。"""

    async def get_profile(self, agent_code: str) -> dict[str, Any] | None:
        """读取 Agent profile；不存在返回 ``None``。"""
        ...

    async def save_profile(
        self,
        agent_code: str,
        payload: dict[str, Any],
        *,
        operator: str = "bocomadp",
    ) -> None:
        """保存 Agent profile。"""
        ...


@runtime_checkable
class AgentConfigPort(Protocol):
    """Agent 配置块校验：以 SDK 的策略模型为唯一真源。

    平台对外只接受 SDK 认识的 ``memory / context / workspace / knowledge /
    telemetry`` 五块；写入前由适配器调用框架解析函数校验并归一化，避免无效配置入库后
    在运行态才暴露。
    """

    def validate(
        self, config: dict[str, Any], *, agent_code: str = ""
    ) -> dict[str, Any]:
        """校验并归一化配置块；未知块或非法字段抛 ``ValueError``。"""
        ...


@runtime_checkable
class RuntimeConfigPort(Protocol):
    """框架运行态配置（只读）。"""

    def faq_api_base_url(self) -> str:
        """知识检索服务地址；未配置返回空串。"""
        ...

    def faq_params(self) -> dict[str, Any]:
        """FAQ 检索全局参数（``FAQ_PARAMS`` 解析结果）。"""
        ...

    def faq_timeout(self) -> float:
        """FAQ 检索单次超时（秒）。"""
        ...

    def knowledge_api_base_url(self) -> str:
        """知识库混合检索服务地址；未配置返回空串。"""
        ...

    def knowledge_params(self) -> dict[str, Any]:
        """知识库检索全局参数（``KNOWLEDGE_PARAMS`` 解析结果）。"""
        ...

    def knowledge_timeout(self) -> float:
        """知识库检索单次超时（秒）。"""
        ...

    def workspace_enabled(self) -> bool:
        """全局 Workspace 沙箱开关。"""
        ...

    def oss_configured(self) -> bool:
        """对象存储是否已配置可用。"""
        ...


@runtime_checkable
class HitlStatusPort(Protocol):
    """HITL 人机确认状态。"""

    def enabled(self) -> bool:
        """HITL 桥是否已装配。"""
        ...

    async def pending_status(self, tool_call_id: str) -> str:
        """待确认单状态；不存在或不可用时返回空串。"""
        ...


@runtime_checkable
class UserOrgPort(Protocol):
    """用户机构归属查询。"""

    async def branch_names(self, user_code: str) -> tuple[str, ...]:
        """返回用户归属部门的 ``branchName`` 集合。"""
        ...


@runtime_checkable
class RuntimeToolsPort(Protocol):
    """把平台能力注册为框架运行期工具。"""

    async def register(
        self,
        name: str,
        func: Any,
        *,
        description: str,
        json_schema: dict[str, Any] | None,
        agent_codes: list[str] | None = None,
    ) -> None:
        """注册工具并可按 Agent 绑定。"""
        ...


@runtime_checkable
class RuntimeSyncPort(Protocol):
    """把已落库的智能体配置同步到运行态。"""

    async def reload_agent(self, agent_code: str) -> None:
        """刷新指定智能体的配置快照与工厂，使写后立即生效。"""
        ...


@runtime_checkable
class SessionContextPort(Protocol):
    """当前请求会话上下文（用于运行期身份识别）。"""

    def user_id(self) -> str:
        """当前会话用户标识；匿名或缺失返回空串。"""
        ...

    def session_id(self) -> str:
        """当前会话标识；缺失返回空串。"""
        ...

    def request_agent_code(self) -> str:
        """当前请求选中的智能体编码；缺失返回空串。"""
        ...

    def login_name(self) -> str:
        """当前会话用户的 OA 登录名；匿名或缺失返回空串。"""
        ...

    def params(self) -> dict[str, str]:
        """当前会话的全部服务端/透传参数（含 guwp_token 等）。"""
        ...


@runtime_checkable
class SkillHubPort(Protocol):
    """SkillHub 技能包下载（只取归档，不写公共技能库）。"""

    async def download_archive(
        self,
        name: str,
        *,
        namespace_slug: str = "Global",
        channel: str = "",
        version: str | None = None,
        login_name: str = "",
    ) -> tuple[str, bytes]:
        """下载技能归档，返回 ``(format, raw_bytes)``。"""
        ...


@runtime_checkable
class WorkspaceFilesPort(Protocol):
    """Workspace 文件链路（本地主机目录 / K8s 沙箱统一门面）。"""

    def enabled(self) -> bool:
        """全局 Workspace 沙箱开关。"""
        ...

    async def write_input(
        self,
        *,
        user_id: str,
        agent_code: str,
        session_id: str,
        isolation: str,
        filename: str,
        content: bytes,
    ) -> str | None:
        """把附件写入会话 workspace 的 inputs 目录，返回相对路径。"""
        ...

    async def list_outputs(
        self,
        *,
        user_id: str,
        agent_code: str,
        session_id: str,
        isolation: str,
    ) -> list[dict[str, Any]]:
        """列出会话 workspace 的 outputs 文件（name/size）。"""
        ...

    async def read_output(
        self,
        *,
        user_id: str,
        agent_code: str,
        session_id: str,
        isolation: str,
        filename: str,
    ) -> bytes | None:
        """读取会话 workspace 的 outputs 文件；不存在返回 ``None``。"""
        ...


@runtime_checkable
class BootstrapPort(Protocol):
    """框架装配自检。"""

    def patch_toolkit(self) -> None:
        """加载框架工具兼容层。"""
        ...

    def agent_factory_count(self) -> int:
        """返回已注册的 Agent 工厂数量。"""
        ...


@runtime_checkable
class KnowledgePort(Protocol):
    """平台自定义知识库检索端口（框架中立）。

    与 SDK 原生 ``config.knowledge`` 装配的 ``cross_search`` 工具职责不同：
    本端口是平台侧统一检索入口，供知识库管理路由与运行期检索工具共用；
    返回结构与 ``SearchService`` 一致，服务不可用时降级返回不可用结果。
    """

    async def search_knowledge(
        self, query: str, *, user_code: str = ""
    ) -> dict[str, Any]:
        """知识库混合检索，返回命中片段与来源信息。"""
        ...

    async def search_faq(
        self, query: str, *, user_code: str = ""
    ) -> dict[str, Any]:
        """FAQ 检索，只召回 FAQ 类型知识。"""
        ...
