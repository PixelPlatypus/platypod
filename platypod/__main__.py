import sys

if len(sys.argv) > 1 and sys.argv[1] == "gui":
    from .gui import main
    sys.exit(main(sys.argv[2:]))
if len(sys.argv) > 1 and sys.argv[1] == "lrc":
    from .backfill import main
    sys.exit(main(sys.argv[2:]))
from .cli import main

sys.exit(main(sys.argv[1:]))
