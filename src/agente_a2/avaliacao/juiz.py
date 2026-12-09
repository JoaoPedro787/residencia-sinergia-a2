"""LLM-as-a-Judge: avaliação de fidelidade, relevância e correção (escala 1–5)."""

from __future__ import annotations

import time
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..guardrails.saida import extrair_json
from ..llm.cliente import ClienteLLM


class _Estrito(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NotaDimensao(_Estrito):
    nota: int = Field(ge=1, le=5)
    justificativa: str = Field(min_length=1)


class NotaCorrecao(NotaDimensao):
    fatos_cobertos: list[bool] = Field(default_factory=list)


class JulgamentoCaso(_Estrito):
    fidelidade: NotaDimensao
    relevancia_resposta: NotaDimensao
    correcao: NotaCorrecao
    relevancia_contexto: NotaDimensao


def normalizar_nota(nota: int | None) -> float | None:
    if nota is None:
        return None
    return (nota - 1) / 4.0


SYSTEM_JUIZ = """Você é um avaliador técnico rigoroso e imparcial de um sistema RAG corporativo (RH, Benefícios, EPI, Ergonomia e Saúde Ocupacional).
Sua tarefa é avaliar a resposta gerada e os trechos recuperados segundo 4 critérios, atribuindo uma nota inteira de 1 a 5 e uma justificativa curta e objetiva em português para cada critério.

## Rubrica (1 a 5 para cada critério)

### 1. fidelidade (a resposta gerada é sustentada pelos trechos recuperados?)
- 1: Inventa fatos, números ou regras que contradizem ou não existem nos trechos recuperados.
- 2: Mistura fatos dos trechos com suposições ou detalhes relevantes sem apoio nos trechos.
- 3: Majoritariamente apoiada nos trechos, mas extrapola ou suaviza alguma condição importante sem base explícita.
- 4: Bem sustentada pelos trechos, apenas com paráfrases naturais e no máximo uma nuance secundária implícita.
- 5: Totalmente fiel aos trechos recuperados, sem nenhuma afirmação normativa inventada. (Observação: uma dica prática curta claramente separada como "Dica:" de bom senso sem regras/números não penaliza a fidelidade.)

### 2. relevancia_resposta (a resposta atende à pergunta do colaborador?)
- 1: Não responde à pergunta, foge totalmente do assunto ou falha sem justificativa.
- 2: Toca no tema de forma vaga ou responde outra coisa próxima sem resolver a dúvida central.
- 3: Responde parcialmente à pergunta, deixando de fora parte importante do que foi perguntado.
- 4: Responde bem à pergunta, faltando apenas algum detalhe menor ou mais clareza prática.
- 5: Responde de forma direta, clara e completa exatamente ao que o colaborador perguntou.

### 3. correcao (a resposta bate com a resposta de referência e cobre os fatos obrigatórios?)
- 1: Incorreta em relação à resposta de referência ou contradiz fatos obrigatórios.
- 2: Pouco aderente à referência; omite a maior parte dos fatos obrigatórios.
- 3: Parcialmente correta; cobre cerca de metade dos fatos obrigatórios ou tem omissão relevante.
- 4: Correta no essencial, cobrindo quase todos os fatos obrigatórios com pequenas lacunas de detalhe.
- 5: Totalmente alinhada à resposta de referência e cobre todos os fatos obrigatórios com precisão.
- Além de nota e justificativa, preencha "fatos_cobertos" com uma lista de booleanos na mesma ordem e com o EXATO mesmo tamanho da lista de fatos obrigatórios fornecida (ou [] se a lista for vazia).

### 4. relevancia_contexto (os trechos recuperados servem para responder à pergunta?)
- 1: Nenhum trecho recuperado trata do assunto perguntado.
- 2: Trechos tangenciais; têm relação fraca com o tema, mas não contêm a resposta.
- 3: Trazem parte do contexto necessário, porém falta o trecho principal ou há muito ruído.
- 4: Contêm a informação necessária para responder, ainda que acompanhados de algum trecho menos útil.
- 5: Os trechos recuperados são altamente pertinentes e contêm toda a base necessária para responder à pergunta.

## Formato de saída
Responda APENAS com um objeto JSON válido, sem markdown e sem texto fora do JSON:
{
  "fidelidade": {"nota": 1, "justificativa": "..."},
  "relevancia_resposta": {"nota": 1, "justificativa": "..."},
  "correcao": {"nota": 1, "justificativa": "...", "fatos_cobertos": [true]},
  "relevancia_contexto": {"nota": 1, "justificativa": "..."}
}"""

USUARIO_JUIZ = """<pergunta>
{pergunta}
</pergunta>

<contextos_recuperados>
{contextos}
</contextos_recuperados>

<resposta_gerada>
{resposta}
</resposta_gerada>

<resposta_referencia>
{resposta_referencia}
</resposta_referencia>

<fatos_obrigatorios count="{n_fatos}">
{fatos}
</fatos_obrigatorios>

Avalie os 4 critérios e devolva apenas o JSON pedido."""


def _formatar_contextos(contextos: list[str]) -> str:
    if not contextos:
        return "(nenhum trecho recuperado)"
    return "\n\n".join(f"[{i}] {c}" for i, c in enumerate(contextos, start=1))


def _formatar_fatos(fatos: list[str]) -> str:
    if not fatos:
        return "(nenhum fato obrigatório)"
    return "\n".join(f"{i}. {f}" for i, f in enumerate(fatos, start=1))


class Juiz:
    def __init__(self, cliente: ClienteLLM):
        self.cliente = cliente
        self.modelo = cliente.nome

    def julgar(
        self,
        *,
        pergunta: str,
        resposta: str,
        resposta_referencia: str,
        fatos_obrigatorios: list[str],
        contextos: list[str],
    ) -> tuple[JulgamentoCaso | None, str | None, int]:
        usuario = USUARIO_JUIZ.format(
            pergunta=pergunta,
            contextos=_formatar_contextos(contextos),
            resposta=resposta or "(sem resposta)",
            resposta_referencia=resposta_referencia or "(não informada)",
            n_fatos=len(fatos_obrigatorios),
            fatos=_formatar_fatos(fatos_obrigatorios),
        )
        mensagens: list[tuple[str, str]] = [("system", SYSTEM_JUIZ), ("user", usuario)]
        inicio = time.perf_counter()
        ultimo_erro = "erro desconhecido"

        for tentativa in (1, 2):
            try:
                bruto = self.cliente.gerar(mensagens)
            except Exception as e:
                lat = round((time.perf_counter() - inicio) * 1000)
                return None, f"erro_juiz: {type(e).__name__}: {str(e)[:200]}", lat

            try:
                dados: dict[str, Any] = extrair_json(bruto)
                j = JulgamentoCaso.model_validate(dados)
                if fatos_obrigatorios and len(j.correcao.fatos_cobertos) != len(fatos_obrigatorios):
                    raise ValueError(
                        f"fatos_cobertos deve ter {len(fatos_obrigatorios)} item(ns), "
                        f"veio {len(j.correcao.fatos_cobertos)}"
                    )
                if not fatos_obrigatorios:
                    j.correcao.fatos_cobertos = []
                lat = round((time.perf_counter() - inicio) * 1000)
                return j, None, lat
            except (ValueError, ValidationError, TypeError) as e:
                ultimo_erro = f"juiz_invalido (tentativa {tentativa}): {str(e)[:240]}"
                if tentativa == 1:
                    mensagens = mensagens + [
                        ("assistant", bruto[:2000]),
                        (
                            "user",
                            f"JSON inválido ou fora da rubrica ({str(e)[:200]}). "
                            f"Notas devem ser inteiros de 1 a 5 e fatos_cobertos deve ter exatamente "
                            f"{len(fatos_obrigatorios)} booleano(s). Responda SOMENTE com o JSON corrigido.",
                        ),
                    ]

        lat = round((time.perf_counter() - inicio) * 1000)
        return None, ultimo_erro, lat
