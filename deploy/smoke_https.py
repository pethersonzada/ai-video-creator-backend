"""Read-only HTTPS smoke test for the existing Oracle/Vercel integration."""
import json
import os
from urllib.error import HTTPError
from urllib.request import Request, urlopen

backend = os.environ.get("VIDEO_API_URL", "https://137-131-243-114.sslip.io").rstrip("/")
origin = os.environ.get("VIDEO_ORIGIN", "https://ai-video-creator-pearl.vercel.app")


def check(path, expected, *, headers=None, method="GET"):
    request = Request(backend + path, headers=headers or {}, method=method)
    try:
        response = urlopen(request, timeout=15)
    except HTTPError as error:
        response = error
    with response:
        if response.status != expected:
            raise SystemExit(f"{method} {path}: HTTP {response.status}, esperado {expected}")
        print(f"{method} {path}: HTTP {response.status}")
        return response.headers, response.read()


for name, status in [("health", "ok"), ("ready", "ready")]:
    headers, body = check("/" + name, 200, headers={"Origin": origin})
    if headers.get("Access-Control-Allow-Origin") != origin or json.loads(body)["status"] != status:
        raise SystemExit(f"{name}: servidor ou CORS não está pronto para a origem.")

check("/api/projects", 401)
headers, _ = check("/api/projects", 200, method="OPTIONS", headers={
    "Origin": origin,
    "Access-Control-Request-Method": "POST",
    "Access-Control-Request-Headers": "authorization,content-type",
})
if headers.get("Access-Control-Allow-Origin") != origin:
    raise SystemExit("Preflight não autorizou a origem configurada.")

if token := os.environ.get("OWNER_TOKEN"):
    owner_headers = {"Authorization": "Bearer " + token, "Origin": origin}
    check("/api/auth/status", 200, headers=owner_headers)
    _, body = check("/api/projects", 200, headers=owner_headers)
    projects = json.loads(body)
    if projects:
        check(f"/api/projects/{int(projects[0]['id'])}", 200, headers=owner_headers)
else:
    print("Validação autenticada pulada: OWNER_TOKEN ausente.")
