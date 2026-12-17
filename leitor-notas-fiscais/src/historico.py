"""Histórico de lançamentos em CSV local.

É a "estratégia de contexto" do projeto (Seção 3.5 do relatório): a aplicação
não é conversacional, mas usa o histórico de lançamentos já confirmados para
comparar valores por categoria e detectar duplicidade, o que também conta
como memória/contexto no sentido do enunciado.
"""

from __future__ import annotations

import csv
import statistics
import uuid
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


def _garantir_arquivo() -> None:
    HISTORICO_PATH.parent.mkdir(parents=True, exist_ok=True)
    if not HISTORICO_PATH.exists():
        with open(HISTORICO_PATH, "w", newline="", encoding="utf-8") as f:
            csv.DictWriter(f, fieldnames=CAMPOS).writeheader()


def carregar_lancamentos() -> list[Lancamento]:
    _garantir_arquivo()
    lancamentos = []
    with open(HISTORICO_PATH, newline="", encoding="utf-8") as f:
        for linha in csv.DictReader(f):
            lancamentos.append(
                Lancamento(
                    id=linha["id"],
                    data_emissao=linha["data_emissao"] or None,
                    estabelecimento=linha["estabelecimento"] or None,
                    categoria=Categoria(linha["categoria"]),
                    valor_total=float(linha["valor_total"]) if linha["valor_total"] else None,
                    confianca_extracao=float(linha["confianca_extracao"]),
                    alertas=linha["alertas"].split("|") if linha["alertas"] else [],
                )
            )
    return lancamentos


def media_por_categoria(categoria: Categoria) -> Optional[float]:
    valores = [
        l.valor_total
        for l in carregar_lancamentos()
        if l.categoria == categoria and l.valor_total is not None
    ]
    if len(valores) < 3:
        return None  # poucos dados ainda para uma média confiável
    return statistics.mean(valores)


def buscar_possivel_duplicata(nota: NotaFiscal) -> Optional[Lancamento]:
    for l in carregar_lancamentos():
        mesma_data = l.data_emissao == nota.data_emissao
        mesmo_valor = (
            l.valor_total is not None
            and nota.valor_total is not None
            and abs(l.valor_total - nota.valor_total) < 0.01
        )
        mesmo_estabelecimento = (
            l.estabelecimento
            and nota.estabelecimento
            and l.estabelecimento.strip().lower() == nota.estabelecimento.strip().lower()
        )
        if mesma_data and mesmo_valor and mesmo_estabelecimento:
            return l
    return None


def confirmar_lancamento(nota: NotaFiscal, alertas: list[str]) -> Lancamento:
    """Grava a nota como lançamento confirmado no histórico."""
    _garantir_arquivo()
    lancamento = Lancamento(
        id=str(uuid.uuid4())[:8],
        data_emissao=nota.data_emissao,
        estabelecimento=nota.estabelecimento,
        categoria=nota.categoria,
        valor_total=nota.valor_total,
        confianca_extracao=nota.confianca_extracao,
        alertas=alertas,
    )
    with open(HISTORICO_PATH, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CAMPOS)
        writer.writerow(
            {
                "id": lancamento.id,
                "data_emissao": lancamento.data_emissao or "",
                "estabelecimento": lancamento.estabelecimento or "",
                "categoria": lancamento.categoria.value,
                "valor_total": lancamento.valor_total or "",
                "confianca_extracao": lancamento.confianca_extracao,
                "alertas": "|".join(lancamento.alertas),
            }
        )
    return lancamento
