from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def read(path):
    return (ROOT / path).read_text(encoding="utf-8", errors="ignore")


def test_rss_runtime_modules_are_removed():
    assert not (ROOT / "rss").exists()
    assert not (ROOT / "filters" / "rss_filter.py").exists()
    assert (ROOT / "web" / "main.py").is_file()


def test_filter_chain_contains_no_rss_stage():
    process = read("filters/process.py")
    assert "RSSFilter" not in process
    assert "rss_filter" not in process


def test_runtime_models_contain_no_rss_schema():
    models = read("models/models.py")
    assert "class RSSConfig" not in models
    assert "class RSSPattern" not in models
    assert "only_rss" not in models


def test_compose_has_no_rss_configuration_or_mounts():
    compose = read("docker-compose.yml")
    assert "RSS_" not in compose
    assert "rss/media" not in compose
    assert "rss/data" not in compose
    assert "WEB_PORT" in compose


def test_web_application_registers_no_feed_or_media_routes():
    web_main = read("web/main.py")
    assert "feed" not in web_main.lower()
    assert "rss" not in web_main.lower()

    route_text = "\n".join(
        path.read_text(encoding="utf-8", errors="ignore")
        for path in (ROOT / "web" / "app" / "routes").glob("*.py")
    )
    assert '"/rss' not in route_text
    assert '"/media/' not in route_text
    assert '"/api/entries/' not in route_text


def test_public_configuration_and_docs_use_forwarding_only_language():
    public_files = (
        ".env.example",
        "README.md",
        "README_en.md",
        "code.md",
        "bot_cod.md",
        "web/app/static/manifest.json",
        "scripts/generate_pwa_icons.py",
    )

    for path in public_files:
        assert "rss" not in read(path).lower(), path
