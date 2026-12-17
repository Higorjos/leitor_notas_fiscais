"""Regras determinísticas de alerta e roteamento para revisão humana.

Regras:
- `baixa_confianca` (alta): confiança abaixo do limiar OU campo crítico ausente/não lido
  (estabelecimento, data_emissao, valor_total).
- `campo_opcional_ausente` (baixa): apenas campos secundários (ex.: cnpj) não lidos.
- `possivel_duplicidade` (alta): mesma data + valor + estabelecimento já lançados.
- `divergencia_soma` (media): soma dos itens diverge do valor_total em > R$ 0,05.
- `valor_fora_do_padrao` (media): valor > 2x a média histórica da categoria (>= 3 notas).
"""

from __future__ import annotations

from typing import Optional

from .historico import buscar_possivel_duplicata, carregar_lancamentos, media_por_categoria
from .schemas import (
    CAMPOS_CRITICOS,
    CATEGORIA_LABELS,
    Alerta,
    Lancamento,
    NotaFiscal,
    TipoAlerta,
    formatar_brl,
)

LIMITE_MULTIPLICADOR_MEDIA = 2.0
LIMITE_CONFIANCA_BAIXA = 0.6
TOLERANCIA_SOMA_ITENS = 0.05


def gerar_alertas(
    nota: NotaFiscal,
    lancamentos: Optional[list[Lancamento]] = None,
    limite_confianca: float = LIMITE_CONFIANCA_BAIXA,
) -> list[Alerta]:
    """Avalia a nota lendo o histórico apenas uma vez por execução."""
    historico = lancamentos if lancamentos is not None else carregar_lancamentos()
    alertas: list[Alerta] = []

    criticos = sorted(set(nota.campos_criticos_ausentes) | (set(nota.campos_nao_lidos) & CAMPOS_CRITICOS))
    opcionais = sorted(set(nota.campos_nao_lidos) - CAMPOS_CRITICOS)

    if nota.confianca_extracao < limite_confianca or criticos:
        detalhe = (
            f"revise manualmente: {', '.join(criticos)}."
            if criticos
            else "revise todos os campos antes de confirmar."
        )
        alertas.append(
            Alerta(
                tipo=TipoAlerta.BAIXA_CONFIANCA,
                mensagem=f"Confiança baixa na leitura ({nota.confianca_extracao:.0%}); {detalhe}",
                gravidade="alta",
            )
        )
    elif opcionais:
        alertas.append(
            Alerta(
                tipo=TipoAlerta.CAMPO_OPCIONAL_AUSENTE,
                mensagem=(
                    f"Campos secundários não identificados: {', '.join(opcionais)}. "
                    "Confira se constam no documento original."
                ),
                gravidade="baixa",
            )
        )

    soma_itens = nota.soma_itens
    if soma_itens is not None and nota.valor_total is not None:
        diferenca = abs(soma_itens - nota.valor_total)
        if diferenca > TOLERANCIA_SOMA_ITENS:
            alertas.append(
                Alerta(
                    tipo=TipoAlerta.DIVERGENCIA_SOMA,
                    mensagem=(
                        f"A soma dos itens ({formatar_brl(soma_itens)}) difere do valor total "
                        f"lido ({formatar_brl(nota.valor_total)}) em {formatar_brl(diferenca)}. "
                        "Verifique possíveis descontos, taxas ou erro de leitura."
                    ),
                    gravidade="media",
                )
            )

    duplicata = buscar_possivel_duplicata(nota, lancamentos=historico)
    if duplicata:
        alertas.append(
            Alerta(
                tipo=TipoAlerta.POSSIVEL_DUPLICIDADE,
                mensagem=(
                    f"Já existe um lançamento com mesma data, valor e estabelecimento "
                    f"(ID {duplicata.id}). Confirme antes de lançar novamente."
                ),
                gravidade="alta",
            )
        )

    if nota.valor_total is not None:
        media = media_por_categoria(nota.categoria, lancamentos=historico)
        if media and nota.valor_total > media * LIMITE_MULTIPLICADOR_MEDIA:
            label = CATEGORIA_LABELS.get(nota.categoria, nota.categoria.value)
            alertas.append(
                Alerta(
                    tipo=TipoAlerta.VALOR_FORA_DO_PADRAO,
                    mensagem=(
                        f"Valor {formatar_brl(nota.valor_total)} está acima de {LIMITE_MULTIPLICADOR_MEDIA:.0f}x "
                        f"a média histórica de {label} ({formatar_brl(media)})."
                    ),
                    gravidade="media",
                )
            )

    return alertas


def precisa_revisao_humana(
    nota: NotaFiscal,
    alertas: list[Alerta],
    limite_confianca: float = LIMITE_CONFIANCA_BAIXA,
) -> bool:
    """Retorna True quando a nota deve ser revisada manualmente antes da gravação."""
    return (
        nota.confianca_extracao < limite_confianca
        or bool(nota.campos_criticos_ausentes)
        or any(a.gravidade == "alta" for a in alertas)
    )
