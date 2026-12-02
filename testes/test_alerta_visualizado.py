"""TU06 - RF16: o operador marca um alerta como visualizado."""

import sys
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.auth import usuario_atual
from app.database import Base, get_db
from app.main import app
from app.models import Alerta, Avistamento, Camera, VeiculoFurtado


def _cliente_com_um_alerta():
    """Banco SQLite em memória com um alerta 'enviado'.

    Devolve (cliente, engine, id_alerta).
    """
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        veiculo = VeiculoFurtado(
            placa="ABC1D23",
            marca="Volkswagen",
            modelo="Gol",
            cor="Prata",
            ano=2019,
            data_furto=date(2026, 6, 15),
            num_boletim_ocorrencia="BO-TESTE-2",
            status="ativo",
        )
        camera = Camera(
            descricao="Camera 1",
            latitude=Decimal("-23.56"),
            longitude=Decimal("-46.65"),
            endereco="Rua de teste",
            status="ativa",
        )
        db.add_all([veiculo, camera])
        db.flush()
        avistamento = Avistamento(
            id_veiculo=veiculo.id_veiculo,
            id_camera=camera.id_camera,
            data_hora=datetime(2026, 12, 1, 20, 0),
            confianca_leitura=Decimal("95.00"),
        )
        db.add(avistamento)
        db.flush()
        alerta = Alerta(
            id_avistamento=avistamento.id_avistamento,
            status="enviado",
            data_envio=datetime(2026, 12, 1, 20, 0, 1),
        )
        db.add(alerta)
        db.commit()
        id_alerta = alerta.id_alerta

    def test_db():
        with Session(engine) as db:
            yield db

    app.dependency_overrides[get_db] = test_db
    app.dependency_overrides[usuario_atual] = lambda: object()
    return TestClient(app), engine, id_alerta


def test_marcar_alerta_como_visualizado():
    cliente, engine, id_alerta = _cliente_com_um_alerta()
    try:
        resposta = cliente.patch(f"/alertas/{id_alerta}/visualizar")
        assert resposta.status_code == 200, resposta.text
        assert resposta.json()["status"] == "visualizado"
        # a mudança fica gravada: a consulta filtrada por situação encontra o alerta
        lista = cliente.get("/alertas", params={"status_alerta": "visualizado"}).json()
        assert [a["id_alerta"] for a in lista] == [id_alerta]
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_marcar_alerta_inexistente_devolve_404():
    cliente, engine, id_alerta = _cliente_com_um_alerta()
    try:
        assert cliente.patch(f"/alertas/{id_alerta + 99}/visualizar").status_code == 404
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
