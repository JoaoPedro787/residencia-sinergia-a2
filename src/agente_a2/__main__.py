"""Linha de comando do A2.

    python -m agente_a2 ingerir                 # PDFs de bases_pdf/ -> índice (memória ou pgvector)
    python -m agente_a2 exportar saida.json     # o que o parser entendeu de cada PDF (revisão)
    python -m agente_a2 perguntar "minha luva rasgou" [--intencao F5] [--colaborador 42]
    python -m agente_a2 rodar fixtures/a2/responder/f5_relato_luva.tarefa.json
    python -m agente_a2 avaliar                 # recall@1/@3 e acerto de base usando as variações
    python -m agente_a2 calibrar                # sugere RAG_LIMIAR_COSSENO para o modelo de embeddings
    python -m agente_a2 extrair [--dias 30]     # planilha de análise + dataset das interações gravadas
    python -m agente_a2 dataset validar <arq>   # valida um dataset JSON de avaliação
    python -m agente_a2 julgar <arq>            # executa o A2 e o LLM juiz sobre o dataset -> CSVs
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import uuid
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .config import ConfigA2


def _carregar_env() -> None:
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:
        pass


def main(argv: list[str] | None = None) -> int:
    _carregar_env()
    ap = argparse.ArgumentParser(prog="agente_a2")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("ingerir")
    s.add_argument("--pasta", type=Path)
    s = sub.add_parser("exportar")
    s.add_argument("destino", type=Path)
    s.add_argument("--pasta", type=Path)
    s = sub.add_parser("perguntar")
    s.add_argument("pergunta")
    s.add_argument("--intencao")
    s.add_argument("--colaborador", type=int, default=42)
    s = sub.add_parser("rodar")
    s.add_argument("tarefa", type=Path)
    sub.add_parser("avaliar")
    sub.add_parser("calibrar")
    s = sub.add_parser("extrair")
    s.add_argument("--dias", type=int)
    s.add_argument("--pasta", type=Path, default=Path("exportacoes"))
    s_ds = sub.add_parser("dataset")
    sub_ds = s_ds.add_subparsers(dest="dataset_cmd", required=True)
    s_val = sub_ds.add_parser("validar")
    s_val.add_argument("arquivo", type=Path)
    s_jul = sub.add_parser("julgar")
    s_jul.add_argument("arquivo", type=Path)
    s_jul.add_argument("--limite", type=int)
    s_jul.add_argument("--so-revisados", action="store_true")
    s_jul.add_argument("--tipos")
    s_jul.add_argument("--sem-juiz", action="store_true")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(levelname)s %(name)s: %(message)s")

    cfg = ConfigA2()
    if args.cmd == "dataset" and args.dataset_cmd == "validar":
        return _cmd_dataset_validar(args.arquivo)
    if args.cmd == "exportar":
        from .rag.ingestao import exportar_json

        exportar_json(args.pasta or cfg.pasta_bases, args.destino)
        print(f"exportado em {args.destino}")
        return 0
    if args.cmd == "julgar":
        return _cmd_julgar(args, cfg)

    from .agente import criar_agente_a2

    agente = criar_agente_a2(cfg)
    rec = agente.dep.recuperador
    hoje = datetime.now(ZoneInfo(cfg.fuso)).date()

    if args.cmd == "ingerir":
        from .rag.ingestao import ingerir_pasta

        rel = ingerir_pasta(args.pasta or cfg.pasta_bases, rec.store, rec.embedder)
        print(json.dumps(rel, ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "avaliar":
        from .avaliacao import avaliar

        print(avaliar(rec, hoje).texto())
        return 0
    if args.cmd == "extrair":
        from .extracao import extrair, perguntas_do_indice

        if agente.registro is None:
            print("Registro de interações desligado (A2_REGISTRAR_INTERACOES=0).")
            return 1
        print(f"Banco: {agente.registro.descricao}")
        res = extrair(agente.registro, args.pasta, dias=args.dias, fuso=cfg.fuso,
                      perguntas_bases=perguntas_do_indice(rec.store, hoje))
        for k, v in res.items():
            print(f"  {k:18} {v}")
        return 0
    if args.cmd == "calibrar":
        from .avaliacao import calibrar

        print(calibrar(rec, hoje))
        return 0

    if args.cmd == "perguntar":
        id_t = f"t-cli-{uuid.uuid4().hex[:8]}"
        tarefa = {
            "protocolo": "sinergia/1", "id_mensagem": id_t, "tipo": "TAREFA", "acao": "a2.responder",
            "origem": "A0", "destino": "A2",
            "correlacao": {"id_caso": None, "thread_id": f"cli-{args.colaborador}", "id_tarefa": id_t},
            "contexto": {"id_colaborador": args.colaborador, "id_empresa": 1, "perfil": "colaborador",
                         "canal": "chat", "data_hora": datetime.now(ZoneInfo(cfg.fuso)).isoformat(timespec="seconds")},
            "payload": {"pergunta": args.pergunta, "intencao": args.intencao},
        }
    else:
        tarefa = json.loads(args.tarefa.read_text(encoding="utf-8"))

    resultado = agente.executar(tarefa)
    print(resultado.model_dump_json(indent=2, exclude_none=False))
    return 0 if resultado.status != "ERRO" else 1


def _carregar_dataset_cli(arquivo: Path):
    from pydantic import ValidationError

    from .avaliacao.dataset import carregar, sha256

    if not arquivo.exists():
        print(f"Arquivo não encontrado: {arquivo}", file=sys.stderr)
        if "datasets" in arquivo.parts:
            print("Nenhum dataset encontrado em datasets/. Coloque o arquivo JSON lá antes de rodar.", file=sys.stderr)
        return None, None
    try:
        ds = carregar(arquivo)
    except (json.JSONDecodeError, ValidationError, ValueError) as e:
        print(f"Dataset inválido ({arquivo}):\n{e}", file=sys.stderr)
        return None, None
    return ds, sha256(arquivo)


def _cmd_dataset_validar(arquivo: Path) -> int:
    from collections import Counter

    ds, digest = _carregar_dataset_cli(arquivo)
    if ds is None:
        return 1
    tipos = Counter(c.tipo for c in ds.casos)
    bases = Counter(c.esperado.base or "(sem_base)" for c in ds.casos)
    revisados = sum(1 for c in ds.casos if c.revisado)
    print(f"Dataset válido: {ds.nome} v{ds.versao}")
    print(f"  arquivo:          {arquivo}")
    print(f"  sha256:           {digest[:16]}…")
    print(f"  data_referencia:  {ds.data_referencia.isoformat()}")
    print(f"  casos:            {len(ds.casos)} ({revisados} revisado(s))")
    print(f"  por tipo:         {dict(sorted(tipos.items()))}")
    print(f"  por base:         {dict(sorted(bases.items()))}")
    return 0


def _cmd_julgar(args, cfg: ConfigA2) -> int:
    from .agente import criar_agente_a2
    from .avaliacao.executor import executar_avaliacao
    from .avaliacao.juiz import Juiz
    from .avaliacao.relatorio import ler_execucao, salvar_relatorio
    from .llm.cliente import ClienteGroq

    ds, digest = _carregar_dataset_cli(args.arquivo)
    if ds is None:
        return 1

    tipos = [t.strip() for t in args.tipos.split(",") if t.strip()] if args.tipos else None
    juiz: Juiz | None = None
    if not args.sem_juiz:
        if not cfg.groq_api_key:
            print("GROQ_API_KEY não configurada. Defina no .env ou use --sem-juiz.", file=sys.stderr)
            return 1
        modelo_juiz, igual_agente = cfg.juiz_modelo_efetivo()
        if igual_agente:
            print(
                f"Aviso: JUIZ_MODELO igual ao GROQ_MODELO ({modelo_juiz}). "
                "O ideal é usar outro modelo no JUIZ_MODELO para reduzir viés.",
                file=sys.stderr,
            )
        juiz = Juiz(ClienteGroq(cfg.groq_api_key, modelo_juiz, cfg.juiz_temperatura, cfg.juiz_timeout_s))

    agente = criar_agente_a2(cfg, registro=None)

    def _prog(i: int, total: int, cid: str) -> None:
        print(f"[{i}/{total}] {cid}", flush=True)

    execucao = executar_avaliacao(
        ds,
        agente,
        juiz,
        limite=args.limite,
        so_revisados=args.so_revisados,
        tipos=tipos,
        pausa_s=cfg.juiz_pausa_s if juiz else 0.0,
        progresso=_prog,
        dataset_path=args.arquivo,
        dataset_sha256=digest,
    )
    if not execucao.casos:
        print("Nenhum caso selecionado após aplicar os filtros.", file=sys.stderr)
        return 1

    pasta_run = salvar_relatorio(execucao, cfg.pasta_avaliacoes)
    det = ler_execucao(cfg.pasta_avaliacoes, pasta_run.name)
    print(f"\nExecução concluída: {pasta_run.name} ({len(execucao.casos)} caso(s), {execucao.duracao_s}s)")
    for row in det["resumo"]:
        if row["recorte"] == "geral":
            print(f"  {row['metrica']:22} {row['media']:.3f}  (n={row['n']})")
    print(f"\nRelatórios gravados em: {pasta_run}")
    print(f"  - {pasta_run / 'casos.csv'}")
    print(f"  - {pasta_run / 'resumo.csv'}")
    print(f"  - {pasta_run / 'meta.json'}")
    print(f"  - {cfg.pasta_avaliacoes / 'historico.csv'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
