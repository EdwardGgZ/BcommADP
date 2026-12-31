"""OceanBase（MySQL 模式）DDL 方言兼容。

SDK 1.3.x 运行态表的微秒时间戳列编译为 ``DATETIME(6) DEFAULT (now())``：
MySQL 8 接受该写法，OceanBase 4.4 只接受 ``DEFAULT CURRENT_TIMESTAMP(6)``。
运行态 DDL 由 DBA 按 ``deploy/oceanbase/init/`` 人工执行（SQL 使用
``CURRENT_TIMESTAMP(6)``）；本模块保留为 SDK ORM 元数据在 OceanBase 上执行
``create_all``/DDL 时的方言兼容，列类型与精度保持不变，不修改 SDK 代码或表结构。
"""

from __future__ import annotations

from sqlalchemy import event, text
from sqlalchemy.sql.functions import Function
from sqlalchemy.sql.schema import DefaultClause

_installed = False


def install_oceanbase_ddl_compat() -> None:
    """注册微秒时间戳默认值的 DDL 重写（幂等）。"""
    global _installed
    if _installed:
        return

    from bocomagent.dao.database import Base

    @event.listens_for(Base.metadata, "before_create")
    def _rewrite_timestamp_defaults(metadata, connection, tables, **kw) -> None:
        dialect = connection.dialect
        for table in tables:
            for column in table.columns:
                default = column.server_default
                if default is None:
                    continue
                impl = column.type.dialect_impl(dialect)
                fsp = getattr(impl, "fsp", 0)
                if not fsp:
                    continue
                arg = default.arg
                if isinstance(arg, Function) and str(arg.name).lower() == "now":
                    column.server_default = DefaultClause(
                        text(f"CURRENT_TIMESTAMP({fsp})")
                    )

    _installed = True
