"""Testes das correções feitas após a banca (01/12/2026).

1. Normalização das placas no dispositivo de borda: leituras válidas não podem
   ser alteradas (placas antigas viravam Mercosul).
2. Matriz de Markov com suavização de Laplace: toda linha soma 1.
"""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "iot"))
sys.path.insert(0, str(RAIZ / "backend"))

import reconhecedor_placa as rp  # noqa: E402
from app.rotas_probabilisticas import MatrizTransicao, contar_transicoes  # noqa: E402


@pytest.mark.parametrize(
    "lida, esperada",
    [
        ("ABC1234", "ABC1234"),  # antiga válida: não muda (antes virava ABC1Z34)
        ("ABC-1204", "ABC1204"),  # separador removido, antiga válida
        ("ABC1D23", "ABC1D23"),  # Mercosul válida
        ("A8C1D23", "ABC1D23"),  # 8 na posição de letra -> B
        ("ABCID23", "ABC1D23"),  # I na posição de dígito -> 1
        ("POX4G2I", "POX4G21"),  # I no fim -> 1
        (
            "ABCI334",
            "ABC1334",
        ),  # inválida nos dois padrões; só a correção antiga valida
    ],
)
def test_normalizacao_preserva_leituras_validas(lida, esperada):
    assert rp._normalizar(lida) == esperada


def _av(veiculo, camera):
    return SimpleNamespace(id_veiculo=veiculo, id_camera=camera)


def test_matriz_de_transicao_normalizada():
    historico = [_av(1, 1), _av(1, 2), _av(1, 3), _av(2, 1), _av(2, 2), _av(3, 2)]
    m = MatrizTransicao(contar_transicoes(historico), cameras=[1, 2, 3])
    for origem in (1, 2, 3):
        assert sum(m.linha(origem).values()) == pytest.approx(1.0)
    # 1 -> 2 observada 2 vezes em 2: (2 + 1) / (2 + 3) = 0,6
    assert m.prob(1, 2) == pytest.approx(0.6)
    # transição nunca vista: (0 + 1) / (2 + 3) = 0,2 (antes: 0,5 fixo)
    assert m.prob(1, 3) == pytest.approx(0.2)
    # câmera sem histórico de saída: uniforme
    assert m.prob(3, 1) == pytest.approx(1 / 3)
