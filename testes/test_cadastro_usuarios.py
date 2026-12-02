"""TU08 - RF15: o administrador cria e lista usuários.

O usuário criado consegue entrar.
"""

import sys
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.auth import usuario_atual
from app.database import Base, get_db
from app.main import app

ADMIN = SimpleNamespace(perfil="administrador")
OPERADOR = SimpleNamespace(perfil="operador")
NOVO = {
    "nome": "Operadora Teste",
    "email": "Operadora@Teste.com",
    "senha": "senha-de-teste-123",
    "perfil": "operador",
}


def _cliente():
    """Cliente da API com banco SQLite em memória, sem usuário autenticado."""
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)

    def test_db():
        with Session(engine) as db:
            yield db

    app.dependency_overrides[get_db] = test_db
    return TestClient(app), engine


def test_admin_cria_usuario_que_consegue_entrar():
    cliente, engine = _cliente()
    try:
        app.dependency_overrides[usuario_atual] = lambda: ADMIN
        resposta = cliente.post("/auth/usuarios", json=NOVO)
        assert resposta.status_code == 201, resposta.text
        assert resposta.json()["email"] == "operadora@teste.com"
        assert "senha" not in resposta.json() and "senha_hash" not in resposta.json()
        assert cliente.post("/auth/usuarios", json=NOVO).status_code == 409
        assert [u["email"] for u in cliente.get("/auth/usuarios").json()] == [
            "operadora@teste.com"
        ]
        # sem a substituição, a autenticação volta a ser a real, por token JWT
        del app.dependency_overrides[usuario_atual]
        assert (
            cliente.post(
                "/auth/login", json={"email": NOVO["email"], "senha": "errada-123"}
            ).status_code
            == 401
        )
        login = cliente.post(
            "/auth/login", json={"email": NOVO["email"], "senha": NOVO["senha"]}
        )
        assert login.status_code == 200, login.text
        token = login.json()["access_token"]
        eu = cliente.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert eu.status_code == 200 and eu.json()["perfil"] == "operador"
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_operador_nao_cria_nem_lista_usuarios():
    cliente, engine = _cliente()
    try:
        app.dependency_overrides[usuario_atual] = lambda: OPERADOR
        assert cliente.post("/auth/usuarios", json=NOVO).status_code == 403
        assert cliente.get("/auth/usuarios").status_code == 403
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
