# AGENTS.md — judecca-convert-c-cpp

Guidance for AI coding agents and maintainers working on **judecca-convert-c-cpp**.

## Project Overview
- **Scope**: 100% pure-Judecca (self-hosted Tier 3 `.jud`) source-to-source transpiler for **C / C++** → **Judecca FIR** (all 5 syntax tiers `.jds`, `.jai`, `.jud`, `.j9`, `Ghost` + WebAssembly 1.0 `.jjs`).
- **Zero Python / External Runtime**: The converter itself is written entirely in Judecca (`.jud`) and compiled natively via `judeccaFIR build --with-stdlib`. Do not introduce Python or third-party runtime dependencies.
- **CLI Binary**: `judconv-c-cpp` (compiled from `judconv_c_cpp.jud`).
- **Reference compiler**: [A2SIDE-LLC/Judecca-FIR](https://github.com/A2SIDE-LLC/Judecca-FIR) (verified baseline `v1.4.13`).
- **License**: MIT © tsuel-dev.

## Repository Layout
- `src/core.jud` — Pure-Judecca runtime core (FFI libc I/O, CLI/env parser, AST/symbol/string arenas, keyword sanitization, break/continue lowering, ternary hoisting, on-demand math helpers)
- `src/emitters.jud` — Pure-Judecca 6-tier emitters (`.jds`, `.jai`, `.jud`, `.j9`, `Ghost`, `.jjs`, `--to all`)
- `src/parser_c_cpp.jud` — Pure-Judecca **C / C++** lexer & parser
- `src/main.jud` — Pure-Judecca CLI entry point (`judconv-c-cpp`)
- `judconv_c_cpp.jud` — Single-file assembled pure-Judecca bundle generated via `make bundle`
- `Makefile` — `bundle`, `build`, `test`, `release`, `clean` targets
- `examples/` — Reference inputs: `examples/gcd.c`, `examples/geometry.cpp`
- `tests/run_e2e.sh` — Pure POSIX bash E2E verification suite executed against real `judeccaFIR`

## Verification Commands
```bash
# Regenerate single-file bundle from src/*.jud and verify compiler limits
make bundle

# Compile native pure-Judecca converter binary
JUDECCA_BIN=/path/to/judeccaFIR make build

# Run full live 6-tier E2E suite on judeccaFIR
JUDECCA_BIN=/path/to/judeccaFIR make test

# Build release artifacts (dist/judconv-c-cpp + dist/judconv_c_cpp.jud + SHA256SUMS.txt)
JUDECCA_BIN=/path/to/judeccaFIR make release
```

## Engineering & Safety Rules
1. **100% Pure Judecca**: Keep all converter logic in `.jud`. Whenever `src/*.jud` changes, run `make bundle` so `judconv_c_cpp.jud` stays in sync (CI enforces `git diff --exit-code judconv_c_cpp.jud`).
2. **Judecca-FIR v1.4.13 Compiler Limits**: Keep total bundled function count `<= 127` (C99 backend cap is 128) and bundle byte size outside the `[65025, 65534]` surface-normalizer dead zone (`make bundle` checks both).
3. **Branch & PR workflow**: `main` is protected against direct pushes and force-pushes. Always work on a feature/fix branch (`feat/...`, `fix/...`, `chore/...`) and open a Pull Request.
4. **CI must pass before merge**: Both GitHub Actions checks (`Live E2E on judeccaFIR (Linux)` and `Build sdist + wheel`) must be green.
5. **Commit identity**: Use a local git author config matching the contributor's account (`git config --local user.name` / `user.email`) so commits do not mix with unrelated corporate identities.
6. **No secrets**: Never commit tokens, credentials, or `.env` files.
7. **Judecca-FIR upgrades**: Weekly scheduled CI tests against the latest `A2SIDE-LLC/Judecca-FIR` release. When updating for a new compiler release, update `JUDECCA_VERSION` in `.github/workflows/ci.yml` and verify all 6 tiers pass E2E.
