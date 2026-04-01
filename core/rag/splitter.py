from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any


logger = logging.getLogger(__name__)


class ChunkType(Enum):
    FILE = "file"
    MODULE = "module"
    CLASS = "class"
    FUNCTION = "function"
    METHOD = "method"
    INTERFACE = "interface"
    STRUCT = "struct"
    ENUM = "enum"
    IMPORT = "import"
    MACRO = "macro"
    NAMESPACE = "namespace"
    UNKNOWN = "unknown"


@dataclass
class CodeChunk:
    id: str
    content: str
    file_path: str
    language: str
    chunk_type: ChunkType
    line_start: int = 0
    line_end: int = 0
    byte_start: int = 0
    byte_end: int = 0
    name: str | None = None
    parent_name: str | None = None
    signature: str | None = None
    docstring: str | None = None
    ast_type: str | None = None
    imports: list[str] = field(default_factory=list)
    calls: list[str] = field(default_factory=list)
    dependencies: list[str] = field(default_factory=list)
    definitions: list[str] = field(default_factory=list)
    defines: list[str] = field(default_factory=list)
    security_indicators: list[str] = field(default_factory=list)
    graph_node_id: str | None = None
    route_hints: list[str] = field(default_factory=list)
    sink_hints: list[str] = field(default_factory=list)
    source_hints: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    estimated_tokens: int = 0

    def __post_init__(self) -> None:
        if not self.id:
            seed = (
                f"{self.file_path}:{self.line_start}:{self.line_end}:"
                f"{self.chunk_type.value}:{self.content}"
            )
            self.id = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]
        if not self.estimated_tokens:
            self.estimated_tokens = max(1, len(self.content) // 4)
        if not self.signature:
            self.signature = _first_meaningful_line(self.content)
        if not self.graph_node_id:
            self.graph_node_id = _build_graph_node_id(
                file_path=self.file_path,
                chunk_type=self.chunk_type.value,
                name=self.name,
                line_start=self.line_start,
                line_end=self.line_end,
            )

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "id": self.id,
            "file_path": self.file_path,
            "language": self.language,
            "chunk_type": self.chunk_type.value,
            "line_start": self.line_start,
            "line_end": self.line_end,
            "name": self.name,
            "parent_name": self.parent_name,
            "signature": self.signature,
            "docstring": self.docstring,
            "ast_type": self.ast_type,
            "imports": self.imports,
            "calls": self.calls,
            "dependencies": self.dependencies,
            "definitions": self.definitions,
            "defines": self.defines,
            "security_indicators": self.security_indicators,
            "graph_node_id": self.graph_node_id,
            "route_hints": self.route_hints,
            "sink_hints": self.sink_hints,
            "source_hints": self.source_hints,
            "estimated_tokens": self.estimated_tokens,
        }
        for key, value in self.metadata.items():
            if key not in result:
                result[key] = value
        return result

    def to_embedding_text(self) -> str:
        parts = [f"File: {self.file_path}", f"Language: {self.language}"]
        if self.name:
            parts.append(f"{self.chunk_type.value.title()}: {self.name}")
        if self.parent_name:
            parts.append(f"In: {self.parent_name}")
        if self.signature:
            parts.append(f"Signature: {self.signature[:300]}")
        if self.docstring:
            parts.append(f"Description: {self.docstring[:300]}")
        if self.imports:
            parts.append(f"Imports: {', '.join(self.imports[:10])}")
        if self.calls:
            parts.append(f"Calls: {', '.join(self.calls[:12])}")
        if self.security_indicators:
            parts.append(f"Security: {', '.join(self.security_indicators[:12])}")
        if self.route_hints:
            parts.append(f"Routes: {', '.join(self.route_hints[:8])}")
        if self.source_hints:
            parts.append(f"Sources: {', '.join(self.source_hints[:8])}")
        if self.sink_hints:
            parts.append(f"Sinks: {', '.join(self.sink_hints[:8])}")
        parts.append(f"Code:\n{self.content}")
        return "\n".join(parts)


def _first_meaningful_line(content: str) -> str | None:
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if line:
            return line[:300]
    return None


def _build_graph_node_id(
    *,
    file_path: str,
    chunk_type: str,
    name: str | None,
    line_start: int,
    line_end: int,
) -> str:
    symbol = (name or "<anonymous>").strip() or "<anonymous>"
    seed = f"{file_path}|{chunk_type}|{symbol}|{line_start}|{line_end}"
    digest = hashlib.sha1(seed.encode("utf-8")).hexdigest()[:16]
    return f"node_{digest}"


class TreeSitterParser:
    LANGUAGE_MAP = {
        ".py": "python",
        ".js": "javascript",
        ".jsx": "javascript",
        ".ts": "typescript",
        ".tsx": "tsx",
        ".java": "java",
        ".go": "go",
        ".rs": "rust",
        ".cpp": "cpp",
        ".cxx": "cpp",
        ".cc": "cpp",
        ".c": "c",
        ".h": "c",
        ".hpp": "cpp",
        ".hh": "cpp",
        ".cs": "csharp",
        ".php": "php",
        ".rb": "ruby",
        ".kt": "kotlin",
        ".swift": "swift",
        ".sh": "bash",
        ".bash": "bash",
    }

    DEFINITION_TYPES: dict[str, dict[str, list[str]]] = {
        "python": {
            "class": ["class_definition"],
            "function": ["function_definition"],
            "import": ["import_statement", "import_from_statement"],
        },
        "javascript": {
            "class": ["class_declaration", "class"],
            "function": [
                "function_declaration",
                "generator_function_declaration",
                "function",
                "arrow_function",
                "method_definition",
            ],
            "import": ["import_statement"],
        },
        "typescript": {
            "class": ["class_declaration", "class"],
            "function": [
                "function_declaration",
                "generator_function_declaration",
                "function",
                "arrow_function",
                "method_definition",
            ],
            "interface": ["interface_declaration", "type_alias_declaration"],
            "import": ["import_statement"],
        },
        "tsx": {
            "class": ["class_declaration", "class"],
            "function": [
                "function_declaration",
                "generator_function_declaration",
                "function",
                "arrow_function",
                "method_definition",
            ],
            "interface": ["interface_declaration", "type_alias_declaration"],
            "import": ["import_statement"],
        },
        "java": {
            "class": ["class_declaration", "record_declaration"],
            "method": ["method_declaration", "constructor_declaration"],
            "interface": ["interface_declaration"],
            "import": ["import_declaration"],
        },
        "go": {
            "struct": ["type_declaration"],
            "function": ["function_declaration", "method_declaration"],
            "interface": ["type_declaration"],
            "import": ["import_declaration"],
        },
        "rust": {
            "struct": ["struct_item", "union_item"],
            "enum": ["enum_item"],
            "function": ["function_item"],
            "interface": ["trait_item"],
            "import": ["use_declaration"],
            "namespace": ["mod_item", "impl_item"],
        },
        "c": {
            "function": ["function_definition"],
            "struct": ["struct_specifier", "union_specifier"],
            "enum": ["enum_specifier"],
            "import": ["preproc_include"],
            "macro": ["preproc_def", "preproc_function_def"],
        },
        "cpp": {
            "function": [
                "function_definition",
                "declaration",
                "template_declaration",
            ],
            "class": ["class_specifier"],
            "struct": ["struct_specifier"],
            "enum": ["enum_specifier"],
            "namespace": ["namespace_definition"],
            "import": ["preproc_include", "using_declaration"],
            "macro": ["preproc_def", "preproc_function_def"],
        },
        "csharp": {
            "class": ["class_declaration", "record_declaration"],
            "struct": ["struct_declaration"],
            "method": ["method_declaration", "constructor_declaration"],
            "interface": ["interface_declaration"],
            "import": ["using_directive"],
        },
        "php": {
            "class": ["class_declaration", "trait_declaration"],
            "function": ["function_definition", "anonymous_function_creation_expression"],
            "method": ["method_declaration"],
            "interface": ["interface_declaration"],
            "import": ["namespace_use_declaration", "require_expression", "include_expression"],
        },
        "ruby": {
            "class": ["class"],
            "function": ["method", "singleton_method"],
            "namespace": ["module"],
            "import": ["call"],
        },
        "kotlin": {
            "class": ["class_declaration", "object_declaration"],
            "function": ["function_declaration"],
            "interface": ["interface_declaration"],
            "import": ["import_header"],
        },
        "swift": {
            "class": ["class_declaration"],
            "struct": ["struct_declaration"],
            "function": ["function_declaration", "initializer_declaration"],
            "interface": ["protocol_declaration"],
            "import": ["import_declaration"],
        },
        "bash": {
            "function": ["function_definition"],
        },
    }

    SUPPORTED_LANGUAGES = set(DEFINITION_TYPES) | {
        "html",
        "css",
        "json",
        "yaml",
        "sql",
        "markdown",
    }

    def __init__(self) -> None:
        self._parsers: dict[str, Any] = {}

    def detect_language(self, file_path: str) -> str:
        return self.LANGUAGE_MAP.get(Path(file_path).suffix.lower(), "text")

    def _ensure_parser(self, language: str) -> bool:
        if language in self._parsers:
            return True
        if language not in self.SUPPORTED_LANGUAGES:
            return False
        try:
            from tree_sitter_language_pack import get_parser

            self._parsers[language] = get_parser(language)
            return True
        except Exception as exc:  # noqa: BLE001
            logger.warning("Tree-sitter 解析器加载失败: language=%s error=%s", language, exc)
            return False

    def parse(self, code: str, language: str) -> Any | None:
        if not self._ensure_parser(language):
            return None
        parser = self._parsers.get(language)
        if parser is None:
            return None
        try:
            return parser.parse(code.encode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            logger.warning("Tree-sitter 解析失败: language=%s error=%s", language, exc)
            return None

    async def parse_async(self, code: str, language: str) -> Any | None:
        return await asyncio.to_thread(self.parse, code, language)

    def extract_definitions(self, tree: Any, language: str) -> list[dict[str, Any]]:
        if tree is None:
            return []

        definition_types = self.DEFINITION_TYPES.get(language, {})
        definitions: list[dict[str, Any]] = []

        def traverse(node: Any, parent_name: str | None = None) -> None:
            node_type = getattr(node, "type", "")
            matched = False

            for category, node_types in definition_types.items():
                if node_type not in node_types:
                    continue

                name = self._extract_name(node, language)
                actual_category = category
                if category == "function" and parent_name:
                    actual_category = "method"
                if category == "method" and not parent_name:
                    actual_category = "function"

                if name or category in {"import", "macro", "namespace"}:
                    definitions.append(
                        {
                            "type": actual_category,
                            "name": name,
                            "parent_name": parent_name,
                            "start_point": getattr(node, "start_point", (0, 0)),
                            "end_point": getattr(node, "end_point", (0, 0)),
                            "start_byte": getattr(node, "start_byte", 0),
                            "end_byte": getattr(node, "end_byte", 0),
                            "node_type": node_type,
                        }
                    )

                matched = True

                if category in {"class", "struct", "interface", "namespace"}:
                    for child in getattr(node, "children", []):
                        traverse(child, name or parent_name)
                return

            if not matched:
                for child in getattr(node, "children", []):
                    traverse(child, parent_name)

        traverse(tree.root_node)
        return definitions

    def _extract_name(self, node: Any, language: str) -> str | None:
        field_candidates = ("name", "declarator", "type", "path", "module")
        for field_name in field_candidates:
            with_name = getattr(node, "child_by_field_name", None)
            if with_name is None:
                continue
            child = with_name(field_name)
            if child is not None:
                text = self._node_text(child)
                if text:
                    return self._normalize_symbol_name(text)

        preferred_types = {
            "identifier",
            "name",
            "type_identifier",
            "property_identifier",
            "field_identifier",
            "namespace_identifier",
            "scoped_identifier",
        }
        for child in getattr(node, "children", []):
            if getattr(child, "type", "") in preferred_types:
                text = self._node_text(child)
                if text:
                    return self._normalize_symbol_name(text)

        if language == "cpp":
            text = self._node_text(node)
            match = re.search(r"(?:class|struct|enum|namespace)\s+([A-Za-z_]\w*(?:::\w+)*)", text)
            if match:
                return match.group(1)

        return None

    @staticmethod
    def _node_text(node: Any) -> str | None:
        text = getattr(node, "text", None)
        if isinstance(text, bytes):
            return text.decode("utf-8", errors="ignore")
        if isinstance(text, str):
            return text
        return None

    @staticmethod
    def _normalize_symbol_name(value: str) -> str | None:
        cleaned = value.strip().strip("{}();")
        return cleaned[:200] if cleaned else None


class CodeSplitter:
    SECURITY_PATTERNS: dict[str, list[tuple[str, str]]] = {
        "python": [
            (r"\bexec\s*\(", "exec"),
            (r"\beval\s*\(", "eval"),
            (r"\bsubprocess\.", "subprocess"),
            (r"\bos\.system\s*\(", "os_system"),
            (r"\bcursor\.execute\s*\(", "sql_execute"),
            (r"\byaml\.load\s*\(", "yaml_load"),
            (r"\bpickle\.loads?\s*\(", "pickle"),
            (r"\brequests?\.", "http_request"),
        ],
        "javascript": [
            (r"\beval\s*\(", "eval"),
            (r"innerHTML\s*=", "innerHTML"),
            (r"document\.write\s*\(", "document_write"),
            (r"\.query\s*\(.*\+", "sql_concat"),
            (r"\bfetch\s*\(", "http_request"),
        ],
        "java": [
            (r"Runtime\.getRuntime\(\)\.exec", "runtime_exec"),
            (r"ProcessBuilder", "process_builder"),
            (r"\.executeQuery\s*\(.*\+", "sql_concat"),
            (r"ObjectInputStream", "deserialization"),
        ],
        "go": [
            (r"exec\.Command\s*\(", "exec_command"),
            (r"\.Query\s*\(.*\+", "sql_concat"),
            (r"\.Exec\s*\(.*\+", "sql_concat"),
            (r"http\.(Get|Post|Do)\s*\(", "http_request"),
        ],
        "rust": [
            (r"Command::new\s*\(", "command_exec"),
            (r"unsafe\s*\{", "unsafe_block"),
            (r"std::fs::read_to_string", "file_read"),
            (r"reqwest::", "http_request"),
        ],
        "c": [
            (r"\b(system|popen|execl|execve|execvp)\s*\(", "command_exec"),
            (r"\b(strcpy|strcat|sprintf|vsprintf|gets|scanf)\s*\(", "unsafe_c_stdlib"),
            (r"\b(mysql_query|sqlite3_exec|PQexec)\s*\(", "sql_execute"),
            (r"\bfopen\s*\(", "file_open"),
        ],
        "cpp": [
            (r"\b(system|popen|execl|execve|execvp)\s*\(", "command_exec"),
            (r"\b(strcpy|strcat|sprintf|vsprintf|gets|scanf)\s*\(", "unsafe_c_stdlib"),
            (r"\bstd::system\s*\(", "cpp_system"),
            (r"\b(mysql_query|sqlite3_exec|PQexec)\s*\(", "sql_execute"),
            (r"\bifstream\b|\bfstream\b", "file_io"),
        ],
        "csharp": [
            (r"Process\.Start\s*\(", "process_start"),
            (r"SqlCommand\s*\(", "sql_command"),
            (r"BinaryFormatter", "binary_formatter"),
            (r"HttpClient", "http_client"),
        ],
        "php": [
            (r"\beval\s*\(", "eval"),
            (r"\b(exec|system|shell_exec|passthru)\s*\(", "command_exec"),
            (r"\$_(GET|POST|REQUEST|FILES)\[", "superglobal_input"),
            (r"mysqli?_query\s*\(", "sql_execute"),
        ],
        "ruby": [
            (r"\beval\s*\(", "eval"),
            (r"\b(system|exec|Open3\.)", "command_exec"),
            (r"Net::HTTP", "http_request"),
            (r"ActiveRecord::Base\.connection\.execute", "sql_execute"),
        ],
        "swift": [
            (r"Process\s*\(", "process_exec"),
            (r"URLSession", "http_request"),
            (r"sqlite3_exec\s*\(", "sql_execute"),
        ],
    }

    ENHANCED_REGEX_PATTERNS: dict[str, list[tuple[str, ChunkType]]] = {
        "python": [
            (r"^(\s*)class\s+([A-Za-z_]\w*)", ChunkType.CLASS),
            (r"^(\s*)(?:async\s+)?def\s+([A-Za-z_]\w*)\s*\(", ChunkType.FUNCTION),
        ],
        "javascript": [
            (r"^(\s*)(?:export\s+)?class\s+([A-Za-z_]\w*)", ChunkType.CLASS),
            (r"^(\s*)(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_]\w*)\s*\(", ChunkType.FUNCTION),
        ],
        "typescript": [
            (r"^(\s*)(?:export\s+)?(?:abstract\s+)?class\s+([A-Za-z_]\w*)", ChunkType.CLASS),
            (r"^(\s*)(?:export\s+)?interface\s+([A-Za-z_]\w*)", ChunkType.INTERFACE),
            (r"^(\s*)(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_]\w*)\s*\(", ChunkType.FUNCTION),
        ],
        "java": [
            (r"^(\s*)(?:public|private|protected)?\s*(?:final\s+)?class\s+([A-Za-z_]\w*)", ChunkType.CLASS),
            (r"^(\s*)(?:public|private|protected)?\s*interface\s+([A-Za-z_]\w*)", ChunkType.INTERFACE),
            (r"^(\s*)(?:public|private|protected)?\s*(?:static\s+)?[\w<>\[\],\s]+\s+([A-Za-z_]\w*)\s*\(", ChunkType.METHOD),
        ],
        "go": [
            (r"^type\s+([A-Za-z_]\w*)\s+struct\s*\{", ChunkType.STRUCT),
            (r"^type\s+([A-Za-z_]\w*)\s+interface\s*\{", ChunkType.INTERFACE),
            (r"^func\s+(?:\([^)]+\)\s+)?([A-Za-z_]\w*)\s*\(", ChunkType.FUNCTION),
        ],
        "rust": [
            (r"^(\s*)struct\s+([A-Za-z_]\w*)", ChunkType.STRUCT),
            (r"^(\s*)enum\s+([A-Za-z_]\w*)", ChunkType.ENUM),
            (r"^(\s*)trait\s+([A-Za-z_]\w*)", ChunkType.INTERFACE),
            (r"^(\s*)fn\s+([A-Za-z_]\w*)\s*\(", ChunkType.FUNCTION),
        ],
        "c": [
            (r"^(\s*)(?:[A-Za-z_][\w\s\*\(\),]*\s+)?([A-Za-z_]\w*)\s*\([^;]*\)\s*\{", ChunkType.FUNCTION),
            (r"^(\s*)struct\s+([A-Za-z_]\w*)", ChunkType.STRUCT),
            (r"^(\s*)enum\s+([A-Za-z_]\w*)", ChunkType.ENUM),
        ],
        "cpp": [
            (r"^(\s*)(?:template\s*<[^>]+>\s*)?(?:class|struct)\s+([A-Za-z_]\w*)", ChunkType.CLASS),
            (r"^(\s*)namespace\s+([A-Za-z_]\w*)", ChunkType.NAMESPACE),
            (r"^(\s*)(?:inline\s+)?(?:constexpr\s+)?(?:virtual\s+)?[\w:<>,~\*&\s]+\s+([A-Za-z_~]\w*)\s*\([^;]*\)\s*(?:const)?\s*\{", ChunkType.FUNCTION),
        ],
        "csharp": [
            (r"^(\s*)(?:public|private|internal|protected)?\s*class\s+([A-Za-z_]\w*)", ChunkType.CLASS),
            (r"^(\s*)(?:public|private|internal|protected)?\s*interface\s+([A-Za-z_]\w*)", ChunkType.INTERFACE),
            (r"^(\s*)(?:public|private|internal|protected)?\s*(?:static\s+)?[\w<>\[\],\s]+\s+([A-Za-z_]\w*)\s*\(", ChunkType.METHOD),
        ],
        "php": [
            (r"^(\s*)(?:abstract\s+)?class\s+([A-Za-z_]\w*)", ChunkType.CLASS),
            (r"^(\s*)interface\s+([A-Za-z_]\w*)", ChunkType.INTERFACE),
            (r"^(\s*)(?:public|private|protected)?\s*function\s+([A-Za-z_]\w*)", ChunkType.FUNCTION),
        ],
        "swift": [
            (r"^(\s*)class\s+([A-Za-z_]\w*)", ChunkType.CLASS),
            (r"^(\s*)struct\s+([A-Za-z_]\w*)", ChunkType.STRUCT),
            (r"^(\s*)protocol\s+([A-Za-z_]\w*)", ChunkType.INTERFACE),
            (r"^(\s*)func\s+([A-Za-z_]\w*)\s*\(", ChunkType.FUNCTION),
        ],
    }

    ROUTE_PATTERNS: dict[str, list[str]] = {
        "python": [
            r"@\w+\.route\(\s*[\"']([^\"']+)[\"']",
            r"@(get|post|put|delete|patch)\(\s*[\"']([^\"']+)[\"']",
            r"APIRouter\(\).*?\.(get|post|put|delete|patch)\(\s*[\"']([^\"']+)[\"']",
        ],
        "javascript": [
            r"\b(?:app|router)\.(get|post|put|delete|patch)\(\s*[\"']([^\"']+)[\"']",
            r"\brouter\.use\(\s*[\"']([^\"']+)[\"']",
        ],
        "typescript": [
            r"\b(?:app|router)\.(get|post|put|delete|patch)\(\s*[\"']([^\"']+)[\"']",
            r"\brouter\.use\(\s*[\"']([^\"']+)[\"']",
        ],
        "tsx": [
            r"\b(?:app|router)\.(get|post|put|delete|patch)\(\s*[\"']([^\"']+)[\"']",
            r"\brouter\.use\(\s*[\"']([^\"']+)[\"']",
        ],
        "java": [
            r"@(?:Get|Post|Put|Delete|Patch|Request)Mapping\(\s*[\"']([^\"']+)[\"']",
            r"@Path\(\s*[\"']([^\"']+)[\"']",
        ],
        "php": [
            r"Route::(?:get|post|put|delete|patch)\(\s*[\"']([^\"']+)[\"']",
        ],
        "csharp": [
            r"\[(?:Route|HttpGet|HttpPost|HttpPut|HttpDelete|HttpPatch)\(\s*[\"']([^\"']+)[\"']",
        ],
    }

    SOURCE_PATTERNS: dict[str, list[tuple[str, str]]] = {
        "python": [
            (r"\brequest\.(args|form|json|files)\b", "http_input"),
            (r"\bos\.environ\b|\bgetenv\s*\(", "env_input"),
            (r"\binput\s*\(", "stdin_input"),
        ],
        "javascript": [
            (r"\b(req|request)\.(query|body|params|headers)\b", "http_input"),
            (r"\bprocess\.env\b", "env_input"),
            (r"\bwindow\.location\b", "location_input"),
        ],
        "typescript": [
            (r"\b(req|request)\.(query|body|params|headers)\b", "http_input"),
            (r"\bprocess\.env\b", "env_input"),
        ],
        "java": [
            (r"\b(HttpServletRequest|request)\b", "http_input"),
            (r"\bSystem\.getenv\s*\(", "env_input"),
        ],
        "go": [
            (r"\br\.(URL|Form|PostForm|Header)\b", "http_input"),
            (r"\bos\.Getenv\s*\(", "env_input"),
        ],
    }

    SINK_PATTERNS: dict[str, list[tuple[str, str]]] = {
        "python": [
            (r"\bcursor\.execute\s*\(", "sql_sink"),
            (r"\bsubprocess\.", "command_sink"),
            (r"\bos\.system\s*\(", "command_sink"),
            (r"\brequests?\.(get|post|put|delete|request)\s*\(", "http_sink"),
            (r"\bopen\s*\(", "file_sink"),
        ],
        "javascript": [
            (r"\b(eval|Function)\s*\(", "code_exec_sink"),
            (r"\bchild_process\.", "command_sink"),
            (r"\bfetch\s*\(", "http_sink"),
            (r"\b(res|response)\.send\s*\(", "response_sink"),
        ],
        "typescript": [
            (r"\b(eval|Function)\s*\(", "code_exec_sink"),
            (r"\bchild_process\.", "command_sink"),
            (r"\bfetch\s*\(", "http_sink"),
        ],
        "java": [
            (r"Runtime\.getRuntime\(\)\.exec", "command_sink"),
            (r"\.execute(Query|Update)\s*\(", "sql_sink"),
            (r"HttpClient", "http_sink"),
        ],
        "go": [
            (r"exec\.Command\s*\(", "command_sink"),
            (r"\.(Query|Exec)\s*\(", "sql_sink"),
            (r"http\.(Get|Post|Do)\s*\(", "http_sink"),
        ],
    }

    def __init__(
        self,
        max_chunk_size: int = 1500,
        min_chunk_size: int = 80,
        overlap_size: int = 60,
        use_tree_sitter: bool = True,
    ) -> None:
        self.max_chunk_size = max_chunk_size
        self.min_chunk_size = min_chunk_size
        self.overlap_size = overlap_size
        self.use_tree_sitter = use_tree_sitter
        self._parser = TreeSitterParser() if use_tree_sitter else None

    def detect_language(self, file_path: str) -> str:
        if self._parser is None:
            return "text"
        return self._parser.detect_language(file_path)

    def split_file(
        self,
        content: str,
        file_path: str,
        language: str | None = None,
    ) -> list[CodeChunk]:
        if not content.strip():
            return []

        detected = language or self.detect_language(file_path)
        chunks: list[CodeChunk] = []

        try:
            if self.use_tree_sitter and self._parser is not None:
                tree = self._parser.parse(content, detected)
                if tree is not None:
                    chunks = self._split_by_ast(content, file_path, detected, tree)

            if not chunks:
                chunks = self._split_by_regex(content, file_path, detected)

            if not chunks:
                chunks = self._split_by_lines(content, file_path, detected)

            self._enrich_chunks(chunks, content, detected)
            for chunk in chunks:
                chunk.security_indicators = self._extract_security_indicators(
                    chunk.content, detected
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("代码切分失败，回退到按行切分: file=%s error=%s", file_path, exc)
            chunks = self._split_by_lines(content, file_path, detected)

        return chunks

    async def split_file_async(
        self,
        content: str,
        file_path: str,
        language: str | None = None,
    ) -> list[CodeChunk]:
        return await asyncio.to_thread(self.split_file, content, file_path, language)

    def _split_by_ast(
        self,
        content: str,
        file_path: str,
        language: str,
        tree: Any,
    ) -> list[CodeChunk]:
        if self._parser is None:
            return []

        lines = content.splitlines()
        definitions = self._parser.extract_definitions(tree, language)
        chunks: list[CodeChunk] = []

        for definition in definitions:
            start_line = int(definition["start_point"][0])
            end_line = int(definition["end_point"][0])
            chunk_content = "\n".join(lines[start_line : end_line + 1]).strip("\n")
            if len(chunk_content.strip()) < max(20, self.min_chunk_size // 4):
                continue

            chunk = CodeChunk(
                id="",
                content=chunk_content,
                file_path=file_path,
                language=language,
                chunk_type=self._chunk_type_for(definition["type"]),
                line_start=start_line + 1,
                line_end=end_line + 1,
                byte_start=int(definition["start_byte"]),
                byte_end=int(definition["end_byte"]),
                name=definition.get("name"),
                parent_name=definition.get("parent_name"),
                ast_type=definition.get("node_type"),
                docstring=self._extract_leading_comment(lines, start_line),
            )
            if chunk.estimated_tokens > self.max_chunk_size:
                chunks.extend(self._split_large_chunk(chunk))
            else:
                chunks.append(chunk)

        return chunks

    def _split_by_regex(
        self,
        content: str,
        file_path: str,
        language: str,
    ) -> list[CodeChunk]:
        patterns = self.ENHANCED_REGEX_PATTERNS.get(language, [])
        if not patterns:
            return []

        lines = content.splitlines()
        definitions: list[dict[str, Any]] = []
        for line_index, line in enumerate(lines):
            for pattern, chunk_type in patterns:
                match = re.match(pattern, line)
                if match is None:
                    continue
                indent = len(match.group(1)) if match.lastindex and match.lastindex >= 1 else 0
                name = match.group(2) if match.lastindex and match.lastindex >= 2 else match.group(1)
                definitions.append(
                    {
                        "line": line_index,
                        "indent": indent,
                        "name": name,
                        "type": chunk_type,
                    }
                )
                break

        chunks: list[CodeChunk] = []
        for index, definition in enumerate(definitions):
            start_line = int(definition["line"])
            end_line = len(lines) - 1
            current_indent = int(definition["indent"])
            next_start = definitions[index + 1]["line"] if index + 1 < len(definitions) else None

            if next_start is not None:
                end_line = int(next_start) - 1
            elif language in {"python", "ruby"}:
                for candidate in range(start_line + 1, len(lines)):
                    line = lines[candidate]
                    if not line.strip():
                        continue
                    indent = len(line) - len(line.lstrip())
                    if indent <= current_indent:
                        end_line = candidate - 1
                        break

            chunk_content = "\n".join(lines[start_line : end_line + 1]).strip("\n")
            if len(chunk_content.strip()) < 10:
                continue
            chunk = CodeChunk(
                id="",
                content=chunk_content,
                file_path=file_path,
                language=language,
                chunk_type=definition["type"],
                line_start=start_line + 1,
                line_end=end_line + 1,
                name=str(definition["name"]).strip() or None,
                docstring=self._extract_leading_comment(lines, start_line),
            )
            if chunk.estimated_tokens > self.max_chunk_size:
                chunks.extend(self._split_large_chunk(chunk))
            else:
                chunks.append(chunk)

        return chunks

    def _split_by_lines(
        self,
        content: str,
        file_path: str,
        language: str,
    ) -> list[CodeChunk]:
        lines = content.splitlines()
        if not lines:
            return []

        total_tokens = max(1, len(content) // 4)
        avg_tokens_per_line = max(1, total_tokens // max(1, len(lines)))
        lines_per_chunk = max(12, self.max_chunk_size // avg_tokens_per_line)
        overlap_lines = max(2, self.overlap_size // avg_tokens_per_line)

        chunks: list[CodeChunk] = []
        step = max(1, lines_per_chunk - overlap_lines)
        for start in range(0, len(lines), step):
            end = min(start + lines_per_chunk, len(lines))
            chunk_content = "\n".join(lines[start:end]).strip("\n")
            if len(chunk_content.strip()) < 10:
                continue
            chunks.append(
                CodeChunk(
                    id="",
                    content=chunk_content,
                    file_path=file_path,
                    language=language,
                    chunk_type=ChunkType.MODULE,
                    line_start=start + 1,
                    line_end=end,
                )
            )
            if end >= len(lines):
                break

        return chunks

    def _split_large_chunk(self, chunk: CodeChunk) -> list[CodeChunk]:
        lines = chunk.content.splitlines()
        avg_tokens_per_line = max(1, chunk.estimated_tokens // max(1, len(lines)))
        lines_per_chunk = max(12, self.max_chunk_size // avg_tokens_per_line)
        sub_chunks: list[CodeChunk] = []

        for start in range(0, len(lines), lines_per_chunk):
            end = min(start + lines_per_chunk, len(lines))
            sub_content = "\n".join(lines[start:end]).strip("\n")
            if len(sub_content.strip()) < 10:
                continue
            sub_chunks.append(
                CodeChunk(
                    id="",
                    content=sub_content,
                    file_path=chunk.file_path,
                    language=chunk.language,
                    chunk_type=chunk.chunk_type,
                    line_start=chunk.line_start + start,
                    line_end=chunk.line_start + end - 1,
                    name=chunk.name,
                    parent_name=chunk.parent_name,
                    docstring=chunk.docstring,
                    ast_type=chunk.ast_type,
                )
            )

        return sub_chunks or [chunk]

    def _enrich_chunks(
        self,
        chunks: list[CodeChunk],
        content: str,
        language: str,
    ) -> None:
        imports = self._extract_imports(content, language)
        for chunk in chunks:
            chunk.imports = self._filter_relevant_imports(imports, chunk.content)
            chunk.calls = self._extract_function_calls(chunk.content, language)
            chunk.definitions = self._extract_definitions(chunk.content, language)
            chunk.defines = list(chunk.definitions)
            chunk.dependencies = [
                dep for dep in chunk.imports if dep not in chunk.dependencies
            ][:20]
            chunk.graph_node_id = _build_graph_node_id(
                file_path=chunk.file_path,
                chunk_type=chunk.chunk_type.value,
                name=chunk.name,
                line_start=chunk.line_start,
                line_end=chunk.line_end,
            )
            chunk.route_hints = self._extract_route_hints(chunk.content, language)
            chunk.sink_hints = self._extract_sink_hints(chunk.content, language)
            chunk.source_hints = self._extract_source_hints(chunk.content, language)

    def _extract_leading_comment(self, lines: list[str], start_line: int) -> str | None:
        collected: list[str] = []
        index = start_line - 1
        while index >= 0 and len(collected) < 6:
            raw = lines[index].strip()
            if not raw:
                if collected:
                    break
                index -= 1
                continue
            if raw.startswith(("#", "//", "/*", "*", "///")):
                collected.append(raw.lstrip("#/ *"))
                index -= 1
                continue
            break
        if not collected:
            return None
        collected.reverse()
        return " ".join(piece for piece in collected if piece).strip()[:300]

    def _extract_security_indicators(self, content: str, language: str) -> list[str]:
        indicators: list[str] = []
        patterns = list(self.SECURITY_PATTERNS.get(language, []))
        patterns.extend(
            [
                (r"password", "password"),
                (r"secret", "secret"),
                (r"token", "token"),
                (r"api[_-]?key", "api_key"),
                (r"credential", "credential"),
                (r"auth", "auth_related"),
            ]
        )
        for pattern, name in patterns:
            try:
                if re.search(pattern, content, re.IGNORECASE) and name not in indicators:
                    indicators.append(name)
            except re.error:
                continue
        return indicators[:16]

    def _extract_imports(self, content: str, language: str) -> list[str]:
        patterns = {
            "python": [r"^import\s+([\w.]+)", r"^from\s+([\w.]+)\s+import"],
            "javascript": [r"^import\s+.*\s+from\s+['\"]([^'\"]+)['\"]", r"require\(['\"]([^'\"]+)['\"]\)"],
            "typescript": [r"^import\s+.*\s+from\s+['\"]([^'\"]+)['\"]"],
            "tsx": [r"^import\s+.*\s+from\s+['\"]([^'\"]+)['\"]"],
            "java": [r"^import\s+([\w.]+);"],
            "go": [r"^\s*import\s+[\"`]([^\"`]+)[\"`]"],
            "rust": [r"^\s*use\s+([^;]+);"],
            "c": [r"^\s*#include\s+[<\"]([^>\"]+)[>\"]"],
            "cpp": [r"^\s*#include\s+[<\"]([^>\"]+)[>\"]", r"^\s*using\s+namespace\s+([^;]+);"],
            "csharp": [r"^\s*using\s+([^;]+);"],
            "php": [r"^\s*use\s+([^;]+);", r"^\s*require(?:_once)?\s*\(?['\"]([^'\"]+)['\"]\)?;"],
            "swift": [r"^\s*import\s+([A-Za-z_]\w*)"],
        }

        imports: list[str] = []
        for pattern in patterns.get(language, []):
            imports.extend(re.findall(pattern, content, re.MULTILINE))
        unique = []
        seen: set[str] = set()
        for item in imports:
            if item not in seen:
                seen.add(item)
                unique.append(item)
        return unique[:40]

    def _filter_relevant_imports(self, imports: list[str], chunk_content: str) -> list[str]:
        relevant: list[str] = []
        for item in imports:
            module_name = item.split(".")[-1].split("::")[-1].split("/")[-1]
            if module_name and re.search(rf"\b{re.escape(module_name)}\b", chunk_content):
                relevant.append(item)
        return relevant[:20]

    def _extract_function_calls(self, content: str, language: str) -> list[str]:
        matches = re.findall(r"\b([A-Za-z_]\w*(?:::\w+)*)\s*\(", content)
        keywords = {
            "python": {"if", "for", "while", "with", "return", "class", "def"},
            "javascript": {"if", "for", "while", "switch", "function", "return"},
            "typescript": {"if", "for", "while", "switch", "function", "return"},
            "java": {"if", "for", "while", "switch", "return", "new"},
            "go": {"if", "for", "switch", "return", "func", "go", "defer"},
            "rust": {"if", "for", "while", "loop", "match", "return"},
            "c": {"if", "for", "while", "switch", "return", "sizeof"},
            "cpp": {"if", "for", "while", "switch", "return", "sizeof"},
        }
        ignored = keywords.get(language, set())
        calls: list[str] = []
        for match in matches:
            if match in ignored:
                continue
            if match not in calls:
                calls.append(match)
        return calls[:32]

    def _extract_route_hints(self, content: str, language: str) -> list[str]:
        hints: list[str] = []
        for pattern in self.ROUTE_PATTERNS.get(language, []):
            try:
                for matched in re.findall(pattern, content, re.MULTILINE | re.DOTALL):
                    if isinstance(matched, tuple):
                        # 兼容正则里含 method/path 的多捕获组，优先使用路径片段。
                        value = next((item for item in reversed(matched) if str(item).strip()), "")
                    else:
                        value = matched
                    text = str(value).strip()
                    if not text:
                        continue
                    if text not in hints:
                        hints.append(text)
            except re.error:
                continue
        return hints[:20]

    def _extract_source_hints(self, content: str, language: str) -> list[str]:
        hints: list[str] = []
        patterns = list(self.SOURCE_PATTERNS.get(language, []))
        for pattern, label in patterns:
            try:
                if re.search(pattern, content, re.IGNORECASE) and label not in hints:
                    hints.append(label)
            except re.error:
                continue
        return hints[:16]

    def _extract_sink_hints(self, content: str, language: str) -> list[str]:
        hints: list[str] = []
        patterns = list(self.SINK_PATTERNS.get(language, []))
        for pattern, label in patterns:
            try:
                if re.search(pattern, content, re.IGNORECASE) and label not in hints:
                    hints.append(label)
            except re.error:
                continue
        return hints[:16]

    def _extract_definitions(self, content: str, language: str) -> list[str]:
        patterns = {
            "python": [r"def\s+([A-Za-z_]\w*)\s*\(", r"class\s+([A-Za-z_]\w*)"],
            "javascript": [r"function\s+([A-Za-z_]\w*)", r"class\s+([A-Za-z_]\w*)"],
            "typescript": [r"function\s+([A-Za-z_]\w*)", r"class\s+([A-Za-z_]\w*)"],
            "rust": [r"fn\s+([A-Za-z_]\w*)", r"struct\s+([A-Za-z_]\w*)", r"enum\s+([A-Za-z_]\w*)"],
            "c": [r"([A-Za-z_]\w*)\s*\([^;]*\)\s*\{"],
            "cpp": [r"([A-Za-z_~]\w*)\s*\([^;]*\)\s*(?:const)?\s*\{", r"(?:class|struct)\s+([A-Za-z_]\w*)"],
        }
        found: list[str] = []
        for pattern in patterns.get(language, []):
            for item in re.findall(pattern, content):
                if item not in found:
                    found.append(item)
        return found[:24]

    @staticmethod
    def _chunk_type_for(category: str) -> ChunkType:
        mapping = {
            "class": ChunkType.CLASS,
            "function": ChunkType.FUNCTION,
            "method": ChunkType.METHOD,
            "interface": ChunkType.INTERFACE,
            "struct": ChunkType.STRUCT,
            "enum": ChunkType.ENUM,
            "import": ChunkType.IMPORT,
            "macro": ChunkType.MACRO,
            "namespace": ChunkType.NAMESPACE,
        }
        return mapping.get(category, ChunkType.MODULE)
