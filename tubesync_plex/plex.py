import os


def find_plex_item(ctx, abs_path):
    abs_path = os.path.abspath(abs_path)
    for lib_id in ctx.config.get("PLEX_LIBRARY_IDS", []):
        try:
            section = ctx.plex.library.sectionByID(lib_id)
        except Exception:
            continue

        section_type = getattr(section, "TYPE", None) or getattr(section, "type", "")
        section_type = str(section_type).lower()
        if section_type == "show":
            results = section.search(libtype="episode")
        elif section_type in ("movie", "video"):
            results = section.search(libtype="movie")
        else:
            results = section.search()

        for item in results:
            try:
                parts_iter = item.iterParts()
            except Exception:
                parts_iter = getattr(item, "parts", []) or []
            for part in parts_iter:
                try:
                    if os.path.abspath(part.file) == abs_path:
                        return item
                except Exception:
                    continue
    return None
