"""C & C++ -> JIR recursive-descent frontend."""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

from ..ir import (
    ArrayDecl,
    ArrayLit,
    Assign,
    AugAssign,
    BinOp,
    BoolLit,
    Break,
    Call,
    ConstDecl,
    Continue,
    ConvertOptions,
    DoWhile,
    EnumDef,
    Expr,
    ExprStmt,
    FieldAccess,
    FieldAssign,
    FloatLit,
    FuncDecl,
    If,
    IfExpr,
    Index,
    IndexAssign,
    IntLit,
    Module,
    Param,
    Print,
    Return,
    Stmt,
    StrLit,
    StructDef,
    StructLit,
    Switch,
    UnaryOp,
    Var,
    VarDecl,
    While,
)
from .lexer_base import TokenStream, parse_int_literal, tokenize

_C_TYPE_WORDS = frozenset({
    "void", "bool", "char", "short", "int", "long", "float", "double",
    "signed", "unsigned", "const", "volatile", "static", "inline", "extern",
    "constexpr", "register", "auto", "mutable", "virtual", "explicit",
    "size_t", "ssize_t", "ptrdiff_t", "intptr_t", "uintptr_t",
    "int8_t", "int16_t", "int32_t", "int64_t",
    "uint8_t", "uint16_t", "uint32_t", "uint64_t",
    "i8", "i16", "i32", "i64", "u8", "u16", "u32", "u64",
    "string", "vector", "struct", "enum", "class",
})

_ACCESS_SPEC = frozenset({"public", "private", "protected"})


def _preprocess_c(source: str) -> Tuple[str, List[Tuple[str, str]]]:
    """Strip preprocessor directives while capturing `#define NAME <value>` constants."""
    defines: List[Tuple[str, str]] = []
    out_lines: List[str] = []
    for raw in source.splitlines():
        s = raw.strip()
        if s.startswith("#"):
            m = re.match(r"^#\s*define\s+([A-Za-z_][A-Za-z0-9_]*)\s+(.+)$", s)
            if m:
                val_txt = m.group(2).split("//")[0].split("/*")[0].strip()
                if val_txt and not m.group(1).endswith("("):
                    defines.append((m.group(1), val_txt))
            out_lines.append("")
        else:
            out_lines.append(raw)
    return "\n".join(out_lines), defines


class CCppParser:
    def __init__(self, source: str, options: ConvertOptions, is_cpp: bool = False):
        self.is_cpp = is_cpp
        self.opts = options
        self.mod = Module(source_lang="cpp" if is_cpp else "c", word_width=options.word_width)
        clean, defines = _preprocess_c(source)
        self.defines = defines
        self.ts = TokenStream(tokenize(clean))
        self.struct_names: set[str] = set()
        self.class_fields: Dict[str, List[str]] = {}
        self.class_methods: Dict[str, set[str]] = {}
        self.var_types: Dict[str, str] = {}
        self.current_class: Optional[str] = None

    def parse(self) -> Module:
        # Convert `#define NAME expr` into constants
        for name, val_txt in self.defines:
            sub = CCppParser(val_txt, self.opts, self.is_cpp)
            if not sub.ts.eof():
                self.mod.consts.append(ConstDecl(name, sub._expr()))

        while not self.ts.eof():
            self._parse_top_item()
        return self.mod

    def _parse_top_item(self) -> None:
        if self.ts.match(";"):
            return

        # template<...>
        if self.ts.match("template"):
            self.ts.skip_generic_args()
            return

        # using namespace ...; or using X = Y;
        if self.ts.match("using"):
            while not self.ts.eof() and not self.ts.match(";"):
                self.ts.bump()
            return

        # namespace Foo { ... }
        if self.ts.match("namespace"):
            if self.ts.cur().kind == "IDENT":
                self.ts.bump()
            if self.ts.match("{"):
                while not self.ts.eof() and not self.ts.at("}"):
                    self._parse_top_item()
                self.ts.match("}")
            return

        # typedef ...
        if self.ts.match("typedef"):
            if self.ts.at("struct") or self.ts.at("enum"):
                self._parse_top_item()
                return
            while not self.ts.eof() and not self.ts.match(";"):
                self.ts.bump()
            return

        # enum [class] Name { ... };
        if self.ts.at("enum"):
            self._parse_enum()
            return

        # struct / class Name { ... };
        if self.ts.at("struct") or self.ts.at("class"):
            saved = self.ts.pos
            kw = self.ts.bump().text
            name = self.ts.bump().text if self.ts.cur().kind == "IDENT" else ""
            if self.ts.at(":") or self.ts.at("{"):
                self._parse_struct_or_class(name, is_class=(kw == "class"))
                return
            self.ts.pos = saved

        # Function or global variable/constant declaration
        self._parse_decl_or_func()

    def _parse_enum(self) -> None:
        self.ts.bump()  # enum
        self.ts.match("class")
        ename = self.ts.bump().text if self.ts.cur().kind == "IDENT" else "Enum"
        if self.ts.match(":"):
            self._read_type()
        variants: List[Tuple[str, int]] = []
        if self.ts.match("{"):
            next_val = 0
            while not self.ts.eof() and not self.ts.at("}"):
                if self.ts.cur().kind == "IDENT":
                    vname = self.ts.bump().text
                    if self.ts.match("="):
                        ex = self._expr()
                        if isinstance(ex, IntLit):
                            next_val = ex.value
                        elif isinstance(ex, UnaryOp) and ex.op == "-" and isinstance(ex.operand, IntLit):
                            next_val = -ex.operand.value
                    variants.append((vname, next_val))
                    next_val += 1
                    self.ts.match(",")
                else:
                    self.ts.bump()
            self.ts.match("}")
        # Optional typedef alias before ';'
        if self.ts.cur().kind == "IDENT":
            ename = self.ts.bump().text
        self.ts.match(";")
        self.mod.enums.append(EnumDef(ename, variants))

    def _parse_struct_or_class(self, name: str, is_class: bool) -> None:
        # Skip inheritance `: public Base`
        if self.ts.match(":"):
            while not self.ts.eof() and not self.ts.at("{"):
                self.ts.bump()

        fields: List[Tuple[str, str]] = []
        methods: List[FuncDecl] = []
        if name:
            self.struct_names.add(name)
            self.class_fields.setdefault(name, [])
            self.class_methods.setdefault(name, set())

        prev_cls = self.current_class
        self.current_class = name

        if self.ts.match("{"):
            while not self.ts.eof() and not self.ts.at("}"):
                if self.ts.match(";"):
                    continue
                if self.ts.at_any(_ACCESS_SPEC) and self.ts.peek().text == ":":
                    self.ts.bump()
                    self.ts.bump()
                    continue
                # Constructor: ClassName(...) { ... }
                if name and self.ts.cur().text == name and self.ts.peek().text == "(":
                    self.ts.bump()
                    self.ts.skip_balanced("(", ")")
                    if self.ts.match(":"):
                        while not self.ts.eof() and not self.ts.at("{") and not self.ts.at(";"):
                            self.ts.bump()
                    if self.ts.at("{"):
                        self.ts.skip_balanced("{", "}")
                    else:
                        self.ts.match(";")
                    continue
                # Destructor ~ClassName()
                if self.ts.match("~"):
                    self.ts.bump()
                    self.ts.skip_balanced("(", ")")
                    if self.ts.at("{"):
                        self.ts.skip_balanced("{", "}")
                    self.ts.match(";")
                    continue

                ty, _ = self._read_type()
                if self.ts.cur().kind != "IDENT":
                    self.ts.bump()
                    continue
                mname = self.ts.bump().text
                if self.ts.at("("):
                    fn = self._finish_func(f"{name}_{mname}" if name else mname, ty, class_self=name)
                    if fn:
                        methods.append(fn)
                        if name:
                            self.class_methods[name].add(mname)
                else:
                    fields.append((mname, ty))
                    if name and mname not in self.class_fields[name]:
                        self.class_fields[name].append(mname)
                    if self.ts.match("="):
                        self._expr()
                    while self.ts.match(","):
                        if self.ts.cur().kind == "IDENT":
                            extra_f = self.ts.bump().text
                            fields.append((extra_f, ty))
                            if name and extra_f not in self.class_fields[name]:
                                self.class_fields[name].append(extra_f)
                            if self.ts.match("="):
                                self._expr()
                    self.ts.match(";")
            self.ts.match("}")

        if self.ts.cur().kind == "IDENT":
            alias = self.ts.bump().text
            if not name:
                name = alias
                self.struct_names.add(name)
        self.ts.match(";")
        self.current_class = prev_cls

        if name and fields:
            self.mod.structs.append(StructDef(name, fields))
        self.mod.functions.extend(methods)

    def _read_type(self) -> Tuple[str, bool]:
        """Consume a C/C++ type specifier; return (type_name, is_const)."""
        is_const = False
        base = "word"
        saw_any = False
        while not self.ts.eof():
            t = self.ts.cur()
            if t.kind == "IDENT":
                if t.text in ("const", "constexpr"):
                    is_const = True
                    saw_any = True
                    self.ts.bump()
                    continue
                if t.text == "std" and self.ts.peek().text == "::":
                    self.ts.bump()
                    self.ts.bump()
                    continue
                if t.text in _C_TYPE_WORDS or t.text in self.struct_names:
                    # Don't consume function/var name if we already have a type and next is ( or ; or =
                    if saw_any and t.text not in ("int", "long", "short", "char", "double", "signed", "unsigned", "const"):
                        break
                    base = t.text
                    saw_any = True
                    self.ts.bump()
                    if self.ts.at("<"):
                        self.ts.skip_generic_args()
                    continue
                # Unknown typedef name followed by another ident (e.g. MyType foo)
                if not saw_any and self.ts.peek().kind == "IDENT":
                    base = t.text
                    saw_any = True
                    self.ts.bump()
                    if self.ts.at("<"):
                        self.ts.skip_generic_args()
                    continue
            if saw_any and t.text in ("*", "&", "&&"):
                self.ts.bump()
                continue
            break
        return base, is_const

    def _parse_decl_or_func(self) -> None:
        ty, is_const = self._read_type()
        if self.ts.cur().kind != "IDENT":
            self.ts.bump()
            return
        name = self.ts.bump().text
        # Out-of-line C++ method: Class::method(...)
        class_self: Optional[str] = None
        if self.ts.match("::") and self.ts.cur().kind == "IDENT":
            class_self = name
            mname = self.ts.bump().text
            self.class_methods.setdefault(name, set()).add(mname)
            name = f"{name}_{mname}"

        if self.ts.at("("):
            fn = self._finish_func(name, ty, class_self=class_self)
            if fn:
                self.mod.functions.append(fn)
            return

        # Global variable or constant
        if self.ts.match("="):
            val = self._expr()
            if is_const:
                self.mod.consts.append(ConstDecl(name, val))
            else:
                self.mod.top_stmts.append(VarDecl(name, val, mutable=True))
        while not self.ts.eof() and not self.ts.match(";"):
            self.ts.bump()

    def _finish_func(self, name: str, ret_ty: str, class_self: Optional[str] = None) -> Optional[FuncDecl]:
        prev_vt = self.var_types
        self.var_types = {}
        params: List[Param] = []
        if class_self:
            params.append(Param("self", class_self))
            self.var_types["self"] = class_self

        self.ts.expect("(")
        if not (self.ts.at("void") and self.ts.peek().text == ")"):
            while not self.ts.eof() and not self.ts.at(")"):
                pty, _ = self._read_type()
                if self.ts.cur().kind == "IDENT":
                    pname = self.ts.bump().text
                    # Skip C array brackets `int arr[]`
                    while self.ts.match("["):
                        while not self.ts.eof() and not self.ts.match("]"):
                            self.ts.bump()
                    if self.ts.match("="):
                        self._expr()  # skip default arg
                    self.var_types[pname] = pty
                    params.append(Param(pname, pty if pty in self.struct_names else "word"))
                if not self.ts.match(","):
                    break
        else:
            self.ts.bump()  # void
        self.ts.expect(")")

        # Skip trailing qualifiers (`const`, `override`, `noexcept`, `-> ret`)
        while self.ts.at_any(("const", "override", "final", "noexcept")):
            self.ts.bump()
        if self.ts.match("->"):
            self._read_type()

        # Forward declaration (prototype) without body
        if self.ts.match(";"):
            self.var_types = prev_vt
            return None

        body = self._parse_block()
        self.var_types = prev_vt
        return FuncDecl(name=name, params=params, return_type="word", body=body, is_void=(ret_ty == "void"))

    def _parse_block(self) -> List[Stmt]:
        stmts: List[Stmt] = []
        if not self.ts.match("{"):
            return self._parse_stmt()
        while not self.ts.eof() and not self.ts.at("}"):
            stmts.extend(self._parse_stmt())
        self.ts.match("}")
        return stmts

    def _is_var_decl_start(self) -> bool:
        t = self.ts.cur()
        if t.kind != "IDENT":
            return False
        if t.text in _C_TYPE_WORDS or t.text in self.struct_names:
            # Guard `std::cout` / `std::min` (NOT a var decl!)
            if t.text == "std":
                p = self.ts.peek(2)
                return p.text in ("string", "vector", "array", "size_t", "int64_t", "uint64_t")
            return True
        return False

    def _parse_stmt(self) -> List[Stmt]:
        if self.ts.match(";"):
            return []
        if self.ts.at("{"):
            return self._parse_block()

        if self.ts.match("return"):
            if self.ts.match(";"):
                return [Return(IntLit(0))]
            ex = self._expr()
            self.ts.match(";")
            return [Return(ex)]

        if self.ts.match("break"):
            self.ts.match(";")
            return [Break()]

        if self.ts.match("continue"):
            self.ts.match(";")
            return [Continue()]

        if self.ts.match("if"):
            return [self._parse_if()]

        if self.ts.match("while"):
            self.ts.expect("(")
            cond = self._expr()
            self.ts.expect(")")
            body = self._parse_block()
            return [While(cond=cond, body=body)]

        if self.ts.match("do"):
            body = self._parse_block()
            self.ts.expect("while")
            self.ts.expect("(")
            cond = self._expr()
            self.ts.expect(")")
            self.ts.match(";")
            return [DoWhile(body=body, cond=cond)]

        if self.ts.match("for"):
            return self._parse_for()

        if self.ts.match("switch"):
            return [self._parse_switch()]

        # std::cout << ...
        if self._is_cout_start():
            return self._parse_cout()

        # Local variable / array declaration
        if self._is_var_decl_start():
            return self._parse_local_decl()

        # Expression or assignment statement
        stmts = self._parse_expr_or_assign_stmt()
        self.ts.match(";")
        return stmts

    def _is_cout_start(self) -> bool:
        if self.ts.at("cout") and self.ts.peek().text == "<<":
            return True
        if self.ts.at("std") and self.ts.peek().text == "::" and self.ts.peek(2).text == "cout":
            return True
        return False

    def _parse_cout(self) -> List[Stmt]:
        if self.ts.match("std"):
            self.ts.match("::")
        self.ts.expect("cout")
        prints: List[Stmt] = []
        while self.ts.match("<<"):
            if self.ts.at("std") and self.ts.peek().text == "::" and self.ts.peek(2).text == "endl":
                self.ts.bump()
                self.ts.bump()
                self.ts.bump()
                continue
            if self.ts.match("endl"):
                continue
            ex = self._expr_no_shift()
            if isinstance(ex, StrLit) and ex.value in ("\n", " ", ""):
                continue
            prints.append(Print(ex))
        self.ts.match(";")
        return prints

    def _parse_if(self) -> If:
        self.ts.expect("(")
        cond = self._expr()
        self.ts.expect(")")
        then_b = self._parse_block()
        elifs: List[Tuple[Expr, List[Stmt]]] = []
        else_b: List[Stmt] = []
        while self.ts.match("else"):
            if self.ts.match("if"):
                self.ts.expect("(")
                ec = self._expr()
                self.ts.expect(")")
                eb = self._parse_block()
                elifs.append((ec, eb))
            else:
                else_b = self._parse_block()
                break
        return If(cond=cond, then_body=then_b, elifs=elifs, else_body=else_b)

    def _parse_for(self) -> List[Stmt]:
        self.ts.expect("(")
        init_stmts: List[Stmt] = []
        if not self.ts.at(";"):
            if self._is_var_decl_start():
                init_stmts = self._parse_local_decl(expect_semi=False)
            else:
                init_stmts = self._parse_expr_or_assign_stmt()
        self.ts.match(";")

        cond: Expr = BoolLit(True)
        if not self.ts.at(";"):
            cond = self._expr()
        self.ts.match(";")

        step_stmts: List[Stmt] = []
        if not self.ts.at(")"):
            step_stmts = self._parse_expr_or_assign_stmt()
            while self.ts.match(","):
                step_stmts.extend(self._parse_expr_or_assign_stmt())
        self.ts.expect(")")

        body = self._parse_block()
        return init_stmts + [While(cond=cond, body=body, step=step_stmts)]

    def _parse_switch(self) -> Switch:
        self.ts.expect("(")
        expr = self._expr()
        self.ts.expect(")")
        cases: List[Tuple[List[Expr], List[Stmt]]] = []
        default_b: List[Stmt] = []
        self.ts.expect("{")
        while not self.ts.eof() and not self.ts.at("}"):
            if self.ts.match("case"):
                vals = [self._expr()]
                self.ts.expect(":")
                while self.ts.match("case"):
                    vals.append(self._expr())
                    self.ts.expect(":")
                body: List[Stmt] = []
                while not self.ts.eof() and not self.ts.at_any(("case", "default", "}")):
                    body.extend(self._parse_stmt())
                cases.append((vals, body))
            elif self.ts.match("default"):
                self.ts.expect(":")
                while not self.ts.eof() and not self.ts.at_any(("case", "default", "}")):
                    default_b.extend(self._parse_stmt())
            else:
                self.ts.bump()
        self.ts.match("}")
        return Switch(expr=expr, cases=cases, default_body=default_b)

    def _parse_local_decl(self, expect_semi: bool = True) -> List[Stmt]:
        ty, is_const = self._read_type()
        out: List[Stmt] = []
        while not self.ts.eof():
            while self.ts.at_any(("*", "&")):
                self.ts.bump()
            if self.ts.cur().kind != "IDENT":
                break
            name = self.ts.bump().text
            self.var_types[name] = ty

            # Array declaration: int arr[4] = {1, 2, 3, 4};
            if self.ts.match("["):
                arr_size = 0
                if not self.ts.at("]"):
                    sz_ex = self._expr()
                    if isinstance(sz_ex, IntLit):
                        arr_size = sz_ex.value
                self.ts.expect("]")
                elems: List[Expr] = []
                if self.ts.match("=") and self.ts.match("{"):
                    while not self.ts.eof() and not self.ts.at("}"):
                        elems.append(self._expr())
                        if not self.ts.match(","):
                            break
                    self.ts.match("}")
                out.append(ArrayDecl(name, elems, max(arr_size, len(elems))))
            elif self.ts.match("="):
                if self.ts.at("{"):
                    # Struct brace init `Point p = {3, 4};` or vector init
                    self.ts.bump()
                    vals: List[Expr] = []
                    while not self.ts.eof() and not self.ts.at("}"):
                        if self.ts.match(".") and self.ts.cur().kind == "IDENT":
                            self.ts.bump()
                            self.ts.match("=")
                        vals.append(self._expr())
                        if not self.ts.match(","):
                            break
                    self.ts.match("}")
                    if ty in self.struct_names:
                        sdef = next((s for s in self.mod.structs if s.name == ty), None)
                        fnames = [f for f, _ in sdef.fields] if sdef else [f"f{i}" for i in range(len(vals))]
                        pairs = [(fnames[i], vals[i]) for i in range(min(len(fnames), len(vals)))]
                        out.append(VarDecl(name, StructLit(ty, pairs), mutable=True))
                    else:
                        out.append(ArrayDecl(name, vals, len(vals)))
                else:
                    init = self._expr()
                    out.append(VarDecl(name, init, mutable=not is_const))
            elif self.ts.match("("):
                # C++ constructor call: Point p(3, 4);
                vals = []
                while not self.ts.eof() and not self.ts.at(")"):
                    vals.append(self._expr())
                    if not self.ts.match(","):
                        break
                self.ts.expect(")")
                if ty in self.struct_names:
                    sdef = next((s for s in self.mod.structs if s.name == ty), None)
                    fnames = [f for f, _ in sdef.fields] if sdef else [f"f{i}" for i in range(len(vals))]
                    pairs = [(fnames[i], vals[i]) for i in range(min(len(fnames), len(vals)))]
                    out.append(VarDecl(name, StructLit(ty, pairs), mutable=True))
                else:
                    out.append(VarDecl(name, vals[0] if vals else IntLit(0), mutable=True))
            else:
                if ty in self.struct_names:
                    out.append(VarDecl(name, StructLit(ty, []), mutable=True))
                else:
                    out.append(VarDecl(name, IntLit(0), mutable=True))

            if not self.ts.match(","):
                break
        if expect_semi:
            self.ts.match(";")
        return out

    def _parse_expr_or_assign_stmt(self) -> List[Stmt]:
        # Prefix ++i / --i
        if self.ts.at_any(("++", "--")):
            op = "+" if self.ts.bump().text == "++" else "-"
            if self.ts.cur().kind == "IDENT":
                name = self.ts.bump().text
                return [AugAssign(name, op, IntLit(1))]

        lhs = self._expr()

        # Postfix ++ / --
        if self.ts.at_any(("++", "--")):
            op = "+" if self.ts.bump().text == "++" else "-"
            if isinstance(lhs, Var):
                return [AugAssign(lhs.name, op, IntLit(1))]

        # Assignment / compound assignment
        if self.ts.at("="):
            self.ts.bump()
            rhs = self._expr()
            if isinstance(lhs, Var):
                return [Assign(lhs.name, rhs)]
            if isinstance(lhs, Index) and isinstance(lhs.target, Var):
                return [IndexAssign(lhs.target.name, lhs.index, rhs)]
            if isinstance(lhs, FieldAccess) and isinstance(lhs.target, Var):
                return [FieldAssign(lhs.target.name, lhs.field_name, rhs)]
            return [ExprStmt(rhs)]

        aug_ops = {
            "+=": "+", "-=": "-", "*=": "*", "/=": "/", "%=": "%",
            "&=": "&", "|=": "|", "^=": "^", "<<=": "<<", ">>=": ">>",
        }
        if self.ts.cur().text in aug_ops:
            op = aug_ops[self.ts.bump().text]
            rhs = self._expr()
            if isinstance(lhs, Var):
                return [AugAssign(lhs.name, op, rhs)]
            if isinstance(lhs, Index) and isinstance(lhs.target, Var):
                return [IndexAssign(lhs.target.name, lhs.index, BinOp(op, lhs, rhs))]
            if isinstance(lhs, FieldAccess) and isinstance(lhs.target, Var):
                return [FieldAssign(lhs.target.name, lhs.field_name, BinOp(op, lhs, rhs))]
            return []

        # Convert printf("%d", x) / puts(x) into Print
        if isinstance(lhs, Call) and lhs.callee in ("printf", "puts", "putchar"):
            if lhs.callee == "printf":
                if len(lhs.args) >= 2:
                    return [Print(a) for a in lhs.args[1:]]
                if lhs.args:
                    return [Print(lhs.args[0])]
                return []
            return [Print(lhs.args[0])] if lhs.args else []

        return [ExprStmt(lhs)]

    # --- Expressions (C/C++ precedence) ---

    def _expr(self) -> Expr:
        return self._ternary()

    def _ternary(self) -> Expr:
        c = self._logor()
        if self.ts.match("?"):
            t = self._expr()
            self.ts.expect(":")
            e = self._ternary()
            return IfExpr(c, t, e)
        return c

    def _logor(self) -> Expr:
        left = self._logand()
        while self.ts.match("||"):
            left = BinOp("||", left, self._logand())
        return left

    def _logand(self) -> Expr:
        left = self._bitor()
        while self.ts.match("&&"):
            left = BinOp("&&", left, self._bitor())
        return left

    def _bitor(self) -> Expr:
        left = self._bitxor()
        while self.ts.match("|"):
            left = BinOp("|", left, self._bitxor())
        return left

    def _bitxor(self) -> Expr:
        left = self._bitand()
        while self.ts.match("^"):
            left = BinOp("^", left, self._bitand())
        return left

    def _bitand(self) -> Expr:
        left = self._equality()
        while self.ts.match("&"):
            left = BinOp("&", left, self._equality())
        return left

    def _equality(self) -> Expr:
        left = self._relational()
        while self.ts.at_any(("==", "!=")):
            op = self.ts.bump().text
            left = BinOp(op, left, self._relational())
        return left

    def _relational(self) -> Expr:
        left = self._shift()
        while self.ts.at_any(("<", "<=", ">", ">=")):
            op = self.ts.bump().text
            left = BinOp(op, left, self._shift())
        return left

    def _shift(self) -> Expr:
        left = self._additive()
        while self.ts.at_any(("<<", ">>")):
            op = self.ts.bump().text
            left = BinOp(op, left, self._additive())
        return left

    def _expr_no_shift(self) -> Expr:
        return self._additive()

    def _additive(self) -> Expr:
        left = self._multiplicative()
        while self.ts.at_any(("+", "-")):
            op = self.ts.bump().text
            left = BinOp(op, left, self._multiplicative())
        return left

    def _multiplicative(self) -> Expr:
        left = self._unary()
        while self.ts.at_any(("*", "/", "%")):
            op = self.ts.bump().text
            left = BinOp(op, left, self._unary())
        return left

    def _unary(self) -> Expr:
        if self.ts.match("!"):
            return UnaryOp("!", self._unary())
        if self.ts.match("-"):
            return UnaryOp("-", self._unary())
        if self.ts.match("+"):
            return UnaryOp("+", self._unary())
        if self.ts.match("~"):
            return UnaryOp("~", self._unary())
        if self.ts.match("*"):  # pointer deref -> pass-through
            return self._unary()
        if self.ts.match("&"):  # address-of -> pass-through
            return self._unary()
        if self.ts.match("sizeof"):
            self.ts.skip_balanced("(", ")")
            return IntLit(8)
        # C++ static_cast<T>(expr)
        if self.ts.at_any(("static_cast", "reinterpret_cast", "const_cast", "dynamic_cast")):
            self.ts.bump()
            self.ts.skip_generic_args()
            self.ts.expect("(")
            ex = self._expr()
            self.ts.expect(")")
            return ex
        # C-style cast `(int)x`
        if self.ts.at("(") and self.ts.peek().text in _C_TYPE_WORDS:
            saved = self.ts.pos
            self.ts.bump()
            self._read_type()
            if self.ts.match(")"):
                return self._unary()
            self.ts.pos = saved
        return self._postfix()

    def _postfix(self) -> Expr:
        expr = self._primary()
        while not self.ts.eof():
            if self.ts.match("["):
                idx = self._expr()
                self.ts.expect("]")
                expr = Index(expr, idx)
            elif self.ts.match(".") or self.ts.match("->"):
                if self.ts.cur().kind == "IDENT":
                    fld = self.ts.bump().text
                    if self.ts.match("("):
                        args = self._call_args()
                        if isinstance(expr, Var):
                            ty = self.var_types.get(expr.name)
                            if ty and fld in self.class_methods.get(ty, set()):
                                expr = Call(f"{ty}_{fld}", [expr] + args)
                                continue
                            if fld in ("size", "length") and not args:
                                expr = Call("_builtin_len", [expr])
                                continue
                        expr = Call(fld, args)
                    else:
                        expr = FieldAccess(expr, fld)
            elif self.ts.match("("):
                args = self._call_args()
                if isinstance(expr, Var):
                    expr = self._make_call(expr.name, args)
            else:
                break
        return expr

    def _call_args(self) -> List[Expr]:
        args: List[Expr] = []
        while not self.ts.eof() and not self.ts.at(")"):
            args.append(self._expr())
            if not self.ts.match(","):
                break
        self.ts.expect(")")
        return args

    def _make_call(self, name: str, args: List[Expr]) -> Expr:
        builtin_map = {
            "abs": "_builtin_abs",
            "llabs": "_builtin_abs",
            "fabs": "_builtin_abs",
            "min": "_builtin_min",
            "max": "_builtin_max",
            "pow": "_builtin_pow",
            "sqrt": "_builtin_sqrt",
        }
        if name in self.struct_names:
            sdef = next((s for s in self.mod.structs if s.name == name), None)
            fnames = [f for f, _ in sdef.fields] if sdef else [f"f{i}" for i in range(len(args))]
            return StructLit(name, [(fnames[i], args[i]) for i in range(min(len(fnames), len(args)))])
        return Call(builtin_map.get(name, name), args)

    def _primary(self) -> Expr:
        t = self.ts.cur()
        if t.kind == "INT":
            self.ts.bump()
            v, is_hex = parse_int_literal(t.text)
            return IntLit(v, hex_hint=is_hex)
        if t.kind == "FLOAT":
            self.ts.bump()
            return FloatLit(float(t.text.replace("_", "")))
        if t.kind == "STR":
            self.ts.bump()
            return StrLit(t.text)
        if t.kind == "CHAR":
            self.ts.bump()
            return IntLit(ord(t.text) if t.text else 0)
        if t.text == "true":
            self.ts.bump()
            return BoolLit(True)
        if t.text == "false":
            self.ts.bump()
            return BoolLit(False)
        if t.text in ("NULL", "nullptr"):
            self.ts.bump()
            return IntLit(0)
        if t.text == "this":
            self.ts.bump()
            return Var("self")
        if t.text == "(":
            self.ts.bump()
            ex = self._expr()
            self.ts.expect(")")
            return ex
        if t.kind == "IDENT":
            name = self.ts.bump().text
            # std::min / Enum::Variant
            while self.ts.match("::") and self.ts.cur().kind == "IDENT":
                rhs = self.ts.bump().text
                if name == "std":
                    name = rhs
                else:
                    name = f"{name}_{rhs}"
            # Inside a class method, unqualified field access refers to self.<field>
            if self.current_class and name not in self.var_types:
                if name in self.class_fields.get(self.current_class, ()):
                    return FieldAccess(Var("self"), name)
                sdef = next((s for s in self.mod.structs if s.name == self.current_class), None)
                if sdef and any(f == name for f, _ in sdef.fields):
                    return FieldAccess(Var("self"), name)
            return Var(name)

        self.ts.bump()
        return IntLit(0)


def parse_c(source: str, options: ConvertOptions) -> Module:
    """Parse C source into JIR."""
    return CCppParser(source, options, is_cpp=False).parse()


def parse_cpp(source: str, options: ConvertOptions) -> Module:
    """Parse C++ source into JIR."""
    return CCppParser(source, options, is_cpp=True).parse()
