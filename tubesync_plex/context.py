import argparse
import json
import logging
import os
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

from tubesync_plex.plex_client import PlexServerWithHTTPDebug


DEFAULT_CONFIG = {
    "_comment": {
        "PLEX_BASE_URL": "Base URL of your Plex server (e.g., http://localhost:32400).",
        "PLEX_TOKEN": "Your Plex authentication token.",
        "PLEX_LIBRARY_IDS": "List of Plex library IDs to sync (e.g., [10,21,35]).",
        "SILENT": "true = only summary logs",
        "DETAIL": "true = verbose mode",
        "SUBTITLES": "true = extract and upload subtitles",
        "THREADS": "Number of worker threads",
        "MAX_CONCURRENT_REQUESTS": "Max concurrent Plex API requests",
        "REQUEST_DELAY": "Delay between Plex API requests (sec)",
        "WATCH_FOLDERS": "true = enable folder monitoring",
        "WATCH_DEBOUNCE_DELAY": "Debounce time (sec)",
        "ALWAYS_APPLY_NFO": "true = always apply NFO metadata",
        "DELETE_NFO_AFTER_APPLY": "true = remove NFO after applying",
    },
    "PLEX_BASE_URL": "",
    "PLEX_TOKEN": "",
    "PLEX_LIBRARY_IDS": [],
    "SILENT": False,
    "DETAIL": False,
    "SUBTITLES": False,
    "THREADS": 8,
    "MAX_CONCURRENT_REQUESTS": 4,
    "REQUEST_DELAY": 0.2,
    "WATCH_FOLDERS": False,
    "WATCH_DEBOUNCE_DELAY": 3,
    "ALWAYS_APPLY_NFO": False,
    "DELETE_NFO_AFTER_APPLY": True,
}

VIDEO_EXTS = (
    ".mkv", ".mp4", ".avi", ".mov", ".wmv", ".flv", ".m4v", ".webm",
    ".mpeg", ".mpg", ".m2ts", ".mts", ".ts", ".m2v", ".ogv", ".vob",
    ".3gp", ".3g2",
)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="TubeSync Plex Metadata")
    parser.add_argument("--config", required=True, help="Path to config file")
    parser.add_argument("--disable-watchdog", action="store_true", help="Disable folder watchdog")
    parser.add_argument("--DETAIL", action="store_true", help="Enable detailed logging")
    parser.add_argument("--debug-http", action="store_true", help="Enable HTTP debug logging")
    parser.add_argument("--debug", action="store_true", help="Enable debug mode")
    parser.add_argument("--base-dir", help="Base directory override",
                        default=os.environ.get("BASE_DIR", str(Path(__file__).resolve().parent.parent)))
    return parser.parse_args(argv)


@dataclass
class RuntimeContext:
    args: argparse.Namespace
    base_dir: Path
    config_file: Path
    cache_file: Path
    config: dict
    plex: object
    detail: bool
    silent: bool
    delete_nfo_after_apply: bool
    subtitles_enabled: bool
    always_apply_nfo: bool
    threads: int
    max_concurrent_requests: int
    request_delay: float
    watch_folders: bool
    watch_debounce_delay: float
    disable_watchdog: bool
    debug_http: bool
    api_semaphore: threading.Semaphore
    cache_lock: threading.Lock
    cache: dict
    cache_modified: bool = False


def build_context(argv=None):
    args = parse_args(argv)
    base_dir = Path(args.base_dir).resolve()
    config_file = Path(args.config).resolve()

    if not config_file.exists():
        config_file.parent.mkdir(parents=True, exist_ok=True)
        with config_file.open("w", encoding="utf-8") as f:
            json.dump(DEFAULT_CONFIG, f, indent=4, ensure_ascii=False)
        print(f"[INFO] {config_file} created. Please edit it and rerun.")
        return None

    with config_file.open("r", encoding="utf-8") as f:
        config = json.load(f)

    if args.disable_watchdog:
        config["WATCH_FOLDERS"] = False

    detail = args.DETAIL or args.debug or config.get("DETAIL", False)
    silent = config.get("SILENT", False)
    log_level = logging.DEBUG if args.debug else (logging.WARNING if silent else logging.INFO)

    for handler in logging.root.handlers[:]:
        logging.root.removeHandler(handler)
    logging.basicConfig(
        level=log_level,
        format="[%(asctime)s] [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        force=True,
    )
    if not args.debug_http:
        logging.getLogger("urllib3").setLevel(logging.WARNING)
        logging.getLogger("requests").setLevel(logging.WARNING)

    cache_file = config_file.parent / "tubesync_cache.json"
    if cache_file.exists():
        with cache_file.open("r", encoding="utf-8") as f:
            cache = json.load(f)
    else:
        cache = {}

    max_requests = config.get("MAX_CONCURRENT_REQUESTS", 2)
    ctx = RuntimeContext(
        args=args,
        base_dir=base_dir,
        config_file=config_file,
        cache_file=cache_file,
        config=config,
        plex=None,
        detail=detail,
        silent=silent,
        delete_nfo_after_apply=config.get("DELETE_NFO_AFTER_APPLY", True),
        subtitles_enabled=config.get("SUBTITLES", False),
        always_apply_nfo=config.get("ALWAYS_APPLY_NFO", True),
        threads=config.get("THREADS", 8),
        max_concurrent_requests=max_requests,
        request_delay=config.get("REQUEST_DELAY", 0.1),
        watch_folders=config.get("WATCH_FOLDERS", True),
        watch_debounce_delay=config.get("WATCH_DEBOUNCE_DELAY", 2),
        disable_watchdog=args.disable_watchdog,
        debug_http=args.debug_http,
        api_semaphore=threading.Semaphore(max_requests),
        cache_lock=threading.Lock(),
        cache=cache,
    )

    try:
        ctx.plex = PlexServerWithHTTPDebug(
            config["PLEX_BASE_URL"],
            config["PLEX_TOKEN"],
            debug_http=args.debug_http,
        )
    except Exception as exc:
        logging.error("Failed to connect to Plex: %s", exc)
        return ctx

    return ctx
