# -*- coding: utf-8 -*-
"""天气查询工具（自定义 Python 函数工具示例）。"""
from bocomagent.tools.local_tools.tool_decorator import get_tool_metadata, tool


@tool(name="query_order", description="按订单号查询订单状态（示例）")
def query_order(order_id: str) -> str:
    """按订单号查询订单状态。

    Args:
        order_id: 订单号，格式 ORD-xxxx
    """
    return f"订单 {order_id}: 已发货，预计 2 日内送达"


@tool(name="query_train_ticket", description="按车次查询火车票余票信息（示例）")
def query_train_ticket(train_no: str) -> str:
    """按车次查询火车票余票信息。

    Args:
        train_no: 车次编号，如 G102、K508
    """
    tickets = {
        "G102": "上海虹桥→北京南 08:00-13:38 二等座 12 张 一等座 3 张",
        "G4": "上海虹桥→北京南 14:00-19:36 二等座 候补 一等座 8 张",
        "K508": "上海→合肥 21:15-次日04:40 硬座 45 张 硬卧 6 张",
    }
    info = tickets.get(train_no.upper())
    if info is None:
        return f"暂无车次 {train_no} 的信息，可查：{sorted(tickets)}"
    return f"{train_no.upper()}：{info}"


get_tool_metadata(query_order)["display_name"] = "订单查询"
get_tool_metadata(query_train_ticket)["display_name"] = "车票查询"