# judecca-convert-c-cpp

[![CI](https://github.com/tsuel-dev/judecca-convert-c-cpp/actions/workflows/ci.yml/badge.svg)](https://github.com/tsuel-dev/judecca-convert-c-cpp/actions/workflows/ci.yml)

**Zero-dependency C, C++ → [Judecca FIR](https://github.com/A2SIDE-LLC/Judecca-FIR) source-to-source converter.**

Converts **C, C++** into all **5 Judecca FIR surface tiers** (`.jds`, `.jai`, `.jud`, `.j9`, `Ghost`) plus the **WebAssembly 1.0 Web Tier** (`.jjs`), verified end-to-end against the real `judeccaFIR` compiler.

---

## Supported Source Languages

| Language | Extensions | Supported Features |
|---|---|---|
| **C** | `.c`, `.h` | `#define` constants, `struct`, `typedef`, `enum`, functions, fixed arrays, `for`/`while`/`do-while`/`switch`, ternary `? :`, `break`/`continue`, `printf`, `abs`/`min`/`max`/`pow`/`sqrt` |
| **C++** | `.cpp`, `.cc`, `.cxx`, `.hpp` | `class`/`struct` with methods & implicit `this`/member lookup, `namespace`, `constexpr`, `enum class`, `std::cout << ...`, `std::min`/`max`/`abs`/`pow`/`sqrt`, plus all C features |

---

## Supported Judecca Targets (6)

| Target | Extension | Tier | Description |
|---|---|---|---|
| `jds` | `.jds` | **Tier 1 — Heaven** | Human-friendly Rust/TS-like syntax (`word u64;`, `fn`, `let mut`, `while ... max N`) |
| `jai` | `.jai` | **Tier 2 — Purgatory** | Deterministic S-expression syntax designed for AI/LLM generation |
| `jud` | `.jud` | **Tier 3 — Core** | Canonical postfix stack-based IR (`%u64;`, `:fn<a:word> -> word { ... }`) |
| `j9` | `.j9` | **Tier 4 — Inferno** | 2D Boustrophedon Rune Maze with SplitMix64 mask (`//◈JUDECCA-9◈`) |
| `ghost` | `.ghost.j9` | **Tier 5 — Limbo** | Invisible Zero-Width Unicode steganography (`U+200B/C/D/FEFF`) |
| `jjs` | `.jjs` | **Web Tier** | WebAssembly 1.0 Canvas 2D + `web_*` / `fir_*` browser bundle syntax |

> Default output target is `jds` for general-purpose languages and `jjs` for `.html` / `.css` (override with `--to`).

---

## Installation

Requires **Python 3.9+** and **zero external Python packages**.

```bash
pip install -e .            # exposes `judconv-c-cpp` and `judecca-convert-c-cpp` commands
python3 -m judecca_convert_c_cpp --help     # or run without installing
```

To type-check, execute, or compile converted output, install [`judeccaFIR`](https://github.com/A2SIDE-LLC/Judecca-FIR/releases) on your `PATH` (or pass `--judecca-bin /path/to/judeccaFIR`).

---

## CLI Usage

```bash
judconv-c-cpp --list-languages
judconv-c-cpp --list-targets

judconv-c-cpp examples/gcd.c -o gcd.jds
judconv-c-cpp examples/gcd.c --to jai -o gcd.jai
judconv-c-cpp examples/gcd.c --to all -o ./out_tiers/
judconv-c-cpp examples/ -o ./converted/

# Compile & run immediately on judeccaFIR
judconv-c-cpp examples/gcd.c --run --report
```

---

## Python Library API

```python
from judecca_convert_c_cpp import ConvertOptions, convert_all_tiers, convert_file, verify_code

res = convert_file("examples/gcd.c", ConvertOptions(target="jds"))
print(res.code)

tiers = convert_all_tiers(open("examples/gcd.c").read(), ConvertOptions(source_lang="c"))
for name, r in tiers.items():
    print(name, len(r.code), "chars")

vr = verify_code(res.code, "jds", run=True)   # optional, needs judeccaFIR
print(vr.ok, vr.stdout)
```

---

## Compiler-Accurate Lowering Details

Every lowering pass is aligned with `judeccaFIR v1.3.1`'s actual self-hosted compiler (`fir_surface_5tier.jud` & `fir_wasm_emit.c`):

- **Keyword Sanitization**: Renames source identifiers colliding with Judecca reserved tokens (`step`, `word`, `max`, `drop`, `in`, `mut`, `or`, `and`, etc.) to `v_<name>`.
- **`const` u16 Safety**: Judecca `.jds` stores `const` entries as `u16` (`0..65535`). Constants outside `0..65535` are automatically inlined as 64-bit literals so values never silently truncate mod 65536.
- **Struct & Class Scalarization**: Flattens structs/classes and method receivers (`self` / `this`) into scalarized `word` variables and parameters (`p_x`, `p_y`, `Vec2_manhattan(self_x, self_y)`).
- **Fixed Array Lowering**: Scalarizes fixed local arrays into indexed slots on native tiers (and `web_arr_set` / `web_arr_get` in `.jjs`).
- **Control-Flow Lowering**: Lowers `switch`/`match`, `do-while`, `for` loops (including `continue` executing the loop post-step and `break` skipping it), and early non-tail returns (for Tier 2 `.jai`).
- **`IfExpr` Hoisting**: Hoists ternary/conditional expressions into clean statement-level `if / else if / else` blocks to avoid stack resets in Judecca's C99 backend.
- **Math & Floating-Point Support**: Automatically injects pure-Judecca helpers (`_jud_abs`, `_jud_min`, `_jud_max`, `_jud_pow`, `_jud_isqrt`) on demand, or lowers float operations to `f64_*` stdlib hostcalls under `--float-mode f64`.
- **Smart Tier 5 `Ghost` Sizing**: Uses double-layered `.jud -> .j9 -> Ghost` when within `judeccaFIR`'s `u16` 65,534-byte surface buffer, and seamlessly falls back to direct `.jud -> Ghost` (supported natively by `ghost_decode_to_jud`) for larger programs.

---

## Running Tests

```bash
python3 -m unittest discover -s tests -v
JUDECCA_BIN=/path/to/judeccaFIR python3 -m unittest discover -s tests -v   # + live E2E
```

> [!NOTE]
> The `judeccaFIR` release tarball ships only the binary. GUI/stdlib E2E tests also need the
> `runtime/` directory from the matching Judecca-FIR source tag placed next to the binary
> (the CI workflow in `.github/workflows/ci.yml` does exactly this).

---

## License

[MIT](LICENSE) © tsuel-dev
