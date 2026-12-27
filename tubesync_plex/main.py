import logging
import sys

from tubesync_plex.context import build_context
from tubesync_plex.service import run


def main(argv=None):
    ctx = build_context(argv)
    if ctx is None:
        return 0
    if ctx.plex is None:
        return 1

    logging.info("BASE_DIR = %s", ctx.base_dir)
    logging.info("CONFIG_FILE = %s", ctx.config_file)
    logging.info("PLEX_LIBRARY_IDS = %s", ctx.config.get("PLEX_LIBRARY_IDS", []))
    run(ctx)
    return 0


if __name__ == "__main__":
    sys.exit(main())
