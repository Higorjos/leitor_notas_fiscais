"""Cliente do LLM multimodal (Groq), com retentativa real, PDF e controle de custo.

Decisões técnicas:
- `max_retries=0` no cliente Groq para evitar multiplicação oculta de retentativas
  sobre o nosso loop explícito com backoff exponencial e respeito ao `Retry-After`.
- `GROQ_MAX_TOKENS` padrão 600: nos testes reais (logs/uso.csv), a maior saída
  observada foi 389 tokens, e a cota `on_demand` da Groq limita OTPM em 1.000.
  Valores acima de 1.000 provocaram erros HTTP 429 ("Request too large").
- Otimização de imagem (redimensiona apenas acima de 1.280 px) e suporte real
  a PDF (renderizado com `pypdfium2`, opcional).
- Redação automática de credenciais (`gsk_...`) em logs e mensagens de erro.
"""

from __future__ import annotations

import base64
import csv
import io
import mimetypes
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from PIL import Image

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # permite testes offline sem python-dotenv instalado
    pass

MODELO_PADRAO = os.getenv("GROQ_VISION_MODEL", "qwen/qwen3.8-27b")
PRECO_INPUT_POR_1M = float(os.getenv("PRECO_INPUT_POR_1M_USD", "0.20"))
PRECO_OUTPUT_POR_1M = float(os.getenv("PRECO_OUTPUT_POR_1M_USD", "0.60"))
MAX_TOKENS_PADRAO = int(os.getenv("GROQ_MAX_TOKENS", "600"))
TIMEOUT_SEGUNDOS = float(os.getenv("GROQ_TIMEOUT_SEGUNDOS", "45"))
MAX_LADO_IMAGEM = int(os.getenv("MAX_LADO_IMAGEM", "1280"))
MAX_PAGINAS_PDF = int(os.getenv("MAX_PAGINAS_PDF", "2"))

LOG_PATH = Path(__file__).resolve().parent.parent / "logs" / "uso.csv"
LOG_CAMPOS_ATUAIS = [
    "timestamp",
    "modelo",
    "tokens_entrada",
    "tokens_saida",
    "latencia_segundos",
    "custo_usd",
    "tentativa",
    "status",
    "prompt_versao",
    "referencia",
]
MAX_TENTATIVAS = 3
ESPERA_BASE_SEGUNDOS = 2.0
ESPERA_MAXIMA_SEGUNDOS = 30.0
CODIGOS_RETENTAVEIS = {429, 500, 502, 503, 504}
PADRAO_SEGREDO = re.compile(r"gsk_[A-Za-z0-9_-]+")


@dataclass
class RespostaModelo:
    texto: str
    tokens_entrada: int
    tokens_saida: int
    latencia_segundos: float
    custo_usd: float
    modelo: str
    cache_hit: bool = False


class ErroClienteModelo(RuntimeError):
    """Erro de alto nível com mensagem amigável e sem credenciais expostas."""


def redigir_segredos(texto: str) -> str:
    """Mascara chaves da API Groq caso apareçam em mensagens de erro externas."""
    return PADRAO_SEGREDO.sub("gsk_***REDIGIDO***", str(texto))


def _detectar_mime(caminho: Path) -> str:
    ext = caminho.suffix.lower()
    if ext in {".jpg", ".jpeg"}:
        return "image/jpeg"
    if ext == ".png":
        return "image/png"
    if ext == ".webp":
        return "image/webp"
    if ext == ".gif":
        return "image/gif"
    adivinhado, _ = mimetypes.guess_type(str(caminho))
    return adivinhado or "image/png"


def renderizar_pdf_para_imagens(
    caminho_pdf: str | Path,
    max_paginas: int = MAX_PAGINAS_PDF,
    escala: float = 2.0,
) -> tuple[list[Image.Image], int]:
    """Renderiza até `max_paginas` páginas do PDF em imagens RGB usando pypdfium2."""
    try:
        import pypdfium2 as pdfium  # type: ignore[import-not-found]
    except ImportError as exc:
        raise ErroClienteModelo(
            "O suporte a PDF requer o pacote 'pypdfium2'. Instale com "
            "`pip install pypdfium2` ou envie a nota em formato PNG/JPG."
        ) from exc

    doc = None
    try:
        doc = pdfium.PdfDocument(str(caminho_pdf))
        total_paginas = len(doc)
        if total_paginas == 0:
            raise ErroClienteModelo("O arquivo PDF enviado não possui páginas.")
        imagens: list[Image.Image] = []
        for idx in range(min(total_paginas, max_paginas)):
            pagina = doc[idx]
            try:
                bitmap = pagina.render(scale=escala)
                try:
                    img = bitmap.to_pil().convert("RGB")
                finally:
                    bitmap.close()
                imagens.append(img)
            finally:
                pagina.close()
        return imagens, total_paginas
    except ErroClienteModelo:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ErroClienteModelo(
            f"Não foi possível abrir o PDF enviado (arquivo corrompido ou protegido). "
            f"Detalhe: {redigir_segredos(str(exc))}"
        ) from exc
    finally:
        if doc is not None:
            doc.close()


def _empilhar_imagens_vertical(imagens: list[Image.Image]) -> Image.Image:
    if len(imagens) == 1:
        return imagens[0]
    largura_max = max(im.width for im in imagens)
    espacamento = 16
    altura_total = sum(im.height for im in imagens) + espacamento * (len(imagens) - 1)
    canvas = Image.new("RGB", (largura_max, altura_total), "white")
    y = 0
    for im in imagens:
        canvas.paste(im, (0, y))
        y += im.height + espacamento
    return canvas


def preparar_imagem_base64(
    caminho_arquivo: str | Path,
    max_lado: int = MAX_LADO_IMAGEM,
) -> tuple[str, str]:
    """Carrega imagem ou PDF, otimiza se necessário e retorna (base64, mime_type).

    Imagens pequenas (<= max_lado e <= 1,5 MB) têm os bytes originais preservados
    para manter reprodutibilidade nos benchmarks.
    """
    caminho = Path(caminho_arquivo)
    if not caminho.exists():
        raise ErroClienteModelo(f"Arquivo não encontrado: {caminho.name}")

    if caminho.suffix.lower() == ".pdf":
        imagens, _ = renderizar_pdf_para_imagens(caminho)
        img = _empilhar_imagens_vertical(imagens)
        if max(img.size) > max_lado:
            img.thumbnail((max_lado, max_lado), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=85, optimize=True)
        return base64.b64encode(buf.getvalue()).decode("utf-8"), "image/jpeg"

    raw = caminho.read_bytes()
    mime = _detectar_mime(caminho)
    try:
        with Image.open(io.BytesIO(raw)) as img_orig:
            largura, altura = img_orig.size
            if max(largura, altura) <= max_lado and len(raw) <= 1_500_000 and mime in {
                "image/png",
                "image/jpeg",
                "image/webp",
            }:
                return base64.b64encode(raw).decode("utf-8"), mime

            if img_orig.mode in {"RGBA", "LA", "P"}:
                fundo = Image.new("RGB", img_orig.size, "white")
                rgba = img_orig.convert("RGBA")
                fundo.paste(rgba, mask=rgba.split()[-1])
                img = fundo
            else:
                img = img_orig.convert("RGB")

            if max(img.size) > max_lado:
                img.thumbnail((max_lado, max_lado), Image.Resampling.LANCZOS)

            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=85, optimize=True)
            return base64.b64encode(buf.getvalue()).decode("utf-8"), "image/jpeg"
    except Exception as exc:  # noqa: BLE001
        raise ErroClienteModelo(
            "Arquivo inválido ou imagem corrompida. Envie um PNG, JPG, WEBP ou PDF legível."
        ) from exc


def _garantir_migracao_log() -> None:
    """Migra logs antigos (8 colunas) para o novo cabeçalho sem perder histórico."""
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    if not LOG_PATH.exists() or LOG_PATH.stat().st_size == 0:
        with open(LOG_PATH, "w", newline="", encoding="utf-8") as f:
            csv.DictWriter(f, fieldnames=LOG_CAMPOS_ATUAIS).writeheader()
        return

    with open(LOG_PATH, "r", newline="", encoding="utf-8") as f:
        leitor = csv.DictReader(f)
        cabecalho = leitor.fieldnames or []
        if cabecalho == LOG_CAMPOS_ATUAIS:
            return
        linhas_antigas = list(leitor)

    with open(LOG_PATH, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=LOG_CAMPOS_ATUAIS)
        writer.writeheader()
        for linha in linhas_antigas:
            writer.writerow({col: linha.get(col, "") for col in LOG_CAMPOS_ATUAIS})


def _registrar_uso(linha: dict) -> None:
    _garantir_migracao_log()
    registro = {col: linha.get(col, "") for col in LOG_CAMPOS_ATUAIS}
    registro["status"] = redigir_segredos(str(registro["status"]))
    with open(LOG_PATH, "a", newline="", encoding="utf-8") as f:
        csv.DictWriter(f, fieldnames=LOG_CAMPOS_ATUAIS).writerow(registro)


def _calcular_custo(tokens_entrada: int, tokens_saida: int) -> float:
    return (tokens_entrada / 1_000_000) * PRECO_INPUT_POR_1M + (
        tokens_saida / 1_000_000
    ) * PRECO_OUTPUT_POR_1M


def _extrair_retry_after(erro: Exception) -> Optional[float]:
    resposta = getattr(erro, "response", None)
    headers = getattr(resposta, "headers", None) if resposta is not None else None
    if not headers:
        return None
    valor = headers.get("retry-after") or headers.get("Retry-After")
    if valor is None:
        return None
    try:
        segundos = float(valor)
        return max(0.5, min(segundos, ESPERA_MAXIMA_SEGUNDOS))
    except ValueError:
        return None


def _eh_erro_retentavel(erro: Exception) -> tuple[bool, str]:
    """Classifica erros em transitórios (retentar) vs permanentes (falhar rápido)."""
    msg = redigir_segredos(str(erro))
    msg_lower = msg.lower()
    status_code = getattr(erro, "status_code", None)

    if status_code in {401, 403} or "invalid_api_key" in msg_lower or "invalid api key" in msg_lower:
        return False, "Chave de API inválida ou sem permissão. Verifique GROQ_API_KEY no arquivo .env."

    if "request too large" in msg_lower or "exceed the enforced limit" in msg_lower:
        return (
            False,
            "Requisição acima da cota de tokens por minuto (OTPM) da Groq. "
            "Reduza GROQ_MAX_TOKENS no .env ou aguarde 1 minuto antes de tentar novamente.",
        )

    if status_code in {400, 404, 422}:
        return (
            False,
            f"Requisição recusada pelo provedor (HTTP {status_code}). "
            "Confira se o modelo configurado em GROQ_VISION_MODEL ainda existe e aceita visão.",
        )

    if status_code in CODIGOS_RETENTAVEIS:
        return True, f"Serviço temporariamente indisponível ou limite atingido (HTTP {status_code})."

    if any(termo in msg_lower for termo in ("timeout", "timed out", "connection", "rate_limit", "rate limit")):
        return True, "Falha temporária de conexão ou limite de taxa da API."

    return False, f"Erro inesperado ao chamar a API: {msg}"


def chamar_modelo_multimodal(
    prompt_texto: str,
    caminho_imagem: str,
    modelo: str = MODELO_PADRAO,
    max_tokens: int = MAX_TOKENS_PADRAO,
    prompt_versao: str = "",
    referencia: str = "",
) -> RespostaModelo:
    """Envia prompt + imagem/PDF à Groq com backoff exponencial real e log seguro."""
    chave = (os.getenv("GROQ_API_KEY") or "").strip()
    if not chave or "coloque_sua_chave" in chave.lower():
        raise ErroClienteModelo(
            "GROQ_API_KEY não configurada. Copie .env.example para .env e preencha sua chave."
        )

    try:
        from groq import Groq
    except ImportError as exc:
        raise ErroClienteModelo(
            "O pacote 'groq' não está instalado. Execute `pip install -r requirements.txt`."
        ) from exc

    imagem_b64, mime_type = preparar_imagem_base64(caminho_imagem)
    # max_retries=0 evita retentativas duplicadas internas do SDK.
    cliente = Groq(api_key=chave, max_retries=0, timeout=TIMEOUT_SEGUNDOS)

    ultimo_resumo = "Falha desconhecida."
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
                                    "url": f"data:{mime_type};base64,{imagem_b64}"
                                },
                            },
                        ],
                    }
                ],
                temperature=0.1,
                max_tokens=max_tokens,
            )
            latencia = time.monotonic() - inicio
            uso = resposta.usage
            tokens_entrada = getattr(uso, "prompt_tokens", 0) or 0
            tokens_saida = getattr(uso, "completion_tokens", 0) or 0
            custo = _calcular_custo(tokens_entrada, tokens_saida)
            conteudo = resposta.choices[0].message.content or ""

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
                    "prompt_versao": prompt_versao,
                    "referencia": referencia or Path(caminho_imagem).name,
                }
            )

            return RespostaModelo(
                texto=conteudo,
                tokens_entrada=tokens_entrada,
                tokens_saida=tokens_saida,
                latencia_segundos=latencia,
                custo_usd=custo,
                modelo=modelo,
            )
        except Exception as exc:  # noqa: BLE001
            latencia = time.monotonic() - inicio
            retentavel, resumo = _eh_erro_retentavel(exc)
            ultimo_resumo = resumo
            _registrar_uso(
                {
                    "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "modelo": modelo,
                    "tokens_entrada": 0,
                    "tokens_saida": 0,
                    "latencia_segundos": round(latencia, 3),
                    "custo_usd": 0,
                    "tentativa": tentativa,
                    "status": f"erro: {redigir_segredos(str(exc))}",
                    "prompt_versao": prompt_versao,
                    "referencia": referencia or Path(caminho_imagem).name,
                }
            )
            if not retentavel:
                raise ErroClienteModelo(resumo) from exc
            if tentativa < MAX_TENTATIVAS:
                retry_after = _extrair_retry_after(exc)
                espera = (
                    retry_after
                    if retry_after is not None
                    else min(ESPERA_BASE_SEGUNDOS * (2 ** (tentativa - 1)), ESPERA_MAXIMA_SEGUNDOS)
                )
                time.sleep(espera)

    raise ErroClienteModelo(
        f"{ultimo_resumo} (após {MAX_TENTATIVAS} tentativas). Tente novamente em instantes."
    )
