"""Gera notas fiscais/recibos sintéticos (imagens PNG simples) para teste.

Dados fictícios, sem nenhuma informação pessoal real, para cumprir a regra
de privacidade do enunciado (Seção 9). Rodar uma vez:
    python testes/gerar_dados_sinteticos.py
"""

from __future__ import annotations

import json
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

random.seed(42)

RAIZ = Path(__file__).resolve().parent.parent
DIR_IMAGENS = RAIZ / "dados" / "exemplos"
CASOS_TESTE_PATH = RAIZ / "testes" / "casos_teste.json"

ESTABELECIMENTOS = [
    "Mercado Bom Preco", "Farmacia Saude Mais", "Restaurante Sabor Caseiro",
    "Posto Combustivel Norte", "Papelaria Criativa", "Livraria Pagina Certa",
    "Oficina Mecanica Silva", "Pet Shop Amigo Fiel", "Academia Corpo Ativo",
    "Loja Material Construcao",
]
CATEGORIAS = [
    "alimentacao", "saude", "alimentacao", "transporte", "material_escritorio",
    "educacao", "servicos", "lazer", "lazer", "moradia",
]


def _fonte(tamanho: int) -> ImageFont.ImageFont:
    try:
        return ImageFont.truetype("DejaVuSansMono.ttf", tamanho)
    except OSError:
        return ImageFont.load_default()


def gerar_recibo(indice: int, estabelecimento: str, cnpj: str, data: str,
                  itens: list[tuple[str, float]], ilegivel: bool = False) -> Path:
    largura, altura = 500, 650
    img = Image.new("RGB", (largura, altura), "white")
    draw = ImageDraw.Draw(img)
    fonte_titulo = _fonte(20)
    fonte_corpo = _fonte(16)

    y = 20
    draw.text((20, y), estabelecimento, font=fonte_titulo, fill="black")
    y += 35
    draw.text((20, y), f"CNPJ: {cnpj}", font=fonte_corpo, fill="black")
    y += 25
    draw.text((20, y), f"Data: {data}", font=fonte_corpo, fill="black")
    y += 35
    draw.line([(20, y), (largura - 20, y)], fill="black")
    y += 15

    total = 0.0
    for descricao, valor in itens:
        total += valor
        draw.text((20, y), f"{descricao[:28]:<28} R$ {valor:6.2f}", font=fonte_corpo, fill="black")
        y += 22

    y += 15
    draw.line([(20, y), (largura - 20, y)], fill="black")
    y += 15
    draw.text((20, y), f"TOTAL: R$ {total:.2f}", font=fonte_titulo, fill="black")

    if ilegivel:
        # Simula recibo borrado apenas sobre CNPJ e Data (y=60..120); estabelecimento e total seguem legíveis
        borrao = Image.new("RGB", (largura - 40, 60), "white")
        ruido = ImageDraw.Draw(borrao)
        for _ in range(400):
            x = random.randint(0, largura - 40)
            yy = random.randint(0, 59)
            ruido.point((x, yy), fill="gray")
        img.paste(borrao, (20, 60))

    DIR_IMAGENS.mkdir(parents=True, exist_ok=True)
    caminho = DIR_IMAGENS / f"nota_{indice:02d}.png"
    img.save(caminho)
    return caminho, total


def main() -> None:
    casos = []
    for i in range(1, 11):
        estabelecimento = ESTABELECIMENTOS[i - 1]
        categoria = CATEGORIAS[i - 1]
        cnpj = f"{random.randint(10,99)}.{random.randint(100,999)}.{random.randint(100,999)}/0001-{random.randint(10,99)}"
        mes = random.randint(1, 12)
        dia = random.randint(1, 28)
        data = f"2026-{mes:02d}-{dia:02d}"

        n_itens = random.randint(2, 4)
        itens = [
            (f"Item {j+1} de {estabelecimento.split()[0]}", round(random.uniform(5, 80), 2))
            for j in range(n_itens)
        ]

        # O caso 9 é deliberadamente "ilegível" para testar o alerta de baixa confiança
        ilegivel = (i == 9)
        # O caso 10 repete o caso 1 (mesma data/estabelecimento/valor) para testar duplicidade
        if i == 10:
            estabelecimento = ESTABELECIMENTOS[0]
            categoria = CATEGORIAS[0]
            data = casos[0]["data_emissao"]
            itens = casos[0]["itens_esperados"]

        caminho, total = gerar_recibo(i, estabelecimento, cnpj, data, itens, ilegivel=ilegivel)

        casos.append(
            {
                "arquivo": str(caminho.relative_to(RAIZ)),
                "estabelecimento_esperado": estabelecimento if not ilegivel else None,
                "data_emissao": data if not ilegivel else None,
                "valor_total_esperado": round(total, 2) if not ilegivel else None,
                "categoria_esperada": categoria,
                "itens_esperados": itens,
                "observacao": (
                    "imagem deliberadamente ilegível — espera-se confianca_extracao baixa"
                    if ilegivel
                    else (
                        "duplicata proposital do caso 1 — espera-se alerta de possível duplicidade"
                        if i == 10
                        else ""
                    )
                ),
            }
        )

    CASOS_TESTE_PATH.write_text(json.dumps(casos, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Geradas {len(casos)} notas sintéticas em {DIR_IMAGENS}")
    print(f"Casos de teste salvos em {CASOS_TESTE_PATH}")


if __name__ == "__main__":
    main()
