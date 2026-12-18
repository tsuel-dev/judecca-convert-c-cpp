"""Web Tier (.jjs — WebAssembly 1.0 Canvas 2D) Judecca code emitter.

Targets `runtime/fir_wasm_emit.c` so output compiles directly with:
    judeccaFIR build app.jjs --target wasm32 --web-out dist/ -o app.wasm
"""

from __future__ import annotations

from typing import List, Tuple

from ..ir import (
    Assign,
    AugAssign,
    BinOp,
    BoolLit,
    Break,
    Call,
    Comment,
    Continue,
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
    fnv1a_64,
)

_PREC = {
    "||": 1,
    "&&": 2,
    "|": 3,
    "^": 4,
    "&": 5,
    "==": 6,
    "!=": 6,
    "<": 7,
    "<=": 7,
    ">": 7,
    ">=": 7,
    "<<": 8,
    ">>": 8,
    "+": 9,
    "-": 9,
    "*": 10,
    "/": 10,
    "%": 10,
}

# Map native gui_* hostcalls to browser Canvas 2D web_* builtins when targeting .jjs
_GUI_TO_WEB = {
    "gui_clear": "web_clear",
    "gui_rect": "web_rect",
    "gui_num": "web_text",
}


class JjsEmitter:
    def __init__(self, module: Module, options: ConvertOptions):
        self.mod = module
        self.opts = options
        self.lines: List[str] = []
        self.tmp_id = 0

    def _fresh(self, prefix: str = "t") -> str:
        self.tmp_id += 1
        return f"_{prefix}_{self.tmp_id}"

    def emit(self) -> str:
        if self.opts.preserve_comments:
            self.lines.append(f"// Converted from {self.mod.source_lang} by judecca-convert (WASM 1.0 .jjs)")
            self.lines.append("// Build: judeccaFIR build <file.jjs> --target wasm32 --web-out dist/ -o app.wasm")
            self.lines.append("")

        if self.opts.fir_domain:
            h = fnv1a_64(self.opts.fir_domain)
            self.lines.append(f"// Personal Forge authorized domain: {self.opts.fir_domain}")
            self.lines.append(f"const AUTH_DOMAIN_HASH = 0x{h:x};")
            self.lines.append("")

        for cd in self.mod.consts:
            val_str, _ = self._expr(cd.value)
            self.lines.append(f"const {cd.name} = {val_str};")
        if self.mod.consts:
            self.lines.append("")

        for i, fn in enumerate(self.mod.functions):
            self._emit_func(fn)
            if i + 1 < len(self.mod.functions):
                self.lines.append("")

        return "\n".join(self.lines).rstrip() + "\n"

    def _emit_func(self, fn: FuncDecl) -> None:
        params = ", ".join(p.name for p in fn.params)
        self.lines.append(f"function {fn.name}({params}) {{")
        if fn.name == "main" and self.opts.fir_domain:
            self.lines.append("    let _fir_ok = fir_decoy_guard(AUTH_DOMAIN_HASH);")
            self.lines.append("    if (_fir_ok == 0) {")
            self.lines.append("        web_clear(0x161618);")
            self.lines.append("        web_text(40, 60, 4040, 0x71717a);")
            self.lines.append("        return 4040;")
            self.lines.append("    }")
        for s in fn.body:
            self._emit_stmt(s, indent=1)
        self.lines.append("}")

    def _emit_pre(self, pre: List[Stmt], indent: int) -> None:
        for ps in pre:
            self._emit_stmt(ps, indent)

    def _emit_stmt(self, stmt: Stmt, indent: int) -> None:
        pad = "    " * indent

        if isinstance(stmt, Comment):
            if self.opts.preserve_comments:
                for ln in stmt.text.splitlines():
                    self.lines.append(f"{pad}// {ln}")
            return

        if isinstance(stmt, Break):
            self.lines.append(f"{pad}break;")
            return

        if isinstance(stmt, Continue):
            self.lines.append(f"{pad}continue;")
            return

        if isinstance(stmt, VarDecl):
            val, pre = self._expr(stmt.init)
            self._emit_pre(pre, indent)
            self.lines.append(f"{pad}let {stmt.name} = {val};")
            return

        if isinstance(stmt, Assign):
            val, pre = self._expr(stmt.value)
            self._emit_pre(pre, indent)
            self.lines.append(f"{pad}{stmt.target} = {val};")
            return

        if isinstance(stmt, AugAssign):
            val, pre = self._expr(stmt.value)
            self._emit_pre(pre, indent)
            if stmt.op in ("+", "-", "*", "/"):
                self.lines.append(f"{pad}{stmt.target} {stmt.op}= {val};")
            else:
                self.lines.append(f"{pad}{stmt.target} = {stmt.target} {stmt.op} ({val});")
            return

        if isinstance(stmt, Return):
            if stmt.value is not None:
                val, pre = self._expr(stmt.value)
                self._emit_pre(pre, indent)
                self.lines.append(f"{pad}return {val};")
            else:
                self.lines.append(f"{pad}return 0;")
            return

        if isinstance(stmt, Print):
            val, pre = self._expr(stmt.expr)
            self._emit_pre(pre, indent)
            self.lines.append(f"{pad}web_log({val});")
            return

        if isinstance(stmt, ExprStmt):
            # Drop native-only lifecycle calls when targeting WASM Canvas
            if isinstance(stmt.expr, Call) and stmt.expr.callee in (
                "gui_open", "gui_present", "gui_sleep", "gui_close"
            ):
                return
            val, pre = self._expr(stmt.expr)
            self._emit_pre(pre, indent)
            self.lines.append(f"{pad}{val};")
            return

        if isinstance(stmt, If):
            c_str, pre = self._expr(stmt.cond)
            self._emit_pre(pre, indent)
            self.lines.append(f"{pad}if ({c_str}) {{")
            for s in stmt.then_body:
                self._emit_stmt(s, indent + 1)
            for ec, eb in stmt.elifs:
                ec_str, epre = self._expr(ec)
                if epre:
                    self.lines.append(f"{pad}}} else {{")
                    self._emit_pre(epre, indent + 1)
                    self.lines.append(f"{pad}    if ({ec_str}) {{")
                    for s in eb:
                        self._emit_stmt(s, indent + 2)
                    self.lines.append(f"{pad}    }}")
                else:
                    self.lines.append(f"{pad}}} else if ({ec_str}) {{")
                    for s in eb:
                        self._emit_stmt(s, indent + 1)
            if stmt.else_body:
                self.lines.append(f"{pad}}} else {{")
                for s in stmt.else_body:
                    self._emit_stmt(s, indent + 1)
            self.lines.append(f"{pad}}}")
            return

        if isinstance(stmt, While):
            c_str, pre = self._expr(stmt.cond)
            self._emit_pre(pre, indent)
            self.lines.append(f"{pad}while ({c_str}) {{")
            for s in stmt.body:
                self._emit_stmt(s, indent + 1)
            self.lines.append(f"{pad}}}")
            return

        if isinstance(stmt, ForRange):
            s_str, spre = self._expr(stmt.start)
            e_str, epre = self._expr(stmt.end)
            self._emit_pre(spre + epre, indent)
            cmp_op = "<=" if stmt.inclusive else "<"
            self.lines.append(f"{pad}for (let {stmt.var} = {s_str}; {stmt.var} {cmp_op} {e_str}; {stmt.var} += 1) {{")
            for s in stmt.body:
                self._emit_stmt(s, indent + 1)
            self.lines.append(f"{pad}}}")
            return

    def _expr(self, expr: Expr, parent_prec: int = 0, is_right: bool = False) -> Tuple[str, List[Stmt]]:
        if isinstance(expr, IntLit):
            if expr.hex_hint and expr.value >= 0:
                return f"0x{expr.value:x}", []
            return str(expr.value), []

        if isinstance(expr, BoolLit):
            return ("true" if expr.value else "false"), []

        if isinstance(expr, StrLit):
            return f"0x{fnv1a_64(expr.value):x}", []

        if isinstance(expr, Var):
            return expr.name, []

        if isinstance(expr, UnaryOp):
            inner, pre = self._expr(expr.operand, parent_prec=11)
            if expr.op in ("!", "-", "~"):
                if isinstance(expr.operand, BinOp):
                    return f"{expr.op}({inner})", pre
                return f"{expr.op}{inner}", pre
            return inner, pre

        if isinstance(expr, BinOp):
            op = expr.op
            prec = _PREC.get(op, 1)
            l_str, l_pre = self._expr(expr.left, parent_prec=prec, is_right=False)
            r_str, r_pre = self._expr(expr.right, parent_prec=prec, is_right=True)
            text = f"{l_str} {op} {r_str}"
            need_parens = prec < parent_prec or (prec == parent_prec and is_right)
            return (f"({text})" if need_parens else text), l_pre + r_pre

        if isinstance(expr, Call):
            pre: List[Stmt] = []
            args: List[str] = []
            callee = _GUI_TO_WEB.get(expr.callee, expr.callee)
            if expr.callee == "gui_pixel" and len(expr.args) == 3:
                # web_rect(x, y, 1, 1, rgb)
                a0, p0 = self._expr(expr.args[0])
                a1, p1 = self._expr(expr.args[1])
                a2, p2 = self._expr(expr.args[2])
                return f"web_rect({a0}, {a1}, 1, 1, {a2})", p0 + p1 + p2
            for a in expr.args:
                astr, apre = self._expr(a)
                pre.extend(apre)
                args.append(astr)
            return f"{callee}({', '.join(args)})", pre

        if isinstance(expr, IfExpr):
            # fir_wasm_emit.c doesn't have ternary expressions -> hoist to temp local
            tmp = self._fresh("tern")
            pre = [
                VarDecl(tmp, IntLit(0), mutable=True),
                If(
                    cond=expr.cond,
                    then_body=[Assign(tmp, expr.then_expr)],
                    else_body=[Assign(tmp, expr.else_expr)],
                ),
            ]
            return tmp, pre

        return "0", []


def emit_jjs(module: Module, options: ConvertOptions) -> str:
    """Emit Web Tier (.jjs — WebAssembly 1.0 Canvas 2D) Judecca source code."""
    return JjsEmitter(module, options).emit()
