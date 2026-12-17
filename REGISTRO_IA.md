# Registro de uso de IA

Registro do uso de assistentes de IA ao longo do desenvolvimento deste
projeto (Requisito 7 do Trabalho Orientado), incluindo sugestões rejeitadas
ou corrigidas.

## 2026-12-16 — Estruturação inicial do projeto

- **Ferramenta:** Claude (Anthropic), no chat.
- **O que pediu:** gerar o guia de trabalho e, em seguida, montar o
  esqueleto completo do repositório (schemas Pydantic, cliente Groq com
  retentativa e registro de custo, prompt versionado, módulo de extração,
  histórico/alertas, interface Streamlit, dados sintéticos e script de
  avaliação).
- **O que foi aceito:** a estrutura de pastas, os schemas (`NotaFiscal`,
  `Item`, `Alerta`, `Lancamento`), o prompt `extracao_v1.md`, o cliente Groq
  com retentativa exponencial e log em `logs/uso.csv`, a interface Streamlit
  e o gerador de dados sintéticos.
- **Decisões tomadas com apoio da IA (a justificar/validar no relatório):**
  - Modelo: Groq com `qwen/qwen3.6-27b` (nome do modelo de visão da Groq
    muda com frequência; confirmar o atual antes da entrega final em
    console.groq.com/docs/vision).
  - Critério de baixa confiança: `confianca_extracao < 0.6` ou qualquer
    campo em `campos_nao_lidos`.
  - Critério de valor fora do padrão: valor > 2x a média histórica da
    categoria (com pelo menos 3 lançamentos anteriores).
  - Critério de duplicidade: mesma data + mesmo valor (tolerância de
    R$ 0,01) + mesmo estabelecimento.
- **O que ainda precisa ser verificado/testado por mim:**
  - A avaliação real foi executada em 2026-12-16; ver a seção de testes finais
    abaixo.
  - Conferir se o modelo de visão configurado continua disponível na Groq na
    data da entrega.
  - Validar os preços de `PRECO_INPUT_POR_1M_USD` / `PRECO_OUTPUT_POR_1M_USD`
    no `.env.example` contra a tabela de preços atual da Groq antes de
    calcular a estimativa de custo mensal do relatório.

## 2026-12-16 — Testes finais, prompt v2 e documentação

- **Ferramenta:** Copilot SDK no VS Code.
- **O que foi ajustado:** a primeira execução encontrou o limite de tokens de
  saída da API para algumas imagens. Foi definido `max_tokens=800` em
  `src/client.py` e a avaliação foi repetida. A instalação completa de
  `requirements.txt` não terminou porque `pandas` precisou ser compilado no
  Python 3.15 e não havia ferramentas do Visual Studio disponíveis; o pacote
  `groq==0.13.0` foi instalado separadamente para executar o avaliador.
- **Prompt v2:** os casos 6, 7 e 8 da avaliação da v1 erraram as categorias.
  Foi criado `prompts/extracao_v2.md` com distinções explícitas para livrarias,
  materiais de escritório, oficinas mecânicas e pet shops. A v1 foi preservada
  como referência, e a v2 passou a ser o prompt ativo.
- **Resultados medidos** com `qwen/qwen3.8-27b`, nos mesmos 10 casos:

  | Prompt | Acertos | Latência média | Tokens entrada/saída | Custo estimado |
  | --- | ---: | ---: | ---: | ---: |
  | `extracao_v1.md` | 7/10 (70%) | 23,352 s | 23.260 / 3.097 | US$ 0,006511 |
  | `extracao_v2.md` | 10/10 (100%) | 21,279 s | 25.340 / 3.086 | US$ 0,006920 |

  Os custos são estimativas calculadas com os preços configurados localmente;
  os preços atuais da Groq ainda devem ser conferidos. As chamadas e tentativas
  ficaram registradas em `logs/uso.csv`.
- **O que foi rejeitado ou ressalvado:** os erros da primeira execução não
  foram removidos do CSV, para preservar o histórico real das tentativas.
  Também não foi descrito o caso 9 como confirmação de baixa confiança: embora
  o avaliador o tenha aprovado pela presença de `campos_nao_lidos`, o modelo
  retornou confiança `0,85`, acima do limite de `0,6`. Essa limitação foi
  explicitada no `README.md`.
- **Documentação atualizada:** o `README.md` agora informa a versão ativa do
  prompt, o modelo usado nas medições, os resultados comparativos e a ressalva
  do caso ilegível.

## 2026-12-16 — Auditoria completa, correções de código, UI, segurança e testes

- **Ferramenta:** Gemini (Google), com execução e validação em Python.
- **Achados críticos corrigidos:**
  - **Segurança (ação obrigatória do autor):** identificado arquivo `.env` com
    chave `GROQ_API_KEY` real no pacote enviado para revisão (não replicada no
    `.env.example` limpo). Recomendada revogação imediata no console da Groq.
  - **Repositório:** `.gitignore` e `.env.example` restaurados na raiz e na
    subpasta; remoção de `__pycache__/` orientada para o Git.
  - **Bugs de execução corrigidos:**
    - `src/client.py`: MIME era fixo em `image/jpeg` e PDFs não eram
      renderizados; agora detecta MIME real, renderiza PDF via `pypdfium2`,
      otimiza imagens grandes (>1.280 px), usa `max_retries=0` e `timeout=45s`
      com backoff exponencial real (`Retry-After`), falha rápido em erros
      permanentes (401/400/404/OTPM), mascara credenciais (`gsk_...`) e alinha
      o modelo padrão para `qwen/qwen3.8-27b` com `GROQ_MAX_TOKENS=600`.
    - `src/schemas.py`: aceita formatos BR (`DD/MM/YYYY`, `R$ 1.234,56`),
      separa campos críticos vs secundários (evita alarme alto por CNPJ ausente)
      e adiciona `soma_itens` e labels acentuados.
    - `src/historico.py`: corrige perda de `valor_total = 0.0` (`or ""`), evita
      falso positivo de duplicidade com `None == None`, adiciona resumo por
      categoria, exclusão por ID e exportação CSV UTF-8-SIG.
    - `src/alertas.py`: carrega o histórico uma única vez, adiciona conferência
      aritmética (`divergencia_soma`) e função `precisa_revisao_humana()`.
    - `src/extracao.py`: aceita seleção de prompt/modelo, limpa `<think>...</think>`
      e fornece hash SHA-256 para cache.
    - `app/app.py`: layout *wide* em duas colunas, preview de PDF, remoção
      segura de arquivos temporários (`finally`), cache SHA-256, seletor de
      notas de exemplo e de prompts, revisão humana editável antes de confirmar,
      telemetria lateral e painel gráfico/download no histórico.
    - `testes/avaliar.py`: adiciona CLI (`--prompt`, `--modelo`, `--intervalo`,
      `--salvar-relatorio`), verificação de itens, teste real de duplicidade em
      memória no caso 10 e distinção entre critério amplo vs estrito no caso 9.
    - `requirements.txt`: remove trava estrita em `pandas==3.1.2` (causa da
      falha de compilação no Python 3.15) e inclui `pypdfium2>=4.30.0`.
- **O que foi rejeitado / preservado de propósito:**
  - Não foi elevado `max_tokens` acima de `800`: a análise de `logs/uso.csv`
    mostrou 18 erros HTTP 429 porque requisições acima de `1.000` OTPM são
    rejeitadas no plano gratuito da Groq. Foi escolhido `600` (acima do máximo
    observado de `389` tokens).
  - Não foram alterados `prompts/extracao_v1.md`, `prompts/extracao_v2.md`,
    `dados/exemplos/*.png` nem `logs/uso.csv`, preservando a integridade das
    medições originais (`7/10` na `v1` e `10/10` na `v2`).
  - `prompts/extracao_v3.md` foi criada como proposta de blindagem (prompt
    injection + calibração conservadora de confiança no caso 9), mas **não**
    foi definida como padrão nem teve resultados inventados — aguarda execução
    com nova chave válida.
  - Não foi aplicada validação de dígito verificador (módulo 11) no CNPJ, pois
    os CNPJs gerados por `gerar_dados_sinteticos.py` são aleatórios e gerariam
    falsos positivos em todas as 10 notas sintéticas.
- **Verificação realizada:** `py_compile` em todos os arquivos Python e suíte
  offline `testes/test_unitario.py` aprovados.
