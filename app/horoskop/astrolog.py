"""Client for the owner's Astrolog service (private API, bearer token). Felix sends only birth data and the
customer's wish text, never name or e-mail."""
import httpx

from ..config import Settings


class AstrologError(RuntimeError):
    """Service unreachable or failed (text is for the log, not for the customer)."""


class InputRejected(ValueError):
    """The service refused the customer's input; the text can be shown to the customer."""


def configured(settings: Settings) -> bool:
    return bool(settings.astrolog_api_url.startswith("https://") and settings.astrolog_api_token)


def _call(settings: Settings, method: str, path: str, body: dict | None = None, timeout: float = 30,
          client: httpx.Client | None = None) -> dict:
    if not configured(settings):
        raise AstrologError("ASTROLOG_API_URL / ASTROLOG_API_TOKEN fehlen")
    http = client or httpx.Client(timeout=timeout, follow_redirects=False)
    try:
        r = http.request(method, f"{settings.astrolog_api_url}/api/felix{path}", json=body,
                         headers={"Authorization": f"Bearer {settings.astrolog_api_token}"})
    except httpx.HTTPError as exc:
        raise AstrologError(f"{type(exc).__name__}: {exc}"[:300]) from exc
    if r.status_code == 422:
        raise InputRejected(r.json().get("error", "Eingabe ungültig."))
    if r.status_code >= 400:
        raise AstrologError(f"HTTP {r.status_code}: {r.text[:200]}")
    return r.json()


def _birth(inputs: dict) -> dict:
    return {k: inputs.get(k, "") for k in ("birth_date", "birth_time", "birth_place")}


def check(settings: Settings, inputs: dict, client: httpx.Client | None = None) -> dict:
    return _call(settings, "POST", "/check", _birth(inputs), client=client)


def start(settings: Settings, ref: str, inputs: dict, client: httpx.Client | None = None) -> dict:
    body = {"ref": ref, "method": inputs["method"], "style": inputs.get("style") or None,
            "language_sample": inputs.get("wish", ""), **_birth(inputs)}
    if inputs.get("language") not in (None, "", "auto"):
        body["language"] = inputs["language"]  # explicit choice beats guessing from the wish text
    return _call(settings, "POST", "/reports", body, client=client)


def status(settings: Settings, ref: str, client: httpx.Client | None = None) -> dict:
    return _call(settings, "GET", f"/reports/{ref}", timeout=60, client=client)


def ask(settings: Settings, ref: str, message: str, client: httpx.Client | None = None) -> str:
    return _call(settings, "POST", f"/reports/{ref}/ask", {"message": message}, timeout=90, client=client)["reply"]


def delete(settings: Settings, ref: str, client: httpx.Client | None = None) -> None:
    _call(settings, "DELETE", f"/reports/{ref}", client=client)
