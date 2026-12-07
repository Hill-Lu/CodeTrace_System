# CodeTrace

[![CI](https://github.com/Hill-Lu/CodeTrace_System/actions/workflows/ci.yml/badge.svg)](https://github.com/Hill-Lu/CodeTrace_System/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

CodeTrace 是一个面向 Windows 10/11（64 位）的桌面代码阅读与可追溯问答工具。它能够导入本地目录或 ZIP 压缩包项目，基于 Tree-sitter 对源码做结构化分块与向量索引，结合多维证据评估与可靠度计算生成带 `[n]` 源码引用与跳转定位的回答。

![CodeTrace 界面预览](docs/assets/app-screenshot.png)

## 主要功能

- **多语言导入与版本管理**：支持目录与 ZIP 导入及内容哈希去重复用，覆盖 Python、Java、JavaScript（含 JSX）、TypeScript 与 TSX 源码；自动识别 UTF-8 / GB18030 编码，跳过依赖及构建目录。
- **结构化分块与向量检索**：利用 Tree-sitter 提取类、方法与函数块（语法异常时自动回退固定行分块）及符号调用关系，使用 FAISS（自动回退 NumPy）本地检索并支持 SQLite 断点缓存复用。
- **证据评估与可追溯问答**：流式生成带 `[n]` 引用编号的回答，点击证据卡片或引用可直达源码文件与精确行号；程序独立核验要点覆盖度与回答可靠度。
- **本地安全与增量更新**：使用 Windows DPAPI 加密存储本地模型 API 密钥，SQLite 启用 WAL 模式；支持基于 Ed25519 签名的安全增量更新与启动握手回滚。

## 系统处理流程

```mermaid
flowchart LR
    A["导入项目与版本判定<br/>(目录 / ZIP + SHA-256)"] --> B["Tree-sitter 结构化分块<br/>(失败回退固定行分块)"]
    B --> C["向量化与混合检索<br/>(FAISS / NumPy + 符号关系)"]
    C --> D["多维证据评估<br/>(分批评分 + 校准 + 可靠度)"]
    D --> E["流式可追溯问答<br/>([n] 引用定位 + SQLite 持久化)"]
```

## 运行与开发环境要求

- **终端用户安装包**：Windows 10 / Windows 11（64 位），无需安装 Python 或额外运行库。
- **源码运行 / 测试环境**：Windows 10 / 11（64 位）、Python 3.13（64 位）。
- **正式打包环境**：Windows x64、**CPython 3.13.12（64 位）**、Inno Setup 6（`ISCC.exe`）与 [`packaging/requirements-build.lock`](packaging/requirements-build.lock)。
- **外部模型服务**：代码浏览无需模型 API；代码向量化与问答需在「设置 → 模型与 API 配置」中填写 OpenAI 兼容 Chat 服务与阿里云百炼 `text-embedding-v4` Embedding 服务凭据。

## 本地源码运行

```powershell
git clone https://github.com/Hill-Lu/CodeTrace_System.git
cd CodeTrace_System
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```

## 运行自动化测试

测试套件全部基于离线桩件与临时目录运行，无需联网，也不消耗模型 API 额度：

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

如需统计覆盖率（安装 `coverage` 后）：

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
.\.venv\Scripts\python.exe -m coverage run --source=app,ui,tools,main.py --omit="tools/render_*_screenshots.py,app/runtime/runtime_smoke.py" -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m coverage report -m
```

## Windows 安装包构建与发布

1. **安装锁定构建依赖**（需使用 CPython 3.13.12 x64）：

   ```powershell
   py -3.13 -m venv .build-venv
   .\.build-venv\Scripts\python.exe -m pip install -r .\packaging\requirements-build.lock
   ```

2. **生成安装包**：
   - 开发构建（关闭应用内更新）：
     ```powershell
     .\.build-venv\Scripts\python.exe .\tools\build_windows.py --development --iscc "C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
     ```
   - 正式签名构建（先离线生成密钥对，切勿把私钥提交到仓库）：
     ```powershell
     .\.build-venv\Scripts\python.exe .\tools\release.py keygen --directory E:\CodeTraceKeys
     .\packaging\build.ps1 -PublicKey E:\CodeTraceKeys\release.public.key -Iscc "C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
     ```

3. **运行冻结产物冒烟测试**（不访问用户数据或付费 API）：

   ```powershell
   .\release-output\install\versions\2.0.1\CodeTraceApp.exe --runtime-smoke .\smoke-report.json
   ```

完整服务端静态发布（宝塔面板 / Ubuntu Nginx）、签名清单生成与运维排障请参阅 [CodeTrace 部署方案与管理员手册](docs/deployment-admin-manual.md)。

## 代码与文档目录

| 路径 | 用途 |
| --- | --- |
| `main.py` | 桌面应用主入口，连接界面交互与后台任务控制器 |
| `app/` | 核心业务逻辑：`projects/`（导入解析）、`retrieval/`（向量检索）、`qa/`（评估问答）、`storage/`（SQLite 与 DPAPI 密钥）、`updates/`（签名更新）、`runtime/`（任务与冒烟） |
| `ui/` | PySide6 窗口、工作区面板、问答气泡、设置、主题与更新状态组件 |
| `packaging/` | Inno Setup 安装器脚本（`CodeTrace_System.iss`）、构建脚本与锁定依赖 |
| `tools/` | Windows 构建（`build_windows.py`）、启动器（`launcher.py`）、更新器（`updater.py`）与签名发布工具（`release.py`） |
| `tests/` | 单元测试、集成测试与 Qt `offscreen` 界面回归测试套件 |
| `docs/schema.sql` | SQLite 运行时数据库建表与索引参考脚本 |
| `docs/deployment-admin-manual.md` | 构建、静态服务器部署与管理员运维手册 |
| `requirements.txt` | 源码运行与测试基础 Python 依赖 |

## 开源许可

本项目采用 [MIT License](LICENSE) 开源。
