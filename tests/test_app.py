import importlib
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

import downloader

ROOT = Path(__file__).resolve().parent.parent
URL = "https://example.invalid/watch?v=abc"


def build_cmd(audio_only=True, do_postprocess=False, output_path="/tmp/out", max_playlist=10,
              abort_on_long=False, progress_path="http://localhost:1"):
    cmd, _ = downloader.prepare_subprocess(URL, audio_only, output_path, max_playlist,
                                           abort_on_long, do_postprocess, progress_path)
    return cmd


def value_after(cmd, flag):
    return cmd[cmd.index(flag) + 1]


def test_imports(isolated_home):
    for name in ("talelle_setup", "downloader", "SongDownloader"):
        importlib.import_module(name)
    assert (isolated_home / "TalelleApps").is_dir()


def test_locales_same_keys():
    keys = {p.name: set(json.loads(p.read_text(encoding="utf-8")))
            for p in (ROOT / "locales").glob("*.json") if p.name != "language_codes.json"}
    assert set(keys) == {"en.json", "he.json", "ru.json"}
    for name, found in keys.items():
        assert found == keys["en.json"], f"{name} differs from en.json"


def test_prepare_subprocess_audio_only():
    cmd = build_cmd(audio_only=True, max_playlist=7, progress_path="http://localhost:1234")
    assert cmd[0] == "yt-dlp"
    assert "-x" in cmd
    assert value_after(cmd, "--audio-format") == "mp3"
    assert value_after(cmd, "--playlist-items") == "1:7"
    assert "--no-simulate" in cmd
    assert "--format" not in cmd
    assert "ffmpeg:-progress http://localhost:1234" in cmd
    assert cmd.count(URL) == 1


def test_prepare_subprocess_video():
    cmd = build_cmd(audio_only=False, do_postprocess=True)
    assert "-x" not in cmd
    assert value_after(cmd, "--format") == "mp4"
    assert value_after(cmd, "--format-sort") == "codec:h265"
    assert value_after(cmd, "--use-postprocessor") == "FFmpegCopyStream"
    assert "CopyStream: -c:a aac -c:v libx265 -tag:v hvc1" in cmd

    plain = build_cmd(audio_only=False, do_postprocess=False)
    assert "--use-postprocessor" not in plain
    assert not any(a.startswith("ffmpeg:-progress") for a in plain)


def render_print_template(template):
    """Fill yt-dlp's %(field|default)fmt placeholders with sample numbers."""
    return re.sub(r"%\([^)]*\)[dfs]", lambda m: "12.500000" if m.group(0).endswith("f") else "3", template)


def test_parse_yt_dlp_output():
    progress = []
    listener = downloader.ListenerThread(None, None, lambda *args: progress.append(args))

    info_line = render_print_template(value_after(build_cmd(max_playlist=10, abort_on_long=False), "--print"))
    assert info_line == ("duration:12.500000, current:3, total:3, length:3, "
                         "max-playlist:10, abort-on-long:0")
    assert listener.parse_yt_dlp_data(info_line.encode()) is None
    assert (listener.final_duration, listener.current, listener.total, listener.length) == (12.5, 3, 3, 3)
    assert listener.get_count_str() == "3/3"

    listener.parse_yt_dlp_data(b"[download]  42.5% of    3.45MiB at    1.00MiB/s ETA 00:02")
    assert progress == [(42, "download", "3/3")]

    too_long = render_print_template(value_after(build_cmd(max_playlist=2, abort_on_long=True), "--print"))
    assert listener.parse_yt_dlp_data(too_long.encode()) == ("playlist_too_long", "2", "3")


def test_check_ffmpeg_missing(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    assert downloader.check_ffmpeg_available() is False


@pytest.mark.parametrize("kwargs", [
    dict(audio_only=True, do_postprocess=False),
    dict(audio_only=False, do_postprocess=False),
    dict(audio_only=False, do_postprocess=True),
], ids=["audio", "video", "video-postprocess"])
def test_yt_dlp_cli_accepts_our_flags(kwargs):
    cmd = build_cmd(**kwargs)
    cmd.remove(URL)
    # Without a URL yt-dlp parses every option, then stops with exit code 2 and
    # "You must provide at least one URL"; a renamed or removed flag fails
    # earlier with "no such option". No network is used.
    result = subprocess.run([sys.executable, "-m", "yt_dlp", "--ignore-config", *cmd[1:]],
                            capture_output=True, text=True, timeout=60)
    assert "no such option" not in result.stderr, result.stderr
    assert "You must provide at least one URL" in result.stderr, result.stderr
    assert result.returncode == 2
