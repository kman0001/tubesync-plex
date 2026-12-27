import logging
import os
import threading
import time
from pathlib import Path

from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler

from tubesync_plex.cache import remove_from_cache, save_cache
from tubesync_plex.context import VIDEO_EXTS
from tubesync_plex.media import process_nfo
from tubesync_plex.scanner import process_file
from tubesync_plex.plex import find_plex_item
from tubesync_plex.cache import update_cache


class MediaFileHandler(FileSystemEventHandler):
    MAX_NFO_RETRY = 5
    MAX_RETRY_DELAY = 600

    def __init__(self, ctx, nfo_wait=30, video_wait=5, debounce_delay=1.0):
        super().__init__()
        self.ctx = ctx
        self.nfo_wait = nfo_wait
        self.video_wait = video_wait
        self.debounce_delay = debounce_delay
        self.retry_queue = {}
        self.last_event_time = {}

    def _debounce(self, path):
        now = time.time()
        last_time = self.last_event_time.get(path, 0)
        if now - last_time < self.debounce_delay:
            return False
        self.last_event_time[path] = now
        return True

    def _enqueue_retry(self, path, delay, retry_count=0, is_nfo=False):
        self.retry_queue[path] = (time.time() + delay, delay, retry_count, is_nfo)

    def process_retry_queue(self):
        now = time.time()
        ready = [path for path, (run_at, _, _, _) in self.retry_queue.items() if run_at <= now]
        for path in ready:
            _, delay, retry_count, is_nfo = self.retry_queue.pop(path)
            p = Path(path)
            if not p.exists():
                if p.suffix.lower() in VIDEO_EXTS:
                    remove_from_cache(self.ctx, path)
                continue

            ext = p.suffix.lower()
            if p.is_dir():
                for child in p.rglob("*"):
                    if not child.is_file():
                        continue
                    child_ext = child.suffix.lower()
                    if child_ext in VIDEO_EXTS:
                        self._enqueue_retry(str(child.resolve()), self.video_wait)
                    elif child_ext == ".nfo":
                        self._enqueue_retry(str(child.resolve()), self.nfo_wait, is_nfo=True)
                continue

            if ext in VIDEO_EXTS:
                success = process_file(self.ctx, str(p.resolve()))
            elif ext == ".nfo":
                success = process_nfo(self.ctx, str(p.resolve()))
            else:
                continue

            if not success:
                if is_nfo and retry_count + 1 >= self.MAX_NFO_RETRY:
                    logging.warning("[WATCHDOG] Max retries reached for NFO: %s", path)
                    continue
                new_delay = min(delay * 2, self.MAX_RETRY_DELAY)
                self._enqueue_retry(path, new_delay, retry_count + 1, is_nfo)
                logging.warning("[WATCHDOG] Retry scheduled for %s in %ss", path, new_delay)

        if self.ctx.cache_modified:
            save_cache(self.ctx)

    def on_created(self, event):
        self._handle_created(event.src_path)

    def on_deleted(self, event):
        self._handle_deleted(event.src_path)

    def on_moved(self, event):
        self._handle_deleted(event.src_path)
        if getattr(event, "dest_path", None):
            self._handle_created(event.dest_path)

    def _handle_deleted(self, abs_path):
        abs_path = str(Path(abs_path).resolve())
        if not self._debounce(abs_path):
            return
        keys = [
            key for key in self.ctx.cache
            if key == abs_path or key.startswith(f"{abs_path}/")
        ]
        for key in keys:
            remove_from_cache(self.ctx, key)

    def _handle_created(self, abs_path):
        abs_path = str(Path(abs_path).resolve())
        if not self._debounce(abs_path):
            return
        p = Path(abs_path)
        paths = [str(f.resolve()) for f in p.rglob("*") if f.is_file()] if p.is_dir() else [abs_path]
        for path in paths:
            ext = Path(path).suffix.lower()
            if ext in VIDEO_EXTS:
                self._enqueue_retry(path, self.video_wait)
            elif ext == ".nfo":
                self._enqueue_retry(path, self.nfo_wait, is_nfo=True)


def repair_missing_ratingkeys(ctx):
    missing = [
        path for path, data in ctx.cache.items()
        if data is not None and not data.get("ratingKey") and Path(path).exists()
    ]
    if not missing:
        return
    repaired = 0
    for path in missing:
        try:
            plex_item = find_plex_item(ctx, path)
            if plex_item:
                update_cache(ctx, path, rating_key=plex_item.ratingKey)
                repaired += 1
        except Exception as exc:
            logging.warning("[CACHE] Failed to repair %s: %s", path, exc)
    if repaired:
        save_cache(ctx)
        logging.info("[CACHE] RatingKey repair completed - %d entries updated.", repaired)


def schedule_cache_repair(ctx, interval=300):
    repair_missing_ratingkeys(ctx)
    timer = threading.Timer(interval, schedule_cache_repair, args=(ctx, interval))
    timer.daemon = True
    timer.start()
    return timer


def start_watchdog(ctx, base_dirs):
    observer = Observer()
    handler = MediaFileHandler(
        ctx,
        debounce_delay=ctx.watch_debounce_delay,
    )
    for directory in base_dirs:
        if os.path.isdir(directory):
            observer.schedule(handler, directory, recursive=True)
            logging.info("[WATCHDOG] Monitoring started for: %s", directory)
        else:
            logging.warning("[WATCHDOG] Directory not found, skipping: %s", directory)

    try:
        observer.start()
    except RuntimeError:
        logging.error("[WATCHDOG] No valid directories to watch.")

    schedule_cache_repair(ctx, 300)

    try:
        while True:
            try:
                handler.process_retry_queue()
            except Exception as exc:
                logging.error("[WATCHDOG] process_retry_queue failed: %s", exc, exc_info=True)
            time.sleep(1)
    except KeyboardInterrupt:
        logging.info("[WATCHDOG] Stopping observer")
        observer.stop()
        observer.join()
