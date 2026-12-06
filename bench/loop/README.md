# bench/loop: Hermes contra o piso de um loop orientado a eventos

Medições de 06/12/2026 para o estudo [`docs/loop-ideal.md`](../../docs/loop-ideal.md).
Resultados brutos em [`results/sweep.txt`](results/sweep.txt).

## O que há aqui

| Arquivo | O que é |
| --- | --- |
| `mock/` | Modelo falso compatível com OpenAI, em Go para nunca ser o gargalo. Mesma resposta que `../mockllm.py` (streaming em pedaços de 80 caracteres). `mock PORTA ATRASO_MS`; `GET /stats` conta chamadas e o tamanho médio do corpo. |
| `loadgen/` | Carga em laço fechado: C clientes, cada um preso a um perfil e a uma sessão, mandando turnos seguidos por D segundos. Imprime turnos/s e percentis. `newsession` abre uma sessão nova a cada turno. |
| `floor/` | **Protótipo descartável, só para medir.** O loop mínimo descrito no estudo: uma goroutine e uma caixa de entrada por conversa, perfil como valor imutável, streaming, histórico e log de eventos em SQLite (WAL), ferramentas sintéticas com o mesmo tamanho das do Hermes (30 KB). Não tem memória, skills, compactação, recuperação de erros nem canais. Não é produto. |
| `run.sh` | Roda o loadgen e mede a CPU do cgroup dos containers (ou dos PIDs em `PIDS`) e as chamadas ao modelo por turno. |
| `Dockerfile.bench` | `image/Dockerfile` sem a etapa do npm da ponte do WhatsApp, que falhou no build deste ambiente e não afeta o loop. Patches 0001-0057 aplicados. |
| `results/hermes-gil-profile.raw` | Perfil do py-spy (`--gil`, 100 Hz, 45 s, c20), formato raw de flamegraph. |

## Montagem

- Máquina: 4 vCPU, 16 GB. Hermes e floor presos aos núcleos 1-3 (`--cpuset-cpus 1-3` / `taskset -c 1-3`).
  Mock e loadgen no núcleo 0.
- Modelo falso com 1,5 s de atraso, como na bancada dos patches.
- 30 perfis gerados por `../gen_home.sh`, todos servidos (multiplex nativo).
- Um processo: container `h1` com os 30 perfis. Três processos: `m1`, `m2` e `m3`, cada um com 10
  perfis (pI vai para o processo ((I-1) mod 3)+1), os três dividindo os mesmos 3 núcleos.
- Cada medição: 60 s depois de um aquecimento. CPU = uso do cgroup inteiro do container (inclui o
  dashboard e os serviços do s6), dividido pelos turnos completos.

## Resultados

| Configuração | c | Turnos/s | Mediana | p99 | CPU por turno |
| --- | --- | --- | --- | --- | --- |
| Hermes, 1 processo | 5 | 2,79 | 1,72 s | 2,37 s | 157 ms |
| | 10 | 4,64 | 2,03 s | 3,68 s | 186 ms |
| | 20 | 5,67 | 3,38 s | 4,99 s | 220 ms |
| | 40 | 5,64 | 6,74 s | 9,24 s | 226 ms |
| | 80 | 5,47 | 13,48 s | 21,00 s | 230 ms |
| Hermes, 3 processos | 10 | 5,61 | 1,69 s | 2,15 s | 151 ms |
| | 20 | 10,57 | 1,82 s | 2,45 s | 150 ms |
| | 40 | 16,16 | 2,40 s | 3,50 s | 149 ms |
| | 80 | 17,40 | 4,39 s | 6,57 s | 144 ms |
| floor (Go) | 10 | 6,65 | 1,50 s | 1,51 s | 1,3 ms |
| | 80 | 53,09 | 1,50 s | 1,54 s | 1,0 ms |
| | 320 | 211,1 | 1,50 s | 1,65 s | 1,0 ms |
| | 1.280 | 824,2 | 1,51 s | 1,90 s | 1,0 ms |

- **Teto do GIL:** um processo satura em ~5,6 turnos/s usando ~1,3 dos 3 núcleos (82 s de CPU em 64 s).
- **Um processo por núcleo:** 3,1× a vazão nos mesmos 3 núcleos (17,4 contra 5,6 turnos/s), e a CPU
  por turno cai de ~225 para ~148 ms, porque some a disputa pelo GIL.
- **Piso:** o loop mínimo gasta ~1 ms de CPU por turno e não forma fila até 1.280 conversas
  simultâneas, onde ainda usa menos de 1 núcleo.
- **Histórico longo custa mais:** com c10, sessões longas (~100 turnos) gastaram 241 ms por turno;
  sessões novas, 198 ms, mesmo com 2 chamadas ao modelo por turno (a sessão nova dispara uma
  chamada auxiliar de título).
- **Chamadas auxiliares:** de 1,1 a 1,4 chamadas ao modelo por turno nas sessões reaproveitadas
  (revisão em segundo plano), 2,0 nas sessões novas.
- **Memória:** Hermes com 1 processo e 30 perfis, 393 MB anônimos depois da primeira rodada e 583 MB
  depois de todas. Com 3 processos, 451 a 458 MB cada. Floor: 23,6 MB com 30 conversas e 565 MB com
  1.280 conversas longas, que ficam inteiras em memória.
- **Repouso:** Hermes com 30 perfis servidos gasta 1,27 s de CPU por minuto. Floor: 0.

## Onde o Hermes gasta o GIL (py-spy `--gil`, c20)

Inclusivo, em fração das amostras com o GIL:

| Item | Fração |
| --- | --- |
| Reler a conversa inteira do SQLite (`read_conversation`, `get_messages_as_conversation`) | 14,2% |
| Carregar o transcript no gateway (`load_transcript`) | 7,8% |
| Admissão da sessão (`SessionAuthority._drain`, `execute_admission`) | 9,6% |
| Montar o pedido (`assemble_api_request`) | 7,6% |
| Estimar tokens de todas as mensagens (`estimate_messages_tokens_rough`) | 5,2% |
| Log em arquivo (`_ProfileRoutingFileHandler`, `QueueListener`) | 5,2% |
| Copiar a árvore de config (`_copy_config_tree`) | 4,6% |
| A chamada ao modelo com streaming (`_StreamingCall`) | 4,1% |
| Revisão em segundo plano (chamada auxiliar) | 3,7% |

A chamada ao modelo em si é só 4% do GIL. A maior parte é reler e reprocessar estado que não mudou,
e esse custo cresce com o tamanho da conversa.

## Limites destas medições

- Uma chamada ao modelo por turno, sem ferramentas. Turnos com ferramentas somam iterações ao loop.
- O floor não faz o que o Hermes faz além do caminho mínimo. Um loop real em Go custaria mais que 1 ms
  (estimativa no estudo).
- 3 núcleos, uma rodada por configuração, sem intercalar A/B. As diferenças medidas (3× e 150×) estão
  muito acima do ruído, mas os números finos (±10%) não.
- O perfil com `--gil` teve 2.658 amostras e 562 erros de leitura. Serve para ordenar os itens, não
  para medir cada um com precisão.

## Reproduzir

```
cd bench/loop
(cd mock && go build -o ../mockbin .) && (cd loadgen && go build -o ../loadgenbin .) && (cd floor && go build -o ../floorbin .)
docker build -f bench/loop/Dockerfile.bench -t hermes-wingtip:bench .      # da raiz do repositório
taskset -c 0 ./mockbin 9101 1500 &
../gen_home.sh /tmp/h1 30 && chmod -R 777 /tmp/h1
docker run -d --name h1 --cpuset-cpus 1-3 -v /tmp/h1:/opt/data -p 9111:8642 hermes-wingtip:bench gateway run --no-supervise
./run.sh hermes1p 9111 30 20 60 h1
taskset -c 1-3 ./floorbin 9131 30 http://127.0.0.1:9101/v1/chat/completions /tmp/floor.db 30385 &
PIDS=$(pgrep -f 'floorbin 9131') ./run.sh floor 9131 30 320 60 x
```

