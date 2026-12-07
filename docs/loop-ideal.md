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

- **O gargalo do motor é CPU de Python serializada pelo GIL, não o LLM.** Medido em 06/12/2026
  (seção 6): com os patches 0001-0057, um processo satura em ~5,6 turnos/s usando só ~1,3 de 3
  núcleos, a ~150 a 230 ms de CPU por turno. Acima de ~10 conversas simultâneas, cada conversa a
  mais vira fila: com 40, a mediana vai a 6,7 s para um modelo de 1,5 s.
- **O desenho ideal é um loop orientado a eventos.** Cada turno vira uma máquina de estados explícita,
  e cada conversa tem uma caixa de entrada com um único consumidor. O perfil passa a ser um valor
  imutável passado a cada chamada, nunca estado global. As ferramentas rodam fora do loop, e cada
  passo é gravado como evento.
- **A linguagem recomendada é Go.** Rust e Elixir são alternativas defensáveis (seção 4).
- **Ganhos medidos:** um processo do Hermes por núcleo dá **3,1× a vazão** nos mesmos núcleos, sem
  mudar código do Hermes. O piso de um loop mínimo em Go gasta **~1 ms de CPU por turno**, contra
  ~150 a 230 ms do Hermes, e atende 1.280 conversas simultâneas sem fila, usando menos de 1 núcleo.
  Um loop real em Go custaria mais que o piso; a estimativa é de 5 a 20 ms, ainda de 10 a 40 vezes
  abaixo do Hermes (seção 5).
- **Custo:** a inferência é paga pelo usuário, então o motor é a principal parte do custo que cabe
  ao Wingtip, e o loop ideal a reduz de 10 a 100 vezes. Em valor absoluto ela já é pequena por
  mensagem. O que pesa é a capacidade reservada para picos e os agentes sempre carregados (seção
  5.3).
- **Decisão de 06/12/2026 (seção 8):** a reescrita em Go foi **abandonada**. O próximo passo é um
  processo do Hermes por núcleo, feito no código do Wingtip, com o número de processos
  configurável e padrão 1, ligado só quando a carga pedir.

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

## 5. Ganhos

O trabalho mínimo de um turno foi medido com um protótipo descartável (`bench/loop/floor`, seção 6):
**~1 ms de CPU por turno** com 30 KB de ferramentas, streaming, SQLite e histórico crescente. Um
loop real soma memória, skills, compactação, recuperação de erros e chamadas auxiliares. A
estimativa para ele é de **5 a 20 ms** por turno *(est.)*, de 5 a 20 vezes o piso.

### 5.1 Motor

Medido na mesma máquina (4 vCPU, motores em 3 núcleos, modelo falso de 1,5 s, 30 perfis):

| Medida | Hermes, 1 processo | Hermes, 3 processos | Piso em Go (medido) | Loop real em Go *(est.)* |
| --- | --- | --- | --- | --- |
| CPU por turno | 157 a 230 ms (cresce com a carga e com o histórico) | 144 a 151 ms | 1,0 a 1,3 ms | 5 a 20 ms |
| Núcleos usados na saturação | ~1,3 de 3 | ~2,5 de 3 | < 1 em 824 turnos/s | todos |
| Vazão máxima (3 núcleos) | 5,6 turnos/s | 17,4 turnos/s | > 824 turnos/s (não saturou) | 150 a 600 turnos/s |
| Mediana em c40 | 6,74 s | 2,40 s | 1,50 s | ~1,5 s |
| Mediana em c80 | 13,48 s | 4,39 s | 1,50 s | ~1,5 s |
| Memória do processo | 393 a 583 MB | ~455 MB cada | 24 MB (30 conversas), 565 MB (1.280 longas) | 30 a 100 MB + histórico |
| CPU em repouso, 30 perfis | 1,27 s/min | não medido | 0 | ~0 |

Do `wingtip_lazy/README.md` (não medido de novo aqui): perfil carregado e parado custa 7,2 MB e
0,25 s de CPU/min; carregar um perfil a frio leva de 0,3 a 5 s; o processo leva de 16 a 30 s para
partir. No loop ideal *(est.)*, perfil parado é uma linha no banco, carregar leva milissegundos e a
partida leva menos de 1 s.

O motor deixa de ser o limite: quem passa a limitar é o provedor de LLM (taxa e concorrência) e os
executores de ferramentas.

### 5.2 Para o usuário

- **Sem pico:** pouco muda. Com 5 conversas simultâneas, o Hermes soma ~0,2 s ao modelo de 1,5 s
  (mediana de 1,72 s), e o LLM real leva de 2 a 20 s.
- **Em pico:** é aqui que se ganha. Hoje, acima de ~10 conversas simultâneas por processo, cada
  conversa a mais soma fila para todas: com 40, a mediana vai a 6,7 s. Com um processo por núcleo,
  2,4 s. No piso em Go, 1,5 s até 1.280 conversas.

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

## 6. Medições de 06/12/2026

Detalhes, scripts e dados brutos em [`bench/loop/`](../bench/loop/README.md). Resumo:

1. **Teto do GIL confirmado.** Um processo do Hermes com os patches satura em ~5,6 turnos/s e usa
   só ~1,3 dos 3 núcleos que tem. A CPU por turno sobe de 157 para 230 ms conforme a carga cresce:
   é disputa pelo GIL.
2. **Um processo por núcleo funciona.** Com 3 processos de 10 perfis cada, a vazão vai a 17,4
   turnos/s (3,1×), e a CPU por turno cai para ~148 ms. Custo: ~455 MB por processo.
3. **O piso de um loop orientado a eventos é ~1 ms por turno.** O protótipo descartável em Go
   atendeu 1.280 conversas simultâneas com mediana de 1,51 s (modelo de 1,5 s), usando 0,84 núcleo.
4. **O maior custo do Hermes é reler estado.** No perfil do GIL (py-spy), a chamada ao modelo é só
   4%. Reler a conversa inteira do SQLite e recarregar o transcript somam ~22%. A admissão da
   sessão leva ~10%, estimar tokens de todas as mensagens ~5%, o log em arquivo ~5% e copiar a
   config ~5%. Reler e reestimar crescem com o tamanho da conversa: sessões de ~100 turnos
   custaram 241 ms por turno, contra 198 ms de sessões novas.
5. **Chamadas auxiliares:** o Hermes faz de 1,1 a 1,4 chamadas ao modelo por turno em sessões
   longas (revisão em segundo plano) e 2 em sessões novas (título). Elas também são pagas pelo
   usuário, e vale revisar se todas são necessárias no Wingtip.

Limites: uma chamada ao modelo por turno, sem ferramentas; uma rodada por configuração, sem A/B
intercalado; 3 núcleos. As diferenças grandes (3× e ~150×) estão muito acima do ruído.

## 7. Recomendação

Em ordem, do mais barato ao mais caro:

1. **Já: um processo do Hermes por núcleo.** Repartir os perfis entre N processos por hash do id
   (N = núcleos da máquina), com o roteador do Wingtip mandando cada perfil ao seu processo.
   Ganho medido: 3,1× a vazão em 3 núcleos, e mediana em c40 de 6,7 s para 2,4 s. Custo: ~455 MB
   de RAM por processo. Não muda nada no Hermes.
2. **Próximo patch (0058+): transcript da sessão em memória.** Manter o histórico de cada sessão viva
   no processo e só acrescentar mensagens, em vez de reler a conversa inteira do SQLite a cada turno.
   No mesmo patch, a estimativa de tokens passa a ser incremental. Alvo: os ~27% do GIL que hoje vão
   para reler e reestimar. Ganho estimado *(est.)*: de 20 a 30% menos CPU por turno, e o custo deixa
   de crescer com o tamanho da conversa. Depois, o log em arquivo e a cópia da config (~10%).
3. **Revisar as chamadas auxiliares.** Título e revisão em segundo plano somam de 10 a 100% de
   chamadas a mais ao modelo. Desligar ou espaçar o que o Wingtip não usa reduz a conta do usuário e
   a CPU do motor.
4. **~~Planejar a reescrita em Go, com gatilho.~~ Abandonada em 06/12/2026 (seção 8).** A diferença medida entre o piso (~1 ms) e o Hermes
   (~150 ms) é grande demais para os patches fecharem, e o motor é o custo que cabe ao Wingtip.
   Começar quando a frota de motores passar de ~3 máquinas no pico, ou quando a latência extra do
   motor passar de 1 s em produção. Estimativa grosseira *(est.)*: de 6 a 10 semanas de uma pessoa
   para paridade nos recursos que o Wingtip usa. O caminho: portar a semântica do turno como
   especificação e testes de contrato, manter ferramentas e MCP em Python atrás de RPC, começar
   pela API com um provedor (OpenRouter) e migrar perfis aos poucos, com o Hermes atendendo o resto.
5. **Experimento a acompanhar:** Python 3.14 sem GIL (free-threaded). Depende de todas as extensões
   em C do Hermes suportarem esse modo, e o próprio Hermes assume o GIL em vários pontos. Risco alto,
   custo de teste baixo.

## 8. Conclusões e decisões (06/12/2026)

Discutidas com o Jackson depois das medições.

### 8.1 Reescrita em Go: abandonada

- **Ganho em proporção, não em dinheiro.** O motor fica de 10 a 40 vezes mais barato, mas a inferência
  é paga pelo usuário, e o motor já custa pouco por usuário. Conta *(est.)* com 10 mil usuários,
  ~30 mensagens por dia cada, 10% na hora de pico, 30% com canal sempre ligado e máquina de
  4 vCPU/32 GB a ~US$ 130/mês:
  - Hermes com os itens 1 e 2: ~2 máquinas, ~US$ 260/mês. A RAM dos perfis carregados (~22 GB) pesa
    mais que a CPU.
  - Loop em Go: menos de 1 máquina, ~US$ 65 a 130/mês.
  - Economia: ~US$ 0,02 por usuário por mês (US$ 130 a 200/mês com 10 mil usuários, US$ 1.300 a
    2.000/mês com 100 mil).
  - Margem: frações de ponto nos planos pagos. No add-on de canal sempre ligado (US$ 0,50), o motor
    custa hoje ~US$ 0,06/mês por agente, e a margem subiria ~12 pontos. No plano grátis, o motor é
    quase todo o custo do Wingtip, mas são centavos por usuário.
- **O upstream deixaria de servir no núcleo.** Ferramentas, skills, MCP e memória continuariam vindo
  do Hermes, mas melhorias no loop (retentativas, compactação, provedores) teriam de ser portadas à
  mão. Os canais moram no gateway do Hermes, que chama o loop dentro do processo, então seria preciso
  reescrever os canais ou mudar o gateway para delegar. As partes internas do Hermes não são API
  estável, e cada atualização poderia quebrar a integração. Na prática, viraria um fork do núcleo.
- **Comportamento:** daria para mantê-lo igual e verificar comparando byte a byte os pedidos ao
  modelo, mas compactação, fallback e erros raros de provedor são onde divergiria.
- **Conclusão:** de 6 a 10 semanas de desenvolvimento, mais a manutenção do fork, só se pagariam com
  algumas dezenas de milhares de usuários ou muitos agentes sempre ligados. Os itens 1 a 3 pegam a
  maior parte do ganho que vale dinheiro, quase de graça. O estudo e as medições ficam como
  referência se a escala mudar.

### 8.2 Próximo passo: um processo do Hermes por núcleo

- **Não muda o Hermes.** A mudança é no código do Wingtip: o motor sobe N processos do Hermes e
  reparte os perfis entre eles por hash do id. O roteador e o controle de carregar e estacionar
  perfis passam a saber em qual processo cada perfil está, e a monitoração e o reinício passam a ser
  por processo. Estimativa *(est.)*: de 1 a 2 dias com testes.
- **Só rende quando a carga pede.** Ganho medido de 3,1× quando um processo satura (passa de ~1
  núcleo no pico, ~10 conversas simultâneas por processo na bancada). Abaixo disso, não acelera nada
  e custa ~450 MB de RAM por processo extra. Numa máquina de 1 vCPU, o ganho é zero.
- **Forma recomendada:** N configurável, com padrão 1. Liga-se com N igual ao número de núcleos
  quando os motores em produção chegarem perto de 100% de um núcleo no pico, ou quando a latência
  extra aparecer.
- **Pendente:** checar o uso de CPU dos motores em produção para saber se já vale ligar.

### 8.3 Ainda em aberto

- Item 2 (transcript da sessão em memória, patch 0058 em diante): é mudança no Hermes, no formato
  dos patches deste repositório.
- Item 3 (chamadas auxiliares): só configuração do Hermes. `memory.nudge_interval`,
  `creation_nudge_interval` e o modelo de `auxiliary.title_generation` e
  `auxiliary.background_review`. É decisão de produto, porque a revisão alimenta memória e skills.
- Item 5 (Python sem GIL): experimento a acompanhar.
