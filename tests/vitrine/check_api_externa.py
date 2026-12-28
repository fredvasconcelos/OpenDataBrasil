"""Confere a borda da API externa com upstreams descartáveis, sem dados reais."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from contextlib import ExitStack
from http.client import HTTPConnection, HTTPMessage
from pathlib import Path

VITRINE = Path(__file__).resolve().parents[2] / "infrastructure/vitrine"
API_HOST = "api.opendatabrasil.org"
PORTAL_HOST = "beta.opendatabrasil.org"


def docker(*args: str) -> str:
    """Executa Docker com argumentos locais e exibe o erro do comando."""
    try:
        return subprocess.check_output(  # noqa: S603 -- argumentos locais controlados, sem shell
            [shutil.which("docker") or "/usr/bin/docker", *args],
            text=True,
            stderr=subprocess.STDOUT,
        ).strip()
    except subprocess.CalledProcessError as error:
        raise RuntimeError(error.output.strip()) from error


def container(stack: ExitStack, name: str, image: str, *args: str) -> None:
    """Registra a limpeza antes de tentar iniciar o contêiner."""
    docker("create", "--name", name, *args, image)
    stack.callback(docker, "rm", "-fv", name)
    docker("start", name)


def request(
    port: int, host: str, path: str, *, method: str = "GET", body: bytes | None = None
) -> tuple[int, str, HTTPMessage]:
    """Envia o Host público à porta HTTP local sem seguir redirecionamentos."""
    conn = HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request(method, path, body=body, headers={"Host": host})
        response = conn.getresponse()
        return response.status, response.read().decode(), response.headers
    finally:
        conn.close()


def check_routes(port: int) -> None:
    """Verifica os destinos públicos, as recusas e o hostname do portal."""
    for path, upstream in [
        ("/api/v1/release", "api-externa"),
        ("/health", "api-externa"),
        # Documentação interativa (adendo de 28/12/2026 à ADR-0066).
        ("/docs", "api-externa"),
        ("/docs/static/init.js?v=5.36.0", "api-externa"),
        ("/openapi.json", "api-externa"),
        # O Keycloak falso devolve o X-Forwarded-Proto recebido: precisa ser https.
        ("/auth/realms/odb/.well-known/openid-configuration", "keycloak https"),
        ("/auth/resources/teste/login/estilo.css", "keycloak https"),
    ]:
        status, body, headers = request(port, API_HOST, path)
        assert (status, body) == (200, upstream), path
        if path == "/docs":
            policy = headers["Content-Security-Policy"]
            assert policy is not None, path
            directives = [directive.split() for directive in policy.split(";")]
            scripts = [tokens for tokens in directives if tokens[:1] == ["script-src"]]
            assert scripts == [["script-src", "'self'"]], policy
        print(f"{path} → {upstream} (200)")

    for path in (
        "/auth/admin/",
        "/auth/realms/master/",
        "/auth/outro",
        "/admin",
        "/admin/retorno",
        "/redoc",
        "/docs.json",
        "/qualquer",
    ):
        status, body, _ = request(port, API_HOST, path)
        assert status == 404, (path, status, body)
        error = json.loads(body)["error"]
        assert error["code"] == "not_found", (path, body)
        assert error["message"], (path, body)
        print(f"{path} → JSON 404")

    path = "/api/v1/release"
    accepted = request(port, API_HOST, path, method="POST", body=b"x" * 64_000)
    assert accepted[:2] == (200, "api-externa")
    assert request(port, API_HOST, path, method="POST", body=b"x" * 65_537)[0] == 413
    print("Limite do corpo → 64 KB aceitos, 65.537 bytes recebem 413")
    assert request(port, API_HOST, path, method="TRACE")[0] == 405
    print("TRACE → 405")
    assert request(port, PORTAL_HOST, "/")[:2] == (200, "portal")
    print(f"{PORTAL_HOST} → portal (200)")
    for path in ("/admin", "/admin/retorno"):
        assert request(port, PORTAL_HOST, path)[0] == 404, path
        print(f"{PORTAL_HOST}{path} → 404")


def main() -> None:
    """Sobe o Caddy do Compose e três upstreams falsos em uma rede isolada."""
    pinned_image = re.search(
        r"(?m)^    image: (caddy@sha256:[0-9a-f]{64})$", (VITRINE / "compose.yaml").read_text()
    )
    assert pinned_image is not None, "imagem fixada do Caddy ausente no Compose"
    image = pinned_image[1]
    name = f"odb-api-externa-{uuid.uuid4().hex[:10]}"
    with tempfile.TemporaryDirectory(prefix=name) as temporary, ExitStack() as stack:
        work = Path(temporary)
        docker("network", "create", name)
        stack.callback(docker, "network", "rm", name)
        for service, port in [("api-externa", 8000), ("keycloak", 8080), ("portal", 3000)]:
            config = work / f"{service}.Caddyfile"
            reply = f"{service} {{header.X-Forwarded-Proto}}" if service == "keycloak" else service
            config.write_text(f'{{\n admin off\n}}\n:{port} {{\n respond "{reply}" 200\n}}\n')
            container(
                stack,
                f"{name}-{service}",
                image,
                "--network",
                name,
                "--network-alias",
                service,
                "-v",
                f"{config}:/etc/caddy/Caddyfile:ro",
            )
        proxy = f"{name}-proxy"
        container(
            stack,
            proxy,
            image,
            "--network",
            name,
            "-p",
            "127.0.0.1::80",
            "-e",
            f"ODB_API_EXTERNA_HOST={API_HOST}",
            "-v",
            f"{VITRINE / 'Caddyfile'}:/etc/caddy/Caddyfile:ro",
        )
        proxy_port = int(docker("port", proxy, "80/tcp").rsplit(":", 1)[1])
        for _ in range(50):
            try:
                if request(proxy_port, PORTAL_HOST, "/_odb/tick")[0] == 204:
                    break
            except OSError:
                pass
            time.sleep(0.1)
        else:
            raise RuntimeError(docker("logs", proxy))
        check_routes(proxy_port)
    print("Rotas da API externa verificadas. Contêineres e rede removidos.")


if __name__ == "__main__":
    main()
