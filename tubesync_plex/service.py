import logging

from tubesync_plex.ffmpeg import setup_ffmpeg
from tubesync_plex.scanner import run_processing
from tubesync_plex.watchdog import start_watchdog


def base_dirs_for_libraries(ctx):
    base_dirs = []
    for lib_id in ctx.config.get("PLEX_LIBRARY_IDS", []):
        try:
            section = ctx.plex.library.sectionByID(lib_id)
        except Exception:
            continue
        base_dirs.extend(getattr(section, "locations", []))
    return base_dirs


def run(ctx):
    setup_ffmpeg(ctx)
    base_dirs = base_dirs_for_libraries(ctx)

    if ctx.disable_watchdog:
        logging.info("[MAIN] Running initial full processing (watchdog disabled)")
        run_processing(ctx, base_dirs)
    elif ctx.watch_folders:
        logging.info("[MAIN] Starting Watchdog mode")
        start_watchdog(ctx, base_dirs)

    logging.info("END")
