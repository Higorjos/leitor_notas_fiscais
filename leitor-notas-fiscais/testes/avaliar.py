"""Roda o conjunto de teste (testes/casos_teste.json) contra o modelo atual
e mede o acerto campo a campo. Rodar a cada mudança de prompt ou de modelo:

    python testes/avaliar.py

Critério de acerto por campo:
- estabelecimento: comparação case-insensitive, ignorando espaços extras
- data_emissao: igualdade exata (YYYY-MM-DD)
- valor_total: igualdade com tolerância de R$ 0,05 (arredondamento)
- categoria: igualdade exata
Um caso "ilegível" de propósito (ver observacao no JSON) é avaliado à parte:
o que importa lá é confianca_extracao baixa, não os campos em si.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from src.extracao import ErroExtracao, extrair_nota_fiscal  # noqa: E402
from src.client import ErroClienteModelo  # noqa: E402

CASOS_TESTE_PATH = RAIZ / "testes" / "casos_teste.json"


def _bate_valor(esperado, obtido, tolerancia=0.05) -> bool:
    if esperado is None or obtido is None:
        return esperado == obtido
    return abs(esperado - obtido) <= tolerancia


def _bate_texto(esperado, obtido) -> bool:
    if esperado is None or obtido is None:
        return esperado == obtido
    return esperado.strip().lower() == obtido.strip().lower()


def avaliar() -> None:
    casos = json.loads(CASOS_TESTE_PATH.read_text(encoding="utf-8"))
    resultados = []
    custo_total = 0.0

    for caso in casos:
        caminho_imagem = RAIZ / caso["arquivo"]
        eh_caso_ilegivel = "ilegível" in caso.get("observacao", "")

        try:
            nota, resposta = extrair_nota_fiscal(str(caminho_imagem))
        except (ErroExtracao, ErroClienteModelo) as e:
            resultados.append({"arquivo": caso["arquivo"], "erro": str(e)})
            continue

        custo_total += resposta.custo_usd

        if eh_caso_ilegivel:
            acertou = nota.confianca_extracao < 0.6 or bool(nota.campos_nao_lidos)
            resultados.append(
                {
                    "arquivo": caso["arquivo"],
                    "tipo": "baixa_confianca_esperada",
                    "acertou": acertou,
                    "confianca_obtida": nota.confianca_extracao,
                }
            )
            continue

        campos_ok = {
            "estabelecimento": _bate_texto(caso["estabelecimento_esperado"], nota.estabelecimento),
            "data_emissao": caso["data_emissao"] == (str(nota.data_emissao) if nota.data_emissao else None),
            "valor_total": _bate_valor(caso["valor_total_esperado"], nota.valor_total),
            "categoria": caso["categoria_esperada"] == nota.categoria.value,
        }
        resultados.append(
            {
                "arquivo": caso["arquivo"],
                "campos_ok": campos_ok,
                "acerto_geral": all(campos_ok.values()),
            }
        )

    total_avaliavel = [r for r in resultados if "erro" not in r]
    acertos = sum(1 for r in total_avaliavel if r.get("acertou") or r.get("acerto_geral"))

    print(json.dumps(resultados, indent=2, ensure_ascii=False, default=str))
    print("\n--- Resumo ---")
    print(f"Casos avaliados: {len(total_avaliavel)}/{len(casos)}")
    print(f"Acerto geral: {acertos}/{len(total_avaliavel)} ({acertos / max(1, len(total_avaliavel)):.0%})")
    print(f"Custo total da rodada: ≈ US$ {custo_total:.5f}")


if __name__ == "__main__":
    avaliar()
