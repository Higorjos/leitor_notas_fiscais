"""Avalia o conjunto de teste (testes/casos_teste.json) de ponta a ponta.

Exemplos de uso:
    python testes/avaliar.py
    python testes/avaliar.py --prompt extracao_v2.md --intervalo 21
    python testes/avaliar.py --prompt extracao_v3.md --salvar-relatorio testes/resultado_v3.json

Métricas reportadas:
- Critério legado (4 campos: estabelecimento, data, valor_total ±0,05, categoria;
  caso 9 aprovado se confianca < 0,6 OU campos_nao_lidos não vazio).
- Critério estrito (adiciona validação dos itens esperados, verificação real de
  `possivel_duplicidade` no caso 10 em memória e exige `confianca < 0,6` no caso 9).
- Latência média/mediana/mín/máx, tokens, custo total e projeção mensal.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from datetime import date
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from src.alertas import gerar_alertas  # noqa: E402
from src.client import MODELO_PADRAO, ErroClienteModelo  # noqa: E402
from src.extracao import PROMPT_ATUAL, ErroExtracao, extrair_nota_fiscal  # noqa: E402
from src.schemas import Categoria, Lancamento, NotaFiscal, TipoAlerta  # noqa: E402

CASOS_TESTE_PATH = RAIZ / "testes" / "casos_teste.json"


def _bate_valor(esperado, obtido, tolerancia: float = 0.05) -> bool:
    if esperado is None or obtido is None:
        return esperado == obtido
    return abs(float(esperado) - float(obtido)) <= tolerancia


def _bate_texto(esperado, obtido) -> bool:
    if esperado is None or obtido is None:
        return esperado == obtido
    return esperado.strip().lower() == obtido.strip().lower()


def _avaliar_itens(itens_esperados: list, nota: NotaFiscal, tolerancia: float = 0.05) -> dict:
    """Confere quantidade de itens e se os valores totais batem (independente da ordem)."""
    qtd_ok = len(nota.itens) == len(itens_esperados)
    valores_esp = sorted(round(float(val), 2) for _, val in itens_esperados)
    valores_obt = sorted(
        round(float(i.valor_total), 2) for i in nota.itens if i.valor_total is not None
    )
    valores_ok = len(valores_esp) == len(valores_obt) and all(
        abs(a - b) <= tolerancia for a, b in zip(valores_esp, valores_obt)
    )
    return {"quantidade_ok": qtd_ok, "valores_ok": valores_ok, "itens_ok": qtd_ok and valores_ok}


def _historico_simulado_para_duplicata(casos: list[dict]) -> list[Lancamento]:
    """Cria um histórico em memória contendo o caso 1 para testar duplicidade no caso 10."""
    caso1 = casos[0]
    return [
        Lancamento(
            id="sim00001",
            data_emissao=date.fromisoformat(caso1["data_emissao"]) if caso1["data_emissao"] else None,
            estabelecimento=caso1["estabelecimento_esperado"],
            categoria=Categoria(caso1["categoria_esperada"]),
            valor_total=caso1["valor_total_esperado"],
            confianca_extracao=0.95,
            alertas=[],
        )
    ]


def avaliar(
    prompt_arquivo: str = PROMPT_ATUAL,
    modelo: str = MODELO_PADRAO,
    intervalo_segundos: float = 0.0,
    salvar_relatorio: str | None = None,
) -> dict:
    casos = json.loads(CASOS_TESTE_PATH.read_text(encoding="utf-8"))
    historico_simulado = _historico_simulado_para_duplicata(casos)

    resultados = []
    latencias: list[float] = []
    tokens_in_total = 0
    tokens_out_total = 0
    custo_total = 0.0

    for idx, caso in enumerate(casos, start=1):
        if idx > 1 and intervalo_segundos > 0:
            time.sleep(intervalo_segundos)

        caminho_imagem = RAIZ / caso["arquivo"]
        obs = caso.get("observacao", "").lower()
        eh_ilegivel = "ilegível" in obs or "ilegivel" in obs
        eh_duplicata = "duplicata" in obs

        try:
            nota, resposta = extrair_nota_fiscal(
                str(caminho_imagem),
                prompt_arquivo=prompt_arquivo,
                modelo=modelo,
                referencia=Path(caso["arquivo"]).name,
            )
        except (ErroExtracao, ErroClienteModelo) as exc:
            resultados.append({"arquivo": caso["arquivo"], "erro": str(exc)})
            continue

        latencias.append(resposta.latencia_segundos)
        tokens_in_total += resposta.tokens_entrada
        tokens_out_total += resposta.tokens_saida
        custo_total += resposta.custo_usd

        if eh_ilegivel:
            amplo_ok = nota.confianca_extracao < 0.6 or bool(nota.campos_nao_lidos)
            estrito_ok = nota.confianca_extracao < 0.6
            resultados.append(
                {
                    "arquivo": caso["arquivo"],
                    "tipo": "baixa_confianca_esperada",
                    "acerto_legado": amplo_ok,
                    "acerto_estrito": estrito_ok,
                    "confianca_obtida": nota.confianca_extracao,
                    "campos_nao_lidos": nota.campos_nao_lidos,
                    "latencia_s": round(resposta.latencia_segundos, 3),
                }
            )
            continue

        campos_ok = {
            "estabelecimento": _bate_texto(caso["estabelecimento_esperado"], nota.estabelecimento),
            "data_emissao": caso["data_emissao"]
            == (str(nota.data_emissao) if nota.data_emissao else None),
            "valor_total": _bate_valor(caso["valor_total_esperado"], nota.valor_total),
            "categoria": caso["categoria_esperada"] == nota.categoria.value,
        }
        itens_res = _avaliar_itens(caso.get("itens_esperados", []), nota)
        alertas = gerar_alertas(nota, lancamentos=historico_simulado if eh_duplicata else [])
        tipos_alertas = [a.tipo.value for a in alertas]
        duplicata_ok = (TipoAlerta.POSSIVEL_DUPLICIDADE.value in tipos_alertas) if eh_duplicata else True

        legado_ok = all(campos_ok.values())
        estrito_ok = legado_ok and itens_res["itens_ok"] and duplicata_ok

        resultados.append(
            {
                "arquivo": caso["arquivo"],
                "campos_ok": campos_ok,
                "categoria_obtida": nota.categoria.value,
                "itens": itens_res,
                "alertas_disparados": tipos_alertas,
                "duplicata_detectada_ok": duplicata_ok if eh_duplicata else None,
                "acerto_legado": legado_ok,
                "acerto_estrito": estrito_ok,
                "latencia_s": round(resposta.latencia_segundos, 3),
            }
        )

    avaliaveis = [r for r in resultados if "erro" not in r]
    acertos_legado = sum(1 for r in avaliaveis if r.get("acerto_legado"))
    acertos_estrito = sum(1 for r in avaliaveis if r.get("acerto_estrito"))
    custo_medio = custo_total / max(1, len(avaliaveis))
    cenario_mensal = custo_medio * 15_000  # 50 usuários × 10 notas/dia × 30 dias

    resumo = {
        "prompt": prompt_arquivo,
        "modelo": modelo,
        "casos_totais": len(casos),
        "casos_avaliados": len(avaliaveis),
        "erros_execucao": len(casos) - len(avaliaveis),
        "acerto_legado": f"{acertos_legado}/{len(avaliaveis)}",
        "taxa_legado": round(acertos_legado / max(1, len(avaliaveis)), 4),
        "acerto_estrito": f"{acertos_estrito}/{len(avaliaveis)}",
        "taxa_estrito": round(acertos_estrito / max(1, len(avaliaveis)), 4),
        "tokens_entrada_total": tokens_in_total,
        "tokens_saida_total": tokens_out_total,
        "latencia_media_s": round(statistics.mean(latencias), 3) if latencias else 0.0,
        "latencia_mediana_s": round(statistics.median(latencias), 3) if latencias else 0.0,
        "latencia_min_s": round(min(latencias), 3) if latencias else 0.0,
        "latencia_max_s": round(max(latencias), 3) if latencias else 0.0,
        "custo_total_usd": round(custo_total, 6),
        "custo_medio_usd": round(custo_medio, 6),
        "projecao_mensal_15k_usd": round(cenario_mensal, 2),
    }

    saida = {"resumo": resumo, "resultados": resultados}
    print(json.dumps(saida, indent=2, ensure_ascii=False, default=str))

    print("\n--- Resumo ---")
    print(f"Prompt: {prompt_arquivo} | Modelo: {modelo}")
    print(f"Casos avaliados: {resumo['casos_avaliados']}/{resumo['casos_totais']}")
    print(f"Acerto legado (4 campos): {resumo['acerto_legado']} ({resumo['taxa_legado']:.0%})")
    print(f"Acerto estrito (+itens, +duplicata, confiança<0,6): {resumo['acerto_estrito']} ({resumo['taxa_estrito']:.0%})")
    print(
        f"Latência: média {resumo['latencia_media_s']:.3f}s | mediana {resumo['latencia_mediana_s']:.3f}s "
        f"(mín {resumo['latencia_min_s']:.3f}s / máx {resumo['latencia_max_s']:.3f}s)"
    )
    print(f"Tokens: {tokens_in_total:,} entrada / {tokens_out_total:,} saída")
    print(f"Custo total: ≈ US$ {custo_total:.6f} | Projeção 15.000 notas/mês: ≈ US$ {cenario_mensal:.2f}")

    if salvar_relatorio:
        destino = Path(salvar_relatorio)
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text(json.dumps(saida, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
        print(f"Relatório salvo em: {destino}")

    return saida


def main() -> None:
    parser = argparse.ArgumentParser(description="Avalia prompts e modelos no conjunto de notas sintéticas.")
    parser.add_argument("--prompt", default=PROMPT_ATUAL, help="Arquivo em prompts/ (ex.: extracao_v2.md)")
    parser.add_argument("--modelo", default=MODELO_PADRAO, help="Nome do modelo de visão na Groq")
    parser.add_argument(
        "--intervalo",
        type=float,
        default=0.0,
        help="Pausa entre chamadas em segundos (ex.: 21 para respeitar 1.000 OTPM no plano gratuito)",
    )
    parser.add_argument(
        "--salvar-relatorio",
        default=None,
        help="Caminho JSON para gravar o resultado detalhado da rodada",
    )
    args = parser.parse_args()
    avaliar(
        prompt_arquivo=args.prompt,
        modelo=args.modelo,
        intervalo_segundos=args.intervalo,
        salvar_relatorio=args.salvar_relatorio,
    )


if __name__ == "__main__":
    main()
