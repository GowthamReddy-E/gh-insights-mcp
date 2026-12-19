---
applyTo: "tests/**"
---
# Test rules

- Mock GitHub with `respx`; never call the real API. Use `call()` / `call_error()` from
  `tests/conftest.py`, which go through a real MCP client.
- For write tools, assert the request body (`json.loads(route.calls[-1].request.content)`).
- Every tool needs at least one test: a detailed one, or a row in `tests/test_smoke.py::CASES`.
