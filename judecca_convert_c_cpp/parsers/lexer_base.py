"""Reusable tokenizer and recursive-descent token stream for C-family, Rust, Go, JS/TS, Java, and C#."""

from __future__ import annotations

from dataclasses import dataclass
from typing import FrozenSet, List, Optional, Sequence, Tuple


@dataclass(frozen=True)
class Token:
    kind: str   # "IDENT", "INT", "FLOAT", "STR", "CHAR", "OP", "PUNCT", "EOF"
    text: str
    line: int
    col: int


_THREE_CHAR_OPS = frozenset({
    "===", "!==", "..=", "<<=", ">>=", ">>>", "**=", "...", "??=",
})

_TWO_CHAR_OPS = frozenset({
    "==", "!=", "<=", ">=", "&&", "||", "<<", ">>",
    "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=",
    "++", "--", "->", "=>", "::", ":=", "..", "**", "??", "?.",
})

_SINGLE_OPS = frozenset("+-*/%&|^~!<>=?:")
_PUNCTS = frozenset("(){}[],;.")


def tokenize(
    source: str,
    *,
    nested_block_comments: bool = False,
    hash_line_comments: bool = False,
    backtick_strings: bool = False,
    single_quote_strings: bool = False,
    preserve_newlines: bool = False,
) -> List[Token]:
    """Tokenize source text into a list of Token objects terminated by EOF."""
    tokens: List[Token] = []
    n = len(source)
    i = 0
    line = 1
    col = 1

    while i < n:
        ch = source[i]

        # Whitespace
        if ch in " \t\r":
            i += 1
            col += 1
            continue
        if ch == "\n":
            if preserve_newlines:
                tokens.append(Token("NL", "\n", line, col))
            i += 1
            line += 1
            col = 1
            continue

        # Comments
        if ch == "/" and i + 1 < n and source[i + 1] == "/":
            i += 2
            while i < n and source[i] != "\n":
                i += 1
            continue

        if ch == "/" and i + 1 < n and source[i + 1] == "*":
            i += 2
            col += 2
            depth = 1
            while i < n and depth > 0:
                if nested_block_comments and source[i] == "/" and i + 1 < n and source[i + 1] == "*":
                    depth += 1
                    i += 2
                    col += 2
                elif source[i] == "*" and i + 1 < n and source[i + 1] == "/":
                    depth -= 1
                    i += 2
                    col += 2
                else:
                    if source[i] == "\n":
                        line += 1
                        col = 1
                    else:
                        col += 1
                    i += 1
            continue

        if hash_line_comments and ch == "#":
            while i < n and source[i] != "\n":
                i += 1
            continue

        # Backtick strings (Go raw strings / JS template literals)
        if backtick_strings and ch == "`":
            start_line, start_col = line, col
            i += 1
            col += 1
            buf: List[str] = []
            while i < n and source[i] != "`":
                if source[i] == "\\" and i + 1 < n:
                    buf.append(source[i + 1])
                    i += 2
                    col += 2
                else:
                    if source[i] == "\n":
                        line += 1
                        col = 1
                    else:
                        col += 1
                    buf.append(source[i])
                    i += 1
            if i < n:
                i += 1
                col += 1
            tokens.append(Token("STR", "".join(buf), start_line, start_col))
            continue

        # Double-quoted strings (and single-quoted strings for JS/TS)
        if ch == '"' or (single_quote_strings and ch == "'"):
            quote = ch
            start_line, start_col = line, col
            i += 1
            col += 1
            buf = []
            while i < n and source[i] != quote:
                if source[i] == "\\" and i + 1 < n:
                    nxt = source[i + 1]
                    esc_map = {"n": "\n", "r": "\r", "t": "\t", "\\": "\\", '"': '"', "'": "'", "0": "\0"}
                    buf.append(esc_map.get(nxt, nxt))
                    i += 2
                    col += 2
                else:
                    if source[i] == "\n":
                        line += 1
                        col = 1
                    else:
                        col += 1
                    buf.append(source[i])
                    i += 1
            if i < n:
                i += 1
                col += 1
            tokens.append(Token("STR", "".join(buf), start_line, start_col))
            continue

        # Character literals ('a', '\n')
        if ch == "'" and not single_quote_strings:
            start_line, start_col = line, col
            # Guard Rust lifetimes like 'a vs char literal 'a'
            if i + 2 < n and source[i + 1] == "\\":
                end_q = i + 3
                if end_q < n and source[end_q] == "'":
                    esc_map = {"n": "\n", "r": "\r", "t": "\t", "\\": "\\", "'": "'", "0": "\0"}
                    val = esc_map.get(source[i + 2], source[i + 2])
                    tokens.append(Token("CHAR", val, start_line, start_col))
                    i = end_q + 1
                    col += 4
                    continue
            elif i + 2 < n and source[i + 2] == "'":
                tokens.append(Token("CHAR", source[i + 1], start_line, start_col))
                i += 3
                col += 3
                continue
            # Otherwise treat as Rust lifetime / apostrophe punct
            tokens.append(Token("PUNCT", "'", start_line, start_col))
            i += 1
            col += 1
            continue

        # Numbers (hex, bin, oct, decimal, float, with _ separators and type suffixes like u64/i32/UL/f64)
        if ch.isdigit():
            start = i
            start_line, start_col = line, col
            is_float = False
            if ch == "0" and i + 1 < n and source[i + 1] in "xXbBoO":
                prefix = source[i + 1].lower()
                i += 2
                while i < n and (
                    source[i] == "_"
                    or (prefix == "x" and source[i] in "0123456789abcdefABCDEF")
                    or (prefix == "b" and source[i] in "01")
                    or (prefix == "o" and source[i] in "01234567")
                ):
                    i += 1
            else:
                while i < n and (source[i].isdigit() or source[i] == "_"):
                    i += 1
                if (
                    i + 1 < n
                    and source[i] == "."
                    and source[i + 1].isdigit()
                ):
                    is_float = True
                    i += 1
                    while i < n and (source[i].isdigit() or source[i] == "_"):
                        i += 1
                if i < n and source[i] in "eE":
                    is_float = True
                    i += 1
                    if i < n and source[i] in "+-":
                        i += 1
                    while i < n and (source[i].isdigit() or source[i] == "_"):
                        i += 1

            num_text = source[start:i]
            # Strip numeric suffixes (u8/u16/u32/u64/i32/i64/usize/isize/f32/f64/u/l/ul/ull/f/d/m/n)
            suf_start = i
            while i < n and (source[i].isalnum() or source[i] == "_"):
                i += 1
            suffix = source[suf_start:i].lower()
            if suffix in ("f", "d", "f32", "f64"):
                is_float = True
            col += i - start
            tokens.append(Token("FLOAT" if is_float else "INT", num_text, start_line, start_col))
            continue

        # Identifiers
        if ch.isalpha() or ch == "_" or ch == "$":
            start = i
            start_line, start_col = line, col
            i += 1
            while i < n and (source[i].isalnum() or source[i] in "_$"):
                i += 1
            col += i - start
            tokens.append(Token("IDENT", source[start:i], start_line, start_col))
            continue

        # Multi-char operators
        start_line, start_col = line, col
        if i + 2 < n and source[i:i + 3] in _THREE_CHAR_OPS:
            op = source[i:i + 3]
            tokens.append(Token("OP", op, start_line, start_col))
            i += 3
            col += 3
            continue
        if i + 1 < n and source[i:i + 2] in _TWO_CHAR_OPS:
            op = source[i:i + 2]
            tokens.append(Token("OP", op, start_line, start_col))
            i += 2
            col += 2
            continue

        if ch in _SINGLE_OPS:
            tokens.append(Token("OP", ch, start_line, start_col))
            i += 1
            col += 1
            continue

        if ch in _PUNCTS or ch in "#@\\":
            tokens.append(Token("PUNCT", ch, start_line, start_col))
            i += 1
            col += 1
            continue

        # Skip unrecognized characters cleanly
        i += 1
        col += 1

    tokens.append(Token("EOF", "", line, col))
    return tokens


def parse_int_literal(text: str) -> Tuple[int, bool]:
    """Parse integer literal text with optional 0x/0b/0o prefix and underscores."""
    clean = text.replace("_", "")
    if clean.startswith(("0x", "0X")):
        return int(clean, 16), True
    if clean.startswith(("0b", "0B")):
        return int(clean, 2), False
    if clean.startswith(("0o", "0O")):
        return int(clean, 8), False
    return int(clean, 10), False


class TokenStream:
    """Convenient recursive-descent cursor with lookahead and balanced skipping."""

    def __init__(self, tokens: List[Token]):
        self.tokens = tokens
        self.pos = 0

    def cur(self) -> Token:
        if self.pos < len(self.tokens):
            return self.tokens[self.pos]
        return self.tokens[-1]

    def peek(self, offset: int = 1) -> Token:
        idx = self.pos + offset
        if 0 <= idx < len(self.tokens):
            return self.tokens[idx]
        return self.tokens[-1]

    def eof(self) -> bool:
        return self.cur().kind == "EOF"

    def bump(self) -> Token:
        t = self.cur()
        if self.pos < len(self.tokens) - 1:
            self.pos += 1
        return t

    def at(self, text: str, kind: Optional[str] = None) -> bool:
        t = self.cur()
        if kind is not None and t.kind != kind:
            return False
        return t.text == text

    def at_any(self, texts: Sequence[str] | FrozenSet[str], kind: Optional[str] = None) -> bool:
        t = self.cur()
        if kind is not None and t.kind != kind:
            return False
        return t.text in texts

    def match(self, text: str, kind: Optional[str] = None) -> bool:
        if self.at(text, kind):
            self.bump()
            return True
        return False

    def expect(self, text: str) -> Token:
        t = self.cur()
        if t.text == text:
            return self.bump()
        return t

    def skip_newlines(self) -> None:
        while self.cur().kind == "NL":
            self.bump()

    def skip_balanced(self, open_ch: str, close_ch: str) -> None:
        if not self.match(open_ch):
            return
        depth = 1
        while not self.eof() and depth > 0:
            t = self.bump()
            if t.text == open_ch:
                depth += 1
            elif t.text == close_ch:
                depth -= 1

    def skip_generic_args(self) -> bool:
        """Skip `<...>` if it looks like balanced generic type arguments (not a `<` comparison)."""
        if not self.at("<"):
            return False
        saved = self.pos
        depth = 0
        while not self.eof():
            t = self.bump()
            if t.text == "<":
                depth += 1
            elif t.text == ">":
                depth -= 1
                if depth == 0:
                    return True
            elif t.text == ">>":
                depth -= 2
                if depth <= 0:
                    return True
            elif t.text in (";", "{", "}", "="):
                self.pos = saved
                return False
        self.pos = saved
        return False
