"""Tier 2 (.jai — Purgatory S-expression) Judecca code emitter."""

from __future__ import annotations

from typing import List, Tuple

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


def _has_early_return(stmts: List[Stmt], is_tail: bool = True) -> bool:
    """Detect whether statements contain a Return in non-tail position (e.g. inside while or non-final if)."""
    real = [s for s in stmts if not isinstance(s, Comment)]
    for i, s in enumerate(real):
        last = is_tail and (i == len(real) - 1)
        if isinstance(s, Return):
            if not last:
                return True
        elif isinstance(s, If):
            if last and s.else_body:
                if _has_early_return(s.then_body, True) or _has_early_return(s.else_body, True):
                    return True
                for _, eb in s.elifs:
                    if _has_early_return(eb, True):
                        return True
            else:
                if _contains_any_return([s]):
                    return True
        elif isinstance(s, (While, ForRange)):
            if _contains_any_return([s]):
                return True
    return False


def _contains_any_return(stmts: List[Stmt]) -> bool:
    for s in stmts:
        if isinstance(s, Return):
            return True
        if isinstance(s, If):
            if _contains_any_return(s.then_body) or _contains_any_return(s.else_body):
                return True
            for _, eb in s.elifs:
                if _contains_any_return(eb):
                    return True
        if isinstance(s, (While, ForRange)) and _contains_any_return(s.body):
            return True
    return False


class JaiEmitter:
    """Emits valid Tier 2 .jai S-expression code accepted by fir_surface_5tier.jud."""

    def __init__(self, module: Module, options: ConvertOptions):
        self.mod = module
        self.opts = options
        self.lines: List[str] = []

    def emit(self) -> str:
        self.lines.append("(judecca-ai 1")
        self.lines.append(f"  (word {self.mod.word_width})")

        for cd in self.mod.consts:
            self.lines.append(f"  (const {cd.name} {self._expr(cd.value)})")

        for fn in self.mod.functions:
            self._emit_func(fn)

        self.lines.append(")")
        return "\n".join(self.lines) + "\n"

    def _emit_func(self, fn: FuncDecl) -> None:
        params = " ".join(f"({p.name} {p.param_type})" for p in fn.params)
        self.lines.append(f"  (fn {fn.name} ({params}) -> {fn.return_type}")

        body = fn.body
        if _has_early_return(body, is_tail=True):
            body = self._eliminate_early_returns(body)

        for s in body:
            self._emit_stmt(s, indent=2)
        self.lines.append("  )")

    def _eliminate_early_returns(self, stmts: List[Stmt]) -> List[Stmt]:
        """Convert early returns to (_ret, _ret_done) because .jai (return x) lowers to `x;` not `:return`."""
        ret_var = "_jret"
        done_var = "_jdone"

        def rewrite_block(block: List[Stmt]) -> List[Stmt]:
            out: List[Stmt] = []
            i = 0
            while i < len(block):
                s = block[i]
                if isinstance(s, Comment):
                    i += 1
                    continue
                if isinstance(s, Return):
                    val = s.value if s.value is not None else IntLit(0)
                    out.append(Assign(ret_var, val))
                    out.append(Assign(done_var, IntLit(1)))
                    break
                if isinstance(s, If):
                    ns = If(
                        cond=s.cond,
                        then_body=rewrite_block(s.then_body),
                        elifs=[(ec, rewrite_block(eb)) for ec, eb in s.elifs],
                        else_body=rewrite_block(s.else_body),
                    )
                    out.append(ns)
                    if _contains_any_return([s]) and i + 1 < len(block):
                        rest = rewrite_block(block[i + 1:])
                        if rest:
                            out.append(If(BinOp("==", Var(done_var), IntLit(0)), rest))
                        break
                elif isinstance(s, While):
                    nw = While(
                        cond=BinOp("&&", BinOp("==", Var(done_var), IntLit(0)), s.cond),
                        body=rewrite_block(s.body),
                        max_iters=s.max_iters,
                    )
                    out.append(nw)
                    if _contains_any_return([s]) and i + 1 < len(block):
                        rest = rewrite_block(block[i + 1:])
                        if rest:
                            out.append(If(BinOp("==", Var(done_var), IntLit(0)), rest))
                        break
                elif isinstance(s, ForRange):
                    body_rw = rewrite_block(s.body)
                    if _contains_any_return([s]):
                        body_rw = [If(BinOp("==", Var(done_var), IntLit(0)), body_rw)]
                    out.append(ForRange(s.var, s.start, s.end, s.inclusive, s.step, body_rw))
                    if _contains_any_return([s]) and i + 1 < len(block):
                        rest = rewrite_block(block[i + 1:])
                        if rest:
                            out.append(If(BinOp("==", Var(done_var), IntLit(0)), rest))
                        break
                else:
                    out.append(s)
                i += 1
            return out

        return [
            VarDecl(ret_var, IntLit(0), mutable=True),
            VarDecl(done_var, IntLit(0), mutable=True),
            *rewrite_block(stmts),
            Return(Var(ret_var)),
        ]

    def _emit_stmt(self, stmt: Stmt, indent: int) -> None:
        pad = "  " * indent

        if isinstance(stmt, Comment):
            return

        if isinstance(stmt, VarDecl):
            self.lines.append(f"{pad}(let {stmt.name} {self._expr(stmt.init)})")
            return

        if isinstance(stmt, Assign):
            self.lines.append(f"{pad}(set {stmt.target} {self._expr(stmt.value)})")
            return

        if isinstance(stmt, AugAssign):
            self.lines.append(f"{pad}(set {stmt.target} ({stmt.op} {stmt.target} {self._expr(stmt.value)}))")
            return

        if isinstance(stmt, Return):
            val = self._expr(stmt.value) if stmt.value is not None else "0"
            self.lines.append(f"{pad}(return {val})")
            return

        if isinstance(stmt, Print):
            self.lines.append(f"{pad}(print {self._expr(stmt.expr)})")
            return

        if isinstance(stmt, ExprStmt):
            self.lines.append(f"{pad}(drop {self._expr(stmt.expr)})")
            return

        if isinstance(stmt, If):
            self._emit_if(stmt, indent)
            return

        if isinstance(stmt, While):
            # jai_eval_num parses u16 (0..65535)
            limit = min(stmt.max_iters or self.opts.max_loop, 65535)
            self.lines.append(f"{pad}(while {self._expr(stmt.cond)} max {limit}")
            for s in stmt.body:
                self._emit_stmt(s, indent + 1)
            self.lines.append(f"{pad})")
            return

        if isinstance(stmt, ForRange):
            end_expr = stmt.end
            if stmt.inclusive and isinstance(end_expr, IntLit):
                end_expr = IntLit(end_expr.value + 1)
            self.lines.append(f"{pad}(for {stmt.var} {self._expr(stmt.start)} {self._expr(end_expr)}")
            for s in stmt.body:
                self._emit_stmt(s, indent + 1)
            self.lines.append(f"{pad})")
            return

    def _emit_if(self, stmt: If, indent: int) -> None:
        pad = "  " * indent
        # Desugar elifs into nested else (if ...)
        else_body = stmt.else_body
        for ec, eb in reversed(stmt.elifs):
            else_body = [If(cond=ec, then_body=eb, else_body=else_body)]

        self.lines.append(f"{pad}(if {self._expr(stmt.cond)}")
        self.lines.append(f"{pad}  (then")
        for s in stmt.then_body:
            self._emit_stmt(s, indent + 2)
        self.lines.append(f"{pad}  )")
        if else_body:
            self.lines.append(f"{pad}  (else")
            for s in else_body:
                self._emit_stmt(s, indent + 2)
            self.lines.append(f"{pad}  )")
        self.lines.append(f"{pad})")

    def _expr(self, expr: Expr) -> str:
        if isinstance(expr, IntLit):
            # jai_lex only accepts decimal numbers (no 0x prefix)
            return str(expr.value)

        if isinstance(expr, BoolLit):
            return "true" if expr.value else "false"

        if isinstance(expr, StrLit):
            escaped = expr.value.replace("\\", "\\\\").replace('"', '\\"')
            return f'"{escaped}"'

        if isinstance(expr, Var):
            return expr.name

        if isinstance(expr, UnaryOp):
            if expr.op == "!":
                return f"(not {self._expr(expr.operand)})"
            return self._expr(expr.operand)

        if isinstance(expr, BinOp):
            op = expr.op
            if op == "&&":
                op = "and"
            elif op == "||":
                op = "or"
            return f"({op} {self._expr(expr.left)} {self._expr(expr.right)})"

        if isinstance(expr, Call):
            if expr.args:
                args = " ".join(self._expr(a) for a in expr.args)
                return f"(call {expr.callee} {args})"
            return f"(call {expr.callee})"

        if isinstance(expr, IfExpr):
            return f"(if {self._expr(expr.cond)} {self._expr(expr.then_expr)} {self._expr(expr.else_expr)})"

        return "0"


def emit_jai(module: Module, options: ConvertOptions) -> str:
    """Emit canonical Tier 2 (.jai) S-expression Judecca source code."""
    return JaiEmitter(module, options).emit()
