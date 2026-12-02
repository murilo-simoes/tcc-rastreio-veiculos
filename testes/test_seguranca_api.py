"""TU09 - RNF05 e RNF08: HTTP redirecionado, limite de tentativas de login e CORS."""

import sys
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.auth import hash_senha
from app.database import Base, get_db
from app.main import app
from app.models import Usuario
from app.seguranca import LimiteTentativas, limite_login

EMAIL, SENHA = "limite@teste.com", "senha-certa-123"


def _cliente():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(
            Usuario(
                nome="Limite",
                email=EMAIL,
                senha_hash=hash_senha(SENHA),
                perfil="operador",
            )
        )
        db.commit()

    def test_db():
        with Session(engine) as db:
            yield db

    app.dependency_overrides[get_db] = test_db
    return TestClient(app), engine


def test_bloqueia_login_apos_cinco_falhas():
    cliente, engine = _cliente()
    limite_login.limpar(EMAIL)
    try:
        codigos = [
            cliente.post(
                "/auth/login", json={"email": EMAIL, "senha": f"errada-{i}"}
            ).status_code
            for i in range(5)
        ]
        assert codigos == [401] * 5
        bloqueado = cliente.post("/auth/login", json={"email": EMAIL, "senha": SENHA})
        assert (
            bloqueado.status_code == 429 and int(bloqueado.headers["Retry-After"]) > 0
        )
        # outro e-mail não é afetado
        assert (
            cliente.post(
                "/auth/login", json={"email": "outro@teste.com", "senha": "x"}
            ).status_code
            == 401
        )
    finally:
        limite_login.limpar(EMAIL)
        app.dependency_overrides.clear()
        engine.dispose()


def test_login_certo_zera_as_falhas():
    cliente, engine = _cliente()
    limite_login.limpar(EMAIL)
    try:
        for i in range(4):
            cliente.post("/auth/login", json={"email": EMAIL, "senha": f"errada-{i}"})
        assert (
            cliente.post(
                "/auth/login", json={"email": EMAIL, "senha": SENHA}
            ).status_code
            == 200
        )
        for i in range(4):
            assert (
                cliente.post(
                    "/auth/login", json={"email": EMAIL, "senha": f"errada-{i}"}
                ).status_code
                == 401
            )
    finally:
        limite_login.limpar(EMAIL)
        app.dependency_overrides.clear()
        engine.dispose()


def test_bloqueio_expira_apos_a_janela():
    agora = [0.0]
    limite = LimiteTentativas(maximo=5, janela=900, relogio=lambda: agora[0])
    for _ in range(5):
        limite.registrar_falha("x")
    assert limite.segundos_bloqueado("x") > 0
    agora[0] = 899
    assert limite.segundos_bloqueado("x") > 0
    agora[0] = 900
    assert limite.segundos_bloqueado("x") == 0


def test_http_redirecionado_para_https():
    cliente = TestClient(app)
    r = cliente.get(
        "/docs", headers={"X-Forwarded-Proto": "http"}, follow_redirects=False
    )
    assert r.status_code == 308 and r.headers["location"].startswith("https://")
    assert (
        cliente.get("/docs", headers={"X-Forwarded-Proto": "https"}).status_code == 200
    )


def test_cors_so_para_a_origem_do_app():
    cliente = TestClient(app)
    ok = cliente.options(
        "/auth/login",
        headers={
            "Origin": "https://rastreio.murilosimoes.com.br",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert (
        ok.headers.get("access-control-allow-origin")
        == "https://rastreio.murilosimoes.com.br"
    )
    ruim = cliente.get("/docs", headers={"Origin": "https://exemplo-malicioso.test"})
    assert "access-control-allow-origin" not in ruim.headers
