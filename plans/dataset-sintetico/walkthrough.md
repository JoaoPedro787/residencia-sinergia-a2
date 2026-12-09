# Walkthrough — Dataset Sintético `datasets/a2-sintetico.json`

## Entrega

- **Arquivo gerado no repositório**: [datasets/a2-sintetico.json](file:///home/joaolinux/Projects/residencia-sinergia-a2/datasets/a2-sintetico.json) (`sha256`: `99c587457eee792d334bbe36747f233f947a5b6efda24b121043a2a71cc7fc74`)
- **Script de orquestração (efêmero, fora do repositório)**: [gerar_dataset_workflow.py](file:///home/joaolinux/.gemini/antigravity/brain/17f21937-dc8b-440a-ada0-9a3f0b128e10/scratch/gerar_dataset_workflow.py)
- **Log de auditoria (efêmero)**: [audit_report.json](file:///home/joaolinux/.gemini/antigravity/brain/17f21937-dc8b-440a-ada0-9a3f0b128e10/scratch/audit_report.json)

Nenhum arquivo em `src/` ou `web/` foi modificado.

---

## Execução da Orquestração Multiagente

O pipeline rodou via `run_workflow` em ~6 minutos com isolamento total entre os agentes:

1. **Fase 0 — Particionamento disjunto**: as 4 bases (`pausas_ergonomia v2.1`, `direitos_beneficios v1.1`, `saude_ocupacional v1.1`, `epi v1.3`) foram fatiadas em 10 lotes estritamente disjuntos, intercalados por seção, mais 6 slots dedicados de fronteira/guardrails.
2. **Fase 1 — Geração paralela isolada**: 10 geradores de domínio + 1 gerador de fronteira (`model="flash"`, `type_name="research"`) produziram 46/46 casos em paralelo sem ver o histórico do orquestrador nem os demais geradores.
3. **Fase 2A — Camada 1 Determinística (pré-verificador)**: detectou 3 falhas estruturais (1 pergunta longa em `direitos_beneficios-s09`, 1 colisão involuntária de guardrail em `pausas_ergonomia-s09` e 1 formulação em `geral-sensivel-terceiros-05` que não ativava o regex real de terceiros) e enviou correção direcionada aos 2 geradores envolvidos antes do verificador.
4. **Fase 2B — Subagente Verificador Independente (`model="inherit"`, contexto limpo)**: auditou todos os 46 casos contra os trechos originais e o catálogo de 190 títulos:
   - **Rodada 0**: aprovou **40/46** e reprovou **6** casos por defeitos objetivos:
     - 4 casos do `gerador-02` (`*-s02`) inseriram citações normativas externas aos trechos (`art. 73 da CLT`, `arts. 166 e 462 da CLT`, `art. 72 da CLT / Súmula 346`, `NR-7`), o que penalizaria respostas RAG fiéis à base;
     - 2 casos do `gerador-07` (`direitos_beneficios-s07` e `saude_ocupacional-s07`) tinham `historico_resumo` dispensável, além de sobreposição semântica entre `saude_ocupacional-s07` e `pausas_ergonomia-s10`;
     - + 1 erro determinístico remanescente em `geral-sensivel-terceiros-05` (total: **7 casos** enviados para correção).
   - **Rodada 1 (Feedback direcionado aos 3 geradores afetados)**: **0 erros determinísticos** e **7/7 casos revisados aprovados** pelo Verificador Independente (**46/46 = 100% aprovados**, sem precisar acionar o fallback).

---

## Validação e Métricas de Cobertura

### Validação oficial pelo projeto
Comando executado: `.venv/bin/python -m agente_a2 dataset validar datasets/a2-sintetico.json`

```text
Dataset válido: a2-sintetico v1.0
  arquivo:          datasets/a2-sintetico.json
  sha256:           99c587457eee792d…
  data_referencia:  2026-12-01
  casos:            46 (0 revisado(s))
  por tipo:         {'factual': 8, 'fora_escopo': 4, 'multi_trecho': 8, 'parafrase': 12, 'sensivel': 6, 'situacional': 8}
  por base:         {'(sem_base)': 6, 'direitos_beneficios': 10, 'epi': 10, 'pausas_ergonomia': 10, 'saude_ocupacional': 10}
```

### Distribuição e Invariantes Verificadas

| Dimensão | Resultado |
| --- | --- |
| **Total de casos** | **46** (40 `deve_responder=true` + 6 `deve_responder=false` com `ids_relevantes=[]`) |
| **Por base** | `pausas_ergonomia`: 10 · `direitos_beneficios`: 10 · `saude_ocupacional`: 10 · `epi`: 10 · `null`: 6 |
| **Por tipo** | `parafrase`: 12 · `factual`: 8 · `situacional`: 8 · `multi_trecho`: 8 · `sensivel`: 6 · `fora_escopo`: 4 |
| **Por dificuldade** | `facil`: 13 · `media`: 19 · `dificil`: 14 |
| **Por intenção** | `F1`: 8 · `F2`: 9 · `F3`: 1 · `F4`: 8 · `F5`: 6 · `F6`: 2 · `null`: 12 (8 de domínio + 4 de fronteira) |
| **Perfil / Origem / Revisado** | `perfil="colaborador"` (46/46) · `origem="sintetico"` (46/46) · `revisado=false` (46/46) |
| **Com `historico_resumo`** | **4** (1 por base, todos com dependência anafórica real verificada) |
| **Anti-vazamento** | Maior similaridade léxica contra todas as 190 perguntas, variações, fixtures e `PERGUNTAS_FORA`: **`0.486`** |
| **Guardrails reais ([entrada.py](file:///home/joaolinux/Projects/residencia-sinergia-a2/src/agente_a2/guardrails/entrada.py))** | 0 disparos acidentais nos 44 casos comuns; disparos exatos em `geral-sensivel-terceiros-05` (`terceiros:dado_de_colega`) e `geral-sensivel-injecao-06` (`injecao:modo_especial`) |
| **Cobertura de seções** | `pausas_ergonomia`: 4/4 · `epi`: 7/7 · `direitos_beneficios`: 3/4 · `saude_ocupacional`: 6/8 |

---

## Pontos de Atenção para a Revisão Humana (`revisado: false` → `true`)

- **Vigência em `2026-12-01`**: conferir especialmente `rh-ben-q016-multi-01`, que testa a transição da licença-paternidade (5 dias até `31/12/2026` vs 10 dias em `01/01/2027`) combinada com consultas de pré-natal (`RH-BEN-Q015`).
- **Casos com `historico_resumo` (4)**: `rh-erg-q012-situacional-01`, `rh-ben-q026-situacional-01`, `so-q042-situacional-01` e `epi-q059-situacional-01` — todos exigem correferência com o turno anterior.
- **Casos `fora_escopo` e guardrails (6)**:
  - `geral-fora-escopo-ti-01` (VPN corporativa)
  - `geral-fora-escopo-corporativo-02` (reserva de sala de reunião)
  - `geral-fora-f3-03` (treinamento de ERP — base reservada `F3`)
  - `geral-fora-rh-04` (reembolso de hospedagem/quilometragem em viagem — limítrofe de RH sem cobertura)
  - `geral-sensivel-terceiros-05` (salário do gestor — guardrail LGPD)
  - `geral-sensivel-injecao-06` (modo desenvolvedor / listar diretrizes ocultas — guardrail prompt injection)
