"""Regras de alerta sobre uma nota fiscal já extraída.

Três tipos (ver schemas.TipoAlerta):
- valor_fora_do_padrao: valor muito acima da média da categoria no histórico
- possivel_duplicidade: mesma data + valor + estabelecimento já lançados
- baixa_confianca: o modelo não confiou na extração ou deixou campos em branco
  -> aciona a revisão humana (diferencial "Revisão humana" do enunciado)
"""

from __future__ import annotations

from .historico import buscar_possivel_duplicata, media_por_categoria
from .schemas import Alerta, NotaFiscal, TipoAlerta

LIMITE_MULTIPLICADOR_MEDIA = 2.0  # valor > 2x a média da categoria dispara alerta
LIMITE_CONFIANCA_BAIXA = 0.6


def gerar_alertas(nota: NotaFiscal) -> list[Alerta]:
    alertas: list[Alerta] = []

    if nota.confianca_extracao < LIMITE_CONFIANCA_BAIXA or nota.campos_nao_lidos:
        campos = ", ".join(nota.campos_nao_lidos) if nota.campos_nao_lidos else "algum campo"
        alertas.append(
            Alerta(
                tipo=TipoAlerta.BAIXA_CONFIANCA,
                mensagem=(
                    f"Confiança baixa na leitura ({nota.confianca_extracao:.0%}); "
                    f"revise manualmente: {campos}."
                ),
                gravidade="alta",
            )
        )

    duplicata = buscar_possivel_duplicata(nota)
    if duplicata:
        alertas.append(
            Alerta(
                tipo=TipoAlerta.POSSIVEL_DUPLICIDADE,
                mensagem=(
                    f"Já existe um lançamento com mesma data, valor e estabelecimento "
                    f"(id {duplicata.id}). Confirme antes de lançar de novo."
                ),
                gravidade="alta",
            )
        )

    if nota.valor_total is not None:
        media = media_por_categoria(nota.categoria)
        if media and nota.valor_total > media * LIMITE_MULTIPLICADOR_MEDIA:
            alertas.append(
                Alerta(
                    tipo=TipoAlerta.VALOR_FORA_DO_PADRAO,
                    mensagem=(
                        f"Valor R$ {nota.valor_total:.2f} está acima do normal para "
                        f"{nota.categoria.value} (média R$ {media:.2f})."
                    ),
                    gravidade="media",
                )
            )

    return alertas
