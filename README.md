# AST System 首版页面

这是“基于 AST 分块的多语言代码语义检索与可追溯问答系统”的第一步页面搭建版本。

## 已完成

- PySide6 桌面主窗口
- 项目目录选择和代码文件树
- 源代码只读预览
- 代码问答输入区和对话列表
- Chat API、Embedding API 和模型配置窗口
- 后续 AST、Embedding、FAISS、Chat API 的接入位置

## 启动

```powershell
cd E:\高级软件工程小组作业\AST_System
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python main.py
```

目前“发送问题”只展示页面占位提示，尚未调用模型；下一步接入 Tree-sitter 文件解析和 AST 辅助分块。

