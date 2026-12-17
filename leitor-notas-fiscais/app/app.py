"""Interface Streamlit do leitor de notas fiscais e recibos.

Só orquestra o que está em src/: upload -> extração -> alertas -> confirmação.
Execução: `streamlit run app/app.py` (a partir da raiz do repositório).
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.alertas import gerar_alertas  # noqa: E402
from src.extracao import ErroExtracao, extrair_nota_fiscal  # noqa: E402
from src.historico import carregar_lancamentos, confirmar_lancamento  # noqa: E402
from src.client import ErroClienteModelo  # noqa: E402

st.set_page_config(page_title="Leitor de Notas Fiscais", page_icon="🧾")
st.title("🧾 Leitor de Notas Fiscais e Recibos")
st.caption(
    "Envie a foto ou o PDF de uma nota fiscal/recibo. O modelo extrai os campos, "
    "sugere a categoria da despesa e alerta sobre inconsistências."
)

arquivo = st.file_uploader(
    "Foto ou PDF da nota fiscal/recibo", type=["png", "jpg", "jpeg", "pdf"]
)

if arquivo is not None:
    with tempfile.NamedTemporaryFile(delete=False, suffix=Path(arquivo.name).suffix) as tmp:
        tmp.write(arquivo.read())
        caminho_tmp = tmp.name

    st.image(arquivo, caption="Nota enviada", width=300) if arquivo.type != "application/pdf" else None

    if st.button("Extrair dados", type="primary"):
        with st.spinner("Lendo a nota fiscal..."):
            try:
                nota, resposta = extrair_nota_fiscal(caminho_tmp)
            except ErroClienteModelo as e:
                st.error(f"Não foi possível consultar o modelo agora: {e}")
                st.stop()
            except ErroExtracao as e:
                st.error(f"Não consegui extrair os dados desta imagem: {e}")
                st.stop()

        st.session_state["nota_atual"] = nota
        st.session_state["custo_atual"] = resposta.custo_usd
        st.session_state["latencia_atual"] = resposta.latencia_segundos

if "nota_atual" in st.session_state:
    nota = st.session_state["nota_atual"]

    st.subheader("O que o sistema entendeu")
    col1, col2 = st.columns(2)
    with col1:
        st.metric("Estabelecimento", nota.estabelecimento or "não identificado")
        st.metric("Data", str(nota.data_emissao) if nota.data_emissao else "não identificada")
    with col2:
        st.metric(
            "Valor total",
            f"R$ {nota.valor_total:.2f}" if nota.valor_total is not None else "não identificado",
        )
        st.metric("Categoria sugerida", nota.categoria.value)

    st.progress(nota.confianca_extracao, text=f"Confiança da extração: {nota.confianca_extracao:.0%}")

    if nota.campos_nao_lidos:
        st.warning("Campos não lidos com confiança: " + ", ".join(nota.campos_nao_lidos))

    if nota.itens:
        st.table(
            [
                {
                    "Item": i.descricao,
                    "Qtd": i.quantidade,
                    "Valor unit.": i.valor_unitario,
                    "Valor total": i.valor_total,
                }
                for i in nota.itens
            ]
        )

    alertas = gerar_alertas(nota)
    if alertas:
        st.subheader("⚠️ Alertas")
        for a in alertas:
            (st.error if a.gravidade == "alta" else st.warning)(a.mensagem)
    else:
        st.success("Nenhum alerta — dados parecem consistentes.")

    st.caption(
        f"Custo desta chamada: ≈ US$ {st.session_state['custo_atual']:.5f} · "
        f"Latência: {st.session_state['latencia_atual']:.1f}s"
    )

    if st.button("Confirmar lançamento no histórico"):
        lanc = confirmar_lancamento(nota, [a.tipo.value for a in alertas])
        st.success(f"Lançamento {lanc.id} registrado no histórico.")
        del st.session_state["nota_atual"]

with st.expander("Histórico de lançamentos confirmados"):
    lancamentos = carregar_lancamentos()
    if lancamentos:
        st.table(
            [
                {
                    "Data": l.data_emissao,
                    "Estabelecimento": l.estabelecimento,
                    "Categoria": l.categoria.value,
                    "Valor": l.valor_total,
                    "Alertas": ", ".join(l.alertas) if l.alertas else "-",
                }
                for l in lancamentos
            ]
        )
    else:
        st.caption("Nenhum lançamento confirmado ainda.")
