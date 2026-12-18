from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "app" / "static"


def test_landing_has_intro_film_with_text_alternative(client):
    html = client.get("/").text
    assert 'data-film' in html and "/static/video/felix-intro.webm" in html and "/static/video/felix-intro.mp4" in html
    assert "Text zum Film" in html and "Eine KI. Kein Mensch." in html  # the film is silent; its words are on the page
    assert "/static/js/motion.js" in html
    for name in ("video/felix-intro.webm", "video/felix-intro.mp4", "video/felix-intro.jpg", "js/motion.js"):
        assert (STATIC / name).stat().st_size > 1000
    assert client.get("/static/video/felix-intro.mp4").headers["content-type"] == "video/mp4"


def test_platform_text_mentions_linkedin_publishing_only(client):
    html = client.get("/").text
    assert "LinkedIn" in html and "Auf X und LinkedIn veröffentliche ich nur Beiträge" in html
