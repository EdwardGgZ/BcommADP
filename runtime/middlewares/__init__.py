# -*- coding: utf-8 -*-
"""starter 侧自定义中间件包（对齐 SDK 1.3.5 的 registry 协议）。

每个件一个模块，模块顶层暴露 ``build(ctx)`` 工厂（registry 唯一调用入口，
参数内化在模块 ``_DEFAULTS``，装配顺序即 ``MIDDLEWARE_MODULES`` 声明顺序）。
``MIDDLEWARE_NAME`` / ``validate_params`` 保留作自检与文档说明。

whl 不认识模块里的类名、文件名、参数名。新增件只需在 ``MIDDLEWARE_MODULES``
追加模块路径，不需要改 whl，也不再有 middlewares.yml。
"""
