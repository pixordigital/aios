# Meta Contract Testing

> 24 nodes · cohesion 0.14

## Key Concepts

- **test_meta_contract.py** (21 connections) — `tests/test_meta_contract.py`
- **_b()** (17 connections) — `tests/test_meta_contract.py`
- **_payload()** (4 connections) — `tests/test_meta_contract.py`
- **test_component_type_is_documented()** (3 connections) — `tests/test_meta_contract.py`
- **test_example_keys_are_stringified()** (3 connections) — `tests/test_meta_contract.py`
- **test_example_omitted_when_absent_not_null()** (3 connections) — `tests/test_meta_contract.py`
- **test_header_declares_text_format()** (3 connections) — `tests/test_meta_contract.py`
- **test_media_headers_are_not_emitted()** (3 connections) — `tests/test_meta_contract.py`
- **test_absent_header_omits_the_component_entirely()** (2 connections) — `tests/test_meta_contract.py`
- **test_builder_is_deterministic()** (2 connections) — `tests/test_meta_contract.py`
- **test_components_are_ordered_header_body_footer()** (2 connections) — `tests/test_meta_contract.py`
- **test_create_payload_fields_are_all_documented()** (2 connections) — `tests/test_meta_contract.py`
- **test_empty_body_yields_no_body_component()** (2 connections) — `tests/test_meta_contract.py`
- **test_example_is_param_index_to_list()** (2 connections) — `tests/test_meta_contract.py`
- **test_example_omitted_when_all_values_blank()** (2 connections) — `tests/test_meta_contract.py`
- **test_example_values_are_wrapped_in_a_list()** (2 connections) — `tests/test_meta_contract.py`
- **test_no_unexpected_keys_in_any_component()** (2 connections) — `tests/test_meta_contract.py`
- **test_payload_is_json_serialisable()** (2 connections) — `tests/test_meta_contract.py`
- **parametrize** (1 connections)
- **Contract tests: our Meta payload vs Meta's documented request schema. These do…** (1 connections) — `tests/test_meta_contract.py`
- **Media headers need a Resumable Upload asset handle; v1 is text-only. Silently…** (1 connections) — `tests/test_meta_contract.py`
- **A TEXT header must carry format=TEXT; Meta rejects it otherwise.** (1 connections) — `tests/test_meta_contract.py`
- **`"example": null` is a different request from an absent key.** (1 connections) — `tests/test_meta_contract.py`
- **pydantic/JSON can hand back int keys; Meta wants string param names.** (1 connections) — `tests/test_meta_contract.py`

## Relationships

- [Community 505](Community_505.md) (3 shared connections)
- [Community 71](Community_71.md) (1 shared connections)
- [Community 514](Community_514.md) (1 shared connections)

## Source Files

- `tests/test_meta_contract.py`

## Audit Trail

- EXTRACTED: 43 (98%)
- INFERRED: 1 (2%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*