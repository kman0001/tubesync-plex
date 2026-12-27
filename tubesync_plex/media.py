import hashlib
import json
import logging
import os
import subprocess
import time
from pathlib import Path

import lxml.etree as ET

from tubesync_plex.cache import update_cache
from tubesync_plex.context import VIDEO_EXTS
from tubesync_plex.plex import find_plex_item


LANG_MAP = {
    "eng": "en", "jpn": "ja", "kor": "ko", "fre": "fr", "fra": "fr",
    "spa": "es", "ger": "de", "deu": "de", "ita": "it", "chi": "zh",
    "und": "und",
}

deleted_nfo_set = set()
nfo_lock = __import__("threading").Lock()


def map_lang(code):
    return LANG_MAP.get(code.lower(), "und")


def compute_nfo_hash(nfo_path, detail=False):
    try:
        with open(nfo_path, "rb") as f:
            value = hashlib.md5(f.read()).hexdigest()
        if detail:
            logging.debug("[NFO] compute_nfo_hash: %s -> %s", nfo_path, value)
        return value
    except Exception as exc:
        logging.error("[NFO] Failed to compute NFO hash: %s - %s", nfo_path, exc)
        return None


def safe_edit(ep, title=None, summary=None, aired=None):
    try:
        kwargs = {}
        if title is not None:
            kwargs["title.value"] = title
            kwargs["title.locked"] = 1
        if summary is not None:
            kwargs["summary.value"] = summary
            kwargs["summary.locked"] = 1
        if aired is not None:
            kwargs["originallyAvailableAt.value"] = aired
            kwargs["originallyAvailableAt.locked"] = 1
        if kwargs:
            ep.edit(**kwargs)
            ep.reload()
        return True
    except Exception as exc:
        logging.error("[SAFE_EDIT] Failed to edit item: %s", exc, exc_info=True)
        return False


def apply_nfo(ctx, ep, file_path):
    nfo_path = Path(file_path).with_suffix(".nfo")
    if not nfo_path.exists() or nfo_path.stat().st_size == 0:
        return False

    try:
        tree = ET.parse(str(nfo_path), parser=ET.XMLParser(recover=True))
        root = tree.getroot()
        title = root.findtext("title", "").strip() or None
        plot = root.findtext("plot", "").strip() or None
        aired = root.findtext("aired", "").strip() or None
        title_sort = root.findtext("titleSort", "").strip() or title

        if ctx.detail:
            logging.debug("[-] Applying NFO: %s -> %s", file_path, title)
        if not safe_edit(ep, title=title, summary=plot, aired=aired):
            return False

        if title_sort:
            try:
                ep.editSortTitle(title_sort, locked=True)
            except Exception:
                ep.edit(**{"titleSort.value": title_sort, "titleSort.locked": 1})
            ep.reload()
        return True
    except Exception as exc:
        logging.error("[!] Error applying NFO %s: %s", nfo_path, exc, exc_info=True)
        return False


def process_nfo(ctx, file_path):
    p = Path(file_path)
    if p.suffix.lower() == ".nfo":
        nfo_path = p
        video_path = p.with_suffix("")
        if not video_path.exists():
            for ext in VIDEO_EXTS:
                candidate = p.with_suffix(ext)
                if candidate.exists():
                    video_path = candidate
                    break
    else:
        video_path = p
        nfo_path = p.with_suffix(".nfo")

    if not nfo_path.exists() or nfo_path.stat().st_size == 0:
        return False

    video_path = video_path.resolve()
    str_video_path = str(video_path)
    nfo_hash = compute_nfo_hash(nfo_path, ctx.detail)
    if nfo_hash is None:
        return False

    cached = ctx.cache.get(str_video_path, {})
    cached_hash = cached.get("nfo_hash")
    if cached_hash == nfo_hash and not ctx.always_apply_nfo:
        logging.info("[CACHE] Skipping already applied NFO: %s", str_video_path)
        if ctx.delete_nfo_after_apply:
            with nfo_lock:
                if nfo_path not in deleted_nfo_set:
                    try:
                        nfo_path.unlink()
                    except Exception as exc:
                        logging.warning("[WARN] Failed to delete NFO %s: %s", nfo_path, exc)
                    deleted_nfo_set.add(nfo_path)
        return True

    plex_item = None
    rating_key = cached.get("ratingKey")
    if rating_key:
        try:
            plex_item = ctx.plex.fetchItem(rating_key)
        except Exception:
            plex_item = None
    if not plex_item:
        plex_item = find_plex_item(ctx, str_video_path)
        if plex_item:
            update_cache(ctx, str_video_path, rating_key=plex_item.ratingKey)
        else:
            logging.warning("[WARN] Plex item not found for %s", str_video_path)
            return False

    if apply_nfo(ctx, plex_item, str_video_path):
        update_cache(ctx, str_video_path, rating_key=plex_item.ratingKey, nfo_hash=nfo_hash)
        if ctx.delete_nfo_after_apply:
            with nfo_lock:
                if nfo_path not in deleted_nfo_set:
                    try:
                        nfo_path.unlink()
                    except Exception as exc:
                        logging.warning("[WARN] Failed to delete NFO %s: %s", nfo_path, exc)
                    deleted_nfo_set.add(nfo_path)
        return True
    return False


def extract_subtitles(ctx, video_path):
    base, _ = os.path.splitext(video_path)
    srt_files = []
    ffprobe = ctx.base_dir / "venv" / "bin" / "ffprobe"
    ffmpeg = ctx.base_dir / "venv" / "bin" / "ffmpeg"
    try:
        result = subprocess.run(
            [str(ffprobe), "-v", "error", "-select_streams", "s",
             "-show_entries", "stream=index:stream_tags=language,codec_name",
             "-of", "json", video_path],
            capture_output=True, text=True, check=True,
        )
        streams = json.loads(result.stdout).get("streams", [])
        for stream in streams:
            idx = stream.get("index")
            codec = stream.get("codec_name", "")
            if codec.lower() in ["pgs", "dvdsub", "hdmv_pgs", "vobsub"]:
                logging.warning("Skipping unsupported subtitle codec %s in %s", codec, video_path)
                continue
            lang = map_lang(stream.get("tags", {}).get("language", "und"))
            srt = f"{base}.{lang}.srt"
            if os.path.exists(srt):
                continue
            subprocess.run(
                [str(ffmpeg), "-y", "-i", video_path, "-map", f"0:s:{idx}", srt],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True,
            )
            srt_files.append((srt, lang))
    except Exception as exc:
        logging.error("[ERROR] Subtitle extraction failed: %s - %s", video_path, exc)
    return srt_files


def upload_subtitles(ctx, ep, srt_files):
    for srt, lang in srt_files:
        retries = 3
        while retries > 0:
            try:
                with ctx.api_semaphore:
                    if hasattr(ep, "uploadSubtitles"):
                        ep.uploadSubtitles(srt, language=lang)
                    elif hasattr(ep, "addSubtitles"):
                        ep.addSubtitles(srt, language=lang)
                    else:
                        raise AttributeError("Plex item has no subtitle upload method")
                    time.sleep(ctx.request_delay)
                break
            except Exception as exc:
                retries -= 1
                logging.error("[ERROR] Subtitle upload failed: %s - %s, retries left: %d",
                              srt, exc, retries)
