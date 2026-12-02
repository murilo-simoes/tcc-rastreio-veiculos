"""Controles de transporte e de abuso da API (RNF05 e RNF08).

- Recusa do HTTP: atrás do túnel da Cloudflare a API recebe o protocolo usado pelo
  cliente no cabeçalho X-Forwarded-Proto. Pedidos feitos por HTTP são redirecionados
  (308) para o mesmo endereço em HTTPS. Sem o cabeçalho (acesso local ou testes),
  nada muda.
- Limite de tentativas de login: depois de 5 senhas erradas em 15 minutos para o
  mesmo e-mail, novos logins desse e-mail recebem 429 até a janela expirar. O
  controle fica em memória, o que basta para a API com um único processo.
- Origens do CORS: lidas da variável CORS_ORIGENS (lista separada por vírgulas).
"""

import os
import threading
import time
from collections import defaultdict, deque

from fastapi import Request
from fastapi.responses import RedirectResponse

MAX_FALHAS = 5
JANELA_SEGUNDOS = 15 * 60

ORIGENS_PADRAO = "https://rastreio.murilosimoes.com.br"
# Flutter web em desenvolvimento roda em localhost com porta variável
ORIGEM_LOCAL_REGEX = r"http://(localhost|127\.0\.0\.1)(:\d+)?"


def origens_cors() -> list[str]:
    valor = os.getenv("CORS_ORIGENS", ORIGENS_PADRAO)
    return [o.strip() for o in valor.split(",") if o.strip()]


async def redirecionar_http(request: Request, call_next):
    if request.headers.get("x-forwarded-proto", "").lower() == "http":
        return RedirectResponse(
            str(request.url.replace(scheme="https")), status_code=308
        )
    return await call_next(request)


class LimiteTentativas:
    """Conta falhas de login por chave (e-mail) numa janela deslizante."""

    def __init__(
        self,
        maximo: int = MAX_FALHAS,
        janela: float = JANELA_SEGUNDOS,
        relogio=time.monotonic,
    ):
        self.maximo, self.janela, self.relogio = maximo, janela, relogio
        self._falhas: dict[str, deque] = defaultdict(deque)
        self._trava = threading.Lock()

    def _limpar(self, chave: str, agora: float) -> deque:
        fila = self._falhas[chave]
        while fila and agora - fila[0] >= self.janela:
            fila.popleft()
        return fila

    def segundos_bloqueado(self, chave: str) -> int:
        """0 se a chave pode tentar; senão, segundos até liberar."""
        with self._trava:
            agora = self.relogio()
            fila = self._limpar(chave, agora)
            if len(fila) < self.maximo:
                return 0
            return max(1, int(self.janela - (agora - fila[0])) + 1)

    def registrar_falha(self, chave: str) -> None:
        with self._trava:
            self._limpar(chave, self.relogio()).append(self.relogio())

    def limpar(self, chave: str) -> None:
        with self._trava:
            self._falhas.pop(chave, None)


limite_login = LimiteTentativas()
