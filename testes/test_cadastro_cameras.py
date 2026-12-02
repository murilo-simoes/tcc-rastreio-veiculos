"""TU07 - RF09: o administrador cadastra câmeras e muda sua situação.

Uma câmera inativa sai das zonas da KDE.
"""

import sys
from datetime import date, datetime
from decimal import Decimal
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
from app.models import Avistamento, VeiculoFurtado

ADMIN = SimpleNamespace(perfil="administrador")
OPERADOR = SimpleNamespace(perfil="operador")


def _cliente(usuario):
    """Cliente da API com banco SQLite em memória e o usuário já autenticado."""
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)

    def test_db():
        with Session(engine) as db:
            yield db

    app.dependency_overrides[get_db] = test_db
    app.dependency_overrides[usuario_atual] = lambda: usuario
    return TestClient(app), engine


def _camera(n):
    return {
        "descricao": f"Camera {n}",
        "latitude": -23.56 + n / 1000,
        "longitude": -46.65,
        "endereco": f"Rua {n}",
    }


def test_admin_cadastra_camera_e_operador_e_recusado():
    cliente, engine = _cliente(ADMIN)
    try:
        resposta = cliente.post("/cameras", json=_camera(1))
        assert resposta.status_code == 201, resposta.text
        assert resposta.json()["status"] == "ativa"
        app.dependency_overrides[usuario_atual] = lambda: OPERADOR
        assert cliente.post("/cameras", json=_camera(2)).status_code == 403
        assert len(cliente.get("/cameras").json()) == 1
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_camera_inativa_sai_das_zonas_da_kde():
    cliente, engine = _cliente(ADMIN)
    try:
        ids = [
            cliente.post("/cameras", json=_camera(n)).json()["id_camera"]
            for n in (1, 2, 3)
        ]
        with Session(engine) as db:
            veiculo = VeiculoFurtado(
                placa="ABC1D23",
                marca="Volkswagen",
                modelo="Gol",
                cor="Prata",
                ano=2019,
                data_furto=date(2026, 6, 15),
                num_boletim_ocorrencia="BO-TESTE-3",
                status="ativo",
            )
            db.add(veiculo)
            db.flush()
            for minuto, id_camera in ((0, ids[0]), (5, ids[1])):
                db.add(
                    Avistamento(
                        id_veiculo=veiculo.id_veiculo,
                        id_camera=id_camera,
                        data_hora=datetime(2026, 12, 1, 20, minuto),
                        confianca_leitura=Decimal("95.00"),
                    )
                )
            db.commit()
            id_veiculo = veiculo.id_veiculo
        assert (
            cliente.patch(
                f"/cameras/{ids[2]}/status", params={"novo_status": "quebrada"}
            ).status_code
            == 422
        )
        resposta = cliente.patch(
            f"/cameras/{ids[2]}/status", params={"novo_status": "inativa"}
        )
        assert resposta.status_code == 200 and resposta.json()["status"] == "inativa"
        rota = cliente.post(f"/rotas/{id_veiculo}/gerar")
        assert rota.status_code == 201, rota.text
        assert sorted(z["id_camera"] for z in rota.json()["zonas_kde"]) == ids[:2]
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
