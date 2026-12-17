"""Interface Streamlit do Leitor de Notas Fiscais e Recibos.

Orquestra `src/`: entrada (upload ou exemplo) -> cache SHA-256 -> extração ->
alertas & revisão humana editável -> confirmação no histórico -> painel/exportação.
Execução: `streamlit run app/app.py` (a partir de `leitor-notas-fiscais/`).
"""

from __future__ import annotations

import csv
import statistics
import sys
import tempfile
from pathlib import Path

import streamlit as st

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from src.alertas import gerar_alertas, precisa_revisao_humana  # noqa: E402
from src.client import (  # noqa: E402
    LOG_PATH,
    MODELO_PADRAO,
    ErroClienteModelo,
    renderizar_pdf_para_imagens,
)
from src.extracao import (  # noqa: E402
    PROMPT_ATUAL,
    ErroExtracao,
    calcular_hash_bytes,
    extrair_nota_fiscal,
    listar_prompts,
)
from src.historico import (  # noqa: E402
    carregar_lancamentos,
    confirmar_lancamento,
    excluir_lancamento,
    exportar_csv_bytes,
    resumo_por_categoria,
)
from src.schemas import (  # noqa: E402
    CATEGORIA_LABELS,
    Categoria,
    formatar_brl,
    formatar_quantidade,
)

EXEMPLOS_DIR = RAIZ / "dados" / "exemplos"


def _resumo_logs_uso() -> dict:
    """Lê métricas agregadas de `logs/uso.csv` sem travar se o arquivo não existir."""
    if not LOG_PATH.exists():
        return {"chamadas_ok": 0, "erros": 0, "custo_total": 0.0, "lat_mediana": None}
    latencias: list[float] = []
    custo_total = 0.0
    erros = 0
    with open(LOG_PATH, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row.get("status") == "sucesso":
                try:
                    latencias.append(float(row.get("latencia_segundos") or 0))
                    custo_total += float(row.get("custo_usd") or 0)
                except ValueError:
                    pass
            else:
                erros += 1
    return {
        "chamadas_ok": len(latencias),
        "erros": erros,
        "custo_total": custo_total,
        "lat_mediana": statistics.median(latencias) if latencias else None,
    }


def _limpar_estado_extracao() -> None:
    for chave in ("nota_atual", "meta_atual", "origem_atual"):
        st.session_state.pop(chave, None)


def _executar_extracao(
    conteudo: bytes,
    nome_arquivo: str,
    prompt_escolhido: str,
    modelo_escolhido: str,
    usar_cache: bool,
    forcar_reprocessar: bool = False,
) -> None:
    digest = calcular_hash_bytes(conteudo)
    chave_cache = (digest, prompt_escolhido, modelo_escolhido)
    cache: dict = st.session_state.setdefault("cache_extracoes", {})

    if usar_cache and not forcar_reprocessar and chave_cache in cache:
        nota, meta = cache[chave_cache]
        st.session_state["nota_atual"] = nota
        st.session_state["meta_atual"] = {**meta, "cache_hit": True}
        st.session_state["origem_atual"] = nome_arquivo
        return

    sufixo = Path(nome_arquivo).suffix.lower() or ".png"
    caminho_tmp: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=sufixo) as tmp:
            tmp.write(conteudo)
            caminho_tmp = Path(tmp.name)

        with st.spinner("Analisando documento com LLM multimodal..."):
            nota, resposta = extrair_nota_fiscal(
                str(caminho_tmp),
                prompt_arquivo=prompt_escolhido,
                modelo=modelo_escolhido,
                referencia=nome_arquivo,
            )
    except ErroClienteModelo as exc:
        st.error(f"Não foi possível consultar o modelo: {exc}")
        return
    except ErroExtracao as exc:
        st.error(f"Não consegui estruturar os dados deste documento: {exc}")
        return
    finally:
        if caminho_tmp is not None and caminho_tmp.exists():
            try:
                caminho_tmp.unlink()
            except OSError:
                pass

    meta = {
        "custo_usd": resposta.custo_usd,
        "latencia_segundos": resposta.latencia_segundos,
        "tokens_entrada": resposta.tokens_entrada,
        "tokens_saida": resposta.tokens_saida,
        "modelo": resposta.modelo,
        "prompt": prompt_escolhido,
        "cache_hit": False,
    }
    cache[chave_cache] = (nota, meta)
    st.session_state["nota_atual"] = nota
    st.session_state["meta_atual"] = meta
    st.session_state["origem_atual"] = nome_arquivo


st.set_page_config(
    page_title="Leitor de Notas Fiscais",
    page_icon="🧾",
    layout="wide",
)

# ---- Barra lateral: configuração, transparência e telemetria ----
with st.sidebar:
    st.header("Configurações")
    prompts_disponiveis = listar_prompts() or [PROMPT_ATUAL]
    idx_padrao = (
        prompts_disponiveis.index(PROMPT_ATUAL)
        if PROMPT_ATUAL in prompts_disponiveis
        else 0
    )
    prompt_escolhido = st.selectbox(
        "Versão do prompt",
        options=prompts_disponiveis,
        index=idx_padrao,
        help="Permite comparar `v1`, `v2` (ativa/medida) e `v3` (blindada, aguardando benchmark).",
    )
    modelo_escolhido = st.text_input(
        "Modelo de visão (Groq)",
        value=MODELO_PADRAO,
        help="Configurado por padrão via GROQ_VISION_MODEL no arquivo .env.",
    ).strip() or MODELO_PADRAO
    limite_confianca = st.slider(
        "Limiar de revisão humana",
        min_value=0.40,
        max_value=0.95,
        value=0.60,
        step=0.05,
        help="Notas com confiança abaixo deste valor exigem revisão manual.",
    )
    usar_cache = st.toggle(
        "Usar cache por hash (SHA-256)",
        value=True,
        help="Evita chamadas repetidas ao LLM para o mesmo arquivo, prompt e modelo.",
    )
    if st.button("Limpar cache da sessão"):
        st.session_state["cache_extracoes"] = {}
        st.success("Cache limpo.")

    st.divider()
    st.subheader("Telemetria acumulada")
    resumo = _resumo_logs_uso()
    st.metric("Chamadas com sucesso", resumo["chamadas_ok"])
    if resumo["lat_mediana"] is not None:
        st.metric("Latência mediana (incl. lote)", f"{resumo['lat_mediana']:.1f} s")
    st.metric("Custo estimado acumulado", f"US$ {resumo['custo_total']:.5f}")
    if resumo["erros"]:
        st.caption(f"Tentativas com erro registradas: {resumo['erros']} (detalhes em logs/uso.csv).")

# ---- Cabeçalho principal ----
st.title("🧾 Leitor de Notas Fiscais e Recibos")
st.caption(
    "Envie uma foto ou PDF de nota fiscal/recibo (ou escolha um exemplo sintético). "
    "O modelo extrai os dados estruturados, sugere a categoria e sinaliza inconsistências "
    "para revisão humana."
)

# ---- Seleção de entrada ----
fonte = st.radio(
    "Fonte do documento",
    options=["Enviar arquivo (PNG, JPG, WEBP, PDF)", "Usar nota sintética de exemplo"],
    horizontal=True,
)

conteudo_arquivo: bytes | None = None
nome_arquivo = ""
eh_pdf = False

if fonte.startswith("Enviar"):
    upload = st.file_uploader(
        "Selecione a nota fiscal ou recibo",
        type=["png", "jpg", "jpeg", "webp", "pdf"],
    )
    if upload is not None:
        conteudo_arquivo = upload.getvalue()
        nome_arquivo = upload.name
        eh_pdf = upload.name.lower().endswith(".pdf") or upload.type == "application/pdf"
else:
    exemplos = sorted(EXEMPLOS_DIR.glob("*.png")) if EXEMPLOS_DIR.exists() else []
    if exemplos:
        selecionado = st.selectbox(
            "Escolha uma nota sintética de `dados/exemplos/`",
            options=exemplos,
            format_func=lambda p: p.name,
        )
        conteudo_arquivo = selecionado.read_bytes()
        nome_arquivo = selecionado.name
        eh_pdf = False
    else:
        st.info("Nenhuma imagem encontrada em `dados/exemplos/`.")

# Limpa estado anterior quando o arquivo muda
if nome_arquivo and st.session_state.get("origem_selecionada") != nome_arquivo:
    st.session_state["origem_selecionada"] = nome_arquivo
    _limpar_estado_extracao()

# ---- Área principal em duas colunas ----
col_esq, col_dir = st.columns([1, 1.35], gap="large")

with col_esq:
    st.subheader("Documento")
    if conteudo_arquivo is not None:
        if eh_pdf:
            tmp_pdf: Path | None = None
            try:
                with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
                    tmp.write(conteudo_arquivo)
                    tmp_pdf = Path(tmp.name)
                paginas, total_paginas = renderizar_pdf_para_imagens(tmp_pdf, max_paginas=1, escala=1.6)
                st.image(paginas[0], caption=f"{nome_arquivo} (página 1 de {total_paginas})")
                if total_paginas > 1:
                    st.caption(
                        f"O PDF possui {total_paginas} páginas; a extração analisa até as 2 primeiras."
                    )
            except ErroClienteModelo as exc:
                st.warning(str(exc))
            finally:
                if tmp_pdf is not None and tmp_pdf.exists():
                    try:
                        tmp_pdf.unlink()
                    except OSError:
                        pass
        else:
            st.image(conteudo_arquivo, caption=nome_arquivo, width=380)

        b1, b2 = st.columns(2)
        with b1:
            if st.button("Extrair dados", type="primary"):
                _executar_extracao(
                    conteudo_arquivo,
                    nome_arquivo,
                    prompt_escolhido,
                    modelo_escolhido,
                    usar_cache=usar_cache,
                    forcar_reprocessar=False,
                )
        with b2:
            if st.button("Reprocessar sem cache"):
                _executar_extracao(
                    conteudo_arquivo,
                    nome_arquivo,
                    prompt_escolhido,
                    modelo_escolhido,
                    usar_cache=usar_cache,
                    forcar_reprocessar=True,
                )
    else:
        st.info("Envie um arquivo ou selecione um exemplo sintético para iniciar.")

with col_dir:
    st.subheader("O que o sistema entendeu")
    if "ultimo_lancamento_msg" in st.session_state:
        st.success(st.session_state.pop("ultimo_lancamento_msg"))
    if "nota_atual" not in st.session_state:
        st.caption("Clique em **Extrair dados** para visualizar os campos e alertas.")
    else:
        nota = st.session_state["nota_atual"]
        meta = st.session_state["meta_atual"]
        lancamentos_existentes = carregar_lancamentos()
        alertas = gerar_alertas(
            nota,
            lancamentos=lancamentos_existentes,
            limite_confianca=limite_confianca,
        )
        revisao_obrigatoria = precisa_revisao_humana(
            nota, alertas, limite_confianca=limite_confianca
        )

        if revisao_obrigatoria:
            st.error(
                "🔎 **Revisão humana recomendada** — confira e, se preciso, corrija os "
                "campos abaixo antes de confirmar o lançamento."
            )

        m1, m2 = st.columns(2)
        with m1:
            st.metric("Estabelecimento", nota.estabelecimento or "não identificado")
            data_txt = nota.data_emissao.strftime("%d/%m/%Y") if nota.data_emissao else "não identificada"
            st.metric("Data", data_txt)
        with m2:
            st.metric("Valor total", formatar_brl(nota.valor_total))
            st.metric("Categoria sugerida", CATEGORIA_LABELS.get(nota.categoria, nota.categoria.value))

        if nota.cnpj_formatado:
            st.caption(f"CNPJ lido: `{nota.cnpj_formatado}`")

        st.progress(
            nota.confianca_extracao,
            text=f"Confiança da extração: {nota.confianca_extracao:.0%} (limiar de revisão: {limite_confianca:.0%})",
        )

        if nota.itens:
            linhas_itens = [
                {
                    "Item": i.descricao,
                    "Qtd": formatar_quantidade(i.quantidade),
                    "Valor unit.": formatar_brl(i.valor_unitario) if i.valor_unitario is not None else "-",
                    "Valor total": formatar_brl(i.valor_total) if i.valor_total is not None else "-",
                }
                for i in nota.itens
            ]
            st.dataframe(linhas_itens, hide_index=True)

        if alertas:
            st.markdown("**Alertas de consistência**")
            for a in alertas:
                if a.gravidade == "alta":
                    st.error(a.mensagem)
                elif a.gravidade == "media":
                    st.warning(a.mensagem)
                else:
                    st.info(a.mensagem)
        else:
            st.success("Nenhum alerta — dados parecem consistentes.")

        if nota.observacao_modelo:
            st.info(f"Observação do modelo: {nota.observacao_modelo}")

        origem_tag = " · ⚡ cache local (sem chamada à API)" if meta.get("cache_hit") else ""
        st.caption(
            f"Prompt: `{meta['prompt']}` · Modelo: `{meta['modelo']}` · "
            f"Tokens: {meta['tokens_entrada']:,}/{meta['tokens_saida']:,} · "
            f"Custo: ≈ US$ {meta['custo_usd']:.5f} · "
            f"Latência: {meta['latencia_segundos']:.2f}s{origem_tag}"
        )

        with st.expander("✏️ Revisar / corrigir antes de confirmar", expanded=revisao_obrigatoria):
            with st.form("form_confirmacao"):
                est_edit = st.text_input("Estabelecimento", value=nota.estabelecimento or "")
                c1, c2 = st.columns(2)
                with c1:
                    data_edit = st.date_input(
                        "Data de emissão",
                        value=nota.data_emissao,
                        format="DD/MM/YYYY",
                    )
                with c2:
                    valor_edit = st.number_input(
                        "Valor total (R$)",
                        min_value=0.0,
                        value=float(nota.valor_total) if nota.valor_total is not None else 0.0,
                        step=0.01,
                        format="%.2f",
                    )
                opcoes_cat = list(Categoria)
                cat_edit = st.selectbox(
                    "Categoria",
                    options=opcoes_cat,
                    index=opcoes_cat.index(nota.categoria),
                    format_func=lambda c: CATEGORIA_LABELS[c],
                )
                confirmar = st.form_submit_button("Confirmar lançamento no histórico", type="primary")
                if confirmar:
                    nota_confirmada = nota.model_copy(
                        update={
                            "estabelecimento": est_edit.strip() or None,
                            "data_emissao": data_edit,
                            "valor_total": round(float(valor_edit), 2),
                            "categoria": cat_edit,
                        }
                    )
                    lanc = confirmar_lancamento(
                        nota_confirmada,
                        [a.tipo.value for a in alertas],
                    )
                    st.session_state["ultimo_lancamento_msg"] = (
                        f"Lançamento `{lanc.id}` registrado no histórico."
                    )
                    _limpar_estado_extracao()
                    st.rerun()

# ---- Histórico financeiro e exportação ----
st.divider()
with st.expander("Histórico de lançamentos confirmados", expanded=False):
    lancamentos = carregar_lancamentos()
    if not lancamentos:
        st.caption("Nenhum lançamento confirmado ainda.")
    else:
        valores_validos = [l.valor_total for l in lancamentos if l.valor_total is not None]
        total_geral = sum(valores_validos)
        ticket_medio = total_geral / len(valores_validos) if valores_validos else 0.0

        h1, h2, h3 = st.columns(3)
        h1.metric("Lançamentos", len(lancamentos))
        h2.metric("Total confirmado", formatar_brl(total_geral))
        h3.metric("Ticket médio", formatar_brl(ticket_medio))

        por_cat = resumo_por_categoria(lancamentos)
        if por_cat:
            st.bar_chart(
                {CATEGORIA_LABELS.get(k, k.value): v for k, v in por_cat.items()}
            )

        st.dataframe(
            [
                {
                    "ID": l.id,
                    "Data": l.data_emissao.strftime("%d/%m/%Y") if l.data_emissao else "-",
                    "Estabelecimento": l.estabelecimento or "-",
                    "Categoria": CATEGORIA_LABELS.get(l.categoria, l.categoria.value),
                    "Valor": formatar_brl(l.valor_total) if l.valor_total is not None else "-",
                    "Confiança": f"{l.confianca_extracao:.0%}",
                    "Alertas": ", ".join(l.alertas) if l.alertas else "-",
                }
                for l in lancamentos
            ],
            hide_index=True,
        )

        col_dl, col_rm = st.columns([1, 1.5])
        with col_dl:
            st.download_button(
                "⬇️ Baixar histórico em CSV",
                data=exportar_csv_bytes(lancamentos),
                file_name="lancamentos_notas_fiscais.csv",
                mime="text/csv",
            )
        with col_rm:
            ids = [l.id for l in lancamentos]
            id_excluir = st.selectbox("Remover lançamento (por ID)", options=[""] + ids)
            if id_excluir and st.button("Excluir ID selecionado"):
                if excluir_lancamento(id_excluir):
                    st.success(f"Lançamento `{id_excluir}` removido.")
                    st.rerun()
