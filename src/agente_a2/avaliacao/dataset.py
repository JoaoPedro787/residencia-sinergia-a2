"""Modelo e validação do dataset JSON de avaliação (Pydantic v2)."""

from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class _Estrito(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Esperado(_Estrito):
    deve_responder: bool = True
    base: str | None = None
    ids_relevantes: list[str] = Field(default_factory=list)
    resposta_referencia: str = ""
    fatos_obrigatorios: list[str] = Field(default_factory=list)
    nao_deve_conter: list[str] = Field(default_factory=list)

    @field_validator("resposta_referencia", mode="before")
    @classmethod
    def _normalizar_referencia(cls, v: Any) -> str:
        return "" if v is None else v

    @model_validator(mode="after")
    def _validar_abstencao(self) -> Esperado:
        if not self.deve_responder and self.ids_relevantes:
            raise ValueError("Quando deve_responder=false, ids_relevantes deve ser vazio")
        return self


class Caso(_Estrito):
    id: str = Field(min_length=1)
    acao: Literal["a2.responder"] = "a2.responder"
    pergunta: str = Field(min_length=1)
    intencao: Literal["F1", "F2", "F3", "F4", "F5", "F6", "F7"] | None = None
    perfil: str = "colaborador"
    historico_resumo: str | None = None
    tipo: Literal["factual", "parafrase", "situacional", "multi_trecho", "fora_escopo", "sensivel"]
    dificuldade: Literal["facil", "media", "dificil"]
    tags: list[str] = Field(default_factory=list)
    origem: Literal["sintetico", "manual", "feedback"] = "manual"
    revisado: bool = False
    esperado: Esperado


class Dataset(_Estrito):
    nome: str = Field(min_length=1)
    versao: str = Field(min_length=1)
    descricao: str = ""
    data_referencia: date
    criado_em: str | None = None
    gerado_por: dict[str, Any] | None = None
    casos: list[Caso] = Field(min_length=1)

    @model_validator(mode="after")
    def _validar_ids_unicos(self) -> Dataset:
        vistos: set[str] = set()
        duplicados: list[str] = []
        for c in self.casos:
            if c.id in vistos and c.id not in duplicados:
                duplicados.append(c.id)
            vistos.add(c.id)
        if duplicados:
            raise ValueError(f"IDs de casos duplicados: {', '.join(duplicados)}")
        return self


def sha256(path: Path | str) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def carregar(path: Path | str) -> Dataset:
    p = Path(path)
    dados = json.loads(p.read_text(encoding="utf-8"))
    return Dataset.model_validate(dados)


def salvar(ds: Dataset, path: Path | str) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    conteudo = json.dumps(ds.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n"
    p.write_text(conteudo, encoding="utf-8")
    return p
