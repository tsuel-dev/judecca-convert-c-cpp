"""Tier 3 (.jud — Core Stack IR) Judecca code emitter."""

from __future__ import annotations

from typing import Dict, List, Tuple

from ..ir import (
    Assign,
    AugAssign,
    BinOp,
    BoolLit,
    Call,
    Comment,
    ConvertOptions,
    Expr,
    ExprStmt,
    ForRange,
    FuncDecl,
    If,
    IfExpr,
    IntLit,
    Module,
    Print,
    Return,
    Stmt,
    StrLit,
    UnaryOp,
    Var,
    VarDecl,
    While,
)

# Exact hostcall ID & arity map matching compiler-self/fir_surface_5tier.jud:453-763
_HOSTCALL_TABLE: Dict[str, Tuple[int, int]] = {
    # GUI
    "gui_open": (1, 2),
    "gui_clear": (2, 1),
    "gui_rect": (3, 5),
    "gui_pixel": (4, 3),
    "gui_num": (5, 4),
    "gui_present": (6, 0),
    "gui_key": (7, 1),
    "gui_sleep": (8, 1),
    "gui_close": (9, 0),
    "gui_line": (10, 5),
    "gui_ticks_ms": (11, 0),
    "gui_save_ppm": (12, 1),
    # f64
    "f64_add": (20, 2),
    "f64_sub": (21, 2),
    "f64_mul": (22, 2),
    "f64_div": (23, 2),
    "f64_sqrt": (24, 1),
    "f64_ftoi": (25, 1),
    "f64_itof": (26, 1),
    "f64_cmp": (27, 2),
    "f64_unmask": (28, 4),
    # FS
    "fs_write": (30, 2),
    "fs_read": (31, 1),
    "fs_exists": (32, 1),
    "fs_size": (33, 1),
    "fs_delete": (34, 1),
    # Net
    "net_listen": (40, 1),
    "net_local_port": (41, 1),
    "net_connect": (42, 1),
    "net_accept": (43, 1),
    "net_send": (44, 2),
    "net_recv": (45, 1),
    "net_close": (46, 1),
    # JSON
    "json_new_obj": (50, 0),
    "json_set_int": (51, 3),
    "json_parse": (52, 1),
    "json_get_int": (53, 2),
    "json_has_key": (54, 2),
    "json_stringify": (55, 1),
    "json_free": (56, 1),
    # HTTP
    "http_listen": (60, 1),
    "http_server_port": (61, 1),
    "http_accept_reply": (62, 3),
    "http_get": (63, 1),
    "http_post": (64, 2),
    "http_resp_status": (65, 1),
    "http_resp_body": (66, 1),
    "http_close": (67, 1),
}

_AUTODROP_PREFIXES = ("gui_", "f64_", "fs_", "net_", "json_", "http_", "ffi_", "gl3d_", "vk_", "vk3d_")


class JudEmitter:
    """Emits canonical Tier 3 (.jud) postfix stack IR accepted directly by Judecca FIR."""

    def __init__(self, module: Module, options: ConvertOptions):
        self.mod = module
        self.opts = options
        self.const_map: Dict[str, int] = {}
        self.lines: List[str] = []

    def emit(self) -> str:
        # In .jud core, constants are substituted directly as decimal literals
        for cd in self.mod.consts:
            if isinstance(cd.value, IntLit):
                self.const_map[cd.name] = cd.value.value

        self.lines.append(f"%{self.mod.word_width};")
        for fn in self.mod.functions:
            self._emit_func(fn)

        return "\n".join(self.lines) + "\n"

    def _emit_func(self, fn: FuncDecl) -> None:
        params = " ".join(f"{p.name}:{p.param_type}" for p in fn.params)
        self.lines.append(f":{fn.name}<{params}> -> {fn.return_type} {{")
        for s in fn.body:
            self._emit_stmt(s, indent=1)
        self.lines.append("};")

    def _emit_stmt(self, stmt: Stmt, indent: int) -> None:
        pad = "    " * indent

        if isinstance(stmt, Comment):
            return

        if isinstance(stmt, VarDecl):
            self.lines.append(f"{pad}[{stmt.name}::{self._expr(stmt.init)}];")
            return

        if isinstance(stmt, Assign):
            self.lines.append(f"{pad}{self._expr(stmt.value)} -> {stmt.target};")
            return

        if isinstance(stmt, AugAssign):
            self.lines.append(f"{pad}{stmt.target} {self._expr(stmt.value)} {stmt.op} -> {stmt.target};")
            return

        if isinstance(stmt, Return):
            val = self._expr(stmt.value) if stmt.value is not None else "0"
            self.lines.append(f"{pad}{val} :return;")
            return

        if isinstance(stmt, Print):
            self.lines.append(f"{pad}{self._expr(stmt.expr)} !;")
            return

        if isinstance(stmt, ExprStmt):
            ex = self._expr(stmt.expr)
            if isinstance(stmt.expr, Call) and any(stmt.expr.callee.startswith(p) for p in _AUTODROP_PREFIXES):
                self.lines.append(f"{pad}{ex} :drop;")
            else:
                self.lines.append(f"{pad}{ex} :drop;")
            return

        if isinstance(stmt, If):
            self._emit_if(stmt, indent)
            return

        if isinstance(stmt, While):
            limit = stmt.max_iters or self.opts.max_loop
            self.lines.append(f"{pad}{limit}#{{")
            self.lines.append(f"{pad}    {self._expr(stmt.cond)} ?{{")
            for s in stmt.body:
                self._emit_stmt(s, indent + 2)
            self.lines.append(f"{pad}    }}:{{}};")
            self.lines.append(f"{pad}}};")
            return

        if isinstance(stmt, ForRange):
            s_val = stmt.start.value if isinstance(stmt.start, IntLit) else 0
            e_val = stmt.end.value if isinstance(stmt.end, IntLit) else 0
            cnt = max(0, (e_val - s_val + 1) if stmt.inclusive else (e_val - s_val))
            self.lines.append(f"{pad}[{stmt.var}::{s_val}];")
            self.lines.append(f"{pad}{cnt}#{{")
            for s in stmt.body:
                self._emit_stmt(s, indent + 1)
            self.lines.append(f"{pad}    {stmt.var} 1 + -> {stmt.var};")
            self.lines.append(f"{pad}}};")
            return

    def _emit_if(self, stmt: If, indent: int) -> None:
        pad = "    " * indent
        else_body = stmt.else_body
        for ec, eb in reversed(stmt.elifs):
            else_body = [If(cond=ec, then_body=eb, else_body=else_body)]

        self.lines.append(f"{pad}{self._expr(stmt.cond)} ?{{")
        for s in stmt.then_body:
            self._emit_stmt(s, indent + 1)
        self.lines.append(f"{pad}}}:{{")
        for s in else_body:
            self._emit_stmt(s, indent + 1)
        self.lines.append(f"{pad}}};")

    def _expr(self, expr: Expr) -> str:
        if isinstance(expr, IntLit):
            return str(expr.value)

        if isinstance(expr, BoolLit):
            return "true" if expr.value else "false"

        if isinstance(expr, StrLit):
            escaped = (
                expr.value.replace("\\", "\\\\")
                .replace('"', '\\"')
                .replace("\n", "\\n")
                .replace("\r", "\\r")
                .replace("\t", "\\t")
            )
            return f'"{escaped}"'

        if isinstance(expr, Var):
            if expr.name in self.const_map:
                return str(self.const_map[expr.name])
            return expr.name

        if isinstance(expr, UnaryOp):
            if expr.op == "!":
                return f"{self._expr(expr.operand)} :not"
            return self._expr(expr.operand)

        if isinstance(expr, BinOp):
            op = expr.op
            if op == "==":
                op = "="
            elif op == "&&":
                op = ":and"
            elif op == "||":
                op = ":or"
            return f"{self._expr(expr.left)} {self._expr(expr.right)} {op}"

        if isinstance(expr, Call):
            args = " ".join(self._expr(a) for a in expr.args)
            hc = _HOSTCALL_TABLE.get(expr.callee)
            if hc is not None:
                hc_id, hc_argc = hc
                return f"{args} $hc<{hc_id},{hc_argc}>".strip()
            return f"{args} :{expr.callee}".strip()

        if isinstance(expr, IfExpr):
            return f"{self._expr(expr.cond)} ?{{ {self._expr(expr.then_expr)}; }}:{{ {self._expr(expr.else_expr)}; }}"

        return "0"


def emit_jud(module: Module, options: ConvertOptions) -> str:
    """Emit canonical Tier 3 (.jud) postfix stack IR."""
    return JudEmitter(module, options).emit()
