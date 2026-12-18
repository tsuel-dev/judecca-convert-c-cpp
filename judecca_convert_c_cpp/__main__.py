"""Allow running `python3 -m judecca_convert_c_cpp`."""

import sys
from .cli import main

if __name__ == "__main__":
    sys.exit(main())
