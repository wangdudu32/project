#!/usr/bin/env python3
"""Resolve a Tencent episode to an alternate source and save a checked MP4."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import subprocess
import sys
import time
import unicodedata
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit

import av
import imageio_ffmpeg
import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from yt_dlp import YoutubeDL
from yt_dlp.extractor.tencent import VQQVideoIE

BASE = Path(__file__).resolve().parent
CACHE = BASE / ".cache" / "txvideo"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"
CN = "零一二三四五六七八九"


class SourceError(Exception):
    pass


@dataclass
class Episode:
    input_url: str
    video_id: str
    title: str
    season: int | None
    episode: int
    duration: float


@dataclass
class Source:
    provider: str
    title: str
    page_url: str
    referer: str
    media_url: str


def emit(message: str) -> None:
    print(message, flush=True)


def clean(value: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKC", value)
                   if not c.isspace() and unicodedata.category(c) != "Cf")


def chinese_number(value: str) -> int:
    if value.isdecimal():
        return int(value)
    if value == "两":
        return 2
    if "十" in value:
        left, right = value.split("十", 1)
        return (CN.index(left) if left else 1) * 10 + (CN.index(right) if right else 0)
    if len(value) == 1 and value in CN:
        return CN.index(value)
    raise SourceError(f"无法识别数字：{value}")


def season_number(value: str) -> int | None:
    m = re.search(r"第([0-9一二三四五六七八九十两]+)季", clean(value))
    return chinese_number(m[1]) if m else None


def season_label(number: int) -> str:
    return f"第{CN[number] if 0 < number < 10 else str(number)}季"


def parse_episode_title(title: str) -> tuple[str, int | None, int]:
    title = clean(title)
    m = re.search(r"(?:[_\-]|第)(\d{1,4})(?:集|话)?$", title)
    if not m:
        # A subtitle after 第09集 is fine; never guess from arbitrary digits.
        m = re.search(r"第(\d{1,4})(?:集|话)", title)
    if not m or int(m[1]) <= 0:
        raise SourceError("无法可靠识别集数，请用 --title、--episode 和 --expected-duration 指定。")
    series = title[:m.start()]
    season = season_number(series)
    series = re.sub(r"第[0-9一二三四五六七八九十两]+季", "", series).strip("_-：:")
    if not series:
        raise SourceError("播放接口未提供剧名，请通过 --title 指定。")
    return series, season, int(m[1])


def safe_name(value: str) -> str:
    value = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", value).strip(" .")
    if value in {"", ".", ".."}:
        raise SourceError("文件名为空或无效。")
    return value[:160]


def atomic_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    tmp.replace(path)


def resolve_tencent(args: argparse.Namespace) -> Episode:
    parsed = urlsplit(args.url)
    if parsed.hostname != "v.qq.com":
        raise SourceError("输入应为 v.qq.com 的具体单集播放页。")
    match = re.fullmatch(r"/x/(?:cover/(?P<cid>\w+)/|page/)(?P<vid>\w+)\.html", parsed.path)
    if not match:
        raise SourceError("请提供具体一集的腾讯播放链接，不是剧集首页。")
    canonical = urlunsplit(("https", "v.qq.com", parsed.path, "", ""))
    vid, cid = match.group("vid", "cid")
    cached = CACHE / "episodes" / f"{vid}.json"
    if args.title and args.episode and args.expected_duration:
        result = Episode(canonical, vid, clean(args.title), args.season,
                         args.episode, args.expected_duration)
    elif cached.exists() and not args.refresh:
        result = Episode(**json.loads(cached.read_text()))
    else:
        emit("读取腾讯剧名、集数和参考时长……")
        with YoutubeDL({"quiet": True, "cachedir": False, "socket_timeout": 20,
                        "retries": 1, "extractor_retries": 0}) as ydl:
            ie = VQQVideoIE(ydl)
            for attempt in range(3):
                try:
                    data = ie._get_video_api_response(canonical, vid, cid, "srt", "hls", "hd")
                    break
                except Exception:
                    if attempt == 2:
                        raise
                    emit(f"腾讯元数据请求失败，重试 {attempt + 1}/2……")
                    time.sleep(attempt + 1)
            ie._check_api_response(data)
        videos = data.get("vl", {}).get("vi", [])
        if not videos:
            raise SourceError("腾讯接口未返回视频信息，可手动指定剧名、集数和参考时长。")
        vi = videos[0]
        title, season, episode = parse_episode_title(vi.get("ti", ""))
        result = Episode(canonical, vid, title, season, episode, float(vi["td"]))
    for flag, attribute in [("title", "title"), ("season", "season"),
                             ("episode", "episode"), ("expected_duration", "duration")]:
        value = getattr(args, flag)
        if value is not None:
            setattr(result, attribute, value)
    if not math.isfinite(result.duration) or result.duration <= 0:
        raise SourceError("参考时长必须是大于零的有限数值。")
    atomic_json(cached, asdict(result))
    return result


class Web:
    def __init__(self):
        self.session = requests.Session()
        self.session.headers["User-Agent"] = UA
        retry = Retry(total=2, backoff_factor=0.5, allowed_methods={"GET"},
                      status_forcelist=[429, 500, 502, 503, 504])
        self.session.mount("https://", HTTPAdapter(max_retries=retry))
        self.session.mount("http://", HTTPAdapter(max_retries=retry))

    def text(self, url: str, referer: str | None = None) -> tuple[str, str]:
        if urlsplit(url).scheme not in {"https", "http"}:
            raise SourceError("只支持 HTTP/HTTPS 地址。")
        with self.session.get(url, headers={"Referer": referer} if referer else {},
                              timeout=(8, 20), stream=True) as response:
            response.raise_for_status()
            chunks, size = [], 0
            for chunk in response.iter_content(65536):
                size += len(chunk)
                if size > 8 * 1024 * 1024:
                    raise SourceError("页面或播放清单超过 8 MiB，停止解析。")
                chunks.append(chunk)
            return b"".join(chunks).decode("utf-8-sig"), response.url


def page_data(html: str) -> dict:
    node = BeautifulSoup(html, "html.parser").find("script", id="cz-page-data")
    if not node:
        raise SourceError("来源页面结构发生变化：找不到剧集数据。")
    return json.loads(node.get_text())["data"]


def match_catalog(rows: list[dict], episode: Episode) -> list[dict]:
    matched = []
    wanted = clean(episode.title)
    for row in rows:
        aliases = [row.get("title", ""), *row.get("alias", "").split("/")]
        valid = False
        for alias in aliases:
            normalized = clean(alias)
            season = season_number(normalized)
            base = re.sub(r"第[0-9一二三四五六七八九十两]+季", "", normalized)
            if base == wanted and (episode.season == season or
                                    (episode.season in {None, 1} and season is None)):
                valid = True
        if valid:
            matched.append(row)
    return matched


def resolve_changzhang(web: Web, target: Episode, source_page: str | None) -> Source:
    if source_page:
        if urlsplit(source_page).hostname != "changzhang.tv":
            raise SourceError("--source-page 当前支持 changzhang.tv 的剧集详情页；其他来源可用 --media-url。")
        detail_url = source_page
    else:
        query = requests.Request("GET", "https://changzhang.tv/",
                                 params={"wd": target.title}).prepare().url
        data = page_data(web.text(query)[0])
        rows = match_catalog(data.get("list", []), target)
        if not rows:
            raise SourceError("当前来源没有匹配到相同剧名和季度。可用 --source-page 指定详情页，或 --media-url 指定片源。")
        if len(rows) > 1:
            candidates = "\n".join(f"  {r['title']} ({r.get('year', '?')}): https://changzhang.tv/video/{r['id']}" for r in rows)
            raise SourceError("发现多个同名版本，请通过 --source-page 选择：\n" + candidates)
        detail_url = f"https://changzhang.tv/video/{rows[0]['id']}"
    html, detail_url = web.text(detail_url)
    data = page_data(html)
    if not match_catalog([data], target):
        raise SourceError("来源的剧名或季度与腾讯目标不匹配。")
    entries = [e for e in data.get("episodes", [])
               if re.fullmatch(rf"第0*{target.episode}集", clean(e.get("label", "")))]
    if len(entries) != 1:
        raise SourceError(f"来源未提供明确的第 {target.episode} 集。")
    soup = BeautifulSoup(html, "html.parser")
    site_meta = soup.find("meta", attrs={"name": "cz-site"})
    if not site_meta:
        raise SourceError("来源未提供播放器配置。")
    playback = json.loads(site_meta["content"])["playback_url"]
    player_url = f"{playback.rstrip('/')}/share/{data['id']}/{entries[0]['key']}"
    player_html, player_url = web.text(player_url, detail_url)
    # Read a JSON string literal; never execute JavaScript from the page.
    found = re.search(r'\bconst\s+url\s*=\s*("(?:\\.|[^"\\])*")\s*;', player_html)
    if not found:
        raise SourceError("播放器结构变化，未找到播放清单。")
    return Source("changzhang", clean(data["title"]), detail_url, player_url,
                  urljoin(player_url, json.loads(found[1])))


def check_duration(actual: float, expected: float, tolerance: float = 0.03) -> None:
    if (not math.isfinite(expected) or expected <= 0 or not math.isfinite(actual)
            or actual <= 0 or abs(actual - expected) > max(1, expected * tolerance)):
        raise SourceError(f"时长不匹配：片源 {actual:.2f} 秒，目标 {expected:.2f} 秒。拒绝作为完整正片下载。")


def inspect_playlist(web: Web, source: Source, target: Episode, quality: int) -> dict:
    url = source.media_url
    for _ in range(5):
        text, url = web.text(url, source.referer)
        if not text.lstrip().startswith("#EXTM3U"):
            raise SourceError("片源不是 HLS 播放清单。当前自动下载器只接受 m3u8。")
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if "#EXT-X-STREAM-INF:" in text:
            if re.search(r"^#EXT-X-MEDIA:.*TYPE=AUDIO", text, re.M):
                raise SourceError("当前版本不支持主清单中的独立音轨，请选择音视频合一的片源。")
            options = []
            for i, line in enumerate(lines[:-1]):
                if line.startswith("#EXT-X-STREAM-INF:") and not lines[i + 1].startswith("#"):
                    res = re.search(r"RESOLUTION=\d+x(\d+)", line)
                    bandwidth = re.search(r"(?:^|,)BANDWIDTH=(\d+)", line.split(":", 1)[1])
                    options.append((int(res[1]) if res else 0, int(bandwidth[1]) if bandwidth else 0,
                                    urljoin(url, lines[i + 1])))
            if not options:
                raise SourceError("主播放清单没有可识别的视频流。")
            eligible = [x for x in options if not quality or x[0] <= quality]
            if not eligible:
                raise SourceError("来源没有指定清晰度或更低清晰度。")
            url = max(eligible)[2]
            continue
        if "#EXT-X-ENDLIST" not in lines:
            raise SourceError("来源不是已经结束的点播清单，无法确认完整时长。")
        # This first version intentionally accepts only clear HLS streams.
        methods = re.findall(r"^#EXT-X-KEY:.*?METHOD=([^,\s]+)", text, re.M)
        if any(method != "NONE" for method in methods):
            raise SourceError("此来源的媒体加密不在当前下载器支持范围内，请更换片源。")
        durations = [float(v) for v in re.findall(r"^#EXTINF:([0-9.]+)", text, re.M)]
        uris = [urljoin(url, line) for line in lines if not line.startswith("#")]
        if not durations or len(durations) != len(uris):
            raise SourceError("分片数量与时长条目不一致。")
        duration = sum(durations)
        check_duration(duration, target.duration)
        fingerprint_data = [(urlsplit(u).path, d) for u, d in zip(uris, durations)]
        fingerprint = hashlib.sha256(json.dumps(fingerprint_data).encode()).hexdigest()
        return {"url": url, "duration": duration, "segments": len(durations),
                "fingerprint": fingerprint, "first_segment": uris[0]}
    raise SourceError("播放清单嵌套层数异常。")


def probe_file(path: Path) -> dict:
    with av.open(str(path)) as container:
        videos = list(container.streams.video)
        audios = list(container.streams.audio)
        if not videos or not audios or not container.duration:
            raise SourceError("文件缺少视频、音轨或有效时长。")
        return {"format": container.format.name, "duration": container.duration / av.time_base,
                "width": videos[0].width, "height": videos[0].height,
                "video_codec": videos[0].codec_context.name,
                "audio_codec": audios[0].codec_context.name,
                "audio_channels": audios[0].codec_context.channels,
                "bytes": path.stat().st_size}


def validate_file(path: Path, target: Episode, manifest_duration: float | None = None) -> dict:
    metadata = probe_file(path)
    if "mp4" not in metadata["format"]:
        raise SourceError("输出文件容器不是 MP4。")
    check_duration(metadata["duration"], target.duration)
    if manifest_duration is not None and abs(metadata["duration"] - manifest_duration) > 2:
        raise SourceError("输出时长与清单不一致，可能发生丢片或时间戳异常。")
    emit("检查整段音视频解码……")
    cmd = [imageio_ffmpeg.get_ffmpeg_exe(), "-nostdin", "-v", "error", "-xerror",
           "-err_detect", "explode", "-threads", "2", "-i", str(path),
           "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-"]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=max(180, target.duration))
    if result.returncode:
        raise SourceError("解码校验失败：" + result.stderr[-2000:])
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    metadata.update(sha256=digest.hexdigest(), full_decode_passed=True)
    return metadata


def download(source: Source, target: Episode, manifest: dict, output: Path, quality: int) -> dict:
    work = CACHE / "downloads" / target.video_id / manifest["fingerprint"][:16]
    work.mkdir(parents=True, exist_ok=True)
    raw = work / "payload.ts"
    options = {"cachedir": False, "outtmpl": str(raw), "noplaylist": True,
               "http_headers": {"User-Agent": UA, "Referer": source.referer},
               "socket_timeout": 30, "retries": 3, "fragment_retries": 5,
               "concurrent_fragment_downloads": 2, "skip_unavailable_fragments": False,
               "continuedl": True, "hls_prefer_native": True, "fixup": "never",
               "progress_delta": 5, "noprogress": False, "ffmpeg_location": imageio_ffmpeg.get_ffmpeg_exe()}
    with YoutubeDL(options) as ydl:
        ydl.download([manifest["url"]])
    raw_info = probe_file(raw)
    if quality and raw_info["height"] > quality:
        raise SourceError(f"该来源实际是 {raw_info['height']}P，超出 --quality {quality}；没有对视频进行降质转码。")
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(".pending.mp4")
    emit("分片已齐全，封装 MP4……")
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-nostdin", "-v", "error", "-y",
                    "-i", str(raw), "-map", "0:v:0", "-map", "0:a:0", "-c", "copy",
                    "-movflags", "+faststart", str(temporary)], check=True, timeout=180)
    metadata = validate_file(temporary, target, manifest["duration"])
    temporary.replace(output)
    # Only delete our own completed intermediate after validation and publication.
    raw.unlink()
    return metadata


def main() -> int:
    parser = argparse.ArgumentParser(description="腾讯链接识别剧集 → 查找其他来源 → 下载并校验 MP4")
    parser.add_argument("url", help="腾讯单集播放页 URL")
    parser.add_argument("--output", type=Path, default=BASE / "downloads")
    parser.add_argument("--quality", choices=["best", "1080", "720", "480"], default="1080")
    parser.add_argument("--probe", action="store_true", help="只查找片源和检查清单，不下载视频")
    parser.add_argument("--refresh", action="store_true", help="重新获取腾讯元数据")
    parser.add_argument("--source-page", help="指定 changzhang.tv 剧集详情页，解决同名版本歧义")
    parser.add_argument("--media-url", help="手动指定其他来源的未加密 m3u8")
    parser.add_argument("--referer", help="手动片源所需的 Referer")
    parser.add_argument("--title", help="手动指定剧名，不含季数和集数")
    parser.add_argument("--season", type=int)
    parser.add_argument("--episode", type=int)
    parser.add_argument("--expected-duration", type=float, help="完整正片参考时长，单位秒")
    args = parser.parse_args()
    if any(x is not None and x <= 0 for x in [args.season, args.episode, args.expected_duration]):
        parser.error("季数、集数和参考时长必须大于零")
    if args.source_page and args.media_url:
        parser.error("--source-page 和 --media-url 不能同时使用")
    target = resolve_tencent(args)
    season = season_label(target.season) if target.season else "剧集"
    output = args.output / safe_name(target.title) / season / f"第{target.episode:02d}集.mp4"
    emit(f"目标：{target.title} {season} 第 {target.episode} 集；参考时长 {target.duration:.2f} 秒")
    quality = 0 if args.quality == "best" else int(args.quality)
    if output.exists() and not args.probe:
        sidecar = output.with_suffix(".json")
        if not sidecar.exists():
            raise SourceError(f"已有同名文件但缺少来源记录，不覆盖：{output}")
        record = json.loads(sidecar.read_text())
        if record.get("target", {}).get("video_id") != target.video_id:
            raise SourceError("已有文件属于另一个腾讯视频 ID，请更换输出目录。")
        metadata = validate_file(output, target)
        if metadata["sha256"] != record.get("validation", {}).get("sha256"):
            raise SourceError("已有文件哈希与来源记录不同，请先检查文件。")
        emit(f"已存在并通过校验：{output.resolve()}")
        return 0
    web = Web()
    source = (Source("manual", target.title, args.media_url, args.referer or "", args.media_url)
              if args.media_url else resolve_changzhang(web, target, args.source_page))
    manifest = inspect_playlist(web, source, target, quality)
    emit(f"来源：{source.page_url}\n清单：{manifest['segments']} 个分片，{manifest['duration']:.2f} 秒")
    if args.probe:
        emit("清单检查通过；尚未验证完整文件或解码，也未下载正片。")
        return 0
    metadata = download(source, target, manifest, output, quality)
    source_record = asdict(source)
    for key in ["media_url", "referer"]:
        parsed = urlsplit(source_record[key])
        source_record[key] = urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))
    atomic_json(output.with_suffix(".json"), {"target": asdict(target), "source": source_record,
                "manifest": {key: manifest[key] for key in ["duration", "segments", "fingerprint"]},
                "validation": metadata, "checked_at": datetime.now(timezone.utc).isoformat()})
    emit(f"完成：{output.resolve()}\n{metadata['width']}×{metadata['height']}；{metadata['duration']:.2f} 秒；{metadata['bytes']/1024**2:.1f} MiB")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\n已中断；再次执行同一命令可续传。", file=sys.stderr)
        raise SystemExit(130)
    except Exception as error:
        print(f"失败：{error}", file=sys.stderr)
        raise SystemExit(1)
