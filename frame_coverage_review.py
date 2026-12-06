"""Associate the original drawing inventory with independent STEP readback results."""

from collections import Counter, defaultdict


_PRIORITY = {"revision_note":0, "table_row":1, "component_record":2, "machining_note":3,
             "named_block":4, "isolated_contour":5, "detail_block":6, "component_note":7,
             "leader":8,"external_reference":9,"material_note":10}


def source_order(row):
    return (not row["requires_review"],not _has_quantity(row),_PRIORITY.get(row["kind"],20),row["id"])


def inventory_page(inventory, offset=0, limit=8):
    if type(offset) is not int or offset < 0 or type(limit) is not int or limit < 1:
        raise ValueError("offset 须为非负整数，limit 须为正整数。")
    limit = min(limit, 32)
    ordered = sorted(inventory["items"], key=source_order)
    page = []
    for source in ordered[offset:offset + limit]:
        item = dict(source)
        # Bound large block definitions while preserving the source ID and exact totals.
        for key, maximum in (("leaf_handles", 32), ("handles", 32), ("locations", 12)):
            values = item.get(key, [])
            if len(values) > maximum:
                item[key + "_total"] = len(values)
                item[key] = values[:maximum]
        page.append(item)
    next_offset = offset + len(page)
    return {"items": page, "total": len(ordered), "offset": offset, "limit": limit,
            "next_offset": next_offset if next_offset < len(ordered) else None,
            "review_count": sum(row["requires_review"] for row in ordered),
            "scope": inventory.get("scope", ""), "complete_scan": inventory.get("complete_scan")}


def validate_review(records, inventory, allowed_targets):
    if not isinstance(records, list):
        raise ValueError("evidence_review 须为数组。")
    ids = {item["id"] for item in inventory["items"]}
    allowed = set(allowed_targets)
    misplaced = list(dict.fromkeys(r["id"] for r in records if isinstance(r,dict)
                      and isinstance(r.get("id"),str) and r["id"] not in ids))
    if misplaced:
        examples=", ".join(sorted(ids)[:5])
        raise ValueError("evidence_review.id 必须取自当前原图的 coverage 清单。下列 ID 均不在该清单："
                         +", ".join(misplaced[:32])+"。请从本批移除这些记录，然后用 "
                         "inspect_frame_details(family='coverage') 读取图纸条目；当前图的有效 ID 包括 "
                         +examples+"。附件选择填 include_features，已选择的附件 ID 可填入对应图纸条目的 targets。")
    seen = set()
    result = []
    for index, record in enumerate(records):
        if not isinstance(record, dict):
            raise ValueError(f"evidence_review[{index}] 须为对象。")
        uid, decision = record.get("id"), record.get("decision")
        unknown = set(record) - {"id", "decision", "reason", "targets"}
        if unknown:
            raise ValueError(f"evidence_review[{index}] {uid!r} 包含未定义字段 {sorted(unknown, key=str)!r}。")
        if not isinstance(uid, str) or uid not in ids or uid in seen:
            raise ValueError(f"evidence_review[{index}] 的原图证据 ID 缺失或重复：{uid!r}。同一图纸条目只需提交一次。")
        if decision not in ("linked", "unlocated", "omitted", "not_part"):
            raise ValueError(f"{uid} 的 decision 无效。")
        reason = record.get("reason")
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 1000:
            raise ValueError(f"{uid} 需要根据原图给出 1 至 1000 字的判断依据。")
        targets = record.get("targets", [])
        if (not isinstance(targets, list)
                or any(not isinstance(t, str) or t not in allowed for t in targets)
                or len(set(targets)) != len(targets)):
            raise ValueError(f"evidence_review[{index}] {uid} 的 targets={str(targets)[:180]} 包含无效值或重复。"
                             f"请使用本次实际选中的目标 ID：{', '.join(sorted(allowed))}。")
        if bool(targets) != (decision == "linked"):
            raise ValueError(f"evidence_review[{index}] {uid} decision={decision!r}, targets={targets!r}。"
                             f"只有 linked 应提供建模目标，且至少一个。可用目标：{', '.join(sorted(allowed))}。")
        seen.add(uid)
        result.append({"id": uid, "decision": decision, "reason": reason.strip(), "targets": list(targets)})
    return result


def _has_quantity(source):
    return (source.get("quantity") is not None or bool(source.get("quantity_changes"))
            or bool(source.get("stated_quantities")))


def _source_match(source, check):
    """Require localized geometric source addresses. A text/annotation handle proves no shape."""
    checked = set(check.get("handles", []))
    if source["kind"] == "isolated_contour":
        contour = set(source.get("handles", []))
        return bool(contour and contour <= checked)
    if source["kind"] not in ("named_block", "detail_block"):
        return False
    instances = set(source.get("handles", []))
    leaves = set(source.get("leaf_handles", []))
    return bool(instances and leaves and instances <= checked and leaves <= checked)


def _verified_profile(source, check):
    # The profile auditor re-registers the DXF in a separate CAD process before STEP readback.
    measurements = check["measured"].get("checks", [])
    registration = check.get("source_registration") or {}
    refs = [ref for ref in check.get("source_refs", []) if ref.get("role") in ("profile", "outline", "hole")]
    profile_handles = {h for ref in refs for h in (ref["handle"], *(n["handle"] for n in ref["placement"]))}
    return bool(_source_match(source, {"handles": profile_handles}) and registration.get("lateral_basis")
                and registration["lateral_basis"] != "model_interpreted" and measurements
                and all(row.get("passed") is True and row.get("expected") is not None
                        and row.get("measured") is not None for row in measurements))


def _linked_status(source, targets, by_target):
    if not targets:
        return "partial", "尚无可独立实测的目标。"
    matched = []
    for target in targets:
        rows = by_target.get(target, [])
        if (not rows or any(row.get("status") != "matched" or not row.get("measured") for row in rows)):
            return "partial", "所选目标中有缺少 STEP 实测、实测不符或仍待确认的项目。"
        matched.extend(rows)
    if _has_quantity(source):
        return "partial", "目标已回读，原图指定的实物数量及其逐件对应关系仍待独立核验。"
    if source.get("occurrences", 1) != 1:
        return "partial", "目标已回读，多处图元放置与实物的逐一对应或跨视图去重仍待核验。"
    # Raw symbol measurements calculate the source position/shape independently of the approved
    # feature list. Link them to the actual STEP object measured for each approved target.
    raw_symbols = [row for handle in source.get("handles", [])
                   for row in by_target.get("symbol-" + handle, [])
                   if row.get("status") == "matched" and row.get("expected") and row.get("measured")
                   and _source_match(source, row)]
    components = {row["measured"].get("component") for row in raw_symbols}
    components.discard(None)
    if not all(_source_match(source, row) and (
            _verified_profile(source, row) or row["measured"].get("component") in components)
            for row in matched):
        return "partial", "目标已回读；现有测量未逐项验证这条原图证据的几何、文字或加工要求。"
    finding = "单处图形的位置和几何图元可追溯至目标，目标已通过 STEP 实测。"
    if any((r.get("source_registration") or {}).get("span_association") == "model_selected_at_matching_station"
           for r in matched):
        finding += "辅助视图端边由模型在相符站位选取，其归属仍是模型判断。"
    return "geometry_linked", finding


def _missing_inner_rings(source, profiles):
    if source["kind"] != "isolated_contour":
        return None
    outlines = set(source["outline_handles"])
    for check in profiles:
        refs = check.get("source_refs", [])
        outline = {r["handle"] for r in refs if r.get("role") == "outline" and not r.get("placement")}
        if outline != outlines:
            continue
        holes = {r["handle"] for r in refs if r.get("role") == "hole" and not r.get("placement")}
        missing = [group for group in source["inner_handles"] if not set(group) <= holes]
        if missing:
            return {"code": "missing_source_holes", "target": check["id"], "missing_inner_handles": missing}
    return None


def compare_source(inventory, reviewed, checks):
    """An explanation is a model decision; only matched STEP measurements can link geometry."""
    by_source = {row["id"]: row for row in reviewed}
    by_target = defaultdict(list)
    for row in checks:
        by_target[row["id"]].append(row)
    profiles = [r for r in checks if r.get("source_refs") and r.get("source_registration")]
    counts = Counter(dict.fromkeys(("context", "unreviewed", "deferred", "omitted",
                                    "classified_context", "partial", "geometry_linked"), 0))
    items = []
    for source in inventory["items"]:
        review = by_source.get(source["id"], {})
        decision = review.get("decision")
        outstanding = True
        if not decision:
            if source["requires_review"]:
                status, finding = "unreviewed", "尚无针对这条原图证据的模型判断。"
            else:
                status, finding, outstanding = "context", "原图中的参考信息。", False
        elif decision == "not_part":
            status, finding = "classified_context", "模型将其判为背景、重复投影或非独立零件。"
            outstanding = source["requires_review"]
            if outstanding:
                finding += "这项排除尚无独立证据确认，仍保留供核查。"
        elif decision == "unlocated":
            status, finding = "deferred", "模型尚未确定原图中该项的定位或形状。"
        elif decision == "omitted":
            status, finding = "omitted", "模型记录了本次未建的项目。"
        elif decision == "linked":
            status, finding = _linked_status(source, review["targets"], by_target)
            outstanding = status != "geometry_linked"
        else:
            raise ValueError(f"无效审阅决策：{decision!r}")
        item = {**source, **review, "status": status, "outstanding": outstanding, "finding": finding}
        hint = _missing_inner_rings(source, profiles)
        if hint:
            item.update(retry_hint=hint, outstanding=True)
        counts[status] += 1
        if decision == "linked":
            targets = review["targets"]
            measured = {target: [r["measured"] for r in by_target.get(target, [])
                                 if r.get("status") == "matched" and r.get("measured")]
                        for target in targets}
            components = {m["component"] for measurements in measured.values() for m in measurements
                          if isinstance(m.get("component"), str) and m["component"]}
            anonymous = [t for t, rows in measured.items()
                         if any(m.get("matching_solids") == 1 and not m.get("component") for m in rows)]
            item["target_readback"] = {"target_count": len(targets),
                                       "matched_targets": [t for t, values in measured.items() if values],
                                       "distinct_named_component_count": len(components),
                                       "components": sorted(components),
                                       "unique_unlabeled_step_match_for_targets": anonymous,
                                       "scope": "各目标的 STEP 实测，仅在有部件名时去重；不证明注记数量或重复视图的归属。"}
        items.append(item)
    outstanding = sum(row["outstanding"] for row in items)
    scan_complete = inventory.get("complete_scan")
    return {"items": items, "counts": dict(counts), "outstanding": outstanding,
            "status": "incomplete" if outstanding or scan_complete is False else "reviewed",
            "complete_scan": scan_complete, "scope": inventory.get("scope", "")}
