# Leitor de Notas Fiscais e Recibos

Aplicação multimodal que lê a foto ou o PDF de uma nota fiscal/recibo, extrai
campos estruturados (`estabelecimento`, `cnpj`, `data_emissao`, `valor_total`,
`itens`, `confianca_extracao`) com validação **Pydantic**, sugere a categoria
de despesa e sinaliza inconsistências para revisão humana (baixa confiança,
divergência na soma dos itens, possível duplicidade e valor fora do padrão).

Trabalho Orientado — Pós-Graduação em IA Generativa e Aplicações com LLMs,
**PUC Minas**, Prof. Maurício Rodrigues da Silva.

## Como rodar do zero

> **Python recomendado:** `3.11` a `3.13` (facilita a instalação via *wheels*
> prontos, especialmente no Windows e no Streamlit Community Cloud).

1. Clone o repositório e entre na pasta da aplicação:
   ```bash
   git clone <url-do-repositorio>
   cd leitor_notas_fiscais/leitor-notas-fiscais
   ```
2. Crie e ative um ambiente virtual:
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate  # Windows: .venv\Scripts\activate
   ```
3. Instale as dependências:
   ```bash
   pip install -r requirements.txt
   ```
4. Copie `.env.example` para `.env` e preencha `GROQ_API_KEY`
   (crie sua chave em https://console.groq.com/keys):
   ```bash
   cp .env.example .env
   ```
5. (Opcional) Gere novamente as 10 notas sintéticas de exemplo:
   ```bash
   python testes/gerar_dados_sinteticos.py
   ```
6. Rode os testes unitários offline (não consome API):
   ```bash
   python -m unittest discover -s testes -v
   ```
7. Rode a interface Streamlit:
   ```bash
   streamlit run app/app.py
   ```
8. Rode a avaliação automatizada nos 10 casos sintéticos:
   ```bash
   python testes/avaliar.py --prompt extracao_v2.md --intervalo 21
   ```
   *(O `--intervalo 21` espaça as chamadas para evitar o limite de 1.000 tokens
   de saída por minuto — OTPM — no tier `on_demand`/gratuito da Groq.)*

### Execução opcional via Docker

```bash
docker build -t leitor-notas-fiscais .
docker run --rm -p 8501:8501 --env-file .env leitor-notas-fiscais
```

## Estrutura do repositório

| Pasta/arquivo | Conteúdo |
| --- | --- |
| `src/schemas.py` | Schemas Pydantic v2 tolerantes a formatos BR (data/moeda), labels acentuados e soma de itens |
| `src/client.py` | Cliente Groq com `max_retries=0`, backoff exponencial real, suporte a PDF (`pypdfium2`), otimização Pillow e redação de segredos |
| `src/extracao.py` | Seleção de prompts versionados, limpeza de `<think>...</think>` e hash SHA-256 |
| `src/historico.py` | Persistência CSV UTF-8-SIG (fix de `0.0` e `None == None`), resumo por categoria e exportação |
| `src/alertas.py` | Regras de baixa confiança, campo opcional ausente, divergência na soma, duplicidade e outlier |
| `app/app.py` | Interface Streamlit *wide* em duas colunas, seletor de exemplos/prompts, cache SHA-256, revisão humana editável e gráfico do histórico |
| `prompts/` | `extracao_v1.md` (baseline), `extracao_v2.md` (ativa e medida) e `extracao_v3.md` (blindagem/calibração, aguardando benchmark) |
| `dados/exemplos/` | 10 recibos PNG sintéticos (sem dados pessoais reais) |
| `testes/` | `casos_teste.json`, `avaliar.py` (CLI), `test_unitario.py`, `gerar_dados_sinteticos.py` e `resumo_benchmark_v1_v2.json` |
| `historico/` | `lancamentos.csv` gerado em uso local |
| `logs/` | `uso.csv` com tokens, latência, custo e status das chamadas |
| `Dockerfile` / `.dockerignore` | Execução reprodutível em contêiner |
| `.streamlit/config.toml` | Tema escuro e limite de upload de 20 MB |
| `REGISTRO_IA.md` | Uso transparente de assistentes de IA e decisões aceitas/rejeitadas |

## Modelo escolhido

Groq com modelo multimodal configurável via `GROQ_VISION_MODEL` no `.env`.
O padrão do código foi alinhado ao modelo efetivamente medido:
**`qwen/qwen3.8-27b`**. O limite padrão `GROQ_MAX_TOKENS=600` mantém folga
confortável acima da maior saída observada (`389` tokens) e abaixo do limite
OTPM de `1.000` tokens/minuto do tier `on_demand`.

> **Importante:** confirme a disponibilidade atual do modelo e os preços por
> token em https://console.groq.com/docs/vision e
> https://console.groq.com/docs/pricing antes de executar ou orçar produção.

## Resultados da avaliação (16/12/2026)

Os 10 casos de `testes/casos_teste.json` foram avaliados com `qwen/qwen3.8-27b`.
Os dados agregados anonimizados estão em `testes/resumo_benchmark_v1_v2.json`.

| Prompt | Casos avaliados | Acerto legado (4 campos) | Latência média (lote) | Tokens entrada / saída | Custo total |
| --- | ---: | ---: | ---: | ---: | ---: |
| `extracao_v1.md` | 10/10 | 7/10 (70%) | 23,352 s | 23.260 / 3.097 | US$ 0,006511 |
| `extracao_v2.md` | 10/10 | 10/10 (100%) | 21,280 s | 25.340 / 3.086 | US$ 0,006920 |

- Na `v1`, os casos 6 (livraria), 7 (oficina) e 8 (pet shop) erraram a categoria.
- A `v2` explicitou critérios de classificação e acertou 10/10 pelo critério
  legado (+8,9% tokens de entrada, +6,3% no custo total da rodada).
- **Cuidado com *overfitting*:** a `v2` foi ajustada após analisar erros do
  próprio conjunto de 10 notas. Um conjunto de validação inédito é o próximo
  passo recomendado antes de produção.
- **Sobre `nota_09.png` (caso ilegível):** o borrão gerado por
  `gerar_dados_sinteticos.py` cobre apenas as linhas de `CNPJ` e `Data`
  (`y=60..120`), mantendo estabelecimento e valor total legíveis. Por isso o
  modelo retornou confiança `0,85` e listou os campos não lidos — o caso passou
  no critério amplo (`campos_nao_lidos`), não por confiança `< 0,60`. A
  `extracao_v3.md` e o modo estrito do `avaliar.py` foram adicionados para
  testar essa calibração na próxima rodada.

### Diagnóstico de latência (telemetria real de `logs/uso.csv`)

A análise das 54 linhas reais de `logs/uso.csv` (36 sucessos e 18 erros HTTP 429)
revelou dois comportamentos distintos:

- **Chamada isolada (sem throttling):** 9 chamadas `< 5 s`, com média de
  **1,853 s** (mediana **1,547 s**; mín **1,226 s**; máx **3,638 s**). Na
  interface Streamlit, a leitura real levou **1,509 s** (`US$ 0,000663`).
- **Execução em lote (throttling OTPM 1.000 tok/min):** 27 chamadas `>= 5 s`,
  com média de **24,268 s** (mediana **25,663 s**), porque o cliente anterior
  usava `Groq(...)` sem `max_retries=0`, e o SDK aguardava silenciosamente a
  janela de 1 minuto entre as chamadas.
- **Erros 429 registrados (18 tentativas):** ocorreram antes da definição de
  `max_tokens`, quando a requisição pedia `1.042`–`1.266` tokens estimados de
  saída contra o limite de `1.000` OTPM. O novo `client.py` corrige ambos os
  pontos (`max_retries=0`, `GROQ_MAX_TOKENS=600` e detecção rápida de OTPM).

## Estimativa de custo mensal (cenário explícito)

Com base na média medida na rodada da `extracao_v2.md` (`US$ 0,000692` por nota;
`2.534` tokens de entrada e `308,6` tokens de saída) e preços de referência
`US$ 0,20 / 1M` (entrada) e `US$ 0,60 / 1M` (saída):

$$
\text{Custo por nota} = \frac{2.534}{1.000.000}\times 0{,}20 + \frac{308{,}6}{1.000.000}\times 0{,}60 = \text{US\$ } 0{,}000692
$$

| Cenário mensal | Volume | Custo base | Com +15% margem (retentativas) |
| --- | ---: | ---: | ---: |
| Pequeno (10 usuários × 5 notas/dia × 30 dias) | 1.500 notas | US$ 1,04 | US$ 1,19 |
| **Referência do Guia (50 usuários × 10 notas/dia × 30 dias)** | **15.000 notas** | **US$ 10,38** | **US$ 11,94** |
| Alto (200 usuários × 10 notas/dia × 30 dias) | 60.000 notas | US$ 41,52 | US$ 47,75 |

*O cache por hash SHA-256 na interface reduz ainda mais o custo em reenvios ou
alterações de estado da tela.*

## Segurança e privacidade

- **Credenciais:** somente em `.env` ou Secrets da plataforma (`.gitignore`
  protege `.env` e `.streamlit/secrets.toml`). Mensagens de erro e logs passam
  por `redigir_segredos()` para mascarar padrões `gsk_...`.
- **Injeção de prompt:** a `extracao_v3.md` instrui o modelo a tratar todo texto
  da imagem exclusivamente como dado e ignorar comandos embutidos.
- **Dados sintéticos:** nenhuma nota real com CPF/nomes/rostos é versionada.
- **Falhas controladas:** erros HTTP permanentes (401/403/400/404 ou OTPM
  excedido) falham imediatamente com orientação clara; erros transitórios usam
  backoff exponencial (2 s, 4 s, respeitando `Retry-After`).
- **Limite de upload:** fixado em 20 MB em `.streamlit/config.toml`.

## Dados e código de terceiros

- Notas fiscais de exemplo 100% sintéticas (`testes/gerar_dados_sinteticos.py`).
- Estrutura base adaptada do projeto de aulas da disciplina (*projeto-multimodal*,
  PUC Minas).
