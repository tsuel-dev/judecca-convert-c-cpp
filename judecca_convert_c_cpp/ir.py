"""Unified Judecca Intermediate Representation (JIR) and conversion metadata."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple


# ---------------------------------------------------------------------------
# Diagnostics & Options
# ---------------------------------------------------------------------------

@dataclass
class Diagnostic:
    level: str  # "info" | "warning" | "error"
    message: str
    line: int = 0
    hint: str = ""

    def format(self) -> str:
        loc = f"line {self.line}: " if self.line > 0 else ""
        tail = f" ({self.hint})" if self.hint else ""
        return f"[{self.level.upper()}] {loc}{self.message}{tail}"


@dataclass
class ConvertOptions:
    source_lang: Optional[str] = None
    target: str = "jds"            # jds | jai | jud | j9 | ghost | jjs
    word_width: str = "u64"        # u64 | u8
    max_loop: int = 100000         # upper bound for while loops in .jds/.jud
    html_mode: str = "auto"        # auto | canvas | gui | http
    float_mode: str = "int"        # int | f64
    css_source: Optional[str] = None
    fir_domain: Optional[str] = None
    canvas_width: int = 800
    canvas_height: int = 600
    http_port: int = 8080
    preserve_comments: bool = True


@dataclass
class ConvertResult:
    source_lang: str
    target: str
    code: str
    diagnostics: List[Diagnostic] = field(default_factory=list)
    needs_stdlib: bool = False
    stats: Dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Expressions
# ---------------------------------------------------------------------------

class Expr:
    pass


@dataclass
class IntLit(Expr):
    value: int
    hex_hint: bool = False


@dataclass
class FloatLit(Expr):
    value: float


@dataclass
class BoolLit(Expr):
    value: bool


@dataclass
class StrLit(Expr):
    value: str


@dataclass
class Var(Expr):
    name: str


@dataclass
class BinOp(Expr):
    op: str
    left: Expr
    right: Expr


@dataclass
class UnaryOp(Expr):
    op: str
    operand: Expr


@dataclass
class Call(Expr):
    callee: str
    args: List[Expr] = field(default_factory=list)


@dataclass
class IfExpr(Expr):
    cond: Expr
    then_expr: Expr
    else_expr: Expr


@dataclass
class Index(Expr):
    target: Expr
    index: Expr


@dataclass
class FieldAccess(Expr):
    target: Expr
    field_name: str


@dataclass
class StructLit(Expr):
    struct_name: str
    fields: List[Tuple[str, Expr]] = field(default_factory=list)


@dataclass
class ArrayLit(Expr):
    elements: List[Expr] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Statements
# ---------------------------------------------------------------------------

class Stmt:
    pass


@dataclass
class VarDecl(Stmt):
    name: str
    init: Expr
    mutable: bool = True
    var_type: str = "word"


@dataclass
class ArrayDecl(Stmt):
    name: str
    elements: List[Expr] = field(default_factory=list)
    size: int = 0


@dataclass
class Assign(Stmt):
    target: str
    value: Expr


@dataclass
class IndexAssign(Stmt):
    target: str
    index: Expr
    value: Expr


@dataclass
class FieldAssign(Stmt):
    target: str
    field_name: str
    value: Expr


@dataclass
class AugAssign(Stmt):
    target: str
    op: str  # + | - | * | / | % | & | | | ^ | << | >>
    value: Expr


@dataclass
class If(Stmt):
    cond: Expr
    then_body: List[Stmt] = field(default_factory=list)
    elifs: List[Tuple[Expr, List[Stmt]]] = field(default_factory=list)
    else_body: List[Stmt] = field(default_factory=list)


@dataclass
class While(Stmt):
    cond: Expr
    body: List[Stmt] = field(default_factory=list)
    max_iters: Optional[int] = None
    step: List[Stmt] = field(default_factory=list)


@dataclass
class DoWhile(Stmt):
    body: List[Stmt] = field(default_factory=list)
    cond: Expr = field(default_factory=lambda: BoolLit(False))
    max_iters: Optional[int] = None


@dataclass
class ForRange(Stmt):
    var: str
    start: Expr
    end: Expr
    inclusive: bool = False
    step: Optional[Expr] = None
    body: List[Stmt] = field(default_factory=list)


@dataclass
class Switch(Stmt):
    expr: Expr
    cases: List[Tuple[List[Expr], List[Stmt]]] = field(default_factory=list)
    default_body: List[Stmt] = field(default_factory=list)


@dataclass
class Return(Stmt):
    value: Optional[Expr] = None


@dataclass
class Print(Stmt):
    expr: Expr


@dataclass
class Break(Stmt):
    pass


@dataclass
class Continue(Stmt):
    pass


@dataclass
class ExprStmt(Stmt):
    expr: Expr


@dataclass
class Comment(Stmt):
    text: str


# ---------------------------------------------------------------------------
# Declarations & Module
# ---------------------------------------------------------------------------

@dataclass
class ConstDecl:
    name: str
    value: Expr


@dataclass
class StructDef:
    name: str
    fields: List[Tuple[str, str]] = field(default_factory=list)


@dataclass
class EnumDef:
    name: str
    variants: List[Tuple[str, int]] = field(default_factory=list)


@dataclass
class Param:
    name: str
    param_type: str = "word"


@dataclass
class FuncDecl:
    name: str
    params: List[Param] = field(default_factory=list)
    return_type: str = "word"
    body: List[Stmt] = field(default_factory=list)
    is_void: bool = False


@dataclass
class Module:
    source_lang: str
    word_width: str = "u64"
    consts: List[ConstDecl] = field(default_factory=list)
    enums: List[EnumDef] = field(default_factory=list)
    structs: List[StructDef] = field(default_factory=list)
    functions: List[FuncDecl] = field(default_factory=list)
    top_stmts: List[Stmt] = field(default_factory=list)
    diagnostics: List[Diagnostic] = field(default_factory=list)
    needs_stdlib: bool = False
    is_web_module: bool = False
    metadata: Dict[str, Any] = field(default_factory=dict)

    def warn(self, message: str, line: int = 0, hint: str = "") -> None:
        self.diagnostics.append(Diagnostic("warning", message, line, hint))

    def info(self, message: str, line: int = 0, hint: str = "") -> None:
        self.diagnostics.append(Diagnostic("info", message, line, hint))


# ---------------------------------------------------------------------------
# Judecca Reserved Words & Builtins
# ---------------------------------------------------------------------------

JUDECCA_KEYWORDS = frozenset({
    "fn", "let", "mut", "const", "return", "if", "else", "while", "for",
    "in", "step", "max", "match", "struct", "enum", "impl", "type", "word",
    "print", "import", "dynamic", "repeat", "snapshot", "true", "false",
    "break", "continue", "assert", "function", "pub", "export",
    "u8", "u16", "u32", "u64", "i64", "f64", "bool", "void", "bytes",
    "array", "record", "and", "or", "not", "drop", "call", "then", "do", "meta",
})

JUDECCA_HOSTCALLS = frozenset({
    # GUI
    "gui_open", "gui_clear", "gui_rect", "gui_pixel", "gui_num",
    "gui_present", "gui_key", "gui_sleep", "gui_close", "gui_line",
    "gui_ticks_ms", "gui_save_ppm",
    # f64
    "f64_add", "f64_sub", "f64_mul", "f64_div", "f64_sqrt",
    "f64_ftoi", "f64_itof", "f64_cmp", "f64_unmask",
    # FS
    "fs_write", "fs_read", "fs_exists", "fs_size", "fs_delete",
    # Net
    "net_listen", "net_local_port", "net_connect", "net_accept",
    "net_send", "net_recv", "net_close",
    # JSON
    "json_new_obj", "json_set_int", "json_parse", "json_get_int",
    "json_has_key", "json_stringify", "json_free", "json_valid",
    # HTTP
    "http_listen", "http_server_port", "http_accept_reply",
    "http_get", "http_post", "http_resp_status", "http_resp_body", "http_close",
    # Concurrency / FFI / 3D
    "atomic_new", "atomic_load", "atomic_store", "atomic_add", "atomic_cas",
    "mutex_new", "mutex_lock", "mutex_unlock",
    "chan_new", "chan_send", "chan_recv", "chan_close",
    "thread_spawn", "thread_join",
    "ffi_open", "ffi_sym", "ffi_call0", "ffi_call1", "ffi_call2",
    "ffi_call3", "ffi_call4", "ffi_close",
    "gl3d_open", "gl3d_begin", "gl3d_camera", "gl3d_cube", "gl3d_box",
    "gl3d_hud_rect", "gl3d_hud_num", "gl3d_present", "gl3d_key", "gl3d_close",
    "vk_init", "vk_shutdown", "vk_device_count", "vk_device_vendor",
    "vk_device_api_ver", "vk_alloc_buf", "vk_free_buf", "vk_print_info",
    "vk3d_open", "vk3d_begin", "vk3d_camera", "vk3d_cube", "vk3d_box",
    "vk3d_present", "vk3d_key", "vk3d_close",
})

JUDECCA_WEB_BUILTINS = frozenset({
    "web_clear", "web_rect", "web_log", "web_text",
    "web_mem_set", "web_mem_get", "web_arr_set", "web_arr_get",
    "web_slot_add", "web_domain_hash",
    "fir_decoy_guard", "fir_forge_id", "fir_protect_mix",
})

STDLIB_PREFIXES = (
    "gui_", "f64_", "fs_", "net_", "json_", "http_",
    "atomic_", "mutex_", "chan_", "thread_", "ffi_", "gl3d_", "vk_", "vk3d_",
)


def fnv1a_64(text: str) -> int:
    """FNV-1a 64-bit hash (matches Judecca FIR's web_domain_hash / string hash)."""
    h = 0xCBF29CE484222325
    for b in text.encode("utf-8"):
        h ^= b
        h = (h * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return h
