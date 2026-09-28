# AST System

基于 AST 分块的多语言代码语义检索与可追溯问答系统。当前版本已完成项目导入、AST 分块、SQLite 持久化、阿里云 Embedding 向量化和当前版本语义检索；Chat API 问答和证据评分安排在下一阶段。

## 当前已完成

### 项目导入与版本

- 支持本地项目目录和 ZIP 项目导入。
- ZIP 解压内容按项目和压缩包哈希保存到应用数据目录。
- 校验绝对路径、`..` 路径和解压目标越界。
- 忽略 `.git`、`.venv`、`node_modules`、`target`、`.gradle` 等目录。
- 限制 ZIP 文件数量和解压总大小，并跳过符号链接和常见二进制构建产物。
- 相同项目内容复用已有版本，内容变化时生成新的 `v1`、`v2` 版本。

### 文件扫描与 AST

- 扫描 Python、Java、JavaScript 和 TypeScript/TSX 文件。
- 记录相对路径、绝对路径、语言、编码、文件大小和 SHA-256。
- 使用 Tree-sitter 提取类、接口、枚举、记录、注解、命名空间、函数和方法代码块。
- 支持 Python 装饰器、异步函数、嵌套函数、lambda，以及 JavaScript/TypeScript 箭头函数、对象方法和默认导出函数。
- 语法错误时按固定行数生成后备代码块。
- 保存符号名、父级符号、起止行号、源码内容和解析方式。

### SQLite 数据层

- 自动创建 `projects`、`project_versions`、`files`、`code_chunks` 表。
- 自动创建 `vector_indexes` 和 `embeddings` 向量元数据表。
- 预留对话、消息、证据、证据评分和设置表。
- 启用外键约束，版本删除时级联清理关联记录。
- 独立建库脚本位于 [docs/schema.sql](docs/schema.sql)。

### Embedding 与语义检索

- 首次启动提供可跳过的 Embedding 配置向导。
- 支持保存百炼 API Key、WorkspaceId、接口地址、模型、维度、批大小和 Top-K 设置。
- 使用阿里云 `text-embedding-v4`，默认维度 1024，单批最多 10 个代码块。
- 当前版本代码块向量保存在本地 FAISS 索引中。
- FAISS 不可用时使用 JSON 向量文件后备检索。
- 输入自然语言问题后检索当前项目版本最相关的代码块。
- 检索结果显示路径、语言、节点、符号名、起止行号、解析方式和相似度。
- 点击检索结果仍可打开源码并定位到起始行。

### 可追溯代码问答

- 支持配置 OpenAI 兼容 Chat API，在语义检索后生成中文代码问答。
- 回答只接收当前项目版本检索到的代码块作为上下文，并以 [1] 形式引用证据。
- 问答会保存用户问题、回答、引用的代码块及基于平均相似度计算的证据可信度。
- API Key 仅保存在本机应用配置中，不写入项目文件或数据库。


### 当前界面

- 左侧显示项目文件树。
- 中间显示源码和同步滚动的行号栏。
- AST 表格和源码区域通过垂直分隔条调整高度，表格可以拖到底部隐藏并恢复。
- 右上角显示项目名称和当前版本号。
- 支持切换历史版本、重新扫描当前版本，并在解析失败时显示失败文件及原因。

## 仍可继续扩展

- 版本对比和索引重建界面。
- 更完整的自动化验收测试集与端到端 API 模拟测试。
- 可取消的导入和向量化任务。

## 环境与启动

建议使用 Python 3.11 或更高版本。当前项目在 Python 3.13 环境下验证过界面启动、Embedding 批处理、FAISS 索引和后备检索。

```powershell
.\.venv313\Scripts\Activate.ps1
pip install -r requirements.txt
python main.py
```

SQLite 数据库默认位置：

```text
%LOCALAPPDATA%\ASTSystem\data\ast_system.sqlite3
```

ZIP 解压缓存默认位置：

```text
%LOCALAPPDATA%\ASTSystem\projects
```

向量索引默认位置：

```text
%LOCALAPPDATA%\ASTSystem\indexes\{project_id}\{version_id}\index.faiss
```

## 相关文件

- `main.py`：桌面界面、配置向导、导入交互和语义检索。
- `app/database.py`：SQLite 初始化、向量元数据写入和查询。
- `app/embedding_service.py`：阿里云 Embedding 调用。
- `app/vector_service.py`：FAISS/JSON 向量索引和检索。
- `app/project_service.py`：目录和 ZIP 导入。
- `app/parser_service.py`：Tree-sitter AST 解析。
- `docs/schema.sql`：可独立执行的 SQLite 建库脚本。
