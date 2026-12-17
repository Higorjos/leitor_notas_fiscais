"""Testes unitários offline (sem internet nem chave de API).

Execução:
    python -m unittest discover -s testes -v
"""

from __future__ import annotations

import csv
import io
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

from PIL import Image

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from src.alertas import gerar_alertas, precisa_revisao_humana
from src.client import (
    _eh_erro_retentavel,
    _garantir_migracao_log,
    preparar_imagem_base64,
    redigir_segredos,
    renderizar_pdf_para_imagens,
)
from src import client as client_mod
from src.extracao import _extrair_json, listar_prompts
from src.historico import (
    buscar_possivel_duplicata,
    carregar_lancamentos,
    confirmar_lancamento,
    excluir_lancamento,
    exportar_csv_bytes,
    media_por_categoria,
    resumo_por_categoria,
)
from src.schemas import Categoria, Item, NotaFiscal, TipoAlerta, formatar_brl, formatar_quantidade


class TestSchemas(unittest.TestCase):
    def test_formatos_brasileiros(self) -> None:
        nota = NotaFiscal(
            estabelecimento="Mercado Teste",
            cnpj="91.214.125/0001-45",
            data_emissao="08/04/2026",
            valor_total="R$ 1.234,56",
            categoria="alimentacao",
            itens=[
                Item(descricao="Arroz", quantidade="2", valor_unitario="10,50", valor_total="21,00"),
            ],
            confianca_extracao=0.92,
        )
        self.assertEqual(nota.cnpj, "91214125000145")
        self.assertEqual(nota.cnpj_formatado, "91.214.125/0001-45")
        self.assertEqual(nota.data_emissao, date(2026, 4, 8))
        self.assertAlmostEqual(nota.valor_total, 1234.56)
        self.assertEqual(nota.soma_itens, 21.00)
        self.assertFalse(nota.confianca_baixa)

    def test_categoria_invalida_vira_outros(self) -> None:
        nota = NotaFiscal(confianca_extracao=0.8, categoria="inexistente")
        self.assertEqual(nota.categoria, Categoria.OUTROS)

    def test_cnpj_ausente_nao_dispara_confianca_baixa(self) -> None:
        nota = NotaFiscal(
            estabelecimento="Padaria",
            data_emissao=date(2026, 5, 1),
            valor_total=25.0,
            confianca_extracao=0.9,
            campos_nao_lidos=["cnpj"],
        )
        self.assertFalse(nota.confianca_baixa)

    def test_formatadores_brl_e_qtd(self) -> None:
        self.assertEqual(formatar_brl(115.99), "R$ 115,99")
        self.assertEqual(formatar_brl(1234.5), "R$ 1.234,50")
        self.assertEqual(formatar_brl(None), "não identificado")
        self.assertEqual(formatar_quantidade(1.0), "1")
        self.assertEqual(formatar_quantidade(1.5), "1,5")


class TestExtracao(unittest.TestCase):
    def test_extrair_json_com_think_e_markdown(self) -> None:
        texto = '<think>raciocinio</think>\nAqui está:\n```json\n{"estabelecimento": "Loja X", "confianca_extracao": 0.9}\n```'
        dados = _extrair_json(texto)
        self.assertEqual(dados["estabelecimento"], "Loja X")

    def test_extrair_json_com_texto_ao_redor(self) -> None:
        texto = 'Resultado: {"estabelecimento": "Padaria", "confianca_extracao": 0.8} pronto.'
        dados = _extrair_json(texto)
        self.assertEqual(dados["estabelecimento"], "Padaria")

    def test_listar_prompts_inclui_v1_v2_v3(self) -> None:
        prompts = listar_prompts()
        self.assertIn("extracao_v1.md", prompts)
        self.assertIn("extracao_v2.md", prompts)
        self.assertIn("extracao_v3.md", prompts)


class TestHistoricoEAlertas(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.csv_path = Path(self.tmpdir.name) / "lancamentos.csv"

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_valor_zero_preservado_e_exclusao(self) -> None:
        nota = NotaFiscal(
            estabelecimento="Brinde Teste",
            data_emissao=date(2026, 6, 1),
            valor_total=0.0,
            categoria=Categoria.OUTROS,
            confianca_extracao=0.95,
        )
        lanc = confirmar_lancamento(nota, [], caminho=self.csv_path)
        lidos = carregar_lancamentos(self.csv_path)
        self.assertEqual(len(lidos), 1)
        self.assertEqual(lidos[0].valor_total, 0.0)
        self.assertTrue(exportar_csv_bytes(lidos).startswith(b"\xef\xbb\xbf"))
        self.assertTrue(excluir_lancamento(lanc.id, caminho=self.csv_path))
        self.assertEqual(carregar_lancamentos(self.csv_path), [])

    def test_duplicata_nao_dispara_com_none(self) -> None:
        nota_sem_data = NotaFiscal(
            estabelecimento="Loja A",
            data_emissao=None,
            valor_total=50.0,
            confianca_extracao=0.5,
        )
        confirmar_lancamento(nota_sem_data, [], caminho=self.csv_path)
        lidos = carregar_lancamentos(self.csv_path)
        self.assertIsNone(buscar_possivel_duplicata(nota_sem_data, lancamentos=lidos))

    def test_alertas_divergencia_soma_duplicidade_e_outlier(self) -> None:
        for idx, val in enumerate((100.0, 100.0, 100.0), start=1):
            confirmar_lancamento(
                NotaFiscal(
                    estabelecimento=f"Mercado {idx}",
                    data_emissao=date(2026, 4, idx),
                    valor_total=val,
                    categoria=Categoria.ALIMENTACAO,
                    confianca_extracao=0.95,
                ),
                [],
                caminho=self.csv_path,
            )
        historico = carregar_lancamentos(self.csv_path)
        nota_suspeita = NotaFiscal(
            estabelecimento="Mercado 1",
            data_emissao=date(2026, 4, 1),
            valor_total=100.0,
            categoria=Categoria.ALIMENTACAO,
            itens=[Item(descricao="Item", valor_total=80.0)],
            confianca_extracao=0.95,
        )
        alertas = gerar_alertas(nota_suspeita, lancamentos=historico)
        tipos = {a.tipo for a in alertas}
        self.assertIn(TipoAlerta.POSSIVEL_DUPLICIDADE, tipos)
        self.assertIn(TipoAlerta.DIVERGENCIA_SOMA, tipos)
        self.assertTrue(precisa_revisao_humana(nota_suspeita, alertas))

        nota_cara = NotaFiscal(
            estabelecimento="Mercado Caro",
            data_emissao=date(2026, 4, 20),
            valor_total=250.0,
            categoria=Categoria.ALIMENTACAO,
            confianca_extracao=0.95,
        )
        alertas_cara = gerar_alertas(nota_cara, lancamentos=historico)
        self.assertIn(TipoAlerta.VALOR_FORA_DO_PADRAO, {a.tipo for a in alertas_cara})
        self.assertEqual(resumo_por_categoria(historico)[Categoria.ALIMENTACAO], 300.0)


class TestClientHelpers(unittest.TestCase):
    def test_redigir_segredos(self) -> None:
        bruto = "Falha com chave gsk_abc123XYZ_999 no header"
        limpo = redigir_segredos(bruto)
        self.assertNotIn("gsk_abc123XYZ_999", limpo)
        self.assertIn("gsk_***REDIGIDO***", limpo)

    def test_classificacao_erros(self) -> None:
        class FakeErr(Exception):
            def __init__(self, msg: str, status_code: int | None = None):
                super().__init__(msg)
                self.status_code = status_code

        self.assertFalse(_eh_erro_retentavel(FakeErr("invalid api key", 401))[0])
        self.assertFalse(
            _eh_erro_retentavel(FakeErr("Request too large: Limit 1000, Requested 1164", 429))[0]
        )
        self.assertTrue(_eh_erro_retentavel(FakeErr("Service unavailable", 503))[0])
        self.assertTrue(_eh_erro_retentavel(FakeErr("rate limit exceeded", 429))[0])

    def test_mime_e_redimensionamento_imagem(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p_small = Path(tmp) / "pequena.png"
            Image.new("RGB", (500, 650), "white").save(p_small)
            _, mime = preparar_imagem_base64(p_small)
            self.assertEqual(mime, "image/png")

            p_big = Path(tmp) / "grande.png"
            Image.new("RGB", (2600, 1800), "white").save(p_big)
            _, mime_big = preparar_imagem_base64(p_big, max_lado=1280)
            self.assertEqual(mime_big, "image/jpeg")

            p_pdf = Path(tmp) / "recibo.pdf"
            Image.new("RGB", (400, 600), "white").save(p_pdf, format="PDF")
            imgs, total = renderizar_pdf_para_imagens(p_pdf)
            self.assertEqual(total, 1)
            self.assertEqual(len(imgs), 1)
            _, mime_pdf = preparar_imagem_base64(p_pdf)
            self.assertEqual(mime_pdf, "image/jpeg")

    def test_migracao_header_log_preserva_linhas(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_log = Path(tmp) / "uso.csv"
            fake_log.write_text(
                "timestamp,modelo,tokens_entrada,tokens_saida,latencia_segundos,custo_usd,tentativa,status\n"
                "2026-12-16 21:37:23,qwen/qwen3.8-27b,2326,267,1.687,0.000625,1,sucesso\n",
                encoding="utf-8",
            )
            with patch.object(client_mod, "LOG_PATH", fake_log):
                _garantir_migracao_log()
                with open(fake_log, newline="", encoding="utf-8") as f:
                    rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["tokens_entrada"], "2326")
            self.assertIn("prompt_versao", rows[0])
            self.assertIn("referencia", rows[0])


    def test_chamar_modelo_retry_e_redacao_log(self) -> None:
        import os
        import types

        class Fake429(Exception):
            def __init__(self, msg: str):
                super().__init__(msg)
                self.status_code = 429
                self.response = types.SimpleNamespace(headers={"retry-after": "1"})

        calls = {"n": 0}
        captured_init = {}

        class FakeCompletions:
            def create(self, **kwargs):
                calls["n"] += 1
                if calls["n"] == 1:
                    raise Fake429("rate limit exceeded gsk_segredo123456")
                return types.SimpleNamespace(
                    usage=types.SimpleNamespace(prompt_tokens=2500, completion_tokens=300),
                    choices=[
                        types.SimpleNamespace(
                            message=types.SimpleNamespace(
                                content='{"estabelecimento":"Ok","confianca_extracao":0.9}'
                            )
                        )
                    ],
                )

        class FakeGroq:
            def __init__(self, **kwargs):
                captured_init.update(kwargs)
                self.chat = types.SimpleNamespace(completions=FakeCompletions())

        fake_groq_mod = types.SimpleNamespace(Groq=FakeGroq)

        with tempfile.TemporaryDirectory() as tmp:
            img_p = Path(tmp) / "nota.png"
            Image.new("RGB", (100, 120), "white").save(img_p)
            log_p = Path(tmp) / "uso.csv"
            with (
                patch.dict(os.environ, {"GROQ_API_KEY": "gsk_chave_teste_fake_123"}),
                patch.dict(sys.modules, {"groq": fake_groq_mod}),
                patch.object(client_mod, "LOG_PATH", log_p),
                patch.object(client_mod.time, "sleep") as mock_sleep,
            ):
                resp = client_mod.chamar_modelo_multimodal(
                    "prompt", str(img_p), prompt_versao="v2", referencia="nota.png"
                )
            self.assertEqual(calls["n"], 2)
            self.assertEqual(captured_init["max_retries"], 0)
            self.assertEqual(captured_init["timeout"], client_mod.TIMEOUT_SEGUNDOS)
            mock_sleep.assert_called_once_with(1.0)
            self.assertEqual(resp.tokens_entrada, 2500)
            self.assertEqual(resp.tokens_saida, 300)
            log_txt = log_p.read_text(encoding="utf-8")
            self.assertNotIn("gsk_segredo123456", log_txt)
            self.assertIn("gsk_***REDIGIDO***", log_txt)

if __name__ == "__main__":
    unittest.main()
