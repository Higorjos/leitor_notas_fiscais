"""Orquestra a extração: seleciona o prompt versionado, chama o modelo e valida com Pydantic."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Optional

from pydantic import ValidationError

from .client import MODELO_PADRAO, RespostaModelo, chamar_modelo_multimodal
from .schemas import NotaFiscal

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"
PROMPT_ATUAL = "extracao_v2.md"


class ErroExtracao(RuntimeError):
    """Erro amigável para exibir na interface quando a extração ou validação falha."""


def listar_prompts() -> list[str]:
    """Lista os arquivos de prompt versionados disponíveis em `prompts/`."""
    if not PROMPTS_DIR.exists():
        return []
    return sorted(p.name for p in PROMPTS_DIR.glob("extracao_*.md"))


def calcular_hash_bytes(conteudo: bytes) -> str:
    """Retorna SHA-256 curto para cache por conteúdo de arquivo."""
    return hashlib.sha256(conteudo).hexdigest()


def _carregar_prompt(nome_arquivo: str = PROMPT_ATUAL) -> str:
    caminho = PROMPTS_DIR / nome_arquivo
    if not caminho.exists():
        raise ErroExtracao(f"Arquivo de prompt não encontrado: {nome_arquivo}")
    return caminho.read_text(encoding="utf-8")


def _extrair_json(texto: str) -> dict:
    """Extrai objeto JSON mesmo quando o modelo envolve em ```json``` ou <think>...</think>."""
    limpo = re.sub(r"<think>.*?</think>", "", texto or "", flags=re.DOTALL).strip()
    bloco = re.search(r"```(?:json)?\s*(.*?)\s*```", limpo, re.DOTALL | re.IGNORECASE)
    if bloco:
        limpo = bloco.group(1).strip()

    try:
        resultado = json.loads(limpo)
    except json.JSONDecodeError:
        inicio = limpo.find("{")
        fim = limpo.rfind("}")
        if inicio == -1 or fim == -1 or fim <= inicio:
            raise
        resultado = json.loads(limpo[inicio : fim + 1])

    if not isinstance(resultado, dict):
        raise json.JSONDecodeError("JSON raiz não é um objeto.", limpo, 0)
    return resultado


def extrair_nota_fiscal(
    caminho_imagem: str,
    prompt_arquivo: str = PROMPT_ATUAL,
    modelo: Optional[str] = None,
    referencia: str = "",
) -> tuple[NotaFiscal, RespostaModelo]:
    """Lê a imagem/PDF e devolve (NotaFiscal validada, metadados da chamada)."""
    prompt = _carregar_prompt(prompt_arquivo)
    resposta = chamar_modelo_multimodal(
        prompt_texto=prompt,
        caminho_imagem=caminho_imagem,
        modelo=modelo or MODELO_PADRAO,
        prompt_versao=prompt_arquivo,
        referencia=referencia,
    )

    try:
        dados = _extrair_json(resposta.texto)
    except json.JSONDecodeError as exc:
        raise ErroExtracao(
            "O modelo não devolveu um JSON válido para esta imagem. "
            "Tente uma foto mais nítida ou com melhor iluminação."
        ) from exc

    try:
        nota = NotaFiscal.model_validate(dados)
    except ValidationError as exc:
        erro_principal = exc.errors()[0]
        campo = ".".join(str(p) for p in erro_principal.get("loc", [])) or "desconhecido"
        raise ErroExtracao(
            f"A resposta do modelo divergiu do esquema esperado no campo '{campo}' "
            f"({erro_principal.get('msg', 'valor inválido')})."
        ) from exc

    return nota, resposta
