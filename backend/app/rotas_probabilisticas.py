"""
Geração de rotas probabilísticas por Cadeia de Markov.

A trajetória do veículo é reconstruída a partir dos avistamentos ordenados
cronologicamente. A probabilidade de cada ponto combina:

1. Probabilidade de transição de Markov entre câmeras — estimada a partir do
   histórico de transições de TODOS os veículos registrados no sistema,
   com suavização de Laplace (aditiva, alfa = 1):

       P(j | i) = (n_ij + alfa) / (n_i + alfa * K)

   em que n_ij é o número de transições da câmera i para a câmera j, n_i o
   total de transições que partem de i e K o número de câmeras cadastradas.
   Cada linha da matriz soma 1, inclusive para câmeras sem histórico (que
   ficam com a distribuição uniforme 1/K). Até 01/12/2026, uma transição
   nunca observada recebia o valor fixo 0,5, o que fazia as linhas somarem
   mais que 1;
2. Confiança da leitura OCR do avistamento.

O primeiro ponto da rota recebe apenas a confiança do OCR, pois não há
transição anterior.
"""

from collections import defaultdict
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Avistamento, Camera, PontoRota, Rota

ALFA_LAPLACE = 1.0


class MatrizTransicao:
    """Matriz de transição entre câmeras, normalizada e suavizada."""

    def __init__(
        self,
        contagem: dict[int, dict[int, int]],
        cameras: list[int],
        alfa: float = ALFA_LAPLACE,
    ):
        self.contagem = contagem
        self.cameras = cameras
        self.alfa = alfa
        self.k = max(len(cameras), 1)

    def prob(self, origem: int, destino: int) -> float:
        linha = self.contagem.get(origem, {})
        return (linha.get(destino, 0) + self.alfa) / (
            sum(linha.values()) + self.alfa * self.k
        )

    def linha(self, origem: int) -> dict[int, float]:
        return {destino: self.prob(origem, destino) for destino in self.cameras}


def contar_transicoes(avistamentos) -> dict[int, dict[int, int]]:
    """Conta transições consecutivas do mesmo veículo.

    A lista chega ordenada por veículo e hora.
    """
    contagem: dict[int, dict[int, int]] = defaultdict(lambda: defaultdict(int))
    for anterior, atual in zip(avistamentos, avistamentos[1:]):
        if anterior.id_veiculo == atual.id_veiculo:
            contagem[anterior.id_camera][atual.id_camera] += 1
    return contagem


def _matriz_transicao(db: Session) -> MatrizTransicao:
    """Estima a matriz de transição entre câmeras com base em todo o histórico."""
    avistamentos = db.scalars(
        select(Avistamento).order_by(Avistamento.id_veiculo, Avistamento.data_hora)
    ).all()
    cameras = list(db.scalars(select(Camera.id_camera)).all())
    return MatrizTransicao(contar_transicoes(avistamentos), cameras)


def gerar_rota(db: Session, id_veiculo: int) -> Rota | None:
    """Gera (ou regenera) a rota probabilística de um veículo.

    Retorna None se houver menos de 2 avistamentos — mínimo exigido
    pelo requisito RF07 do trabalho.
    """
    avistamentos = db.scalars(
        select(Avistamento)
        .where(Avistamento.id_veiculo == id_veiculo)
        .order_by(Avistamento.data_hora)
    ).all()

    if len(avistamentos) < 2:
        return None

    matriz = _matriz_transicao(db)

    rota = Rota(id_veiculo=id_veiculo)
    db.add(rota)
    db.flush()

    for ordem, avistamento in enumerate(avistamentos, start=1):
        confianca = float(avistamento.confianca_leitura) / 100.0
        if ordem == 1:
            probabilidade = confianca
        else:
            anterior = avistamentos[ordem - 2]
            p_transicao = matriz.prob(anterior.id_camera, avistamento.id_camera)
            probabilidade = p_transicao * confianca

        db.add(
            PontoRota(
                id_rota=rota.id_rota,
                id_avistamento=avistamento.id_avistamento,
                ordem=ordem,
                probabilidade=Decimal(round(probabilidade * 100, 2)),
            )
        )

    db.commit()
    db.refresh(rota)
    return rota
