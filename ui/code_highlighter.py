"""按语言着色的源码高亮器。

每行只做一次线性扫描：先识别注释和多行字符串，再在剩余位置识别关键字、
类型、数字和装饰器。因为注释和字符串会被先“吃掉”，字符串里的 ``"class"``
或注释里的关键字都不会再被误染色。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtGui import QColor, QFont, QSyntaxHighlighter, QTextCharFormat


IDENTIFIER = re.compile(r"[^\W\d]\w*")
NUMBER = re.compile(
    r"(?:0[xX][0-9a-fA-F_]+|0[bB][01_]+|\d[\d_]*(?:\.[\d_]*)?(?:[eE][+-]?\d+)?)"
    r"[uUlLfFdDmM]*"
)

# 定义类或函数时，关键字后面紧跟的标识符使用单独颜色。
DEFINITION_KEYWORDS = frozenset(
    {"class", "def", "function", "func", "fn", "interface", "struct", "enum",
     "impl", "trait", "type", "object", "record", "namespace"}
)


@dataclass(frozen=True)
class LanguageRules:
    """一种语言的词法规则；multiline 每项为 (开符号, 闭符号, 样式名)。"""

    keywords: frozenset[str] = frozenset()
    builtins: frozenset[str] = frozenset()
    line_comment: str | None = None
    quotes: tuple[str, ...] = ('"', "'")
    multiline: tuple[tuple[str, str, str], ...] = ()
    decorator: str | None = None


PYTHON_KEYWORDS = frozenset({
    "and", "as", "assert", "async", "await", "break", "class", "continue", "def", "del",
    "elif", "else", "except", "finally", "for", "from", "global", "if", "import", "in",
    "is", "lambda", "nonlocal", "not", "or", "pass", "raise", "return", "try", "while",
    "with", "yield", "match", "case",
})
PYTHON_BUILTINS = frozenset({
    "self", "cls", "True", "False", "None", "print", "len", "range", "str", "int", "float",
    "bool", "list", "dict", "set", "tuple", "open", "super", "isinstance", "enumerate", "zip",
    "getattr", "setattr", "hasattr", "any", "all", "sum", "min", "max", "sorted", "reversed",
    "Exception", "ValueError", "TypeError", "RuntimeError", "KeyError", "OSError",
})

JAVA_KEYWORDS = frozenset({
    "abstract", "assert", "boolean", "break", "byte", "case", "catch", "char", "class",
    "const", "continue", "default", "do", "double", "else", "enum", "extends", "final",
    "finally", "float", "for", "goto", "if", "implements", "import", "instanceof", "int",
    "interface", "long", "native", "new", "package", "private", "protected", "public",
    "return", "short", "static", "strictfp", "super", "switch", "synchronized", "this",
    "throw", "throws", "transient", "try", "var", "void", "volatile", "while", "record",
    "sealed", "permits", "yield", "true", "false", "null",
})
JAVA_TYPES = frozenset({
    "String", "Integer", "Long", "Double", "Float", "Boolean", "Character", "Object",
    "List", "Map", "Set", "ArrayList", "HashMap", "HashSet", "Optional", "Stream",
    "Override", "Deprecated", "SuppressWarnings", "Exception", "RuntimeException",
})

JS_KEYWORDS = frozenset({
    "async", "await", "break", "case", "catch", "class", "const", "continue", "debugger",
    "default", "delete", "do", "else", "export", "extends", "finally", "for", "from",
    "function", "get", "if", "import", "in", "instanceof", "let", "new", "of", "return",
    "set", "static", "super", "switch", "this", "throw", "try", "typeof", "var", "void",
    "while", "with", "yield", "true", "false", "null", "undefined",
})
TS_EXTRA = frozenset({
    "abstract", "as", "declare", "enum", "implements", "interface", "is", "keyof",
    "namespace", "never", "private", "protected", "public", "readonly", "require",
    "satisfies", "type", "unique", "unknown", "any", "string", "number", "boolean",
    "symbol", "bigint", "object", "infer", "asserts", "override",
})
JS_BUILTINS = frozenset({
    "console", "window", "document", "Math", "JSON", "Object", "Array", "String", "Number",
    "Boolean", "Promise", "Map", "Set", "Date", "RegExp", "Error", "Symbol", "Proxy",
    "module", "exports", "process", "globalThis",
})

C_KEYWORDS = frozenset({
    "auto", "break", "case", "char", "const", "continue", "default", "do", "double",
    "else", "enum", "extern", "float", "for", "goto", "if", "inline", "int", "long",
    "register", "restrict", "return", "short", "signed", "sizeof", "static", "struct",
    "switch", "typedef", "union", "unsigned", "void", "volatile", "while", "class",
    "namespace", "template", "typename", "public", "private", "protected", "virtual",
    "override", "new", "delete", "nullptr", "true", "false", "using", "operator",
    "explicit", "friend", "constexpr", "bool",
})

CSHARP_KEYWORDS = frozenset({
    "abstract", "as", "base", "bool", "break", "byte", "case", "catch", "char", "checked",
    "class", "const", "continue", "decimal", "default", "delegate", "do", "double", "else",
    "enum", "event", "explicit", "extern", "false", "finally", "fixed", "float", "for",
    "foreach", "goto", "if", "implicit", "in", "int", "interface", "internal", "is", "lock",
    "long", "namespace", "new", "null", "object", "operator", "out", "override", "params",
    "private", "protected", "public", "readonly", "ref", "return", "sealed", "short",
    "sizeof", "stackalloc", "static", "string", "struct", "switch", "this", "throw", "true",
    "try", "typeof", "uint", "ulong", "unchecked", "unsafe", "ushort", "using", "var",
    "virtual", "void", "volatile", "while", "async", "await", "record", "where",
})

GO_KEYWORDS = frozenset({
    "break", "case", "chan", "const", "continue", "default", "defer", "else", "fallthrough",
    "for", "func", "go", "goto", "if", "import", "interface", "map", "package", "range",
    "return", "select", "struct", "switch", "type", "var", "nil", "true", "false", "iota",
})
GO_BUILTINS = frozenset({
    "string", "int", "int8", "int16", "int32", "int64", "uint", "uint8", "uint16", "uint32",
    "uint64", "float32", "float64", "complex64", "complex128", "byte", "rune", "bool",
    "error", "any", "make", "new", "len", "cap", "append", "copy", "delete", "panic",
    "recover", "print", "println", "fmt",
})

RUST_KEYWORDS = frozenset({
    "as", "async", "await", "break", "const", "continue", "crate", "dyn", "else", "enum",
    "extern", "false", "fn", "for", "if", "impl", "in", "let", "loop", "match", "mod",
    "move", "mut", "pub", "ref", "return", "self", "Self", "static", "struct", "super",
    "trait", "true", "type", "unsafe", "use", "where", "while", "union",
})
RUST_BUILTINS = frozenset({
    "i8", "i16", "i32", "i64", "i128", "isize", "u8", "u16", "u32", "u64", "u128", "usize",
    "f32", "f64", "bool", "char", "str", "String", "Vec", "Option", "Result", "Box",
    "Some", "None", "Ok", "Err", "println", "vec", "format",
})

KOTLIN_KEYWORDS = frozenset({
    "as", "break", "class", "continue", "do", "else", "false", "for", "fun", "if", "in",
    "interface", "is", "null", "object", "package", "return", "super", "this", "throw",
    "true", "try", "typealias", "typeof", "val", "var", "when", "while", "by", "catch",
    "constructor", "delegate", "dynamic", "field", "file", "finally", "get", "import",
    "init", "param", "property", "receiver", "set", "setparam", "where", "actual",
    "abstract", "annotation", "companion", "const", "crossinline", "data", "enum",
    "expect", "external", "final", "infix", "inline", "inner", "internal", "lateinit",
    "noinline", "open", "operator", "out", "override", "private", "protected", "public",
    "reified", "sealed", "suspend", "tailrec", "vararg",
})

JSON_KEYWORDS = frozenset({"true", "false", "null"})

LANGUAGES: dict[str, LanguageRules] = {
    "plain": LanguageRules(),
    "python": LanguageRules(
        keywords=PYTHON_KEYWORDS,
        builtins=PYTHON_BUILTINS,
        line_comment="#",
        multiline=(('"""', '"""', "string"), ("'''", "'''", "string")),
        decorator="@",
    ),
    "java": LanguageRules(
        keywords=JAVA_KEYWORDS,
        builtins=JAVA_TYPES,
        line_comment="//",
        multiline=(("/*", "*/", "comment"),),
        decorator="@",
    ),
    "javascript": LanguageRules(
        keywords=JS_KEYWORDS,
        builtins=JS_BUILTINS,
        line_comment="//",
        quotes=('"', "'", "`"),
        multiline=(("/*", "*/", "comment"),),
    ),
    "typescript": LanguageRules(
        keywords=JS_KEYWORDS | TS_EXTRA,
        builtins=JS_BUILTINS,
        line_comment="//",
        quotes=('"', "'", "`"),
        multiline=(("/*", "*/", "comment"),),
        decorator="@",
    ),
    "c": LanguageRules(
        keywords=C_KEYWORDS,
        line_comment="//",
        multiline=(("/*", "*/", "comment"),),
    ),
    "csharp": LanguageRules(
        keywords=CSHARP_KEYWORDS,
        line_comment="//",
        multiline=(("/*", "*/", "comment"),),
        decorator="@",
    ),
    "go": LanguageRules(
        keywords=GO_KEYWORDS,
        builtins=GO_BUILTINS,
        line_comment="//",
        quotes=('"', "'", "`"),
        multiline=(("/*", "*/", "comment"),),
    ),
    "rust": LanguageRules(
        keywords=RUST_KEYWORDS,
        builtins=RUST_BUILTINS,
        line_comment="//",
        multiline=(("/*", "*/", "comment"),),
        decorator="#",
    ),
    "kotlin": LanguageRules(
        keywords=KOTLIN_KEYWORDS,
        line_comment="//",
        multiline=(("/*", "*/", "comment"),),
        decorator="@",
    ),
    "json": LanguageRules(keywords=JSON_KEYWORDS, quotes=('"',)),
    "yaml": LanguageRules(line_comment="#", quotes=('"', "'")),
    "markdown": LanguageRules(quotes=()),
}

SUFFIX_LANGUAGES: dict[str, str] = {
    ".py": "python",
    ".java": "java",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".c": "c",
    ".h": "c",
    ".cpp": "c",
    ".cc": "c",
    ".hpp": "c",
    ".cs": "csharp",
    ".go": "go",
    ".rs": "rust",
    ".kt": "kotlin",
    ".kts": "kotlin",
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".md": "markdown",
}


def language_for_path(path: str | Path) -> str:
    """根据文件后缀给出高亮语言标识。"""
    return SUFFIX_LANGUAGES.get(Path(path).suffix.lower(), "plain")


@dataclass
class HighlightTheme:
    """浅色主题下的语法配色。"""

    keyword: str = "#0550AE"
    builtin: str = "#8250DF"
    definition: str = "#953800"
    string: str = "#0A7B3E"
    comment: str = "#6E7781"
    number: str = "#B2540A"
    decorator: str = "#B2540A"


def _format(color: str, *, bold: bool = False, italic: bool = False) -> QTextCharFormat:
    fmt = QTextCharFormat()
    fmt.setForeground(QColor(color))
    if bold:
        fmt.setFontWeight(QFont.Weight.DemiBold)
    if italic:
        fmt.setFontItalic(True)
    return fmt


class CodeHighlighter(QSyntaxHighlighter):
    """按语言高亮源码；语言变化时调用 set_language 重新着色。"""

    def __init__(self, document, language: str = "plain", theme: HighlightTheme | None = None) -> None:
        super().__init__(document)
        theme = theme or HighlightTheme()
        self.language = ""
        self.rules = LANGUAGES["plain"]
        self.set_theme(theme)
        self.set_language(language)

    def set_theme(self, theme: HighlightTheme) -> None:
        self._keyword_format = _format(theme.keyword, bold=True)
        self._builtin_format = _format(theme.builtin)
        self._definition_format = _format(theme.definition, bold=True)
        self._string_format = _format(theme.string)
        self._comment_format = _format(theme.comment, italic=True)
        self._number_format = _format(theme.number)
        self._decorator_format = _format(theme.decorator)
        self.rehighlight()

    def set_language(self, language: str) -> None:
        language = (language or "plain").lower()
        if language == self.language:
            return
        self.language = language
        self.rules = LANGUAGES.get(language, LANGUAGES["plain"])
        self.rehighlight()

    def highlightBlock(self, text: str) -> None:  # noqa: N802 - Qt API name
        rules = self.rules
        length = len(text)
        state = self.previousBlockState()
        if state is None or not 0 <= state <= len(rules.multiline):
            state = 0
        expect_name = False
        index = 0
        while index < length:
            if state:
                _opener, closer, kind = rules.multiline[state - 1]
                style = self._comment_format if kind == "comment" else self._string_format
                end = text.find(closer, index)
                if end < 0:
                    self.setFormat(index, length - index, style)
                    self.setCurrentBlockState(state)
                    return
                stop = end + len(closer)
                self.setFormat(index, stop - index, style)
                index = stop
                state = 0
                expect_name = False
                continue

            char = text[index]
            if rules.line_comment and text.startswith(rules.line_comment, index):
                self.setFormat(index, length - index, self._comment_format)
                break

            opened = 0
            for position, (opener, _closer, _kind) in enumerate(rules.multiline, 1):
                if text.startswith(opener, index):
                    opened = position
                    break
            if opened:
                # 先跳过开符号本身：Python 三引号的开闭符号相同，
                # 不跳过就会被当成闭合符号，整段字符串只染上引号。
                opener, _closer, kind = rules.multiline[opened - 1]
                style = self._comment_format if kind == "comment" else self._string_format
                self.setFormat(index, len(opener), style)
                index += len(opener)
                state = opened
                continue

            if char in rules.quotes:
                index = self._format_string(text, index, char)
                expect_name = False
                continue

            if rules.decorator and char == rules.decorator:
                match = IDENTIFIER.match(text, index + 1)
                if match:
                    self.setFormat(index, match.end() - index, self._decorator_format)
                    index = match.end()
                else:
                    index += 1
                expect_name = False
                continue

            if char.isdigit() and not (index and (text[index - 1].isalnum() or text[index - 1] == "_")):
                match = NUMBER.match(text, index)
                if match is None:
                    index += 1
                    continue
                end = match.end()
                self.setFormat(index, end - index, self._number_format)
                index = end
                continue

            if char.isalpha() or char == "_":
                match = IDENTIFIER.match(text, index)
                if match is None:
                    index += 1
                    continue
                end = match.end()
                word = match.group(0)
                if expect_name:
                    self.setFormat(index, end - index, self._definition_format)
                    expect_name = False
                elif word in rules.keywords:
                    self.setFormat(index, end - index, self._keyword_format)
                    expect_name = word in DEFINITION_KEYWORDS
                elif word in rules.builtins:
                    self.setFormat(index, end - index, self._builtin_format)
                index = end
                continue

            index += 1
        self.setCurrentBlockState(0)

    def _format_string(self, text: str, start: int, quote: str) -> int:
        length = len(text)
        index = start + 1
        while index < length:
            char = text[index]
            if char == "\\":
                index += 2
                continue
            if char == quote:
                index += 1
                break
            index += 1
        end = min(index, length)
        self.setFormat(start, end - start, self._string_format)
        return end
