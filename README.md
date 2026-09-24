# AST System

基于 AST 分块的多语言代码语义检索与可追溯问答系统。当前版本已经完成项目导入、源码扫描、AST 分块、SQLite 持久化和代码定位界面，正在进入向量检索与问答阶段。

## 当前已完成

### 项目导入与版本

- 支持选择本地项目目录。
- 支持导入 ZIP 项目。
- ZIP 解压内容按项目和压缩包哈希保存到应用数据目录，程序重启后仍可查看。
- 校验 ZIP 路径，拒绝绝对路径、`..` 路径和越界文件。
- 忽略 `.git`、`.venv`、`node_modules`、`target`、`.gradle` 等依赖和构建目录。
- 限制 ZIP 文件数量和解压总大小，并跳过符号链接与常见二进制构建产物。
- 同一项目相同内容会复用已有版本；内容变化时创建新的 `v1`、`v2` 版本。

### 文件扫描与 AST

- 扫描 Python、Java、JavaScript 和 TypeScript/TSX 源文件。
- 记录相对路径、绝对路径、语言、编码、文件大小和 SHA-256。
- 使用 Tree-sitter 提取类、函数和方法代码块。
- 语法错误或无法建立 AST 时，按固定行数生成后备代码块。
- 保存代码块的符号名、父级符号、起止行号、源码内容和解析方式。

### SQLite 数据层

- 自动创建 `projects`、`project_versions`、`files`、`code_chunks` 表。
- 建立对话、消息、证据、证据评分和设置预留表。
- 启用外键约束，版本删除时级联清理文件和代码块。
- 独立建库脚本位于 [docs/schema.sql](docs/schema.sql)。

### 当前界面

- 左侧显示项目文件树。
- 中间显示源码和同步滚动的行号栏。
- 下方 AST 表格显示文件路径、语言、节点类型、函数/类名、起止行号和解析方式。
- AST 表格和源码区域通过垂直分隔条调整高度，表格可以拖到底部隐藏并恢复。
- 点击文件或代码块可以打开源码，点击代码块会跳转到起始行。
- 右上角显示项目名称和当前版本号。

## 当前尚未接入

- Embedding API 和代码块向量生成。
- FAISS 或其他向量索引及语义相似度检索。
- Chat API 驱动的代码问答。
- 回答引用代码块的证据链和证据评分。
- 导入过程中逐阶段的进度条、失败文件列表和错误详情面板。
- 重新扫描按钮、版本历史管理界面和版本对比功能。
- 完整的自动化验收测试集。

## 推荐实施顺序

1. 完善导入体验：增加实时进度、失败文件明细和重新扫描入口。
2. 实现代码块 Embedding，并按 `version_id`、`chunk_id` 和 `chunk_hash` 管理向量。
3. 接入 FAISS，完成自然语言问题到相关代码块的检索。
4. 接入 Chat API，生成带文件路径、符号名和行号证据的回答。
5. 增加版本历史、索引重建和端到端测试。

## 环境与启动

建议使用 Python 3.11 或更高版本。当前项目已经在 Python 3.13 环境下验证过界面启动和核心交互。

```powershell
.\.venv313\Scripts\Activate.ps1
pip install -r requirements.txt
python main.py
```

SQLite 数据库默认保存在：

```text
%LOCALAPPDATA%\ASTSystem\data\ast_system.sqlite3
```

ZIP 解压缓存默认保存在：

```text
%LOCALAPPDATA%\ASTSystem\projects
```

## 文档

- `docs/schema.sql`：SQLite 数据库手动建表脚本。（可忽略）
- `app/database.py`：py文件自动建表脚本。
- `docs/项目当前进度与下一步计划.docx`：当前已完成、未完成内容和后续开发计划。
