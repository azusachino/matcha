"""X / Twitter: request descriptions and pure payload parsers for the fallback chain.

Everything here is data in, data out. The bot supplies the HTTP client and fallback loop;
this module supplies the ordered provider requests (FxTwitter first, VxTwitter fallback)
and normalises both JSON payloads into :class:`XPost`.

FxTwitter stays primary because it carries X Articles and per-format video bitrates/codecs;
VxTwitter is the fallback when FxTwitter fails (for example, HTTP 404/401 on age-restricted
or sensitive posts). An authenticated ``gallery-dl`` tier is reserved for future use once
session cookies are configured.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

from ..errors import ApiError
from ..types import Request

FXTWITTER_API_BASE = "https://api.fxtwitter.com"
VXTWITTER_API_BASE = "https://api.vxtwitter.com"
# api.vxtwitter.com answers spoofed browser user agents with a Cloudflare challenge
# (HTTP 403, ``cf-mitigated: challenge``); an honest non-browser agent gets HTTP 200.
USER_AGENT = "matcha/0.5 (+https://github.com/azusachino/matcha)"
MAX_VIDEO_DIMENSION = 1280

_VIDEO_DIMENSIONS_RE = re.compile(r"/(?P<width>\d+)x(?P<height>\d+)(?:/|$)")

MediaKind = Literal["photo", "video", "gif"]
Provider = Literal["fxtwitter", "vxtwitter"]


@dataclass(frozen=True, slots=True)
class XVideoFormat:
    """One video variant published by an X status API."""

    url: str
    container: str | None = None
    codec: str | None = None
    bitrate: int | None = None
    width: int | None = None
    height: int | None = None


@dataclass(frozen=True, slots=True)
class XMedia:
    """One media attachment normalised from FxTwitter or VxTwitter."""

    kind: MediaKind
    url: str
    width: int | None = None
    height: int | None = None
    duration_s: float | None = None
    formats: tuple[XVideoFormat, ...] = ()


@dataclass(frozen=True, slots=True)
class XVideoSelection:
    """The video URL and dimensions chosen for Telegram-friendly playback."""

    url: str
    width: int | None = None
    height: int | None = None
    duration: int | None = None


@dataclass(frozen=True, slots=True)
class XArticleMedia:
    """Media extracted from an X Article payload.

    ``cover_url`` is the article cover image (``None`` when the article has none);
    ``media`` lists the article's inline media in document order, deduplicated and
    excluding the cover.
    """

    cover_url: str | None = None
    media: tuple[XMedia, ...] = ()


@dataclass(frozen=True, slots=True)
class XPost:
    """What an X status provider published.

    ``None`` means the provider did not publish that field; callers never invent a value.
    """

    provider: str
    tweet_id: str | None
    url: str | None
    text: str
    author_name: str | None = None
    author_screen_name: str | None = None
    created_at: str | None = None
    possibly_sensitive: bool = False
    media: tuple[XMedia, ...] = ()
    article: Mapping[str, Any] | None = None


def default_headers(user_agent: str | None = None) -> dict[str, str]:
    """Headers for one X provider request; an honest agent avoids Cloudflare challenges."""
    return {"User-Agent": USER_AGENT if user_agent is None else user_agent}


def http_failure_detail(status_code: int, headers: Mapping[str, str] | None = None) -> str:
    """Describe an HTTP failure, surfacing a Cloudflare ``cf-mitigated`` header when present."""
    if headers:
        for name, value in headers.items():
            if name.lower() == "cf-mitigated" and _non_empty_str(value):
                return f"HTTP {status_code} (cloudflare {value})"
    return f"HTTP {status_code}"


def fxtwitter_request(username: str, tweet_id: str, *, user_agent: str | None = None) -> Request:
    """Describe the primary FxTwitter status API request."""
    return Request(
        "GET",
        f"{FXTWITTER_API_BASE}/{username}/status/{tweet_id}",
        headers=default_headers(user_agent),
    )


def vxtwitter_request(username: str, tweet_id: str, *, user_agent: str | None = None) -> Request:
    """Describe the fallback VxTwitter status API request."""
    return Request(
        "GET",
        f"{VXTWITTER_API_BASE}/{username}/status/{tweet_id}",
        headers=default_headers(user_agent),
    )


def status_requests(
    username: str, tweet_id: str, *, user_agent: str | None = None
) -> tuple[tuple[Provider, Request], ...]:
    """Ordered provider requests for resolving one X status."""
    return (
        ("fxtwitter", fxtwitter_request(username, tweet_id, user_agent=user_agent)),
        ("vxtwitter", vxtwitter_request(username, tweet_id, user_agent=user_agent)),
    )


def _positive_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _non_negative_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number >= 0 else None


def _positive_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _non_empty_str(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    return value if value else None


def _normalise_kind(raw: Any) -> MediaKind | None:
    kind = str(raw or "").lower()
    if kind in {"photo", "image"}:
        return "photo"
    if kind in {"gif", "animated_gif"}:
        return "gif"
    if kind == "video":
        return "video"
    return None


def _dimensions_from_url(url: str) -> tuple[int | None, int | None]:
    match = _VIDEO_DIMENSIONS_RE.search(url)
    if not match:
        return None, None
    return _positive_int(match.group("width")), _positive_int(match.group("height"))


def _parse_fxtwitter_formats(raw_formats: Any) -> tuple[XVideoFormat, ...]:
    if not isinstance(raw_formats, list):
        return ()
    formats: list[XVideoFormat] = []
    for entry in raw_formats:
        if not isinstance(entry, Mapping):
            continue
        url = _non_empty_str(entry.get("url"))
        if not url:
            continue
        width = _positive_int(entry.get("width"))
        height = _positive_int(entry.get("height"))
        if width is None or height is None:
            url_w, url_h = _dimensions_from_url(url)
            width = width or url_w
            height = height or url_h
        formats.append(
            XVideoFormat(
                url=url,
                container=_non_empty_str(entry.get("container")),
                codec=_non_empty_str(entry.get("codec")),
                bitrate=_non_negative_int(entry.get("bitrate")),
                width=width,
                height=height,
            )
        )
    return tuple(formats)


def parse_fxtwitter(body: Mapping[str, Any]) -> XPost:
    """Parse an ``api.fxtwitter.com`` status JSON payload into :class:`XPost`."""
    code = body.get("code")
    tweet = body.get("tweet")
    if code != 200 or not isinstance(tweet, Mapping):
        message = str(body.get("message") or "FxTwitter post unavailable")
        error_code = code if isinstance(code, int) and not isinstance(code, bool) else 0
        raise ApiError(error_code, message)

    media_info = tweet.get("media")
    entries: list[Any] = []
    if isinstance(media_info, Mapping):
        media_all = media_info.get("all")
        if isinstance(media_all, list) and media_all:
            entries = list(media_all)
        else:
            photos = media_info.get("photos")
            videos = media_info.get("videos")
            if isinstance(photos, list):
                entries.extend(photos)
            if isinstance(videos, list):
                entries.extend(videos)

    media: list[XMedia] = []
    for entry in entries:
        if not isinstance(entry, Mapping):
            continue
        url = _non_empty_str(entry.get("url"))
        if not url:
            continue
        kind = _normalise_kind(entry.get("type") or "photo")
        if kind is None:
            continue
        media.append(
            XMedia(
                kind=kind,
                url=url,
                width=_positive_int(entry.get("width")),
                height=_positive_int(entry.get("height")),
                duration_s=_positive_float(entry.get("duration")),
                formats=_parse_fxtwitter_formats(entry.get("formats")),
            )
        )

    author = tweet.get("author")
    author_name = _non_empty_str(author.get("name")) if isinstance(author, Mapping) else None
    author_screen_name = (
        _non_empty_str(author.get("screen_name")) if isinstance(author, Mapping) else None
    )
    article = tweet.get("article")

    return XPost(
        provider="fxtwitter",
        tweet_id=_non_empty_str(str(tweet["id"])) if tweet.get("id") is not None else None,
        url=_non_empty_str(tweet.get("url")),
        text=str(tweet.get("text") or ""),
        author_name=author_name,
        author_screen_name=author_screen_name,
        created_at=_non_empty_str(tweet.get("created_at")),
        possibly_sensitive=bool(tweet.get("possibly_sensitive", False)),
        media=tuple(media),
        article=article if isinstance(article, Mapping) else None,
    )


def parse_vxtwitter(body: Mapping[str, Any]) -> XPost:
    """Parse an ``api.vxtwitter.com`` status JSON payload into :class:`XPost`."""
    if not isinstance(body, Mapping) or body.get("error"):
        message = str(body.get("error") if isinstance(body, Mapping) else "VxTwitter unavailable")
        raise ApiError(0, message)

    tweet_id = _non_empty_str(str(body["tweetID"])) if body.get("tweetID") is not None else None
    tweet_url = _non_empty_str(body.get("tweetURL"))
    screen_name = _non_empty_str(body.get("user_screen_name"))
    if not tweet_id and not tweet_url and not screen_name:
        raise ApiError(404, "VxTwitter returned an empty post payload")

    media: list[XMedia] = []
    extended = body.get("media_extended")
    if isinstance(extended, list) and extended:
        for entry in extended:
            if not isinstance(entry, Mapping):
                continue
            url = _non_empty_str(entry.get("url"))
            if not url:
                continue
            kind = _normalise_kind(entry.get("type") or "photo")
            if kind is None:
                continue
            size = entry.get("size")
            width = _positive_int(size.get("width")) if isinstance(size, Mapping) else None
            height = _positive_int(size.get("height")) if isinstance(size, Mapping) else None
            duration_ms = _positive_float(entry.get("duration_millis"))
            duration_s = duration_ms / 1000.0 if duration_ms is not None else None
            media.append(
                XMedia(
                    kind=kind,
                    url=url,
                    width=width,
                    height=height,
                    duration_s=duration_s,
                )
            )
    else:
        raw_urls = body.get("mediaURLs")
        if isinstance(raw_urls, list):
            for raw_url in raw_urls:
                url = _non_empty_str(raw_url)
                if url:
                    media.append(XMedia(kind="photo", url=url))

    article = body.get("article")
    return XPost(
        provider="vxtwitter",
        tweet_id=tweet_id,
        url=tweet_url,
        text=str(body.get("text") or ""),
        author_name=_non_empty_str(body.get("user_name")),
        author_screen_name=screen_name,
        created_at=_non_empty_str(body.get("date")),
        possibly_sensitive=bool(body.get("possibly_sensitive", False)),
        media=tuple(media),
        article=article if isinstance(article, Mapping) else None,
    )


def parse_status(provider: str, body: Mapping[str, Any]) -> XPost:
    """Dispatch a provider response body to its parser."""
    if provider == "fxtwitter":
        return parse_fxtwitter(body)
    if provider == "vxtwitter":
        return parse_vxtwitter(body)
    raise ValueError(f"Unsupported X status provider: {provider!r}")


def _article_variants(media_info: Mapping[str, Any]) -> list[Any]:
    """Variant entries from ``media_info.variants`` or ``media_info.video_info.variants``."""
    variants = media_info.get("variants")
    if isinstance(variants, list) and variants:
        return variants
    video_info = media_info.get("video_info")
    if isinstance(video_info, Mapping):
        variants = video_info.get("variants")
        if isinstance(variants, list):
            return variants
    return []


def _best_variant_url(media_info: Mapping[str, Any]) -> str | None:
    """Highest-bitrate non-HLS variant URL, or ``None`` when no variant qualifies."""
    best_url: str | None = None
    best_bitrate = 0
    for entry in _article_variants(media_info):
        if not isinstance(entry, Mapping):
            continue
        url = _non_empty_str(entry.get("url"))
        if url is None or ".m3u8" in url.lower():
            continue
        bitrate = _non_negative_int(entry.get("bitrate"))
        if bitrate is None:
            bitrate = _non_negative_int(entry.get("bit_rate"))
        if bitrate is None:
            bitrate = 0
        if best_url is None or bitrate > best_bitrate:
            best_url, best_bitrate = url, bitrate
    return best_url


def extract_article_media(article: Mapping[str, Any] | None) -> XArticleMedia:
    """Extract an X Article's cover and inline media in document order.

    Cover URL comes from ``cover_media.media_info.original_img_url``; inline media walks
    ``media_entities`` in document order, deduplicates URLs and excludes the cover.
    """
    if not isinstance(article, Mapping):
        return XArticleMedia()

    cover_url: str | None = None
    cover_media = article.get("cover_media")
    if isinstance(cover_media, Mapping):
        cover_info = cover_media.get("media_info")
        if isinstance(cover_info, Mapping):
            cover_url = _non_empty_str(cover_info.get("original_img_url"))

    media: list[XMedia] = []
    seen: set[str] = {cover_url} if cover_url else set()
    entities = article.get("media_entities")
    if isinstance(entities, list):
        for entity in entities:
            if not isinstance(entity, Mapping):
                continue
            media_info = entity.get("media_info")
            if not isinstance(media_info, Mapping):
                continue
            kind_raw = str(entity.get("type") or "").lower()
            if kind_raw == "apiimage":
                kind: MediaKind = "photo"
                url = _non_empty_str(media_info.get("original_img_url"))
            elif kind_raw in {"apigif", "animated_gif", "gif"}:
                kind = "gif"
                url = _best_variant_url(media_info)
            else:
                kind = "video"
                url = _best_variant_url(media_info)
            if url is None:
                fallback = _non_empty_str(media_info.get("url"))
                if fallback is not None and ".m3u8" not in fallback.lower():
                    url = fallback
            if url is None or url in seen:
                continue
            seen.add(url)
            media.append(XMedia(kind=kind, url=url))

    return XArticleMedia(cover_url=cover_url, media=tuple(media))


def best_mp4_url(media: XMedia) -> str:
    """Return the highest-bitrate MP4 variant URL, or ``media.url`` when none are listed."""
    candidates = [
        fmt for fmt in media.formats if fmt.url and (fmt.container or "").lower() == "mp4"
    ]
    if not candidates:
        return media.url
    best = max(candidates, key=lambda fmt: fmt.bitrate or 0)
    return best.url


def select_video(media: XMedia, *, max_dimension: int = MAX_VIDEO_DIMENSION) -> XVideoSelection:
    """Select the highest-bitrate H.264 MP4 within ``max_dimension`` for Telegram playback."""
    candidates: list[tuple[int, str, int, int]] = []
    for fmt in media.formats:
        if (
            (fmt.container or "").lower() != "mp4"
            or (fmt.codec or "").lower() != "h264"
            or not fmt.url
        ):
            continue
        width = fmt.width
        height = fmt.height
        if width is None or height is None:
            url_w, url_h = _dimensions_from_url(fmt.url)
            width = width or url_w
            height = height or url_h
        if width and height and max(width, height) <= max_dimension:
            candidates.append((fmt.bitrate or 0, fmt.url, width, height))

    duration = _positive_int(round(media.duration_s)) if media.duration_s is not None else None
    if candidates:
        _, url, width, height = max(candidates)
        return XVideoSelection(url=url, width=width, height=height, duration=duration)
    return XVideoSelection(
        url=media.url,
        width=media.width,
        height=media.height,
        duration=duration,
    )
