"""The new-drawing workbench's source-bound prebuild decision ledger."""
from collections import Counter
import hashlib
import json

from frame_coverage_review import source_order, validate_review


def _ordered(inventory):
    return sorted((r for r in inventory["items"] if r["requires_review"]), key=source_order)


def _card(row):
    result = {k:row[k] for k in ("id","kind","quantity") if k in row}
    result["label"]=row.get("label","")[:220]
    for field in ("quantity_changes","stated_quantities"):
        if field in row:
            result[field]=[{k:v for k,v in item.items() if k in ("previous","current","count")}
                           for item in row[field][:4]]
            if len(row[field])>4:
                result[field+"_total"]=len(row[field])
    if row.get("locations"):
        place=row["locations"][0]
        result["location"]={k:place[k] for k in ("handle","xy","bounds","insert_xy") if k in place}
    result["handles"] = row.get("handles", [])[:5]
    return result


def intake(inventory, sha, units):
    ordered = _ordered(inventory)
    return {"stage":"source_intake", "status":"surveyed", "source_sha256":sha,
            "units":units, "required_sources":len(ordered),
            "revision_note_count":sum(r["kind"]=="revision_note" for r in ordered),
            "priority_items":[_card(r) for r in ordered[:5]],
            "next_action":"先区分主视、辅助视图和适用版次，再用图元提交主体方案。"}


def merge_sources(inventory, previous, versions, updates, allowed):
    rows = {r["id"]:r for r in inventory["items"]}
    def version(row):
        return hashlib.sha256(json.dumps(row,sort_keys=True,ensure_ascii=False,
                                         separators=(",",":")).encode("utf8")).hexdigest()
    valid = {}
    for r in previous:
        uid = r["id"]
        if uid in rows and versions.get(uid)==version(rows[uid]) and set(r.get("targets",[])) <= set(allowed):
            valid[uid] = r
    for r in validate_review(updates, inventory, allowed):
        valid[r["id"]] = r
    return list(valid.values()), {uid:version(rows[uid]) for uid in valid}


def review_pipeline(inventory, source_review, method_review, feature_decisions, source_sha, plan_sha,
                    stage="prebuild", *, assumptions=None, members=(), pending_confirmation=()):
    ordered = _ordered(inventory)
    decisions = {r["id"]:r for r in source_review}
    source_open = [r for r in ordered if r["id"] not in decisions]
    source_deferred = [r["id"] for r in ordered if decisions.get(r["id"],{}).get("decision") in ("unlocated","omitted")]
    methods = method_review.get("items", [])
    method_open = [r for r in methods if r["status"]=="needs_review"]
    from frame_drawing_apprentice import TOPIC_FIELDS
    operations=[{"topic":topic,"field":TOPIC_FIELDS[topic],
                 "inspect":{"family":"methods","topic":topic,"plan_sha256":"current"}}
                for topic in dict.fromkeys(r.get("topic") for r in method_open) if topic in TOPIC_FIELDS]
    feature_open = [uid for uid,r in feature_decisions.items() if not r["included"] and not r["exclude_reason"]]
    outstanding = [r["id"] for r in source_open] + [r["id"] for r in method_open] + feature_open
    deferred = source_deferred + [r["id"] for r in methods if r["status"]=="deferred"]
    assumptions=assumptions or {}
    prioritized=sorted(assumptions,key=lambda uid:assumptions[uid] not in pending_confirmation)
    axes=[{"member":f"member-{index}","name":m["name"],"axes":m["unverified_finished_axes"],
           "stock_od_mm":m.get("stock_od_mm")} for index,m in enumerate(members,1) if m.get("unverified_finished_axes")]
    incomplete = not inventory.get("complete_scan",True) or bool(method_review.get("unassessed")) or bool(assumptions) or bool(axes)
    status = "awaiting_review" if outstanding else "partial" if deferred or incomplete else "reviewed"
    return {"stage":stage,"status":status,"source_sha256":source_sha,"plan_sha256":plan_sha,
            "counts":{"required_sources":len(ordered),"reviewed_sources":len(ordered)-len(source_open),
                      "source_by_kind":dict(Counter(r["kind"] for r in ordered)), "method_candidates":len(methods),
                      "methods_by_status":dict(Counter(r["status"] for r in methods)),
                      "engineering_assumptions":len(assumptions),
                      "pending":len(outstanding),"deferred":len(deferred)},
            "pending_ids":outstanding,"deferred_ids":deferred,"priority_items":[_card(r) for r in source_open[:8]],
            "priority_page":{"shown":min(len(source_open),8),"remaining_sources":len(source_open),
                             "all_source_rows":len(inventory["items"]),"tool":"inspect_frame_details",
                             "family":"coverage","offset":0,"limit":8},
            "method_items":[{k:r[k] for k in ("id","topic","part","status","station_basis") if k in r}
                            for r in sorted(methods,key=lambda r:r["status"]!="needs_review")[:12]],
            "operations_to_review":operations,
            "features_without_decision":feature_open, "unassessed_methods":method_review.get("unassessed",{}),
            "engineering_assumptions":{"ids":prioritized,
                "items":[{"id":uid,"finding":assumptions[uid][:240]} for uid in prioritized[:5]],
                "unverified_finished_axes":axes,
                "scope":"这些已声明的工程近似保留在交付中；回读只能核实按该假设构造的几何。"},
            "source_scan_complete":inventory.get("complete_scan",True),
            "next_action":("先用 inspect_frame_details 查 operations_to_review 的方法页，选择本图有证据的构件，以 "
                           "submit_frame_plan 的 base_plan_sha256=current 加相应 field 真正加入几何方案。新方案返回后再构建。"
                           if operations else "")+"用 coverage 分页读原图、methods 查候选，用 build_frame.evidence_review / method_decisions / "
                          "exclude_reasons 记出处和去向。build_scope=review_only 可分批保存；确实难定位时可用 "
                          "build_scope=partial 生成列明未决事项的草模，无需逐项向用户确认。"}
