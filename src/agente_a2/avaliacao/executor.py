"""Executor da avaliação ponta a ponta do A2 sobre um dataset JSON."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo

from ..agente import AgenteA2
from ..repositorio import RepositorioMemoria
from .dataset import Caso, Dataset
from .juiz import Juiz, JulgamentoCaso
from .metricas_ir import MetricasIR, calcular_metricas_ir, extrair_ranking


@dataclass
class ResultadoCaso:
    caso: Caso
    resposta: str
    base_obtida: str | None
    ids_trechos: list[str]
    ids_recuperados: list[str]
    contextos: list[str]
    modo: str | None
    cobertura: str | None
    usou_llm: bool
    latencia_agente_ms: int
    metricas_ir: MetricasIR
    julgamento: JulgamentoCaso | None = None
    latencia_juiz_ms: int = 0
    erro: str | None = None


@dataclass
class ResultadoExecucao:
    dataset: Dataset
    dataset_path: Path | None
    dataset_sha256: str | None
    casos: list[ResultadoCaso]
    modelo_agente: str | None
    modelo_juiz: str | None
    filtros: dict[str, Any] = field(default_factory=dict)
    limiares_rag: dict[str, Any] = field(default_factory=dict)
    duracao_s: float = 0.0
    criado_em: str = ""


def _agente_sem_registro(agente: AgenteA2) -> AgenteA2:
    """Clona as dependências do agente sem banco de interações para não poluir dados/interacoes.db."""
    dep = agente.dep
    cfg_eval = replace(agente.config, registrar_interacoes=False)
    repo = dep.repositorio if isinstance(dep.repositorio, RepositorioMemoria) else None
    return AgenteA2(
        db=None,
        llm=dep.llm,
        store=dep.recuperador.store,
        embedder=dep.recuperador.embedder,
        repositorio=repo,
        config=cfg_eval,
        registro=None,
        llm_planejador=dep.llm_planejador,
    )


def _montar_tarefa(caso: Caso, data_ref_iso: str, id_colaborador: int = 42) -> dict[str, Any]:
    id_t = f"t-eval-{uuid.uuid4().hex[:8]}"
    payload: dict[str, Any] = {"pergunta": caso.pergunta, "intencao": caso.intencao}
    if caso.historico_resumo:
        payload["historico_resumo"] = caso.historico_resumo
    return {
        "protocolo": "sinergia/1",
        "id_mensagem": id_t,
        "tipo": "TAREFA",
        "acao": caso.acao,
        "origem": "A0",
        "destino": "A2",
        "correlacao": {"id_caso": None, "thread_id": f"eval-{caso.id}", "id_tarefa": id_t},
        "contexto": {
            "id_colaborador": id_colaborador,
            "id_empresa": 1,
            "perfil": caso.perfil or "colaborador",
            "canal": "chat",
            "data_hora": data_ref_iso,
        },
        "payload": payload,
    }


def _contextos_do_caso(agente: AgenteA2, ids_trechos: list[str], telemetria: dict, data_ref) -> list[str]:
    ids_ctx = list(ids_trechos)
    if not ids_ctx:
        candidatos = (telemetria.get("diag") or {}).get("candidatos") or []
        ids_ctx = [
            c["id"]
            for c in candidatos
            if c.get("id") and c.get("situacao") in {"escolhido", "relacionado"}
        ]
    if not ids_ctx:
        return []
    trechos = agente.dep.recuperador.por_ids(ids_ctx, data_ref)
    mapa = {t.id_pergunta: t.texto_para_prompt() for t in trechos}
    return [mapa[i] for i in ids_ctx if i in mapa]


def executar_avaliacao(
    dataset: Dataset,
    agente: AgenteA2,
    juiz: Juiz | None = None,
    *,
    limite: int | None = None,
    so_revisados: bool = False,
    tipos: list[str] | None = None,
    pausa_s: float = 0.0,
    progresso: Callable[[int, int, str], None] | None = None,
    dataset_path: Path | None = None,
    dataset_sha256: str | None = None,
) -> ResultadoExecucao:
    inicio_total = time.perf_counter()
    agente_eval = _agente_sem_registro(agente)
    cfg = agente_eval.config
    tz = ZoneInfo(cfg.fuso)
    data_ref_iso = datetime(
        dataset.data_referencia.year,
        dataset.data_referencia.month,
        dataset.data_referencia.day,
        9,
        0,
        0,
        tzinfo=tz,
    ).isoformat(timespec="seconds")

    casos_filtrados = list(dataset.casos)
    if so_revisados:
        casos_filtrados = [c for c in casos_filtrados if c.revisado]
    if tipos:
        permitidos = set(tipos)
        casos_filtrados = [c for c in casos_filtrados if c.tipo in permitidos]
    if limite is not None and limite > 0:
        casos_filtrados = casos_filtrados[:limite]

    resultados: list[ResultadoCaso] = []
    total = len(casos_filtrados)
    chamou_juiz = False

    for idx, caso in enumerate(casos_filtrados, start=1):
        tarefa = _montar_tarefa(caso, data_ref_iso)
        exe = agente_eval.executar_detalhado(tarefa, origem="avaliacao")
        res = exe.resultado
        tel = exe.telemetria or {}
        payload = res.payload or {}

        resposta = " ".join(s.texto for s in res.saidas if s.texto).strip()
        ids_trechos = list(payload.get("ids_trechos") or [])
        base_obtida = payload.get("base")
        modo = tel.get("modo")
        cobertura = payload.get("cobertura") or tel.get("cobertura")
        usou_llm = bool(res.decisao.usou_llm) if res.decisao else False
        ranking = extrair_ranking(tel, ids_trechos)
        contextos = _contextos_do_caso(agente_eval, ids_trechos, tel, dataset.data_referencia)

        metricas_ir = calcular_metricas_ir(
            caso.esperado,
            ranking=ranking,
            ids_trechos=ids_trechos,
            base_obtida=base_obtida,
            resposta=resposta,
            contextos=contextos,
            modo=modo,
            cobertura=cobertura,
        )

        erro_caso: str | None = res.erro.mensagem if res.erro else None
        julgamento: JulgamentoCaso | None = None
        lat_juiz = 0

        if juiz is not None and caso.esperado.deve_responder:
            if chamou_juiz and pausa_s > 0:
                time.sleep(pausa_s)
            chamou_juiz = True
            julgamento, erro_j, lat_juiz = juiz.julgar(
                pergunta=caso.pergunta,
                resposta=resposta,
                resposta_referencia=caso.esperado.resposta_referencia,
                fatos_obrigatorios=caso.esperado.fatos_obrigatorios,
                contextos=contextos,
            )
            if erro_j:
                erro_caso = f"{erro_caso}; {erro_j}" if erro_caso else erro_j

        resultados.append(
            ResultadoCaso(
                caso=caso,
                resposta=resposta,
                base_obtida=base_obtida,
                ids_trechos=ids_trechos,
                ids_recuperados=ranking,
                contextos=contextos,
                modo=modo,
                cobertura=cobertura,
                usou_llm=usou_llm,
                latencia_agente_ms=exe.latencia_ms,
                metricas_ir=metricas_ir,
                julgamento=julgamento,
                latencia_juiz_ms=lat_juiz,
                erro=erro_caso,
            )
        )
        if progresso is not None:
            progresso(idx, total, caso.id)

    duracao_s = round(time.perf_counter() - inicio_total, 2)
    limiares = {
        "cosseno": cfg.limiar_cosseno_efetivo(),
        "bm25": cfg.limiar_bm25,
        "pontuacao": cfg.limiar_pontuacao,
        "margem_relativa": cfg.margem_relativa,
        "peso_vetorial": cfg.peso_vetorial,
        "top_k": cfg.top_k,
        "rag_reescrita": cfg.rag_reescrita,
        "rag_complemento": cfg.rag_complemento,
    }
    return ResultadoExecucao(
        dataset=dataset,
        dataset_path=dataset_path,
        dataset_sha256=dataset_sha256,
        casos=resultados,
        modelo_agente=agente_eval.dep.llm.nome if agente_eval.dep.llm else "extrativo",
        modelo_juiz=juiz.modelo if juiz else None,
        filtros={"limite": limite, "so_revisados": so_revisados, "tipos": tipos or []},
        limiares_rag=limiares,
        duracao_s=duracao_s,
        criado_em=datetime.now(tz).isoformat(timespec="seconds"),
    )
