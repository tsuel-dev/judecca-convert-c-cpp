#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CONV="$ROOT/judconv-c-cpp"
JUDECCA_BIN="${JUDECCA_BIN:-judeccaFIR}"

if ! command -v "$JUDECCA_BIN" >/dev/null 2>&1 && [ ! -x "$JUDECCA_BIN" ]; then
  echo "ERROR: judeccaFIR binary not found (set JUDECCA_BIN=/path/to/judeccaFIR)" >&2
  exit 1
fi

JBIN="$(command -v "$JUDECCA_BIN" || echo "$JUDECCA_BIN")"
if [ -z "${JUDECCA_STDLIB_RT_C:-}" ]; then
  cand="$(dirname "$JBIN")/runtime/fir_stdlib_rt.c"
  if [ -f "$cand" ]; then
    export JUDECCA_STDLIB_RT_C="$cand"
  fi
fi

if [ ! -x "$CONV" ]; then
  echo "ERROR: converter binary $CONV not built (run 'make build' first)" >&2
  exit 1
fi

TMPDIR_E2E="$(mktemp -d)"
trap 'rm -rf "$TMPDIR_E2E"' EXIT

PASS=0
fail() { echo "FAIL: $*" >&2; exit 1; }
ok()   { echo "  [PASS] $*"; PASS=$((PASS + 1)); }

echo "=== judconv-c-cpp Pure-Judecca E2E Suite ==="
echo "  Converter: $CONV"
echo "  Compiler:  $("$JBIN" --version)"

# 1. CLI metadata checks
ver_out="$("$CONV" --version)"
echo "$ver_out" | grep -q "judconv-c-cpp" || fail "--version missing binary name"
echo "$ver_out" | grep -q "Pure Judecca" || fail "--version missing Pure Judecca tag"
ok "--version -> $ver_out"

help_out="$("$CONV" --help)"
echo "$help_out" | grep -q "Usage:" || fail "--help missing Usage"
ok "--help"

verify_all_6_tiers() {
  local src="$1" stem="$2" expected="$3" check_mode="${4:-result}"
  local outdir="$TMPDIR_E2E/out_${stem}"
  local wasmdir="$TMPDIR_E2E/wasm_${stem}"
  rm -rf "$outdir" "$wasmdir"
  "$CONV" "$src" --to all -o "$outdir"

  for ext in jds jai jud j9 ghost.j9 jjs; do
    [ -s "$outdir/${stem}.${ext}" ] || fail "missing or empty ${stem}.${ext}"
  done

  grep -q '◈JUDECCA-9◈' "$outdir/${stem}.j9" || fail "${stem}.j9 missing rune-maze marker"
  LC_ALL=C grep -q $'\xe2\x80\x8b' "$outdir/${stem}.ghost.j9" || fail "${stem}.ghost.j9 missing zero-width markers"

  for ext in jds jai jud j9 ghost.j9; do
    local res
    if [ "$check_mode" = "stdout" ]; then
      res="$("$JBIN" run "$outdir/${stem}.${ext}" | tail -n 1)"
    else
      res="$("$JBIN" run "$outdir/${stem}.${ext}" --print-result | tail -n 1)"
    fi
    [ "$res" = "$expected" ] || fail "${stem}.${ext} expected '$expected', got '$res'"
    ok "${stem}.${ext} -> $res"
  done

  mkdir -p "$wasmdir"
  "$JBIN" build "$outdir/${stem}.jjs" --target wasm32 --web-out "$wasmdir" -o "$wasmdir/app.wasm" >/dev/null
  [ -s "$wasmdir/app.wasm" ] || fail "${stem}.jjs failed to produce app.wasm"
  ok "${stem}.jjs -> wasm32 ($(wc -c < "$wasmdir/app.wasm")B)"
}

verify_all_6_tiers "$ROOT/examples/gcd.c" "gcd" "190"
verify_all_6_tiers "$ROOT/examples/geometry.cpp" "geometry" "54"

# Stdin -> stdout + #define large const (>65535)
printf '#define BIG 100000\nint main() { return BIG / 1000; }\n' | "$CONV" --to jds > "$TMPDIR_E2E/big.jds"
res="$("$JBIN" run "$TMPDIR_E2E/big.jds" --print-result | tail -n 1)"
[ "$res" = "100" ] || fail "C large #define expected 100, got $res"
ok "stdin->stdout + #define large const -> $res"

# Env var mode
JUDCONV_IN="$ROOT/examples/geometry.cpp" JUDCONV_OUT="$TMPDIR_E2E/env.jud" JUDCONV_TO=jud "$CONV"
res="$("$JBIN" run "$TMPDIR_E2E/env.jud" --print-result | tail -n 1)"
[ "$res" = "54" ] || fail "JUDCONV_* env mode expected 54, got $res"
ok "JUDCONV_* env mode -> $res"

echo "ALL $PASS CHECKS PASSED!"
