"""Launch smoke test: builds the whole app without showing it, visits every page in both themes, quits.
Nothing is shown or played, and %APPDATA% is a throwaway folder.

Run:  py -3.13 tests/smoke_launch.py        (exit code 0 = OK)
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import _env  # noqa: E402

assert _env.ROOT

from clickwave.ui.app import selftest  # noqa: E402

if __name__ == "__main__":
    code = selftest()
    print("SMOKE", "FAILED" if code else "OK")
    os._exit(code)
