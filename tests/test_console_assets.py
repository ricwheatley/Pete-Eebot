"""Check the public asset path separately from the private console."""

from fastapi.testclient import TestClient

from pete_e import api
from pete_e.api_routes.web import CONSOLE_ASSETS, STATIC_DIR


def test_installed_assets_are_cacheable_only_at_their_versioned_urls():
    with TestClient(api.app) as client:
        for url in CONSOLE_ASSETS.values():
            result = client.get(url)
            assert result.status_code == 200
            assert (
                result.headers["cache-control"]
                == "private, max-age=31536000, immutable"
            )
            assert result.headers["x-content-type-options"] == "nosniff"
        food = CONSOLE_ASSETS["food_js"]
        plain = food.partition("?")[0]
        for url in (plain, plain + "?v=old", food + "&v=other"):
            response = client.get(url)
            assert response.status_code == 200
            assert "immutable" not in response.headers.get("cache-control", "")
        missing = client.get("/static/missing.js?v=old")
        assert missing.status_code == 404
        assert "immutable" not in missing.headers.get("cache-control", "")


def test_compression_is_limited_to_static_files_and_preserves_contents():
    with TestClient(api.app, headers={"Accept-Encoding": "gzip"}) as client:
        for key in ("css", "js", "theme", "food_css", "products", "photo", "food_js"):
            url = CONSOLE_ASSETS[key]
            expected = (STATIC_DIR / url.split("?")[0].split("/")[-1]).read_bytes()
            compressed = client.get(url)
            assert compressed.headers["content-encoding"] == "gzip"
            assert "Accept-Encoding" in compressed.headers["vary"]
            assert compressed.content == expected
            assert int(compressed.headers["content-length"]) < len(expected)
            raw = client.get(url, headers={"Accept-Encoding": "identity"})
            assert "content-encoding" not in raw.headers
            assert raw.content == expected
        login = client.get("/login")
        assert login.status_code == 200
        assert "no-store" in login.headers["cache-control"]
        assert "content-encoding" not in login.headers


def test_today_has_eight_distinct_phone_sized_pete_poses():
    from io import BytesIO

    from PIL import Image

    from pete_e.api_routes.web import PETE_POSES

    with TestClient(api.app) as client:
        images = set()
        for pose in PETE_POSES:
            response = client.get(CONSOLE_ASSETS[pose])
            assert response.headers["content-type"] == "image/webp"
            assert len(response.content) < 50 * 1024
            with Image.open(BytesIO(response.content)) as image:
                assert image.format == "WEBP" and image.size == (576, 576)
                image.load()
            images.add(response.content)
        assert len(images) == len(PETE_POSES) == 8
