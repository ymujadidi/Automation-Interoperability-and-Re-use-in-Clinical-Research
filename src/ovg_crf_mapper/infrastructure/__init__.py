"""Provider-specific adapters.

Everything that knows the name of a model family, an HTTP route or a vendor's request shape
lives here and nowhere else. The scientific contracts in
:mod:`ovg_crf_mapper.semantic_comparison` stay provider-neutral, and a test asserts that no
vendor is named in any of them.

An adapter's whole job is to satisfy
:class:`~ovg_crf_mapper.semantic_comparison.judgement.SemanticJudgementProvider`: take one
:class:`~ovg_crf_mapper.semantic_comparison.judgement.JudgementRequest`, return raw text, and
record honestly what it is running. It validates nothing — that is the pipeline's job — and it
repairs nothing.
"""
