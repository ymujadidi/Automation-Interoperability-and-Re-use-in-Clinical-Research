"""Deterministic hashing.

Every assertion here is about *reproducibility*: the same input must hash identically
across processes and platforms, and a different input must not collide.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from ovg_crf_mapper.provenance.hashing import (
    canonical_json,
    hash_bytes,
    hash_file,
    hash_mapping,
    hash_text,
)


class TestCanonicalForm:
    def test_key_order_does_not_change_the_hash(self) -> None:
        assert hash_mapping({"a": 1, "b": 2}) == hash_mapping({"b": 2, "a": 1})

    def test_nested_key_order_does_not_change_the_hash(self) -> None:
        left = {"outer": {"x": [1, {"p": 1, "q": 2}], "y": 3}}
        right = {"outer": {"y": 3, "x": [1, {"q": 2, "p": 1}]}}
        assert hash_mapping(left) == hash_mapping(right)

    def test_set_order_does_not_change_the_hash(self) -> None:
        assert hash_mapping({"s": {"b", "a", "c"}}) == hash_mapping({"s": {"c", "a", "b"}})

    def test_list_order_does_change_the_hash(self) -> None:
        """Sequence order is data, not incidental."""
        assert hash_mapping({"xs": [1, 2]}) != hash_mapping({"xs": [2, 1]})

    def test_values_change_the_hash(self) -> None:
        assert hash_mapping({"a": 1}) != hash_mapping({"a": 2})

    def test_none_and_missing_are_distinguished(self) -> None:
        assert hash_mapping({"a": None}) != hash_mapping({})

    def test_canonical_json_has_no_incidental_whitespace(self) -> None:
        assert canonical_json({"b": 1, "a": 2}) == '{"a":2,"b":1}'

    def test_non_finite_floats_are_refused(self) -> None:
        """NaN is not equal to itself, so a record containing one is unverifiable."""
        with pytest.raises(ValueError, match="non-finite"):
            hash_mapping({"x": float("nan")})
        with pytest.raises(ValueError, match="non-finite"):
            hash_mapping({"x": float("inf")})


class TestStabilityAcrossProcesses:
    def test_hash_is_identical_in_a_fresh_interpreter(self) -> None:
        """Guards against any dependence on PYTHONHASHSEED or dict identity."""
        payload = {"z": [3, 1, 2], "a": {"k": "v"}, "s": ["x", "y"]}
        here = hash_mapping(payload)

        script = (
            "import sys; sys.path.insert(0, 'src');"
            "from ovg_crf_mapper.provenance.hashing import hash_mapping;"
            "print(hash_mapping({'z': [3, 1, 2], 'a': {'k': 'v'}, 's': ['x', 'y']}))"
        )
        completed = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            check=True,
            cwd=Path(__file__).resolve().parents[2],
        )
        assert completed.stdout.strip() == here


class TestFileHashing:
    def test_file_hash_matches_byte_hash(self, tmp_path: Path) -> None:
        target = tmp_path / "artefact.bin"
        payload = b"line one\r\nline two\n"
        target.write_bytes(payload)
        assert hash_file(target) == hash_bytes(payload)

    def test_line_endings_are_significant(self, tmp_path: Path) -> None:
        """A checksum must detect line-ending rewriting, not tolerate it.

        This is the failure mode DL-004 guards against in .gitattributes.
        """
        crlf = tmp_path / "crlf.csv"
        lf = tmp_path / "lf.csv"
        crlf.write_bytes(b"a,b\r\n1,2\r\n")
        lf.write_bytes(b"a,b\n1,2\n")
        assert hash_file(crlf) != hash_file(lf)

    def test_large_file_is_chunked_correctly(self, tmp_path: Path) -> None:
        target = tmp_path / "big.bin"
        payload = bytes(range(256)) * 8192  # 2 MiB, crossing the 1 MiB chunk boundary
        target.write_bytes(payload)
        assert hash_file(target) == hash_bytes(payload)

    def test_text_hash_is_utf8(self) -> None:
        assert hash_text("Pyrexia >37.5°C") == hash_bytes("Pyrexia >37.5°C".encode())


@pytest.mark.usefixtures("bound_model")
class TestContractHashing:
    def test_pydantic_models_hash_through_their_json_form(self) -> None:
        from tests.support import builders

        occurrence = builders.source_occurrence()
        assert hash_mapping(occurrence) == hash_mapping(occurrence.model_dump(mode="json"))

    def test_equal_contracts_hash_equally(self) -> None:
        from tests.support import builders

        assert hash_mapping(builders.source_occurrence()) == hash_mapping(
            builders.source_occurrence()
        )

    def test_differing_contracts_hash_differently(self) -> None:
        from tests.support import builders

        assert hash_mapping(builders.source_occurrence()) != hash_mapping(
            builders.source_occurrence(source_component_id="sc_weight")
        )
