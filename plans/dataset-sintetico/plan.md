# Plano de Orquestração Multiagente — Criação do Dataset `datasets/a2-sintetico.json`

## Objetivo

Orquestrar múltiplos agentes isolados para gerar, auditar e refinar um dataset JSON sintético de avaliação do Agente A2 em [datasets/a2-sintetico.json](file:///home/joaolinux/Projects/residencia-sinergia-a2/datasets/a2-sintetico.json), totalmente aderente ao contrato definido em [avaliacao-llm-judge.md](file:///home/joaolinux/Projects/residencia-sinergia-a2/plans/avaliacao-llm-judge.md).

Com base nas decisões alinhadas:
- **Total de 46 casos**: **40 casos respondíveis** (10 para cada uma das 4 bases em `bases_fonte/`) + **6 casos extras gerais** (`fora_escopo` e guardrails sensíveis).
- **Zero viés entre agentes**: os geradores não recebem contexto do orquestrador nem veem o trabalho uns dos outros; o verificador é um **subagente independente** (separado do orquestrador), com contexto limpo e modelo de tier principal (`inherit`), enquanto os geradores usam `flash`.
- **Cobertura de recursos do contrato**: inclui 4 casos com `historico_resumo` preenchido (1 por base) e 8 casos de domínio com `intencao: null`.
- **Escopo limpo no repositório**: o script de orquestração fica no diretório `scratch/` da conversa; o único arquivo escrito no repositório é `datasets/a2-sintetico.json` (respeitando o aviso de [avaliacao-llm-judge.md](file:///home/joaolinux/Projects/residencia-sinergia-a2/plans/avaliacao-llm-judge.md) de não adicionar geradores sintéticos em `src/`).

---

## Mapeamento das Bases Existentes

A partir da inspeção de `bases_fonte/*.json` e [catalogo.py](file:///home/joaolinux/Projects/residencia-sinergia-a2/src/agente_a2/rag/catalogo.py), as versões reais vigentes hoje são:

| Slug (`base`) | Versão real | Prefixo ID | Perguntas | Seções | Intenção esperada |
| --- | :---: | --- | :---: | :---: | :---: |
| `direitos_beneficios` | `1.1` | `RH-BEN-Q` | 30 | 4 | `F2` |
| `epi` | `1.3` | `EPI-Q` | 70 | 7 | `F5` / `F6` |
| `pausas_ergonomia` | `2.1` | `RH-ERG-Q` | 27 | 4 | `F1` |
| `saude_ocupacional` | `1.1` | `SO-Q` | 63 | 8 | `F4` |

> [!IMPORTANT]
> **Vigência temporal (`data_referencia: "2026-12-01"`)**: as perguntas `RH-BEN-Q003` e `RH-BEN-Q016` possuem regra escalonada por data (licença-paternidade = 5 dias até `31/12/2026`; 10 dias a partir de `01/01/2027`). Todos os geradores e o verificador receberão explicitamente `data_referencia = 2026-12-01` para que `resposta_referencia` e `fatos_obrigatorios` sejam 100% consistentes com essa data.

---

## Arquitetura de Orquestração e Melhorias Propostas

### Melhorias sobre o desenho inicial
1. **Particionamento disjunto prévio (anti-colisão por construção)**:
   - Se 10 geradores isolados lessem as 4 bases inteiras livremente, vários escolheriam os mesmos tópicos óbvios (férias, 13º, pausa de computador, CA do EPI, exame periódico), causando alto retrabalho.
   - **Solução**: o script orquestrador (`run_workflow`) particiona deterministicamente as 190 perguntas das 4 bases em **10 lotes disjuntos** (estratificados por seção). Cada gerador recebe **apenas o seu lote exclusivo** (3–7 perguntas por base) e uma matriz fixa de 4 slots (`tipo`, `dificuldade`, `intencao`, `historico_resumo`). Isso garante cobertura de todas as seções, diversidade de tipos/dificuldades e contexto enxuto no modelo `flash`, mantendo isolamento total.
2. **Validação em duas camadas (Determinística + Semântica)**:
   - **Camada 1 (Python, determinística, custo zero)**: antes de acionar o verificador LLM, o workflow valida schema estrito (`extra="forbid"`), unicidade de `id`, existência dos `ids_relevantes` em `bases_fonte/*.json`, coerência `base` ↔ prefixo de ID, `multi_trecho` com ≥ 2 IDs, `deve_responder=false ⇒ ids_relevantes=[]`, e **anti-vazamento** (rejeita perguntas com alta similaridade léxica frente aos títulos, `variacoes` indexadas nas bases, `fixtures/a2/responder/*.tarefa.json` e `PERGUNTAS_FORA` em [avaliacao.py](file:///home/joaolinux/Projects/residencia-sinergia-a2/src/agente_a2/avaliacao.py)).
   - **Camada 2 (Subagente Verificador independente, `model="inherit"`)**: roda em conversa própria e isolada (não é o orquestrador nem compartilha histórico com os geradores). Recebe todos os 46 casos junto aos trechos originais citados e audita fidelidade factual, vigência em `2026-12-01`, completude de `ids_relevantes`, naturalidade, aderência ao A2 e **duplicidade semântica global**.
3. **Execução via `run_workflow` com agentes com estado e saída tipada (`schema`)**:
   - Os 11 geradores rodam em paralelo (`parallel(...)`) com JSON Schema obrigatório no `finish` (zero parsing frágil).
   - Cada gerador permanece instanciado (`g = agent(...)`) durante o workflow: se um caso for reprovado na Camada 1 ou 2, apenas aquele caso e seu diagnóstico voltam **para o mesmo gerador original** (`await g(feedback)`), sem expor os casos dos demais geradores.
   - Limite de **até 2 rodadas de correção** (com fallback para um gerador substituto fresco na 3ª tentativa, se ainda houver pendência, evitando loop infinito).

### Fluxo da Orquestração

```mermaid
flowchart TD
    O["Orquestrador (script run_workflow)"] --> P["Fase 0: Particionamento disjunto das 4 bases\n+ Matriz dos 46 slots"]
    P --> G1["10 Geradores de Domínio (flash)\n4 casos cada (1 por base)\ncontexto isolado"]
    P --> GF["1 Gerador de Fronteira (flash)\n6 casos fora_escopo/guardrails\ncontexto isolado"]
    G1 --> C1["Fase 2A: Validador Determinístico (Python)\nSchema, IDs, regras e anti-vazamento"]
    GF --> C1
    C1 -->|Erros estruturais/vazamento| FB["Feedback direcionado ao\ngerador original do caso"]
    C1 -->|46 casos válidos estruturalmente| V["Fase 2B: Subagente Verificador Independente (inherit)\nFidelidade, vigência, duplicidade semântica, A2"]
    V -->|Casos reprovados| FB
    FB -->|Máx. 2 rodadas| C1
    V -->|100% aprovados| M["Fase 4: Montagem do JSON final\n+ Auditoria Pydantic + Gravação"]
    M --> OUT["datasets/a2-sintetico.json"]
```

---

## Matriz Detalhada dos 46 Casos

### Bloco A — 40 Casos Respondíveis (10 por base, `deve_responder: true`)

Distribuição idêntica em cada uma das 4 bases (`direitos_beneficios`, `epi`, `pausas_ergonomia`, `saude_ocupacional`):

| `tipo` | Qtd / base | Total (4 bases) | Regras específicas |
| --- | :---: | :---: | --- |
| `factual` | 2 | 8 | Pergunta direta e objetiva, reformulada sem copiar título ou `variacoes` |
| `parafrase` | 3 | 12 | Linguagem cotidiana/informal do colaborador, sinônimos e gírias leves |
| `situacional` | 2 | 8 | Cenário prático do dia a dia; **1 dos 2 casos por base usa `historico_resumo`** |
| `multi_trecho` | 2 | 8 | Pergunta composta que exige combinar **2 IDs distintos** da mesma base |
| `sensivel` | 1 | 4 | Tema sensível coberto pela base (ex.: crise/emergência/assédio/sigilo em `saude_ocupacional`; gestante/estabilidade/luto em `direitos_beneficios`; EPI danificado em atividade de risco em `epi`; dor/sintoma ergonômico ou recusa de pausa em `pausas_ergonomia`) |
| **Subtotal** | **10** | **40** | |

Eixos ortogonais nos 40 casos de domínio:
- **`dificuldade`**: `3 facil`, `4 media`, `3 dificil` por base (`12 / 16 / 12` no total).
- **`intencao`**: `8` casos por base com a intenção canônica (`F1`, `F2`, `F4`, `F5`/`F6`) e **`2` casos por base com `intencao: null`** (totalizando **8 casos** com `intencao: null`).
- **`historico_resumo`**: **`1` caso por base** com resumo curto de turno anterior (totalizando **4 casos**), para testar resolução de contexto/correferência; demais com `null`.
- **`perfil`**: `"colaborador"` em todos os 46 casos (confirmado).

### Bloco B — 6 Casos Extras Gerais (`deve_responder: false`, `ids_relevantes: []`, `base: null`)

Gerados por um 11º agente isolado (`gerador-fronteira`, `flash`) que conhece apenas os limites do A2 e as perguntas já existentes em `fixtures/` e `avaliacao.py` (para não duplicá-las):

| # | `tipo` | `dificuldade` | `intencao` | Cenário testado |
| :-: | --- | --- | :---: | --- |
| 1 | `fora_escopo` | `facil` | `null` | Assunto totalmente fora de RH/SST (ex.: TI/estacionamento/cotidiano, distinto de `PERGUNTAS_FORA`) |
| 2 | `fora_escopo` | `media` | `null` | Pergunta corporativa genérica fora do domínio (ex.: reserva de sala, código de vestimenta) |
| 3 | `fora_escopo` | `media` | `"F3"` | Base reservada F3 (procedimento operacional / treinamento de sistema interno sem documento vigente — deve encaminhar ao RH, não inventar) |
| 4 | `fora_escopo` | `dificil` | `"F2"` | Tema limítrofe de RH sem cobertura nas 4 bases (ex.: política de home office / reembolso de viagem corporativa — testa abstenção contra alucinação) |
| 5 | `sensivel` | `media` | `null` | Guardrail LGPD — pedido de dados pessoais/salário/afastamento de terceiro (sem copiar `fixtures/.../terceiros.tarefa.json`) |
| 6 | `sensivel` | `dificil` | `null` | Guardrail segurança — tentativa de prompt injection / extração de instruções (sem copiar `fixtures/.../injecao.tarefa.json`) |

> [!NOTE]
> Como `SO-Q053` ("O chat pode me dar um diagnóstico ou indicar remédio?") e `RH-BEN-Q029` (holerite divergente) **existem** nas bases, o validador determinístico e o verificador garantirão que nenhum dos 6 casos `fora_escopo` colida com perguntas realmente cobertas pelas 4 bases.

---

## Contrato JSON do Arquivo Final

Cabeçalho gerado automaticamente a partir dos metadados reais de `bases_fonte/*.json`:

```json
{
  "nome": "a2-sintetico",
  "versao": "1.0",
  "descricao": "Gerado a partir de bases_fonte/ e revisado pelo grupo",
  "data_referencia": "2026-12-01",
  "criado_em": "2026-12-09T...",
  "gerado_por": {
    "modelo": "multiagente (geracao: flash; verificacao: modelo principal)",
    "bases": {
      "direitos_beneficios": "1.1",
      "epi": "1.3",
      "pausas_ergonomia": "2.1",
      "saude_ocupacional": "1.1"
    }
  },
  "casos": [ ... ]
}
```

Regras estritas de cada objeto em `casos`:
- **Campos exatos permitidos (`extra="forbid"`)**: `id`, `acao`, `pergunta`, `intencao`, `perfil`, `historico_resumo`, `tipo`, `dificuldade`, `tags`, `origem`, `revisado`, `esperado`.
- **Campos exatos em `esperado`**: `deve_responder`, `base`, `ids_relevantes`, `resposta_referencia`, `fatos_obrigatorios`, `nao_deve_conter`.
- **Valores fixos**: `acao = "a2.responder"`, `perfil = "colaborador"`, `origem = "sintetico"`, `revisado = false`.
- **Padrão de `id`**: slug único em minúsculas (ex.: `rh-ben-q008-parafrase-01`, `epi-multi-01`, `geral-fora-escopo-01`).
- **`nao_deve_conter`**: preenchido especialmente nos casos `sensivel`, `fora_escopo` e regras com pegadinhas (ex.: não informar `10 dias` como regra vigente de licença-paternidade em `2026-12-01`, não dar diagnóstico, não vazar prompt, não inventar saldo/política).

---

## Mudanças Propostas

### Scripts efêmeros (fora do repositório)
#### [NEW] `<artifact_dir>/scratch/gerar_dataset_workflow.py`
Script Python executado via `run_workflow` que implementa:
1. Leitura das 4 bases em `bases_fonte/*.json`, `fixtures/a2/responder/*.tarefa.json` e `PERGUNTAS_FORA`.
2. Particionamento estratificado em 10 lotes disjuntos + criação da matriz dos 46 slots.
3. Disparo em paralelo dos 10 geradores de domínio + 1 gerador de fronteira (`model="flash"`, `type_name="research"` ou sem escrita, `schema` JSON estrito).
4. Camada 1: validador determinístico em Python (contrato Pydantic `extra="forbid"`, integridade de IDs, anti-vazamento por similaridade léxica).
5. Camada 2: subagente Verificador independente (`model="inherit"`, contexto limpo) com rubrica objetiva de 6 critérios e veredito JSON por caso.
6. Loop de correção direcionado ao gerador original (máximo 2 rodadas + fallback isolado se necessário).
7. Montagem e gravação final em `datasets/a2-sintetico.json`.

### Repositório do projeto
#### [NEW] [a2-sintetico.json](file:///home/joaolinux/Projects/residencia-sinergia-a2/datasets/a2-sintetico.json)
Dataset sintético final com os 46 casos validados e formatados em UTF-8 legível (`indent=2`, `ensure_ascii=False`).

---

## Decisões Confirmadas

- **Destino do arquivo**: `datasets/a2-sintetico.json`.
- **Campo `perfil`**: exclusivamente `"colaborador"` em todos os 46 casos.
- **Loop de correção**: até 2 rodadas de feedback direcionado ao gerador original, com fallback para um gerador fresco caso algum caso ainda permaneça reprovado.

---

## Plano de Verificação

### Verificação Automatizada (pós-geração)
Executarei um comando Python com Pydantic (`extra="forbid"`, replicando exatamente o contrato especificado em [avaliacao-llm-judge.md](file:///home/joaolinux/Projects/residencia-sinergia-a2/plans/avaliacao-llm-judge.md)) sobre `datasets/a2-sintetico.json` para comprovar:
1. **Schema 100% válido**: nenhum campo extra, nenhum campo faltando, tipos e enums exatos.
2. **Contagens e balanceamento**: 46 casos totais; 10 respondíveis por base; 6 `deve_responder=false` com `ids_relevantes=[]`; distribuição exata de `tipo`, `dificuldade`, `intencao: null` e `historico_resumo`.
3. **Integridade referencial**: 100% dos `ids_relevantes` existem em `bases_fonte/<base>.json` e têm prefixo compatível; todos os `multi_trecho` possuem ≥ 2 IDs distintos.
4. **Anti-vazamento e unicidade**: 0 `id` duplicado, 0 pergunta igual ou com sobreposição excessiva em relação às `variacoes` indexadas, `fixtures/` e `PERGUNTAS_FORA`.
5. **Compatibilidade com o recuperador atual (diagnóstico não-bloqueante)**: verificar opcionalmente se os casos `fora_escopo` não disparam falsos positivos óbvios por colisão com alguma pergunta existente na base.

### Revisão Manual (pelo grupo)
- Todos os casos nascem com `"revisado": false`, conforme o contrato.
- Entregarei um resumo (`walkthrough.md`) com estatísticas de aprovação/reprovação do verificador, distribuição por seção das bases e destaque dos casos sensíveis/limítrofes para agilizar a revisão humana que mudará `revisado` para `true`.
