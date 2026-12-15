import os
import sys
from pathlib import Path

# Required by the server (see airlock_core/settings.py); tests that need a profile pass the rule files themselves.
os.environ.setdefault("PRIVACY_PROFILE", "none")

# The core package (repository root) and airlock-stats' modules (server, common, formats/, ...) are
# importable from the tests, as they are in the image (/app/core and /app/*.py).
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "airlock-stats"))
sys.path.insert(0, str(ROOT))
