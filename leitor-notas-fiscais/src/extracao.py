"""Orquestra a extração: carrega o prompt, chama o modelo e valida contra o schema."""

from __future__ import annotations

import json
import re
from pathlib import Path

from pydantic import ValidationError

from .client import RespostaModelo, chamar_modelo_multimodal
from .schemas import NotaFiscal

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"
PROMPT_ATUAL = "extracao_v2.md"


class ErroExtracao(RuntimeError):
    """Erro amigável para exibir na interface quando a extração falha."""


def _carregar_prompt(nome_arquivo: str = PROMPT_ATUAL) -> str:
    caminho = PROMPTS_DIR / nome_arquivo
    return caminho.read_text(encoding="utf-8")


def _extrair_json(texto: str) -> dict:
    """O modelo deve responder só JSON, mas às vezes envolve em ```json ... ```."""
    texto = texto.strip()
    bloco = re.search(r"```(?:json)?\s*(.*?)\s*```", texto, re.DOTALL)
    if bloco:
        texto = bloco.group(1)
    return json.loads(texto)


def extrair_nota_fiscal(caminho_imagem: str) -> tuple[NotaFiscal, RespostaModelo]:
    """Lê a imagem/PDF e devolve (NotaFiscal validada, metadados da chamada).

    Levanta ErroExtracao com mensagem compreensível em dois casos:
    - a API falhou (ver ErroClienteModelo em client.py)
    - o modelo devolveu algo que não bate com o schema esperado
    """

    prompt = _carregar_prompt()
    resposta = chamar_modelo_multimodal(prompt, caminho_imagem)

    try:
        dados = _extrair_json(resposta.texto)
    except json.JSONDecodeError as e:
        raise ErroExtracao(
            "O modelo não devolveu um JSON válido para esta imagem. "
            "Tente uma foto mais nítida ou com melhor iluminação."
        ) from e

    try:
        nota = NotaFiscal.model_validate(dados)
    except ValidationError as e:
        raise ErroExtracao(
            "A resposta do modelo não tinha os campos esperados "
            f"(detalhe técnico: {e.errors()[0]['msg']})."
        ) from e

    return nota, resposta
