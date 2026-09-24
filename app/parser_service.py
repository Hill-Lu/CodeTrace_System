"""Tree-sitter 解析服务：提取类、函数、方法和固定长度后备块。"""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from uuid import uuid4

from tree_sitter import Language, Parser
import tree_sitter_python
import tree_sitter_java
import tree_sitter_javascript
import tree_sitter_typescript

from .models import CodeChunk, FileRecord


GRAMMARS = {
    "python": Language(tree_sitter_python.language()),
    "java": Language(tree_sitter_java.language()),
    "javascript": Language(tree_sitter_javascript.language()),
    "typescript": Language(tree_sitter_typescript.language_typescript()),
    "tsx": Language(tree_sitter_typescript.language_tsx()),
}
CLASS_NODES = {"class_definition", "class_declaration"}
FUNCTION_NODES = {"function_definition", "function_declaration", "generator_function_declaration"}
METHOD_NODES = {"method_definition", "method_declaration", "constructor_declaration"}
MAX_FIXED_LINES = 80


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ParserService:
    def parse_file(self, file: FileRecord) -> list[CodeChunk]:
        # AST 解析失败时不丢弃源码，而是切换为固定行数后备分块。
        if file.content is None or not file.content.strip():
            return []
        source = file.content.encode("utf-8")
        try:
            tree = Parser(GRAMMARS[file.language]).parse(source)
            # Tree-sitter 报告语法错误时进入后备模式，保证文件仍可检索。
            if tree.root_node.has_error:
                raise ValueError("AST 包含语法错误")
            found: list[tuple[object, str, str | None, str | None]] = []

            def walk(node, parent: str | None = None) -> None:
                node_type = node.type
                symbol = None
                category = None
                if node_type in CLASS_NODES:
                    category = "class"
                elif node_type in METHOD_NODES:
                    category = "method"
                elif node_type in FUNCTION_NODES:
                    category = "method" if parent else "function"
                elif node_type == "variable_declarator":
                    value = node.child_by_field_name("value")
                    if value is not None and value.type in {"arrow_function", "function_expression"}:
                        category = "method" if parent else "function"
                if category:
                    name_node = node.child_by_field_name("name")
                    symbol = source[name_node.start_byte:name_node.end_byte].decode("utf-8", "replace") if name_node else None
                    found.append((node, category, symbol, parent))
                next_parent = symbol if category == "class" and symbol else parent
                for child in node.named_children:
                    walk(child, next_parent)

            walk(tree.root_node)
            if not found:
                return self._fixed_chunks(file)
            chunks = []
            for index, (node, category, symbol, parent) in enumerate(found):
                content = source[node.start_byte:node.end_byte].decode("utf-8", "replace")
                end_line = node.end_point.row + (1 if node.end_point.column else 0)
                chunks.append(self._chunk(file, index, category, symbol, parent,
                                          node.start_point.row + 1, max(node.start_point.row + 1, end_line),
                                          node.start_point.column, node.end_point.column, content, "ast"))
            file.parse_status = "parsed"
            return chunks
        except (KeyError, ValueError, RuntimeError) as exc:
            file.parse_status = "fallback"
            file.error_message = str(exc)
            return self._fixed_chunks(file)

    def _fixed_chunks(self, file: FileRecord) -> list[CodeChunk]:
        lines = (file.content or "").splitlines(keepends=True)
        if not lines:
            return []
        file.parse_status = "fallback"
        return [self._chunk(file, index, "fallback", None, None, start + 1,
                            min(start + MAX_FIXED_LINES, len(lines)), 0, 0,
                            "".join(lines[start:start + MAX_FIXED_LINES]), "fixed")
                for index, start in enumerate(range(0, len(lines), MAX_FIXED_LINES))]

    @staticmethod
    def _chunk(file: FileRecord, index: int, node_type: str, symbol: str | None,
               parent: str | None, start: int, end: int, start_col: int, end_col: int,
               content: str, mode: str) -> CodeChunk:
        return CodeChunk(str(uuid4()), file.file_id, file.relative_path, file.language, index,
                         node_type, symbol, parent, start, end, start_col, end_col, content,
                         hashlib.sha256(content.encode("utf-8")).hexdigest(), mode, _now())
