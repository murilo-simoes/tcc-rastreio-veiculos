"""E4 - Latência da captura até o alerta chegar ao cliente, com o fluxo completo.

Roda no PC do operador. Consulta GET /alertas a cada 1 s, como o aplicativo, pela
URL pública, e registra o instante (UTC, corrigido por NTP) em que cada alerta novo
aparece pela primeira vez. Depois cruza com:
  - avistamento.data_hora: instante da captura do quadro que confirmou a placa
    (relógio do Raspberry Pi, sincronizado por NTP, horário de Brasília);
  - alerta.data_envio: instante em que a API gravou o alerta (relógio do servidor, UTC).
O relógio deste PC é corrigido por um cliente SNTP (a.st1.ntp.br) no início e no fim.

Uso: python e4_latencia_tela.py <api> <email> <saida.json> [n_alertas] [limite_s]
A senha do usuário de teste vem da variável de ambiente E4_SENHA.
"""

import json
import os
import socket
import statistics
import struct
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone

API, EMAIL, SAIDA = sys.argv[1].rstrip("/"), sys.argv[2], sys.argv[3]
N_ALVO = int(sys.argv[4]) if len(sys.argv) > 4 else 30
LIMITE = float(sys.argv[5]) if len(sys.argv) > 5 else 1200
INTERVALO = 1.0  # o aplicativo consulta a cada 1 s
BRT = timezone(timedelta(hours=-3))


def offset_ntp(servidor="a.st1.ntp.br", amostras=5):
    """Offset (s) a somar ao relógio local para obter a hora NTP (SNTP, RFC 4330)."""
    res = []
    for _ in range(amostras):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(3)
        pacote = b"\x1b" + 47 * b"\0"
        t0 = time.time()
        s.sendto(pacote, (servidor, 123))
        dados, _ = s.recvfrom(48)
        t3 = time.time()
        s.close()
        sec, frac, sec2, frac2 = struct.unpack("!II", dados[32:40]) + struct.unpack(
            "!II", dados[40:48]
        )
        t1 = sec - 2208988800 + frac / 2**32
        t2 = sec2 - 2208988800 + frac2 / 2**32
        res.append(((t1 - t0) + (t2 - t3)) / 2)
        time.sleep(0.3)
    return statistics.median(res)


def chamar(metodo, caminho, corpo=None, token=None):
    h = {"Content-Type": "application/json", "User-Agent": "tcc-e4-latencia/1.0"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    r = urllib.request.Request(
        API + caminho,
        method=metodo,
        headers=h,
        data=json.dumps(corpo).encode() if corpo else None,
    )
    with urllib.request.urlopen(r, timeout=10) as resp:
        return json.loads(resp.read())


off_ini = offset_ntp()
token = chamar(
    "POST", "/auth/login", {"email": EMAIL, "senha": os.environ["E4_SENHA"]}
)["access_token"]
vistos = {a["id_alerta"] for a in chamar("GET", "/alertas", token=token)}
print(
    f"offset NTP inicial {off_ini * 1000:.1f} ms; "
    f"{len(vistos)} alertas antigos ignorados",
    flush=True,
)

novos, rtts, inicio = {}, [], time.time()
while len(novos) < N_ALVO and time.time() - inicio < LIMITE:
    t_req = time.time()
    lista = chamar("GET", "/alertas", token=token)
    t_resp = time.time()
    rtts.append(t_resp - t_req)
    for a in lista:
        if a["id_alerta"] not in vistos:
            vistos.add(a["id_alerta"])
            novos[a["id_alerta"]] = {"t_cliente": t_resp, "alerta": a}
            print(f"alerta {a['id_alerta']} visto ({len(novos)}/{N_ALVO})", flush=True)
    time.sleep(max(0.0, INTERVALO - (time.time() - t_req)))
off_fim = offset_ntp()
off = (off_ini + off_fim) / 2

linhas = []
for ida, d in sorted(novos.items()):
    av = d["alerta"]["avistamento"]
    t_cap = datetime.fromisoformat(av["data_hora"]).replace(tzinfo=BRT).timestamp()
    t_api = (
        datetime.fromisoformat(d["alerta"]["data_envio"])
        .replace(tzinfo=timezone.utc)
        .timestamp()
    )
    t_cli = d["t_cliente"] + off
    linhas.append(
        {
            "id_alerta": ida,
            "id_camera": av.get("id_camera"),
            "captura_ate_api_s": round(t_api - t_cap, 3),
            "api_ate_cliente_s": round(t_cli - t_api, 3),
            "captura_ate_cliente_s": round(t_cli - t_cap, 3),
        }
    )


def est(v):
    v = sorted(v)
    q = statistics.quantiles(v, n=4) if len(v) > 1 else [v[0]] * 3
    return {
        "n": len(v),
        "mediana": round(statistics.median(v), 3),
        "q1": round(q[0], 3),
        "q3": round(q[2], 3),
        "media": round(statistics.mean(v), 3),
        "dp": round(statistics.pstdev(v), 3),
        "min": round(v[0], 3),
        "max": round(v[-1], 3),
    }


resumo = {
    "offset_ntp_pc_ms": {
        "inicio": round(off_ini * 1000, 1),
        "fim": round(off_fim * 1000, 1),
    },
    "rtt_consulta_s": est(rtts),
    "etapas": {
        k: est([linha[k] for linha in linhas])
        for k in ("captura_ate_api_s", "api_ate_cliente_s", "captura_ate_cliente_s")
    }
    if linhas
    else {},
    "execucoes": linhas,
}
json.dump(resumo, open(SAIDA, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print(
    json.dumps(
        {k: v for k, v in resumo.items() if k != "execucoes"},
        ensure_ascii=False,
        indent=1,
    )
)
