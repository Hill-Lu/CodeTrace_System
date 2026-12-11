"""Tree-sitter 解析服务：提取类、接口、枚举、函数和方法代码块。"""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from tree_sitter import Language, Parser
import tree_sitter_python
import tree_sitter_java
import tree_sitter_javascript
import tree_sitter_typescript

from app.models import CodeChunk, FileRecord, FIXED_LINE_CHUNK_MODE, STRUCTURED_CHUNK_MODE


GRAMMARS = {
    "python": Language(tree_sitter_python.language()),
    "java": Language(tree_sitter_java.language()),
    "javascript": Language(tree_sitter_javascript.language()),
    "typescript": Language(tree_sitter_typescript.language_typescript()),
    "tsx": Language(tree_sitter_typescript.language_tsx()),
}

# 语言之间名称不同的类、接口、枚举和命名空间节点。
CLASS_CATEGORIES = {
    "class_definition": "class",
    "class_declaration": "class",
    "abstract_class_declaration": "class",
    "interface_declaration": "interface",
    "enum_declaration": "enum",
    "record_declaration": "record",
    "annotation_type_declaration": "annotation",
    "internal_module": "namespace",
}
METHOD_NODES = {
    "method_definition", "method_declaration", "constructor_declaration",
    "compact_constructor_declaration", "method_signature", "abstract_method_signature",
}
FUNCTION_NODES = {
    "function_definition", "function_declaration", "generator_function_declaration",
    "function_expression",
}
CALLABLE_VALUE_NODES = {"arrow_function", "function_expression", "lambda"}
CALLABLE_CONTAINER_NODES = {"variable_declarator", "public_field_definition", "field_definition", "pair", "assignment", "assignment_expression"}
MAX_FIXED_LINES = 80


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ParserService:
    """统一封装五种 Tree-sitter grammar 的符号提取规则。"""

    def parse_file(self, file: FileRecord) -> list[CodeChunk]:
        chunks, _root = self.parse_file_with_tree(file)
        return chunks

    def parse_file_with_tree(self, file: FileRecord) -> tuple[list[CodeChunk], Any | None]:
        """解析源码并返回代码块与语法树根节点，便于后续符号关系抽取复用单次解析结果。"""
        # Tree-sitter 语法树解析失败时不丢弃源码，而是切换为固定行数后备分块。
        if file.content is None or not file.content.strip():
            return [], None
        source = file.content.encode("utf-8")
        try:
            tree = Parser(GRAMMARS[file.language]).parse(source)
            # 有语法错误时不返回不可靠的半截符号，统一使用后备块。
            if tree.root_node.has_error:
                raise ValueError("语法树包含语法错误")
            found: list[tuple[Any, Any, str, str | None, Any]] = []

            def walk(node: Any, scopes: tuple[tuple[str, str], ...] = (), range_node: Any | None = None, suppress_callable: bool = False) -> None:
                # 装饰器节点包住真正的类或函数，使用装饰器的完整范围保存源码。
                if node.type == "decorated_definition":
                    definition = node.child_by_field_name("definition")
                    if definition is not None:
                        walk(definition, scopes, node, suppress_callable)
                    return

                category = self._category(node, scopes, suppress_callable)
                symbol = self._symbol(node, source) if category else None
                actual_range = range_node if range_node is not None else node
                parent = scopes[-1][0] if scopes else None
                if category:
                    found.append((actual_range, node, category, symbol, parent))

                next_scopes = scopes
                if category and symbol and category in {"class", "interface", "enum", "record", "annotation", "function", "method"}:
                    next_scopes = (*scopes, (symbol, category))

                # 变量、字段、对象属性本身就是可调用值的代码块；其子节点只用于发现嵌套符号。
                container_callable = node.type in CALLABLE_CONTAINER_NODES and self._callable_value(node) is not None
                for child in node.named_children:
                    walk(child, next_scopes, None, suppress_callable or container_callable)

            walk(tree.root_node)
            if not found:
                return self._fixed_chunks(file), None

            chunks: list[CodeChunk] = []
            for index, (range_node, _node, category, symbol, parent) in enumerate(found):
                content = source[range_node.start_byte:range_node.end_byte].decode("utf-8", "replace")
                start_line = range_node.start_point.row + 1
                end_line = range_node.end_point.row + (2 if range_node.end_point.column else 1)
                chunks.append(self._chunk(file, index, category, symbol, parent, start_line, max(start_line, end_line),
                                          range_node.start_point.column, range_node.end_point.column, content,
                                          STRUCTURED_CHUNK_MODE))
            file.parse_status = "parsed"
            return chunks, tree.root_node
        except (KeyError, ValueError, RuntimeError) as exc:
            file.parse_status = "fallback"
            file.error_message = str(exc)
            return self._fixed_chunks(file), None

    @staticmethod
    def _callable_value(node: Any) -> Any | None:
        """返回变量、字段、对象属性或赋值右侧的可调用节点。"""
        if node.type == "pair":
            return node.child_by_field_name("value") if node.child_by_field_name("value") and node.child_by_field_name("value").type in CALLABLE_VALUE_NODES else None
        value = node.child_by_field_name("value") or node.child_by_field_name("right")
        return value if value is not None and value.type in CALLABLE_VALUE_NODES else None

    def _category(self, node: Any, scopes: tuple[tuple[str, str], ...], suppress_callable: bool) -> str | None:
        if node.type in CLASS_CATEGORIES:
            return CLASS_CATEGORIES[node.type]
        if node.type in METHOD_NODES:
            return "method"
        if node.type in FUNCTION_NODES:
            return None if suppress_callable and node.type == "function_expression" else ("method" if scopes and scopes[-1][1] in {"class", "interface", "enum", "record", "annotation"} else "function")
        if node.type in CALLABLE_CONTAINER_NODES and self._callable_value(node) is not None:
            return "method" if scopes and scopes[-1][1] in {"class", "interface", "enum", "record", "annotation"} else "function"
        return None

    @staticmethod
    def _symbol(node: Any, source: bytes) -> str | None:
        name_node = node.child_by_field_name("name")
        if name_node is None and node.type == "pair":
            name_node = node.child_by_field_name("key")
        if name_node is None and node.type in {"assignment", "assignment_expression"}:
            name_node = node.child_by_field_name("left")
        if name_node is not None:
            text = source[name_node.start_byte:name_node.end_byte].decode("utf-8", "replace").strip()
            return text or None
        if node.type == "function_expression":
            return "default"
        return None

    def _fixed_chunks(self, file: FileRecord) -> list[CodeChunk]:
        lines = (file.content or "").splitlines(keepends=True)
        if not lines:
            return []
        file.parse_status = "fallback"
        return [self._chunk(file, index, "fallback", None, None, start + 1,
                            min(start + MAX_FIXED_LINES, len(lines)), 0, 0,
                            "".join(lines[start:start + MAX_FIXED_LINES]), FIXED_LINE_CHUNK_MODE)
                for index, start in enumerate(range(0, len(lines), MAX_FIXED_LINES))]

    @staticmethod
    def _chunk(file: FileRecord, index: int, node_type: str, symbol: str | None,
               parent: str | None, start: int, end: int, start_col: int, end_col: int,
               content: str, mode: str) -> CodeChunk:
        return CodeChunk(str(uuid4()), file.file_id, file.relative_path, file.language, index,
                         node_type, symbol, parent, start, end, start_col, end_col, content,
                         hashlib.sha256(content.encode("utf-8")).hexdigest(), mode, _now())
