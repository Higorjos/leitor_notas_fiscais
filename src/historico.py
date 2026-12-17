"""Histórico de lançamentos em CSV local (estratégia de contexto do projeto).

Armazena os lançamentos confirmados pelo usuário para:
1. Detectar possível duplicidade (data + valor + estabelecimento não nulos);
2. Comparar valores com a média histórica da categoria;
3. Gerar resumo financeiro por categoria e exportação CSV.
"""

from __future__ import annotations

import csv
import io
import statistics
import uuid
from collections import defaultdict
from pathlib import Path
from typing import Optional

from .schemas import Categoria, Lancamento, NotaFiscal

HISTORICO_PATH = Path(__file__).resolve().parent.parent / "historico" / "lancamentos.csv"
CAMPOS = [
    "id",
    "data_emissao",
    "estabelecimento",
    "categoria",
    "valor_total",
    "confianca_extracao",
    "alertas",
]


def _garantir_arquivo(caminho: Path = HISTORICO_PATH) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    if not caminho.exists() or caminho.stat().st_size == 0:
        with open(caminho, "w", newline="", encoding="utf-8") as f:
            csv.DictWriter(f, fieldnames=CAMPOS).writeheader()


def carregar_lancamentos(caminho: Path = HISTORICO_PATH) -> list[Lancamento]:
    """Lê o histórico tolerando BOM UTF-8 (Excel) e linhas em branco/corrompidas."""
    _garantir_arquivo(caminho)
    lancamentos: list[Lancamento] = []
    with open(caminho, newline="", encoding="utf-8-sig") as f:
        for linha in csv.DictReader(f):
            if not linha or not linha.get("id"):
                continue
            try:
                categoria = Categoria(linha["categoria"])
            except (KeyError, ValueError):
                categoria = Categoria.OUTROS
            valor_str = (linha.get("valor_total") or "").strip()
            conf_str = (linha.get("confianca_extracao") or "0").strip()
            try:
                lancamentos.append(
                    Lancamento(
                        id=linha["id"].strip(),
                        data_emissao=(linha.get("data_emissao") or "").strip() or None,
                        estabelecimento=(linha.get("estabelecimento") or "").strip() or None,
                        categoria=categoria,
                        valor_total=float(valor_str) if valor_str != "" else None,
                        confianca_extracao=float(conf_str),
                        alertas=[
                            a for a in (linha.get("alertas") or "").split("|") if a.strip()
                        ],
                    )
                )
            except (ValueError, TypeError):
                continue
    return lancamentos


def media_por_categoria(
    categoria: Categoria,
    lancamentos: Optional[list[Lancamento]] = None,
    minimo_amostras: int = 3,
) -> Optional[float]:
    base = lancamentos if lancamentos is not None else carregar_lancamentos()
    valores = [
        l.valor_total
        for l in base
        if l.categoria == categoria and l.valor_total is not None
    ]
    if len(valores) < minimo_amostras:
        return None
    return statistics.mean(valores)


def buscar_possivel_duplicata(
    nota: NotaFiscal,
    lancamentos: Optional[list[Lancamento]] = None,
) -> Optional[Lancamento]:
    """Exige data, valor e estabelecimento preenchidos para evitar falso positivo com None."""
    if nota.data_emissao is None or nota.valor_total is None or not nota.estabelecimento:
        return None
    nome_alvo = nota.estabelecimento.strip().lower()
    base = lancamentos if lancamentos is not None else carregar_lancamentos()
    for l in base:
        if l.data_emissao is None or l.valor_total is None or not l.estabelecimento:
            continue
        if (
            l.data_emissao == nota.data_emissao
            and abs(l.valor_total - nota.valor_total) < 0.01
            and l.estabelecimento.strip().lower() == nome_alvo
        ):
            return l
    return None


def confirmar_lancamento(
    nota: NotaFiscal,
    alertas: list[str],
    caminho: Path = HISTORICO_PATH,
) -> Lancamento:
    """Grava a nota como lançamento confirmado no histórico (preserva valor 0.0)."""
    _garantir_arquivo(caminho)
    lancamento = Lancamento(
        id=str(uuid.uuid4())[:8],
        data_emissao=nota.data_emissao,
        estabelecimento=nota.estabelecimento,
        categoria=nota.categoria,
        valor_total=nota.valor_total,
        confianca_extracao=nota.confianca_extracao,
        alertas=alertas,
    )
    with open(caminho, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CAMPOS)
        writer.writerow(
            {
                "id": lancamento.id,
                "data_emissao": lancamento.data_emissao or "",
                "estabelecimento": lancamento.estabelecimento or "",
                "categoria": lancamento.categoria.value,
                "valor_total": "" if lancamento.valor_total is None else f"{lancamento.valor_total:.2f}",
                "confianca_extracao": f"{lancamento.confianca_extracao:.4f}",
                "alertas": "|".join(lancamento.alertas),
            }
        )
    return lancamento


def excluir_lancamento(lancamento_id: str, caminho: Path = HISTORICO_PATH) -> bool:
    """Remove um lançamento pelo ID e reescreve o CSV. Retorna True se removido."""
    lancamentos = carregar_lancamentos(caminho)
    restantes = [l for l in lancamentos if l.id != lancamento_id]
    if len(restantes) == len(lancamentos):
        return False
    with open(caminho, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CAMPOS)
        writer.writeheader()
        for l in restantes:
            writer.writerow(
                {
                    "id": l.id,
                    "data_emissao": l.data_emissao or "",
                    "estabelecimento": l.estabelecimento or "",
                    "categoria": l.categoria.value,
                    "valor_total": "" if l.valor_total is None else f"{l.valor_total:.2f}",
                    "confianca_extracao": f"{l.confianca_extracao:.4f}",
                    "alertas": "|".join(l.alertas),
                }
            )
    return True


def resumo_por_categoria(
    lancamentos: Optional[list[Lancamento]] = None,
) -> dict[Categoria, float]:
    """Soma o valor total confirmado por categoria."""
    base = lancamentos if lancamentos is not None else carregar_lancamentos()
    totais: dict[Categoria, float] = defaultdict(float)
    for l in base:
        if l.valor_total is not None:
            totais[l.categoria] += l.valor_total
    return {k: round(v, 2) for k, v in sorted(totais.items(), key=lambda x: x[1], reverse=True)}


def exportar_csv_bytes(lancamentos: Optional[list[Lancamento]] = None) -> bytes:
    """Exporta o histórico como CSV UTF-8 com BOM para abrir corretamente no Excel."""
    base = lancamentos if lancamentos is not None else carregar_lancamentos()
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CAMPOS)
    writer.writeheader()
    for l in base:
        writer.writerow(
            {
                "id": l.id,
                "data_emissao": l.data_emissao or "",
                "estabelecimento": l.estabelecimento or "",
                "categoria": l.categoria.value,
                "valor_total": "" if l.valor_total is None else f"{l.valor_total:.2f}",
                "confianca_extracao": f"{l.confianca_extracao:.4f}",
                "alertas": "|".join(l.alertas),
            }
        )
    return buf.getvalue().encode("utf-8-sig")
