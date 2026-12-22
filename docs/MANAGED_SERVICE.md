# Managed Service — AIOS

Decisão (2026-12-20): AIOS opera como **solução gerenciada** para os primeiros clientes
não-técnicos. Eu opero infra, upgrades, monitoramento e ajustes; o cliente recebe o
serviço funcionando (agentes, canal WhatsApp, dashboard "Painel da Empresa", relatório
mensal). **Código intocado** — o caminho self-service permanece aberto (PLANS/free plan,
Stripe settings vazias, `CLIENT_ONBOARDING.md`): um pivot futuro troca docs/precificação,
não re-arquiteta.

## Modelo comercial

Três componentes, cada um reajustável sozinho:

1. **Setup (único)** — configuração de agentes/persona/ICP, conexão do número WhatsApp
   do cliente, canal, testes de go-live, sessão de treinamento no modo simples.
2. **Retainer mensal** — operação (atualizações, monitoramento, correção de falhas em
   horário comercial), horas de ajuste inclusas, relatório mensal.
3. **BYOK (Bring Your Own Key)** — o cliente paga o LLM (OpenRouter) direto na conta
   dele. A chave fica nos segredos da org (`aios/core/org_settings.py:resolve_api_key` →
   `aios/core/secrets.py:set_org_secret`, criptografado, nunca impresso). Teto de gasto
   via guardrail real do plano (`aios/config.py:PLANS` → `max_cost_brl`, aplicado por
   `aios/core/limits.py:check_org_limits`). Meu retainer carrega risco de uso zero.

Sem Stripe, sem self-serve funnel, sem white-label. Fatura mensal manual (Pix/boleto).

## Tiers e preços (decisão do owner; mercado BR gerenciado R$ 497–1.400/mês p/ escopo menor)

| | Essencial | Completo |
|---|---|---|
| Escopo | WhatsApp inbound + triage de suporte | Business OS completo: SDR WhatsApp + lead gen (base BR) + triage + Meet + ops |
| Setup | R$ 1.500 | R$ 3.500 (isenta trocar por case study + referências) |
| Meses 1–3 | R$ 1.800/mês | R$ 2.500/mês (1 batch de prospecção/mês) |
| Mês 4+ | R$ 2.200/mês | R$ 3.500/mês (2 batches/mês) |
| Horas de ajuste inclusas | 4h/mês | 8h/mês |
| Extras | R$ 150/h, R$ 300/batch | R$ 150/h, R$ 300–500/batch |
| Plano AIOS da org | starter (teto `max_cost_brl` R$ 100) | pro (teto R$ 800) |

Escada **na cláusula 4 do contrato** (promocional com data de fim), nunca renegociação
verbal. Mínimo de 3 meses; depois rolante com aviso de 30 dias. Reajuste anual por IPCA.

Break-even (custo meu a R$ 150/h, steady state): Completo ≈ 15h/mês ≈ R$ 2.350 →
nunca abaixo de R$ 2.400; Essencial ≈ 4–6h/mês ≈ R$ 1.200.

## Hosting — regra por cliente

- **Default: instância compartilhada, org separada** (RLS por org_id, segredos por org).
  Custo marginal por cliente ≈ R$ 0 de infra.
- **VPS dedicado só se o contrato exigir** isolamento: +R$ 700–900/mês.
  Nota de preço real (dez/2026): linha CX da Hetzner (€8,99/mês CX33) está indisponível
  p/ pedidos novos; o 8 GB ordenável é CPX32 €30,49 ≈ R$ 180/mês só de servidor —
  deploy/migração/monitoramento duplicam o meu trabalho, daí o prêmio.
- Instância compartilhada = falha compartilhada. Aceitável com 2 clientes; revisar em ~5.

## SLA honesto (verdade, não marketing)

- Esforço razoável; correção em até 48h úteis. **Sem garantia percentual de uptime**
  (não medimos formalmente; histórico real: disco cheio 2×, corrida de deploy,
  instância Evolution perdida 1×).
- WhatsApp via Evolution/Baileys (canal **não oficial**): tarifa Meta = R$ 0
  (API oficial cobra R$ 0,035/msg de serviço após 1.000 grátis e R$ 0,32 de marketing —
  tabela Meta out/2026), mas **existe risco de banimento do número**, fora do meu
  controle. Número é sempre do cliente; risco consta na cláusula 7 do contrato.
- Sem garantia de resultados comerciais (vendas/reuniões/leads).

## Onboarding de um cliente gerenciado

Pré-go-live (não pular):
1. Conta OpenRouter do cliente criada com ele na chamada (cartão + teto de recarga);
   chave lida de variável de ambiente e gravada nos segredos da org — nunca em arquivo.
2. Org criada com o plano do tier: `scripts/provision_managed_org.py --apply ...`
   (dry-run por default; idempotente; grava `plan` + chave BYOK criptografada +
   membership owner opcional).
3. Número WhatsApp do cliente conectado via Evolution (instância por org,
   `max_evolution_instances` do plano governa).
4. Guarda-corpos conferidos: teto `max_cost_brl` ativo no plano, `check_org_limits` ok.
5. Agentes configurados no modo pro por mim; cliente só vê o "Painel da Empresa"
   (modo simples) + sessão de treinamento.
6. Backup verificado: dump Supabase + caminho de restore de config testado ao menos 1×.
7. Contrato assinado **antes** do go-live, com Anexo I (escopo) preenchido.

Mensal: relatório (conversas, leads, reuniões, gasto LLM do cliente) + revisão de
horas vs. inclusas; extras orçados antes de executar.

## ESSANTO (late)

Fora do piloto. Verificado no site (dez/2026): empresa de produção de móveis sob misura
(Grupo Officina), sem WhatsApp visível e sem outbound aparente — não encaixa no escopo
Completo. Entra tarde, com escopo **Essencial** (triage de suporte + WhatsApp inbound),
se dados operacionais (número próprio, volume real) confirmarem uso. Mesma infra
compartilhada; nenhum código novo.

## Documentos

- Contrato (rascunho p/ revisão de advogado): `docs/contracts/MANAGED_SERVICE_CONTRACT_DRAFT.md`
- Provisionamento: `scripts/provision_managed_org.py`
- Onboarding genérico existente: `CLIENT_ONBOARDING.md`
- Limites reais por plano: `aios/config.py:PLANS`, `aios/core/limits.py:check_org_limits`
