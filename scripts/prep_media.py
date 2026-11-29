#!/usr/bin/env python3
"""Turn videos and animated GIFs into MP4s that play in every browser and fit Notion's 5 MB upload limit.

    python3 scripts/prep_media.py IMG_4357.MOV clip.gif -o out/    # -> out/IMG_4357.mp4, out/clip.mp4

upload_to_notion.py photos calls this itself, so usually there's no need to run it by hand.

- Videos (.mov, .mp4, .m4v, .webm, .avi, .mkv): re-encoded as H.264 + AAC MP4, at most 1280 px on the long side.
  iPhone HDR footage (HLG or PQ, 10-bit BT.2020) is tone-mapped to normal range; without that it comes out grey
  and washed out. The phone's rotation is kept. Quality steps down, then size, until the file fits.
- Animated GIFs become a silent looping MP4 (several times smaller and sharper; the site loops it like a GIF).
  A GIF with one frame is just a still image and is left alone.

Needs ffmpeg: either on the PATH, or `pip install --user imageio-ffmpeg` (a bundled copy). Local only: the site's
GitHub Action never converts anything.
"""
import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

VIDEO_EXTS = {".mov", ".mp4", ".m4v", ".webm", ".avi", ".mkv", ".3gp"}
MAX_BYTES = 5 * 1024 * 1024 - 64 * 1024  # Notion's limit, with a little room
LONG_SIDE = 1280
# (crf, long side): tried in order until the file is small enough
STEPS = [(23, LONG_SIDE), (26, LONG_SIDE), (29, LONG_SIDE), (29, 960), (31, 720), (33, 540)]

# HDR (HLG / PQ, BT.2020) -> normal-range BT.709, with "mobius" tone mapping (natural colours, keeps highlights).
TONEMAP = ("zscale=tin={tin}:min=bt2020nc:pin=bt2020:rin=tv:t=linear:npl=100,format=gbrpf32le,"
           "zscale=p=bt709,tonemap=mobius:desat=0,zscale=t=bt709:m=bt709:r=tv")


def ffmpeg():
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError:
        sys.exit("ffmpeg is needed to convert videos: pip install --user imageio-ffmpeg (or install ffmpeg)")


def is_video(path):
    return Path(path).suffix.lower() in VIDEO_EXTS


def is_animated_gif(path):
    if Path(path).suffix.lower() != ".gif":
        return False
    from PIL import Image
    with Image.open(path) as im:
        return getattr(im, "n_frames", 1) > 1


def needs_converting(path):
    return is_video(path) or is_animated_gif(path)


def probe(path):
    """-> (transfer, has_audio) from ffmpeg's description of the file's streams."""
    info = subprocess.run([ffmpeg(), "-hide_banner", "-i", str(path)], capture_output=True, text=True).stderr
    video = next((line for line in info.splitlines() if "Video:" in line), "")
    transfer = "hlg" if "arib-std-b67" in video else "pq" if "smpte2084" in video else None
    return transfer, bool(re.search(r"Stream #.*Audio: (aac|mp3|opus|vorbis|pcm|alac)", info))


def to_mp4(src, dst=None, max_bytes=MAX_BYTES):
    """Convert one video or animated GIF to an MP4 (default: next to it in a temp folder). -> the MP4's Path."""
    src = Path(src)
    dst = Path(dst) if dst else Path(tempfile.mkdtemp(prefix="media-")) / (src.stem + ".mp4")
    gif = src.suffix.lower() == ".gif"
    transfer, audio = (None, False) if gif else probe(src)
    for crf, side in STEPS:
        # Fit the long side, keep even dimensions (H.264 needs them), never upscale.
        scale = (f"scale='if(gte(iw,ih),min({side},iw),-2)':'if(gte(iw,ih),-2,min({side},ih))'"
                 f":flags=lanczos,scale=trunc(iw/2)*2:trunc(ih/2)*2")
        vf = ",".join(x for x in (TONEMAP.format(tin="arib-std-b67" if transfer == "hlg" else "smpte2084")
                                  if transfer else "", scale, "format=yuv420p") if x)
        cmd = [ffmpeg(), "-v", "error", "-y", "-i", str(src), "-map", "0:v:0"]
        cmd += ["-map", "0:a:0", "-c:a", "aac", "-b:a", "96k"] if audio else ["-an"]
        cmd += ["-vf", vf, "-c:v", "libx264", "-preset", "slow", "-crf", str(crf), "-profile:v", "high",
                "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
                "-movflags", "+faststart", str(dst)]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode:
            sys.exit(f"couldn't convert {src.name}: {res.stderr.strip()[-500:]}")
        if dst.stat().st_size <= max_bytes:
            return dst
    sys.exit(f"{src.name} is still over {max_bytes // 1024 // 1024} MB at low quality: trim it shorter first")


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("files", nargs="+")
    p.add_argument("-o", "--out", default=".", help="folder for the MP4s (default: here)")
    a = p.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for f in a.files:
        if not needs_converting(f):
            print(f"{f}: not a video or an animated GIF, skipped" +
                  (" (a GIF with a single frame is a still image)" if f.lower().endswith(".gif") else ""))
            continue
        mp4 = to_mp4(f, out / (Path(f).stem + ".mp4"))
        print(f"{f} -> {mp4} ({mp4.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
