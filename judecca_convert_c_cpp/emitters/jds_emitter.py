"""Tier 1 (.jds — Heaven) Judecca code emitter."""

from __future__ import annotations

from typing import List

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

# Precedence levels matching fir_surface_5tier.jud (note: bitwise < comparison in .jds!)
_PREC = {
    "||": 1,
    "&&": 2,
    "|": 3,
    "^": 3,
    "&": 3,
    "==": 4,
    "!=": 4,
    "<": 4,
    "<=": 4,
    ">": 4,
    ">=": 4,
    "<<": 5,
    ">>": 5,
    "+": 6,
    "-": 6,
    "*": 7,
    "/": 7,
    "%": 7,
}


def _escape_str(s: str) -> str:
    return (
        s.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )


class JdsEmitter:
    def __init__(self, module: Module, options: ConvertOptions):
        self.mod = module
        self.opts = options
        self.lines: List[str] = []

    def emit(self) -> str:
        self.lines.append(f"word {self.mod.word_width};")
        self.lines.append("")
        if self.opts.preserve_comments:
            self.lines.append(f"// Converted from {self.mod.source_lang} by judecca-convert (Tier 1 .jds)")
            self.lines.append("")

        for cd in self.mod.consts:
            self.lines.append(f"const {cd.name} = {self._expr(cd.value)};")
        if self.mod.consts:
            self.lines.append("")

        for i, fn in enumerate(self.mod.functions):
            self._emit_func(fn)
            if i + 1 < len(self.mod.functions):
                self.lines.append("")

        return "\n".join(self.lines).rstrip() + "\n"

    def _emit_func(self, fn: FuncDecl) -> None:
        params = ", ".join(f"{p.name}: {p.param_type}" for p in fn.params)
        self.lines.append(f"fn {fn.name}({params}) -> {fn.return_type} {{")
        for s in fn.body:
            self._emit_stmt(s, indent=1)
        self.lines.append("}")

    def _emit_stmt(self, stmt: Stmt, indent: int) -> None:
        pad = "    " * indent

        if isinstance(stmt, Comment):
            if self.opts.preserve_comments:
                for ln in stmt.text.splitlines():
                    self.lines.append(f"{pad}// {ln}")
            return

        if isinstance(stmt, VarDecl):
            mut = "mut " if stmt.mutable else ""
            self.lines.append(f"{pad}let {mut}{stmt.name}: {stmt.var_type} = {self._expr(stmt.init)};")
            return

        if isinstance(stmt, Assign):
            self.lines.append(f"{pad}{stmt.target} = {self._expr(stmt.value)};")
            return

        if isinstance(stmt, AugAssign):
            self.lines.append(f"{pad}{stmt.target} {stmt.op}= {self._expr(stmt.value)};")
            return

        if isinstance(stmt, Return):
            val = self._expr(stmt.value) if stmt.value is not None else "0"
            self.lines.append(f"{pad}return {val};")
            return

        if isinstance(stmt, Print):
            self.lines.append(f"{pad}print({self._expr(stmt.expr)});")
            return

        if isinstance(stmt, ExprStmt):
            self.lines.append(f"{pad}{self._expr(stmt.expr)};")
            return

        if isinstance(stmt, If):
            self.lines.append(f"{pad}if {self._expr(stmt.cond)} {{")
            for s in stmt.then_body:
                self._emit_stmt(s, indent + 1)
            for ec, eb in stmt.elifs:
                self.lines.append(f"{pad}}} else if {self._expr(ec)} {{")
                for s in eb:
                    self._emit_stmt(s, indent + 1)
            if stmt.else_body:
                self.lines.append(f"{pad}}} else {{")
                for s in stmt.else_body:
                    self._emit_stmt(s, indent + 1)
            self.lines.append(f"{pad}}}")
            return

        if isinstance(stmt, While):
            limit = stmt.max_iters or self.opts.max_loop
            self.lines.append(f"{pad}while {self._expr(stmt.cond)} max {limit} {{")
            for s in stmt.body:
                self._emit_stmt(s, indent + 1)
            self.lines.append(f"{pad}}}")
            return

        if isinstance(stmt, ForRange):
            dots = "..=" if stmt.inclusive else ".."
            self.lines.append(f"{pad}for {stmt.var} in {self._expr(stmt.start)}{dots}{self._expr(stmt.end)} {{")
            for s in stmt.body:
                self._emit_stmt(s, indent + 1)
            self.lines.append(f"{pad}}}")
            return

    def _expr(self, expr: Expr, parent_prec: int = 0, is_right: bool = False) -> str:
        if isinstance(expr, IntLit):
            if expr.hex_hint and expr.value >= 0:
                return f"0x{expr.value:x}"
            return str(expr.value)

        if isinstance(expr, BoolLit):
            return "true" if expr.value else "false"

        if isinstance(expr, StrLit):
            return f'"{_escape_str(expr.value)}"'

        if isinstance(expr, Var):
            return expr.name

        if isinstance(expr, UnaryOp):
            if expr.op == "!":
                inner = self._expr(expr.operand, parent_prec=9)
                if isinstance(expr.operand, (BinOp, IfExpr)):
                    return f"!({inner})"
                return f"!{inner}"
            return self._expr(expr.operand, parent_prec=parent_prec)

        if isinstance(expr, BinOp):
            op = expr.op
            prec = _PREC.get(op, 1)
            # Always parenthesize bitwise ops inside comparison/logical or vice versa
            # because .jds parses bitwise BELOW comparison!
            l_str = self._expr(expr.left, parent_prec=prec, is_right=False)
            r_str = self._expr(expr.right, parent_prec=prec, is_right=True)
            text = f"{l_str} {op} {r_str}"
            need_parens = (
                prec < parent_prec
                or (prec == parent_prec and is_right)
                or (op in ("&", "|", "^") and parent_prec >= 3)
                or (op in ("==", "!=", "<", "<=", ">", ">=") and parent_prec >= 4)
            )
            return f"({text})" if need_parens else text

        if isinstance(expr, Call):
            args = ", ".join(self._expr(a) for a in expr.args)
            return f"{expr.callee}({args})"

        if isinstance(expr, IfExpr):
            c = self._expr(expr.cond)
            t = self._expr(expr.then_expr)
            e = self._expr(expr.else_expr)
            s = f"if {c} {{ {t} }} else {{ {e} }}"
            return f"({s})" if parent_prec > 0 else s

        return "0"


def emit_jds(module: Module, options: ConvertOptions) -> str:
    """Emit canonical Tier 1 (.jds) Judecca source code."""
    return JdsEmitter(module, options).emit()
