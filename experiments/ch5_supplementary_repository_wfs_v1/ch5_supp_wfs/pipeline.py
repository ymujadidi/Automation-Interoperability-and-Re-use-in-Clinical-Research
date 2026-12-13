"""Offline cohort, W/F/S, OVG audit, and fixed candidate pools."""

from __future__ import annotations

import csv
import hashlib
import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from ch5_llm_semantics.config import Condition
from ch5_llm_semantics.persist import load_indexed_stage_a_packages
from ch5_llm_semantics.projections import (
    FactInventory,
    build_inventory,
    normalised_fact_multiset,
    parity_report,
    render_arm,
)
from ovg_crf_mapper.contracts.source_occurrence import SourceOccurrence
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.provenance.hashing import hash_file, hash_mapping, hash_text
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel
from ovg_crf_mapper.reference_model.loader import load_reference_model

from ch5_supp_wfs import SELECTION_SEED
from ch5_supp_wfs.paths import (
    EXPERIMENT_DIR,
    FAILED_22_PAIR_IDS,
    REPO_ROOT,
    RESTRICTED,
    WORK_RETRO,
    WORKBOOK,
)


def _axis_value(raw: Any) -> str | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, dict):
        value = raw.get("value")
        return None if value in {None, ""} else str(value)
    return str(raw)


def load_workbook() -> LoadedReferenceModel:
    return load_reference_model(WORKBOOK)


def load_occurrence_annotations() -> dict[str, dict[str, dict[str, Any]]]:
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
            "decision": rec.get("reference_decision"),
            "reference_item_id": rec.get("reviewer_selected_reference_item_id"),
            "reference_kind": rec.get("reference_kind"),
        }
    return by_id


def failed_field_keys() -> set[tuple[str, str]]:
    keys: set[tuple[str, str]] = set()
    with (RESTRICTED / "pair_source_requests.csv").open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            if row["analysis_id"] in FAILED_22_PAIR_IDS:
                keys.add((row["source_form"], row["source_field_name"]))
    return keys


def index_stage_a_openclinica(model: LoadedReferenceModel) -> dict[tuple[str, str], list[dict[str, Any]]]:
    index = json.loads((WORK_RETRO / "stage_a_index.json").read_text(encoding="utf-8"))
    fields: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    with use_reference_model(model):
        loaded = load_indexed_stage_a_packages(index["packages"], work_dir=WORK_RETRO)
        for pkg in loaded:
            if pkg.get("platform") != "openclinica3" or pkg.get("imported") is None:
                continue
            imported = pkg["imported"]
            package = getattr(imported, "package", None)
            study_id = getattr(package, "study_id", None) if package is not None else None
            form_id = getattr(imported, "form_id", None) or getattr(package, "form_id", None)
            digest = None
            if hasattr(imported, "canonical_digest"):
                digest = imported.canonical_digest()
            for occ in imported.occurrences:
                fields[(occ.source_form, occ.source_component_id)].append(
                    {
                        "occurrence": occ,
                        "persist_path": pkg.get("persist_path"),
                        "study_id": study_id or occ.source_study,
                        "form_id": form_id or occ.source_form,
                        "source_package_id": digest or pkg.get("sha256"),
                    }
                )
    return fields


def _priority(analysis_id: str) -> str:
    return hashlib.sha256(f"{SELECTION_SEED}|{analysis_id}".encode()).hexdigest()


def select_cohort(
    model: LoadedReferenceModel,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    annotations = load_occurrence_annotations()
    failed_fields = failed_field_keys()
    stage_a = index_stage_a_openclinica(model)
    candidates: list[dict[str, Any]] = []
    with (RESTRICTED / "occurrence_source_requests.csv").open(
        encoding="utf-8-sig", newline=""
    ) as handle:
        for row in csv.DictReader(handle):
            if row["platform"] != "openclinica3":
                continue
            hits = stage_a.get((row["source_form"], row["source_field_name"])) or []
            ann = annotations.get(row["analysis_id"], {})
            human = ann.get("A")
            if not hits or not human or not human.get("role"):
                continue
            occ_hit = hits[0]
            occ: SourceOccurrence = occ_hit["occurrence"]
            wording = occ.source_text_normalised or occ.source_text_original
            if not wording or not str(wording).strip():
                continue
            in_failed = (row["source_form"], row["source_field_name"]) in failed_fields
            if in_failed:
                continue
            b = ann.get("B") or {}
            candidates.append(
                {
                    "source_occurrence_id": row["analysis_id"],
                    "persisted_occurrence_id": occ.occurrence_id,
                    "study_id": occ_hit.get("study_id") or occ.source_study,
                    "form_id": occ_hit.get("form_id") or occ.source_form,
                    "form_name": occ.source_form,
                    "section_id": occ.source_section,
                    "section_name": occ.source_section,
                    "question_id": occ.source_component_id,
                    "question_text": str(wording).strip(),
                    "human_role": human["role"],
                    "human_domain": human["domain"],
                    "human_intent": human["intent"],
                    "human_reference_decision": human["decision"],
                    "human_reference_item_id": human.get("reference_item_id"),
                    "source_package_id": occ_hit.get("source_package_id"),
                    "lineage_id": row.get("lineage_id") or occ.occurrence_id,
                    "in_failed_22_pair_run": False,
                    "reviewer_b_agrees_classification": bool(
                        b
                        and b.get("role") == human["role"]
                        and b.get("domain") == human["domain"]
                        and b.get("intent") == human["intent"]
                    ),
                    "reviewer_b_agrees_routing": bool(b and b.get("decision") == human["decision"]),
                    "persist_path": occ_hit["persist_path"],
                    "priority": _priority(row["analysis_id"]),
                    "occurrence": occ,
                }
            )
    by_decision: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in candidates:
        by_decision[str(row["human_reference_decision"] or "unknown")].append(row)
    for rows in by_decision.values():
        rows.sort(key=lambda item: (item["priority"], item["source_occurrence_id"]))

    selected: list[dict[str, Any]] = []
    quotas = [
        ("reference_item", 10),
        ("potential_reference_model_gap", 10),
        ("out_of_scope", 1),
        ("insufficient_information", 1),
    ]
    used: set[str] = set()
    for decision, quota in quotas:
        pool = [row for row in by_decision.get(decision, []) if row["source_occurrence_id"] not in used]
        take = pool[:quota]
        selected.extend(take)
        used.update(row["source_occurrence_id"] for row in take)
    remaining = 30 - len(selected)
    extras = [
        row
        for row in sorted(candidates, key=lambda item: (item["priority"], item["source_occurrence_id"]))
        if row["source_occurrence_id"] not in used
        and row["human_reference_decision"] in {"reference_item", "potential_reference_model_gap"}
    ]
    selected.extend(extras[:remaining])
    selected.sort(key=lambda item: item["source_occurrence_id"])
    return selected, candidates


def write_cohort(selected: list[dict[str, Any]]) -> Path:
    path = EXPERIMENT_DIR / "cohort.csv"
    fields = [
        "source_occurrence_id",
        "study_id",
        "form_id",
        "form_name",
        "section_id",
        "section_name",
        "question_id",
        "question_text",
        "human_role",
        "human_domain",
        "human_intent",
        "human_reference_decision",
        "human_reference_item_id",
        "source_package_id",
        "lineage_id",
        "in_failed_22_pair_run",
        "selection_reason",
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in selected:
            writer.writerow(
                {
                    "source_occurrence_id": row["source_occurrence_id"],
                    "study_id": row["study_id"],
                    "form_id": row["form_id"],
                    "form_name": row["form_name"],
                    "section_id": row["section_id"],
                    "section_name": row["section_name"],
                    "question_id": row["question_id"],
                    "question_text": row["question_text"],
                    "human_role": row["human_role"],
                    "human_domain": row["human_domain"],
                    "human_intent": row["human_intent"],
                    "human_reference_decision": row["human_reference_decision"],
                    "human_reference_item_id": row["human_reference_item_id"] or "",
                    "source_package_id": row["source_package_id"],
                    "lineage_id": row["lineage_id"],
                    "in_failed_22_pair_run": "false",
                    "selection_reason": (
                        "OpenClinica Stage A reconstruction with independently reviewed "
                        "occurrence classification and routing; outside the failed 22-pair "
                        f"field set; reviewer A is the scored human reference; "
                        f"B classification agree={row['reviewer_b_agrees_classification']}; "
                        f"B routing agree={row['reviewer_b_agrees_routing']}; "
                        f"seed={SELECTION_SEED}"
                    ),
                }
            )
    return path


def build_representations(selected: list[dict[str, Any]]) -> list[dict[str, Any]]:
    built: list[dict[str, Any]] = []
    for row in selected:
        occ: SourceOccurrence = row["occurrence"]
        inventory = FactInventory(build_inventory(occ))
        w = render_arm(inventory, Condition.W)
        f = render_arm(inventory, Condition.F)
        s = render_arm(inventory, Condition.S)
        parity = parity_report(f, s)
        built.append(
            {
                **{k: v for k, v in row.items() if k != "occurrence"},
                "inventory_hash": inventory.hash(),
                "visible_fact_ids": {
                    "W": list(w.fact_ids),
                    "F": list(f.fact_ids),
                    "S": list(s.fact_ids),
                },
                "renderings": {"W": w, "F": f, "S": s},
                "parity": parity,
            }
        )
    return built


def write_parity(built: list[dict[str, Any]]) -> Path:
    path = EXPERIMENT_DIR / "representation_parity.csv"
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "source_occurrence_id",
                "f_fact_hash",
                "s_fact_hash",
                "fact_parity",
                "differences",
            ],
        )
        writer.writeheader()
        from ch5_llm_semantics.projections import normalised_fact_multiset

        for row in built:
            f_facts = normalised_fact_multiset(row["renderings"]["F"])
            s_facts = normalised_fact_multiset(row["renderings"]["S"])
            writer.writerow(
                {
                    "source_occurrence_id": row["source_occurrence_id"],
                    "f_fact_hash": hash_mapping({str(k): v for k, v in sorted(f_facts.items())}),
                    "s_fact_hash": hash_mapping({str(k): v for k, v in sorted(s_facts.items())}),
                    "fact_parity": "true" if row["parity"]["equal"] else "false",
                    "differences": json.dumps(
                        {
                            "only_in_F": row["parity"]["only_in_F"],
                            "only_in_S": row["parity"]["only_in_S"],
                        },
                        sort_keys=True,
                    )
                    if not row["parity"]["equal"]
                    else "",
                }
            )
    return path


def _present(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str) and not value.strip():
        return False
    return True


def audit_ovg_items(model: LoadedReferenceModel, item_ids: set[str]) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    wanted = item_ids or {item.standard_id for item in model.items}
    vs_by_id = {entry.value_set_id: entry for entry in model.value_sets}
    for item in model.items:
        if item.standard_id not in wanted:
            continue
        vs = vs_by_id.get(item.value_set)

        def status(explicit: bool, derivable: bool = False) -> str:
            if explicit:
                return "explicit"
            if derivable:
                return "derivable"
            return "absent"

        rows.append(
            {
                "reference_item_id": item.standard_id,
                "preferred_label": status(_present(item.preferred_label)),
                "definition": status(_present(item.definition)),
                "subject": status(_present(item.subject)),
                "observation_mode": status(_present(item.observation_mode)),
                "datatype": status(_present(item.datatype)),
                "value_set": status(vs is not None, derivable=_present(item.value_set) and vs is None),
                "unit": status(_present(item.unit)),
                "temporal_frame": status(_present(item.temporal_frame)),
                "applicability": status(_present(item.applicability)),
                "constraints": status(_present(item.value_constraints)),
                "role": status(_present(item.role)),
                "domain": status(_present(item.domain)),
                "intent": status(_present(item.intent)),
                "provenance_examples": status(
                    _present(item.example_source_fields_indicative)
                    or _present(item.evidence_forms)
                    or _present(item.indicative_evidence_fields)
                ),
                "notes": (
                    "explicit = non-empty Standard_Items cell; value_set derivable if an id "
                    "is present even when the Value_Sets sheet row is missing; no LLM inference"
                ),
            }
        )
    return rows


def write_ovg_audit(rows: list[dict[str, str]], model: LoadedReferenceModel) -> None:
    csv_path = EXPERIMENT_DIR / "ovg_reference_information_audit.csv"
    fields = [
        "reference_item_id",
        "preferred_label",
        "definition",
        "subject",
        "observation_mode",
        "datatype",
        "value_set",
        "unit",
        "temporal_frame",
        "applicability",
        "constraints",
        "role",
        "domain",
        "intent",
        "provenance_examples",
        "notes",
    ]
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    counts: dict[str, Counter[str]] = defaultdict(Counter)
    for row in rows:
        for key in fields:
            if key in {"reference_item_id", "notes"}:
                continue
            counts[key][row[key]] += 1
    dim_support = {
        "D1": "supported when preferred_label and definition are explicit",
        "D2": "supported only when subject is explicit; otherwise unknown must not be penalised",
        "D3": "supported only when observation_mode is explicit; otherwise unknown must not be penalised",
        "D4": "supported when datatype is explicit; value_set explicit/derivable strengthens it",
        "D4q": "conditional on D4=incompatible; requires source and reference value-domain evidence",
        "D5": "supported only when temporal_frame is explicit; otherwise unknown must not be penalised",
        "D6": "supported only when applicability is explicit; otherwise unknown must not be penalised",
        "D7": "contextual only; excluded from correspondence",
    }
    lines = [
        "# OVG reference-side information summary",
        "",
        f"Workbook: `{WORKBOOK.name}` version `{model.binding.framework_version}`.",
        f"Items audited: {len(rows)} (cohort-relevant candidates plus human-selected reference items).",
        "",
        "## Field coverage",
        "",
        "| field | explicit | derivable | absent |",
        "|---|---:|---:|---:|",
    ]
    for key in fields:
        if key in {"reference_item_id", "notes"}:
            continue
        lines.append(
            f"| {key} | {counts[key]['explicit']} | {counts[key]['derivable']} | {counts[key]['absent']} |"
        )
    lines.extend(["", "## Dimension support", ""])
    for dim, note in dim_support.items():
        lines.append(f"- **{dim}**: {note}")
    lines.extend(
        [
            "",
            "If a dimension's required reference-side field is `absent` for the candidate, "
            "an LLM `unknown` on that dimension is not a technical failure and is not scored "
            "as a routing error.",
        ]
    )
    (EXPERIMENT_DIR / "ovg_reference_information_summary.md").write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )


def _tokenize(text: str) -> list[str]:
    return [tok for tok in re.findall(r"[a-z0-9]+", text.casefold()) if tok]


def _tfidf_rank(query: str, documents: list[tuple[str, str]], k: int) -> list[tuple[str, float]]:
    q_tokens = _tokenize(query)
    if not q_tokens or not documents:
        return []
    df: Counter[str] = Counter()
    tfs: list[Counter[str]] = []
    for _, doc in documents:
        tf = Counter(_tokenize(doc))
        tfs.append(tf)
        df.update(tf.keys())
    n = len(documents)
    qtf = Counter(q_tokens)

    def vec(tf: Counter[str]) -> dict[str, float]:
        return {
            term: (1 + math.log(count)) * math.log((1 + n) / (1 + df[term]))
            for term, count in tf.items()
        }

    qv = vec(qtf)
    qn = math.sqrt(sum(v * v for v in qv.values())) or 1.0
    scored: list[tuple[str, float]] = []
    for (doc_id, _), tf in zip(documents, tfs, strict=True):
        dv = vec(tf)
        dn = math.sqrt(sum(v * v for v in dv.values())) or 1.0
        dot = sum(qv.get(term, 0.0) * value for term, value in dv.items())
        scored.append((doc_id, dot / (qn * dn)))
    scored.sort(key=lambda item: (-item[1], item[0]))
    return scored[:k]


def build_candidate_pools(
    built: list[dict[str, Any]],
    model: LoadedReferenceModel,
    all_oc_index: dict[tuple[str, str], list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    ovg_docs = [
        (
            item.standard_id,
            " ".join(
                filter(
                    None,
                    [
                        item.preferred_label,
                        item.canonical_name,
                        item.definition,
                        item.role,
                        item.domain,
                        item.intent,
                    ],
                )
            ),
        )
        for item in model.items
    ]
    repo_docs: list[tuple[str, str, dict[str, Any]]] = []
    seen_occ: set[str] = set()
    for hits in all_oc_index.values():
        for hit in hits:
            occ: SourceOccurrence = hit["occurrence"]
            if occ.occurrence_id in seen_occ:
                continue
            seen_occ.add(occ.occurrence_id)
            text = occ.source_text_normalised or occ.source_text_original or ""
            repo_docs.append(
                (
                    occ.occurrence_id,
                    str(text),
                    {
                        "occurrence_id": occ.occurrence_id,
                        "form": occ.source_form,
                        "section": occ.source_section,
                        "question_id": occ.source_component_id,
                        "wording": str(text),
                    },
                )
            )
    repo_lookup = {item[0]: item[2] for item in repo_docs}
    repo_tfidf = [(item[0], item[1]) for item in repo_docs]
    pools = []
    for row in built:
        wording = row["question_text"]
        ovg = _tfidf_rank(wording, ovg_docs, 5)
        same = []
        cross = []
        ranked = _tfidf_rank(wording, repo_tfidf, 40)
        source_occ = row["persisted_occurrence_id"]
        source_form = row["form_name"]
        for occ_id, score in ranked:
            meta = repo_lookup[occ_id]
            if occ_id == source_occ:
                continue
            payload = {**meta, "score": round(score, 6)}
            if meta["form"] == source_form and len(same) < 5:
                same.append(payload)
            elif meta["form"] != source_form and len(cross) < 5:
                cross.append(payload)
            if len(same) >= 5 and len(cross) >= 5:
                break
        pools.append(
            {
                "source_occurrence_id": row["source_occurrence_id"],
                "ovg_candidates": [
                    {"reference_item_id": item_id, "score": round(score, 6)}
                    for item_id, score in ovg
                ],
                "same_upload": same,
                "cross_repository": cross,
                "retrieval": "wording_tfidf_fixed_before_wfs",
            }
        )
    path = EXPERIMENT_DIR / "candidate_pools.jsonl"
    with path.open("w", encoding="utf-8") as handle:
        for row in pools:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    return pools


def write_artefact_inventory(model: LoadedReferenceModel) -> Path:
    items = [
        (
            str(WORKBOOK),
            model.binding.framework_version,
            "OVG CRF Reference Model v1.7-RC1",
            True,
        ),
        (
            str(WORK_RETRO / "stage_a_index.json"),
            "stage-a-primary-prep",
            "Corrected Stage A persist index",
            True,
        ),
        (
            str(RESTRICTED / "occurrence_annotations_by_reviewer.jsonl"),
            "existing 2026-08-24 reviewer packets",
            "Independently reviewed role/domain/intent and routing",
            True,
        ),
        (
            str(RESTRICTED / "occurrence_source_requests.csv"),
            "ch5-retrospective-20260909-v1",
            "Occurrence identity / form / field join keys",
            True,
        ),
        (
            "src/ch5_llm_semantics/projections.py",
            "ch5-projections-1.0.0",
            "W/F/S inventory and F/S parity",
            True,
        ),
        (
            "src/ch5_llm_semantics/instrument.py",
            "ch5-instrument-adapter-1.0.0",
            "Frozen D1-D7/D4q instrument from the workbook",
            True,
        ),
        (
            "src/ovg_crf_mapper/correspondence/deriver.py",
            "correspondence-1.0.0",
            "v1.7-RC1 correspondence predicates",
            True,
        ),
        (
            "src/ch5_llm_semantics/providers.py",
            "ch5-provider-interface-1.2.0",
            "Ollama structured-output wrapper and D4q JSON schema",
            True,
        ),
        (
            "src/ch5_llm_semantics/predicates.py",
            "ch5-predicate-adapter-1.0.0",
            "D4q invocation and evidence-pointer validation",
            True,
        ),
        (
            "src/ch5_llm_semantics/fidelity.py",
            "ch5-input-fidelity-1.3.0",
            "Prior input-fidelity comparators (not re-run on the failed ledger)",
            True,
        ),
        (
            str(WORK_RETRO / "ledger.sqlite3"),
            "ch5_llm_retrospective_reviewed_v1-ollama-qwen3.6-27b",
            "Superseded failed 22-pair run; not reused",
            False,
        ),
    ]
    lines = [
        "# Artefact inventory",
        "",
        "Supplementary experiment `ch5_supplementary_repository_wfs_v1`.",
        "The superseded run `ch5_llm_retrospective_reviewed_v1-ollama-qwen3.6-27b` is listed only as excluded.",
        "",
        "| path | version/identifier | purpose | reused unchanged | sha256 |",
        "|---|---|---|---|---|",
    ]
    for path, version, purpose, reused in items:
        full = Path(path)
        if not full.is_absolute():
            full = REPO_ROOT / path
        digest = hash_file(full) if full.is_file() else "not_a_single_file"
        lines.append(
            f"| `{path}` | {version} | {purpose} | {'yes' if reused else 'no — excluded'} | `{digest}` |"
        )
    lines.extend(
        [
            "",
            f"Workbook checksum (binding): `{model.binding.workbook_checksum}`.",
            "Classification vocabularies are loaded from workbook sheet `Classification_Vocab` "
            f"(roles={len(model.roles)}, domains={len(model.domains)}, intents={len(model.intents)}).",
        ]
    )
    path = EXPERIMENT_DIR / "artefact_inventory.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path
