"""平台侧技能服务。

技能分两层：

- **公共技能**：真源是 SDK manage 的 ``skills`` 资源（``skill_config``）+ 共享
  技能目录（``skill_dir``），由内置资产灌库或显式发布写入；
- **私有技能**：平台侧按用户隔离存储（``platform_skills``，``user_id + name``
  唯一），SKILL.md 与配套文件保存在同一条记录；绑定关系存于
  ``platform_agent_skills``。私有技能不改写共享目录与 SDK ``skill_config``，
  可绑定到本人智能体并通过私有技能中间件参与对话。

上传、工作台创建、SkillHub 下载全部先落当前用户私有空间；只有显式发布
才进入公共技能库。HTTP 路由与运行期工具共用本服务。
"""

from __future__ import annotations

import base64
import binascii
import io
import logging
import re
import tarfile
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

from ..adapters.bocomagent import get_skill_hub
from ..ids import normalize_agent_code
from ..sdk.manage_client import ManageClient, ManageClientError

logger = logging.getLogger("bocomadp.skill_service")

SKILL_CODE_RE = re.compile(r"^\w[\w-]{0,99}$")
SKILLS_DOMAIN = "skills"
AGENT_SKILLS_DOMAIN = "agent_skills"


class SkillServiceError(ValueError):
    """技能服务参数或上游内容异常。"""


class SkillNotFoundError(SkillServiceError):
    """目标技能或记录不存在。"""


class SkillConflictError(SkillServiceError):
    """技能编码冲突或重复创建。"""


class SkillForbiddenError(SkillServiceError):
    """当前用户无权操作目标技能或智能体。"""


def _pick_skill_code(*candidates: Any) -> str:
    for candidate in candidates:
        text = str(candidate or "").strip()
        if text and SKILL_CODE_RE.fullmatch(text):
            return text
    return ""


def _frontmatter(text: str) -> dict[str, str]:
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end < 0:
        return {}
    meta: dict[str, str] = {}
    for line in text[3:end].splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip().lower()
        value = value.strip().strip("\"'")
        if key and value:
            meta[key] = value
    return meta


def _skill_view(item: dict[str, Any]) -> dict[str, Any]:
    """SDK manage 技能行（可能驼峰）转平台内部 snake 视图。"""
    code = str(item.get("skill_code") or item.get("skillCode") or "")
    status = item.get("status")
    enabled = status == 1 if status is not None else bool(item.get("enabled", True))
    tools = item.get("mcp_tools")
    if tools is None:
        tools = item.get("mcpTools")
    if tools is None:
        tools = item.get("tools") or []
    return {
        "skill_code": code,
        "skill_name": str(item.get("skill_name") or item.get("skillName") or code),
        "description": str(item.get("description") or ""),
        "status": "ONLINE" if enabled else "OFFLINE",
        "enabled": enabled,
        "mcp_tools": list(tools or []),
        "version": item.get("version"),
        "skill_dir": item.get("skill_dir") or item.get("skillDir"),
        "source": item.get("source") or "sdk",
        "private": False,
    }


def _hub_card_view(item: dict[str, Any]) -> dict[str, Any]:
    """交心技能市场卡片（上游字段）转平台内部 snake 视图。"""
    code = str(item.get("name") or "")
    versions = item.get("versions") or []
    latest = next((v for v in versions if v.get("latest")), {})
    version = latest.get("version") or ""
    return {
        "card_id": code,
        "skill_code": code,
        "slug": code,
        "name": code,
        "display_name": str(item.get("displayName") or code),
        "summary": str(item.get("displayDescription") or ""),
        "description": str(item.get("description") or ""),
        "labels": list(item.get("labels") or []),
        "download_count": item.get("downloadCount", 0),
        "star_count": item.get("starCount", 0),
        "rating_avg": item.get("ratingAvg", 0),
        "publisher_name": str(item.get("developerName") or ""),
        "namespace": str(item.get("namespaceName") or ""),
        "version": version,
        "headline_version": {"version": version},
        "published_version": {"version": version},
    }


def _extract_hub_cards(result: Any) -> tuple[list[dict[str, Any]], int]:
    if not isinstance(result, dict):
        return [], 0
    body = result.get("RSP_BODY")
    payload = body.get("result") if isinstance(body, dict) else None
    if not isinstance(payload, dict):
        return [], 0
    cards = payload.get("list") or []
    total = (payload.get("pageCond") or {}).get("total", len(cards))
    return [card for card in cards if isinstance(card, dict)], int(total)


def _hub_failure(result: Any) -> str:
    if not isinstance(result, dict):
        return ""
    head = result.get("RSP_HEAD")
    if not isinstance(head, dict):
        return ""
    if str(head.get("TRAN_SUCCESS", "1")) == "1":
        return ""
    body = result.get("RSP_BODY")
    detail = head.get("TRAN_MSG")
    if not detail and isinstance(body, dict):
        detail = body.get("errorMsg")
    return str(detail or "技能市场返回业务失败")


def _extract_hub_content(result: Any) -> str:
    if not isinstance(result, dict):
        return ""
    body = result.get("RSP_BODY")
    raw = body.get("result") if isinstance(body, dict) else None
    if isinstance(raw, dict):
        raw = raw.get("content") or raw.get("skillMd") or raw.get("markdown")
    return raw if isinstance(raw, str) else ""


def _safe_member(name: str) -> str | None:
    path = PurePosixPath(str(name).replace("\\", "/"))
    if path.is_absolute() or ".." in path.parts:
        return None
    return path.as_posix()


def _read_archive(archive_format: str, raw: bytes) -> dict[str, bytes]:
    """读取 zip / tar / tar.gz 技能归档为 ``{相对路径: 字节}``。"""
    fmt = (archive_format or "").lower()
    entries: dict[str, bytes] = {}
    try:
        if fmt in ("zip", "") and zipfile.is_zipfile(io.BytesIO(raw)):
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                for name in archive.namelist():
                    if not name.endswith("/"):
                        entries[name] = archive.read(name)
            return entries
        mode = "r:gz" if fmt in ("tar.gz", "tgz") else "r:*"
        with tarfile.open(fileobj=io.BytesIO(raw), mode=mode) as archive:
            for member in archive.getmembers():
                if not member.isfile():
                    continue
                extracted = archive.extractfile(member)
                if extracted is not None:
                    entries[member.name] = extracted.read()
        return entries
    except (zipfile.BadZipFile, tarfile.TarError, OSError) as exc:
        raise SkillServiceError("技能包格式无效") from exc


def _package_from_entries(
    entries: dict[str, bytes],
) -> tuple[str, str, dict[str, bytes]]:
    candidates = [
        name for name in entries if PurePosixPath(name).name == "SKILL.md"
    ]
    if not candidates:
        raise SkillServiceError("技能包中缺少 SKILL.md")
    target = sorted(candidates, key=lambda n: (n.count("/"), len(n)))[0]
    prefix = PurePosixPath(target).parent
    files: dict[str, bytes] = {}
    for name, data in entries.items():
        safe = _safe_member(name)
        if safe is None:
            continue
        path = PurePosixPath(safe)
        if str(prefix) not in ("", "."):
            if prefix not in path.parents:
                continue
            rel = path.relative_to(prefix).as_posix()
        else:
            rel = path.as_posix()
        if rel:
            files[rel] = data
    try:
        markdown = entries[target].decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SkillServiceError("SKILL.md 必须为 UTF-8 文本") from exc
    folder = prefix.name if str(prefix) not in ("", ".") else ""
    return markdown, folder, files


def _parse_package(
    filename: str, raw: bytes
) -> tuple[str, str, dict[str, bytes]]:
    """解析 SKILL.md 或技能归档，返回 ``(markdown, folder, files)``。"""
    lowered = (filename or "").lower()
    if lowered.endswith((".zip", ".tar", ".tar.gz", ".tgz")):
        archive_format = (
            "zip"
            if lowered.endswith(".zip")
            else "tar.gz"
            if lowered.endswith((".tar.gz", ".tgz"))
            else "tar"
        )
        return _package_from_entries(_read_archive(archive_format, raw))
    try:
        markdown = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SkillServiceError("技能文件必须为 UTF-8 文本或技能压缩包") from exc
    return markdown, "", {"SKILL.md": raw}


def _encode_files(files: dict[str, bytes]) -> dict[str, str]:
    return {
        rel: base64.b64encode(data).decode("ascii")
        for rel, data in files.items()
        if rel != "SKILL.md"
    }


def _decode_files(files: dict[str, str]) -> dict[str, bytes]:
    decoded: dict[str, bytes] = {}
    for rel, raw in files.items():
        try:
            decoded[rel] = base64.b64decode(raw.encode("ascii"))
        except (binascii.Error, ValueError):
            continue
    return decoded


async def load_runtime_skills(
    user_id: str, agent_code: str, repository: Any = None
) -> list[dict[str, Any]]:
    """读取会话用户绑定到指定智能体的私有技能（含正文与文件）。"""
    operator = str(user_id or "").strip()
    if not operator or operator.lower() == "anonymous":
        return []
    repo = repository
    if repo is None:
        from ..products.store import get_product_repository

        repo = get_product_repository()
    bindings = await repo.list(
        AGENT_SKILLS_DOMAIN,
        filters={"user_id": operator, "agent_code": agent_code},
    )
    skills: list[dict[str, Any]] = []
    for binding in bindings:
        code = str(binding.get("skill_code") or "")
        records = await repo.list(
            SKILLS_DOMAIN, filters={"user_id": operator, "name": code}
        )
        if records:
            skills.append(_private_view(records[0], detail=True))
    return skills


def _private_view(record: dict[str, Any], *, detail: bool = False) -> dict[str, Any]:
    payload = record.get("payload") or {}
    code = str(record.get("name") or payload.get("skill_code") or "")
    view: dict[str, Any] = {
        "skill_code": code,
        "skill_name": str(payload.get("skill_name") or code),
        "description": str(payload.get("description") or ""),
        "status": "PRIVATE",
        "enabled": True,
        "mcp_tools": [],
        "version": None,
        "skill_dir": None,
        "source": str(payload.get("source") or "manual"),
        "private": True,
        "visibility": "private",
    }
    if detail:
        view["markdown"] = str(payload.get("markdown") or "")
        files = _decode_files(payload.get("files") or {})
        rendered: list[dict[str, str]] = []
        for path in sorted(files):
            data = files[path]
            try:
                text = data.decode("utf-8")
                rendered.append(
                    {"path": path, "encoding": "utf-8", "content": text}
                )
            except UnicodeDecodeError:
                rendered.append(
                    {
                        "path": path,
                        "encoding": "base64",
                        "content": base64.b64encode(data).decode("ascii"),
                    }
                )
        view["files"] = rendered
    return view


class SkillService:
    """技能市场、公私技能存储与 Agent 技能绑定的统一入口。"""

    def __init__(
        self,
        client: ManageClient,
        *,
        repository: Any = None,
        hub: Any = None,
    ) -> None:
        self.client = client
        self._repository = repository
        self._hub = hub

    def _repo(self) -> Any:
        if self._repository is None:
            from ..products.store import get_product_repository

            self._repository = get_product_repository()
        return self._repository

    def _hub_port(self) -> Any:
        return self._hub or get_skill_hub()

    # ── 公共技能（SDK skill_config + 共享目录）──────────────────

    async def list_skills(self, keyword: str | None = None) -> dict[str, Any]:
        result = await self.client.list_resources("skills", keyword=keyword)
        items = [_skill_view(item) for item in (result.get("items") or [])]
        return {"items": items, "total": int(result.get("total", len(items)))}

    async def get_skill(self, skill_code: str) -> dict[str, Any]:
        item = await self.client.get_resource("skills", skill_code)
        return _skill_view(item if isinstance(item, dict) else {})

    async def delete_skill(self, skill_code: str) -> Any:
        return await self.client.delete_resource("skills", skill_code)

    async def _public_skill_exists(self, skill_code: str) -> bool:
        result = await self.client.list_resources("skills", keyword=skill_code)
        for item in result.get("items") or []:
            if not isinstance(item, dict):
                continue
            code = str(item.get("skill_code") or item.get("skillCode") or "")
            if code == skill_code:
                return True
        return False

    # ── SkillHub 查询 ───────────────────────────────────────────

    async def list_hub_cards(
        self,
        *,
        keyword: str = "",
        page: int = 1,
        size: int = 20,
        label: str = "",
        sort: str = "",
        login_name: str = "",
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "keyword": keyword,
            "page": max(page, 1),
            "size": size,
        }
        if label:
            payload["labelSlugs"] = label
        if sort:
            payload["sort"] = sort
        try:
            result = await self.client.list_skill_hub(
                payload, login_name=login_name
            )
        except ManageClientError as exc:
            detail = str(exc.detail)[:200]
            logger.warning("SkillHub 不可用，降级为空列表: %s", detail)
            return {"items": [], "total": 0, "degraded": True, "detail": detail}
        failure = _hub_failure(result)
        if failure:
            detail = failure[:200]
            logger.warning("SkillHub 业务失败，降级为空列表: %s", detail)
            return {"items": [], "total": 0, "degraded": True, "detail": detail}
        raw_cards, total = _extract_hub_cards(result)
        return {
            "items": [_hub_card_view(card) for card in raw_cards],
            "total": total,
            "degraded": False,
        }

    async def get_hub_content(
        self, card_id: str, *, login_name: str = ""
    ) -> str:
        result = await self.client.get_skill_hub_content(
            {"name": card_id}, login_name=login_name
        )
        failure = _hub_failure(result)
        if failure:
            raise SkillServiceError(failure)
        return _extract_hub_content(result)

    # ── 私有技能（平台按用户隔离）──────────────────────────────

    @staticmethod
    def _require_user(user_id: str) -> str:
        operator = str(user_id or "").strip()
        if not operator:
            raise SkillServiceError("缺少当前用户身份")
        return operator

    async def _get_private_record(
        self, user_id: str, skill_code: str
    ) -> dict[str, Any] | None:
        records = await self._repo().list(
            SKILLS_DOMAIN,
            filters={"user_id": user_id, "name": skill_code},
        )
        return records[0] if records else None

    async def list_my_skills(
        self, user_id: str, keyword: str | None = None
    ) -> dict[str, Any]:
        operator = self._require_user(user_id)
        records = await self._repo().list(
            SKILLS_DOMAIN, filters={"user_id": operator}
        )
        items = [_private_view(record) for record in records]
        query = (keyword or "").strip().lower()
        if query:
            items = [
                item
                for item in items
                if query in item["skill_code"].lower()
                or query in item["skill_name"].lower()
                or query in item["description"].lower()
            ]
        return {"items": items, "total": len(items)}

    async def list_available_skills(
        self, user_id: str, keyword: str | None = None
    ) -> dict[str, Any]:
        """公共技能 + 当前用户私有技能的统一清单视图。"""
        operator = self._require_user(user_id)
        private_items = (await self.list_my_skills(operator, keyword))["items"]
        public_items: list[dict[str, Any]] = []
        try:
            public = await self.list_skills(keyword)
            public_items = public["items"]
        except ManageClientError:
            logger.warning("读取公共技能清单失败，仅返回私有技能")
        items = [*private_items, *public_items]
        return {"items": items, "total": len(items)}

    async def get_my_skill(
        self, user_id: str, skill_code: str, *, detail: bool = True
    ) -> dict[str, Any]:
        operator = self._require_user(user_id)
        record = await self._get_private_record(operator, skill_code)
        if record is None:
            raise SkillNotFoundError(f"私有技能不存在: {skill_code}")
        return _private_view(record, detail=detail)

    async def create_private_skill(
        self,
        user_id: str,
        skill_code: str,
        *,
        skill_name: str = "",
        description: str = "",
        markdown: str = "",
        files: dict[str, bytes] | None = None,
        source: str = "manual",
    ) -> dict[str, Any]:
        operator = self._require_user(user_id)
        code = str(skill_code or "").strip()
        if not SKILL_CODE_RE.fullmatch(code):
            raise SkillServiceError(
                "skill_code 必须以字母、数字或下划线开头，仅含字母、数字、下划线、短横线，最长 100 位"
            )
        package = dict(files or {})
        if not markdown and "SKILL.md" in package:
            try:
                markdown = package["SKILL.md"].decode("utf-8")
            except UnicodeDecodeError as exc:
                raise SkillServiceError("SKILL.md 必须为 UTF-8 文本") from exc
        if not markdown.strip():
            raise SkillServiceError("SKILL.md 内容不能为空")
        package["SKILL.md"] = markdown.encode("utf-8")
        meta = _frontmatter(markdown)
        name = (skill_name or meta.get("name") or code).strip()
        desc = (description or meta.get("description") or "").strip()
        if await self._get_private_record(operator, code) is not None:
            raise SkillConflictError(f"私有技能已存在: {code}")
        if await self._public_skill_exists(code):
            raise SkillConflictError(f"技能编码与公共技能冲突: {code}")
        from ..products.store import new_id, now_iso

        payload = {
            "skill_name": name,
            "description": desc,
            "source": source,
            "markdown": markdown,
            "files": _encode_files(package),
        }
        timestamp = now_iso()
        record = {
            "id": new_id(),
            "user_id": operator,
            "name": code,
            "payload": payload,
            "created_at": timestamp,
            "updated_at": timestamp,
        }
        await self._repo().insert(SKILLS_DOMAIN, record)
        return _private_view(record, detail=True)

    async def create_private_from_upload(
        self,
        user_id: str,
        filename: str,
        raw: bytes,
        *,
        skill_code: str = "",
        skill_name: str = "",
        description: str = "",
    ) -> dict[str, Any]:
        if not raw:
            raise SkillServiceError("技能文件为空")
        markdown, folder, files = _parse_package(filename, raw)
        meta = _frontmatter(markdown)
        stem = Path(filename or "skill").stem
        code = _pick_skill_code(skill_code, meta.get("name"), folder, stem)
        if not code:
            raise SkillServiceError(
                "无法从技能文件解析合法 skill_code（需字母、数字、下划线、短横线）"
            )
        name = (skill_name or meta.get("name") or code).strip()
        desc = (description or meta.get("description") or "").strip()
        return await self.create_private_skill(
            user_id,
            code,
            skill_name=name,
            description=desc,
            markdown=markdown,
            files=files,
            source="upload",
        )

    async def install_from_hub(
        self,
        user_id: str,
        card_id: str,
        *,
        skill_code: str = "",
        name: str = "",
        description: str = "",
        namespace_slug: str = "Global",
        version: str | None = None,
        login_name: str = "",
    ) -> dict[str, Any]:
        """下载 SkillHub 技能到当前用户私有空间，不写公共技能库。"""
        operator = self._require_user(user_id)
        try:
            archive_format, raw = await self._hub_port().download_archive(
                card_id,
                namespace_slug=namespace_slug,
                version=version,
                login_name=login_name,
            )
        except Exception as exc:  # noqa: BLE001 - 上游失败转可读错误
            raise SkillServiceError(f"技能市场下载失败: {exc}") from exc
        markdown, folder, files = _package_from_entries(
            _read_archive(archive_format, raw)
        )
        meta = _frontmatter(markdown)
        preferred = (
            skill_code
            or meta.get("name")
            or folder
            or card_id
        ).strip()
        code = _pick_skill_code(skill_code, meta.get("name"), folder, card_id)
        if not code:
            raise SkillServiceError(
                f"技能市场技能名无法作为技能编码: {preferred or card_id}"
            )
        skill_name = (name or meta.get("name") or card_id).strip()
        desc = (description or meta.get("description") or "").strip()
        return await self.create_private_skill(
            operator,
            code,
            skill_name=skill_name,
            description=desc,
            markdown=markdown,
            files=files,
            source="skillhub",
        )

    async def delete_private_skill(self, user_id: str, skill_code: str) -> None:
        operator = self._require_user(user_id)
        record = await self._get_private_record(operator, skill_code)
        if record is None:
            raise SkillNotFoundError(f"私有技能不存在: {skill_code}")
        bindings = await self._repo().list(
            AGENT_SKILLS_DOMAIN,
            filters={"user_id": operator, "skill_code": skill_code},
        )
        for binding in bindings:
            await self._repo().delete(AGENT_SKILLS_DOMAIN, binding["id"])
        await self._repo().delete(SKILLS_DOMAIN, record["id"])

    # ── 私有技能绑定（platform_agent_skills）──────────────────

    async def _agent_owner(self, agent_code: str) -> str:
        from .agent_service import AgentService

        agent = await AgentService(self.client).get_agent(
            normalize_agent_code(agent_code)
        )
        return str(agent.get("created_by") or "").strip()

    async def _ensure_agent_owner(self, user_id: str, agent_code: str) -> str:
        operator = self._require_user(user_id)
        owner = await self._agent_owner(agent_code)
        if owner != operator:
            raise SkillForbiddenError(
                f"当前用户无权操作智能体 {agent_code} 的技能绑定"
            )
        return normalize_agent_code(agent_code)

    async def bind_private(
        self, user_id: str, agent_code: str, skill_code: str
    ) -> dict[str, Any]:
        operator = self._require_user(user_id)
        code = await self._ensure_agent_owner(operator, agent_code)
        if await self._get_private_record(operator, skill_code) is None:
            raise SkillNotFoundError(f"私有技能不存在: {skill_code}")
        existing = await self._repo().list(
            AGENT_SKILLS_DOMAIN,
            filters={"agent_code": code, "skill_code": skill_code},
        )
        if existing:
            return {
                "agent_code": code,
                "skill_code": skill_code,
                "private": True,
                "bound": True,
            }
        from ..products.store import new_id, now_iso

        timestamp = now_iso()
        await self._repo().insert(
            AGENT_SKILLS_DOMAIN,
            {
                "id": new_id(),
                "user_id": operator,
                "agent_code": code,
                "skill_code": skill_code,
                "payload": {},
                "created_at": timestamp,
                "updated_at": timestamp,
            },
        )
        return {
            "agent_code": code,
            "skill_code": skill_code,
            "private": True,
            "bound": True,
        }

    async def list_bound_private(
        self, user_id: str, agent_code: str
    ) -> list[dict[str, Any]]:
        operator = self._require_user(user_id)
        code = normalize_agent_code(agent_code)
        bindings = await self._repo().list(
            AGENT_SKILLS_DOMAIN,
            filters={"user_id": operator, "agent_code": code},
        )
        views: list[dict[str, Any]] = []
        for binding in bindings:
            record = await self._get_private_record(
                operator, str(binding.get("skill_code") or "")
            )
            if record is not None:
                views.append(_private_view(record))
        return views

    async def runtime_skills_for(
        self, user_id: str, agent_code: str
    ) -> list[dict[str, Any]]:
        """运行期会话可见的私有技能：必须同时属于当前用户且绑定到该智能体。"""
        return await load_runtime_skills(user_id, agent_code, self._repo())

    # ── 公共/私有统一绑定入口 ─────────────────────────────────

    async def bind_for_user(
        self,
        agent_code: str,
        skill_code: str,
        *,
        user_id: str,
        skill_name: str | None = None,
    ) -> Any:
        operator = self._require_user(user_id)
        if await self._get_private_record(operator, skill_code) is not None:
            return await self.bind_private(operator, agent_code, skill_code)
        code = await self._ensure_agent_owner(operator, agent_code)
        return await self.bind(code, skill_code, skill_name)

    async def bind_many_for_user(
        self, agent_code: str, skill_codes: list[str], *, user_id: str
    ) -> list[str]:
        for skill_code in skill_codes:
            await self.bind_for_user(
                agent_code, skill_code, user_id=user_id
            )
        return skill_codes

    async def unbind_for_user(
        self, agent_code: str, skill_code: str, *, user_id: str
    ) -> Any:
        operator = self._require_user(user_id)
        code = await self._ensure_agent_owner(operator, agent_code)
        bindings = await self._repo().list(
            AGENT_SKILLS_DOMAIN,
            filters={"user_id": operator, "agent_code": code, "skill_code": skill_code},
        )
        for binding in bindings:
            await self._repo().delete(AGENT_SKILLS_DOMAIN, binding["id"])
        profile = await self.client.get_profile(code)
        profile_codes = self._profile_skill_codes(profile)
        if skill_code in profile_codes:
            return await self.unbind(code, skill_code)
        return {"agent_code": code, "skill_code": skill_code, "unbound": True}

    @staticmethod
    def _profile_skill_codes(profile: Any) -> list[str]:
        if not isinstance(profile, dict):
            return []
        return ManageClient._skill_codes(profile.get("skills") or [])

    async def split_skill_codes(
        self, user_id: str, skill_codes: list[str]
    ) -> tuple[list[str], list[str]]:
        """把技能编码列表拆成 ``(公共技能, 私有技能)``。"""
        operator = self._require_user(user_id)
        public: list[str] = []
        private: list[str] = []
        for raw in skill_codes:
            code = str(raw or "").strip()
            if not code:
                continue
            if await self._get_private_record(operator, code) is not None:
                private.append(code)
            else:
                public.append(code)
        return public, private

    async def purge_agent_bindings(self, agent_code: str) -> None:
        code = normalize_agent_code(agent_code)
        rows = await self._repo().list(
            AGENT_SKILLS_DOMAIN, filters={"agent_code": code}
        )
        for row in rows:
            await self._repo().delete(AGENT_SKILLS_DOMAIN, row["id"])

    async def replace_private_bindings(
        self, user_id: str, agent_code: str, skill_codes: list[str]
    ) -> None:
        operator = self._require_user(user_id)
        code = await self._ensure_agent_owner(operator, agent_code)
        existing = await self._repo().list(
            AGENT_SKILLS_DOMAIN,
            filters={"user_id": operator, "agent_code": code},
        )
        existing_codes = {str(item.get("skill_code") or "") for item in existing}
        wanted = set(skill_codes)
        for item in existing:
            if str(item.get("skill_code") or "") not in wanted:
                await self._repo().delete(AGENT_SKILLS_DOMAIN, item["id"])
        for skill_code in skill_codes:
            if skill_code not in existing_codes:
                await self.bind_private(operator, code, skill_code)

    # ── 公共技能绑定（SDK profile）────────────────────────────

    async def bind(
        self,
        agent_code: str,
        skill_code: str,
        skill_name: str | None = None,
    ) -> Any:
        return await self.client.bind_skill_via_profile(
            normalize_agent_code(agent_code), skill_code, skill_name
        )

    async def bind_many(self, agent_code: str, skill_codes: list[str]) -> Any:
        return await self.client.bind_skills_via_profile(
            normalize_agent_code(agent_code), skill_codes
        )

    async def unbind(self, agent_code: str, skill_code: str) -> Any:
        return await self.client.unbind_skill_via_profile(
            normalize_agent_code(agent_code), skill_code
        )

    async def list_bound(self, agent_code: str) -> Any:
        return await self.client.list_resources(
            "agent-skills", keyword=normalize_agent_code(agent_code)
        )
