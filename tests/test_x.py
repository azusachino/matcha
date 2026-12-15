"""Tests for matcha.platforms.x: request order, FxTwitter/VxTwitter parsers, video selection."""

from __future__ import annotations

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
