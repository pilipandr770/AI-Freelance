"""Client for the internal laws service (laws_pipeline on the same server, Docker network laws_net).

GET /search?q=...&k=...  returns whole sections of German federal law, verbatim, with source and 'Stand'.
Only short, generic German search phrases go there (written by Felix), never the customer's own text.
"""
import httpx

from ..config import Settings


class LawsError(RuntimeError):
    pass


def configured(settings: Settings) -> bool:
    return bool(settings.laws_api_url)


def search(settings: Settings, query: str, k: int = 4, client: httpx.Client | None = None) -> list[dict]:
    http = client or httpx.Client(timeout=40)
    try:
        r = http.get(f"{settings.laws_api_url}/search", params={"q": query[:300], "k": k})
    except httpx.HTTPError as exc:
        raise LawsError(f"Gesetzes-Dienst nicht erreichbar: {type(exc).__name__}") from exc
    if r.status_code != 200:
        raise LawsError(f"Gesetzes-Dienst: HTTP {r.status_code}")
    try:
        data = r.json()
    except ValueError as exc:
        raise LawsError("Gesetzes-Dienst: keine gültige Antwort") from exc
    return data if isinstance(data, list) else []


def _stand(hit: dict) -> str:
    stand = hit.get("stand") or []
    if isinstance(stand, str):
        return stand[:300]
    return "; ".join(str(x) for x in stand)[:300]


def normalize(hit: dict) -> dict:
    """Keeps only what the report shows; the law text stays exactly as delivered."""
    return {
        "law": str(hit.get("law_abbreviation") or hit.get("slug") or "")[:120],
        "law_title": str(hit.get("law_title") or "")[:400],
        "enbez": str(hit.get("enbez") or "")[:80],
        "titel": str(hit.get("titel") or "")[:400],
        "text": str(hit.get("text") or "")[:12000],
        "source_url": str(hit.get("source_url") or "")[:300],
        "stand": _stand(hit),
        "score": round(float(hit.get("score") or 0), 4),
        "key": f"{hit.get('slug', '')}|{hit.get('enbez', '')}",
    }


def collect(settings: Settings, queries: list[str], per_query: int = 4, limit: int = 10,
            client: httpx.Client | None = None) -> list[dict]:
    """Runs every query, keeps each section once (best score), returns the best `limit` sections."""
    best: dict[str, dict] = {}
    for q in queries[:6]:
        for raw in search(settings, q, k=per_query, client=client):
            hit = normalize(raw)
            if not hit["text"].strip():
                continue
            if hit["key"] not in best or hit["score"] > best[hit["key"]]["score"]:
                best[hit["key"]] = hit
    return sorted(best.values(), key=lambda h: h["score"], reverse=True)[:limit]
