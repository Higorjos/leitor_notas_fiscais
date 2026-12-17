"""Esquemas Pydantic para validar a saída do LLM multimodal.

O LLM lê a imagem/PDF da nota fiscal ou recibo e deve devolver um JSON
que se encaixe exatamente em `NotaFiscal`. Qualquer campo que o modelo
não conseguir ler com confiança vem como `null` e cai em `confianca_baixa`,
que é o gatilho para o alerta de revisão humana (ver src/alertas.py).
"""

from __future__ import annotations

from datetime import date
from enum import Enum
from typing import Optional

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


class Item(BaseModel):
    """Um item de linha dentro da nota fiscal/recibo."""

    descricao: str = Field(..., description="Descrição do item como aparece na nota")
    quantidade: Optional[float] = Field(None, ge=0)
    valor_unitario: Optional[float] = Field(None, ge=0)
    valor_total: Optional[float] = Field(None, ge=0)


class NotaFiscal(BaseModel):
    """Saída estruturada da extração de uma nota fiscal ou recibo."""

    estabelecimento: Optional[str] = Field(None, description="Nome do estabelecimento/emissor")
    cnpj: Optional[str] = Field(None, description="CNPJ do emissor, se legível, só dígitos")
    data_emissao: Optional[date] = Field(None, description="Data da compra/emissão")
    valor_total: Optional[float] = Field(None, ge=0, description="Valor total da nota")
    categoria: Categoria = Field(Categoria.OUTROS, description="Categoria de despesa sugerida pelo modelo")
    itens: list[Item] = Field(default_factory=list)
    confianca_extracao: float = Field(
        ..., ge=0, le=1, description="Confiança do modelo na extração geral (0 a 1)"
    )
    campos_nao_lidos: list[str] = Field(
        default_factory=list, description="Nomes dos campos que o modelo não conseguiu ler"
    )
    observacao_modelo: Optional[str] = Field(
        None, description="Qualquer observação livre do modelo sobre dificuldades de leitura"
    )

    @field_validator("cnpj")
    @classmethod
    def limpar_cnpj(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        digitos = "".join(ch for ch in v if ch.isdigit())
        return digitos or None

    @property
    def confianca_baixa(self) -> bool:
        return self.confianca_extracao < 0.6 or bool(self.campos_nao_lidos)


class TipoAlerta(str, Enum):
    VALOR_FORA_DO_PADRAO = "valor_fora_do_padrao"
    POSSIVEL_DUPLICIDADE = "possivel_duplicidade"
    BAIXA_CONFIANCA = "baixa_confianca"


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
