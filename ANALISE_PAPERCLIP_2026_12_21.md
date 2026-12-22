# Análise Paperclip → AIOS (single-agent + multi-agent) — 2026-12-21

Alvo: `paperclipai/paperclip` @ `1b145bff` (MIT, clone em `/home/pixor/paperclip-re` — `/tmp` lotou no clone inicial, movido p/ home).
Método: REA roteado p/ source-repo completo → ferramentas normais de repo (skill `reverse-engineer-anything` manda não rodar REA binário neste caso). Evidência = README/docs/schema/serviços do Paperclip × grep/leitura do AIOS (graphify + arquivos citados). Nenhuma afirmação de runtime observada — só código/docs lidos.

## TL;DR

- Paperclip **não é framework de agente**: é control plane (Node+React+Postgres) que orquestra agentes externos (Claude Code, Codex, OpenClaw, HTTP…) como "funcionários" de empresas. AIOS inverte: agente roda in-process (`aios/core/agent.py:AgentRuntime`, `autonomous_agent.py:AutonomousAgent`). Logo: **nada do runtime deles se porta; mecanismos de governança/coordenação, sim**.
- AIOS já tem **mais paralelo do que parece**: `OrgGoal(parent_id)` + `Mission`/`MissionTask` (`aios/governance/mission.py`), `SharedTask` com claim atômico por UPDATE condicional (`aios/core/shared_task_work.py:203`), `PendingAction` rico (requester/fingerprint/risk/evidence, `aios/db/models.py:474`), `wakeup_agent` com coalesce 30s (`aios/core/scheduler.py:279`), rotinas fail-closed (`aios/core/routine_enforcement.py`), presets de time + hire com evidência computada (`aios/core/team_presets.py:494`), credencial escopada fail-closed (`aios/core/credential_scope.py`), skill lifecycle draft→published (`aios/governance/skill_lifecycle.py`).
- Gaps reais (não-conceito, são de **enforcement/UX de runtime**): (1) run que termina em plano/vazio sem agir e ninguém re-acorda; (2) comentário/progresso durável não é invariante; (3) coalesce de wakeup em memória (morre no deploy); (4) goal ancestry não injeta no instruction da tarefa; (5) `Budget.block_on_exceed` existe mas enforcement é "informativo, nunca bloqueia" (`aios/core/limits.py:288`) e `check_org_limits` declara explicitamente não-atômicos entre runs paralelos; (6) sem review-stage entre agentes (executor ≠ revisor imposto pelo runtime); (7) sem `reports_to` por agente ( só `Team.manager_agent_id` singleton).
- **Não copiar a sprawl**: 377 tabelas (`packages/db/src/schema`), 1575 arquivos em `server/src/services`, 1643 `.tsx` em `ui/src`. Copiar 6 mecanismos abaixo, não o monorepo.
- Decisão vigente intocada: AIOS segue **1 agente só por padrão** (Orchestrator executa skill; Prospector/SDR arquivados intencional — `pendingwork.md`). Itens multi-agent valem quando o owner ligar times; nada disto desarquiva agente.

## O que o Paperclip é (observado)

- Frase deles: "If OpenClaw is an employee, Paperclip is the company." Quatro pilares: task manager de agentes, org chart, "training" (Skill Studio/evals), Agentic OS (README §pillars).
- Conceitos centrais (`docs/start/core-concepts.md`): **Company** (goal+budget+org) → **Agent** (adapter+role+`reportsTo`+budget, árvore estrita 1 manager) → **Issue** (unidade de trabalho, hierarquia `parentId`, `goalId`, lifecycle `backlog→todo→in_progress→in_review→done/blocked`, checkout atômico) → **Heartbeat** (acorda por schedule/atribuição/menção/manual/aprovação; protocolo de 8 passos em `docs/guides/agent-developer/heartbeat-protocol.md`) → **Governance** (approvals de hire/estratégia CEO + execution policies).
- Execução: fila de wakeup em DB com coalescing, budget-check, injeção de secrets/skills, invocação de adapter (`server/src/services/heartbeat/*`, ~60 arquivos só aí). Adapter é externo: "the control plane doesn't run agents" (`docs/start/what-is-paperclip.md:35`).
- Números honestos: budget conta **só dólar faturado** (`billed_cents`); uso em subscription entra $0 e **nunca move o budget** — só o reserve-per-run e hard-stop de outro escopo param agente subscription (`docs/guides/board-operator/costs-and-budgets.md:8-40`). AIOS (BYOK/metered + teto de tokens em `aios/config.py:PLANS`) é mais estrito que isso; não importar essa semântica.

## Mapa mecanismo × AIOS

| Mecanismo Paperclip | AIOS hoje | Veredito |
|---|---|---|
| Heartbeat protocol (inbox ordenada: in_progress→todo, skip blocked, checkout, contexto dos ancestrais) | `proactive_event_job` acorda agente com instruction (`aios/tasks/jobs.py:1689`); sem disciplina de inbox/checkout p/ conversa (só `SharedTask` tem claim) | **Parcial — aplicar disciplina** (single-agent) |
| Checkout atômico + execution lock (`checkoutRunId`/`executionLockedAt`, `issues.ts:59-62`), 409 nunca retry | `SharedTask`: UPDATE condicional `status=ready→in_progress`, `rowcount!=1` = já reivindicada (`shared_task_work.py:233`) — equivalente no dispatch; `SwarmTask` sem lock separado | **Já tem no caminho principal**; falta lock/run-id p/ detectar run stale |
| Liveness: `plan_only`/`empty_response` re-acorda limitado (`continuationAttempt`), esgota → comentário de auditoria (`heartbeat-protocol.md:117-128`) | `is_failed_run` existe (`agent.py:57`); término silencioso em plano/vazio não re-agenda (sintoma já visto: summary se perde — `pendingwork.md:129`) | **Não tem — P0 single-agent** |
| Comment-required backstop: run sem comentário → retry wake 1× → `retry_exhausted` registrado (`docs/guides/execution-policy.md:152`) | Sem invariante equivalente no `proactive_event_job` | **Não tem — P0 barato** |
| Wakeup queue DB + coalesce | Coalesce 30s em dict de módulo (`scheduler.py:276`) — perde no restart, 1 processo só vê o seu | **Parcial frágil — persistir** |
| Routines: cron/webhook/API → cria Issue; `concurrencyPolicy` (coalesce/skip/always) + `catchUpPolicy` (skip_missed/enqueue_missed_with_cap); agente só cria p/ si (`docs/api/routines.md`) | `AutomationTrigger` cron com claim por UPDATE (anti double-fire ✅, `cron_scheduler.py:55`), webhook path existe; sem política coalesce/catch-up configurável por rotina; rotinas internas ARQ hardcoded | **Parcial — adicionar políticas** |
| Execution policy: stages review→approval impostos pelo runtime; executor não pode ser revisor; `changes_requested` volta ao mesmo stage; decisão exige comment junto do PATCH (`execution-policy.md`) | `PendingAction` = aprovação humana de tool-call; sem review entre agentes de entregável | **Não tem — P0 multi-agent** (maior ideia deles) |
| Approvals hire/CEO-strategy; resolução acorda o solicitante (`PAPERCLIP_APPROVAL_ID`, heartbeat step 2) | Hire proposal c/ evidência (`team_presets.py:494`); dispatch pós-aprovação existe p/ routine side-effect (`aios/api/approvals.py:195`); wake genérico do agente com contexto da tarefa vinculada não evidenciado | **Parcial — fechar o loop** |
| Org chart árvore estrita (`agents.reports_to` FK, 1 manager exceto CEO) | `Team.manager_agent_id` + `orchestrator_agent_id` (singleton por time); `Agent` sem `reports_to` | **Não tem — P1, aditivo** |
| Goal ancestry: issue carrega `parentId+goalId`; agente lê ancestrais ao acordar | `OrgGoal.parent_id`, `Mission.goal_id`, `SharedTask.mission_id` existem; `render_instruction` não injeta goal/mission (só `attribution` no trace, `shared_task_work.py:269`) | **Estrutura tem, injeção não — P0 barato** |
| Budget por company/agent/project (todos devem passar), warn% default 80, hard-stop pausa escopo + incident + approval de resume, **reservation per run** (hold pré-run), `unpricedUsagePolicy=block` | `PLANS` org-level hard gate tokens/custo/msg (`limits.py:155`); `Budget` escopado existe mas "nunca bloqueia" (`limits.py:288`); sem reservation — docstring admite corrida entre runs (`limits.py:155-165`) | **Parcial — P0 multi-agent (reservation) + honrar block_on_exceed** |
| Skills: runtime injection, Skill Studio (testa com input salvo, version history + restore) | `Skill` sem tabela de versão (só `AgentVersion`); lifecycle draft→testing→approved→published; `EvalRun` existe (`models.py:647`) | **Parcial — snapshot na publicação** |
| Company portability: pacote markdown (`COMPANY.md/AGENT.md/SKILL.md/.paperclip.yaml`), preview, colisão rename/skip, import **pausa** agentes/rotinas por default, fidelity report do que ficou de fora | `team_presets` (código) + `org_pack` (config→org, "not a downloadable bundle", `aios/core/org_pack.py:3`) | **Parcial — pacote exportável é o gap** |
| BYO agents/adapters (process/HTTP/plugin), API keys por agente, run JWT curto | Tudo in-process; `agent_type` é papel (manager/sdr…), não harness | **Não tem — decisão estratégica, não P0** |
| Connections: Allowed/Ask first/Off por conexão×agente; responsible-user (agente compartilhado age como o humano que dirigiu) | `CredentialScope` agente/tool/team fail-closed ✅; sem modo Ask-first por ação nem responsible-user | **Núcleo tem — UX por ação é P2** |
| Private tasks/projects (privacidade herda p/ filhos) | Org-scope+RLS; sem visibilidade por tarefa | **Não tem — P2/skip** |
| Watchdogs/self-healing: recovery de runs, attention-exhausted, live-recovery | `mission_tick` CAS lease, `DeadLetter`, `owner_escalation_job`, workflow lease | **Tem motor; falta varredura de tarefa stale** |
| Ready-made teams (catálogo instalável, runtime escolhido na instalação) | `install_team_preset` instala N+manager ✅ | **Equivalente** |
| Databases & Records (experimental) | CRM/deals/BR já são records tipados | **Skip** |

## Aplicação single-agent (setup atual AIOS — 1 agente)

Ordem ponytail (menor diff primeiro, tudo dentro do que já existe):

1. **Liveness + comment-required no `proactive_event_job`** (P0): classificar fim do run (`done|plan_only|empty_response|failed|blocked`). `plan_only`/`empty` com `attempt<2` → re-enfileira o mesmo evento com instrução "execute, não planeje". Esgotou → `PendingAction`/notificação owner (Needs you), nunca silêncio. Sem tabela nova: `attempt` no payload do job. Espelha `heartbeat-protocol.md:117` + `execution-policy.md:152` com ~1 função.
2. **Goal ancestry no `render_instruction`** (P0): prepend `Mission.objective` + cadeia `OrgGoal` (title/target) quando `task.mission_id` existe. Estrutura já está no banco; hoje o agente de tarefa compartilhada não vê o porquê. A promessa central do Paperclip ("o agente sempre sabe o que fazer e por quê") aqui custa um SELECT.
3. **Wakeup coalesce persistente** (P0): trocar dict `_pending_wakeups` por linha em tabela existente/queue ARQ com `coalesce_key+available_at` (upsert). Mata a perda no deploy e o multi-worker cego. Manter janela 30s default.
4. **`request_confirmation` estruturado p/ plano** (P1): quando o agente precisa de OK antes de executar plano longo, criar `PendingAction` com `action_type=plan_approval`, `evidence={plan_revision_hash}` — aprovar hash velho não vale (bound-to-revision do Paperclip). Reusa approvals atuais; só falta o vínculo com revisão do plano.
5. **Rotina com dono e histórico visível** (P1): `AutomationTrigger` já tem cron+webhook; adicionar `concurrency_policy` (`skip_if_active` default = comportamento atual do claim) + `catch_up_policy` (`skip_missed` default) e expor runs como conversa/tarefa do agente em vez de só `WorkflowRun`. Agente criando rotina só p/ si = regra de API, 5 linhas.
6. **Disciplina de inbox no prompt de wake** (P1, grátis): instruction do `proactive_event_job` passa a mandar: continuar `in_progress` primeiro, pular `blocked` sem ser o desbloqueador, deixar próximo passo antes de sair. É texto no template, não código novo.

Não aplicar single-agent: org chart, hire, review-stage entre agentes, BYO adapter — sem segundo agente, são cerimônia.

## Aplicação multi-agent (quando owner ligar times)

1. **Execution policy review/approval em `SharedTask`/`MissionTask`** (P0 multi): campo JSON `execution_policy={stages:[{type:review|approval, participant:{agent_id|user_id}}]}` + interceptar transição p/ `done`: com stage pendente, status vira `in_review`, `assignee=participante` (≠ executor), decisão exige comentário = `outcome_evidence`/nota na tarefa; `changes_requested` volta ao executor e re-entra no **mesmo** stage. Runtime-enforced, não prompt (`execution-policy.md:282`). Reusa `PendingAction` p/ stage `approval` com humano.
2. **Budget enforcement de verdade** (P0 multi): (a) honrar `block_on_exceed` quando true (hoje é flag morta no caminho de bloqueio — alerta em `limits.py:300`); (b) reservation: antes do run, hold = custo estimado da sessão (ou % fixo do teto) somado a `spent` na checagem; libera no `track_usage`. Fecha a corrida admitida em `limits.py:155`. Manter semântica AIOS (tokens+custo), **não** a dólares-only deles.
3. **Wake pós-aprovação com contexto** (P1): aprovar/rejeitar `PendingAction` vinculado a tarefa/agente enfileira `proactive_event_job` com `{approval_id, outcome, task_id}` e instruction "feche a tarefa se resolvida, senão comente por que segue aberta" (heartbeat step 2). Hoje só routine side-effect tem dispatch.
4. **`Agent.reports_to`** (P1, aditivo): FK nullable + guard anti-ciclo na API; `NULL` = raiz do time/org. Habilita escalação ao manager real (hoje `Team.manager_agent_id` é 1 nível só) e delegação CEO→CTO→IC **sem** trocar o roteamentoflat atual (`supervisor|round_robin|broadcast|hierarchical`, `orchestrator.py:737`).
5. **Watchdog de tarefa stale** (P1): cron 5min — `SharedTask`/`MissionTask` em `in_progress` além do timeout (reusar `deadline`/`SwarmTask.task_timeout_seconds`) → `blocked` + owner notification (padrão já usado em `no_agent`/`no_grant`). Cobre worker morto entre claim e fim.
6. **Skill versionada** (P1): snapshot `content+status` em tabela `skill_versions` na transição p/ `published` (espelha `AgentVersion`); restore = copiar de volta. Skill Studio completo (UI de teste) é P2 — `EvalRun` já dá o motor.
7. **Pacote de time exportável** (P2): sidebar de `team_presets`/`org_pack` → pasta markdown `TEAM.md + agents/*.md + skills/*.md`, import com preview/colisão e **tudo pausado até ativar**. Valor: onboarding/versionamento em git. Sem segredo no pacote (regra deles, certa).
8. **Adapter HTTP externo (BYO)** (P2 estratégico): `agent_type=external_http` onde run = POST {instruction, task_id} → callback/result endpoint. Só faz sentido se a tese virar "orquestrar Claude Code/Codex do cliente". Curto-circuita todo o resto? Não: heartbeat/checkout/budget continuam do lado AIOS. Decisão de produto do owner, não técnica.

## NÃO copiar

- Monorepo TS/React, 377 tabelas, plugin system out-of-process, sandbox providers (e2b/Modal/Daytona…), desktop app, tarefas privadas por membro, Databases & Records experimental.
- Árvore estrita como obrigação (todo agente **precisa** de manager exceto CEO): AIOS teams são roster plano + supervisor; `reports_to` entra como metadado de escalação, não como camisa-de-força.
- Budget dollars-only/subscription-$0 e "acima de 80% o agente foca no crítico" via texto de skill: nosso gate de plano já é mais duro; guidance por prompt é o que o execution-policy deles mesmo condena.
- Hire autônomo sem OK: aqui hire já tem evidência computada sem números inventados (`team_presets.py:494`) — melhor que a proposta deles. Manter.
- `AIOS_INTERNAL_MODE` (bypass de plano) continua decisão separada — nada desta análise muda isso (ver `pendingwork.md:29`).

## Riscos abertos (não verificado)

- Custo de manutenção se execution-policy + reports_to entrarem antes de times reais existirem: risco de virar cerimônia. Gate: só implementar multi-agent quando preset de time for vendido/ligado p/ cliente real.
- `render_instruction` hoje pode já receber goal via `business_context` em outros caminhos (chat) — o gap confirmado é só no caminho `SharedTask`. Não generalizar sem reler os demais callers.
- Claim de `SwarmTask` (não `SharedTask`) não foi auditado p/ corrida — fora do caminho principal de missão.

## Evidência (paths)

Paperclip: `README.md:98-344`, `docs/start/core-concepts.md`, `docs/guides/agent-developer/heartbeat-protocol.md`, `docs/guides/board-operator/costs-and-budgets.md`, `docs/guides/board-operator/delegation.md`, `docs/guides/execution-policy.md`, `docs/api/routines.md`, `docs/guides/board-operator/importing-and-exporting.md`, `packages/db/src/schema/agents.ts`, `packages/db/src/schema/issues.ts:59`, `LICENSE` (MIT).
AIOS: `aios/config.py:367` (PLANS), `aios/core/limits.py:155,288,583`, `aios/core/scheduler.py:279`, `aios/core/orchestrator.py:737`, `aios/core/shared_task_work.py:203,269`, `aios/governance/mission.py:188,216`, `aios/governance/ocp.py:127,159`, `aios/core/cron_scheduler.py:55`, `aios/core/routine_enforcement.py`, `aios/api/approvals.py:195`, `aios/core/team_presets.py:494`, `aios/core/org_pack.py:3`, `aios/core/credential_scope.py:8`, `aios/db/models.py:127,174,474,517,567,647,1136,1349`.
