"""Tier 4 (.j9 — 2D Boustrophedon Rune Maze) & Tier 5 (Ghost — Zero-Width Steganography).

Bit-for-bit compatible with `j9_encode_from_jud` and `ghost_encode_from_jud`
in Judecca-FIR `compiler-self/fir_surface_5tier.jud` (lines 2801-3485).
"""

from __future__ import annotations

from typing import List

from ..ir import ConvertOptions, Module
from .jud_emitter import emit_jud

# 16 Unicode runes matching j9_emit_rune (UTF-8 0xE2 xx yy)
_J9_RUNES = [
    "\u25c8",  # 0:  ◈  (226, 151, 136)
    "\u25c7",  # 1:  ◇  (226, 151, 135)
    "\u2756",  # 2:  ❖  (226, 157, 150)
    "\u27d0",  # 3:  ⟐  (226, 159, 144)
    "\u2295",  # 4:  ⊕  (226, 138, 149)
    "\u2296",  # 5:  ⊖  (226, 138, 150)
    "\u2297",  # 6:  ⊗  (226, 138, 151)
    "\u2298",  # 7:  ⊘  (226, 138, 152)
    "\u22bb",  # 8:  ⊻  (226, 138, 187)
    "\u22bc",  # 9:  ⊼  (226, 138, 188)
    "\u22bd",  # 10: ⊽  (226, 138, 189)
    "\u27e0",  # 11: ⟠  (226, 159, 160)
    "\u27e3",  # 12: ⟣  (226, 159, 163)
    "\u27e4",  # 13: ⟤  (226, 159, 164)
    "\u27ea",  # 14: ⟪  (226, 159, 170)
    "\u27eb",  # 15: ⟫  (226, 159, 171)
]
_J9_RUNE_TO_NIB = {ch: idx for idx, ch in enumerate(_J9_RUNES)}

_J9_DIAMOND = "\u25c6"  # ◆ (code 16: terminator)
_J9_RIGHT = "\u2192"    # → (code 17)
_J9_LEFT = "\u2190"     # ← (code 18)
_J9_DOWN = "\u2193"     # ↓ (code 19)
_J9_WALL = "\u2502"     # │ (code 22)

_J9_HEADER = "//\u25c8JUDECCA-9\u25c8 [2D-BOUSTROPHEDON-RUNE-MAZE]\n"

_GHOST_ZW = [
    "\u200b",  # 0: ZERO WIDTH SPACE
    "\u200c",  # 1: ZERO WIDTH NON-JOINER
    "\u200d",  # 2: ZERO WIDTH JOINER
    "\ufeff",  # 3: ZERO WIDTH NO-BREAK SPACE
]
_GHOST_ZW_TO_CRUMB = {ch: idx for idx, ch in enumerate(_GHOST_ZW)}
_GHOST_COVER_LINES = [
    "// Config: ok",
    "// Runtime: ok",
    "// Ver: 1.0",
    "// Status: ok",
]

_MASK64 = 0xFFFFFFFFFFFFFFFF


def _j9_mask(pos: int) -> int:
    """Exact SplitMix64 position mask from fir_surface_5tier.jud:2801."""
    c1 = 0x9E3779B97F4A7C15
    c2 = 0x6A09E667F3BCC908
    c3 = 0xBF58476D1CE4E5B9
    c4 = 0x94D049BB133111EB
    x = (((pos & 0xFFFF) * c1) & _MASK64) ^ c2
    x ^= (x >> 30)
    x = (x * c3) & _MASK64
    x ^= (x >> 27)
    x = (x * c4) & _MASK64
    x ^= (x >> 31)
    return x & 0xFF


def _cell_char(code: int) -> str:
    if code < 16:
        return _J9_RUNES[code]
    if code == 16:
        return _J9_DIAMOND
    if code == 17:
        return _J9_RIGHT
    if code == 18:
        return _J9_LEFT
    if code == 19:
        return _J9_DOWN
    return _J9_WALL


def encode_j9_from_jud(jud_text: str) -> str:
    """Encode canonical .jud source into Judecca Tier 4 (.j9) 2D Boustrophedon Rune Maze."""
    raw = jud_text.encode("utf-8")
    cols = 36
    nibbles: List[int] = []
    for idx, b in enumerate(raw):
        m = b ^ _j9_mask(idx)
        nibbles.append((m >> 4) & 0xF)
        nibbles.append(m & 0xF)

    rcnt = len(nibbles)
    out: List[str] = [_J9_HEADER]
    out.append("\u250c" + ("\u2500" * 38) + "\u2510\n")

    cursor = 0
    row_idx = 0
    while cursor < rcnt:
        remain = rcnt - cursor
        take = remain if remain < cols else cols
        is_last = (cursor + take) >= rcnt
        ltr = (row_idx % 2) == 0

        row = [22] * 38
        if ltr:
            row[0] = 17  # →
            for c in range(take):
                row[1 + c] = nibbles[cursor + c]
            if is_last:
                if take < cols:
                    row[1 + take] = 16  # ◆
                    for dc in range(take + 1, cols):
                        row[1 + dc] = _j9_mask(cursor + dc + 777) % 16
                    row[37] = 22  # │
                else:
                    row[37] = 16  # ◆
            else:
                row[37] = 19  # ↓
        else:
            row[37] = 18  # ←
            for c in range(take):
                row[cols - c] = nibbles[cursor + c]
            if is_last:
                if take < cols:
                    row[cols - take] = 16  # ◆
                    for dc in range(take + 1, cols):
                        row[cols - dc] = _j9_mask(cursor + dc + 999) % 16
                    row[0] = 22  # │
                else:
                    row[0] = 16  # ◆
            else:
                row[0] = 19  # ↓

        out.append("\u2502" + "".join(_cell_char(code) for code in row) + "\u2502\n")
        cursor += take
        row_idx += 1

    out.append("\u2514" + ("\u2500" * 38) + "\u2518\n")
    return "".join(out)


def decode_j9(j9_text: str) -> str:
    """Decode Tier 4 (.j9) 2D Boustrophedon Rune Maze back to canonical .jud."""
    lines = j9_text.splitlines()
    grid: List[str] = []
    for ln in lines:
        if ln.startswith("\u2502") and ln.endswith("\u2502") and len(ln) >= 3:
            grid.append(ln[1:-1])

    if not grid:
        raise ValueError("Invalid .j9 rune maze: no grid rows found")

    nibbles: List[int] = []
    r, c = 0, 0
    dr, dc = 0, 1
    visited = 0
    max_steps = len(grid) * max(len(row) for row in grid) * 2 + 16
    while 0 <= r < len(grid) and 0 <= c < len(grid[r]) and visited < max_steps:
        visited += 1
        ch = grid[r][c]
        if ch == _J9_DIAMOND:
            break
        if ch == _J9_RIGHT:
            dr, dc = 0, 1
        elif ch == _J9_LEFT:
            dr, dc = 0, -1
        elif ch == _J9_DOWN:
            dr, dc = 1, 0
        elif ch in _J9_RUNE_TO_NIB:
            nibbles.append(_J9_RUNE_TO_NIB[ch])
        r += dr
        c += dc

    if len(nibbles) % 2 != 0:
        raise ValueError("Corrupted .j9 stream: odd nibble count")

    out = bytearray()
    for i in range(0, len(nibbles), 2):
        idx = i // 2
        masked = (nibbles[i] << 4) | nibbles[i + 1]
        out.append(masked ^ _j9_mask(idx))
    return out.decode("utf-8")


def encode_ghost_from_jud(jud_text: str) -> str:
    """Encode canonical .jud -> Tier 5 (Ghost) zero-width steganography.

    Uses double-layered `.jud -> .j9 -> Ghost` when the output fits within
    `judeccaFIR`'s u16 65534-byte surface normalizer buffer, and automatically
    switches to direct `.jud -> Ghost` (supported natively by `ghost_decode_to_jud`)
    for larger programs so they still compile and execute cleanly.
    """
    maze = encode_j9_from_jud(jud_text).encode("utf-8")
    payload = maze if (len(maze) * 12 + 128) < 65535 else jud_text.encode("utf-8")
    slen = len(payload)
    chunk = slen // 4
    out: List[str] = []
    i = 0
    for line in range(4):
        out.append(_GHOST_COVER_LINES[line])
        end = slen if line == 3 else min((line + 1) * chunk, slen)
        while i < end:
            b = payload[i]
            out.append(_GHOST_ZW[(b >> 6) & 3])
            out.append(_GHOST_ZW[(b >> 4) & 3])
            out.append(_GHOST_ZW[(b >> 2) & 3])
            out.append(_GHOST_ZW[b & 3])
            i += 1
        out.append("\n")
    return "".join(out)


def decode_ghost(ghost_text: str) -> str:
    """Decode Tier 5 (Ghost) zero-width steganography back to canonical .jud."""
    raw = bytearray()
    phase = 0
    acc = 0
    for ch in ghost_text:
        crumb = _GHOST_ZW_TO_CRUMB.get(ch)
        if crumb is not None:
            acc = (acc << 2) | crumb
            phase += 1
            if phase == 4:
                raw.append(acc)
                phase = 0
                acc = 0
    decoded = raw.decode("utf-8")
    if decoded.startswith("//\u25c8JUDECCA-9\u25c8"):
        return decode_j9(decoded)
    return decoded


def emit_j9(module: Module, options: ConvertOptions) -> str:
    """Emit Tier 4 (.j9) 2D Boustrophedon Rune Maze from JIR."""
    return encode_j9_from_jud(emit_jud(module, options))


def emit_ghost(module: Module, options: ConvertOptions) -> str:
    """Emit Tier 5 (Ghost) Zero-Width Steganography from JIR."""
    return encode_ghost_from_jud(emit_jud(module, options))
