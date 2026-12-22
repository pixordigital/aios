# CONTRATO DE PRESTAÇÃO DE SERVIÇOS — AGENTES DE IA GERENCIADOS (RASCUNHO)

> **RASCUNHO TÉCNICO — NÃO É ASSESSORIA JURÍDICA.** Revisar com advogado brasileiro
> (em especial cláusulas 7, 8 e 12) antes de assinar. Valores e escopo saem do
> `docs/MANAGED_SERVICE.md`; limites de uso referem-se aos valores **reais** do código
> (`aios/config.py:PLANS` + `aios/core/limits.py:check_org_limits`).

**1. Partes.** [RAZÃO SOCIAL DA PROVEDORA], CNPJ [•], ("Provedora") e [CLIENTE],
CNPJ/CPF [•] ("Cliente").

**2. Objeto.** Prestação contínua de serviços de configuração, operação e manutenção de
agentes de inteligência artificial na plataforma AIOS ("Serviço"). Este contrato **não**
licencia software: o Cliente recebe serviço gerenciado, sem acesso a código-fonte.

**3. Vigência.** Prazo mínimo de 3 (três) meses contados do go-live; após, renovação
automática mensal, rescisível por qualquer parte com aviso de 30 (trinta) dias.

**4. Contraprestação.** (a) Implantação: R$ [•], pagamento único de [•]% na assinatura e
o restante no go-live; (b) Mensalidade: R$ [•] nos meses 1–3 e R$ [•] a partir do mês 4
(preço promocional com término certo), faturada mensalmente, reajustável anualmente pelo
IPCA ou índice que o suceder. O escopo incluso é o do **Anexo I**; solicitações fora do
escopo são orçadas e só executadas após aprovação expressa do Cliente.

**5. Custos de terceiros (por conta do Cliente, fora da Mensalidade).** (a) Consumo de
modelos de linguagem (LLM) por chave própria do Cliente em provedor indicado pela
Provedora (ex.: OpenRouter), com teto de gasto configurável na plataforma;
(b) número de telefone/WhatsApp; (c) domínio, se houver. A Provedora não responde por
alterações de preço desses fornecedores.

**6. Nível de serviço.** Esforço razoável; correção de falhas em até 48h úteis após
comunicação; sem garantia de disponibilidade contínua; janelas de manutenção sem aviso
prévio fora do horário comercial. **Nenhum percentual de disponibilidade é garantido.**

**7. WhatsApp — ciência de risco.** O canal WhatsApp opera por infraestrutura não
oficial (não é a API oficial da Meta). Consequências: (a) não incidem tarifas da Meta;
(b) **existe risco de bloqueio/restrição do número pela Meta**, fora do controle da
Provedora. O Cliente declara ciência, autoriza a operação neste modelo e assume o risco
operacional do próprio número. A Provedora mantém plano de reconexão (nova instância/
número) como serviço extra orçado.

**8. Proteção de dados (LGPD, Lei nº 13.709/2018).** (a) O Cliente é Controlador e a
Provedora, Operadora; (b) bases legais: execução de contrato (art. 7º, V) e legítimo
interesse (art. 7º, IX); (c) subprocessadores autorizados desde já: hospedagem Hetzner
(União Europeia), provedores de LLM via OpenRouter (Estados Unidos) e Cloudflare —
implicando **transferência internacional de dados**, expressamente autorizada pelo
Cliente; (d) medidas técnicas e organizacionais razoáveis (segregação por organização,
segredos criptografados, controle de acesso); (e) dados do Cliente retidos durante a
vigência e por 30 dias após o término, quando são exportados e eliminados; (f) a
Provedora repassa solicitações de titulares ao Cliente em até 5 dias úteis e notifica
incidentes de segurança em até 72h; (g) a Provedora não utiliza dados do Cliente para
treinar modelos nem em benefício de outros clientes.

**9. Propriedade.** (a) Plataforma AIOS, seu motor, templates e know-how: exclusivos da
Provedora; (b) configurações, prompts personalizados e base de conhecimento criados para
o Cliente: do Cliente; (c) dados gerados no Serviço (conversas, leads, CRM): do Cliente,
exportáveis em formato legível ao término da vigência.

**10. Confidencialidade.** Mútua, vigente por 5 anos após a rescisão.

**11. Rescisão e inadimplência.** Inadimplência superior a 10 dias, após aviso, autoriza
a suspensão do Serviço até a regularização. A Implantação não é devolvida em caso de
rescisão pelo Cliente. Encerrada a vigência, o Cliente pode exportar seus dados por até
30 dias.

**12. Limitação de responsabilidade.** A responsabilidade total da Provedora limita-se
às mensalidades pagas nos 3 meses anteriores ao evento. **Não há garantia de resultados
comerciais** (vendas, reuniões agendadas, leads gerados ou taxa de conversão), nem de
que comunicações operadas por canal não oficial permaneçam disponíveis.

**13. Foro.** Comarca de [•]; lei brasileira.

Assinaturas: Provedora [•] — Cliente [•]. Data: [•].

---

## Anexo I — Escopo mensal incluso (preencher por tier)

### Tier Completo (default)
- Operação: atualizações, monitoramento, correção de falhas em horário comercial.
- Ajustes: 8h/mês de configuração de agentes/prompts/ICP (excedente: R$ 150/h).
- Prospecção: 1 batch/mês nos meses 1–3; 2 batches/mês a partir do mês 4
  (batch extra: R$ 300–500).
- Canais: WhatsApp (número do Cliente) + web; AIOS Meet incluso.
- Relatório mensal: conversas, leads, reuniões e gasto de LLM da conta do Cliente.
- Plano técnico da org: `pro` (teto de custo LLM `max_cost_brl` = R$ 800/mês conforme
  `aios/config.py:PLANS`).

### Tier Essencial
- Operação + 4h/mês de ajustes; triage de suporte no WhatsApp inbound; sem prospecção.
- Plano técnico da org: `starter` (teto `max_cost_brl` = R$ 100/mês).

### Extras (sempre orçados antes)
Hora adicional de operação/ajuste; batch extra de prospecção; reconexão de número
WhatsApp bloqueado; VPS dedicado (isolamento total de infra) mediante termo aditivo.
