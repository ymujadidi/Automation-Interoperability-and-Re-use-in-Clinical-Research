"""Prepare the frozen cross-platform W/F/S diagnostic dataset. No LLM."""

from __future__ import annotations

import csv
import json
import math
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from openpyxl import load_workbook as load_xlsx

from ch5_llm_semantics.persist import load_indexed_stage_a_packages
from ch5_llm_semantics.projections import (
    INVENTORY_VERSION,
    PROJECTION_VERSION,
    FactInventory,
    build_inventory,
    parity_report,
    render_arm,
    wording_from_occurrence,
)
from ch5_llm_semantics.config import Condition
from ovg_crf_mapper.contracts.enums import TypingDecision
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.eligibility.engine import assess_eligibility
from ovg_crf_mapper.normalisation.service import normalise_import
from ovg_crf_mapper.reference_model.loader import load_reference_model

def _repo_root() -> Path:
    """Repository root, resolved from this file rather than hard-coded."""
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "pyproject.toml").is_file():
            return parent
    raise RuntimeError("Could not locate the repository root from " + str(here))


def _external_source(variable: str) -> Path:
    """A source dictionary that is not redistributed with this repository."""
    import os

    value = os.environ.get(variable)
    if not value:
        raise SystemExit(
            f"Set {variable} to the source data dictionary. It is a study instrument "
            "and is not included in this repository. See DATA_AVAILABILITY.md."
        )
    path = Path(value)
    if not path.is_file():
        raise SystemExit(f"{variable} is set but does not name a file: {path}")
    return path


REPO = _repo_root()
OUT = REPO / "experiments" / "ch5_diagnostic_crossplatform_wfs_v1"
WORK = REPO / "experiments" / "ch5_llm_semantics" / "work" / "retrospective"
RESTRICTED = (
    REPO
    / "experiments"
    / "ch5_llm_semantics"
    / "restricted"
    / "Ch5_Rapid_Reanalysis_Restricted_References"
)
WORKBOOK = REPO / "OVG_CRF_Reference_Model_v1_7_RC1_final_YM.xlsx"
SEED = "ch5-diag-wfs-20260911"
V1 = REPO / "experiments" / "ch5_supplementary_repository_wfs_v1"

sys.path.insert(0, str(V1))
from ch5_supp_wfs.pipeline import _tfidf_rank, _tokenize  # noqa: E402

GENERIC_WORDING = re.compile(
    r"^(date|time|normal|performed|record id|comments?|other|yes|no|ongoing|"
    r"start date|stop date|end date|admission date|discharge date|"
    r"(visit|treatment)\s+(start|stop|end)\s+(date|time)|"
    r"if other.*|if not normal.*|"
    r"please (specify|state|describe|give).*|"
    r"specify other)$",
    re.I,
)
ADMIN_TOKENS = {
    "if",
    "other",
    "please",
    "give",
    "reason",
    "state",
    "specify",
    "date",
    "time",
    "start",
    "stop",
    "end",
    "visit",
    "treatment",
    "performed",
    "normal",
    "comments",
    "comment",
    "record",
    "id",
    "yes",
    "no",
    "ongoing",
    "details",
    "describe",
    "who",
    "not",
}
SCREENING_RE = re.compile(
    r"screen|eligib|enrol|medical.?hist|pre.?challenge|prechallenge|"
    r"participant.?info|recruit|consent|demograph|baseline",
    re.I,
)
COPY_RE = re.compile(r"[^a-z0-9]+")


def normalised_wording(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").casefold()).strip(" :.?")


def is_generic(text: str) -> bool:
    compact = normalised_wording(text)
    if GENERIC_WORDING.match(compact):
        return True
    tokens = set(_tokenize(compact))
    return bool(tokens) and tokens <= ADMIN_TOKENS


def clinical_questions(questions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [q for q in questions if not is_generic(q.get("wording") or "")]


def wording_set(form: dict[str, Any]) -> set[str]:
    return {normalised_wording(q["wording"]) for q in form["questions"] if q.get("wording")}


def form_gold_n(form: dict[str, Any]) -> int:
    return sum(1 for q in form["questions"] if q.get("gold"))


def cluster_representatives(forms: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep one form per near-duplicate question-text cluster (Jaccard ≥ 0.8)."""
    n = len(forms)
    if n <= 1:
        return list(forms)
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    sets = [wording_set(form) for form in forms]
    for i in range(n):
        for j in range(i + 1, n):
            if jaccard(sets[i], sets[j]) >= 0.8:
                parent[find(j)] = find(i)
    groups: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for i, form in enumerate(forms):
        groups[find(i)].append(form)
    reps = []
    for cluster in groups.values():
        cluster.sort(
            key=lambda form: (
                -int(form["preferred"]),
                abs(form["n_linkable"] - 18),
                -form_gold_n(form),
                form["form_id"],
                str(form.get("study_id") or ""),
                str(form.get("persist_path") or ""),
            )
        )
        reps.append(cluster[0])
    return reps


def _axis_value(raw: Any) -> str | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, dict):
        value = raw.get("value")
        return None if value in {None, ""} else str(value)
    return str(raw)


def load_vocab() -> dict[str, Any]:
    wb = load_xlsx(WORKBOOK, read_only=True, data_only=True)
    try:
        ws = wb["Classification_Vocab"]
        rows = list(ws.iter_rows(values_only=True))
    finally:
        wb.close()
    header = [str(c).strip() if c is not None else "" for c in rows[0]]
    by_axis: dict[str, list[dict[str, Any]]] = {"role": [], "domain": [], "intent": []}
    for raw in rows[1:]:
        rec = {header[i]: raw[i] if i < len(raw) else None for i in range(len(header))}
        axis = str(rec.get("axis") or "").strip()
        value = str(rec.get("value") or "").strip()
        if axis not in by_axis or not value:
            continue
        by_axis[axis].append(
            {
                "value": value,
                "definition": rec.get("definition"),
                "unit_of_assignment": rec.get("unit_of_assignment"),
                "role_in_semantic_linking": rec.get("role_in_semantic_linking"),
                "adjudication_note": rec.get("adjudication_note"),
            }
        )
    return {
        "source": {
            "workbook": WORKBOOK.name,
            "sheet": "Classification_Vocab",
        },
        "roles": by_axis["role"],
        "domains": by_axis["domain"],
        "intents": by_axis["intent"],
        "local_semantic_relations": [
            {"value": "conformsTo", "assignment": "human_review_only"},
            {"value": "refines", "assignment": "human_review_only"},
            {"value": "closeMatch", "assignment": "human_review_only"},
            {"value": "doesNotMatch", "assignment": "human_review_only"},
        ],
        "note": "OVG reference items and OVG item labels are excluded from this diagnostic.",
    }


def load_annotations() -> tuple[dict[str, dict[str, dict[str, Any]]], dict[tuple[str, str, str], str]]:
    by_id: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    path = RESTRICTED / "occurrence_annotations_by_reviewer.jsonl"
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        axes = rec.get("axes") or {}
        by_id[str(rec["analysis_id"])][str(rec["reviewer_stream"])] = {
            "role": _axis_value(axes.get("role")),
            "domain": _axis_value(axes.get("domain")),
            "intent": _axis_value(axes.get("intent")),
        }
    join: dict[tuple[str, str, str], str] = {}
    with (RESTRICTED / "occurrence_source_requests.csv").open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            join[(row["platform"], row["source_form"], row["source_field_name"])] = row["analysis_id"]
    return by_id, join


def form_doc(questions: list[dict[str, Any]]) -> str:
    return " ".join(q["wording"] for q in questions if q.get("wording"))


def name_tokens(name: str) -> set[str]:
    return {tok for tok in COPY_RE.sub(" ", name.casefold()).split() if tok}


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def preferred(name: str) -> bool:
    return bool(SCREENING_RE.search(name or ""))


def present(value: Any) -> bool:
    return value not in (None, "", [], {}, ())


def canonical_facts(occ: Any, *, platform: str, form_id: str) -> dict[str, Any]:
    wording, wording_avail = wording_from_occurrence(occ)
    options = None
    if occ.source_response_domain is not None and occ.source_response_domain.options:
        options = [
            {"code": opt.code, "label": opt.label, "order": opt.order}
            for opt in occ.source_response_domain.options
        ]
    native = occ.raw_platform_metadata or {}
    question_name = native.get("ITEM_NAME") or native.get("Variable / Field Name") or native.get("field_name")
    return {
        "platform": platform,
        "form_name": occ.source_form if present(occ.source_form) else None,
        "form_id": form_id,
        "section_name": occ.source_section if present(occ.source_section) else None,
        "group_name": occ.source_group if present(occ.source_group) else None,
        "question_id": occ.source_component_id,
        "question_name": question_name if present(question_name) else None,
        "question_text": wording if wording_avail == "present" else None,
        "question_type": occ.source_native_field_type if present(occ.source_native_field_type) else None,
        "datatype": occ.source_datatype if present(occ.source_datatype) else None,
        "response_options": options,
        "unit": occ.source_unit_original if present(occ.source_unit_original) else None,
        "instructions": occ.source_instruction if present(occ.source_instruction) else None,
        "required": occ.source_requiredness if occ.source_requiredness is not None else None,
        "validation": dict(occ.source_validation) if present(occ.source_validation) else None,
        "branching_or_applicability": occ.source_applicability_raw if present(occ.source_applicability_raw) else None,
        "derivation_or_calculation": occ.source_derivation_raw if present(occ.source_derivation_raw) else None,
        "ordering_and_containment": {
            "source_order": occ.source_order,
            "source_form": occ.source_form if present(occ.source_form) else None,
            "source_section": occ.source_section if present(occ.source_section) else None,
            "source_group": occ.source_group if present(occ.source_group) else None,
        },
        "availability": {
            "question_text": wording_avail,
            "section_name": "present" if present(occ.source_section) else "unavailable",
            "group_name": "present" if present(occ.source_group) else "unavailable",
            "question_type": "present" if present(occ.source_native_field_type) else "unavailable",
            "datatype": "present" if present(occ.source_datatype) else "unavailable",
            "response_options": "present" if options else "unavailable",
            "unit": "present" if present(occ.source_unit_original) else "unavailable",
            "instructions": "present" if present(occ.source_instruction) else "unavailable",
            "required": "present" if occ.source_requiredness is not None else "unavailable",
            "validation": "present" if present(occ.source_validation) else "unavailable",
            "branching_or_applicability": "present" if present(occ.source_applicability_raw) else "unavailable",
            "derivation_or_calculation": "present" if present(occ.source_derivation_raw) else "unavailable",
        },
    }


def size_score(n: int) -> float:
    if 10 <= n <= 25:
        return 1.0
    if 8 <= n <= 40:
        return 0.55
    if 6 <= n <= 80:
        return 0.25
    return 0.05


def mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def form_alignment(oc_qs: list[dict[str, Any]], rc_qs: list[dict[str, Any]]) -> dict[str, Any]:
    oc_c = clinical_questions(oc_qs)
    rc_c = clinical_questions(rc_qs)
    rc_docs = [(q["persisted_occurrence_id"], q["wording"]) for q in rc_c]
    oc_docs = [(q["persisted_occurrence_id"], q["wording"]) for q in oc_c]
    oc_best = []
    examples: list[tuple[float, str, str]] = []
    by_rc = {q["persisted_occurrence_id"]: q for q in rc_c}
    for q in oc_c:
        hits = _tfidf_rank(q["wording"], rc_docs, 1)
        score = hits[0][1] if hits else 0.0
        oc_best.append(score)
        if hits and score >= 0.50:
            examples.append((score, q["wording"], by_rc[hits[0][0]]["wording"]))
    rc_best_scores = []
    for q in rc_c:
        hits = _tfidf_rank(q["wording"], oc_docs, 1)
        rc_best_scores.append(hits[0][1] if hits else 0.0)
    top_oc = sorted(oc_best)[-min(12, len(oc_best)) :] if oc_best else []
    top_rc = sorted(rc_best_scores)[-min(12, len(rc_best_scores)) :] if rc_best_scores else []
    examples.sort(reverse=True)
    return {
        "strong_matches": float(sum(score >= 0.50 for score in oc_best)),
        "top12_mean": (mean(top_oc) + mean(top_rc)) / 2.0,
        "max_match": max(oc_best + rc_best_scores) if oc_best or rc_best_scores else 0.0,
        "examples": examples[:8],
    }


def pair_score(oc: dict[str, Any], rc: dict[str, Any], align: dict[str, Any]) -> float:
    copy_pen = 0.0
    if jaccard(name_tokens(oc["form_id"]), name_tokens(rc["form_id"])) >= 0.8:
        copy_pen = 5.0
    pref = 0.3 * (
        int(preferred(oc["form_id"]) or preferred(oc["form_name"]))
        + int(preferred(rc["form_id"]) or preferred(rc["form_name"]))
    )
    both_near = 1.5 if oc["n_linkable"] <= 40 and rc["n_linkable"] <= 40 else 0.0
    return (
        1.0 * align["strong_matches"]
        + 2.0 * align["max_match"]
        + 4.0 * size_score(oc["n_linkable"])
        + 4.0 * size_score(rc["n_linkable"])
        + both_near
        + pref
        - copy_pen
    )


def diversity_key(q: dict[str, Any]) -> tuple[str, str, str]:
    gold = q.get("gold") or {}
    return (
        str(gold.get("role") or q.get("section") or ""),
        str(gold.get("domain") or q.get("datatype") or ""),
        str(gold.get("intent") or ""),
    )


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    vocab = load_vocab()
    annotations, join = load_annotations()
    model = load_reference_model(WORKBOOK)
    index = json.loads((WORK / "stage_a_index.json").read_text(encoding="utf-8"))["packages"]
    wanted = []
    for pkg in index:
        n = int(pkg.get("occurrence_n") or 0)
        platform = pkg.get("platform")
        if platform == "openclinica3":
            wanted.append(pkg)
        elif platform == "redcap" and 8 <= n <= 200:
            wanted.append(pkg)

    catalogs: list[dict[str, Any]] = []
    with use_reference_model(model):
        loaded = load_indexed_stage_a_packages(wanted, work_dir=WORK)
        for pkg in loaded:
            imported = pkg.get("imported")
            if imported is None:
                continue
            platform = str(pkg.get("platform") or imported.source_platform)
            form_id = str(pkg.get("form_id") or imported.form_id)
            normalised = normalise_import(imported)
            eligibility = assess_eligibility(imported, normalised)
            by_elig = {a.occurrence_id: a for a in eligibility.assessments}
            questions = []
            for occ in imported.occurrences:
                typing = by_elig[occ.occurrence_id]
                wording, avail = wording_from_occurrence(occ)
                if typing.typing.decision is not TypingDecision.LINKABLE:
                    continue
                if avail != "present" or not wording:
                    continue
                analysis_id = join.get((platform, occ.source_form, occ.source_component_id))
                streams = annotations.get(analysis_id or "", {})
                a = streams.get("A") or {}
                b = streams.get("B") or {}
                gold = {}
                for axis in ("role", "domain", "intent"):
                    if a.get(axis) and a.get(axis) == b.get(axis):
                        gold[axis] = a[axis]
                questions.append(
                    {
                        "persisted_occurrence_id": occ.occurrence_id,
                        "analysis_id": analysis_id,
                        "platform": platform,
                        "package_form_id": form_id,
                        "form_id": occ.source_form,
                        "form_name": occ.source_form,
                        "section": occ.source_section,
                        "question_id": occ.source_component_id,
                        "wording": wording,
                        "datatype": occ.source_datatype,
                        "linkable": True,
                        "gold": gold,
                        "reviewer_a": a,
                        "reviewer_b": b,
                        "occurrence": occ,
                        "study_id": pkg.get("study_id"),
                        "persist_path": pkg.get("persist_path"),
                    }
                )
            by_form: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for q in questions:
                by_form[q["form_name"]].append(q)
            for src_form, qs in by_form.items():
                catalogs.append(
                    {
                        "platform": platform,
                        "form_id": src_form,
                        "form_name": src_form,
                        "package_form_id": form_id,
                        "study_id": pkg.get("study_id"),
                        "persist_path": pkg.get("persist_path"),
                        "n_imported": len(imported.occurrences),
                        "n_linkable": len(qs),
                        "preferred": preferred(src_form) or preferred(form_id),
                        "questions": qs,
                    }
                )

    oc_forms = [c for c in catalogs if c["platform"] == "openclinica3" and c["n_linkable"] >= 12]
    rc_forms = [c for c in catalogs if c["platform"] == "redcap" and c["n_linkable"] >= 12]
    rc_forms = [
        form
        for form in rc_forms
        if not re.fullmatch(r"day_[1-9]\d*", form["form_id"] or "")
    ]
    oc_forms = cluster_representatives(oc_forms)
    rc_forms = cluster_representatives(rc_forms)

    ranked_pairs = []
    for oc in oc_forms:
        for rc in rc_forms:
            align = form_alignment(oc["questions"], rc["questions"])
            ranked_pairs.append(
                {
                    "oc": oc,
                    "rc": rc,
                    "similarity": align["top12_mean"],
                    "strong_matches": align["strong_matches"],
                    "max_match": align["max_match"],
                    "examples": align["examples"],
                    "score": pair_score(oc, rc, align),
                    "copy_like": jaccard(name_tokens(oc["form_id"]), name_tokens(rc["form_id"])) >= 0.8,
                }
            )
    ranked_pairs = [
        p
        for p in ranked_pairs
        if not p["copy_like"]
        and p["strong_matches"] >= 3
        and p["max_match"] >= 0.75
    ]
    ranked_pairs.sort(key=lambda item: (-item["score"], -item["similarity"], item["oc"]["form_id"]))
    if not ranked_pairs:
        raise SystemExit("no OC/REDCap form pair met the clinical-overlap floor")
    chosen = ranked_pairs[0]
    oc = chosen["oc"]
    rc = chosen["rc"]

    oc_qs = oc["questions"]
    rc_qs = rc["questions"]
    rc_docs = [(q["persisted_occurrence_id"], q["wording"]) for q in rc_qs]
    oc_docs = [(q["persisted_occurrence_id"], q["wording"]) for q in oc_qs]
    by_oc = {q["persisted_occurrence_id"]: q for q in oc_qs}
    by_rc = {q["persisted_occurrence_id"]: q for q in rc_qs}

    cross: list[tuple[str, str, float]] = []
    for q in oc_qs:
        ranked = _tfidf_rank(q["wording"], rc_docs, k=len(rc_docs))
        for rid, score in ranked:
            cross.append((q["persisted_occurrence_id"], rid, score))
    cross.sort(key=lambda item: (-item[2], item[0], item[1]))

    selected_oc: list[str] = []
    selected_rc: list[str] = []
    used_oc: set[str] = set()
    used_rc: set[str] = set()
    buckets: dict[str, list[str]] = {
        "obvious_analogue": [],
        "partial_near_analogue": [],
        "lexical_confounder": [],
        "no_plausible_counterpart": [],
        "diversity_fill": [],
    }

    def take(oc_id: str, rc_id: str | None, bucket: str) -> None:
        if oc_id not in used_oc and len(selected_oc) < 12:
            oc_w = normalised_wording(by_oc[oc_id]["wording"])
            if oc_w not in {normalised_wording(by_oc[i]["wording"]) for i in selected_oc}:
                selected_oc.append(oc_id)
                used_oc.add(oc_id)
                buckets[bucket].append(oc_id)
        if rc_id and rc_id not in used_rc and len(selected_rc) < 12:
            rc_w = normalised_wording(by_rc[rc_id]["wording"])
            if rc_w not in {normalised_wording(by_rc[i]["wording"]) for i in selected_rc}:
                selected_rc.append(rc_id)
                used_rc.add(rc_id)
                buckets[bucket].append(rc_id)

    for oc_id, rc_id, score in cross:
        if (
            score >= 0.70
            and oc_id not in used_oc
            and rc_id not in used_rc
            and not is_generic(by_oc[oc_id]["wording"])
            and not is_generic(by_rc[rc_id]["wording"])
        ):
            take(oc_id, rc_id, "obvious_analogue")
        if len(selected_oc) >= 4 and len(selected_rc) >= 4:
            break
    for oc_id, rc_id, score in cross:
        if (
            0.50 <= score < 0.80
            and oc_id not in used_oc
            and not is_generic(by_oc[oc_id]["wording"])
            and not is_generic(by_rc[rc_id]["wording"])
        ):
            if rc_id not in used_rc:
                take(oc_id, rc_id, "partial_near_analogue")
            elif rc_id in used_rc and rc_id in buckets["obvious_analogue"]:
                take(oc_id, None, "lexical_confounder")
            else:
                take(oc_id, None, "partial_near_analogue")
        if sum(1 for x in buckets["partial_near_analogue"] if x in by_oc) >= 3:
            break
    # lexical confounders: share a token, low overall similarity
    STOP = {
        "the", "a", "an", "of", "and", "to", "in", "for", "is", "or", "if",
        "not", "please", "on", "at", "by", "with", "from",
    }
    for oc_id, rc_id, score in cross:
        if score >= 0.28 or oc_id in used_oc or rc_id in used_rc:
            continue
        ot, rt = set(_tokenize(by_oc[oc_id]["wording"])), set(_tokenize(by_rc[rc_id]["wording"]))
        shared = ot & rt - STOP
        if shared:
            take(oc_id, rc_id, "lexical_confounder")
        if sum(1 for x in buckets["lexical_confounder"] if x in by_oc) >= 2:
            break
    # no counterpart: lowest max similarity to the other form
    oc_best = {oid: 0.0 for oid in by_oc}
    rc_best = {rid: 0.0 for rid in by_rc}
    for oc_id, rc_id, score in cross:
        oc_best[oc_id] = max(oc_best[oc_id], score)
        rc_best[rc_id] = max(rc_best[rc_id], score)
    for oc_id, _score in sorted(oc_best.items(), key=lambda item: (item[1], item[0])):
        if oc_id not in used_oc and not is_generic(by_oc[oc_id]["wording"]):
            take(oc_id, None, "no_plausible_counterpart")
        if sum(1 for x in buckets["no_plausible_counterpart"] if x in by_oc) >= 2:
            break
    for rc_id, _score in sorted(rc_best.items(), key=lambda item: (item[1], item[0])):
        if rc_id in used_rc or is_generic(by_rc[rc_id]["wording"]):
            continue
        take_ids_before = len(selected_rc)
        # reuse take() without an OC id
        if rc_id not in used_rc and len(selected_rc) < 12:
            rc_w = normalised_wording(by_rc[rc_id]["wording"])
            if rc_w not in {normalised_wording(by_rc[i]["wording"]) for i in selected_rc}:
                selected_rc.append(rc_id)
                used_rc.add(rc_id)
                buckets["no_plausible_counterpart"].append(rc_id)
        if take_ids_before == len(selected_rc):
            continue
        if sum(1 for x in buckets["no_plausible_counterpart"] if x in by_rc) >= 2:
            break

    def fill(source: list[dict[str, Any]], selected: list[str], used: set[str], lookup: dict[str, dict[str, Any]]) -> None:
        remaining = [q for q in source if q["persisted_occurrence_id"] not in used]
        remaining.sort(
            key=lambda q: (
                int(is_generic(q["wording"])),
                0 if q.get("gold") else 1,
                diversity_key(q) in {diversity_key(lookup.get(i) or {}) for i in selected},
                q["persisted_occurrence_id"],
            )
        )
        seen_w = {normalised_wording(lookup[i]["wording"]) for i in selected}
        for q in remaining:
            if len(selected) >= 12:
                break
            w = normalised_wording(q["wording"])
            if w in seen_w:
                continue
            selected.append(q["persisted_occurrence_id"])
            used.add(q["persisted_occurrence_id"])
            seen_w.add(w)
            buckets["diversity_fill"].append(q["persisted_occurrence_id"])

    fill(oc_qs, selected_oc, used_oc, by_oc)
    fill(rc_qs, selected_rc, used_rc, by_rc)
    selected_oc = selected_oc[:12]
    selected_rc = selected_rc[:12]
    if len(selected_oc) != 12 or len(selected_rc) != 12:
        raise SystemExit(f"selection failed oc={len(selected_oc)} rc={len(selected_rc)}")

    selected = [by_oc[i] for i in selected_oc] + [by_rc[i] for i in selected_rc]
    bucket_of = {}
    for name, ids in buckets.items():
        for occ_id in ids:
            bucket_of.setdefault(occ_id, name)

    # 10 cross-platform pairs for human review
    pair_candidates = [
        (oc_id, rc_id, score)
        for oc_id, rc_id, score in cross
        if oc_id in used_oc and rc_id in used_rc
    ]
    pair_candidates.sort(key=lambda item: (-item[2], item[0], item[1]))
    pairs: list[dict[str, Any]] = []
    used_pair_oc: set[str] = set()
    used_pair_rc: set[str] = set()

    def add_pair(oc_id: str, rc_id: str, score: float, rationale: str) -> None:
        if oc_id in used_pair_oc or rc_id in used_pair_rc:
            return
        if len(pairs) >= 10:
            return
        used_pair_oc.add(oc_id)
        used_pair_rc.add(rc_id)
        pairs.append(
            {
                "pair_id": f"DIAG-P{len(pairs)+1:02d}",
                "openclinica_occurrence_id": oc_id,
                "redcap_occurrence_id": rc_id,
                "openclinica_analysis_id": by_oc[oc_id].get("analysis_id") or "",
                "redcap_analysis_id": by_rc[rc_id].get("analysis_id") or "",
                "openclinica_form": by_oc[oc_id]["form_name"],
                "redcap_form": by_rc[rc_id]["form_name"],
                "openclinica_question_id": by_oc[oc_id]["question_id"],
                "redcap_question_id": by_rc[rc_id]["question_id"],
                "openclinica_question_text": by_oc[oc_id]["wording"],
                "redcap_question_text": by_rc[rc_id]["wording"],
                "deterministic_similarity": round(score, 6),
                "selection_rationale": rationale,
                "human_relation": "",
                "human_direction": "",
                "human_notes": "",
            }
        )

    def best_score(oc_id: str, rc_id: str) -> float:
        return next((s for a, b, s in cross if a == oc_id and b == rc_id), 0.0)

    def zip_stratum(bucket: str, rationale: str) -> None:
        oc_ids = [i for i in buckets[bucket] if i in by_oc]
        rc_ids = [i for i in buckets[bucket] if i in by_rc]
        for oc_id, rc_id in zip(oc_ids, rc_ids, strict=False):
            add_pair(oc_id, rc_id, best_score(oc_id, rc_id), rationale)

    oc_ids = [i for i in buckets["obvious_analogue"] if i in by_oc]
    rc_ids = [i for i in buckets["obvious_analogue"] if i in by_rc]
    for oc_id, rc_id in zip(oc_ids, rc_ids, strict=False):
        score = best_score(oc_id, rc_id)
        if score >= 0.95:
            add_pair(
                oc_id,
                rc_id,
                score,
                "highest wording TF-IDF among selected questions; candidate for conformsTo review",
            )
        else:
            add_pair(
                oc_id,
                rc_id,
                score,
                "near-identical wording with extra specificity; candidate for refines review",
            )
    zip_stratum("partial_near_analogue", "moderate wording TF-IDF with overlapping clinical tokens; candidate for refines review")
    zip_stratum("lexical_confounder", "shared tokens with low or competing similarity; candidate for closeMatch review")
    zip_stratum("no_plausible_counterpart", "lowest cross-form similarity among selected questions; candidate for doesNotMatch review")
    STOP = {
        "the", "a", "an", "of", "and", "to", "in", "for", "is", "or", "if",
        "not", "please", "on", "at", "by", "with", "from",
    }
    for oc_id, rc_id, score in pair_candidates:
        ot, rt = set(_tokenize(by_oc[oc_id]["wording"])), set(_tokenize(by_rc[rc_id]["wording"]))
        shared = ot & rt - STOP
        if score < 0.28 and shared:
            add_pair(oc_id, rc_id, score, "shared content tokens but low overall similarity; candidate for doesNotMatch review")
        if len(pairs) >= 10:
            break
    for oc_id, rc_id, score in pair_candidates:
        add_pair(
            oc_id,
            rc_id,
            score,
            "remaining unpaired selected questions; candidate for doesNotMatch review",
        )
        if len(pairs) >= 10:
            break

    # representations
    questions_rows = []
    facts_rows = []
    wfs_rows = []
    parity_rows = []
    gold_rows = []
    n_gold_axes = 0
    n_gold_any = 0
    for q in selected:
        occ = q["occurrence"]
        inventory = FactInventory(build_inventory(occ))
        w = render_arm(inventory, Condition.W)
        f = render_arm(inventory, Condition.F)
        s = render_arm(inventory, Condition.S)
        parity = parity_report(f, s)
        if not parity["equal"]:
            raise SystemExit(f"F/S parity failed for {q['persisted_occurrence_id']}")
        facts = canonical_facts(occ, platform=q["platform"], form_id=q["form_id"])
        facts_rows.append(
            {
                "persisted_occurrence_id": q["persisted_occurrence_id"],
                "analysis_id": q.get("analysis_id"),
                "facts": facts,
            }
        )
        wfs_rows.append(
            {
                "persisted_occurrence_id": q["persisted_occurrence_id"],
                "analysis_id": q.get("analysis_id"),
                "platform": q["platform"],
                "form_id": q["form_id"],
                "W": json.loads(w.text),
                "F": json.loads(f.text),
                "S": json.loads(s.text),
                "inventory_version": INVENTORY_VERSION,
                "projection_version": PROJECTION_VERSION,
                "w_rendering_hash": w.rendering_hash,
                "f_rendering_hash": f.rendering_hash,
                "s_rendering_hash": s.rendering_hash,
            }
        )
        parity_rows.append(
            {
                "persisted_occurrence_id": q["persisted_occurrence_id"],
                "platform": q["platform"],
                "form_id": q["form_id"],
                "question_id": q["question_id"],
                "fact_parity": "true",
                "f_fact_count": len(json.loads(f.text).get("facts") or []),
                "differences": "",
            }
        )
        gold = q.get("gold") or {}
        if gold:
            n_gold_any += 1
            n_gold_axes += len(gold)
        questions_rows.append(
            {
                "persisted_occurrence_id": q["persisted_occurrence_id"],
                "analysis_id": q.get("analysis_id") or "",
                "platform": q["platform"],
                "form_id": q["form_id"],
                "form_name": q["form_name"],
                "section_name": q.get("section") or "",
                "question_id": q["question_id"],
                "question_text": q["wording"],
                "selection_stratum": bucket_of.get(q["persisted_occurrence_id"], "diversity_fill"),
                "linkable": "true",
            }
        )
        gold_rows.append(
            {
                "persisted_occurrence_id": q["persisted_occurrence_id"],
                "analysis_id": q.get("analysis_id") or "",
                "platform": q["platform"],
                "form_id": q["form_id"],
                "question_id": q["question_id"],
                "question_text": q["wording"],
                "gold_role": gold.get("role") or "",
                "gold_domain": gold.get("domain") or "",
                "gold_intent": gold.get("intent") or "",
                "gold_basis": (
                    "reviewer_A_and_B_independent_agreement"
                    if gold
                    else ""
                ),
                "reviewer_a_role": (q.get("reviewer_a") or {}).get("role") or "",
                "reviewer_a_domain": (q.get("reviewer_a") or {}).get("domain") or "",
                "reviewer_a_intent": (q.get("reviewer_a") or {}).get("intent") or "",
                "reviewer_b_role": (q.get("reviewer_b") or {}).get("role") or "",
                "reviewer_b_domain": (q.get("reviewer_b") or {}).get("domain") or "",
                "reviewer_b_intent": (q.get("reviewer_b") or {}).get("intent") or "",
            }
        )

    # write files
    forms_md = [
        "# Diagnostic forms selected",
        "",
        "Phase 1 preparation only. No LLM was used to select forms, questions, or labels.",
        f"Selection seed: `{SEED}`.",
        "",
        "## Pair",
        "",
        f"- OpenClinica: `{oc['form_id']}` (`{oc['form_name']}`), study `{oc.get('study_id')}`, "
        f"{oc['n_linkable']} linkable questions of {oc['n_imported']} imported.",
        f"- REDCap: `{rc['form_id']}` (`{rc['form_name']}`), study `{rc.get('study_id')}`, "
        f"{rc['n_linkable']} linkable questions of {rc['n_imported']} imported.",
        "",
        "## Rationale",
        "",
        "Forms were reconstructed from existing Stage A packages. Substantive questions are "
        "`TypingDecision.LINKABLE` with present wording. Cross-platform overlap is measured "
        "only over non-generic clinical labels: administrative stems such as Date, If Other, "
        "Performed?, and Normal? are excluded from the overlap test. Each clinical OpenClinica "
        "question is scored against the REDCap form with wording TF-IDF; a pair must have at "
        "least three matches ≥ 0.50 and one match ≥ 0.75. Near-duplicate forms whose question-"
        "text Jaccard is ≥ 0.8 (for example repeated BSC challenge visits, or identical `day_0` "
        "diaries from different sites) are collapsed to one representative, preferring size "
        "near 10–25, recovered dual-reviewer labels, then form name. Screening/enrolment/"
        "medical-history names receive a tie-break only; they are not selected when they lack "
        "clinical overlap. Whole-form bag-of-words cosine is not used. REDCap `day_1`–`day_9` "
        "clones are dropped once `day_0` is available. Form-name Jaccard ≥ 0.8 is treated as a "
        "likely copy and excluded.",
        "",
        f"This pair scored clinical_strong={chosen['strong_matches']:.0f}, "
        f"top12_mean={chosen['similarity']:.4f}, max_match={chosen['max_match']:.4f}, "
        f"combined_score={chosen['score']:.4f}.",
        "The two artefacts come from different platforms and studies. They share reactogenicity/"
        "symptom/vital content but are not implementations of the same underlying CRF.",
        "",
        "Highest non-generic alignments used as overlap evidence:",
        "",
    ]
    for score, oc_w, rc_w in chosen.get("examples") or []:
        forms_md.append(f"- {score:.3f}: `{oc_w}` ↔ `{rc_w}`")
    forms_md.extend(
        [
            "",
            "Screening/enrolment/medical-history REDCap instruments in the 10–25 band "
            "(eligibility, old_pre_screening, participant_information) were scored against "
            "OpenClinica forms. After generic labels were removed they did not meet the "
            "three distinctive clinical-match floor, so they were not selected.",
            "",
            "## Runner-up pairs (not selected)",
            "",
        ]
    )
    for item in ranked_pairs[1:6]:
        forms_md.append(
            f"- OC `{item['oc']['form_id']}` ({item['oc']['n_linkable']} linkable) × "
            f"RC `{item['rc']['form_id']}` ({item['rc']['n_linkable']} linkable, study `{item['rc'].get('study_id')}`): "
            f"strong={item['strong_matches']:.0f} top12={item['similarity']:.4f} "
            f"max={item['max_match']:.4f} score={item['score']:.4f}"
        )
    forms_md.extend(
        [
            "",
            "## Question strata",
            "",
            json.dumps({k: v for k, v in buckets.items()}, indent=2),
            "",
            "## Gold rule",
            "",
            "An axis is recovered as gold only when reviewers A and B independently assigned "
            "the same non-empty value. Reviewer A alone is never used as gold. No labels were generated.",
        ]
    )
    (OUT / "diagnostic_forms_selected.md").write_text("\n".join(forms_md) + "\n", encoding="utf-8")

    with (OUT / "diagnostic_questions_24.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(questions_rows[0].keys()))
        writer.writeheader()
        writer.writerows(questions_rows)
    with (OUT / "diagnostic_canonical_facts.jsonl").open("w", encoding="utf-8") as handle:
        for row in facts_rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
    with (OUT / "diagnostic_wfs_inputs.jsonl").open("w", encoding="utf-8") as handle:
        for row in wfs_rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
    with (OUT / "diagnostic_fs_parity.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(parity_rows[0].keys()))
        writer.writeheader()
        writer.writerows(parity_rows)
    with (OUT / "diagnostic_classification_gold.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(gold_rows[0].keys()))
        writer.writeheader()
        writer.writerows(gold_rows)
    with (OUT / "diagnostic_semantic_pairs_10.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(pairs[0].keys()))
        writer.writeheader()
        writer.writerows(pairs)
    (OUT / "diagnostic_vocabularies.json").write_text(
        json.dumps(vocab, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    print("TOP_PAIRS")
    for item in ranked_pairs[:8]:
        print(
            "strong", int(item["strong_matches"]),
            "top12", round(item["similarity"], 3),
            "max", round(item["max_match"], 3),
            "score", round(item["score"], 3),
            item["oc"]["form_id"], item["oc"]["n_linkable"],
            "x",
            item["rc"]["form_id"], item["rc"]["n_linkable"],
            item["rc"].get("study_id"),
        )
    print("SELECTED_OC", oc["form_id"], oc["n_linkable"], oc.get("study_id"))
    print("SELECTED_RC", rc["form_id"], rc["n_linkable"], rc.get("study_id"))
    print("EXAMPLES")
    for score, a, b in chosen.get("examples") or []:
        print(round(score, 3), a[:50], "|", b[:50])
    print("SIM", round(chosen["similarity"], 4), "SCORE", round(chosen["score"], 4))
    print("QUESTIONS", len(questions_rows), "OC", 12, "RC", 12)
    print("GOLD_QUESTIONS_ANY_AXIS", n_gold_any, "GOLD_AXIS_VALUES", n_gold_axes)
    print("PARITY", "24/24" if all(r["fact_parity"] == "true" for r in parity_rows) else "FAIL")
    print("PAIRS", len(pairs))
    for p in pairs:
        print(
            p["pair_id"],
            round(p["deterministic_similarity"], 3),
            p["openclinica_question_text"][:60],
            "|",
            p["redcap_question_text"][:60],
        )


if __name__ == "__main__":
    main()
