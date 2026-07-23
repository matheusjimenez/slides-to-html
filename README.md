# MedCof Slide Studio

Pipeline em Python para extrair apresentações PPTX e redesenhar cada slide como HTML 16:9 usando agentes Claude, Playwright e um harness de qualidade em três ondas.

## O que o pipeline faz

1. Extrai textos, estilos tipográficos, tabelas, imagens, notas e tema do PPTX.
2. Combina a identidade encontrada no arquivo com logos, imagens e fontes enviados pela interface.
3. Cria um Design System reutilizável para todo o deck.
4. Reestrutura o conteúdo sem alterar fatos clínicos.
5. Gera HTML/CSS, renderiza em 1920 × 1080 e audita overflow e contraste.
6. Envia o PNG ao Diretor de Arte e refatora por até três tentativas, até `score >= 9.0`.
7. Faz uma revisão de consistência do deck completo e gera relatório auditável.

## Requisitos

- Python 3.12+
- Uma chave da Anthropic
- Chromium instalado pelo Playwright

## Instalação

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
playwright install chromium
cp .env.example .env
```

Configure `ANTHROPIC_API_KEY` em `.env`. Os nomes dos modelos e os limites do harness também são configuráveis nesse arquivo.

- `ENABLE_THINKING` / `THINKING_BUDGET_TOKENS`: habilita o "extended thinking" da Claude para o agente
  Designer, exibido em tempo real no painel de atividade da IA. Aumenta custo e latência; desative
  se preferir respostas mais rápidas/baratas.
- `ENABLE_THINKING_REVIEWER`: liga o "extended thinking" também no Reviewer (desligado por padrão, já que o
  raciocínio mais valioso de acompanhar é o do Designer e o Reviewer roda em toda tentativa das 3 ondas).
- Os preços usados para estimar custo em tempo real ficam em `agents/pricing.py` (USD por milhão de tokens) —
  ajuste conforme o contrato vigente da sua conta Anthropic.

### Modelo por agente

Cada agente pode usar um modelo Anthropic próprio via variável de ambiente. Vazio = herda
`ANTHROPIC_TEXT_MODEL` ou `ANTHROPIC_VISION_MODEL`, conforme a chamada usar texto ou visão.

| Variável | Padrão | Justificativa |
| --- | --- | --- |
| `MODEL_BRAND_CURATOR` | _(herda)_ | Fundacional: define a identidade que orienta todo o deck — tier forte. |
| `MODEL_DESIGN_SYSTEM` | _(herda)_ | Fundacional: os tokens/CSS gerados são reutilizados por todos os slides — tier forte. |
| `MODEL_OCR` | `claude-haiku-4-5` | Transcrição objetiva de imagens, sem decisões criativas — tier econômico. |
| `MODEL_CONTENT_STRATEGIST` | `claude-haiku-4-5` | Estruturação do conteúdo em schema fixo — tier econômico. |
| `MODEL_DESIGNER` | _(herda)_ | Motor de qualidade: gera e refatora o HTML/CSS final — tier forte. |
| `MODEL_REVIEWER` | _(herda)_ | Motor de qualidade: decide aprovação e correções por score — tier forte. |
| `MODEL_BRAND_GUARDIAN` | _(herda)_ | Auditoria visual de consistência do deck inteiro — tier forte. |

O Agente Editor (ajustes pós-processamento via prompt) usa o mesmo modelo do Designer. O painel
"Agentes & modelos" da interface reflete o modelo efetivamente resolvido para cada agente.

## Executar

```bash
uvicorn app.main:app --reload
```

Acesse `http://127.0.0.1:8000`, envie um `.pptx` e escolha como montar a identidade:

- **Extrair:** usa tema, cores e fontes encontradas no PPTX.
- **Fornecer:** usa assets enviados na interface.
- **Combinar:** combina as fontes, priorizando explicitamente os uploads.

Os resultados ficam em `output/<deck-id>/`:

```text
brand.json
design-system.css
content.json
index.html
report.json
slides/01/attempt-1.html
slides/01/attempt-1.png
slides/01/final.html
slides/01/final.png
```

## Agentes

- `Brand Curator`: separa identidade real de cores acidentais do conteúdo.
- `Design System`: gera tokens e componentes compartilhados.
- `OCR`: transcreve conteúdo médico em imagens sem adivinhar trechos ilegíveis.
- `Content Strategist`: define narrativa e hierarquia de cada slide.
- `Designer`: produz e refatora HTML/CSS.
- `Reviewer`: avalia hierarquia, WCAG AA, grid, respiro, integridade e direção de arte.
- `Brand Guardian`: verifica consistência entre todos os slides finais.

Os prompts ficam em `agents/prompts/` e podem ser versionados e refinados separadamente.

## Feedback em tempo real e controle do processamento

A interface exibe, enquanto o deck é processado:

- Tempo total decorrido, tokens consumidos e custo estimado (atualizados a cada chamada de IA).
- Progresso por slide (fila → estratégia → onda 1/2/3 → concluído), com contagem de tentativas por slide.
- Um feed "Atividade da IA" com o agente, modelo, tokens/custo de cada chamada e, quando disponível, o
  raciocínio (thinking) do modelo.
- Um painel estático "Agentes & modelos" mostrando qual modelo é usado em cada fase do pipeline.
- Um botão **Cancelar** que interrompe o processamento com segurança: o que já foi gerado permanece salvo em
  `output/<deck-id>/` e o relatório final é gravado com `cancelled: true`.

## Ajustes pós-processamento via prompt

Depois que o deck é gerado, cada card "Antes & depois" na galeria tem um campo de texto para pedir ajustes
pontuais em linguagem natural (ex.: "aumente o contraste do título", "mova a métrica para a direita",
"troque o ícone por um mais discreto"). Cada pedido:

1. É enviado ao Agente Editor junto com o HTML final atual e o Design System do deck.
2. Gera um novo HTML aplicando apenas a mudança pedida (preservando o restante do slide).
3. É renderizado novamente via Playwright e auditado (contraste/overflow) antes de substituir o `final.html`
   e `final.png` do slide — alertas automáticos aparecem na interface sem bloquear o ajuste.
4. É registrado em `report.json` (campo `edits` de cada slide), com histórico visível na própria galeria.

Use `POST /api/decks/{deck_id}/slides/{slide_number}/edit` com `{"instruction": "..."}` para automatizar isso
fora da interface.

## Slides sem conteúdo detectável

Slides divisores, em branco ou cujo conteúdo não pôde ser extraído (sem texto, tabela, OCR ou notas) não
entram no loop de geração/crítica — isso evitava que o Designer regenerasse um layout aleatório e diferente
a cada tentativa apenas para preencher um slide vazio. Em vez disso, o harness aplica um divisor padrão e
determinístico (usando o Design System do deck e o número original do slide) em uma única passada, mantendo
a mesma contagem de páginas do PPTX enviado.

## Testes e qualidade

```bash
ruff check .
pytest
```

O teste ponta a ponta usa agentes falsos, cria um PPTX real, executa extração, as três ondas e a renderização Playwright sem consumir créditos da Anthropic.

## Segurança e privacidade

- PPTX e assets são gravados localmente em `output/uploads/`.
- O upload é limitado por `MAX_UPLOAD_MB` e validado como pacote ZIP/PPTX.
- Somente imagens enviadas ao OCR/reviewer e conteúdo necessário aos agentes são enviados à Anthropic.
- Não exponha esta aplicação diretamente à internet sem autenticação, rate limiting e armazenamento isolado.

## Estimativa de custo

Um slide normalmente usa duas a seis chamadas (estratégia, geração e revisões). Com um modelo Sonnet, um deck de 30 slides tende a custar aproximadamente US$ 1–5, variando conforme imagens, tokens e número de tentativas. Playwright e FastAPI não adicionam custo de API; hospedagem e armazenamento são separados.
