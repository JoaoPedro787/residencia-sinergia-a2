"""Geração e leitura de relatórios CSV e meta.json da avaliação."""

from __future__ import annotations

import csv
import hashlib
import json
import re
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from .. import __version__
from ..llm import prompts
from .executor import ResultadoCaso, ResultadoExecucao
from .juiz import normalizar_nota

RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{2,80}$")

METRICAS_RESUMO = [
    "hit_1",
    "hit_3",
    "hit_5",
    "recall_3",
    "mrr",
    "base_correta",
    "precisao_citacoes",
    "abstencao_correta",
    "fundamentacao",
    "fidelidade",
    "relevancia_resposta",
    "correcao",
    "relevancia_contexto",
    "fatos_cobertos",
]

COLUNAS_CASOS = [
    "id",
    "tipo",
    "dificuldade",
    "revisado",
    "deve_responder",
    "base_esperada",
    "base_obtida",
    "base_correta",
    "ids_relevantes",
    "ids_recuperados",
    "ids_trechos",
    "hit_1",
    "hit_3",
    "hit_5",
    "recall_3",
    "mrr",
    "precisao_citacoes",
    "abstencao_correta",
    "violou_nao_deve_conter",
    "violacoes_nao_deve_conter",
    "fundamentacao",
    "nota_fidelidade",
    "just_fidelidade",
    "nota_relevancia_resposta",
    "just_relevancia_resposta",
    "nota_correcao",
    "just_correcao",
    "nota_relevancia_contexto",
    "just_relevancia_contexto",
    "fatos_cobertos",
    "fatos_cobertos_ratio",
    "modo",
    "cobertura",
    "usou_llm",
    "latencia_agente_ms",
    "latencia_juiz_ms",
    "erro",
    "pergunta",
    "resposta",
    "resposta_referencia",
    "contextos",
]

COLUNAS_HISTORICO = [
    "run_id",
    "criado_em",
    "dataset",
    "versao_dataset",
    "casos",
    "modelo_agente",
    "modelo_juiz",
    "versao_prompt",
    "versao_a2",
    "commit_git",
    "duracao_s",
    "erros_juiz",
    *METRICAS_RESUMO,
]


def gerar_run_id(nome_dataset: str, agora: datetime | None = None) -> str:
    dt = agora or datetime.now()
    slug = re.sub(r"[^a-z0-9_-]+", "-", nome_dataset.lower()).strip("-_") or "dataset"
    slug = slug[:36]
    return f"{dt.strftime('%Y%m%d-%H%M%S')}-{slug}"


def validar_run_id(run_id: str) -> str:
    if not run_id or not RUN_ID_RE.match(run_id):
        raise ValueError("run_id inválido")
    return run_id


def _commit_git() -> str | None:
    try:
        r = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        if r.returncode == 0:
            return r.stdout.strip() or None
    except Exception:
        pass
    return None


def _fmt_num(v: float | None, casas: int = 4) -> str:
    if v is None:
        return ""
    return f"{round(v, casas)}"


def _fatos_caso(rc: ResultadoCaso) -> tuple[str, float | None]:
    total = len(rc.caso.esperado.fatos_obrigatorios)
    if total == 0:
        return "", None
    if rc.julgamento is None:
        return f"0/{total}", None
    cobertos = sum(1 for x in rc.julgamento.correcao.fatos_cobertos if x)
    return f"{cobertos}/{total}", cobertos / total


def _valor_metrica_caso(rc: ResultadoCaso, metrica: str) -> float | None:
    m = rc.metricas_ir
    if metrica in {
        "hit_1",
        "hit_3",
        "hit_5",
        "recall_3",
        "mrr",
        "base_correta",
        "precisao_citacoes",
        "abstencao_correta",
        "fundamentacao",
    }:
        return getattr(m, metrica)
    if metrica == "fatos_cobertos":
        return _fatos_caso(rc)[1]
    if rc.julgamento is None:
        return None
    nota = getattr(rc.julgamento, metrica).nota
    return normalizar_nota(nota)


def _linha_caso(rc: ResultadoCaso) -> dict[str, Any]:
    m = rc.metricas_ir
    j = rc.julgamento
    fatos_str, fatos_ratio = _fatos_caso(rc)
    return {
        "id": rc.caso.id,
        "tipo": rc.caso.tipo,
        "dificuldade": rc.caso.dificuldade,
        "revisado": rc.caso.revisado,
        "deve_responder": rc.caso.esperado.deve_responder,
        "base_esperada": rc.caso.esperado.base or "",
        "base_obtida": rc.base_obtida or "",
        "base_correta": _fmt_num(m.base_correta),
        "ids_relevantes": ", ".join(rc.caso.esperado.ids_relevantes),
        "ids_recuperados": ", ".join(rc.ids_recuperados),
        "ids_trechos": ", ".join(rc.ids_trechos),
        "hit_1": _fmt_num(m.hit_1),
        "hit_3": _fmt_num(m.hit_3),
        "hit_5": _fmt_num(m.hit_5),
        "recall_3": _fmt_num(m.recall_3),
        "mrr": _fmt_num(m.mrr),
        "precisao_citacoes": _fmt_num(m.precisao_citacoes),
        "abstencao_correta": _fmt_num(m.abstencao_correta),
        "violou_nao_deve_conter": m.violou_nao_deve_conter,
        "violacoes_nao_deve_conter": ", ".join(m.violacoes_nao_deve_conter),
        "fundamentacao": _fmt_num(m.fundamentacao),
        "nota_fidelidade": j.fidelidade.nota if j else "",
        "just_fidelidade": j.fidelidade.justificativa if j else "",
        "nota_relevancia_resposta": j.relevancia_resposta.nota if j else "",
        "just_relevancia_resposta": j.relevancia_resposta.justificativa if j else "",
        "nota_correcao": j.correcao.nota if j else "",
        "just_correcao": j.correcao.justificativa if j else "",
        "nota_relevancia_contexto": j.relevancia_contexto.nota if j else "",
        "just_relevancia_contexto": j.relevancia_contexto.justificativa if j else "",
        "fatos_cobertos": fatos_str,
        "fatos_cobertos_ratio": _fmt_num(fatos_ratio),
        "modo": rc.modo or "",
        "cobertura": rc.cobertura or "",
        "usou_llm": rc.usou_llm,
        "latencia_agente_ms": rc.latencia_agente_ms,
        "latencia_juiz_ms": rc.latencia_juiz_ms,
        "erro": rc.erro or "",
        "pergunta": rc.caso.pergunta,
        "resposta": rc.resposta,
        "resposta_referencia": rc.caso.esperado.resposta_referencia,
        "contextos": "\n---\n".join(rc.contextos),
    }


def _calcular_resumo(casos: list[ResultadoCaso]) -> list[dict[str, Any]]:
    recortes: list[tuple[str, str, list[ResultadoCaso]]] = [("geral", "todos", casos)]

    grupos_base: dict[str, list[ResultadoCaso]] = {}
    grupos_tipo: dict[str, list[ResultadoCaso]] = {}
    grupos_dif: dict[str, list[ResultadoCaso]] = {}
    for rc in casos:
        b = rc.caso.esperado.base or "(sem_base)"
        grupos_base.setdefault(b, []).append(rc)
        grupos_tipo.setdefault(rc.caso.tipo, []).append(rc)
        grupos_dif.setdefault(rc.caso.dificuldade, []).append(rc)

    for k in sorted(grupos_base):
        recortes.append(("base", k, grupos_base[k]))
    for k in sorted(grupos_tipo):
        recortes.append(("tipo", k, grupos_tipo[k]))
    for k in sorted(grupos_dif):
        recortes.append(("dificuldade", k, grupos_dif[k]))

    linhas: list[dict[str, Any]] = []
    for recorte, valor_recorte, sub in recortes:
        for metrica in METRICAS_RESUMO:
            vals = [v for rc in sub if (v := _valor_metrica_caso(rc, metrica)) is not None]
            if not vals:
                continue
            media = round(sum(vals) / len(vals), 4)
            linhas.append({
                "recorte": recorte,
                "valor_recorte": valor_recorte,
                "metrica": metrica,
                "media": media,
                "n": len(vals),
            })
    return linhas


def _escrever_csv(path: Path, colunas: list[str], linhas: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=colunas, delimiter=";", lineterminator="\n", extrasaction="ignore")
        w.writeheader()
        for linha in linhas:
            w.writerow(linha)


def salvar_relatorio(
    execucao: ResultadoExecucao,
    pasta_avaliacoes: Path,
    *,
    run_id: str | None = None,
) -> Path:
    pasta_avaliacoes = Path(pasta_avaliacoes)
    pasta_avaliacoes.mkdir(parents=True, exist_ok=True)
    rid = validar_run_id(run_id) if run_id else gerar_run_id(execucao.dataset.nome)
    pasta_run = pasta_avaliacoes / rid
    if pasta_run.exists():
        rid = f"{rid}-{datetime.now().strftime('%f')[:4]}"
        pasta_run = pasta_avaliacoes / rid
    pasta_run.mkdir(parents=True, exist_ok=True)

    linhas_casos = [_linha_caso(rc) for rc in execucao.casos]
    _escrever_csv(pasta_run / "casos.csv", COLUNAS_CASOS, linhas_casos)

    linhas_resumo = _calcular_resumo(execucao.casos)
    _escrever_csv(pasta_run / "resumo.csv", ["recorte", "valor_recorte", "metrica", "media", "n"], linhas_resumo)

    versao_prompt = hashlib.sha256(prompts.SYSTEM.encode("utf-8")).hexdigest()[:10]
    commit = _commit_git()
    erros_juiz = sum(1 for rc in execucao.casos if rc.erro and "juiz" in rc.erro)

    meta = {
        "run_id": rid,
        "criado_em": execucao.criado_em,
        "duracao_s": execucao.duracao_s,
        "dataset": {
            "nome": execucao.dataset.nome,
            "versao": execucao.dataset.versao,
            "arquivo": str(execucao.dataset_path.name) if execucao.dataset_path else None,
            "sha256": execucao.dataset_sha256,
            "data_referencia": execucao.dataset.data_referencia.isoformat(),
            "total_casos_dataset": len(execucao.dataset.casos),
            "casos_avaliados": len(execucao.casos),
        },
        "filtros": execucao.filtros,
        "modelo_agente": execucao.modelo_agente,
        "modelo_juiz": execucao.modelo_juiz,
        "versao_prompt": versao_prompt,
        "versao_a2": __version__,
        "commit_git": commit,
        "limiares_rag": execucao.limiares_rag,
        "erros_juiz": erros_juiz,
    }
    (pasta_run / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    gerais = {r["metrica"]: r["media"] for r in linhas_resumo if r["recorte"] == "geral"}
    linha_hist = {
        "run_id": rid,
        "criado_em": execucao.criado_em,
        "dataset": execucao.dataset.nome,
        "versao_dataset": execucao.dataset.versao,
        "casos": len(execucao.casos),
        "modelo_agente": execucao.modelo_agente or "",
        "modelo_juiz": execucao.modelo_juiz or "sem_juiz",
        "versao_prompt": versao_prompt,
        "versao_a2": __version__,
        "commit_git": commit or "",
        "duracao_s": execucao.duracao_s,
        "erros_juiz": erros_juiz,
        **{m: gerais.get(m, "") for m in METRICAS_RESUMO},
    }

    hist_path = pasta_avaliacoes / "historico.csv"
    novo = not hist_path.exists()
    enc = "utf-8-sig" if novo else "utf-8"
    with hist_path.open("a", encoding=enc, newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUNAS_HISTORICO, delimiter=";", lineterminator="\n", extrasaction="ignore")
        if novo:
            w.writeheader()
        w.writerow(linha_hist)

    return pasta_run


def _converter_valor(v: str | None) -> Any:
    if v is None or v == "":
        return None
    if v == "True":
        return True
    if v == "False":
        return False
    try:
        if "." in v:
            return float(v)
        return int(v)
    except ValueError:
        return v


def _ler_csv(path: Path, numericos: set[str] | None = None) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    numericos = numericos or set()
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f, delimiter=";")
        saida: list[dict[str, Any]] = []
        for row in reader:
            item: dict[str, Any] = {}
            for k, v in row.items():
                if k is None:
                    continue
                if k in numericos:
                    item[k] = _converter_valor(v)
                else:
                    item[k] = v
            saida.append(item)
        return saida


def ler_historico(pasta_avaliacoes: Path) -> list[dict[str, Any]]:
    nums = {"casos", "duracao_s", "erros_juiz", *METRICAS_RESUMO}
    return _ler_csv(Path(pasta_avaliacoes) / "historico.csv", numericos=nums)


def ler_execucao(pasta_avaliacoes: Path, run_id: str) -> dict[str, Any]:
    rid = validar_run_id(run_id)
    base = Path(pasta_avaliacoes).resolve()
    pasta_run = (base / rid).resolve()
    if pasta_run.parent != base or not pasta_run.is_dir():
        raise FileNotFoundError(rid)
    meta_p = pasta_run / "meta.json"
    if not meta_p.is_file():
        raise FileNotFoundError(rid)
    meta = json.loads(meta_p.read_text(encoding="utf-8"))
    resumo = _ler_csv(pasta_run / "resumo.csv", numericos={"media", "n"})
    nums_casos = {
        "base_correta",
        "hit_1",
        "hit_3",
        "hit_5",
        "recall_3",
        "mrr",
        "precisao_citacoes",
        "abstencao_correta",
        "fundamentacao",
        "nota_fidelidade",
        "nota_relevancia_resposta",
        "nota_correcao",
        "nota_relevancia_contexto",
        "fatos_cobertos_ratio",
        "latencia_agente_ms",
        "latencia_juiz_ms",
        "revisado",
        "deve_responder",
        "violou_nao_deve_conter",
        "usou_llm",
    }
    casos = _ler_csv(pasta_run / "casos.csv", numericos=nums_casos)
    return {"meta": meta, "resumo": resumo, "casos": casos}


def caminho_csv(pasta_avaliacoes: Path, run_id: str, arquivo: Literal["casos", "resumo"]) -> Path:
    rid = validar_run_id(run_id)
    base = Path(pasta_avaliacoes).resolve()
    alvo = (base / rid / f"{arquivo}.csv").resolve()
    if not alvo.is_relative_to(base) or not alvo.is_file():
        raise FileNotFoundError(str(alvo))
    return alvo
