"""Documentação interativa servida pela própria API externa."""

from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, HTMLResponse

router = APIRouter(prefix="/docs", include_in_schema=False)
ASSETS = Path(__file__).parent / "assets" / "swagger"
MEDIA_TYPES = {
    "swagger-ui.css": "text/css",
    "swagger-ui-bundle.js": "text/javascript",
    "init.js": "text/javascript",
}


@router.get("", response_class=HTMLResponse)
async def docs() -> str:
    return """<!doctype html>
<html lang="pt-BR">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>API externa — documentação interativa</title>
  <link rel="stylesheet" href="/docs/static/swagger-ui.css?v=5.36.0">
  <script defer src="/docs/static/swagger-ui-bundle.js?v=5.36.0"></script>
  <script defer src="/docs/static/init.js?v=5.36.0"></script>
</head>
<body>
  <main id="swagger-ui"></main>
  <noscript>Ative o JavaScript para consultar a documentação interativa.</noscript>
</body>
</html>"""


@router.get("/static/{arquivo:path}")
async def static_asset(arquivo: str) -> FileResponse:
    """Recusa também subdiretórios e barras finais sem redirecionar o pedido."""
    media_type = MEDIA_TYPES.get(arquivo)
    if media_type is None:
        raise HTTPException(status_code=404)
    return FileResponse(ASSETS / arquivo, media_type=media_type)
