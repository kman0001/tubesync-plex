import logging
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from tubesync_plex.cache import save_cache, update_cache
from tubesync_plex.context import VIDEO_EXTS
from tubesync_plex.media import process_nfo
from tubesync_plex.plex import find_plex_item


def scan_nfo_files(base_dirs):
    if isinstance(base_dirs, (str, Path)):
        base_dirs = [base_dirs]
    found = []
    for base_dir in base_dirs:
        for root, _, files in os.walk(base_dir):
            for name in files:
                if name.lower().endswith(".nfo"):
                    found.append(os.path.abspath(os.path.join(root, name)))
    return found


def scan_and_update_cache(ctx, base_dirs):
    if isinstance(base_dirs, (str, Path)):
        base_dirs = [base_dirs]

    current_files = set()
    for base_dir in base_dirs:
        for root, _, files in os.walk(base_dir):
            for name in files:
                if name.lower().endswith(VIDEO_EXTS):
                    current_files.add(os.path.abspath(os.path.join(root, name)))

    logging.info("[CACHE] Scanned %d video files in directories.", len(current_files))
    added = 0
    removed = 0
    with ctx.cache_lock:
        for path in current_files:
            if path not in ctx.cache:
                plex_item = find_plex_item(ctx, path)
                if plex_item:
                    ctx.cache[path] = {"ratingKey": plex_item.ratingKey}
                    logging.info("[CACHE] Added: %s (ratingKey=%s)", path, plex_item.ratingKey)
                else:
                    ctx.cache[path] = {}
                    logging.info("[CACHE] Added (no Plex match): %s", path)
                added += 1
                ctx.cache_modified = True

        for path in list(ctx.cache.keys()):
            if path not in current_files:
                ctx.cache.pop(path, None)
                logging.info("[CACHE] Removed: %s (file missing)", path)
                removed += 1
                ctx.cache_modified = True

    if ctx.cache_modified:
        save_cache(ctx)
        logging.info("[CACHE] Update complete: +%d, -%d, total=%d", added, removed, len(ctx.cache))
    else:
        logging.info("[CACHE] No changes detected.")


def process_file(ctx, file_path, schedule_timer=None):
    abs_path = Path(file_path).resolve()
    str_path = str(abs_path)
    nfo_applied = True

    try:
        if abs_path.suffix.lower() == ".nfo":
            nfo_applied = process_nfo(ctx, str_path)
        elif abs_path.suffix.lower() in VIDEO_EXTS:
            nfo_path = abs_path.with_suffix(".nfo")
            if nfo_path.exists():
                nfo_applied = process_nfo(ctx, str(nfo_path))

        cached_entry = ctx.cache.get(str_path)
        rating_key = cached_entry.get("ratingKey") if cached_entry else None
        nfo_hash = cached_entry.get("nfo_hash") if cached_entry else None

        if nfo_applied and rating_key and nfo_hash:
            logging.info("[INFO] Skipping Plex call (NFO applied & cached): %s", str_path)
            return True
        if rating_key and not nfo_hash:
            logging.info("[INFO] Pending NFO apply (ratingKey exists, missing NFO hash): %s", str_path)
            return True

        plex_item = find_plex_item(ctx, str_path)
        if plex_item:
            update_cache(ctx, str_path, rating_key=plex_item.ratingKey)
            logging.info("[INFO] Plex item found and cached: %s (ratingKey=%s)",
                         str_path, plex_item.ratingKey)
        else:
            update_cache(ctx, str_path, rating_key=None)
            logging.info("[INFO] File added to cache (no ratingKey found): %s", str_path)
        return True
    except Exception as exc:
        logging.warning("[WARN] Error while processing %s: %s", str_path, exc)
        return False


def run_processing(ctx, base_dirs):
    scan_and_update_cache(ctx, base_dirs)
    video_files = [
        path for path in ctx.cache
        if Path(path).suffix.lower() in VIDEO_EXTS
    ]
    nfo_files = scan_nfo_files(base_dirs)
    logging.info("[MAIN] %d video files to process.", len(video_files))
    logging.info("[MAIN] %d NFO files to process.", len(nfo_files))

    with ThreadPoolExecutor(max_workers=ctx.threads) as executor:
        nfo_futures = [
            executor.submit(process_nfo, ctx, nfo) for nfo in nfo_files
        ]
        video_futures = {
            executor.submit(process_file, ctx, path): path for path in video_files
        }
        for future in as_completed(video_futures):
            try:
                future.result()
            except Exception as exc:
                logging.error("[MAIN] Failed: %s - %s", video_futures[future], exc)
        for future in nfo_futures:
            try:
                future.result()
            except Exception as exc:
                logging.error("[MAIN] NFO failed: %s", exc)

    save_cache(ctx)
    logging.info("[CACHE] Final cache saved successfully, %d entries", len(ctx.cache))
