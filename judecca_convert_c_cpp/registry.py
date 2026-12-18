"""Language/target registry and top-level conversion API."""

from __future__ import annotations

import os
import re
from typing import Callable, Dict, Optional

from .emitters import emit_ghost, emit_j9, emit_jai, emit_jds, emit_jjs, emit_jud
from .ir import ConvertOptions, ConvertResult, Module
from .lower import lower_module
from .parsers import (
    parse_c,
    parse_cpp,
)

ParserFn = Callable[[str, ConvertOptions], Module]
EmitterFn = Callable[[Module, ConvertOptions], str]

PARSERS: Dict[str, ParserFn] = {
    'c': parse_c,
    'cpp': parse_cpp,
}

LANGUAGE_ALIASES: Dict[str, str] = {
    'c': 'c',
    'h': 'c',
    'cpp': 'cpp',
    'cc': 'cpp',
    'cxx': 'cpp',
    'hpp': 'cpp',
    'hh': 'cpp',
    'c++': 'cpp',
}

EXT_TO_LANG: Dict[str, str] = {
    '.c': 'c',
    '.h': 'c',
    '.cpp': 'cpp',
    '.cc': 'cpp',
    '.cxx': 'cpp',
    '.hpp': 'cpp',
}

EMITTERS: Dict[str, EmitterFn] = {
    "jds": emit_jds,
    "jai": emit_jai,
    "jud": emit_jud,
    "j9": emit_j9,
    "ghost": emit_ghost,
    "jjs": emit_jjs,
}

TARGET_EXTENSIONS: Dict[str, str] = {
    "jds": ".jds",
    "jai": ".jai",
    "jud": ".jud",
    "j9": ".j9",
    "ghost": ".ghost.j9",
    "jjs": ".jjs",
}

SUPPORTED_LANGUAGES = tuple(PARSERS.keys())
SUPPORTED_TARGETS = tuple(EMITTERS.keys())


def normalize_language(lang: str) -> str:
    key = lang.strip().lower()
    if key not in LANGUAGE_ALIASES:
        raise ValueError(f"Unsupported source language: {lang!r}. Supported: {', '.join(SUPPORTED_LANGUAGES)}")
    return LANGUAGE_ALIASES[key]


def normalize_target(target: str) -> str:
    key = target.strip().lower().lstrip(".")
    if key in ("j9-stealth", "stealth", "limbo"):
        key = "ghost"
    elif key == "heaven":
        key = "jds"
    elif key == "purgatory":
        key = "jai"
    elif key == "core":
        key = "jud"
    elif key == "inferno":
        key = "j9"
    elif key == "wasm":
        key = "jjs"
    if key not in EMITTERS:
        raise ValueError(f"Unsupported Judecca target: {target!r}. Supported: {', '.join(SUPPORTED_TARGETS)}")
    return key


def _detect_language_any(path: Optional[str] = None, source: str = "") -> str:
    """Detect source language from file extension or content heuristics."""
    if path:
        ext = os.path.splitext(path)[1].lower()
        if ext in EXT_TO_LANG:
            return EXT_TO_LANG[ext]

    s = source.strip()
    if re.search(r"<!doctype\s+html|<html\b|<body\b|<div\b", s, re.IGNORECASE):
        return "html"
    if re.search(r"^\s*package\s+\w+", s, re.MULTILINE) and re.search(r"\bfunc\s+", s):
        return "go"
    if re.search(r"\bfn\s+\w+\s*\(", s):
        return "rust"
    if re.search(r"\busing\s+System\b|\bConsole\.WriteLine\b|\bnamespace\s+\w+", s):
        return "csharp"
    if re.search(r"\bpublic\s+class\b|\bSystem\.out\.println\b", s):
        return "java"
    if re.search(r"#include\s*<(?:iostream|vector|string|algorithm)>|\bstd::|\bclass\s+\w+\s*\{", s):
        return "cpp"
    if re.search(r"#include\s*<stdio\.h>|\bprintf\s*\(|\bint\s+main\s*\(", s):
        return "c"
    if re.search(r"^\s*def\s+\w+\s*\(", s, re.MULTILINE):
        return "python"
    if re.search(r"\binterface\s+\w+|\:\s*(?:number|string|boolean|void)\b", s):
        return "typescript"
    if re.search(r"\bfunction\s+\w+\s*\(|\bconsole\.log\s*\(|\b(?:const|let)\s+\w+\s*=", s):
        return "javascript"
    if re.search(r"[.#]?[a-zA-Z0-9_-]+\s*\{[^}]*:\s*[^}]+\}", s):
        return "css"

    raise ValueError("Could not auto-detect source language; specify --from <lang>.")



def detect_language(path: Optional[str] = None, source: str = "") -> str:
    """Detect source language (restricted to the languages shipped in this package)."""
    if path:
        ext = os.path.splitext(path)[1].lower()
        if ext in EXT_TO_LANG:
            return EXT_TO_LANG[ext]
    if len(SUPPORTED_LANGUAGES) == 1:
        return SUPPORTED_LANGUAGES[0]
    try:
        lang = _detect_language_any(None, source)
    except ValueError:
        lang = None
    if lang in PARSERS:
        return lang
    raise ValueError(
        "Could not auto-detect source language; specify --from <lang> "
        f"(supported: {', '.join(SUPPORTED_LANGUAGES)})."
    )


def detect_target_from_path(path: Optional[str]) -> Optional[str]:
    if not path:
        return None
    lower = path.lower()
    if lower.endswith(".ghost.j9") or lower.endswith(".ghost"):
        return "ghost"
    ext = os.path.splitext(lower)[1].lstrip(".")
    if ext in EMITTERS:
        return ext
    return None


def convert_source(source: str, options: Optional[ConvertOptions] = None) -> ConvertResult:
    """Convert source text in any supported language into the requested Judecca tier."""
    opts = options or ConvertOptions()
    lang = normalize_language(opts.source_lang) if opts.source_lang else detect_language(None, source)
    target = normalize_target(opts.target)
    opts = ConvertOptions(
        source_lang=lang,
        target=target,
        word_width=opts.word_width,
        max_loop=opts.max_loop,
        html_mode=opts.html_mode,
        float_mode=opts.float_mode,
        css_source=opts.css_source,
        fir_domain=opts.fir_domain,
        canvas_width=opts.canvas_width,
        canvas_height=opts.canvas_height,
        http_port=opts.http_port,
        preserve_comments=opts.preserve_comments,
    )

    parser_fn = PARSERS[lang]
    raw_mod = parser_fn(source, opts)
    lowered = lower_module(raw_mod, opts)
    emitter_fn = EMITTERS[target]
    code = emitter_fn(lowered, opts)

    stats = {
        "source_lang": lang,
        "target": target,
        "word_width": lowered.word_width,
        "functions": len(lowered.functions),
        "consts": len(lowered.consts),
        "structs": len(raw_mod.structs),
        "enums": len(raw_mod.enums),
        "needs_stdlib": lowered.needs_stdlib,
        "output_bytes": len(code.encode("utf-8")),
        "output_lines": code.count("\n"),
    }
    return ConvertResult(
        source_lang=lang,
        target=target,
        code=code,
        diagnostics=lowered.diagnostics,
        needs_stdlib=lowered.needs_stdlib,
        stats=stats,
    )


def convert_file(path: str, options: Optional[ConvertOptions] = None) -> ConvertResult:
    """Read a source file (auto-loading linked <link rel=stylesheet> CSS for HTML) and convert."""
    with open(path, "r", encoding="utf-8") as f:
        source = f.read()

    opts = options or ConvertOptions()
    lang = normalize_language(opts.source_lang) if opts.source_lang else detect_language(path, source)

    css_source = opts.css_source
    # Auto-resolve <link rel="stylesheet" href="..."> relative to HTML file if no explicit --css
    if lang == "html" and css_source is None:
        base_dir = os.path.dirname(os.path.abspath(path))
        css_parts = []
        for m in re.finditer(r'<link[^>]+href=["\']([^"\']+\.css)["\']', source, re.IGNORECASE):
            css_path = os.path.normpath(os.path.join(base_dir, m.group(1)))
            if os.path.isfile(css_path):
                with open(css_path, "r", encoding="utf-8") as cf:
                    css_parts.append(cf.read())
        if css_parts:
            css_source = "\n".join(css_parts)

    eff_opts = ConvertOptions(
        source_lang=lang,
        target=opts.target,
        word_width=opts.word_width,
        max_loop=opts.max_loop,
        html_mode=opts.html_mode,
        float_mode=opts.float_mode,
        css_source=css_source,
        fir_domain=opts.fir_domain,
        canvas_width=opts.canvas_width,
        canvas_height=opts.canvas_height,
        http_port=opts.http_port,
        preserve_comments=opts.preserve_comments,
    )
    return convert_source(source, eff_opts)


def convert_all_tiers(source: str, options: Optional[ConvertOptions] = None) -> Dict[str, ConvertResult]:
    """Convert one source program into all 6 Judecca tiers (jds, jai, jud, j9, ghost, jjs)."""
    base = options or ConvertOptions()
    results: Dict[str, ConvertResult] = {}
    for target in SUPPORTED_TARGETS:
        t_opts = ConvertOptions(
            source_lang=base.source_lang,
            target=target,
            word_width=base.word_width,
            max_loop=base.max_loop,
            html_mode=base.html_mode,
            float_mode=base.float_mode,
            css_source=base.css_source,
            fir_domain=base.fir_domain,
            canvas_width=base.canvas_width,
            canvas_height=base.canvas_height,
            http_port=base.http_port,
            preserve_comments=base.preserve_comments,
        )
        results[target] = convert_source(source, t_opts)
    return results
