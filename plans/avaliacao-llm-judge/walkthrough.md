# Walkthrough: Avaliação do RAG com LLM-as-a-Judge (CLI + Web + CSV)

Este documento resume a implementação do sistema de avaliação ponta a ponta do A2 com métricas determinísticas de recuperação e **LLM-as-a-Judge** no Groq, disparado pela CLI ou pelo Console Web, com exportação em CSV e histórico.

> **Escopo respeitado:** nenhum arquivo de avaliação real foi gerado em `datasets/` por esta entrega (o dataset `datasets/a2-sintetico.json` foi elaborado em paralelo e apenas validado contra o contrato).

---

## 1. Arquivos criados e modificados

### Configuração e documentação
- `src/agente_a2/config.py`: adicionadas `juiz_modelo`, `juiz_temperatura`, `juiz_timeout_s`, `juiz_pausa_s`, `pasta_avaliacoes`, `pasta_datasets` e `juiz_modelo_efetivo()`.
- `.env.example` e `.env`: incluídas `JUIZ_TEMPERATURA=0`, `JUIZ_TIMEOUT_S=60`, `JUIZ_PAUSA_S=0.5` e `A2_PASTA_AVALIACOES=avaliacoes` (mantendo `JUIZ_MODELO` e segredos existentes).
- `.gitignore`: adicionada a pasta `avaliacoes/`.
- `README.md`: atualizada a árvore `Estrutura` e adicionada a seção **Avaliação com LLM juiz**.

### Pacote `src/agente_a2/avaliacao/`
Substituiu o antigo `src/agente_a2/avaliacao.py` preservando a API pública via `__init__.py`:
- `src/agente_a2/avaliacao/__init__.py`: reexporta `PERGUNTAS_FORA`, `Relatorio`, `avaliar`, `calibrar`.
- `src/agente_a2/avaliacao/busca.py`: código original de avaliação da busca e calibração.
- `src/agente_a2/avaliacao/dataset.py`: modelos Pydantic estritos (`extra="forbid"`) `Dataset`, `Caso` e `Esperado`, validação de IDs únicos, regra `deve_responder=false` ⇒ `ids_relevantes` vazio, além de `carregar`, `salvar` e `sha256`.
- `src/agente_a2/avaliacao/metricas_ir.py`: `calcular_metricas_ir` e `extrair_ranking` para `hit@1/3/5`, `recall@3`, `MRR`, `base_correta`, `precisao_citacoes`, `abstencao_correta`, violação de `nao_deve_conter` e `fundamentacao` léxica.
- `src/agente_a2/avaliacao/juiz.py`: classe `Juiz(cliente)` com rubrica 1–5 em português para `fidelidade`, `relevancia_resposta`, `correcao` (com `fatos_cobertos`) e `relevancia_contexto`, 1 retry automático em erro de JSON/faixa e `normalizar_nota` (`(n - 1) / 4`).
- `src/agente_a2/avaliacao/executor.py`: `executar_avaliacao`, montando `Tarefa` com `data_referencia` como data vigente e instanciando `AgenteA2` **sem registro** (`registro=None`) para não poluir `dados/interacoes.db`. Casos `deve_responder=false` não chamam o juiz.
- `src/agente_a2/avaliacao/relatorio.py`: geração de `avaliacoes/<run_id>/` (`casos.csv`, `resumo.csv`, `meta.json`) e append em `avaliacoes/historico.csv` com `;` e BOM UTF-8 (sem duplicar BOM no append), além de leitura e validação contra path traversal (`RUN_ID_RE`).

### CLI e API Web
- `src/agente_a2/__main__.py`: subcomandos `dataset validar <arquivo>` e `julgar <arquivo> [--limite N] [--so-revisados] [--tipos ...] [--sem-juiz]`.
- `src/agente_a2/web/app.py`:
  - `GET /api/julgamento/datasets`
  - `POST /api/julgamento` (job em thread com trava, 409 se já rodando, 400 sem `GROQ_API_KEY`)
  - `GET /api/julgamento/status`
  - `GET /api/julgamento/execucoes`
  - `GET /api/julgamento/execucoes/{run_id}`
  - `GET /api/julgamento/execucoes/{run_id}/csv`

### Frontend React (`web/`)
- `web/src/api.js`: métodos para listar datasets, iniciar/acompanhar job, listar/detalhar execuções e baixar CSVs via blob autenticado (`X-A2-Token`).
- `web/src/components/Julgamento.jsx`: seleção de dataset, filtro `limite` e `Só revisados`, progresso em polling de 2 s, gráfico de histórico (Recharts `LineChart`), KPIs com delta vs execução anterior, gráficos por base e por tipo (`BarChart`), tabela filtrável com destaque para nota ≤ 2, `Gaveta` de detalhes e download de CSVs.
- `web/src/pages/Avaliacao.jsx`: abas **Busca** e **LLM Judge**.
- `web/dist/`: compilado com `npm install && npm run build`.

### Testes
- `tests/dados/dataset_minimo.json`: fixture mínimo de 4 casos fictícios para a suíte automatizada.
- `tests/test_avaliacao_juiz.py`: validação do dataset, métricas IR, retry/faixa do `Juiz` com `LLMFalso`, fluxo ponta a ponta + CSVs, CLI e rotas Web (incluindo proteção contra path traversal e status 400/404/409).

---

## 2. Verificações realizadas

1. **Suíte automatizada (`pytest -v`)**: **118 passed** (111 testes originais + 7 novos em `tests/test_avaliacao_juiz.py`).
2. **CLI `dataset validar` e `julgar --sem-juiz`** sobre `tests/dados/dataset_minimo.json` (índice temporário em `/tmp`): saída `0`, geração de `casos.csv`, `resumo.csv`, `meta.json` e `historico.csv` (`hit_1=1.000`, `recall_3=1.000`, `base_correta=1.000`, `abstencao_correta=1.000`).
3. **CLI `julgar --limite 2` ao vivo no Groq** (`groq/openai/gpt-oss-120b` + juiz `groq/qwen/qwen3.8-27b` em `/tmp`): saída `0`, `erros_juiz=0`, CSVs e `historico.csv` verificados.
4. **Validação do dataset final `datasets/a2-sintetico.json`**: `46` casos validados com 0 erros e todos os `ids_relevantes` presentes nas bases vigentes em `2026-12-01`.

---

## 3. Como usar

```bash
# 1. Gerar índice local (1ª vez ou após mudar PDFs)
.venv/bin/python -m agente_a2 ingerir

# 2. Validar dataset
.venv/bin/python -m agente_a2 dataset validar datasets/a2-sintetico.json

# 3. Avaliar (só IR, ou com LLM juiz)
.venv/bin/python -m agente_a2 julgar datasets/a2-sintetico.json --sem-juiz
.venv/bin/python -m agente_a2 julgar datasets/a2-sintetico.json --limite 3

# 4. Console Web (Avaliação -> LLM Judge)
.venv/bin/python -m agente_a2.web
```
