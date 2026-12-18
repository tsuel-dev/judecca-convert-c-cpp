"""judecca-convert-c-cpp: C, C++ -> Judecca FIR transpiler (all 5 tiers + WASM .jjs)."""

__version__ = "0.1.0"

from .ir import ConvertOptions, ConvertResult, Diagnostic
from .registry import (
    SUPPORTED_LANGUAGES,
    SUPPORTED_TARGETS,
    convert_all_tiers,
    convert_file,
    convert_source,
    detect_language,
)
from .verifier import VerifyResult, find_judecca_bin, verify_code

__all__ = [
    "__version__",
    "ConvertOptions",
    "ConvertResult",
    "Diagnostic",
    "VerifyResult",
    "SUPPORTED_LANGUAGES",
    "SUPPORTED_TARGETS",
    "convert_source",
    "convert_file",
    "convert_all_tiers",
    "detect_language",
    "find_judecca_bin",
    "verify_code",
]
