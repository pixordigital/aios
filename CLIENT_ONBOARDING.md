# Client Onboarding — Managed AIOS Service

This checklist is for the current managed-service offer. AIOS is operated by
Pixor on shared infrastructure with a separate organization for each client.
Clients do not need to provide a VPS, SSH access, or Stripe credentials. The
client creates and pays for their OpenRouter account, then securely provides its
API key so Pixor can configure it for the client's organization.

## Before the Setup Call

- [ ] Confirm the use case fits the signed tier and record what success looks
  like. Do not promise sales, lead, or meeting results.
- [ ] Agree the setup fee, monthly fee, included adjustment hours, and any
  prospecting batch limits in the contract.
- [ ] Complete the managed-service contract and Anexo I with the client before
  go-live. The current draft needs legal review before it is used for signing.
- [ ] Client creates an OpenRouter account and sets a spend cap. Have the client
  enter the key through the agreed secure setup process; do not put it in chat,
  a ticket, source control, or a command argument.
- [ ] Collect the client's WhatsApp number and confirm they accept the
  non-official Evolution/Baileys channel and number-ban risk in the contract.
- [ ] Collect the client's contact email and create/invite their dashboard user
  using the existing account access process. The provisioning script only links
  an existing user; it does not create one.

## Provision the Organization

Run the provisioner from the app container or deployment environment. Use the
technical plan matching the signed tier (`starter` for Essencial, `pro` for
Completo). Without `--apply` the command only prints a dry run. Read the key
without echoing it and pass only the environment variable's name to the script:

```bash
read -rsp 'OpenRouter key: ' BYOK_KEY; export BYOK_KEY; echo
python scripts/provision_managed_org.py --slug CLIENT_SLUG --name 'Client Name' \
  --plan starter --owner-email owner@client.com --byok-env BYOK_KEY
# Review the DRY_RUN line, then repeat with --apply:
python scripts/provision_managed_org.py --slug CLIENT_SLUG --name 'Client Name' \
  --plan starter --owner-email owner@client.com --byok-env BYOK_KEY --apply
unset BYOK_KEY
```

Use a unique slug. The script is idempotent and stores the key as an encrypted
organization secret. Run this in a private deployment terminal, and clear the
variable after provisioning.

## Configure and Verify Before Go-Live

- [ ] Confirm the organization is active, has the correct plan, and the client
  user can only access the client's organization.
- [ ] Confirm the actual plan ceiling is active through
  `aios/config.py:PLANS` and `aios/core/limits.py:check_org_limits`.
- [ ] Connect the client's Evolution instance and verify the WhatsApp session
  using the QR flow. Do not promise a working channel before it is connected.
- [ ] Configure the agreed agent, prompt, knowledge, and channel. Keep routine
  low-risk work autonomous; require human approval for consequential external
  actions according to the action policy and configured autonomy level.
- [ ] Exercise the client journey in the dashboard and confirm the agent
  responds in the intended channel. Confirm an approval-required action remains
  pending until a human decides it.
- [ ] Verify backup and restore steps for the deployment before launch.
- [ ] Give the client their dashboard access through the normal secure account
  flow. Never send master keys or shared infrastructure credentials.
- [ ] Record go-live date, support contact, agreed response window, and the
  monthly reporting date.

## Monthly Operation

- [ ] Share a report covering conversations, leads, meetings, and client LLM
  spend where those metrics apply to the tier.
- [ ] Review included adjustment hours and obtain written approval before
  starting out-of-scope work or extra prospecting batches.
- [ ] Review channel health, failed jobs, usage ceilings, and backup status.

For tier scope, prices, service boundaries, and real plan limits, use
[`docs/MANAGED_SERVICE.md`](docs/MANAGED_SERVICE.md). Self-service Stripe
checkout is disabled by default and is not part of this managed onboarding.
