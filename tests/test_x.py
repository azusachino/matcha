"""Tests for matcha.platforms.x: request order, FxTwitter/VxTwitter parsers, video selection."""

from __future__ import annotations

from typing import Any

import pytest

import matcha
from matcha import ApiError
from matcha.platforms import x


def test_status_requests_order_and_headers():
    requests = x.status_requests("teranekos", "2132090779804037403")
    assert [provider for provider, _ in requests] == ["fxtwitter", "vxtwitter"]
    fx_req = requests[0][1]
    vx_req = requests[1][1]
    assert fx_req.method == "GET"
    assert fx_req.url == "https://api.fxtwitter.com/teranekos/status/2132090779804037403"
    assert vx_req.url == "https://api.vxtwitter.com/teranekos/status/2132090779804037403"
    assert fx_req.headers["User-Agent"] == x.USER_AGENT
    assert vx_req.headers["User-Agent"] == x.USER_AGENT


def test_user_agent_is_honest_non_browser():
    # api.vxtwitter.com answers spoofed browser agents with a Cloudflare challenge.
    assert "Mozilla/" not in x.USER_AGENT
    assert x.USER_AGENT.startswith("matcha/")


def test_user_agent_override_flows_through_status_requests():
    requests = x.status_requests("bob", "42", user_agent="suzuran-bot")
    assert all(req.headers["User-Agent"] == "suzuran-bot" for _, req in requests)
    assert x.default_headers("daphne/1.0")["User-Agent"] == "daphne/1.0"
    assert x.default_headers()["User-Agent"] == x.USER_AGENT


def test_http_failure_detail():
    assert x.http_failure_detail(404) == "HTTP 404"
    assert x.http_failure_detail(404, None) == "HTTP 404"
    assert x.http_failure_detail(404, {}) == "HTTP 404"
    assert x.http_failure_detail(500, {"Content-Type": "text/html"}) == "HTTP 500"
    assert (
        x.http_failure_detail(403, {"cf-mitigated": "challenge"})
        == "HTTP 403 (cloudflare challenge)"
    )
    # Header names are matched case-insensitively; the value is reported as sent.
    assert (
        x.http_failure_detail(403, {"CF-Mitigated": "challenge"})
        == "HTTP 403 (cloudflare challenge)"
    )


def _article_fixture() -> dict[str, Any]:
    return {
        "cover_media": {
            "media_info": {"original_img_url": "https://pbs.twimg.com/media/cover.jpg"}
        },
        "media_entities": [
            # Duplicate of the cover URL: excluded from media.
            {
                "type": "apiimage",
                "media_info": {"original_img_url": "https://pbs.twimg.com/media/cover.jpg"},
            },
            {
                "type": "apiimage",
                "media_info": {"original_img_url": "https://pbs.twimg.com/media/a.jpg"},
            },
            {
                "type": "apigif",
                "media_info": {
                    "video_info": {
                        "variants": [
                            {"url": "https://video.twimg.com/gif/pl.m3u8", "bitrate": 9_999_999},
                            {"url": "https://video.twimg.com/gif/low.mp4", "bitrate": 2_000},
                            {"url": "https://video.twimg.com/gif/high.mp4", "bitrate": 3_000},
                        ]
                    }
                },
            },
            {
                # No explicit type: treated as video. bit_rate fallback and an
                # invalid bitrate (treated as 0) select the 1800 variant.
                "media_info": {
                    "variants": [
                        {"url": "https://video.twimg.com/v/pl.m3u8", "bitrate": 5_000_000},
                        {"url": "https://video.twimg.com/v/low.mp4", "bit_rate": "1800"},
                        {"url": "https://video.twimg.com/v/broken.mp4", "bitrate": None},
                    ]
                },
            },
        ],
    }


def test_extract_article_media_none():
    result = x.extract_article_media(None)
    assert result.cover_url is None
    assert result.media == ()


def test_extract_article_media_cover_dedup_and_ordering():
    result = x.extract_article_media(_article_fixture())
    assert result.cover_url == "https://pbs.twimg.com/media/cover.jpg"
    assert [m.kind for m in result.media] == ["photo", "gif", "video"]
    assert result.media[0].url == "https://pbs.twimg.com/media/a.jpg"
    # .m3u8 ignored; highest bitrate wins.
    assert result.media[1].url == "https://video.twimg.com/gif/high.mp4"
    assert result.media[2].url == "https://video.twimg.com/v/low.mp4"
    # The cover URL appears only as the cover.
    assert all(m.url != "https://pbs.twimg.com/media/cover.jpg" for m in result.media)


def test_parse_fxtwitter_photo_and_video_formats():
    body = {
        "code": 200,
        "message": "OK",
        "tweet": {
            "id": "123456",
            "url": "https://x.com/alice/status/123456",
            "text": "hello world",
            "created_at": "Sun Dec 13 12:30:28 +0000 2026",
            "author": {"name": "Alice", "screen_name": "alice"},
            "media": {
                "all": [
                    {"type": "photo", "url": "https://pbs.twimg.com/media/abc.jpg"},
                    {
                        "type": "video",
                        "url": "https://video.twimg.com/vid/1920x1080/hi.mp4",
                        "width": 1920,
                        "height": 1080,
                        "duration": 12.6,
                        "formats": [
                            {
                                "url": "https://video.twimg.com/vid/1920x1080/hi.mp4",
                                "container": "mp4",
                                "codec": "h264",
                                "bitrate": 5_000_000,
                                "width": 1920,
                                "height": 1080,
                            },
                            {
                                "url": "https://video.twimg.com/vid/1280x720/med.mp4",
                                "container": "mp4",
                                "codec": "h264",
                                "bitrate": 2_000_000,
                            },
                            {
                                "url": "https://video.twimg.com/vid/640x360/lo.mp4",
                                "container": "mp4",
                                "codec": "h264",
                                "bitrate": 800_000,
                                "width": 640,
                                "height": 360,
                            },
                        ],
                    },
                ]
            },
        },
    }

    post = matcha.x.parse_status("fxtwitter", body)
    assert post.provider == "fxtwitter"
    assert post.tweet_id == "123456"
    assert post.author_name == "Alice"
    assert post.author_screen_name == "alice"
    assert len(post.media) == 2
    assert post.media[0].kind == "photo"
    assert post.media[1].kind == "video"
    assert x.best_mp4_url(post.media[1]) == "https://video.twimg.com/vid/1920x1080/hi.mp4"

    selected = x.select_video(post.media[1])
    assert selected.url == "https://video.twimg.com/vid/1280x720/med.mp4"
    assert selected.width == 1280
    assert selected.height == 720
    assert selected.duration == 13


def test_parse_fxtwitter_errors():
    with pytest.raises(ApiError) as not_found:
        x.parse_fxtwitter({"code": 404, "message": "NOT_FOUND", "tweet": None})
    assert not_found.value.code == 404

    with pytest.raises(ApiError) as auth_err:
        x.parse_fxtwitter({"code": 401, "message": "UNAUTHORIZED", "tweet": None})
    assert auth_err.value.code == 401


def test_parse_vxtwitter_sensitive_photo_fixture():
    # Shape captured from live api.vxtwitter.com for an age-restricted/sensitive post
    # that api.fxtwitter.com answered with HTTP 404.
    body = {
        "allSameType": True,
        "article": None,
        "date": "Sun Dec 13 12:30:28 +0000 2026",
        "hasMedia": True,
        "mediaURLs": ["https://pbs.twimg.com/media/HZa1QrGaIAAs3a8.jpg"],
        "media_extended": [
            {
                "altText": None,
                "id_str": "2132090771658645504",
                "size": {"height": 3035, "width": 2150},
                "thumbnail_url": "https://pbs.twimg.com/media/HZa1QrGaIAAs3a8.jpg",
                "type": "image",
                "url": "https://pbs.twimg.com/media/HZa1QrGaIAAs3a8.jpg",
            }
        ],
        "possibly_sensitive": True,
        "text": "https://t.co/uMUQ4MqTiS",
        "tweetID": "2132090779804037403",
        "tweetURL": "https://twitter.com/teranekos/status/2132090779804037403",
        "user_name": "てらね　こす",
        "user_screen_name": "teranekos",
    }

    post = x.parse_status("vxtwitter", body)
    assert post.provider == "vxtwitter"
    assert post.tweet_id == "2132090779804037403"
    assert post.author_name == "てらね　こす"
    assert post.author_screen_name == "teranekos"
    assert post.possibly_sensitive is True
    assert post.article is None
    assert len(post.media) == 1
    assert post.media[0].kind == "photo"
    assert post.media[0].url == "https://pbs.twimg.com/media/HZa1QrGaIAAs3a8.jpg"
    assert post.media[0].width == 2150
    assert post.media[0].height == 3035


def test_parse_vxtwitter_video_and_media_urls_fallback():
    video_body = {
        "tweetID": "999",
        "tweetURL": "https://twitter.com/bob/status/999",
        "user_name": "Bob",
        "user_screen_name": "bob",
        "text": "clip",
        "media_extended": [
            {
                "type": "video",
                "url": "https://video.twimg.com/ext_tw_video/999/pu/vid/720x1280/clip.mp4",
                "duration_millis": 8400,
                "size": {"width": 720, "height": 1280},
            }
        ],
    }
    post = x.parse_vxtwitter(video_body)
    assert len(post.media) == 1
    assert post.media[0].kind == "video"
    selected = x.select_video(post.media[0])
    assert selected.url == "https://video.twimg.com/ext_tw_video/999/pu/vid/720x1280/clip.mp4"
    assert selected.width == 720
    assert selected.height == 1280
    assert selected.duration == 8

    urls_only = {
        "tweetID": "1000",
        "user_screen_name": "bob",
        "mediaURLs": ["https://pbs.twimg.com/media/only.png"],
    }
    post2 = x.parse_vxtwitter(urls_only)
    assert len(post2.media) == 1
    assert post2.media[0].kind == "photo"
    assert post2.media[0].url == "https://pbs.twimg.com/media/only.png"


def test_parse_vxtwitter_rejects_empty_or_error():
    with pytest.raises(ApiError):
        x.parse_vxtwitter({})
    with pytest.raises(ApiError):
        x.parse_vxtwitter({"error": "Tweet not found"})


def test_parse_status_rejects_unknown_provider():
    with pytest.raises(ValueError):
        x.parse_status("fixupx", {})
