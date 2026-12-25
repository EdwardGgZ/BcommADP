"""工作区提示词与 SDK 真实附件链路一致性测试。"""

from __future__ import annotations

import unittest

from bocomadp.adapters.bocomagent.workspace.shared_pvc_workspace import (
    SharedPvcK8sWorkspace,
)
from bocomadp.products.tool_names import normalize_tool_name


class WorkspaceInstructionTests(unittest.TestCase):
    def test_instructions_match_sdk_attachment_markers(self) -> None:
        instructions = SharedPvcK8sWorkspace(session_id="s1").instructions

        self.assertIn("【文档内容提取】", instructions)
        self.assertIn("【附件地址】", instructions)
        self.assertIn("read_file 只能读取本地文本文件", instructions)
        for phantom in (
            "view_image_tool",
            '<context name="files">',
            "自动转换为 Markdown",
            "同名 .md",
            "base64 存于上传元数据",
        ):
            self.assertNotIn(phantom, instructions)

    def test_phantom_image_tool_not_in_legacy_aliases(self) -> None:
        self.assertEqual(normalize_tool_name("图片解析"), "图片解析")
        self.assertEqual(normalize_tool_name("view_image_tool"), "view_image_tool")


if __name__ == "__main__":
    unittest.main()
