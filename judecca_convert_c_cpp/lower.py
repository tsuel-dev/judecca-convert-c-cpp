"""Lowering passes transforming high-level JIR into Judecca-FIR-safe canonical JIR."""

from __future__ import annotations

import copy
import re
import struct
from typing import Dict, List, Optional, Set, Tuple

from .ir import (
    ArrayDecl,
    ArrayLit,
    Assign,
    AugAssign,
    BinOp,
    BoolLit,
    Break,
    Call,
    Comment,
    ConstDecl,
    Continue,
    ConvertOptions,
    DoWhile,
    Expr,
    ExprStmt,
    FieldAccess,
    FieldAssign,
    FloatLit,
    ForRange,
    FuncDecl,
    If,
    IfExpr,
    Index,
    IndexAssign,
    IntLit,
    JUDECCA_HOSTCALLS,
    JUDECCA_KEYWORDS,
    JUDECCA_WEB_BUILTINS,
    Module,
    Param,
    Print,
    Return,
    STDLIB_PREFIXES,
    Stmt,
    StrLit,
    StructLit,
    Switch,
    UnaryOp,
    Var,
    VarDecl,
    While,
    fnv1a_64,
)

# Hostcalls that Judecca's .jds frontend automatically appends `:drop` to
# when used as standalone expression statements (fir_surface_5tier.jud:1678-1701).
_JDS_AUTODROP_PREFIXES = (
    "gui_", "f64_", "fs_", "net_", "json_", "http_",
    "ffi_", "gl3d_", "vk_", "vk3d_",
)

_STRING_ACCEPTING_CALLS = frozenset({
    "http_get", "http_post", "http_accept_reply",
    "json_set_int", "json_parse", "json_get_int", "json_has_key", "json_valid",
    "gui_save_ppm", "ffi_open", "ffi_sym",
})


def sanitize_ident(name: str, preserve_builtins: bool = True) -> str:
    """Sanitize an identifier so it is always a valid non-keyword Judecca identifier."""
    if not name:
        return "v_anon"
    if preserve_builtins and (
        name == "main"
        or name in JUDECCA_HOSTCALLS
        or name in JUDECCA_WEB_BUILTINS
        or name.startswith("_builtin_")
        or name.startswith("_jud_")
    ):
        return name
    cleaned = re.sub(r"[^A-Za-z0-9_]", "_", name)
    if not cleaned or cleaned[0].isdigit():
        cleaned = "v_" + cleaned
    if cleaned in JUDECCA_KEYWORDS:
        cleaned = "v_" + cleaned
    return cleaned


def _eval_const_expr(expr: Expr, const_env: Dict[str, int]) -> Optional[int]:
    """Attempt compile-time integer constant evaluation."""
    if isinstance(expr, IntLit):
        return expr.value
    if isinstance(expr, BoolLit):
        return 1 if expr.value else 0
    if isinstance(expr, Var):
        return const_env.get(expr.name)
    if isinstance(expr, UnaryOp):
        v = _eval_const_expr(expr.operand, const_env)
        if v is None:
            return None
        if expr.op == "-":
            return -v
        if expr.op == "+":
            return v
        if expr.op == "!":
            return 1 if v == 0 else 0
        if expr.op == "~":
            return (~v) & 0xFFFFFFFFFFFFFFFF
        return None
    if isinstance(expr, BinOp):
        lv = _eval_const_expr(expr.left, const_env)
        rv = _eval_const_expr(expr.right, const_env)
        if lv is None or rv is None:
            return None
        op = expr.op
        if op == "+":
            return lv + rv
        if op == "-":
            return lv - rv
        if op == "*":
            return lv * rv
        if op in ("/", "//"):
            return 0 if rv == 0 else int(lv // rv)
        if op == "%":
            return 0 if rv == 0 else lv % rv
        if op == "**":
            return lv ** rv if 0 <= rv <= 63 else None
        if op == "<<":
            return lv << rv if 0 <= rv <= 63 else None
        if op == ">>":
            return lv >> rv if 0 <= rv <= 63 else None
        if op == "&":
            return lv & rv
        if op == "|":
            return lv | rv
        if op == "^":
            return lv ^ rv
        if op in ("==", "==="):
            return 1 if lv == rv else 0
        if op in ("!=", "!=="):
            return 1 if lv != rv else 0
        if op == "<":
            return 1 if lv < rv else 0
        if op == "<=":
            return 1 if lv <= rv else 0
        if op == ">":
            return 1 if lv > rv else 0
        if op == ">=":
            return 1 if lv >= rv else 0
    return None


def _has_break_or_continue(stmts: List[Stmt]) -> Tuple[bool, bool]:
    """Detect whether a loop body contains Break or Continue (not inside nested loops)."""
    has_brk = False
    has_cnt = False
    for s in stmts:
        if isinstance(s, Break):
            has_brk = True
        elif isinstance(s, Continue):
            has_cnt = True
        elif isinstance(s, If):
            b1, c1 = _has_break_or_continue(s.then_body)
            has_brk |= b1
            has_cnt |= c1
            for _, eb in s.elifs:
                b2, c2 = _has_break_or_continue(eb)
                has_brk |= b2
                has_cnt |= c2
            b3, c3 = _has_break_or_continue(s.else_body)
            has_brk |= b3
            has_cnt |= c3
        elif isinstance(s, Switch):
            for _, cb in s.cases:
                b1, c1 = _has_break_or_continue(cb)
                has_brk |= b1
                has_cnt |= c1
            b2, c2 = _has_break_or_continue(s.default_body)
            has_brk |= b2
            has_cnt |= c2
        # Do NOT recurse into nested While / DoWhile / ForRange
    return has_brk, has_cnt


def _ends_with_return(stmts: List[Stmt]) -> bool:
    for s in reversed(stmts):
        if isinstance(s, Comment):
            continue
        if isinstance(s, Return):
            return True
        if isinstance(s, If) and s.else_body:
            all_ret = _ends_with_return(s.then_body) and _ends_with_return(s.else_body)
            for _, eb in s.elifs:
                all_ret = all_ret and _ends_with_return(eb)
            if all_ret:
                return True
        return False
    return False


class Lowerer:
    """Lowers a parsed JIR Module into canonical Judecca-compatible JIR."""

    def __init__(self, module: Module, options: ConvertOptions):
        self.mod = copy.deepcopy(module)
        self.opts = options
        self.is_jjs = options.target == "jjs"
        self.tmp_counter = 0
        self.const_values: Dict[str, int] = {}
        self.inlined_consts: Dict[str, int] = {}
        self.inlined_const_hex: Dict[str, bool] = {}
        self.helpers_needed: Set[str] = set()
        self.struct_fields: Dict[str, List[str]] = {}
        self.local_arrays: Dict[str, int] = {}        # var -> fixed length (or base offset in jjs)
        self.local_array_bases: Dict[str, int] = {}   # var -> base slot in jjs web_arr
        self.jjs_arr_cursor = 0
        self.local_structs: Dict[str, str] = {}       # var -> struct_name
        self.fn_names: Set[str] = set()
        self.void_fns: Set[str] = set()

    def fresh(self, prefix: str) -> str:
        self.tmp_counter += 1
        return f"_{prefix}_{self.tmp_counter}"

    def run(self) -> Module:
        self.mod.word_width = self.opts.word_width

        # 1. Index struct definitions
        for sd in self.mod.structs:
            sname = sanitize_ident(sd.name)
            self.struct_fields[sname] = [sanitize_ident(fn) for fn, _ in sd.fields]

        # 2. Expand enums into constants
        for ed in self.mod.enums:
            ename = sanitize_ident(ed.name)
            for vname, vval in ed.variants:
                full = f"{ename}_{sanitize_ident(vname)}"
                self.mod.consts.append(ConstDecl(full, IntLit(vval)))

        # 3. Fold and classify constants (u16 safety for .jds/.jai/.jud!)
        kept_consts: List[ConstDecl] = []
        seen_consts: Set[str] = set()
        for cd in self.mod.consts:
            cname = sanitize_ident(cd.name)
            if cname in seen_consts:
                continue
            val = _eval_const_expr(cd.value, self.const_values)
            if val is not None:
                self.const_values[cname] = val
                self.const_values[cd.name] = val
                is_hex = isinstance(cd.value, IntLit) and cd.value.hex_hint
                if self.is_jjs:
                    if val >= 0:
                        kept_consts.append(ConstDecl(cname, IntLit(val, hex_hint=is_hex)))
                        seen_consts.add(cname)
                    else:
                        self.inlined_consts[cname] = val
                        self.inlined_const_hex[cname] = is_hex
                else:
                    # fir_surface_5tier.jud stores `const` as u16 (0..65535)
                    if 0 <= val <= 65535:
                        kept_consts.append(ConstDecl(cname, IntLit(val, hex_hint=is_hex)))
                        seen_consts.add(cname)
                    else:
                        self.inlined_consts[cname] = val
                        self.inlined_const_hex[cname] = is_hex
            else:
                # Non-constant initializer -> promote to top-level var inside main
                self.mod.top_stmts.insert(0, VarDecl(cname, cd.value, mutable=False))
        self.mod.consts = kept_consts

        # 4. Sanitize function names & synthesize main() if needed
        for fn in self.mod.functions:
            fn.name = sanitize_ident(fn.name)
            self.fn_names.add(fn.name)
            if fn.is_void:
                self.void_fns.add(fn.name)

        self._synthesize_main_if_needed()

        # Re-index function names after main synthesis
        self.fn_names = {fn.name for fn in self.mod.functions}

        # 5. Lower every function body
        lowered_fns: List[FuncDecl] = []
        for fn in self.mod.functions:
            lowered_fns.append(self._lower_func(fn))

        # 6. Inject any needed helper functions (_jud_pow, _jud_abs, _jud_min, _jud_max, _jud_isqrt)
        helpers = self._build_helpers()
        self.mod.functions = helpers + lowered_fns
        self.mod.top_stmts = []

        # 7. Detect whether stdlib hostcalls are used
        self._detect_stdlib()

        return self.mod

    def _synthesize_main_if_needed(self) -> None:
        exec_top = [s for s in self.mod.top_stmts if not isinstance(s, Comment)]
        main_fn = next((f for f in self.mod.functions if f.name == "main"), None)

        if not main_fn:
            # Check for Java/C# style Main()
            cap_main = next((f for f in self.mod.functions if f.name.lower() == "main"), None)
            if cap_main:
                cap_main.name = "main"
                main_fn = cap_main

        if exec_top:
            if main_fn is None:
                body = list(self.mod.top_stmts)
                # If last executable stmt is an ExprStmt (not print/call), return it
                if body and isinstance(body[-1], ExprStmt) and not (
                    isinstance(body[-1].expr, Call)
                    and body[-1].expr.callee in (JUDECCA_HOSTCALLS | JUDECCA_WEB_BUILTINS)
                ):
                    last_expr = body.pop()
                    assert isinstance(last_expr, ExprStmt)
                    body.append(Return(last_expr.expr))
                else:
                    body.append(Return(IntLit(0)))
                self.mod.functions.append(FuncDecl(name="main", params=[], return_type="word", body=body))
            else:
                main_fn.body = list(self.mod.top_stmts) + main_fn.body
            self.mod.top_stmts = []

    def _lower_func(self, fn: FuncDecl) -> FuncDecl:
        self.local_arrays = {}
        self.local_array_bases = {}
        self.local_structs = {}
        self.jjs_arr_cursor = 0

        new_params: List[Param] = []
        for p in fn.params:
            pname = sanitize_ident(p.name)
            # If param is a struct type, scalarize into field params
            if p.param_type in self.struct_fields:
                self.local_structs[pname] = p.param_type
                for fld in self.struct_fields[p.param_type]:
                    new_params.append(Param(f"{pname}_{fld}", "word"))
            else:
                new_params.append(Param(pname, "word"))

        # Main in Judecca takes 0 parameters (drop argc/argv or String[] args)
        if fn.name == "main" and new_params:
            self.mod.info(
                f"Removed {len(new_params)} parameter(s) from main() for Judecca entry point compatibility."
            )
            new_params = []

        lowered_body = self._lower_stmts(fn.body)
        lowered_body = self._hoist_if_exprs(lowered_body)
        if not _ends_with_return(lowered_body):
            lowered_body.append(Return(IntLit(0)))

        return FuncDecl(
            name=fn.name,
            params=new_params,
            return_type="word",
            body=lowered_body,
            is_void=False,
        )

    def _lower_stmts(
        self,
        stmts: List[Stmt],
        brk_var: Optional[str] = None,
        cnt_var: Optional[str] = None,
    ) -> List[Stmt]:
        out: List[Stmt] = []
        i = 0
        while i < len(stmts):
            s = stmts[i]
            lowered = self._lower_stmt(s, brk_var=brk_var, cnt_var=cnt_var)
            out.extend(lowered)

            # If we are in a non-jjs loop with break/continue flags and this stmt
            # could set brk_var or cnt_var, guard the remaining statements in this block.
            if (brk_var or cnt_var) and not self.is_jjs and i + 1 < len(stmts):
                sb, sc = _has_break_or_continue([s])
                if sb or sc:
                    rest = self._lower_stmts(stmts[i + 1:], brk_var=brk_var, cnt_var=cnt_var)
                    if rest:
                        guard = self._build_guard(brk_var, cnt_var)
                        out.append(If(cond=guard, then_body=rest))
                    break
            i += 1
        return out

    def _build_guard(self, brk_var: Optional[str], cnt_var: Optional[str]) -> Expr:
        conds: List[Expr] = []
        if brk_var:
            conds.append(BinOp("==", Var(brk_var), IntLit(0)))
        if cnt_var:
            conds.append(BinOp("==", Var(cnt_var), IntLit(0)))
        if len(conds) == 2:
            return BinOp("&&", conds[0], conds[1])
        return conds[0]

    def _lower_stmt(
        self,
        stmt: Stmt,
        brk_var: Optional[str] = None,
        cnt_var: Optional[str] = None,
    ) -> List[Stmt]:
        if isinstance(stmt, Comment):
            return [stmt] if self.opts.preserve_comments else []

        if isinstance(stmt, Break):
            if self.is_jjs:
                return [Break()]
            if brk_var:
                return [Assign(brk_var, IntLit(1))]
            return []

        if isinstance(stmt, Continue):
            if self.is_jjs:
                return [Continue()]
            if cnt_var:
                return [Assign(cnt_var, IntLit(1))]
            return []

        if isinstance(stmt, VarDecl):
            name = sanitize_ident(stmt.name)
            # Struct literal scalarization
            if isinstance(stmt.init, StructLit):
                sname = sanitize_ident(stmt.init.struct_name)
                self.local_structs[name] = sname
                decls: List[Stmt] = []
                provided = {sanitize_ident(k): v for k, v in stmt.init.fields}
                field_order = self.struct_fields.get(sname) or list(provided.keys())
                for fld in field_order:
                    fval = provided.get(fld, IntLit(0))
                    decls.append(VarDecl(f"{name}_{fld}", self._lower_expr(fval), mutable=True))
                return decls
            # Array literal declaration
            if isinstance(stmt.init, ArrayLit):
                return self._lower_array_decl(ArrayDecl(name, stmt.init.elements, len(stmt.init.elements)))
            return [VarDecl(name, self._lower_expr(stmt.init), mutable=stmt.mutable, var_type="word")]

        if isinstance(stmt, ArrayDecl):
            return self._lower_array_decl(stmt)

        if isinstance(stmt, Assign):
            tname = sanitize_ident(stmt.target)
            if isinstance(stmt.value, StructLit):
                sname = sanitize_ident(stmt.value.struct_name)
                self.local_structs[tname] = sname
                provided = {sanitize_ident(k): v for k, v in stmt.value.fields}
                field_order = self.struct_fields.get(sname) or list(provided.keys())
                return [
                    Assign(f"{tname}_{fld}", self._lower_expr(provided.get(fld, IntLit(0))))
                    for fld in field_order
                ]
            return [Assign(tname, self._lower_expr(stmt.value))]

        if isinstance(stmt, FieldAssign):
            tname = sanitize_ident(stmt.target)
            fname = sanitize_ident(stmt.field_name)
            return [Assign(f"{tname}_{fname}", self._lower_expr(stmt.value))]

        if isinstance(stmt, IndexAssign):
            return self._lower_index_assign(stmt)

        if isinstance(stmt, AugAssign):
            tname = sanitize_ident(stmt.target)
            val = self._lower_expr(stmt.value)
            op = "/" if stmt.op == "//" else stmt.op
            # Note: fir_surface_5tier.jud supports +=, -=, *=, %= (NOT /= or bitwise)
            if op in ("+", "-", "*", "%") and not self.is_jjs:
                return [AugAssign(tname, op, val)]
            if op in ("+", "-", "*", "/") and self.is_jjs:
                return [AugAssign(tname, op, val)]
            return [Assign(tname, BinOp(op, Var(tname), val))]

        if isinstance(stmt, Print):
            ex = self._lower_expr(stmt.expr)
            if self.is_jjs:
                return [ExprStmt(Call("web_log", [ex]))]
            return [Print(ex)]

        if isinstance(stmt, Return):
            val = self._lower_expr(stmt.value) if stmt.value is not None else IntLit(0)
            return [Return(val)]

        if isinstance(stmt, ExprStmt):
            ex = self._lower_expr(stmt.expr)
            if self.is_jjs:
                return [ExprStmt(ex)]
            # In .jds/.jud, non-autodrop function calls leave a word on the stack!
            if isinstance(ex, Call):
                if any(ex.callee.startswith(p) for p in _JDS_AUTODROP_PREFIXES):
                    return [ExprStmt(ex)]
                return [VarDecl(self.fresh("drop"), ex, mutable=False)]
            return [VarDecl(self.fresh("drop"), ex, mutable=False)]

        if isinstance(stmt, If):
            cond = self._lower_expr(stmt.cond)
            then_b = self._lower_stmts(stmt.then_body, brk_var=brk_var, cnt_var=cnt_var)
            elifs_b = [
                (self._lower_expr(ec), self._lower_stmts(eb, brk_var=brk_var, cnt_var=cnt_var))
                for ec, eb in stmt.elifs
            ]
            else_b = self._lower_stmts(stmt.else_body, brk_var=brk_var, cnt_var=cnt_var)
            return [If(cond=cond, then_body=then_b, elifs=elifs_b, else_body=else_b)]

        if isinstance(stmt, While):
            return self._lower_while(stmt)

        if isinstance(stmt, DoWhile):
            flag = self.fresh("do")
            init_decl = VarDecl(flag, IntLit(1), mutable=True)
            body = [Assign(flag, IntLit(0))] + list(stmt.body)
            cond = BinOp("||", BinOp("!=", Var(flag), IntLit(0)), stmt.cond)
            return [init_decl] + self._lower_while(While(cond=cond, body=body, max_iters=stmt.max_iters))

        if isinstance(stmt, ForRange):
            return self._lower_for_range(stmt)

        if isinstance(stmt, Switch):
            return self._lower_switch(stmt, brk_var=brk_var, cnt_var=cnt_var)

        return []

    def _lower_array_decl(self, decl: ArrayDecl) -> List[Stmt]:
        name = sanitize_ident(decl.name)
        n = max(decl.size, len(decl.elements))
        if n <= 0:
            n = 1
        elems = [self._lower_expr(e) for e in decl.elements]
        while len(elems) < n:
            elems.append(IntLit(0))

        self.local_arrays[name] = n
        if self.is_jjs:
            base = self.jjs_arr_cursor
            self.local_array_bases[name] = base
            self.jjs_arr_cursor += n
            out: List[Stmt] = []
            for idx, el in enumerate(elems):
                out.append(ExprStmt(Call("web_arr_set", [IntLit(base + idx), el])))
            return out

        # Scalarized slots for native .jds/.jai/.jud (zero-dependency!)
        if n > 32:
            self.mod.warn(
                f"Array '{name}' has {n} elements; clamping scalarized slots to 32.",
                hint="For large buffers, consider targeting --to jjs (web_arr_set/get) or .jud :array_new",
            )
            n = 32
            self.local_arrays[name] = n
            elems = elems[:n]
        return [VarDecl(f"{name}_{i}", el, mutable=True) for i, el in enumerate(elems)]

    def _lower_index_assign(self, stmt: IndexAssign) -> List[Stmt]:
        name = sanitize_ident(stmt.target)
        idx = self._lower_expr(stmt.index)
        val = self._lower_expr(stmt.value)

        if self.is_jjs:
            base = self.local_array_bases.get(name, 0)
            pos = idx if base == 0 else BinOp("+", IntLit(base), idx)
            return [ExprStmt(Call("web_arr_set", [pos, val]))]

        n = self.local_arrays.get(name, 0)
        if n == 0:
            self.mod.warn(f"Indexed assignment to unknown array '{name}' lowered as no-op.")
            return []
        cidx = _eval_const_expr(idx, self.const_values)
        if cidx is not None and 0 <= cidx < n:
            return [Assign(f"{name}_{cidx}", val)]

        tmp_i = self.fresh("idx")
        tmp_v = self.fresh("val")
        branches: List[Tuple[Expr, List[Stmt]]] = [
            (BinOp("==", Var(tmp_i), IntLit(k)), [Assign(f"{name}_{k}", Var(tmp_v))])
            for k in range(n)
        ]
        first_c, first_b = branches[0]
        return [
            VarDecl(tmp_i, idx, mutable=False),
            VarDecl(tmp_v, val, mutable=False),
            If(cond=first_c, then_body=first_b, elifs=branches[1:], else_body=[]),
        ]

    def _inject_step_before_continue(self, stmts: List[Stmt], step: List[Stmt]) -> List[Stmt]:
        """For .jjs native loops with a post-step, ensure `continue` executes `step` first."""
        out: List[Stmt] = []
        for s in stmts:
            if isinstance(s, Continue):
                out.extend(copy.deepcopy(step))
                out.append(Continue())
            elif isinstance(s, If):
                out.append(
                    If(
                        cond=s.cond,
                        then_body=self._inject_step_before_continue(s.then_body, step),
                        elifs=[(ec, self._inject_step_before_continue(eb, step)) for ec, eb in s.elifs],
                        else_body=self._inject_step_before_continue(s.else_body, step),
                    )
                )
            else:
                out.append(s)
        return out

    def _lower_while(self, stmt: While) -> List[Stmt]:
        max_n = stmt.max_iters or self.opts.max_loop
        cond = self._lower_expr(stmt.cond)
        has_brk, has_cnt = _has_break_or_continue(stmt.body)
        step_stmts = self._lower_stmts(stmt.step) if stmt.step else []

        if self.is_jjs:
            body = self._lower_stmts(stmt.body)
            if step_stmts and has_cnt:
                body = self._inject_step_before_continue(body, step_stmts)
            return [While(cond=cond, body=body + step_stmts, max_iters=max_n)]

        if not has_brk and not has_cnt:
            body = self._lower_stmts(stmt.body)
            return [While(cond=cond, body=body + step_stmts, max_iters=max_n)]

        pre: List[Stmt] = []
        brk_var: Optional[str] = None
        cnt_var: Optional[str] = None
        if has_brk:
            brk_var = self.fresh("brk")
            pre.append(VarDecl(brk_var, IntLit(0), mutable=True))
            cond = BinOp("&&", BinOp("==", Var(brk_var), IntLit(0)), cond)
        body_prefix: List[Stmt] = []
        if has_cnt:
            cnt_var = self.fresh("cnt")
            body_prefix.append(VarDecl(cnt_var, IntLit(0), mutable=True))

        body = body_prefix + self._lower_stmts(stmt.body, brk_var=brk_var, cnt_var=cnt_var)
        # Post-step (e.g. `i++` from `for (init; cond; step)`) MUST run on `continue`,
        # and must NOT run after `break`.
        if step_stmts:
            if brk_var:
                body.append(If(BinOp("==", Var(brk_var), IntLit(0)), step_stmts))
            else:
                body.extend(step_stmts)
        return pre + [While(cond=cond, body=body, max_iters=max_n)]

    def _lower_for_range(self, stmt: ForRange) -> List[Stmt]:
        vname = sanitize_ident(stmt.var)
        start = self._lower_expr(stmt.start)
        end = self._lower_expr(stmt.end)
        step = self._lower_expr(stmt.step) if stmt.step is not None else IntLit(1)

        c_start = _eval_const_expr(start, self.const_values)
        c_end = _eval_const_expr(end, self.const_values)
        c_step = _eval_const_expr(step, self.const_values)
        has_brk, has_cnt = _has_break_or_continue(stmt.body)

        # Keep native `for i in a..b` when compile-time u16 constant range with step 1 and no break/continue
        if (
            not self.is_jjs
            and not has_brk
            and not has_cnt
            and c_start is not None
            and c_end is not None
            and c_step == 1
            and 0 <= c_start <= 65535
            and 0 <= c_end <= 65535
            and c_start <= c_end
        ):
            body = self._lower_stmts(stmt.body)
            return [
                ForRange(
                    var=vname,
                    start=IntLit(c_start),
                    end=IntLit(c_end),
                    inclusive=stmt.inclusive,
                    step=None,
                    body=body,
                )
            ]

        # General lowering to while loop with explicit post-step
        init = VarDecl(vname, start, mutable=True)
        if c_step is not None and c_step < 0:
            cmp_op = ">=" if stmt.inclusive else ">"
            step_assign = Assign(vname, BinOp("-", Var(vname), IntLit(-c_step)))
        else:
            cmp_op = "<=" if stmt.inclusive else "<"
            step_assign = Assign(vname, BinOp("+", Var(vname), step))

        cond = BinOp(cmp_op, Var(vname), end)
        while_stmt = While(
            cond=cond,
            body=list(stmt.body),
            max_iters=self.opts.max_loop,
            step=[step_assign],
        )
        return [init] + self._lower_while(while_stmt)

    def _lower_switch(
        self,
        stmt: Switch,
        brk_var: Optional[str] = None,
        cnt_var: Optional[str] = None,
    ) -> List[Stmt]:
        tmp = self.fresh("sw")
        init = VarDecl(tmp, self._lower_expr(stmt.expr), mutable=False)

        def strip_trailing_break(body: List[Stmt]) -> List[Stmt]:
            res = list(body)
            while res and isinstance(res[-1], Break):
                res.pop()
            return res

        branches: List[Tuple[Expr, List[Stmt]]] = []
        for match_vals, body in stmt.cases:
            if not match_vals:
                continue
            cond: Expr = BinOp("==", Var(tmp), self._lower_expr(match_vals[0]))
            for mv in match_vals[1:]:
                cond = BinOp("||", cond, BinOp("==", Var(tmp), self._lower_expr(mv)))
            clean_body = strip_trailing_break(body)
            branches.append((cond, self._lower_stmts(clean_body, brk_var=brk_var, cnt_var=cnt_var)))

        default_b = self._lower_stmts(
            strip_trailing_break(stmt.default_body), brk_var=brk_var, cnt_var=cnt_var
        )
        if not branches:
            return [init] + default_b
        first_c, first_b = branches[0]
        return [init, If(cond=first_c, then_body=first_b, elifs=branches[1:], else_body=default_b)]

    def _lower_expr(self, expr: Expr, allow_str: bool = False) -> Expr:
        if isinstance(expr, IntLit):
            if expr.value < 0:
                if self.is_jjs:
                    return UnaryOp("-", IntLit(-expr.value))
                return BinOp("-", IntLit(0), IntLit(-expr.value))
            return expr

        if isinstance(expr, FloatLit):
            if self.opts.float_mode == "f64" and not self.is_jjs:
                bits = struct.unpack("<Q", struct.pack("<d", float(expr.value)))[0]
                self.mod.needs_stdlib = True
                return IntLit(bits, hex_hint=True)
            iv = int(expr.value)
            if float(iv) != expr.value:
                self.mod.info(
                    f"Float literal {expr.value} truncated to integer {iv} (use --float-mode f64 for IEEE-754 hostcalls)."
                )
            return self._lower_expr(IntLit(iv))

        if isinstance(expr, BoolLit):
            return expr

        if isinstance(expr, StrLit):
            if allow_str and not self.is_jjs:
                return expr
            h = fnv1a_64(expr.value)
            self.mod.info(
                f"String literal {expr.value!r} lowered to FNV-1a 64-bit hash 0x{h:x}."
            )
            return IntLit(h, hex_hint=True)

        if isinstance(expr, Var):
            name = sanitize_ident(expr.name)
            if name in self.inlined_consts:
                v = self.inlined_consts[name]
                if v < 0:
                    return BinOp("-", IntLit(0), IntLit(-v)) if not self.is_jjs else UnaryOp("-", IntLit(-v))
                return IntLit(v, hex_hint=self.inlined_const_hex.get(name, False))
            return Var(name)

        if isinstance(expr, FieldAccess):
            if isinstance(expr.target, Var):
                tname = sanitize_ident(expr.target.name)
                fname = sanitize_ident(expr.field_name)
                # Enum member access: EnumName.Variant
                enum_key = f"{tname}_{fname}"
                if enum_key in self.inlined_consts:
                    return self._lower_expr(IntLit(self.inlined_consts[enum_key]))
                if enum_key in self.const_values:
                    return Var(enum_key)
                # Array .length / .len
                if fname in ("length", "len", "Length", "Count", "size") and tname in self.local_arrays:
                    return IntLit(self.local_arrays[tname])
                return Var(f"{tname}_{fname}")
            return IntLit(0)

        if isinstance(expr, Index):
            return self._lower_index_expr(expr)

        if isinstance(expr, UnaryOp):
            op = expr.op
            if op == "+":
                return self._lower_expr(expr.operand)
            if op == "-":
                if isinstance(expr.operand, IntLit):
                    return self._lower_expr(IntLit(-expr.operand.value))
                if isinstance(expr.operand, FloatLit):
                    return self._lower_expr(FloatLit(-expr.operand.value))
                inner = self._lower_expr(expr.operand)
                if self.is_jjs:
                    return UnaryOp("-", inner)
                return BinOp("-", IntLit(0), inner)
            if op == "~":
                inner = self._lower_expr(expr.operand)
                if self.is_jjs:
                    return UnaryOp("~", inner)
                return BinOp("^", inner, IntLit(0xFFFFFFFFFFFFFFFF, hex_hint=True))
            if op == "!":
                return UnaryOp("!", self._lower_expr(expr.operand))
            return self._lower_expr(expr.operand)

        if isinstance(expr, BinOp):
            op = expr.op
            if op == "//":
                op = "/"
            elif op == "===":
                op = "=="
            elif op == "!==":
                op = "!="
            elif op == "**":
                self.helpers_needed.add("pow")
                return Call("_jud_pow", [self._lower_expr(expr.left), self._lower_expr(expr.right)])

            left = self._lower_expr(expr.left)
            right = self._lower_expr(expr.right)
            return BinOp(op, left, right)

        if isinstance(expr, IfExpr):
            c = self._lower_expr(expr.cond)
            t = self._lower_expr(expr.then_expr)
            e = self._lower_expr(expr.else_expr)
            return IfExpr(c, t, e)

        if isinstance(expr, Call):
            return self._lower_call(expr)

        return IntLit(0)

    def _lower_index_expr(self, expr: Index) -> Expr:
        if not isinstance(expr.target, Var):
            return IntLit(0)
        name = sanitize_ident(expr.target.name)
        idx = self._lower_expr(expr.index)

        if self.is_jjs:
            base = self.local_array_bases.get(name, 0)
            pos = idx if base == 0 else BinOp("+", IntLit(base), idx)
            return Call("web_arr_get", [pos])

        n = self.local_arrays.get(name, 0)
        if n == 0:
            self.mod.warn(f"Index read on unknown array '{name}' lowered to 0.")
            return IntLit(0)
        cidx = _eval_const_expr(idx, self.const_values)
        if cidx is not None and 0 <= cidx < n:
            return Var(f"{name}_{cidx}")

        # Build balanced chained if-expression
        acc: Expr = IntLit(0)
        for k in range(n - 1, -1, -1):
            acc = IfExpr(BinOp("==", idx, IntLit(k)), Var(f"{name}_{k}"), acc)
        return acc

    def _lower_call(self, call: Call) -> Expr:
        callee = call.callee

        # Special compiler-normalized builtins
        if callee == "_builtin_len" and len(call.args) == 1:
            a0 = call.args[0]
            if isinstance(a0, Var):
                an = sanitize_ident(a0.name)
                if an in self.local_arrays:
                    return IntLit(self.local_arrays[an])
            if isinstance(a0, StrLit):
                return IntLit(len(a0.value.encode("utf-8")))
            return IntLit(0)

        if callee == "_builtin_abs" and len(call.args) == 1:
            self.helpers_needed.add("abs")
            return Call("_jud_abs", [self._lower_expr(call.args[0])])

        if callee == "_builtin_min" and len(call.args) >= 2:
            self.helpers_needed.add("min")
            res = Call("_jud_min", [self._lower_expr(call.args[0]), self._lower_expr(call.args[1])])
            for extra in call.args[2:]:
                res = Call("_jud_min", [res, self._lower_expr(extra)])
            return res

        if callee == "_builtin_max" and len(call.args) >= 2:
            self.helpers_needed.add("max")
            res = Call("_jud_max", [self._lower_expr(call.args[0]), self._lower_expr(call.args[1])])
            for extra in call.args[2:]:
                res = Call("_jud_max", [res, self._lower_expr(extra)])
            return res

        if callee == "_builtin_pow" and len(call.args) == 2:
            self.helpers_needed.add("pow")
            return Call("_jud_pow", [self._lower_expr(call.args[0]), self._lower_expr(call.args[1])])

        if callee == "_builtin_sqrt" and len(call.args) == 1:
            if self.opts.float_mode == "f64" and not self.is_jjs:
                self.mod.needs_stdlib = True
                return Call("f64_ftoi", [Call("f64_sqrt", [Call("f64_itof", [self._lower_expr(call.args[0])])])])
            self.helpers_needed.add("isqrt")
            return Call("_jud_isqrt", [self._lower_expr(call.args[0])])

        if callee == "_builtin_int" and len(call.args) == 1:
            return self._lower_expr(call.args[0])

        # Expand struct argument variables into their scalarized fields when calling user functions
        cname = sanitize_ident(callee)
        allow_str = cname in _STRING_ACCEPTING_CALLS
        new_args: List[Expr] = []
        for a in call.args:
            if isinstance(a, Var) and sanitize_ident(a.name) in self.local_structs:
                vn = sanitize_ident(a.name)
                sname = self.local_structs[vn]
                for fld in self.struct_fields.get(sname, []):
                    new_args.append(Var(f"{vn}_{fld}"))
            else:
                new_args.append(self._lower_expr(a, allow_str=allow_str))
        return Call(cname, new_args)

    # ------------------------------------------------------------------
    # IfExpr hoisting pass: eliminates inline `if { } else { }` expressions
    # across all targets, avoiding judeccaFIR's C99 JTOK_SEMI stack reset bug
    # when an if-expression appears inside `+=`, `+`, or call arguments.
    # ------------------------------------------------------------------
    def _expr_has_if(self, expr: Expr) -> bool:
        if isinstance(expr, IfExpr):
            return True
        if isinstance(expr, BinOp):
            return self._expr_has_if(expr.left) or self._expr_has_if(expr.right)
        if isinstance(expr, UnaryOp):
            return self._expr_has_if(expr.operand)
        if isinstance(expr, Call):
            return any(self._expr_has_if(a) for a in expr.args)
        return False

    def _hoist_expr(self, expr: Expr, pre: List[Stmt]) -> Expr:
        if isinstance(expr, IfExpr):
            tmp = self.fresh("sel")
            pre.append(VarDecl(tmp, IntLit(0), mutable=True))

            # Flatten right-nested `if c1 { a } else { if c2 { b } else { c } }`
            # into clean `if c1 { _sel = a; } else if c2 { _sel = b; } else { _sel = c; }`
            c0 = self._hoist_expr(expr.cond, pre)
            t0_pre: List[Stmt] = []
            t0_val = self._hoist_expr(expr.then_expr, t0_pre)
            then_body: List[Stmt] = t0_pre + [Assign(tmp, t0_val)]

            elifs: List[Tuple[Expr, List[Stmt]]] = []
            cur_else: Expr = expr.else_expr
            while isinstance(cur_else, IfExpr) and not self._expr_has_if(cur_else.cond):
                ec = cur_else.cond
                eb_pre: List[Stmt] = []
                eb_val = self._hoist_expr(cur_else.then_expr, eb_pre)
                elifs.append((ec, eb_pre + [Assign(tmp, eb_val)]))
                cur_else = cur_else.else_expr

            else_pre: List[Stmt] = []
            else_val = self._hoist_expr(cur_else, else_pre)
            else_body: List[Stmt] = else_pre + [Assign(tmp, else_val)]

            pre.append(If(cond=c0, then_body=then_body, elifs=elifs, else_body=else_body))
            return Var(tmp)

        if isinstance(expr, BinOp):
            left = self._hoist_expr(expr.left, pre)
            right = self._hoist_expr(expr.right, pre)
            return BinOp(expr.op, left, right)

        if isinstance(expr, UnaryOp):
            return UnaryOp(expr.op, self._hoist_expr(expr.operand, pre))

        if isinstance(expr, Call):
            return Call(expr.callee, [self._hoist_expr(a, pre) for a in expr.args])

        return expr

    def _hoist_if_exprs(self, stmts: List[Stmt]) -> List[Stmt]:
        out: List[Stmt] = []
        for s in stmts:
            pre: List[Stmt] = []
            if isinstance(s, VarDecl):
                init = self._hoist_expr(s.init, pre)
                out.extend(pre)
                out.append(VarDecl(s.name, init, mutable=s.mutable, var_type=s.var_type))
            elif isinstance(s, Assign):
                val = self._hoist_expr(s.value, pre)
                out.extend(pre)
                out.append(Assign(s.target, val))
            elif isinstance(s, AugAssign):
                val = self._hoist_expr(s.value, pre)
                out.extend(pre)
                out.append(AugAssign(s.target, s.op, val))
            elif isinstance(s, Print):
                ex = self._hoist_expr(s.expr, pre)
                out.extend(pre)
                out.append(Print(ex))
            elif isinstance(s, Return):
                val = self._hoist_expr(s.value, pre) if s.value is not None else None
                out.extend(pre)
                out.append(Return(val))
            elif isinstance(s, ExprStmt):
                ex = self._hoist_expr(s.expr, pre)
                out.extend(pre)
                out.append(ExprStmt(ex))
            elif isinstance(s, If):
                cond = self._hoist_expr(s.cond, pre)
                out.extend(pre)
                then_b = self._hoist_if_exprs(s.then_body)
                else_b = self._hoist_if_exprs(s.else_body)
                clean_elifs: List[Tuple[Expr, List[Stmt]]] = []
                # Rebuild any elif whose condition contains an IfExpr as nested else-block
                # so its hoisted setup runs only if prior branches were false.
                for idx in range(len(s.elifs) - 1, -1, -1):
                    ec, eb = s.elifs[idx]
                    eb_h = self._hoist_if_exprs(eb)
                    if self._expr_has_if(ec):
                        ep: List[Stmt] = []
                        ec_h = self._hoist_expr(ec, ep)
                        else_b = ep + [If(cond=ec_h, then_body=eb_h, elifs=clean_elifs, else_body=else_b)]
                        clean_elifs = []
                    else:
                        clean_elifs.insert(0, (ec, eb_h))
                out.append(If(cond=cond, then_body=then_b, elifs=clean_elifs, else_body=else_b))
            elif isinstance(s, While):
                body_h = self._hoist_if_exprs(s.body)
                if self._expr_has_if(s.cond):
                    wcond = self.fresh("wcond")
                    p_init: List[Stmt] = []
                    c_init = self._hoist_expr(s.cond, p_init)
                    p_end: List[Stmt] = []
                    c_end = self._hoist_expr(s.cond, p_end)
                    out.extend(p_init)
                    out.append(VarDecl(wcond, c_init, mutable=True))
                    out.append(
                        While(
                            cond=Var(wcond),
                            body=body_h + p_end + [Assign(wcond, c_end)],
                            max_iters=s.max_iters,
                        )
                    )
                else:
                    out.append(While(cond=s.cond, body=body_h, max_iters=s.max_iters))
            elif isinstance(s, ForRange):
                out.append(
                    ForRange(
                        var=s.var,
                        start=s.start,
                        end=s.end,
                        inclusive=s.inclusive,
                        step=s.step,
                        body=self._hoist_if_exprs(s.body),
                    )
                )
            else:
                out.append(s)
        return out

    def _build_helpers(self) -> List[FuncDecl]:
        helpers: List[FuncDecl] = []

        if "abs" in self.helpers_needed:
            # Handle 64-bit unsigned two's complement negative detection: x >= 0x8000000000000000
            if self.is_jjs:
                body: List[Stmt] = [
                    If(
                        BinOp("<", Var("x"), IntLit(0)),
                        [Return(UnaryOp("-", Var("x")))],
                        else_body=[Return(Var("x"))],
                    )
                ]
            else:
                body = [
                    If(
                        BinOp(">=", Var("x"), IntLit(0x8000000000000000, hex_hint=True)),
                        [Return(BinOp("-", IntLit(0), Var("x")))],
                        else_body=[Return(Var("x"))],
                    )
                ]
            helpers.append(FuncDecl("_jud_abs", [Param("x")], "word", body))

        if "min" in self.helpers_needed:
            helpers.append(
                FuncDecl(
                    "_jud_min",
                    [Param("a"), Param("b")],
                    "word",
                    [If(BinOp("<=", Var("a"), Var("b")), [Return(Var("a"))], else_body=[Return(Var("b"))])],
                )
            )

        if "max" in self.helpers_needed:
            helpers.append(
                FuncDecl(
                    "_jud_max",
                    [Param("a"), Param("b")],
                    "word",
                    [If(BinOp(">=", Var("a"), Var("b")), [Return(Var("a"))], else_body=[Return(Var("b"))])],
                )
            )

        if "pow" in self.helpers_needed:
            helpers.append(
                FuncDecl(
                    "_jud_pow",
                    [Param("base"), Param("exp")],
                    "word",
                    [
                        VarDecl("res", IntLit(1), mutable=True),
                        VarDecl("b", Var("base"), mutable=True),
                        VarDecl("e", Var("exp"), mutable=True),
                        While(
                            BinOp(">", Var("e"), IntLit(0)),
                            [
                                If(
                                    BinOp("==", BinOp("&", Var("e"), IntLit(1)), IntLit(1)),
                                    [Assign("res", BinOp("*", Var("res"), Var("b")))],
                                ),
                                Assign("b", BinOp("*", Var("b"), Var("b"))),
                                Assign("e", BinOp(">>", Var("e"), IntLit(1))),
                            ],
                            max_iters=64,
                        ),
                        Return(Var("res")),
                    ],
                )
            )

        if "isqrt" in self.helpers_needed:
            helpers.append(
                FuncDecl(
                    "_jud_isqrt",
                    [Param("n")],
                    "word",
                    [
                        If(BinOp("<=", Var("n"), IntLit(1)), [Return(Var("n"))]),
                        VarDecl("x", Var("n"), mutable=True),
                        VarDecl("y", BinOp("/", BinOp("+", Var("x"), IntLit(1)), IntLit(2)), mutable=True),
                        While(
                            BinOp("<", Var("y"), Var("x")),
                            [
                                Assign("x", Var("y")),
                                Assign("y", BinOp("/", BinOp("+", Var("x"), BinOp("/", Var("n"), Var("x"))), IntLit(2))),
                            ],
                            max_iters=128,
                        ),
                        Return(Var("x")),
                    ],
                )
            )

        return helpers

    def _detect_stdlib(self) -> None:
        if self.mod.needs_stdlib:
            return

        def scan_expr(e: Expr) -> bool:
            if isinstance(e, Call):
                if any(e.callee.startswith(p) for p in STDLIB_PREFIXES):
                    return True
                return any(scan_expr(a) for a in e.args)
            if isinstance(e, BinOp):
                return scan_expr(e.left) or scan_expr(e.right)
            if isinstance(e, UnaryOp):
                return scan_expr(e.operand)
            if isinstance(e, IfExpr):
                return scan_expr(e.cond) or scan_expr(e.then_expr) or scan_expr(e.else_expr)
            return False

        def scan_stmts(ss: List[Stmt]) -> bool:
            for s in ss:
                if isinstance(s, VarDecl) and scan_expr(s.init):
                    return True
                if isinstance(s, (Assign, AugAssign)) and scan_expr(s.value):
                    return True
                if isinstance(s, Return) and s.value and scan_expr(s.value):
                    return True
                if isinstance(s, Print) and scan_expr(s.expr):
                    return True
                if isinstance(s, ExprStmt) and scan_expr(s.expr):
                    return True
                if isinstance(s, If):
                    if scan_expr(s.cond) or scan_stmts(s.then_body) or scan_stmts(s.else_body):
                        return True
                    for ec, eb in s.elifs:
                        if scan_expr(ec) or scan_stmts(eb):
                            return True
                if isinstance(s, While) and (scan_expr(s.cond) or scan_stmts(s.body)):
                    return True
                if isinstance(s, ForRange) and scan_stmts(s.body):
                    return True
            return False

        for fn in self.mod.functions:
            if scan_stmts(fn.body):
                self.mod.needs_stdlib = True
                return


def lower_module(module: Module, options: ConvertOptions) -> Module:
    """Entry point for running all lowering passes on a JIR Module."""
    return Lowerer(module, options).run()
