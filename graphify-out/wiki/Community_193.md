# Community 193

> 20 nodes · cohesion 0.14

## Key Concepts

- **count_tokens()** (13 connections) — `aios/core/tokenizer.py`
- **tokenizer.py** (9 connections) — `aios/core/tokenizer.py`
- **ContextCompressor** (5 connections) — `aios/core/compression.py`
- **count_message_tokens()** (5 connections) — `aios/core/tokenizer.py`
- **count_messages_tokens()** (5 connections) — `aios/core/tokenizer.py`
- **compression.py** (5 connections) — `aios/core/compression.py`
- **.compress_and_fit()** (4 connections) — `aios/core/compression.py`
- **._summarize_messages()** (3 connections) — `aios/core/compression.py`
- **truncate_context()** (3 connections) — `aios/core/tokenizer.py`
- **_load_tiktoken()** (2 connections) — `aios/core/tokenizer.py`
- **.__init__()** (1 connections) — `aios/core/compression.py`
- **Context compression — summarize oldest messages instead of dropping them. When…** (1 connections) — `aios/core/compression.py`
- **Summarize oldest messages to fit within token budget.** (1 connections) — `aios/core/compression.py`
- **Compress oldest messages to fit token budget. Keeps system prompt + recent…** (1 connections) — `aios/core/compression.py`
- **Use LLM to summarize a block of messages.** (1 connections) — `aios/core/compression.py`
- **Token counting for context budget management. Tries tiktoken first, falls back…** (1 connections) — `aios/core/tokenizer.py`
- **Count tokens in text. Accurate if tiktoken installed, estimate otherwise.** (1 connections) — `aios/core/tokenizer.py`
- **Count tokens in a single message dict, including role overhead.** (1 connections) — `aios/core/tokenizer.py`
- **Count tokens across a message list.** (1 connections) — `aios/core/tokenizer.py`
- **Truncate message list to fit within max_tokens budget. Keeps system prompt and…** (1 connections) — `aios/core/tokenizer.py`

## Relationships

- [Community 354](Community_354.md) (3 shared connections)
- [Community 338](Community_338.md) (2 shared connections)
- [Community 355](Community_355.md) (2 shared connections)
- [Community 226](Community_226.md) (2 shared connections)
- [Community 4](Community_4.md) (1 shared connections)
- [Community 497](Community_497.md) (1 shared connections)
- [Community 75](Community_75.md) (1 shared connections)

## Source Files

- `aios/core/compression.py`
- `aios/core/tokenizer.py`

## Audit Trail

- EXTRACTED: 38 (100%)
- INFERRED: 0 (0%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*