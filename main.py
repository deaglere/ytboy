import argparse
import random
import re
import tempfile
from pathlib import Path

# Imports are done inside helpers so we can emit clear errors for mis-installed packages.
def _load_video_tooling():
    try:
        from pytube import YouTube
    except ImportError as exc:
        raise SystemExit("Missing pytube. Install with: pip install pytube") from exc

    # MoviePy import layout changed across versions; try both paths.
    try:
        import moviepy.editor as mpy  # preferred explicit path
    except ImportError:
        try:
            from moviepy import editor as mpy  # legacy fallback
        except ImportError as exc:
            raise SystemExit(
                "Missing moviepy editor module. Reinstall with: pip install --force-reinstall 'moviepy<3'"
            ) from exc

    try:
        import moviepy.video.fx as vfx
        import moviepy.audio.fx as afx
    except ImportError as exc:
        raise SystemExit(
            "MoviePy FX modules missing. Reinstall with: pip install --force-reinstall 'moviepy<3'"
        ) from exc

    return YouTube, mpy, vfx, afx


def slugify(value: str) -> str:
    """
    Convert text to a filesystem-safe slug.
    """
    value = re.sub(r"[^\w\s-]", "", value, flags=re.UNICODE).strip().lower()
    return re.sub(r"[-\s]+", "-", value)


def download_video(url: str, dest_dir: Path) -> Path:
    """
    Download the best progressive MP4 stream from YouTube.
    """
    YouTube, _, _, _ = _load_video_tooling()
    dest_dir.mkdir(parents=True, exist_ok=True)
    yt = YouTube(url)
    stream = (
        yt.streams.filter(progressive=True, file_extension="mp4")
        .order_by("resolution")
        .desc()
        .first()
    )
    if not stream:
        raise RuntimeError("No progressive MP4 streams available for this video.")

    filename = f"{slugify(yt.title) or 'video'}.mp4"
    output_path = stream.download(output_path=dest_dir, filename=filename)
    return Path(output_path)


def choose_start_time(duration: float, segment_length: float, start: float | None, seed: int | None) -> float:
    """
    Choose a start time that fits within the clip duration.
    """
    if start is not None:
        return max(0.0, min(start, max(0.0, duration - segment_length)))

    if segment_length >= duration:
        return 0.0

    rng = random.Random(seed)
    return rng.uniform(0, duration - segment_length)


def edit_video(
    source: Path,
    destination: Path,
    *,
    segment_length: float,
    speed: float,
    flip: bool,
    contrast: float,
    color_shift: float,
    volume: float,
    start_time: float | None,
    seed: int | None,
    bitrate: str,
) -> None:
    """
    Apply light transformations to reduce copyright matches and export.
    """
    _, mpy, vfx, afx = _load_video_tooling()
    destination.parent.mkdir(parents=True, exist_ok=True)

    with mpy.VideoFileClip(str(source)) as clip:
        start = choose_start_time(clip.duration, segment_length, start_time, seed)
        end = min(clip.duration, start + segment_length)

        edited = clip.subclip(start, end)
        edited = edited.fx(vfx.speedx, speed)

        if flip:
            edited = edited.fx(vfx.mirror_x)

        # Subtle visual tweaks
        if contrast != 1.0:
            edited = edited.fx(vfx.lum_contrast, contrast=contrast)
        if color_shift != 1.0:
            edited = edited.fx(vfx.colorx, color_shift)

        # Add a soft translucent band at the bottom as a lightweight watermark.
        overlay_height = int(max(1, edited.h * 0.12))
        overlay = mpy.ColorClip(size=(edited.w, overlay_height), color=(10, 10, 10))
        overlay = overlay.set_duration(edited.duration).set_opacity(0.08)
        overlay = overlay.set_position(("center", "bottom"))
        edited = mpy.CompositeVideoClip([edited, overlay])

        if edited.audio:
            audio = edited.audio.fx(afx.volumex, volume)
            audio = audio.fx(afx.audio_fadein, 0.6).fx(afx.audio_fadeout, 0.6)
            edited = edited.set_audio(audio)

        temp_audio = destination.with_suffix(".temp-audio.m4a")
        edited.write_videofile(
            str(destination),
            codec="libx264",
            audio_codec="aac",
            bitrate=bitrate,
            temp_audiofile=str(temp_audio),
            remove_temp=True,
            threads=4,
            preset="medium",
        )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Download a YouTube video and lightly edit it to reduce copyright matches."
    )
    parser.add_argument("url", help="YouTube video URL to download")
    parser.add_argument(
        "--segment",
        type=float,
        default=120,
        help="Segment length in seconds to keep (defaults to 120s).",
    )
    parser.add_argument(
        "--speed",
        type=float,
        default=1.03,
        help="Playback speed multiplier (applies to audio and video).",
    )
    parser.add_argument(
        "--flip",
        action="store_true",
        help="Mirror the video horizontally.",
    )
    parser.add_argument(
        "--contrast",
        type=float,
        default=1.05,
        help="Contrast multiplier (1.0 to disable).",
    )
    parser.add_argument(
        "--color",
        type=float,
        default=0.98,
        help="Color multiplier (1.0 to disable).",
    )
    parser.add_argument(
        "--volume",
        type=float,
        default=0.97,
        help="Audio volume multiplier (1.0 leaves unchanged).",
    )
    parser.add_argument(
        "--start",
        type=float,
        help="Optional manual start time in seconds. If omitted, a pseudo-random start is used.",
    )
    parser.add_argument(
        "--seed",
        type=int,
        help="Random seed for deterministic start selection.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("output"),
        help="Directory where the edited clip will be saved.",
    )
    parser.add_argument(
        "--bitrate",
        type=str,
        default="3500k",
        help="Target video bitrate for the output file.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_dir_path = Path(tmp_dir)
        print("Downloading video...")
        source_video = download_video(args.url, tmp_dir_path)

        output_name = f"{source_video.stem}-edited.mp4"
        output_path = args.output_dir / output_name

        print("Applying edits...")
        edit_video(
            source=source_video,
            destination=output_path,
            segment_length=args.segment,
            speed=args.speed,
            flip=args.flip,
            contrast=args.contrast,
            color_shift=args.color,
            volume=args.volume,
            start_time=args.start,
            seed=args.seed,
            bitrate=args.bitrate,
        )

        print(f"Done! Edited video saved to: {output_path}")


if __name__ == "__main__":
    main()
