# Providers

The models are named in `experiment.yaml`. A model is not downloaded or replaced automatically.

| Provider | Model | Interface | Use in this work |
|---|---|---|---|
| `mock` | None | None. No network call is made | Tests and demonstration |
| `ollama` | `qwen3.6:27b` | `/api/chat` on the local computer, with a JSON schema in `format` | Planned. No completed run |
| `openai` | `gpt-5.4-2026-03-05` | Responses API, with a JSON schema in `text.format` | Planned. Not run |

The addresses of models hosted by Ollama are refused. The OpenAI provider reads its key from the environment variable
`OPENAI_API_KEY`. The key is not written to any file.

Temperature is sent only to interfaces that accept it. A temperature of 0 does not guarantee that a response can be
repeated.

`verify-provider --synthetic-only` checks that the model is available. With `--synthetic-inference` it also sends one
synthetic case. Both should be completed before a run is frozen.

Documentation: [Ollama structured outputs](https://docs.ollama.com/capabilities/structured-outputs),
[Ollama chat interface](https://docs.ollama.com/api/chat),
[OpenAI structured outputs](https://developers.openai.com/api/docs/guides/structured-outputs).
