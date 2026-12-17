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
