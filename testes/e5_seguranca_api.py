"""E5 - Testes de segurança e de controle de acesso da API publicada.

Roda DENTRO do contêiner da API (usa o mesmo código, o banco e o segredo JWT),
mas faz as requisições pela URL pública, através do túnel HTTPS da Cloudflare,
como faria um cliente externo. Cria dois usuários de teste temporários
(administrador e operador), com senhas aleatórias que não são exibidas, e os
remove ao final.

Uso: docker exec -e API_PUBLICA=https://... rastreio_api python /tmp/e5_seguranca_api.py
"""

import json
import os
import secrets
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

import jwt
from sqlalchemy import select

from app.auth import ALGORITHM, SECRET_KEY, hash_senha
from app.database import SessionLocal
from app.models import Usuario, VeiculoFurtado

BASE = os.environ["API_PUBLICA"].rstrip("/")


class _SemRedirecionar(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None  # devolve o 301/302 em vez de segui-lo


ABRIR = urllib.request.build_opener(_SemRedirecionar).open
CHAVE = os.environ["IOT_DEVICE_KEY"]
resultados = []


def req(metodo, caminho, corpo=None, cabecalhos=None, base=BASE):
    dados = json.dumps(corpo).encode() if corpo is not None else None
    h = {"Content-Type": "application/json", "User-Agent": "tcc-e5-testes/1.0"}
    h.update(cabecalhos or {})
    r = urllib.request.Request(base + caminho, data=dados, method=metodo, headers=h)
    t0 = time.perf_counter()
    try:
        with ABRIR(r, timeout=20) as resp:
            return (
                resp.status,
                resp.read().decode(errors="replace"),
                dict(resp.headers),
                time.perf_counter() - t0,
            )
    except urllib.error.HTTPError as e:
        return (
            e.code,
            e.read().decode(errors="replace"),
            dict(e.headers),
            time.perf_counter() - t0,
        )


def caso(ident, descricao, esperado, obtido, detalhe=""):
    ok = (
        obtido in esperado
        if isinstance(esperado, (list, tuple, set))
        else obtido == esperado
    )
    resultados.append(
        {
            "id": ident,
            "caso": descricao,
            "esperado": esperado,
            "obtido": obtido,
            "aprovado": ok,
            "detalhe": detalhe,
        }
    )
    print(
        f"{ident} {'OK ' if ok else 'FALHOU'} "
        f"esperado={esperado} obtido={obtido} {detalhe}",
        flush=True,
    )


# ---------------------------------------------------------------- preparação ----
senha_adm, senha_op = secrets.token_urlsafe(16), secrets.token_urlsafe(16)
sufixo = secrets.token_hex(3)
with SessionLocal() as db:
    adm = Usuario(
        nome="Teste E5 admin",
        email=f"e5-admin-{sufixo}@tcc-teste.com.br",
        senha_hash=hash_senha(senha_adm),
        perfil="administrador",
    )
    op = Usuario(
        nome="Teste E5 operador",
        email=f"e5-op-{sufixo}@tcc-teste.com.br",
        senha_hash=hash_senha(senha_op),
        perfil="operador",
    )
    db.add_all([adm, op])
    db.commit()
    db.refresh(adm)
    db.refresh(op)
    ids_teste = (adm.id_usuario, op.id_usuario)
    emails = (adm.email, op.email)

try:

    def token(email, senha):
        s, corpo, _, _ = req("POST", "/auth/login", {"email": email, "senha": senha})
        return json.loads(corpo)["access_token"] if s == 200 else None

    tk_adm, tk_op = token(emails[0], senha_adm), token(emails[1], senha_op)
    A = {"Authorization": f"Bearer {tk_adm}"}
    OP = {"Authorization": f"Bearer {tk_op}"}

    # ---- autenticação do dispositivo (POST /deteccoes) ----
    det = {"placa": "TST0E05", "confianca_leitura": 90.0, "id_camera": 1}
    caso("S01", "Detecção sem X-Device-Key", 401, req("POST", "/deteccoes", det)[0])
    caso(
        "S02",
        "Detecção com chave de dispositivo errada",
        401,
        req("POST", "/deteccoes", det, {"X-Device-Key": "chave-errada"})[0],
    )
    caso(
        "S03",
        "Detecção com confiança fora de 0-100",
        422,
        req(
            "POST",
            "/deteccoes",
            {**det, "confianca_leitura": 150},
            {"X-Device-Key": CHAVE},
        )[0],
    )
    caso(
        "S04",
        "Detecção de câmera inexistente",
        404,
        req("POST", "/deteccoes", {**det, "id_camera": 99999}, {"X-Device-Key": CHAVE})[
            0
        ],
    )
    s, corpo, _, _ = req(
        "POST",
        "/deteccoes",
        {**det, "placa": "ABC1234' OR '1'='1"},
        {"X-Device-Key": CHAVE},
    )
    gerou = s == 200 and json.loads(corpo).get("alerta_gerado")
    caso(
        "S05",
        "Placa com tentativa de injeção SQL",
        (200, 422),
        s,
        f"alerta_gerado={bool(gerou)}",
    )

    # ---- autenticação de usuários ----
    caso("S06", "Consulta sem token", (401, 403), req("GET", "/veiculos-furtados")[0])
    falso = jwt.encode(
        {
            "sub": str(ids_teste[0]),
            "perfil": "administrador",
            "exp": datetime.now(timezone.utc) + timedelta(hours=1),
        },
        "segredo-errado",
        algorithm=ALGORITHM,
    )
    caso(
        "S07",
        "Token assinado com segredo errado",
        401,
        req(
            "GET", "/veiculos-furtados", cabecalhos={"Authorization": f"Bearer {falso}"}
        )[0],
    )
    expirado = jwt.encode(
        {
            "sub": str(ids_teste[0]),
            "perfil": "administrador",
            "exp": datetime.now(timezone.utc) - timedelta(minutes=1),
        },
        SECRET_KEY,
        algorithm=ALGORITHM,
    )
    caso(
        "S08",
        "Token expirado (assinatura válida)",
        401,
        req(
            "GET",
            "/veiculos-furtados",
            cabecalhos={"Authorization": f"Bearer {expirado}"},
        )[0],
    )
    caso(
        "S09",
        "Login com senha errada",
        401,
        req("POST", "/auth/login", {"email": emails[1], "senha": "senha-errada-123"})[
            0
        ],
    )

    # ---- autorização por perfil ----
    novo = {
        "placa": "TST9E05",
        "marca": "Teste",
        "modelo": "E5",
        "cor": "Cinza",
        "ano": 2020,
        "data_furto": "2026-12-01",
        "num_boletim_ocorrencia": f"E5-{sufixo}",
    }
    caso(
        "S10",
        "Operador cadastra veículo (somente admin)",
        403,
        req("POST", "/veiculos-furtados", novo, OP)[0],
    )
    caso(
        "S11",
        "Operador abre prévia de câmera (somente admin)",
        403,
        req("GET", "/cameras/1/preview", cabecalhos=OP)[0],
    )
    caso(
        "S12",
        "Operador cria usuário (somente admin)",
        403,
        req(
            "POST",
            "/auth/usuarios",
            {
                "nome": "x",
                "email": f"x-{sufixo}@tcc-teste.com.br",
                "senha": "12345678a",
                "perfil": "administrador",
            },
            OP,
        )[0],
    )
    caso(
        "S13",
        "Operador consulta alertas",
        200,
        req("GET", "/alertas", cabecalhos=OP)[0],
    )
    s, corpo, _, _ = req("POST", "/veiculos-furtados", novo, A)
    caso("S14", "Administrador cadastra veículo", 201, s)
    if s == 201:
        caso(
            "S15",
            "Administrador exclui o veículo de teste",
            204,
            req(
                "DELETE",
                f"/veiculos-furtados/{json.loads(corpo)['id_veiculo']}",
                cabecalhos=A,
            )[0],
        )

    # ---- transporte e limites ----
    s, _, h, _ = req("GET", "/docs", base=BASE.replace("https://", "http://"))
    caso(
        "S16",
        "Acesso por HTTP sem TLS",
        (301, 302, 307, 308, 403),
        s,
        f"Location={h.get('Location', h.get('location', '-'))}",
    )
    codigos = [
        req("POST", "/auth/login", {"email": emails[1], "senha": f"errada-{i}"})[0]
        for i in range(20)
    ]
    caso(
        "S17",
        "20 tentativas de login erradas seguidas",
        "bloqueio (429)",
        "bloqueio (429)" if 429 in codigos else "sem bloqueio",
        f"códigos={sorted(set(codigos))}; primeiro 429 na tentativa "
        f"{codigos.index(429) + 1 if 429 in codigos else '-'}",
    )
    malicioso = "https://exemplo-malicioso.test"
    _, _, h, _ = req(
        "GET", "/veiculos-furtados", cabecalhos={**OP, "Origin": malicioso}
    )
    permitido = h.get(
        "access-control-allow-origin", h.get("Access-Control-Allow-Origin")
    )
    caso(
        "S18",
        "CORS para origem desconhecida",
        "restrito",
        "restrito" if permitido not in ("*", malicioso) else f"liberado ({permitido})",
        f"Access-Control-Allow-Origin={permitido or '-'}",
    )
finally:
    with SessionLocal() as db:
        for i in ids_teste:
            u = db.get(Usuario, i)
            if u:
                db.delete(u)
        for v in db.scalars(
            select(VeiculoFurtado).where(VeiculoFurtado.placa == "TST9E05")
        ).all():
            db.delete(v)
        db.commit()

# ---- token de usuário removido ----
caso(
    "S19",
    "Token de usuário já removido",
    401,
    req("GET", "/veiculos-furtados", cabecalhos=OP)[0],
)
json.dump(resultados, open("/tmp/e5_resultado.json", "w"), ensure_ascii=False, indent=2)
print("APROVADOS", sum(r["aprovado"] for r in resultados), "de", len(resultados))
