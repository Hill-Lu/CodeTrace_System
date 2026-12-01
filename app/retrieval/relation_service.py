"""从 Tree-sitter AST 提取轻量符号关系，目标不唯一时只保留名称。"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from tree_sitter import Parser

from app.models import STRUCTURED_CHUNK_MODE
from app.projects.parser_service import GRAMMARS


def extract_symbol_relations(version_id: str, files: list, chunks: list,
                             parsed_trees: dict[str, Any] | None = None) -> list[tuple]:
    by_file = defaultdict(list)
    by_symbol = defaultdict(list)
    for chunk in chunks:
        if chunk.parse_mode != STRUCTURED_CHUNK_MODE:
            continue
        by_file[chunk.file_id].append(chunk)
        if chunk.symbol_name:
            by_symbol[chunk.symbol_name].append(chunk)
    records, seen = [], set()
    now = datetime.now(timezone.utc).isoformat()
    for file in files:
        if not file.content or file.language not in GRAMMARS or not by_file[file.file_id]:
            continue
        source = file.content.encode("utf-8")
        root = parsed_trees.get(file.file_id) if parsed_trees is not None else None
        if root is None:
            root = Parser(GRAMMARS[file.language]).parse(source).root_node
        if root.has_error:
            continue
        stack = [root]
        while stack:
            node = stack.pop()
            stack.extend(reversed(node.named_children))
            relation_type, target = _relation(node, source)
            if not target:
                continue
            if relation_type == "references" and target not in by_symbol:
                continue
            line = node.start_point.row + 1
            parents = [chunk for chunk in by_file[file.file_id]
                       if chunk.start_line <= line <= chunk.end_line]
            if not parents and relation_type == "imports":
                parents = [min(by_file[file.file_id], key=lambda chunk: chunk.start_line)]
            if not parents:
                continue
            parent = min(parents, key=lambda chunk: chunk.end_line - chunk.start_line)
            if parent.symbol_name == target:
                continue
            key = (parent.chunk_id, relation_type, target)
            if key in seen:
                continue
            seen.add(key)
            matches = by_symbol.get(target, [])
            # 只绑定同文件内可明确确认的裸函数调用。成员接收对象、跨模块
            # 导入及类型解析尚未完成时保留名称，不能仅凭唯一同名符号绑定。
            local = [item for item in matches if item.file_id == file.file_id]
            function = node.child_by_field_name("function")
            bare_call = (node.type in {"call", "call_expression"} and function is not None
                         and function.type == "identifier")
            targets = [item for item in local if item.node_type == "function" and not item.parent_symbol]
            bound = targets[0].chunk_id if bare_call and len(targets) == 1 else None
            records.append((str(uuid4()), version_id, parent.chunk_id, relation_type,
                            target, bound, 1.0 if bound else .45, now))
    return records


def _relation(node, source: bytes) -> tuple[str, str]:
    def text(value) -> str:
        return source[value.start_byte:value.end_byte].decode("utf-8", "replace") if value else ""
    kind = node.type
    if kind in {"call", "call_expression", "method_invocation"}:
        value = node.child_by_field_name("function") or node.child_by_field_name("name")
        name = text(value) or text(node.named_children[0] if node.named_children else None)
        name = name.split("(", 1)[0].rsplit(".", 1)[-1].strip()
        return "calls", name if re.fullmatch(r"[A-Za-z_$][\w$]*", name) else ""
    if kind in {"object_creation_expression", "new_expression"}:
        value = node.child_by_field_name("type") or node.child_by_field_name("constructor")
        name = text(value).rsplit(".", 1)[-1].strip()
        return "instantiates", name if re.fullmatch(r"[A-Za-z_$][\w$]*", name) else ""
    if kind in {"import_statement", "import_from_statement", "import_declaration"}:
        declaration = text(node)
        if " from " in declaration:
            declaration = declaration.split(" from ", 1)[0]
        names = re.findall(r"[A-Za-z_$][\w$]*", declaration)
        return "imports", names[-1] if names else ""
    if kind == "argument_list" and node.parent and node.parent.type == "class_definition":
        name = re.findall(r"[A-Za-z_$][\w$]*", text(node))
        return "extends", name[0] if name else ""
    if kind in {"superclass", "superclass_type", "class_heritage"}:
        name = re.findall(r"[A-Za-z_$][\w$]*", text(node))
        return "extends", name[1] if len(name) > 1 and name[0] == "extends" else name[-1] if name else ""
    if kind in {"super_interfaces", "extends_interfaces", "implements_clause"}:
        name = re.findall(r"[A-Za-z_$][\w$]*", text(node))
        return "implements", name[-1] if name else ""
    if kind == "identifier" and node.parent and node.parent.type in {
        "argument_list", "return_statement", "assignment", "assignment_expression",
    }:
        return "references", text(node)
    return "", ""
