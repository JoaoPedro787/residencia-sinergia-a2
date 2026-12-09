"""Pacote de avaliação do A2 (busca e LLM-as-a-Judge)."""

from __future__ import annotations

from .busca import PERGUNTAS_FORA, Relatorio, avaliar, calibrar

__all__ = ["PERGUNTAS_FORA", "Relatorio", "avaliar", "calibrar"]
