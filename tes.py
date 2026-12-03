"""Uji input stream FFmpeg.

Preview lokal:
    python tes.py "rtmp://HOST/live/camera"

Publish ulang ke RTMP:
    python tes.py "rtmp://HOST/live/camera" --mode publish --target "rtmp://HOST/live/test"
"""
import argparse
import os
import shutil
import subprocess
import sys


def parse_args():
    parser = argparse.ArgumentParser(description="Uji pemutaran link CCTV memakai pipeline FFmpeg dashboard.")
    parser.add_argument("input_url", help="URL input, misalnya rtmp://host/live/camera")
    parser.add_argument(
        "--mode",
        choices=("preview", "publish"),
        default="preview",
        help="preview menampilkan video lokal; publish mengirim ke RTMP target",
    )
    parser.add_argument(
        "--target",
        default=os.environ.get("DASHBOARD_RTMP_URL") or os.environ.get("RTMP_TARGET", ""),
        help="URL RTMP tujuan saat --mode publish (default dari DASHBOARD_RTMP_URL)",
    )
    return parser.parse_args()


def run():
    args = parse_args()
    required_tools = ["ffmpeg"]
    if args.mode == "preview":
        required_tools.append("ffplay")
    missing_tools = [tool for tool in required_tools if shutil.which(tool) is None]
    if missing_tools:
        print("Program tidak ditemukan di PATH: " + ", ".join(missing_tools), file=sys.stderr)
        return 2
    if args.mode == "publish" and not args.target:
        print("Mode publish membutuhkan --target atau DASHBOARD_RTMP_URL.", file=sys.stderr)
        return 2

    from ffmpeg_controller import (
        ENCODER,
        FPS,
        _build_publisher_cmd,
        _build_source_cmd,
    )

    source_cmd = _build_source_cmd(args.input_url, 0, ENCODER, FPS)
    if args.mode == "preview":
        consumer_cmd = ["ffplay", "-hide_banner", "-loglevel", "warning", "-i", "pipe:0"]
    else:
        consumer_cmd = _build_publisher_cmd(args.target)

    source = None
    consumer = None
    try:
        source = subprocess.Popen(source_cmd, stdout=subprocess.PIPE)
        consumer = subprocess.Popen(consumer_cmd, stdin=source.stdout)
        source.stdout.close()
        print(f"Menguji input: {args.input_url}", flush=True)
        if args.mode == "publish":
            print(f"Tujuan RTMP: {args.target}", flush=True)
        consumer_code = consumer.wait()
        if source.poll() is None:
            source.terminate()
        source_code = source.wait()
        if consumer_code != 0:
            print(f"Consumer FFmpeg/ffplay berhenti dengan kode {consumer_code}.", file=sys.stderr)
            return consumer_code
        if source_code not in (0, -15):
            print(f"Source FFmpeg berhenti dengan kode {source_code}.", file=sys.stderr)
            return source_code
        return 0
    except KeyboardInterrupt:
        print("\nTes dihentikan.", flush=True)
        return 130
    except OSError as exc:
        print(f"Gagal menjalankan pipeline FFmpeg: {exc}", file=sys.stderr)
        return 1
    finally:
        for process in (consumer, source):
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


if __name__ == "__main__":
    raise SystemExit(run())