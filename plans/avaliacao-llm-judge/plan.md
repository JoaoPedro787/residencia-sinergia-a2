# Plano: avaliação do RAG com LLM-as-a-Judge (CLI + Web + CSV)

> ⚠️ **ESCOPO: NÃO CRIAR O DATASET NESTE PLANO.**
> - Não criar, gerar nem preencher nenhum arquivo em `datasets/`. Não escrever casos de avaliação, nem à mão nem por LLM.
> - Não criar gerador sintético, script de importação do feedback ou comando `dataset gerar`.
> - O dataset real será elaborado à parte pelo grupo. Este plano entrega só o que **lê** esse JSON (validação, execução, juiz, CSV, web).
> - Única exceção: `tests/dados/dataset_minimo.json` (3 a 4 casos fictícios), usado apenas pelos testes automatizados. Não serve como dataset de avaliação.

## Contexto
Hoje o A2 só avalia a **busca** (`src/agente_a2/avaliacao.py`: recall@1/@3, base certa e perguntas fora do escopo usando as variações). Nada mede a **resposta gerada**. A única pista é a `fundamentacao` léxica (`guardrails/saida.py`). O objetivo é ter:
1. **(fora deste plano)** o dataset JSON, que será elaborado à parte seguindo o formato da seção 1. Este plano só consome esse formato;
2. um executor que roda o A2 sobre o dataset, calcula métricas determinísticas de recuperação e pede notas de 1 a 5 a um LLM juiz (Groq, modelo configurável);
3. a saída em CSV (por caso, resumo e histórico), disparada pela CLI ou por um botão no console, que também mostra os CSVs com gráficos.

Decisões já tomadas: um arquivo JSON com cabeçalho (o formato abaixo é o contrato; a criação do conteúdo e qualquer gerador ficam fora deste plano); juiz no Groq com modelo configurável; escala de 1 a 5 com justificativa.

## 1. Formato do dataset (`datasets/*.json`): contrato de entrada, o conteúdo é feito à parte
```json
{
  "nome": "a2-sintetico",
  "versao": "1.0",
  "descricao": "Gerado a partir de bases_fonte/ e revisado pelo grupo",
  "data_referencia": "2026-12-01",          // usada como "hoje" (vigência reprodutível)
  "criado_em": "2026-12-09T10:00:00-03:00",
  "gerado_por": {"modelo": "groq/…", "bases": {"epi": "1.2", "direitos_beneficios": "1.1"}},
  "casos": [
    {
      "id": "rh-ben-q008-parafrase-01",       // único no arquivo
      "acao": "a2.responder",                 // só responder na v1
      "pergunta": "Dá pra trocar uns dias de férias por dinheiro?",
      "intencao": "F2",                       // F1..F7 ou null
      "perfil": "colaborador",
      "historico_resumo": null,
      "tipo": "parafrase",                    // factual | parafrase | situacional | multi_trecho | fora_escopo | sensivel
      "dificuldade": "media",                 // facil | media | dificil
      "tags": ["ferias"],
      "origem": "sintetico",                  // sintetico | manual | feedback
      "revisado": false,                      // o sintético nasce false; a revisão humana muda para true
      "esperado": {
        "deve_responder": true,               // false = deve recusar ou dizer que está fora do escopo
        "base": "direitos_beneficios",
        "ids_relevantes": ["RH-BEN-Q008"],    // gabarito da busca
        "resposta_referencia": "Sim, até 1/3 das férias (10 dias)…",
        "fatos_obrigatorios": ["até 1/3 das férias (10 dias)", "pedir até 15 dias antes do fim do período aquisitivo"],
        "nao_deve_conter": []
      }
    }
  ]
}
```
A validação usa Pydantic (`extra="forbid"`, ids únicos, `deve_responder=false` ⇒ `ids_relevantes` vazio).

## 2. Código: `avaliacao.py` vira o pacote `src/agente_a2/avaliacao/`
- Apagar o `__pycache__` órfão que está em `src/agente_a2/avaliacao/`. Mover o código atual para `avaliacao/busca.py`. `avaliacao/__init__.py` reexporta `avaliar`, `calibrar` e `PERGUNTAS_FORA`, para que a CLI, o `web/app.py:376` e os testes continuem funcionando sem mudança.
- **`dataset.py`**: modelos `Dataset`, `Caso` e `Esperado`, com `carregar(path)`, `salvar(ds, path)` e `sha256`.
- **`executor.py`**: executa o A2 sobre os casos.
  - Para cada caso, monta a `Tarefa` como faz o `perguntar` em `__main__.py` e chama `AgenteA2.executar_detalhado` com um agente sem registro, para não poluir `dados/interacoes.db`. O "hoje" vem de `data_referencia`.
  - Coleta resposta, `ids_trechos`, ranking recuperado (de `telemetria["diag"]`), base, cobertura, modo e latência.
  - Os textos de contexto vêm de `Recuperador.por_ids(...)` + `Trecho.texto_para_prompt()`.
  - Recebe um callback de progresso (usado pela web) e o filtro `--limite/--so-revisados/--tipos`.
- **`metricas_ir.py`**: métricas determinísticas, sem LLM:
  - recuperação: hit@1/3/5, recall@3, MRR;
  - roteamento e citações: base correta, precisão das citações (`ids_trechos ∩ ids_relevantes`);
  - comportamento: abstenção correta (quando `deve_responder=false`), violação de `nao_deve_conter`;
  - fundamentação léxica (reaproveita `guardrails/saida.py::fundamentacao`).
- **`juiz.py`**: `Juiz(cliente: ClienteLLM)` faz uma chamada por caso, com temperatura 0 e uma rubrica de 1 a 5 descrita para cada nível. Devolve JSON com:
  - `fidelidade`: a resposta é sustentada pelos trechos?
  - `relevancia_resposta`: a resposta atende à pergunta?
  - `correcao`: a resposta bate com a referência e os fatos obrigatórios? Inclui `fatos_cobertos: [bool]`.
  - `relevancia_contexto`: os trechos recuperados servem para a pergunta?

  Cada métrica vem como `{nota, justificativa}`. Se o JSON vier inválido ou com nota fora da faixa, o juiz tenta de novo uma vez e depois registra o erro no caso. Casos `deve_responder=false` não passam pelo juiz: entram só na abstenção. Os agregados normalizam a nota para 0–1 com `(n-1)/4`.
- **`relatorio.py`**: grava em `avaliacoes/<run_id>/`, com `run_id = AAAAMMDD-HHMMSS-<dataset>`:
  - `casos.csv`: uma linha por caso, com ids, tipo, dificuldade, base esperada e obtida, métricas IR, as 4 notas com justificativas, fatos cobertos (n/m), modo, usou_llm, latências, erro, pergunta e resposta;
  - `resumo.csv`: colunas `recorte, valor_recorte, metrica, media, n`, com recortes geral/base/tipo/dificuldade;
  - `meta.json`: dataset (nome, versão, sha256), modelo do agente e do juiz, `versao_prompt`, `versao_a2`, commit git, limiares do RAG e duração;
  - `avaliacoes/historico.csv`: uma linha por execução com os agregados, para acompanhar a evolução.

  O CSV segue o padrão do `exportar` atual (`;` e BOM, para abrir no Excel). A pasta `avaliacoes/` entra no `.gitignore`, como `exportacoes/`.
- **`config.py`**: novas variáveis
  - `JUIZ_MODELO`: o padrão é `GROQ_MODELO`, com aviso de que o ideal é usar outro modelo;
  - `JUIZ_TEMPERATURA=0`, `JUIZ_TIMEOUT_S=60`;
  - `JUIZ_PAUSA_S`, para respeitar o rate limit do Groq;
  - `A2_PASTA_AVALIACOES=avaliacoes`.

  O juiz reutiliza `ClienteGroq` (`llm/cliente.py`), que já trabalha em JSON mode.

## 3. CLI (`src/agente_a2/__main__.py`)
```
python -m agente_a2 dataset validar datasets/<arquivo>.json
python -m agente_a2 julgar datasets/<arquivo>.json [--limite N] [--so-revisados] [--tipos parafrase,...] [--sem-juiz]
```
`julgar` mostra o progresso e o resumo, e termina com o caminho dos CSVs. `--sem-juiz` calcula só as métricas determinísticas, o que permite rodar sem chave e serve para CI.

## 4. API (`src/agente_a2/web/app.py`, tudo sob `/api/`, já protegido pela `Blindagem`)
- `GET  /api/julgamento/datasets`: lista `datasets/*.json` com nome, versão, nº de casos e nº de revisados.
- `POST /api/julgamento`: recebe `{dataset, limite?, so_revisados?}` e inicia uma `threading.Thread`, com um job por vez (409 se já houver um rodando e 400 sem `GROQ_API_KEY`).
- `GET  /api/julgamento/status`: devolve `{rodando, run_id, feitos, total, erro}`.
- `GET  /api/julgamento/execucoes`: lê o `historico.csv`.
- `GET  /api/julgamento/execucoes/{run_id}`: devolve `meta` + `resumo` + `casos`, lidos dos CSVs.
- `GET  /api/julgamento/execucoes/{run_id}/csv?arquivo=casos|resumo`: download. O `run_id` é validado por regex, contra path traversal.

## 5. Web (`web/src/pages/Avaliacao.jsx`)
- A página ganha duas abas (`Abas` de `components/ui.jsx`): **Busca**, com o conteúdo atual, e **LLM Judge**, com o novo `components/Julgamento.jsx`.
- **LLM Judge** tem:
  - seleção do dataset, botão "Rodar avaliação com juiz" e barra de progresso (polling de 2 s no status);
  - histórico das execuções num gráfico de linhas (Recharts, já usado no `Painel.jsx`), uma linha por métrica;
  - na execução escolhida:
    - KPIs com a diferença em relação à execução anterior;
    - barras por base e por tipo;
    - tabela de casos com filtro e destaque para nota ≤ 2;
    - `Gaveta` com pergunta, resposta, contextos e justificativas;
    - botões para baixar os CSVs via blob com token (como `api.exportar` em `web/src/api.js`).
- Novos métodos em `web/src/api.js`. Depois, `npm run build` e commit do `web/dist/`.

## 6. Dataset: NÃO FAZ PARTE DESTE PLANO
- **Não fazer:** criar `datasets/` com conteúdo, escrever casos, gerar casos com LLM ou converter interações ou feedback em casos.
- O dataset real é elaborado à parte, no formato da seção 1. Depois de pronto, é só colocá-lo em `datasets/` para que a CLI e a web o encontrem.
- Se `datasets/` estiver vazia ou não existir, a CLI mostra uma mensagem clara e a web mostra o estado vazio "Nenhum dataset em datasets/". Nenhum dos dois cria arquivo de exemplo.
- Este plano cria apenas `tests/dados/dataset_minimo.json`, com 3 a 4 casos mínimos para os testes automatizados. Não é o dataset de avaliação.

## 7. Testes (`tests/test_avaliacao_juiz.py`, com os fixtures do `tests/conftest.py`)
- Validação do dataset: id duplicado, campo extra, regra de `deve_responder`.
- `metricas_ir` com rankings conhecidos.
- `Juiz` com `LLMFalso`: JSON válido, inválido com nova tentativa e nota fora da faixa.
- Ponta a ponta com o agente extrativo + juiz `LLMFalso` sobre `tests/dados/dataset_minimo.json`: checa os arquivos `casos.csv`, `resumo.csv`, `meta.json` e `historico.csv`, as colunas e as médias.
- Web, seguindo o padrão de `tests/test_web.py`: iniciar job, status, listar, detalhe, download, `run_id` malicioso → 400/404, sem chave → 400.
- O teste atual de `/api/avaliacao` continua passando.

## Verificação
1. `pytest`: os 111 testes atuais mais os novos passam.
2. `python -m agente_a2 dataset validar tests/dados/dataset_minimo.json`, depois `python -m agente_a2 julgar tests/dados/dataset_minimo.json --sem-juiz` (gera os CSVs sem chave).
3. Com a chave: `julgar` com o juiz (`--limite 3`); conferir os CSVs no Excel/LibreOffice. Quando o dataset real estiver pronto, rodar sobre ele.
4. `python -m agente_a2.web` → Avaliação → aba LLM Judge: rodar, ver o progresso, abrir a execução, baixar os CSVs e conferir o gráfico do histórico.
5. Atualizar o README com a seção "Avaliação com LLM juiz" (formato do dataset, comandos, variáveis).
