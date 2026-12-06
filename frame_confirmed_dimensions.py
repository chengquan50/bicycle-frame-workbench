"""Keep explicit user-provided dimensions distinct from measurements of the drawing."""
import math
import re
import unicodedata


FIELDS = {"bb_id":"五通内径", "bb_od":"五通外径", "bb_width":"五通宽度", "rear_spacing":"后开档",
          "dropout_thickness":"叉片厚度", "dropout_slot":"轴槽宽度", "seat_wall":"座管壁厚"}


def bound_dimensions(record, source_sha):
    if not isinstance(record, dict) or record.get("source_sha256") != source_sha:
        return {}
    values = record.get("values_mm")
    if not isinstance(values, dict):
        return {}
    return {k:v for k,v in values.items() if k in FIELDS and type(v) in (int,float) and math.isfinite(v) and v>0}


def explicit_dimensions(message):
    """A direct, named value in mm. Never infer consent from an assistant's proposed option."""
    values = {}
    conflicts = set()
    for clause in re.split(r"[。；;！!\n]", unicodedata.normalize("NFKC", message)):
        if re.search(r"\?|？|还是|或者|可能|例如|假如|不确定|是否|不要|暂不|并非|不[是用按取]|取消|若|如果|\bor\b", clause, re.I):
            continue
        for key, label in FIELDS.items():
            field = f"(?:{label}|{key})"
            number = r"\s*[ØøΦφ]?\s*(\d+(?:\.\d+)?)\s*(?:mm\b|毫米)"
            pattern = field + r"\s*(?:按|取|指定为|确认为|确定为|采用|为|是|=|:)\s*" + number
            matches = re.findall(pattern, clause, re.I)
            numbers={float(s) for s in matches}
            if len(numbers)>1:
                conflicts.add(key)
            if len(numbers)==1:
                value=numbers.pop()
                if key in values and values[key]!=value:
                    conflicts.add(key)
                if value>0 and math.isfinite(value):
                    values[key]=value
    return {k:v for k,v in values.items() if k not in conflicts}
