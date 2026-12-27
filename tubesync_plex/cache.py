import json
import logging


def save_cache(ctx):
    with ctx.cache_lock:
        if ctx.cache_modified:
            ctx.cache_file.parent.mkdir(parents=True, exist_ok=True)
            with ctx.cache_file.open("w", encoding="utf-8") as f:
                json.dump(ctx.cache, f, indent=2, ensure_ascii=False)
            logging.info("[CACHE] Saved to %s, %d entries", ctx.cache_file, len(ctx.cache))
            ctx.cache_modified = False


def update_cache(ctx, video_path, rating_key=None, nfo_hash=None):
    path = str(video_path)
    with ctx.cache_lock:
        current = ctx.cache.get(path, {})
        if rating_key is not None:
            current["ratingKey"] = rating_key
        if nfo_hash is not None:
            current["nfo_hash"] = nfo_hash
        ctx.cache[path] = current
        ctx.cache_modified = True
        if ctx.detail:
            logging.debug("[CACHE] update_cache: %s => %s", path, current)


def remove_from_cache(ctx, video_path):
    path = str(video_path)
    with ctx.cache_lock:
        if path in ctx.cache:
            ctx.cache.pop(path, None)
            ctx.cache_modified = True
