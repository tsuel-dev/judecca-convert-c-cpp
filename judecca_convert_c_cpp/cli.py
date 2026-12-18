"""Command-line interface for judecca-convert-c-cpp (`judconv-c-cpp`)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import List, Optional

from . import __version__
from .ir import ConvertOptions
from .registry import (
    EXT_TO_LANG,
    SUPPORTED_LANGUAGES,
    SUPPORTED_TARGETS,
    TARGET_EXTENSIONS,
    convert_all_tiers,
    convert_file,
    convert_source,
    detect_language,
    detect_target_from_path,
)
from .verifier import verify_code


def _build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="judconv-c-cpp",
        description=(
            "Convert C, C++ "
            "into Judecca FIR (all 5 syntax tiers: .jds, .jai, .jud, .j9, Ghost + WASM .jjs)."
        ),
    )
    p.add_argument("input", nargs="?", help="Input file or directory (omit or '-' to read stdin)")
    p.add_argument("-o", "--output", help="Output file or directory (default: stdout for single file)")
    p.add_argument("-f", "--from", dest="source_lang", help="Source language override (auto-detected by default)")
    p.add_argument(
        "-t", "--to", dest="target", default=None,
        help="Target Judecca format: jds | jai | jud | j9 | ghost | jjs | all (default: inferred from -o or jds/jjs)",
    )
    p.add_argument("--word", choices=("u64", "u8"), default="u64", help="Judecca word width (default: u64)")
    p.add_argument("--max-loop", type=int, default=100000, help="Default `while ... max N` bound (default: 100000)")
    p.add_argument(
        "--float-mode", choices=("int", "f64"), default="int",
        help="Floating-point lowering: int (zero-dep truncation) or f64 (IEEE-754 stdlib hostcalls)",
    )
    p.add_argument(
        "--html-mode", choices=("auto", "canvas", "gui", "http"), default="auto",
        help="HTML/CSS output mode: auto (canvas for .jjs, gui for .jds), canvas, gui, or http server",
    )
    p.add_argument("--css", dest="css_file", help="External CSS file to merge when converting an HTML file")
    p.add_argument("--canvas", default="800x600", help="Canvas/GUI viewport WxH for HTML/CSS (default: 800x600)")
    p.add_argument("--http-port", type=int, default=8080, help="HTTP server port for --html-mode http (default: 8080)")
    p.add_argument("--fir-domain", help="Embed Personal Forge fir_decoy_guard(hash(domain)) in .jjs WASM output")
    p.add_argument("--no-comments", action="store_true", help="Omit generated comments from output")

    # Verification & compilation with real judeccaFIR
    p.add_argument("--verify", action="store_true", help="Verify generated code with `judeccaFIR`")
    p.add_argument("--run", action="store_true", help="Compile & run generated code with `judeccaFIR`")
    p.add_argument("--build", dest="build_out", help="Compile generated code to native binary / WASM via `judeccaFIR`")
    p.add_argument("--web-out", help="Output directory for WASM web bundle (`--target wasm32 --web-out`)")
    p.add_argument("--fir", action="store_true", help="Enable FIR2 Speck128 shield when using --build")
    p.add_argument("--build-target", help="Cross-compilation target for --build (e.g. windows-x86_64, aarch64-linux)")
    p.add_argument("--judecca-bin", help="Explicit path to `judeccaFIR` executable")

    # Reporting & introspection
    p.add_argument("--report", action="store_true", help="Print conversion summary & diagnostics to stderr")
    p.add_argument("--json-report", action="store_true", help="Print JSON conversion report to stderr")
    p.add_argument("--list-languages", action="store_true", help="List all supported source languages")
    p.add_argument("--list-targets", action="store_true", help="List all supported Judecca targets")
    p.add_argument("--version", action="version", version=f"judecca-convert-c-cpp {__version__}")
    return p


def _parse_canvas(spec: str) -> tuple[int, int]:
    parts = spec.lower().split("x")
    if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
        return int(parts[0]), int(parts[1])
    return 800, 600


def _convert_directory(args: argparse.Namespace, base_opts: ConvertOptions) -> int:
    in_dir = os.path.abspath(args.input)
    out_dir = os.path.abspath(args.output or (in_dir + "_judecca"))
    os.makedirs(out_dir, exist_ok=True)

    target = args.target or "jds"
    converted = 0
    errors = 0

    for root, dirs, files in os.walk(in_dir):
        dirs[:] = [d for d in dirs if d not in (".git", "node_modules", "__pycache__", "target", "dist", "build")]
        for fname in sorted(files):
            ext = os.path.splitext(fname)[1].lower()
            if ext not in EXT_TO_LANG:
                continue
            src_path = os.path.join(root, fname)
            rel_dir = os.path.relpath(root, in_dir)
            stem = os.path.splitext(fname)[0]
            dest_dir = os.path.join(out_dir, rel_dir)
            os.makedirs(dest_dir, exist_ok=True)

            try:
                if target == "all":
                    with open(src_path, "r", encoding="utf-8") as f:
                        src_txt = f.read()
                    lang = EXT_TO_LANG[ext]
                    all_res = convert_all_tiers(src_txt, ConvertOptions(**{**base_opts.__dict__, "source_lang": lang}))
                    for tname, res in all_res.items():
                        out_path = os.path.join(dest_dir, stem + TARGET_EXTENSIONS[tname])
                        with open(out_path, "w", encoding="utf-8") as outf:
                            outf.write(res.code)
                else:
                    eff_target = target
                    if args.target is None and ext in (".html", ".htm", ".css"):
                        eff_target = "jjs"
                    opts = ConvertOptions(**{**base_opts.__dict__, "target": eff_target})
                    res = convert_file(src_path, opts)
                    out_path = os.path.join(dest_dir, stem + TARGET_EXTENSIONS[eff_target])
                    with open(out_path, "w", encoding="utf-8") as outf:
                        outf.write(res.code)
                converted += 1
            except Exception as exc:
                errors += 1
                print(f"[ERROR] {src_path}: {exc}", file=sys.stderr)

    print(f"Converted {converted} file(s) into {out_dir} ({errors} error(s)).", file=sys.stderr)
    return 0 if errors == 0 else 1


def main(argv: Optional[List[str]] = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)

    if args.list_languages:
        for lang in SUPPORTED_LANGUAGES:
            exts = [e for e, l in EXT_TO_LANG.items() if l == lang]
            print(f"{lang:12s}  {', '.join(exts)}")
        return 0

    if args.list_targets:
        descriptions = {
            "jds": "Tier 1 — Heaven (human-friendly Rust/TS-like syntax)",
            "jai": "Tier 2 — Purgatory (deterministic S-expression for AI/LLMs)",
            "jud": "Tier 3 — Core (canonical postfix stack IR)",
            "j9": "Tier 4 — Inferno (2D Boustrophedon Rune Maze)",
            "ghost": "Tier 5 — Limbo (invisible Zero-Width Unicode steganography)",
            "jjs": "Web Tier — WebAssembly 1.0 Canvas 2D / Browser bundle",
        }
        for t in SUPPORTED_TARGETS:
            print(f"{t:8s}  {TARGET_EXTENSIONS[t]:10s}  {descriptions[t]}")
        return 0

    w, h = _parse_canvas(args.canvas)
    css_src: Optional[str] = None
    if args.css_file:
        with open(args.css_file, "r", encoding="utf-8") as cf:
            css_src = cf.read()

    base_opts = ConvertOptions(
        source_lang=args.source_lang,
        target="jds",
        word_width=args.word,
        max_loop=args.max_loop,
        html_mode=args.html_mode,
        float_mode=args.float_mode,
        css_source=css_src,
        fir_domain=args.fir_domain,
        canvas_width=w,
        canvas_height=h,
        http_port=args.http_port,
        preserve_comments=not args.no_comments,
    )

    # Batch directory mode
    if args.input and args.input != "-" and os.path.isdir(args.input):
        return _convert_directory(args, base_opts)

    # Single file or stdin mode
    read_stdin = (args.input is None) or (args.input == "-")
    if read_stdin:
        source = sys.stdin.read()
        src_lang = args.source_lang or detect_language(None, source)
    else:
        if not os.path.isfile(args.input):
            print(f"Error: input path not found: {args.input}", file=sys.stderr)
            return 2
        with open(args.input, "r", encoding="utf-8") as f:
            source = f.read()
        src_lang = args.source_lang or detect_language(args.input, source)

    # `--to all` writes all 6 tiers to a directory
    if args.target and args.target.lower() == "all":
        out_dir = args.output or "."
        os.makedirs(out_dir, exist_ok=True)
        stem = "output" if read_stdin else os.path.splitext(os.path.basename(args.input))[0]
        opts = ConvertOptions(**{**base_opts.__dict__, "source_lang": src_lang})
        results = convert_all_tiers(source, opts)
        for tname, res in results.items():
            out_path = os.path.join(out_dir, stem + TARGET_EXTENSIONS[tname])
            with open(out_path, "w", encoding="utf-8") as f:
                f.write(res.code)
            print(f"wrote {out_path} ({res.stats['output_bytes']} B)", file=sys.stderr)
        return 0

    # Determine target tier
    inferred_target = detect_target_from_path(args.output)
    if args.target:
        target = args.target
    elif inferred_target:
        target = inferred_target
    elif src_lang in ("html", "css") and args.html_mode in ("auto", "canvas"):
        target = "jjs"
    else:
        target = "jds"

    eff_opts = ConvertOptions(**{**base_opts.__dict__, "source_lang": src_lang, "target": target})
    if read_stdin:
        result = convert_source(source, eff_opts)
    else:
        result = convert_file(args.input, eff_opts)

    if args.output:
        parent = os.path.dirname(os.path.abspath(args.output))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(result.code)
    else:
        sys.stdout.write(result.code)

    if args.json_report:
        payload = {
            "stats": result.stats,
            "diagnostics": [
                {"level": d.level, "line": d.line, "message": d.message, "hint": d.hint}
                for d in result.diagnostics
            ],
        }
        print(json.dumps(payload, indent=2), file=sys.stderr)
    elif args.report:
        st = result.stats
        print(
            f"[judecca-convert-c-cpp] {st['source_lang']} -> {st['target']} "
            f"(word={st['word_width']}, fns={st['functions']}, consts={st['consts']}, "
            f"bytes={st['output_bytes']}, stdlib={st['needs_stdlib']})",
            file=sys.stderr,
        )
        for d in result.diagnostics:
            print("  " + d.format(), file=sys.stderr)

    if args.verify or args.run or args.build_out or args.web_out:
        vr = verify_code(
            result.code,
            result.target,
            judecca_bin=args.judecca_bin,
            run=args.run,
            with_stdlib=result.needs_stdlib,
            build_out=args.build_out,
            web_out=args.web_out,
            fir_shield=args.fir,
            build_target=args.build_target,
        )
        if vr.stdout.strip():
            print(vr.stdout.strip(), file=sys.stderr if not args.run else sys.stdout)
        if not vr.ok:
            print(f"[VERIFY FAILED] rc={vr.exit_code}: {vr.stderr.strip()}", file=sys.stderr)
            return vr.exit_code or 1
        print(f"[VERIFY OK] judeccaFIR validated {result.target} output.", file=sys.stderr)

    return 0
