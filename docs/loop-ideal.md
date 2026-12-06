# Estudo: o loop principal ideal para o Wingtip

Status: estudo, sem implementação. Escrito em 06/12/2026 a pedido do Jackson.

Pergunta: se o Hermes fosse reescrito do zero para o caso do Wingtip (um motor atendendo muitos
perfis isolados, com muita concorrência), que diferenças teria o **loop principal** e em que
linguagem? Este documento cobre só o loop do turno: receber a mensagem, chamar o modelo, rodar
ferramentas e responder. Canais (Telegram, WhatsApp), memória, skills e cron ficam fora, salvo
onde tocam o loop.

Fontes:

- Hermes upstream `NousResearch/hermes-agent`, commit `fe6c8b8` (06/12/2026): `agent/AGENTS.md`,
  `agent/conversation_loop.py`, `agent/turn_*.py`, `gateway/AGENTS.md`, `gateway/turn_executor.py`,
  `gateway/run.py`.
- Medições deste repositório: [`../PATCHES.md`](../PATCHES.md) (rodadas 1 a 4) e
  [`../wingtip_lazy/README.md`](../wingtip_lazy/README.md).

Números marcados com *(est.)* são estimativas minhas, não medições. A seção 6 diz como medi-los.

## 1. Resumo

- **O gargalo do motor é CPU de Python serializada pelo GIL, não o LLM.** Mesmo com os patches
  0001-0057, um turno ainda custa cerca de 0,3 s de CPU com um modelo falso, e o processo não
  passa de pouco mais de 1 núcleo útil. A vazão satura perto de 4 turnos/s. Acima disso, cada
  conversa a mais vira fila: com 20 simultâneas, 4,2 s dos 5,7 s de resposta são espera.
- **O desenho ideal é um loop orientado a eventos.** Cada turno vira uma máquina de estados explícita,
  e cada conversa tem uma caixa de entrada com um único consumidor. O perfil passa a ser um valor
  imutável passado a cada chamada, nunca estado global. As ferramentas rodam fora do loop, e cada
  passo é gravado como evento.
- **A linguagem recomendada é Go.** Rust e Elixir são alternativas defensáveis (seção 4).
- **Ganho estimado no motor:** de 10 a 30 vezes menos CPU por turno e de 40 a 100 vezes mais vazão
  por máquina de 4 vCPU. O atraso de fila até a saturação vai de segundos para menos de 50 ms. Um
  perfil parado passa a custar perto de zero, e carregar um perfil cai de 0,3 a 5 s para
  milissegundos (seção 5).
- **Custo:** a inferência é paga pelo usuário, então o motor é a principal parte do custo que cabe
  ao Wingtip, e o loop ideal a reduz de 10 a 100 vezes. Em valor absoluto ela já é pequena por
  mensagem. O que pesa é a capacidade reservada para picos e os agentes sempre carregados (seção
  5.3).
- **Recomendação:** não reescrever agora. Seguir com o Hermes, com os patches e o carregamento sob
  demanda, e com vários processos por máquina para contornar o GIL (seção 7). Rever quando o motor
  aparecer como custo ou latência relevantes em produção.

## 2. Como o loop do Hermes funciona hoje

### 2.1 Forma

- `agent/AGENTS.md` descreve o loop como "inteiramente síncrono". `AIAgent.run_conversation`
  pega o lease do turno e chama `agent/conversation_loop.py::run_conversation`. Esse loop roda as
  fases em sequência: `begin_iteration`, `prepare_iteration`, `assemble_api_request`,
  `run_preflight_gate`, depois a chamada à API com sua escada de retentativas
  (`build_api_request`, `perform_api_call`, `check_api_response`, `handle_api_error`) e, por fim,
  `normalize_model_response` e a validação e execução das ferramentas.
- Cada fase devolve um veredito (`action`: seguir, `break` ou `return`), e `_run_phase` copia os
  campos do veredito de volta para um `_LoopState` mutável. **Já existe uma máquina de estados
  implícita.** Ela só não pode ser suspensa: roda inteira numa thread, presa a um `AIAgent` com
  cerca de 60 parâmetros.
- São cerca de 23 mil linhas entre `conversation_loop.py`, `turn_*.py` (36 arquivos),
  `chat_completion_*.py` e `tool_executor*.py`. Boa parte trata de particularidades de provedores
  (Codex, Anthropic, Bedrock, Ollama, LM Studio, MoA).

### 2.2 Concorrência

- O gateway é asyncio, mas o turno sai do loop de eventos: `gateway/turn_executor.py` define um
  executor **sem limite, com uma thread por turno**. O próprio comentário explica que o
  `ThreadPoolExecutor` padrão enfileirava em silêncio e que iniciar threads travava o loop de
  eventos esperando o GIL (#142061, #153063).
- As chamadas ao modelo são síncronas (`httpx`), e o streaming é consumido por iteração bloqueante
  dentro da thread do turno.
- Ferramentas em lote rodam num segundo pool, de até 8 threads por lote (`agent/tool_executor.py`,
  `_MAX_TOOL_WORKERS = 8`).
- Consequência: todas as threads de turno disputam um único GIL. Enquanto esperam a rede, liberam o
  GIL. Na hora de montar o pedido, ler o banco, processar os pedaços do stream, gravar e publicar
  status, competem por ele.

### 2.3 Perfil (isolamento)

- O perfil é ligado por `contextvars` e por um escopo de segredos em volta de `os.environ`
  (`_profile_runtime_scope`, `agent/secret_scope.py`). O `os.environ` guarda o perfil de partida.
  Uma leitura feita fora do escopo vaza o perfil padrão.
- `gateway/AGENTS.md` lista incidentes reais desse desenho: memória de um perfil secundário gravada
  no perfil padrão durante a evicção, e uma allowlist vazada que rejeitava todos os remetentes de
  outro perfil (#72348, #86905). Há regras de lint (HX002, HX004, HX005, HX012, HX016) só para
  vigiar isso.
- Um perfil servido carrega threads e tarefas periódicas próprias (supervisor de hosted room,
  watcher de handoff, cron, reconciliação). Daí os 37 s de CPU por minuto com 100 perfis parados
  na configuração nativa (`wingtip_lazy/README.md`).

### 2.4 O que as medições dizem

Bancada dos patches: 30 perfis, 1,5 CPU, modelo falso de 1,5 s, A/B intercalado (`PATCHES.md`).

| Medida | Hermes original | Com os patches 0001-0057 |
| --- | --- | --- |
| CPU por turno | 0,63 s | ~0,29 s *(composto das rodadas: 0,41 s após a rodada 1, depois -14%, -13% e -7%)* |
| Saturação | 1,9 turnos/s | ~4,2 turnos/s |
| c20, mediana da resposta | 9,5 s | 5,7 s (após a rodada 1) |
| Núcleos efetivos na saturação | ~1,2 | ~1,2 *(4,2 × 0,29)* |

Os núcleos efetivos ficam perto de 1,2 mesmo com 1,5 CPU disponíveis: é o teto do GIL, mais o
trabalho em C que roda fora dele (SQLite, TLS). Os patches baixaram o custo por turno, mas não
mudam esse teto.

Carregamento sob demanda (`wingtip_lazy/README.md`, 500 perfis): processo base com 287 a 294 MB,
7,2 MB e 0,25 s de CPU por minuto para cada perfil carregado, carga a frio de 0,3 a 5 s e partida
do processo em 16 a 30 s.

## 3. O loop ideal

### 3.1 Princípios

1. **O turno é uma máquina de estados explícita e suspensível.** Esperar o modelo, uma ferramenta,
   uma aprovação ou um timer de retentativa não ocupa thread nem CPU. A CPU só é usada nas
   transições.
2. **Uma caixa de entrada por conversa, com um único consumidor.** Mensagens novas, `/steer`,
   `/stop`, `/queue`, aprovações e resultados de ferramenta são eventos nessa fila. Isso substitui o
   registro de leases (`SessionTurnLeaseRegistry`), as duas guardas de mensagem do gateway e os
   locks. Interromper é cancelar o contexto do turno.
3. **O perfil é um valor, não um ambiente.** Um `Tenant` imutável (id, config já validada,
   segredos, diretrizes do perfil, limites) é passado explicitamente a toda função que precisa
   dele. Não há `os.environ`, variável de módulo nem escopo implícito. O isolamento vem do tipo, não
   de lint.
4. **Perfil parado não existe em memória.** Ele é uma linha no banco. Não há thread, ticker nem
   adaptador por perfil. Trabalho periódico (lembretes, cron, limpeza) vai para **um** agendador
   global, com uma fila de prioridade por horário.
5. **O que é comum é imutável e carregado uma vez.** Esquemas de ferramentas, diretrizes gerais do
   deploy, clientes HTTP/2 por provedor (com pool de conexões) e tokenizadores são compartilhados.
   Por conversa sobra o histórico e o **prefixo já serializado em bytes** (prompt de sistema e
   ferramentas). Isso preserva a regra sagrada do Hermes, de nunca mudar o prefixo durante a
   conversa, e evita serializar de novo a cada chamada.
6. **Ferramentas fora do loop.** O loop envia a chamada por RPC ao executor do usuário (o container
   por usuário, ou um pool isolado) e espera o evento `ToolResult`. Chamadas
   paralelas saem naturalmente, e um travamento de ferramenta nunca prende o motor.
7. **Cada transição é um evento gravado.** Um log de eventos por conversa (append-only) permite
   retomar um turno interrompido em outro processo. Também permite repartir as conversas entre
   processos por hash e reconstruir o estado para depuração.
8. **Admissão justa.** Limites por tenant (token bucket) e por provedor (concorrência e taxa), com
   fila justa entre tenants. Isso substitui o 429 fixo acima de 10 execuções e o executor sem
   limite.

### 3.2 Máquina de estados do turno

Estados (entre parênteses, as fases do Hermes que cada um absorve):

```
            UserMessage
                 │
                 ▼
          ┌─ Admitted ──────────────────────────────── Stop ─┐
          │      │ (preflight, gate de orçamento)            │
          │      ▼                                           │
          │  Preparing  ── precisa compactar ──► Compacting ─┤
          │      │ (iteration_prep, request_assembly)   │    │
          │      ▼                                      │    │
          │  Requesting ◄───────────────────────────────┘    │
          │      │ (api_request, api_call)                   │
          │      ▼                                           │
          │  Streaming ── ProviderError ──► Retrying ────────┤
          │      │ (stream monitor, liveness)   (api_error,  │
          │      │                              recovery,    │
          │      │                              fallback)    │
          │      ▼                                 │         │
          │  Deciding ─────────────────────────────┘         │
          │      │ (response_intake/check, empty_response,   │
          │      │  truncation, overflow, stop_gates)        │
          │      ├── tool_calls ──► RunningTools ──┐         │
          │      │      (tool_validation,          │         │
          │      │       tool_round)               │         │
          │      │            │ precisa aprovação  │         │
          │      │            ▼                    │         │
          │      │      AwaitingApproval ──────────┤         │
          │      │                                 ▼         │
          │      │                           Requesting      │
          │      ▼                                           │
          └► Finalizing (final_response, finalizer, usage,   │
                 │       summary, sync de memória)  ◄────────┘
                 ▼
               Done
```

Eventos: `UserMessage`, `Steer`, `Stop`, `Approve`, `Deny`, `StreamDelta`, `StreamEnd`,
`ProviderError`, `ToolResult`, `TimerFired`, `CompactionDone`.

Regras que vêm do Hermes e entram como invariantes do novo loop, com testes de contrato:

- O prefixo (sistema e ferramentas) é byte a byte estável durante a conversa. A única quebra
  permitida é a compactação.
- Alternância estrita de papéis. O `Steer` só entra como mensagem de usuário logo depois de um
  resultado de ferramenta (`assistant(tool_calls) → tool → user`).
- O orçamento de iterações é compartilhado com subagentes, e existe uma chamada de "graça" no fim
  do orçamento.
- A escada de recuperação (retentativa, troca de credencial, modelo de fallback, espera e nova
  tentativa) é uma tabela de transições a partir de `Retrying`, não `if`s espalhados.

Esboço em Go (ilustrativo, não é código a implementar agora):

```go
type Tenant struct { // imutável; montado uma vez por versão de config
    ID       string
    Config   *ProfileConfig // já validada
    Secrets  SecretRef      // resolvido sob demanda, nunca do ambiente do processo
    Prefix   []byte         // sistema + ferramentas serializados, estável por conversa
    Limits   Limits
}

type Conversation struct {
    tenant *Tenant
    inbox  chan Event      // único consumidor: a goroutine desta conversa
    log    EventLog        // append-only, persistido
    hist   []Message
}

func (c *Conversation) run(ctx context.Context) {
    st := Idle
    for ev := range c.inbox {
        next, effects := transition(st, ev, c) // função pura: estado × evento → estado + efeitos
        c.log.Append(ev, next)                 // retomável em outro processo
        for _, e := range effects {
            go e.Run(ctx, c.inbox)             // chamada ao modelo, RPC de ferramenta, timer...
        }                                       // cada efeito devolve um Event à inbox
        st = next
    }
}
```

O ponto central é `transition`: uma função pura, testável sem rede, que concentra o que hoje está
espalhado em `_run_phase` e nos vereditos mutáveis.

### 3.3 Processo e escala

- Um processo por máquina usa todos os núcleos, e as goroutines são agendadas pelo runtime.
- Para mais de uma máquina, as conversas são repartidas por hash consistente do id do tenant. Um
  processo que cai tem as conversas retomadas pelo log de eventos.
- O canal de entrada (API, Telegram, WhatsApp) só publica eventos na caixa da conversa. O canal de
  saída consome eventos `StreamDelta` e `Final`. Os quatro invariantes de streaming do
  `gateway/AGENTS.md` (prefixo estável, final declarado pelo consumidor, envio intermediário
  marcado, reconciliar por edição) ficam do lado do canal.

## 4. Linguagem

| | Go | Rust | Elixir (BEAM) | Python (asyncio ou free-threaded) |
| --- | --- | --- | --- | --- |
| Modelo de concorrência | goroutines, `context` para cancelar | async (tokio), tipos fortes | um processo leve por conversa, supervisão | asyncio: 1 núcleo; free-threaded: imaturo |
| CPU por turno *(est.)* | 5 a 30 ms | 3 a 20 ms | 10 a 50 ms (JSON mais lento) | 100 ms ou mais |
| Memória por conversa ativa | baixa (pilha de 8 KB + histórico) | mínima | baixa (heap por processo) | alta |
| Velocidade de desenvolvimento | alta | média a baixa | média | alta |
| Ecossistema LLM e HTTP/SSE | bom (SDKs oficiais OpenAI e Anthropic) | bom | razoável | o melhor |
| Operação | binário estático, partida em menos de 1 s | igual | release BEAM, hot reload | igual ao de hoje |

**Escolha: Go.** O loop passa quase todo o tempo esperando a rede, com picos curtos de CPU para
JSON, montagem do pedido e leitura do stream. É exatamente o caso para que goroutines, `context` e
`net/http` foram feitos. O resultado é simples de operar e fácil de contratar para.

- **Rust** ganharia na memória e na latência de cauda, mas a diferença para Go é pequena quando
  perfil parado custa zero e o LLM domina a latência. O custo de iteração é maior.
- **Elixir** é a alternativa mais elegante para o modelo de caixa de entrada por conversa, com
  supervisão nativa. Perde em JSON e em SDKs de LLM. Seria a escolha se os canais (WebSockets,
  presença) fossem o centro do problema.
- **Python continua do lado das ferramentas**, fora do loop. O ecossistema de ferramentas, MCP e
  skills do Hermes é Python, e não há razão para portá-lo.

## 5. Ganhos estimados

Todos os números da coluna "Loop ideal" são *(est.)*: vêm do trabalho mínimo de um turno, não de
uma medição. Trabalho mínimo de um turno com histórico quente:

| Passo | CPU *(est.)* |
| --- | --- |
| Admissão e autenticação | ~0,1 ms |
| Histórico: em memória, ou 1 leitura do banco se frio | 0 a 3 ms |
| Montar o pedido: prefixo já em bytes, serializar só a cauda | 0,5 a 3 ms |
| HTTP/2 com conexão reaproveitada | 0,1 a 0,5 ms |
| Ler o stream: 200 a 1.000 pedaços de JSON pequenos | 1 a 5 ms |
| Gravar mensagens e evento | 1 a 3 ms |
| Contagem de tokens incremental (sem retokenizar o histórico) | 1 a 10 ms |
| **Total** | **~5 a 25 ms**, mais folga: **10 a 30 ms** |

### 5.1 Motor

| Medida | Hermes hoje (com patches) | Loop ideal *(est.)* | Ganho *(est.)* |
| --- | --- | --- | --- |
| CPU por turno (modelo falso) | ~0,29 s | 10 a 30 ms | 10 a 30× |
| Núcleos usados por processo | ~1,2 | todos | 3× numa máquina de 4 vCPU |
| Vazão máxima, 4 vCPU, 1 processo | ~4 turnos/s | 130 a 400 turnos/s | 30 a 100× |
| Conversas simultâneas antes de fila (turno de 5 s, lei de Little) | ~20 | 650 a 2.000 | 30 a 100× |
| Atraso de fila em c20 | ~4,2 s | < 50 ms | some |
| Processo em repouso | 287 a 294 MB, 0,7 s de CPU/min | 30 a 60 MB, ~0,1 s/min | 5× em RAM |
| Perfil carregado e parado | 7,2 MB e 0,25 s de CPU/min | ~0 (linha no banco) | some |
| Conversa ativa | agente em cache com estado do perfil | histórico (0,1 a 0,5 MB) | 10× ou mais |
| Carregar um perfil a frio | 0,3 a 5 s | 1 a 5 ms | 100 a 1.000× |
| Partida do processo até atender | 16 a 30 s | < 1 s | 20× ou mais |

O motor deixa de ser o limite: quem passa a limitar é o provedor de LLM (taxa e concorrência) e os
executores de ferramentas.

### 5.2 Para o usuário

- **Sem pico:** quase nada muda. Um turno sem disputa já leva 0,8 a 1 s, contra 0,5 s do modelo
  falso, e o LLM real leva de 2 a 20 s. O ganho seria de 0,3 a 0,5 s por turno.
- **Em pico:** é aqui que se ganha. Hoje, acima de ~20 conversas simultâneas por processo, cada
  conversa a mais soma fila para todas. No loop ideal, um processo de 4 vCPU segura centenas antes
  de qualquer fila. Os números citados no pedido do estudo (24 conversas a 4,4 s) estão nessa
  faixa de fila.

### 5.3 Custo

Conta com preços de lista da Oracle (US$ 0,03 por
OCPU-hora, US$ 0,002 por GB-hora, a confirmar) e o custo medido de LLM do GPT-6 Luna (~US$ 0,00095
por mensagem):

| | Hermes hoje | Loop ideal *(est.)* |
| --- | --- | --- |
| CPU do motor por mensagem, 100% de uso | ~US$ 0,0000024 | ~US$ 0,0000002 |
| CPU do motor por mensagem, 10% de uso (folga para pico) | ~US$ 0,000024 (2,5% do LLM) | ~US$ 0,000002 (0,2% do LLM) |
| Agente sempre ligado (Telegram, Matrix...), por mês | ~US$ 0,10 (CPU e RAM do perfil carregado) | ~US$ 0 no motor |

- **A inferência é paga pelo usuário**, então a comparação certa não é com o LLM, e sim com o que
  fica para o Wingtip: o motor, os adaptadores de canal e o armazenamento. Dentro dessa parte, o
  motor é o item que o loop ideal reduz de 10 a 100 vezes.
- **Em valor absoluto, o motor de hoje já é barato por mensagem.** Um usuário pesado (~3.000
  mensagens por mês) custa cerca de US$ 0,07/mês de CPU com 10% de uso médio da máquina. No loop
  ideal *(est.)*, menos de US$ 0,01.
- **Onde o motor de hoje pesa de verdade** é a capacidade reservada para picos (as máquinas são
  dimensionadas pela fila em ~20 conversas por processo) e os perfis mantidos carregados.
- **Agentes sempre ligados:** hoje cada um custa cerca de US$ 0,10/mês só no motor, contra o add-on
  de US$ 0,50. No loop ideal esse custo vai a zero no motor. O adaptador do canal continua custando:
  a ponte do WhatsApp, por exemplo, usa 56 MB por número e fica fora do loop.
- **Máquinas:** a mesma carga de pico cabe em 30 a 100 vezes menos vCPU de motor. Isso só vira
  dinheiro relevante com muitos usuários ativos ao mesmo tempo. Com milhares de usuários, a frota
  de motores cai de várias máquinas para uma ou duas.

### 5.4 Ganhos que não são de desempenho

- **Isolamento por construção:** sem `os.environ` nem escopo implícito, a classe inteira de
  vazamentos entre perfis listada em `gateway/AGENTS.md` deixa de existir. As regras de lint que
  vigiam isso deixam de ser necessárias.
- **Robustez:** turno retomável pelo log de eventos. Uma ferramenta travada não prende thread do
  motor, e não há executor sem limite.
- **Testabilidade:** `transition` é uma função pura. A escada de recuperação vira uma tabela
  testável sem rede.

## 6. Plano de benchmark (para quando houver protótipo)

Nada disso foi implementado. O plano reaproveita a bancada deste repositório:

1. **Protótipo mínimo:** loop em Go com um único provedor compatível com OpenAI, streaming, uma
   ferramenta falsa via RPC (resposta em 50 ms), histórico em SQLite e caixa de entrada por
   conversa. Sem memória, sem skills, sem compactação.
2. **Mesma bancada dos patches:** 30 perfis, 1,5 CPU (`--cpus 1.5`), `bench/mockllm.py` com 1,5 s,
   rodadas intercaladas A/B/A/B contra a imagem com 0001-0057.
3. **Medidas:**
   - CPU por turno: utime+stime do processo dividido pelos turnos (`bench/cpu.sh`).
   - Vazão de saturação e mediana/p99 em c20, c100, c500 e c2000.
   - RSS e memória anônima em repouso, com 500 e 10.000 perfis cadastrados (`bench/mem.sh`).
   - CPU em repouso por minuto (`bench/idlecpu.sh`).
   - Primeira resposta de um perfil nunca carregado.
   - Partida do processo até `/health`.
4. **Turno com ferramentas:** 3 chamadas de ferramenta por turno, metade em paralelo, para medir o
   custo das transições extras.
5. **Critério de decisão:** a reescrita só vale se o protótipo mostrar pelo menos 10× menos CPU por
   turno e mediana em c100 abaixo de 1,6 s (modelo de 1,5 s), na mesma máquina.

## 7. Recomendação

1. **Agora: não reescrever.** O valor do Hermes está na semântica do turno (cache de prompt,
   alternância de papéis, compactação, recuperação) e nas adaptações por provedor. Isso são
   dezenas de milhares de linhas testadas, e o custo do motor é pequeno perto do LLM.
2. **Passo barato para contornar o GIL:** rodar N processos do Hermes por máquina (N ≈ núcleos),
   cada um com uma fatia dos perfis por hash. Custa cerca de 290 MB de base por processo e
   multiplica a vazão por até N. Vale medir antes de qualquer reescrita.
3. **Experimento a acompanhar:** Python 3.14 free-threaded (sem GIL). Depende de todas as
   extensões em C do Hermes suportarem esse modo, e o próprio Hermes assume o GIL em vários
   pontos. Risco alto, mas custo de teste baixo.
4. **Se a reescrita vier:** portar a semântica como especificação e testes de contrato, não o
   código. Começar por um provedor (OpenRouter), manter as ferramentas em Python atrás de RPC e
   migrar perfis aos poucos, com o Hermes atendendo o resto. Estimativa grosseira *(est.)*: de 6 a
   10 semanas de uma pessoa para um loop com paridade nos recursos que o Wingtip usa. A maior parte
   vai para recuperação de erros, compactação e streaming, não para o caminho feliz.
