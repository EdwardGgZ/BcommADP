"""SDK 端口实现：每个模块实现一个 ``bocomadp.sdk.ports`` 协议。

本子包只做 SDK 调用转发，不含平台业务状态；对外的工厂函数仍由根包
``bocomadp.adapters.bocomagent`` 延迟导出，业务层不直接 import 这里。
"""
