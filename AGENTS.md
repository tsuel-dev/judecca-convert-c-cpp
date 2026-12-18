# AGENTS.md — judecca-convert-c-cpp

Guidance for AI coding agents and maintainers working on **judecca-convert-c-cpp**.

## Project Overview
- **Scope**: Zero-dependency Python (`>=3.9`) source-to-source transpiler for **C, C++** → **Judecca FIR** (all 5 syntax tiers `.jds`, `.jai`, `.jud`, `.j9`, `Ghost` + WebAssembly 1.0 `.jjs`).
- **Package / CLI**: Python module `judecca_convert_c_cpp`, CLI commands `judconv-c-cpp` / `judecca-convert-c-cpp`.
- **Reference compiler**: [A2SIDE-LLC/Judecca-FIR](https://github.com/A2SIDE-LLC/Judecca-FIR) (verified baseline `v1.3.2`).
- **License**: MIT © tsuel-dev.

## Repository Layout
- `judecca_convert_c_cpp/ir.py` — Unified JIR AST, `ConvertOptions`, `Diagnostic`
- `judecca_convert_c_cpp/lower.py` — Semantic lowering passes (keyword sanitization, u16 const safety, struct/array scalarization, control-flow lowering, math helpers)
- `judecca_convert_c_cpp/parsers/` — Language parsers: `judecca_convert_c_cpp/parsers/lexer_base.py`, `judecca_convert_c_cpp/parsers/c_cpp_parser.py`
- `judecca_convert_c_cpp/emitters/` — All 6 Judecca targets (`jds`, `jai`, `jud`, `j9`/`ghost`, `jjs`)
- `judecca_convert_c_cpp/registry.py` — Language/target registry and top-level API
- `judecca_convert_c_cpp/verifier.py` — Optional `judeccaFIR` check/run/build wrapper
- `judecca_convert_c_cpp/cli.py` — CLI entry point
- `examples/` — Reference inputs: `examples/gcd.c`, `examples/geometry.cpp`
- `tests/test_converter.py` — Unit + live `judeccaFIR` E2E test suite

## Verification Commands
```bash
# Unit tests (no external dependencies required)
python3 -m unittest discover -s tests -v

# Full live E2E tests (Linux; requires judeccaFIR binary + matching runtime/ directory alongside it)
JUDECCA_BIN=/path/to/judeccaFIR python3 -m unittest discover -s tests -v

# Package build check (must produce 0 warnings)
python3 -m build
```

## Engineering & Safety Rules
1. **Zero runtime dependencies**: Do not add third-party packages to `pyproject.toml` `dependencies`.
2. **Branch & PR workflow**: `main` is protected against direct pushes and force-pushes. Always work on a feature/fix branch (`feat/...`, `fix/...`, `chore/...`) and open a Pull Request.
3. **CI must pass before merge**: All GitHub Actions checks (unit tests, `Live E2E on judeccaFIR (Linux)`, and `Build sdist + wheel`) must be green.
4. **Commit identity**: Use a local git author config matching the contributor's account (`git config --local user.name` / `user.email`) so commits do not mix with unrelated corporate identities.
5. **No secrets**: Never commit tokens, credentials, or `.env` files.
6. **Judecca-FIR upgrades**: Weekly scheduled CI tests against the latest `A2SIDE-LLC/Judecca-FIR` release. When updating for a new compiler release, update `JUDECCA_VERSION` in `.github/workflows/ci.yml` and verify all 6 tiers pass E2E.
