"""Optional integration with the real `judeccaFIR` compiler binary for check/run/build verification."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from typing import List, Optional

from .registry import TARGET_EXTENSIONS


@dataclass
class VerifyResult:
    ok: bool
    exit_code: int
    stdout: str
    stderr: str
    command: List[str]


def find_judecca_bin(explicit: Optional[str] = None) -> Optional[str]:
    """Locate `judeccaFIR` binary via explicit path, JUDECCA_BIN env, or PATH."""
    if explicit and os.path.isfile(explicit) and os.access(explicit, os.X_OK):
        return explicit
    env_bin = os.environ.get("JUDECCA_BIN")
    if env_bin and os.path.isfile(env_bin) and os.access(env_bin, os.X_OK):
        return env_bin
    for name in ("judeccaFIR", "judecca", "judecca-selfhost"):
        found = shutil.which(name)
        if found:
            return found
    return None


def verify_code(
    code: str,
    target: str,
    *,
    judecca_bin: Optional[str] = None,
    run: bool = False,
    with_stdlib: bool = False,
    build_out: Optional[str] = None,
    web_out: Optional[str] = None,
    fir_shield: bool = False,
    build_target: Optional[str] = None,
    judecca_cwd: Optional[str] = None,
) -> VerifyResult:
    """Validate, execute, or build generated Judecca source using `judeccaFIR`."""
    binary = find_judecca_bin(judecca_bin)
    if not binary:
        return VerifyResult(
            ok=False,
            exit_code=127,
            stdout="",
            stderr="judeccaFIR binary not found (install from https://github.com/A2SIDE-LLC/Judecca-FIR or pass --judecca-bin)",
            command=[],
        )

    cwd = judecca_cwd or os.path.dirname(os.path.abspath(binary))
    ext = TARGET_EXTENSIONS.get(target, ".jds")
    with tempfile.TemporaryDirectory(prefix="judconv_") as tmpdir:
        src_path = os.path.join(tmpdir, f"program{ext}")
        with open(src_path, "w", encoding="utf-8") as f:
            f.write(code)

        if target == "jjs":
            wasm_out = build_out or os.path.join(tmpdir, "app.wasm")
            cmd = [binary, "build", src_path, "--target", "wasm32", "-o", wasm_out]
            if web_out:
                cmd.extend(["--web-out", web_out])
            elif not build_out:
                cmd.extend(["--web-out", os.path.join(tmpdir, "dist")])
            if fir_shield:
                cmd.append("--fir-shield")
        elif build_out:
            cmd = [binary, "build", src_path, "-o", build_out]
            if fir_shield:
                cmd.append("--fir")
            if with_stdlib:
                cmd.append("--with-stdlib")
            if build_target:
                cmd.extend(["--target", build_target])
            cmd.extend(["--function", "main"])
        elif run:
            if with_stdlib:
                bin_out = os.path.join(tmpdir, "app_bin")
                bcmd = [binary, "build", src_path, "--with-stdlib", "--function", "main", "--print-result", "-o", bin_out]
                br = subprocess.run(bcmd, capture_output=True, text=True, cwd=cwd)
                if br.returncode != 0:
                    return VerifyResult(False, br.returncode, br.stdout, br.stderr, bcmd)
                env = dict(os.environ, JUDECCA_GUI_HEADLESS="1", JUDECCA_GUI_MAX_FRAMES="2")
                rr = subprocess.run([bin_out], capture_output=True, text=True, env=env, timeout=15)
                return VerifyResult(rr.returncode == 0, rr.returncode, rr.stdout, rr.stderr, [bin_out])
            cmd = [binary, "run", src_path, "--function", "main", "--print-result"]
        else:
            if target == "jds":
                cmd = [binary, "check", src_path, "--json"]
            else:
                cmd = [binary, "run", src_path, "--function", "main", "--print-result"]

        res = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd, timeout=30)
        ok = res.returncode == 0
        if not run and not build_out and target == "jds":
            ok = ok and ('"ok":true' in res.stdout)
            # Work around upstream judeccaFIR v1.3.1 `check` C99-fallback bug where
            # selfhost_cli_tools.c passes an empty rt_c_path for u64/max>255/stdlib files:
            # verify using real `judeccaFIR build` instead (full surface + AOT C99 + cc check).
            if not ok and "invalid runtime include path" in res.stderr:
                need_std = with_stdlib or any(
                    tok in code
                    for tok in (
                        "gui_", "f64_", "fs_", "net_", "json_", "http_",
                        "ffi_", "gl3d_", "vk_", "vk3d_",
                    )
                )
                tmp_bin = os.path.join(tmpdir, "check_bin")
                bcmd = [binary, "build", src_path, "-o", tmp_bin, "--function", "main"]
                if need_std:
                    bcmd.append("--with-stdlib")
                bres = subprocess.run(bcmd, capture_output=True, text=True, cwd=cwd, timeout=30)
                return VerifyResult(
                    ok=bres.returncode == 0,
                    exit_code=bres.returncode,
                    stdout=bres.stdout,
                    stderr=bres.stderr,
                    command=bcmd,
                )
        return VerifyResult(ok=ok, exit_code=res.returncode, stdout=res.stdout, stderr=res.stderr, command=cmd)
