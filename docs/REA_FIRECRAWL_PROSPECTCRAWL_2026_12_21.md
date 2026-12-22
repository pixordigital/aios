# REA Firecrawl -> ProspectCrawl (AIOS) — estudo + blueprint

Data: 2026-12-21. Skill: reverse-engineer-anything (morluto/rea, 26.7K installs).
Método: `npx -y rea-agents@latest analyze-javascript-application apps/api --json`
sobre clone raso de github.com/firecrawl/firecrawl (HEAD no dia).

## Evidência REA

- Summary Evidence: `ev_55dc02c77b483214bcd314fcdec191638890c2464157c66816f6b194afff8c47`
- Parent (análise completa): `ev_630be1041bafdf349256a5a3c03b85210057c54c6`
  (bundle retido: ~/.cache/rea/evidence/ff3051b2e834b6ee7eea9384034c6eecd9b78040db31fd08333ab1f6cb543809.json, 136 MB)
- Estatísticas: 1.299 arquivos examinados, 459 relevantes, 448 JS parseados,
  591.677 nós AST, 3.687 findings; cobertura semântica parcial (unknowns explícitos — grafo incompleto não prova ausência).
- Limitações declaradas: relações dinâmicas desconhecidas; JS/HTML tratados como texto inerte (nada executado).

## Superfície do produto (apps/api, rotas v2 observadas)

- POST /search — busca web
- POST /scrape (+ GET /scrape/:jobId) — página única -> conteúdo limpo/markdown
- POST /batch/scrape (+ status/errors/cancel) — lote assíncrono
- POST /map — enumera URLs do domínio (rápido, sem scrape)
- POST /crawl (+ status, WS status, ongoing/active, errors, cancel, params-preview) — crawl completo assíncrono
- POST /parse (+ upload-url, upload/:id, formats) — parse de documento enviado
- GET /concurrency-check, /team/queue-status — cotas/fila
- Núcleo: `scraper/scrapeURL` (engines fetch/browser, transformers p/ markdown/HTML/texto, retry, robots check)
  + `scraper/WebScraper/crawler.ts` + `sitemap.ts`; jobs em fila com webhooks.

## O que o AIOS já tem hoje (aios/tools/br_enrich.py + tools)

| Capacidade Firecrawl | AIOS hoje | Gap |
|---|---|---|
| Crawl (robots, sitemap, seeds) | `_crawl_site`: robots-respecting, seeds por keywords, sitemap, ≤8 fetches, deadline 15s | sem controle de profundidade/limite; sem paths prioritários configuráveis por uso |
| Map (URLs do domínio) | parcial: descoberta de website por candidatos (`_discover_website_page`) | não enumera sitemap completo |
| Scrape -> markdown limpo | `http_get` (tool do agente) retorna HTML cru; crawl guarda html | sem readability/markdown p/ LLM |
| Extract estruturado (schema+LLM) | regex/JSON-LD (`_extract_page`, `_jsonld_people`) + deep-dive ad-hoc | sem extract tipado com evidência por fato |
| Search | tool `web_search` (nível agente) | ok p/ uso interno |
| Batch assíncrono c/ status | arq jobs chunked (`br_enrich_leads_job` 5/chamada + continuação) | ok (interno; sem API externa) |
| Render JS (browser engine) | nenhum no caminho do produto (httpx apenas) | sites SPA/JS-heavy voltam vazios |
| Validação de proveniência | `_site_matches` + `_apply_phone_validation` + gate `crm_update_deal` | **mais forte que o Firecrawl genérico** (nossa vantagem) |

## Blueprint: ProspectCrawl (nosso Firecrawl-lite de prospecção)

Princípio: NÃO copiar a API pública do Firecrawl. Construir serviço interno de
crawl/scrape/extract que alimenta o pipeline determinístico existente
(_record -> validated -> seed/deal). LLM nunca escreve contato direto (gate já existe).

### Fase 1 — Map + Scrape limpo (sem deps novas; bs4 já presente)
1. `map_site(website)`: lê sitemap.xml (+ índice, + refs do robots.txt) -> lista de URLs; fallback links da home.
2. Scrape limpo: `_crawl_site` passa a devolver também `text` (readability simples com bs4:
   remove script/style/nav/header/footer, colapsa whitespace) por página.
3. Crawl configurável: `max_pages` (default 8; deep-dive pode pedir até ~40) e keywords de path
   priorizadas (contato/sobre/equipe/time/vagas) — já há seeds; só parametrizar.

### Fase 2 — Extract estruturado + render sob demanda
4. Tool `web_extract(urls, schema)`: LLM extrai JSON tipado (contatos, pessoas/cargos, telefones)
   com `source_url` por fato -> fatos entram como contatos `source="site"` e só persistem
   após `_apply_phone_validation`/gate (mesma regra atual).
5. Render JS fallback: se httpx retornar corpo vazio/fino (< limiar de texto), buscar via
   browser headless (Playwright já sondado no ambiente p/ Meet) com deadline curto e cache.

### Fase 3 (opcional) — API/status
6. Se um dia houver cliente externo: endpoints /scrape /crawl /map com job id + poll,
   reusando o padrão arq chunked. Sem isso, interno basta.

### Riscos / cuidados
- Politeness: robots + rate limit por domínio + deadline global (lição do statement_timeout:
  nada de SELECT/fetch sem limite em base grande).
- Custo: render JS e extract LLM por página — só nos alvos do deep-dive ([SEM SITE]/[SEM FONE VALIDADO]).
- Anti-bloqueio: UA honesto atual; proxies stealth = fora de escopo (custo/ToS).
- Confiabilidade: manter _site_matches estrito; extract nunca vira contato sem passar pelo gate.

## Estimativa
- Fase 1: ~1-2 dias (código + testes). Fase 2: ~2-3 dias. Fase 3: só sob demanda.
- Veredito: SIM, dá p/ construir — ~70% do núcleo já existe; o trabalho novo é
  map completo + texto limpo + extract tipado + (opcional) render JS.
