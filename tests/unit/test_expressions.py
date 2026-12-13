"""Expression parsing, serialisation, and the syntax/semantics boundary."""

from __future__ import annotations

import pytest

from ovg_crf_mapper.contracts.enums import ExpressionParseStatus, SourcePlatform
from ovg_crf_mapper.expressions.ast import (
    Arithmetic,
    Comparison,
    ComparisonOp,
    FieldRef,
    LiteralValue,
    Logical,
    LogicalOp,
    NullTest,
    OpaqueCall,
    Unparsed,
    field_references,
    is_complete,
)
from ovg_crf_mapper.expressions.openclinica_parser import (
    parse_inline_condition,
    parse_openclinica_rule_expression,
)
from ovg_crf_mapper.expressions.parser_base import ExpressionKind, literal_from_text, tokenise
from ovg_crf_mapper.expressions.redcap_parser import parse_redcap_expression
from ovg_crf_mapper.expressions.semantics import (
    ApplicabilityPolicy,
    SemanticRole,
    interpret_applicability,
)
from ovg_crf_mapper.expressions.serializer import expression_digest, serialise


def redcap(text: str, kind: ExpressionKind = ExpressionKind.BRANCHING_LOGIC):
    parsed = parse_redcap_expression(text, kind=kind)
    assert parsed is not None
    return parsed


class TestRedcapBranchingLogic:
    def test_a_conjunction_of_comparisons(self) -> None:
        parsed = redcap('[confirm_id] <> "" and [confirm_id] = [participant_id]')
        assert parsed.parse_status is ExpressionParseStatus.PARSED
        assert parsed.referenced_fields == ("confirm_id", "participant_id")
        assert isinstance(parsed.parsed_ast, Logical)
        assert parsed.parsed_ast.op is LogicalOp.AND

    def test_an_emptiness_test_becomes_a_null_test(self) -> None:
        """'is this answered' must stay distinct from 'does this equal a value'."""
        parsed = redcap('[a] <> ""')
        assert isinstance(parsed.parsed_ast, NullTest)
        assert parsed.parsed_ast.negated is True

    def test_an_equality_to_empty_is_a_null_test_too(self) -> None:
        parsed = redcap("[a] = ''")
        assert isinstance(parsed.parsed_ast, NullTest)
        assert parsed.parsed_ast.negated is False

    @pytest.mark.parametrize(
        ("text", "op"),
        [
            ("[a] > 1", ComparisonOp.GT),
            ("[a] >= 1", ComparisonOp.GE),
            ("[a] < 1", ComparisonOp.LT),
            ("[a] <= 1", ComparisonOp.LE),
            ("[a] = 1", ComparisonOp.EQ),
            ("[a] <> 1", ComparisonOp.NE),
            ("[a] != 1", ComparisonOp.NE),
        ],
    )
    def test_every_comparison_operator(self, text: str, op: ComparisonOp) -> None:
        parsed = redcap(text)
        assert isinstance(parsed.parsed_ast, Comparison)
        assert parsed.parsed_ast.op is op

    def test_or_and_not(self) -> None:
        parsed = redcap("[a] = 1 or not [b] = 2")
        assert isinstance(parsed.parsed_ast, Logical)
        assert parsed.parsed_ast.op is LogicalOp.OR

    def test_parentheses_group_correctly(self) -> None:
        parsed = redcap("[a] = 1 or ([b] > 2 and [c] <= 3)")
        assert parsed.referenced_fields == ("a", "b", "c")
        assert serialise(parsed.parsed_ast) == "(([a] = 1) or (([b] > 2) and ([c] <= 3)))"

    def test_a_checkbox_choice_reference_is_kept(self) -> None:
        parsed = redcap("[chk(2)] = '1'")
        reference = parsed.parsed_ast.left
        assert isinstance(reference, FieldRef)
        assert reference.name == "chk"
        assert reference.choice_code == "2"

    def test_arithmetic_precedence(self) -> None:
        parsed = redcap("[a] + [b] * 2 > 3", kind=ExpressionKind.CALCULATION)
        comparison = parsed.parsed_ast
        assert isinstance(comparison, Comparison)
        assert isinstance(comparison.left, Arithmetic)
        assert serialise(comparison.left) == "([a] + ([b] * 2))"


class TestRedcapCalculations:
    def test_a_real_bmi_calculation(self) -> None:
        parsed = redcap(
            "round([weight_kg]/(([height_cm]/100)*([height_cm]/100)),1)",
            kind=ExpressionKind.CALCULATION,
        )
        assert parsed.referenced_fields == ("weight_kg", "height_cm")
        assert isinstance(parsed.parsed_ast, OpaqueCall)
        assert parsed.parsed_ast.name == "round"

    def test_an_uninterpreted_function_is_reported(self) -> None:
        parsed = redcap("datediff([a],[b],'y')", kind=ExpressionKind.CALCULATION)
        assert "uninterpreted_function" in {f.code for f in parsed.parse_findings}

    def test_an_opaque_call_does_not_make_a_tree_incomplete(self) -> None:
        """The call is represented faithfully; only its meaning is unknown."""
        parsed = redcap("round([a],1)", kind=ExpressionKind.CALCULATION)
        assert is_complete(parsed.parsed_ast)
        assert parsed.is_usable

    def test_nested_conditionals_keep_their_field_references(self) -> None:
        parsed = redcap(
            "if([sc_temp] = '', '', if([sc_temp] >= 38.0, 1, 0))",
            kind=ExpressionKind.CALCULATION,
        )
        assert parsed.referenced_fields == ("sc_temp",)


class TestParseFailureIsVisible:
    def test_an_absent_expression_is_not_a_failure(self) -> None:
        assert parse_redcap_expression(None, kind=ExpressionKind.BRANCHING_LOGIC) is None
        assert parse_redcap_expression("   ", kind=ExpressionKind.BRANCHING_LOGIC) is None

    def test_an_unclosed_parenthesis_is_partial_not_silent(self) -> None:
        parsed = redcap("([a] = 1")
        assert parsed.parse_status is ExpressionParseStatus.PARTIAL
        assert "unbalanced_parenthesis" in {f.code for f in parsed.parse_findings}

    def test_an_unterminated_string_is_reported(self) -> None:
        parsed = redcap("[a] = 'unclosed")
        assert "unterminated_string" in {f.code for f in parsed.parse_findings}

    def test_the_original_is_always_retained(self) -> None:
        parsed = redcap("[a] = 'unclosed")
        assert parsed.original_expression == "[a] = 'unclosed"

    def test_an_unparsed_fragment_makes_the_tree_incomplete(self) -> None:
        tree = Logical(
            op=LogicalOp.AND,
            operands=(
                Comparison(
                    op=ComparisonOp.EQ, left=FieldRef(name="a"), right=literal_from_text("1")
                ),
                Unparsed(raw="???", reason="test"),
            ),
        )
        assert is_complete(tree) is False


class TestLiterals:
    def test_a_quoted_number_stays_a_string(self) -> None:
        """Quoting is how a source distinguishes a code from a number."""
        literal = literal_from_text("'01'")
        assert literal.kind == "string"
        assert literal.value == "01"

    def test_an_unquoted_number_is_a_number(self) -> None:
        assert literal_from_text("38.5").kind == "number"

    def test_booleans_and_nulls(self) -> None:
        assert literal_from_text("true").value is True
        assert literal_from_text("null").kind == "null"

    def test_the_raw_text_is_always_kept(self) -> None:
        assert literal_from_text("'01'").raw == "'01'"


class TestTokeniser:
    def test_a_negative_number_is_not_an_operator(self) -> None:
        tokens, _ = tokenise("-5")
        assert len(tokens) == 1
        assert tokens[0].text == "-5"

    def test_subtraction_is_still_an_operator(self) -> None:
        tokens, _ = tokenise("[a] - 5")
        assert [t.text for t in tokens] == ["[a]", "-", "5"]

    def test_an_unrecognised_character_is_reported(self) -> None:
        _, findings = tokenise("[a] § 1")
        assert "unrecognised_character" in {f.code for f in findings}


class TestOpenClinica:
    def test_an_inline_condition_becomes_an_equality_on_a_code(self) -> None:
        parsed = parse_inline_condition(
            control_item="PYREXIA", control_value="1", raw="PYREXIA,1,message"
        )
        assert parsed.parse_status is ExpressionParseStatus.PARSED
        assert isinstance(parsed.parsed_ast, Comparison)
        right = parsed.parsed_ast.right
        assert isinstance(right, LiteralValue)
        assert right.kind == "string"  # a code, never a number

    def test_an_incomplete_cell_fails_rather_than_guessing(self) -> None:
        parsed = parse_inline_condition(control_item=None, control_value="1", raw="bad")
        assert parsed.parse_status is ExpressionParseStatus.PARSE_FAILED

    def test_the_single_equality_limit_is_recorded(self) -> None:
        parsed = parse_inline_condition(control_item="A", control_value="1", raw="A,1,m")
        assert "single_equality_only" in {f.code for f in parsed.parse_findings}

    def test_a_rule_expression_resolves_an_item_oid(self) -> None:
        parsed = parse_openclinica_rule_expression('SE_D.F_F.IG_G.I_PYREXIA eq "1"')
        assert parsed is not None
        assert parsed.referenced_fields == ("PYREXIA",)

    @pytest.mark.parametrize(
        ("operator", "op"),
        [
            ("eq", ComparisonOp.EQ),
            ("ne", ComparisonOp.NE),
            ("gt", ComparisonOp.GT),
            ("gte", ComparisonOp.GE),
            ("lt", ComparisonOp.LT),
            ("lte", ComparisonOp.LE),
        ],
    )
    def test_word_operators(self, operator: str, op: ComparisonOp) -> None:
        parsed = parse_openclinica_rule_expression(f'I_A {operator} "1"')
        assert isinstance(parsed.parsed_ast, Comparison)
        assert parsed.parsed_ast.op is op

    def test_an_unknown_operator_is_unparsed_not_guessed(self) -> None:
        parsed = parse_openclinica_rule_expression('I_A matches "1"')
        assert parsed.parse_status is ExpressionParseStatus.PARTIAL
        assert "unknown_operator" in {f.code for f in parsed.parse_findings}

    def test_parentheses_are_retained_not_mis_associated(self) -> None:
        parsed = parse_openclinica_rule_expression('(I_A eq "1") and I_B eq "2"')
        assert parsed.parse_status is ExpressionParseStatus.PARTIAL
        assert "unsupported_grouping" in {f.code for f in parsed.parse_findings}
        assert isinstance(parsed.parsed_ast, Unparsed)

    def test_mixed_conjunctions_are_ambiguous_and_reported(self) -> None:
        parsed = parse_openclinica_rule_expression('I_A eq "1" and I_B eq "2" or I_C eq "3"')
        assert "mixed_conjunctions" in {f.code for f in parsed.parse_findings}

    def test_a_conjunction_parses(self) -> None:
        parsed = parse_openclinica_rule_expression('I_A eq "1" and I_B eq "2"')
        assert parsed.parse_status is ExpressionParseStatus.PARSED
        assert parsed.referenced_fields == ("A", "B")


class TestSerialisation:
    def test_serialisation_is_stable(self) -> None:
        one = redcap("[a] = 1 and [b] = 2")
        two = redcap("[a]=1   and   [b]=2")
        assert serialise(one.parsed_ast) == serialise(two.parsed_ast)
        assert expression_digest(one.parsed_ast) == expression_digest(two.parsed_ast)

    def test_different_trees_serialise_differently(self) -> None:
        one = redcap("[a] = 1 and [b] = 2")
        two = redcap("[a] = 1 or [b] = 2")
        assert expression_digest(one.parsed_ast) != expression_digest(two.parsed_ast)

    def test_an_unparsed_fragment_is_marked_in_the_text(self) -> None:
        assert serialise(Unparsed(raw="???", reason="test")) == "<unparsed:???>"

    def test_association_is_explicit(self) -> None:
        parsed = redcap("[a] = 1 and [b] = 2 and [c] = 3")
        assert serialise(parsed.parsed_ast).startswith("((")


class TestSemanticBoundary:
    """DL-048: specification section 2.1 settles the reading of a gating expression."""

    def test_branching_logic_is_an_applicability_constraint(self) -> None:
        """`NOT phi -> q is empty/not populated`, per specification section 2.1."""
        parsed = redcap("[a] = 1")
        interpretation = interpret_applicability(parsed)
        assert interpretation.semantic_role is SemanticRole.APPLICABILITY_CONSTRAINT
        assert interpretation.is_applicability_constraint is True

    def test_conditional_display_is_read_the_same_way(self) -> None:
        parsed = parse_inline_condition(control_item="A", control_value="1", raw="A,1,m")
        assert interpret_applicability(parsed).is_applicability_constraint is True

    def test_a_calculation_is_a_derivation_not_a_gate(self) -> None:
        """Specification section 2.3: a calculated field computes a value, it does not gate one."""
        parsed = redcap("[a] + 1", kind=ExpressionKind.CALCULATION)
        assert interpret_applicability(parsed).semantic_role is SemanticRole.DERIVATION

    def test_the_reading_names_the_document_that_authorises_it(self) -> None:
        interpretation = interpret_applicability(redcap("[a] = 1"))
        assert interpretation.specification_source is not None
        assert "2.1" in interpretation.specification_source

    def test_a_role_claimed_without_a_named_specification_is_refused(self) -> None:
        """Setting the role is not enough; the authorising document must be named."""
        policy = ApplicabilityPolicy(
            branching_logic_role=SemanticRole.APPLICABILITY_CONSTRAINT,
            specification_source=None,
        )
        interpretation = interpret_applicability(redcap("[a] = 1"), policy=policy)
        assert interpretation.requires_specification_confirmation is True
        assert interpretation.is_applicability_constraint is False

    def test_a_deployment_may_return_to_the_deferred_reading(self) -> None:
        """The reading is still a configuration decision, not a hard-coded assumption."""
        policy = ApplicabilityPolicy(
            branching_logic_role=SemanticRole.REQUIRES_SPECIFICATION,
            conditional_display_role=SemanticRole.REQUIRES_SPECIFICATION,
            external_rule_role=SemanticRole.REQUIRES_SPECIFICATION,
        )
        interpretation = interpret_applicability(redcap("[a] = 1"), policy=policy)
        assert interpretation.is_applicability_constraint is False
        assert policy.defers_every_gating_role() is True

    def test_the_policy_version_travels_with_the_interpretation(self) -> None:
        """An assertion made under the old reading stays distinguishable from a new one."""
        interpretation = interpret_applicability(redcap("[a] = 1"))
        assert interpretation.policy_version == "applicability-policy-spec-2.1-1"

    def test_the_default_policy_no_longer_defers(self) -> None:
        assert ApplicabilityPolicy().defers_every_gating_role() is False


class TestFieldReferences:
    def test_references_are_in_first_seen_order_without_duplicates(self) -> None:
        parsed = redcap("[b] = 1 and [a] = 2 and [b] = 3")
        assert parsed.referenced_fields == ("b", "a")

    def test_a_tree_with_no_fields_yields_nothing(self) -> None:
        assert field_references(literal_from_text("1")) == ()


class TestParsedExpressionContract:
    def test_platform_and_versions_are_recorded(self) -> None:
        parsed = redcap("[a] = 1")
        assert parsed.source_platform is SourcePlatform.REDCAP
        assert parsed.parser_version
        assert parsed.expression_kind is ExpressionKind.BRANCHING_LOGIC

    def test_a_partial_parse_is_not_usable(self) -> None:
        assert redcap("([a] = 1").is_usable is False
