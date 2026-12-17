"""Esquemas Pydantic para validar a saída do LLM multimodal.

O LLM lê a imagem/PDF da nota fiscal ou recibo e deve devolver um JSON
que se encaixe em `NotaFiscal`. Validadores toleram formatos brasileiros
comuns (datas DD/MM/AAAA e valores como "R$ 1.234,56") sem inventar dados.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field, field_validator


class Categoria(str, Enum):
    ALIMENTACAO = "alimentacao"
    TRANSPORTE = "transporte"
    SAUDE = "saude"
    EDUCACAO = "educacao"
    MORADIA = "moradia"
    LAZER = "lazer"
    MATERIAL_ESCRITORIO = "material_escritorio"
    SERVICOS = "servicos"
    OUTROS = "outros"


CATEGORIA_LABELS: dict[Categoria, str] = {
    Categoria.ALIMENTACAO: "Alimentação",
    Categoria.TRANSPORTE: "Transporte",
    Categoria.SAUDE: "Saúde",
    Categoria.EDUCACAO: "Educação",
    Categoria.MORADIA: "Moradia",
    Categoria.LAZER: "Lazer",
    Categoria.MATERIAL_ESCRITORIO: "Material de escritório",
    Categoria.SERVICOS: "Serviços",
    Categoria.OUTROS: "Outros",
}

CAMPOS_CRITICOS: frozenset[str] = frozenset(
    {"estabelecimento", "data_emissao", "valor_total"}
)


def parse_valor_monetario(valor: Any) -> Any:
    """Converte strings brasileiras/internacionais ('R$ 1.234,56', '60,24') em float."""
    if valor is None or isinstance(valor, (int, float)):
        return valor
    if isinstance(valor, str):
        limpo = valor.strip()
        if not limpo or limpo.lower() in {"null", "none", "n/a", "-"}:
            return None
        limpo = re.sub(r"[Rr]\$\s*", "", limpo)
        limpo = limpo.replace(" ", "")
        # Formato brasileiro: 1.234,56 ou 60,24
        if "," in limpo and "." in limpo:
            if limpo.rfind(",") > limpo.rfind("."):
                limpo = limpo.replace(".", "").replace(",", ".")
            else:
                limpo = limpo.replace(",", "")
        elif "," in limpo:
            limpo = limpo.replace(",", ".")
        return float(limpo)
    return valor


def parse_data_flexivel(valor: Any) -> Any:
    """Aceita date, YYYY-MM-DD, DD/MM/YYYY, DD-MM-YYYY e YYYY/MM/DD."""
    if valor is None or isinstance(valor, date):
        return valor
    if isinstance(valor, str):
        texto = valor.strip()
        if not texto or texto.lower() in {"null", "none", "n/a", "-"}:
            return None
        for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d"):
            try:
                return datetime.strptime(texto, fmt).date()
            except ValueError:
                continue
    return valor


def formatar_brl(valor: Optional[float]) -> str:
    """Formata um número em moeda brasileira (ex.: R$ 1.234,56)."""
    if valor is None:
        return "não identificado"
    texto = f"{valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"R$ {texto}"


def formatar_quantidade(qtd: Optional[float]) -> str:
    """Remove zeros decimais desnecessários (1.0 -> '1', 1.5 -> '1,5')."""
    if qtd is None:
        return "-"
    if float(qtd).is_integer():
        return str(int(qtd))
    return f"{qtd:.3f}".rstrip("0").rstrip(".").replace(".", ",")


class Item(BaseModel):
    """Um item de linha dentro da nota fiscal/recibo."""

    descricao: str = Field(..., description="Descrição do item como aparece na nota")
    quantidade: Optional[float] = Field(None, ge=0)
    valor_unitario: Optional[float] = Field(None, ge=0)
    valor_total: Optional[float] = Field(None, ge=0)

    @field_validator("quantidade", "valor_unitario", "valor_total", mode="before")
    @classmethod
    def converter_numero(cls, v: Any) -> Any:
        return parse_valor_monetario(v)


class NotaFiscal(BaseModel):
    """Saída estruturada da extração de uma nota fiscal ou recibo."""

    estabelecimento: Optional[str] = Field(None, description="Nome do estabelecimento/emissor")
    cnpj: Optional[str] = Field(None, description="CNPJ do emissor, se legível, só dígitos")
    data_emissao: Optional[date] = Field(None, description="Data da compra/emissão")
    valor_total: Optional[float] = Field(None, ge=0, description="Valor total da nota")
    categoria: Categoria = Field(Categoria.OUTROS, description="Categoria de despesa sugerida")
    itens: list[Item] = Field(default_factory=list)
    confianca_extracao: float = Field(
        ..., ge=0, le=1, description="Confiança do modelo na extração geral (0 a 1)"
    )
    campos_nao_lidos: list[str] = Field(
        default_factory=list, description="Nomes dos campos que o modelo não conseguiu ler"
    )
    observacao_modelo: Optional[str] = Field(
        None, description="Observação livre do modelo sobre dificuldades de leitura"
    )

    @field_validator("data_emissao", mode="before")
    @classmethod
    def normalizar_data(cls, v: Any) -> Any:
        return parse_data_flexivel(v)

    @field_validator("valor_total", mode="before")
    @classmethod
    def normalizar_valor_total(cls, v: Any) -> Any:
        return parse_valor_monetario(v)

    @field_validator("categoria", mode="before")
    @classmethod
    def normalizar_categoria(cls, v: Any) -> Any:
        if isinstance(v, str):
            texto = v.strip().lower()
            try:
                return Categoria(texto)
            except ValueError:
                return Categoria.OUTROS
        return v

    @field_validator("cnpj", mode="before")
    @classmethod
    def limpar_cnpj(cls, v: Any) -> Optional[str]:
        if v is None:
            return None
        texto = str(v)
        digitos = "".join(ch for ch in texto if ch.isdigit())
        return digitos or None

    @field_validator("campos_nao_lidos", mode="before")
    @classmethod
    def normalizar_campos_nao_lidos(cls, v: Any) -> list[str]:
        if v is None:
            return []
        if isinstance(v, str):
            return [v.strip()] if v.strip() else []
        return [str(item).strip() for item in v if str(item).strip()]

    @property
    def cnpj_formatado(self) -> Optional[str]:
        if not self.cnpj:
            return None
        if len(self.cnpj) == 14:
            c = self.cnpj
            return f"{c[:2]}.{c[2:5]}.{c[5:8]}/{c[8:12]}-{c[12:]}"
        return self.cnpj

    @property
    def campos_criticos_ausentes(self) -> list[str]:
        faltando = []
        if not self.estabelecimento:
            faltando.append("estabelecimento")
        if self.data_emissao is None:
            faltando.append("data_emissao")
        if self.valor_total is None:
            faltando.append("valor_total")
        return faltando

    @property
    def soma_itens(self) -> Optional[float]:
        """Soma dos valores totais dos itens quando todos possuem valor preenchido."""
        if not self.itens or any(i.valor_total is None for i in self.itens):
            return None
        return round(sum(i.valor_total for i in self.itens if i.valor_total is not None), 2)

    @property
    def confianca_baixa(self) -> bool:
        criticos_nao_lidos = set(self.campos_nao_lidos) & CAMPOS_CRITICOS
        return (
            self.confianca_extracao < 0.6
            or bool(criticos_nao_lidos)
            or bool(self.campos_criticos_ausentes)
        )


class TipoAlerta(str, Enum):
    VALOR_FORA_DO_PADRAO = "valor_fora_do_padrao"
    POSSIVEL_DUPLICIDADE = "possivel_duplicidade"
    BAIXA_CONFIANCA = "baixa_confianca"
    DIVERGENCIA_SOMA = "divergencia_soma"
    CAMPO_OPCIONAL_AUSENTE = "campo_opcional_ausente"


class Alerta(BaseModel):
    tipo: TipoAlerta
    mensagem: str
    gravidade: str = Field("media", description="baixa | media | alta")


class Lancamento(BaseModel):
    """Um registro já confirmado no histórico (persistido em CSV)."""

    id: str
    data_emissao: Optional[date]
    estabelecimento: Optional[str]
    categoria: Categoria
    valor_total: Optional[float]
    confianca_extracao: float
    alertas: list[str] = Field(default_factory=list)
