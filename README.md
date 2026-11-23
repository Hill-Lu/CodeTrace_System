# CodeTrace

CodeTrace 是一个 Windows 桌面代码阅读和问答工具。它能导入本地目录或 ZIP 项目，帮助你浏览源码、理解代码逻辑，并从回答中的引用跳转到对应文件和行号。

## 主要功能

- 导入和管理项目版本，浏览 Python、Java、JavaScript、TypeScript 和 TSX 源码。
- 生成代码向量，按问题检索相关代码，并流式生成带源码依据的回答。
- 查看代码证据和回答可靠度，按项目版本保存和恢复问答历史。

## 本地运行

推荐使用 Windows 10 或 11 和 Python 3.13（64 位）。在 PowerShell 中执行：

```powershell
git clone https://github.com/Hill-Lu/CodeTrace_System.git
cd CodeTrace_System
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```

启动后可直接导入项目并浏览代码。要使用代码问答，请在「设置」中配置 Chat 和 Embedding 服务，然后为当前项目版本生成向量。

## 代码目录

| 路径 | 用途 |
| --- | --- |
| `main.py` | 启动桌面程序，连接界面与业务逻辑 |
| `app/` | 项目管理、源码解析、检索、问答和数据存储 |
| `ui/` | 窗口、问答面板、设置和主题 |
| `packaging/assets/CodeTrace_System.ico` | 程序启动使用的图标 |
| `requirements.txt` | Python 依赖 |
