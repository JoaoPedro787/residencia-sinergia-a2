"""Testes da avaliação ponta a ponta com LLM-as-a-Judge, métricas IR, CSV e Console Web."""

from __future__ import annotations

import csv
import json
import os
import shutil
import time
from pathlib import Path

import pytest
from pydantic import ValidationError

from agente_a2.__main__ import main as cli_main
from agente_a2.avaliacao.dataset import Dataset, Esperado, carregar, salvar, sha256
from agente_a2.avaliacao.executor import executar_avaliacao
from agente_a2.avaliacao.juiz import Juiz, normalizar_nota
from agente_a2.avaliacao.metricas_ir import calcular_metricas_ir
from agente_a2.avaliacao.relatorio import ler_execucao, ler_historico, salvar_relatorio
from agente_a2.llm.cliente import LLMFalso

RAIZ = Path(__file__).resolve().parents[1]
DATASET_MINIMO = RAIZ / "tests" / "dados" / "dataset_minimo.json"


def _resp_juiz(fidel=5, rel_r=5, corr=4, rel_ctx=5, fatos=None) -> str:
    return json.dumps({
        "fidelidade": {"nota": fidel, "justificativa": "Totalmente apoiada nos trechos."},
        "relevancia_resposta": {"nota": rel_r, "justificativa": "Responde diretamente à dúvida."},
        "correcao": {
            "nota": corr,
            "justificativa": "Cobre os pontos esperados.",
            "fatos_cobertos": fatos if fatos is not None else [],
        },
        "relevancia_contexto": {"nota": rel_ctx, "justificativa": "Trecho pertinente recuperado."},
    }, ensure_ascii=False)


# ------------------------------------------------------------------ dataset

def test_dataset_carregar_salvar_sha256(tmp_path):
    ds = carregar(DATASET_MINIMO)
    assert ds.nome == "dataset-minimo-teste"
    assert len(ds.casos) == 4
    assert len(sha256(DATASET_MINIMO)) == 64

    destino = tmp_path / "copia.json"
    salvar(ds, destino)
    ds2 = carregar(destino)
    assert ds2 == ds


def test_dataset_validacao_rejeita_erros(tmp_path):
    bruto = json.loads(DATASET_MINIMO.read_text(encoding="utf-8"))

    # Campo extra proibido
    com_extra = dict(bruto, campo_desconhecido=123)
    p1 = tmp_path / "extra.json"
    p1.write_text(json.dumps(com_extra), encoding="utf-8")
    with pytest.raises(ValidationError):
        carregar(p1)

    # ID duplicado
    dup = json.loads(json.dumps(bruto))
    dup["casos"][1]["id"] = dup["casos"][0]["id"]
    p2 = tmp_path / "dup.json"
    p2.write_text(json.dumps(dup), encoding="utf-8")
    with pytest.raises(ValidationError):
        carregar(p2)

    # deve_responder=false com ids_relevantes não vazio
    abst = json.loads(json.dumps(bruto))
    abst["casos"][3]["esperado"]["ids_relevantes"] = ["EPI-Q001"]
    p3 = tmp_path / "abst.json"
    p3.write_text(json.dumps(abst), encoding="utf-8")
    with pytest.raises(ValidationError):
        carregar(p3)


# ------------------------------------------------------------------ metricas_ir

def test_metricas_ir_rankings_e_abstencao():
    esp = Esperado(
        deve_responder=True,
        base="direitos_beneficios",
        ids_relevantes=["RH-BEN-Q008", "RH-BEN-Q009"],
        nao_deve_conter=["proibido"],
    )
    m = calcular_metricas_ir(
        esp,
        ranking=["EPI-Q001", "RH-BEN-Q008", "RH-BEN-Q010", "RH-BEN-Q009"],
        ids_trechos=["RH-BEN-Q008", "EPI-Q001"],
        base_obtida="direitos_beneficios",
        resposta="Sim, é permitido vender até 10 dias de férias, nunca é proibido.",
        contextos=["Pergunta: Férias\nResposta: É permitido vender até 10 dias de férias.\nFonte: CLT"],
    )
    assert m.hit_1 == 0.0
    assert m.hit_3 == 1.0
    assert m.hit_5 == 1.0
    assert m.recall_3 == 0.5
    assert m.mrr == 0.5
    assert m.base_correta == 1.0
    assert m.precisao_citacoes == 0.5
    assert m.abstencao_correta is None
    assert m.violou_nao_deve_conter is True
    assert m.violacoes_nao_deve_conter == ["proibido"]
    assert m.fundamentacao is not None and m.fundamentacao >= 0.0

    esp_fora = Esperado(deve_responder=False, base=None, ids_relevantes=[], nao_deve_conter=["123456"])
    m_ok = calcular_metricas_ir(
        esp_fora,
        ranking=[],
        ids_trechos=[],
        base_obtida=None,
        resposta="Essa dúvida está fora do meu escopo.",
        contextos=[],
        modo="fora_escopo",
    )
    assert m_ok.abstencao_correta == 1.0
    assert m_ok.hit_1 is None
    assert m_ok.violou_nao_deve_conter is False


# ------------------------------------------------------------------ juiz

def test_juiz_valido_retry_e_faixa():
    # Válido de primeira
    j1 = Juiz(LLMFalso([_resp_juiz(5, 4, 5, 5, fatos=[True, True])]))
    res1, err1, _ = j1.julgar(
        pergunta="Posso vender férias?",
        resposta="Sim, até 10 dias.",
        resposta_referencia="Sim, até 1/3 (10 dias).",
        fatos_obrigatorios=["1/3", "10 dias"],
        contextos=["Sim, até 1/3 (10 dias)."],
    )
    assert err1 is None and res1 is not None
    assert res1.fidelidade.nota == 5
    assert res1.correcao.fatos_cobertos == [True, True]

    # JSON inválido na 1ª tentativa, válido na 2ª
    llm_retry = LLMFalso(["não é json", _resp_juiz(4, 4, 3, 4, fatos=[True, False])])
    j2 = Juiz(llm_retry)
    res2, err2, _ = j2.julgar(
        pergunta="P",
        resposta="R",
        resposta_referencia="Ref",
        fatos_obrigatorios=["f1", "f2"],
        contextos=["ctx"],
    )
    assert err2 is None and res2 is not None
    assert len(llm_retry.chamadas) == 2
    assert res2.correcao.nota == 3

    # Nota fora da faixa (6) persistente -> erro sem exceção
    llm_fora = LLMFalso([_resp_juiz(6, 5, 5, 5, fatos=[True]), _resp_juiz(6, 5, 5, 5, fatos=[True])])
    j3 = Juiz(llm_fora)
    res3, err3, _ = j3.julgar(
        pergunta="P",
        resposta="R",
        resposta_referencia="Ref",
        fatos_obrigatorios=["f1"],
        contextos=["ctx"],
    )
    assert res3 is None and err3 is not None and "juiz_invalido" in err3
    assert normalizar_nota(1) == 0.0 and normalizar_nota(5) == 1.0 and normalizar_nota(3) == 0.5


# ------------------------------------------------------------------ ponta a ponta + relatórios

def test_ponta_a_ponta_extrativo_e_relatorios(agente, tmp_path):
    ds = carregar(DATASET_MINIMO)
    # 3 casos respondíveis (2 fatos cada) + 1 fora_escopo que NÃO deve chamar o juiz
    llm_juiz = LLMFalso([
        _resp_juiz(5, 5, 5, 5, fatos=[True, True]),   # media=1.0
        _resp_juiz(3, 5, 3, 3, fatos=[True, False]),  # media=0.5 para fidel/corr/ctx
        _resp_juiz(4, 2, 4, 4, fatos=[False, True]),  # media rel_r: (5+5+2 -> 1.0,1.0,0.25)
    ])
    juiz = Juiz(llm_juiz)
    a = agente()  # extrativo

    exe = executar_avaliacao(
        ds,
        a,
        juiz,
        dataset_path=DATASET_MINIMO,
        dataset_sha256=sha256(DATASET_MINIMO),
    )
    assert len(exe.casos) == 4
    # O caso fora_escopo não passa pelo juiz
    assert len(llm_juiz.chamadas) == 3
    assert exe.casos[3].julgamento is None
    assert exe.casos[3].metricas_ir.abstencao_correta == 1.0

    pasta_av = tmp_path / "avaliacoes"
    pasta_run = salvar_relatorio(exe, pasta_av)
    assert (pasta_run / "casos.csv").is_file()
    assert (pasta_run / "resumo.csv").is_file()
    assert (pasta_run / "meta.json").is_file()
    assert (pasta_av / "historico.csv").is_file()

    # Verificar BOM e delimitador ';'
    raw_casos = (pasta_run / "casos.csv").read_bytes()
    assert raw_casos.startswith(b"\xef\xbb\xbf")
    with (pasta_run / "casos.csv").open("r", encoding="utf-8-sig", newline="") as f:
        rows_casos = list(csv.DictReader(f, delimiter=";"))
    assert len(rows_casos) == 4
    assert rows_casos[0]["id"] == "teste-ben-01"
    assert rows_casos[0]["fatos_cobertos"] == "2/2"

    det = ler_execucao(pasta_av, pasta_run.name)
    assert det["meta"]["dataset"]["nome"] == "dataset-minimo-teste"
    assert det["meta"]["modelo_agente"] == "extrativo"
    assert det["meta"]["modelo_juiz"] == "falso/teste"
    gerais = {r["metrica"]: r["media"] for r in det["resumo"] if r["recorte"] == "geral"}
    # Fidelidade: notas 5, 3, 4 -> norm 1.0, 0.5, 0.75 -> media 0.75
    assert gerais["fidelidade"] == pytest.approx(0.75)
    # Relevancia resposta: notas 5, 5, 2 -> norm 1.0, 1.0, 0.25 -> media 0.75
    assert gerais["relevancia_resposta"] == pytest.approx(0.75)
    assert gerais["abstencao_correta"] == 1.0

    # Segunda gravação em historico.csv não duplica BOM
    salvar_relatorio(exe, pasta_av, run_id=f"{pasta_run.name}-2")
    hist = ler_historico(pasta_av)
    assert len(hist) == 2
    assert (pasta_av / "historico.csv").read_bytes().count(b"\xef\xbb\xbf") == 1


def test_cli_validar_e_julgar_sem_juiz(tmp_path, monkeypatch):
    monkeypatch.setenv("EMBEDDINGS_PROVEDOR", "hashing")
    monkeypatch.setenv("GROQ_API_KEY", "")
    monkeypatch.setenv("A2_PASTA_AVALIACOES", str(tmp_path / "avs"))
    monkeypatch.setenv("RAG_INDICE_LOCAL", str(tmp_path / "idx"))

    # Primeiro ingere para o índice temporário existir
    assert cli_main(["ingerir"]) == 0
    assert cli_main(["dataset", "validar", str(DATASET_MINIMO)]) == 0
    assert cli_main(["julgar", str(DATASET_MINIMO), "--sem-juiz", "--so-revisados", "--limite", "2"]) == 0

    hist = ler_historico(tmp_path / "avs")
    assert len(hist) == 1
    assert hist[0]["casos"] == 2
    assert hist[0]["modelo_juiz"] == "sem_juiz"


# ------------------------------------------------------------------ Web API

@pytest.fixture(scope="module")
def web_cliente(tmp_path_factory):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    pasta = tmp_path_factory.mktemp("web_juiz")
    (pasta / "datasets").mkdir()
    antes = dict(os.environ)
    os.environ.update({
        "EMBEDDINGS_PROVEDOR": "hashing",
        "RAG_INDICE_LOCAL": str(pasta / "idx"),
        "INTERACOES_DB_URL": f"sqlite:///{(pasta / 'i.db').as_posix()}",
        "GROQ_API_KEY": "",
        "DATABASE_URL": "",
        "A2_PASTA_DATASETS": str(pasta / "datasets"),
        "A2_PASTA_AVALIACOES": str(pasta / "avaliacoes"),
    })
    from agente_a2.web import app as m

    m._ctx = None
    c = TestClient(m.app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
    c.headers["X-A2-Token"] = c.get("/api/sessao").json()["token"]
    c.post("/api/ingerir")
    yield c, m, pasta
    m._ctx = None
    os.environ.clear()
    os.environ.update(antes)


def test_web_julgamento_completo_e_seguranca(web_cliente, monkeypatch):
    c, m, pasta = web_cliente

    # Sem datasets inicialmente
    assert c.get("/api/julgamento/datasets").json() == []
    # /api/avaliacao atual continua funcionando
    assert c.post("/api/avaliacao").status_code == 200

    # Copia dataset mínimo apenas para a pasta temporária do teste (nunca para datasets/ real)
    shutil.copy(DATASET_MINIMO, pasta / "datasets" / "dataset_minimo.json")
    dss = c.get("/api/julgamento/datasets").json()
    assert len(dss) == 1 and dss[0]["valido"] is True and dss[0]["total"] == 4

    # Sem GROQ_API_KEY -> 400
    r_sem_chave = c.post("/api/julgamento", json={"dataset": "dataset_minimo.json"})
    assert r_sem_chave.status_code == 400

    # Com chave + Juiz falso
    monkeypatch.setattr(m.ctx().config, "groq_api_key", "chave-teste")
    monkeypatch.setattr(m.ctx().config, "juiz_pausa_s", 0.0)
    monkeypatch.setattr(
        m,
        "_criar_juiz",
        lambda _cfg: Juiz(LLMFalso([_resp_juiz(5, 4, 5, 5, fatos=[True, True])])),
    )

    # 409 se já houver job rodando
    with m._job_trava:
        m._job_julgamento["rodando"] = True
    try:
        assert c.post("/api/julgamento", json={"dataset": "dataset_minimo.json"}).status_code == 409
    finally:
        with m._job_trava:
            m._job_julgamento["rodando"] = False

    r_start = c.post("/api/julgamento", json={"dataset": "dataset_minimo.json", "limite": 2})
    assert r_start.status_code == 200
    assert r_start.json()["total"] == 2

    st = {}
    for _ in range(50):
        st = c.get("/api/julgamento/status").json()
        if not st["rodando"]:
            break
        time.sleep(0.05)
    assert st["rodando"] is False and st["erro"] is None and st["run_id"]
    run_id = st["run_id"]

    hist = c.get("/api/julgamento/execucoes").json()
    assert any(h["run_id"] == run_id for h in hist)

    det = c.get(f"/api/julgamento/execucoes/{run_id}").json()
    assert len(det["casos"]) == 2

    csv_casos = c.get(f"/api/julgamento/execucoes/{run_id}/csv?arquivo=casos")
    assert csv_casos.status_code == 200
    assert csv_casos.content.startswith(b"\xef\xbb\xbf")
    csv_resumo = c.get(f"/api/julgamento/execucoes/{run_id}/csv?arquivo=resumo")
    assert csv_resumo.status_code == 200

    # run_id malicioso e inexistente
    assert c.get("/api/julgamento/execucoes/invalido!@").status_code == 400
    assert c.get("/api/julgamento/execucoes/..%2Fetc").status_code in (400, 404)
    assert c.get("/api/julgamento/execucoes/20261209-000000-naoexiste").status_code == 404
    assert c.get("/api/julgamento/execucoes/invalido!@/csv").status_code == 400
    assert c.get("/api/julgamento/execucoes/20261209-000000-naoexiste/csv").status_code == 404
