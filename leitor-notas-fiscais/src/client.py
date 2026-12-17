"""Cliente do LLM multimodal (Groq), com retentativa e registro de custo/latência.

Por que Groq: inferência rápida e um nível gratuito generoso, bom para testar
muitas notas fiscais durante o desenvolvimento. O preço por token muda com
frequência — confirme os valores atuais em https://console.groq.com/docs/pricing
e ajuste PRECO_INPUT_POR_1M / PRECO_OUTPUT_POR_1M no .env antes de calcular a
estimativa de custo mensal do relatório (Seção 5 do roteiro).

Modelo de visão: o nome do modelo multimodal da Groq muda ao longo do tempo
(ver https://console.groq.com/docs/vision para o atual). Configurável via
GROQ_VISION_MODEL no .env; o padrão abaixo era o vigente em dez/2026.
"""

from __future__ import annotations

import base64
import csv
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
from groq import Groq

load_dotenv()

MODELO_PADRAO = os.getenv("GROQ_VISION_MODEL", "qwen/qwen3.6-27b")
PRECO_INPUT_POR_1M = float(os.getenv("PRECO_INPUT_POR_1M_USD", "0.20"))
PRECO_OUTPUT_POR_1M = float(os.getenv("PRECO_OUTPUT_POR_1M_USD", "0.60"))

LOG_PATH = Path(__file__).resolve().parent.parent / "logs" / "uso.csv"
MAX_TENTATIVAS = 3
ESPERA_BASE_SEGUNDOS = 2


@dataclass
class RespostaModelo:
    texto: str
    tokens_entrada: int
    tokens_saida: int
    latencia_segundos: float
    custo_usd: float
    modelo: str


class ErroClienteModelo(RuntimeError):
    """Erro de alto nível após esgotar as retentativas, com mensagem amigável para a interface."""


def _codificar_imagem(caminho_imagem: str) -> str:
    with open(caminho_imagem, "rb") as f:
        return base64.b64encode(f.read()).decode("utf-8")


def _registrar_uso(linha: dict) -> None:
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    existe = LOG_PATH.exists()
    with open(LOG_PATH, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(linha.keys()))
        if not existe:
            writer.writeheader()
        writer.writerow(linha)


def _calcular_custo(tokens_entrada: int, tokens_saida: int) -> float:
    return (tokens_entrada / 1_000_000) * PRECO_INPUT_POR_1M + (
        tokens_saida / 1_000_000
    ) * PRECO_OUTPUT_POR_1M


def chamar_modelo_multimodal(
    prompt_texto: str,
    caminho_imagem: str,
    modelo: str = MODELO_PADRAO,
) -> RespostaModelo:
    """Envia o prompt + imagem ao Groq, com retentativa exponencial.

    Levanta ErroClienteModelo com uma mensagem compreensível se todas as
    tentativas falharem (ex.: API fora do ar, cota esgotada, chave inválida).
    """

    chave = os.getenv("GROQ_API_KEY")
    if not chave:
        raise ErroClienteModelo(
            "GROQ_API_KEY não encontrada. Configure-a no arquivo .env (veja .env.example)."
        )

    cliente = Groq(api_key=chave)
    imagem_b64 = _codificar_imagem(caminho_imagem)

    ultimo_erro: Optional[Exception] = None
    for tentativa in range(1, MAX_TENTATIVAS + 1):
        inicio = time.monotonic()
        try:
            resposta = cliente.chat.completions.create(
                model=modelo,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt_texto},
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": f"data:image/jpeg;base64,{imagem_b64}"
                                },
                            },
                        ],
                    }
                ],
                temperature=0.1,
                max_tokens=800,
            )
            latencia = time.monotonic() - inicio
            uso = resposta.usage
            tokens_entrada = getattr(uso, "prompt_tokens", 0) or 0
            tokens_saida = getattr(uso, "completion_tokens", 0) or 0
            custo = _calcular_custo(tokens_entrada, tokens_saida)

            _registrar_uso(
                {
                    "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "modelo": modelo,
                    "tokens_entrada": tokens_entrada,
                    "tokens_saida": tokens_saida,
                    "latencia_segundos": round(latencia, 3),
                    "custo_usd": round(custo, 6),
                    "tentativa": tentativa,
                    "status": "sucesso",
                }
            )

            return RespostaModelo(
                texto=resposta.choices[0].message.content,
                tokens_entrada=tokens_entrada,
                tokens_saida=tokens_saida,
                latencia_segundos=latencia,
                custo_usd=custo,
                modelo=modelo,
            )
        except Exception as e:  # noqa: BLE001 - queremos capturar qualquer erro da API
            ultimo_erro = e
            _registrar_uso(
                {
                    "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "modelo": modelo,
                    "tokens_entrada": 0,
                    "tokens_saida": 0,
                    "latencia_segundos": round(time.monotonic() - inicio, 3),
                    "custo_usd": 0,
                    "tentativa": tentativa,
                    "status": f"erro: {e}",
                }
            )
            if tentativa < MAX_TENTATIVAS:
                time.sleep(ESPERA_BASE_SEGUNDOS * tentativa)

    raise ErroClienteModelo(
        "Não foi possível ler a nota fiscal agora (API indisponível ou cota "
        f"esgotada após {MAX_TENTATIVAS} tentativas). Tente novamente em instantes. "
        f"Detalhe técnico: {ultimo_erro}"
    )
