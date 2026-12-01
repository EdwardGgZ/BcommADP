# -*- coding: utf-8 -*-
"""starter 侧自定义中间件包。

每个件一个模块，模块顶层只暴露三条通用协议：

- ``MIDDLEWARE_NAME``：别名，``middlewares.yml`` 的 ``use`` 用它；
- ``build(ctx, params)``：工厂，whl 唯一调用的入口；
- ``validate_params(params)``（可选）：启动期自检。

whl 不认识模块里的类名、文件名、参数名。新增件不需要改 whl。
"""
