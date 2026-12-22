import httpx
from fastapi import APIRouter, Request, HTTPException
from fastapi.responses import StreamingResponse
from app.database import SessionLocal
from app import models

router = APIRouter()
HOP_BY_HOP = {"connection", "keep-alive", "transfer-encoding", "upgrade", "proxy-authenticate",
              "proxy-authorization", "te", "trailers"}
SENSITIVE_REQUEST_HEADERS = {"cookie", "authorization"}
SENSITIVE_RESPONSE_HEADERS = {"set-cookie", "set-cookie2", "clear-site-data", "refresh", "alt-svc"}


def project_request_headers(headers):
    # Never pass the dashboard's host cookies or bearer credentials into untrusted project code.
    return {k: v for k, v in headers.items()
            if k.lower() not in HOP_BY_HOP | SENSITIVE_REQUEST_HEADERS and k.lower() != "host"}


def project_response_headers(headers):
    out = {}
    upstream_csp = []
    for key, value in headers.items():
        lower = key.lower()
        if lower in HOP_BY_HOP or lower in SENSITIVE_RESPONSE_HEADERS:
            continue
        if lower == "content-security-policy":
            upstream_csp.append(value)
            continue
        out[key] = value
    # The app is served on the dashboard hostname/path, so it must not inherit the dashboard
    # origin. CSP sandbox without allow-same-origin gives it an opaque origin; no dashboard
    # cookie or bearer token is forwarded to it. The hosted app remains script-capable.
    sandbox_policy = "sandbox allow-scripts allow-forms allow-popups allow-downloads allow-modals"
    out["Content-Security-Policy"] = ", ".join([sandbox_policy, *upstream_csp])
    out["X-Content-Type-Options"] = "nosniff"
    out["X-Frame-Options"] = "DENY"
    out["Referrer-Policy"] = "no-referrer"
    return out

@router.api_route("/app/{slug}/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"])
async def proxy_app(slug: str, rest: str, request: Request):
    db = SessionLocal()
    client = None
    upstream = None
    try:
        p = db.query(models.Project).filter_by(slug=slug, status="running").first()
        if not p or not p.host_port:
            raise HTTPException(404, "This project is not running")
        url = f"http://127.0.0.1:{p.host_port}/{rest}"
        body = await request.body()
        headers = project_request_headers(request.headers)
        client = httpx.AsyncClient(timeout=httpx.Timeout(30.0, read=120.0), trust_env=False)
        upstream_request = client.build_request(request.method, url, headers=headers,
                                                content=body, params=request.query_params)
        upstream = await client.send(upstream_request, stream=True)
        resp_headers = project_response_headers(upstream.headers)

        async def relay():
            try:
                async for chunk in upstream.aiter_raw():
                    yield chunk
            finally:
                await upstream.aclose()
                await client.aclose()

        return StreamingResponse(relay(), status_code=upstream.status_code, headers=resp_headers)
    except httpx.ConnectError:
        if upstream is not None:
            await upstream.aclose()
        if client is not None:
            await client.aclose()
        raise HTTPException(502, "Project process is not accepting connections")
    except httpx.HTTPError:
        if upstream is not None:
            await upstream.aclose()
        if client is not None:
            await client.aclose()
        raise HTTPException(502, "Project upstream request failed")
    finally:
        db.close()
