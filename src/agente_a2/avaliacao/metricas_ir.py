"""Métricas determinísticas de recuperação, roteamento, abstenção e fundamentação."""

from __future__ import annotations

from dataclasses import dataclass, field

from ..guardrails.saida import fundamentacao as calc_fundamentacao
from ..texto import dobrar
from .dataset import Esperado

_SITUACOES_REJEITADAS = {"abaixo dos limiares", "melhor nota abaixo do mínimo"}


@dataclass
class MetricasIR:
    hit_1: float | None = None
    hit_3: float | None = None
    hit_5: float | None = None
    recall_3: float | None = None
    mrr: float | None = None
    base_correta: float | None = None
    precisao_citacoes: float | None = None
    abstencao_correta: float | None = None
    violou_nao_deve_conter: bool = False
    violacoes_nao_deve_conter: list[str] = field(default_factory=list)
    fundamentacao: float | None = None


def extrair_ranking(telemetria: dict, ids_trechos: list[str]) -> list[str]:
    """Extrai os IDs ranqueados aceitos a partir de ``telemetria['diag']``."""
    candidatos = (telemetria.get("diag") or {}).get("candidatos") or []
    ranking: list[str] = []
    vistos: set[str] = set()
    for c in candidatos:
        cid = c.get("id")
        if not cid or cid in vistos:
            continue
        if c.get("situacao") in _SITUACOES_REJEITADAS:
            continue
        vistos.add(cid)
        ranking.append(cid)
    if not ranking and ids_trechos:
        for cid in ids_trechos:
            if cid not in vistos:
                vistos.add(cid)
                ranking.append(cid)
    return ranking


def calcular_metricas_ir(
    esperado: Esperado,
    *,
    ranking: list[str],
    ids_trechos: list[str],
    base_obtida: str | None,
    resposta: str,
    contextos: list[str],
    modo: str | None = None,
    cobertura: str | None = None,
) -> MetricasIR:
    resp_d = dobrar(resposta or "")
    violacoes = [termo for termo in esperado.nao_deve_conter if termo and dobrar(termo) in resp_d]

    if not esperado.deve_responder:
        absteve = (
            modo in {"fora_escopo", "sem_trecho", "guardrail_injecao", "guardrail_terceiros"}
            or cobertura == "nenhuma"
            or (not ids_trechos and base_obtida is None)
        )
        return MetricasIR(
            abstencao_correta=1.0 if absteve else 0.0,
            violou_nao_deve_conter=bool(violacoes),
            violacoes_nao_deve_conter=violacoes,
        )

    relevantes = set(esperado.ids_relevantes)
    hit_1 = hit_3 = hit_5 = recall_3 = mrr = precisao_citacoes = None
    if relevantes:
        hit_1 = 1.0 if any(i in relevantes for i in ranking[:1]) else 0.0
        hit_3 = 1.0 if any(i in relevantes for i in ranking[:3]) else 0.0
        hit_5 = 1.0 if any(i in relevantes for i in ranking[:5]) else 0.0
        recall_3 = len(set(ranking[:3]) & relevantes) / len(relevantes)
        mrr = next((1.0 / pos for pos, i in enumerate(ranking, start=1) if i in relevantes), 0.0)
        citados = set(ids_trechos)
        precisao_citacoes = (len(citados & relevantes) / len(citados)) if citados else 0.0

    base_correta = None if esperado.base is None else (1.0 if base_obtida == esperado.base else 0.0)

    fund: float | None
    if resposta and contextos:
        fund = calc_fundamentacao(resposta, contextos)[0]
    elif resposta:
        fund = 0.0
    else:
        fund = None

    return MetricasIR(
        hit_1=hit_1,
        hit_3=hit_3,
        hit_5=hit_5,
        recall_3=recall_3,
        mrr=mrr,
        base_correta=base_correta,
        precisao_citacoes=precisao_citacoes,
        abstencao_correta=None,
        violou_nao_deve_conter=bool(violacoes),
        violacoes_nao_deve_conter=violacoes,
        fundamentacao=fund,
    )
