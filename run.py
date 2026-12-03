"""Start OW AutoEditor from anywhere: `python run.py` (same options as `python -m owae`)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from owae.__main__ import main  # noqa: E402

if __name__ == "__main__":
    main()
