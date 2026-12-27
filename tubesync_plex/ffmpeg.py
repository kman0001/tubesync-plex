import os
import platform
import shutil
import logging
from pathlib import Path

import requests


def setup_ffmpeg(ctx):
    arch = os.environ.get("TARGETARCH") or platform.machine()
    aliases = {
        "amd64": "amd64", "x86_64": "amd64", "x64": "amd64",
        "arm64": "arm64", "aarch64": "arm64",
    }
    arch = aliases.get(arch.lower())
    if arch is None:
        logging.error("Unsupported FFmpeg architecture: %s",
                      os.environ.get("TARGETARCH") or platform.machine())
        return

    venndir = ctx.base_dir / "venv"
    ffmpeg_bin = venndir / "bin" / "ffmpeg"
    ffprobe_bin = venndir / "bin" / "ffprobe"
    version_file = ctx.base_dir / ".ffmpeg_version"
    base_url = f"https://raw.githubusercontent.com/kman0001/tubesync-plex/main/ffmpeg/{arch}"

    tmp_dir = Path("/tmp/ffmpeg_dl")
    tmp_dir.mkdir(parents=True, exist_ok=True)
    try:
        response = requests.get(f"{base_url}/version.txt", timeout=10)
        response.raise_for_status()
        remote_version = response.text.strip()
    except Exception as exc:
        logging.warning("Failed to fetch FFmpeg version info: %s", exc)
        return

    local_version = version_file.read_text().strip() if version_file.exists() else None
    if ffmpeg_bin.exists() and ffprobe_bin.exists() and local_version == remote_version:
        logging.info("FFmpeg already up-to-date (%s)", local_version)
        return

    for target in (ffmpeg_bin, ffprobe_bin):
        if target.exists():
            target.unlink()

    downloaded = []
    for name in ("ffmpeg", "ffprobe"):
        target = tmp_dir / name
        try:
            response = requests.get(f"{base_url}/{name}", stream=True, timeout=60)
            response.raise_for_status()
            with target.open("wb") as f:
                for chunk in response.iter_content(chunk_size=8192):
                    f.write(chunk)
            downloaded.append(target)
        except Exception as exc:
            logging.error("Failed to download %s: %s", name, exc)
            shutil.rmtree(tmp_dir, ignore_errors=True)
            return

    try:
        shutil.move(str(tmp_dir / "ffmpeg"), ffmpeg_bin)
        shutil.move(str(tmp_dir / "ffprobe"), ffprobe_bin)
        os.chmod(ffmpeg_bin, 0o755)
        os.chmod(ffprobe_bin, 0o755)
        version_file.write_text(remote_version)
        logging.info("FFmpeg installed/updated successfully")
    except Exception as exc:
        logging.error("FFmpeg move/install failed: %s", exc)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
