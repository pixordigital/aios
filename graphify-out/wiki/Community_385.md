# Community 385

> 21 nodes · cohesion 0.13

## Key Concepts

- **_crawl_site()** (10 connections) — `aios/tools/br_enrich.py`
- **_get()** (8 connections) — `aios/tools/br_enrich.py`
- **_llm_extract_contacts()** (8 connections) — `aios/tools/br_enrich.py`
- **_page_text()** (8 connections) — `aios/tools/br_enrich.py`
- **map_site()** (7 connections) — `aios/tools/br_enrich.py`
- **.run()** (6 connections) — `aios/tools/br_enrich.py`
- **_origin_key()** (5 connections) — `aios/tools/br_enrich.py`
- **2026-12-21 ProspectCrawl Fases 1+2 (map + scrape limpo + extract LLM)** (4 connections) — `pendingwork.md`
- **WebExtractTool** (3 connections) — `aios/tools/br_enrich.py`
- **_enqueue()** (3 connections) — `aios/tools/br_enrich.py`
- **_llm_chat()** (3 connections) — `aios/tools/br_enrich.py`
- **_add()** (3 connections) — `aios/tools/br_enrich.py`
- **_norm_url()** (3 connections) — `aios/tools/br_enrich.py`
- **TestPageText** (2 connections) — `tests/test_br_enrich.py`
- **.test_strips_boilerplate_keeps_content()** (2 connections) — `tests/test_br_enrich.py`
- **AsyncClient** (1 connections)
- **Fetch one URL: manual redirects (<=3, SSRF-checked each hop), 256KB body cap.** (1 connections) — `aios/tools/br_enrich.py`
- **Readable page text (prospectcrawl scrape-lite): drop script/style/nav/…** (1 connections) — `aios/tools/br_enrich.py`
- **Enumerate same-origin URLs (Firecrawl /map equivalent): sitemap.xml (with one…** (1 connections) — `aios/tools/br_enrich.py`
- **Robots-respecting same-origin crawl: seeds + sitemap + keyworded homepage…** (1 connections) — `aios/tools/br_enrich.py`
- **LLM extraction over cleaned page text -> typed contact proposals with…** (1 connections) — `aios/tools/br_enrich.py`

## Relationships

- [Community 24](Community_24.md) (12 shared connections)
- [Community 398](Community_398.md) (3 shared connections)
- [Community 162](Community_162.md) (3 shared connections)
- [Community 247](Community_247.md) (3 shared connections)
- [Community 225](Community_225.md) (1 shared connections)
- [Community 122](Community_122.md) (1 shared connections)
- [Community 308](Community_308.md) (1 shared connections)
- [Community 615](Community_615.md) (1 shared connections)

## Source Files

- `aios/tools/br_enrich.py`
- `pendingwork.md`
- `tests/test_br_enrich.py`

## Audit Trail

- EXTRACTED: 44 (83%)
- INFERRED: 9 (17%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*