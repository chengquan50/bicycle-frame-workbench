"""Resolve CAD drawing units from the source drawing and a user-confirmed import."""
import re
import unicodedata


CAD_UNITS = {1:("in",25.4),2:("ft",304.8),4:("mm",1.),5:("cm",10.),6:("m",1000.)}
MM_PER_UNIT = dict(CAD_UNITS.values())
_NAMES = {"mm":r"毫米|公厘|mm|millimet(?:er|re)s?",
          "cm":r"厘米|公分|cm|centimet(?:er|re)s?",
          "m":r"米|公尺|m|met(?:er|re)s?",
          "in":r"英寸|吋|inches|inch|in", "ft":r"英尺|feet|foot|ft"}
_UNIT = "(?:"+"|".join(_NAMES.values())+r")(?![a-z])"
_NOTE = re.compile(r"(?:\bdrawing\s+units?|(?:^|[;,，。；])\s*units?)\s*(?:are|is|in|=|:)?\s*(?P<unit>"+_UNIT+r")|"
                   r"(?:\b(?:all|drawing)\s+|(?:^|[;,，。；])\s*)dimensions\s+(?:are\s+)?in\s+(?P<dimensions>"+_UNIT+r")|"
                   r"(?:图纸|图面|绘图|圖紙|圖面|繪圖|(?:^|[;,，。；])\s*)(?:尺寸|長度|长度)?"
                   r"[单單]位\s*(?:[:=]|为|為|是)?\s*(?P<cn>"+_UNIT+")",re.I)
_DECLARATION = re.compile(r"(?:按|采用|使用|改用|改为|改成|确认为|确认是|"
                          r"(?:图纸|绘图|长度|尺寸)?单位\s*(?:[=:]|为|是|用|按|设为)?|"
                          r"\b(?:use|set\s+(?:the\s+)?units?\s+to|confirmed?\s+(?:as|in))\s+)\s*("+_UNIT+")",re.I)


def _text(value):
    return unicodedata.normalize("NFKC",value).strip()


def _canonical(name):
    return next(k for k,pattern in _NAMES.items() if re.fullmatch(pattern,name,re.I))


def confirmation_from_messages(messages, source_sha256):
    """Recognize an explicit user's unit choice. A dimension or a model guess cannot set it."""
    if not isinstance(source_sha256,str) or not re.fullmatch(r"[0-9a-f]{64}",source_sha256):
        return None
    for msg in reversed(messages):
        if not isinstance(msg,dict) or msg.get("role")!="user" or not isinstance(msg.get("content"),str):
            continue
        text=_text(msg["content"]).lower()
        if re.search(r"还是|或者|\bor\b",text):
            continue
        names=[]
        for clause in re.split(r"[。;；,，\n]",text):
            clause=clause.strip()
            if re.search(r"不是|并非|别用|不用|不要|不确定|未确认|不清楚|也许|可能|是否|还是|或者|[吗么]|\b(?:not|maybe|or)\b",clause):
                continue
            if "?" in clause and not re.search(r"(?:告诉|说过|确认过|已经)[^?]{0,20}单位",clause):
                continue
            bare=re.fullmatch("("+_UNIT+r")[.!！]?",clause)
            names.extend([bare.group(1)] if bare else _DECLARATION.findall(clause))
        if names and len({_canonical(n) for n in names})==1:
            return {"unit":_canonical(names[-1]),"source_sha256":source_sha256}
    return None


def bound_unit(confirmation, source_sha256):
    if confirmation is None:
        return None
    if (not isinstance(confirmation,dict) or confirmation.get("source_sha256")!=source_sha256
            or confirmation.get("unit") not in MM_PER_UNIT):
        raise ValueError("已保存的单位与当前原图不匹配，请在当前图纸上重新设置。")
    return confirmation["unit"]


def drawing_unit_info(path, confirmed_unit=None):
    from frame_agent_evidence import drawing_snapshot
    scan,rows=drawing_snapshot(path)
    code=scan.get("units_code")
    header=CAD_UNITS.get(code)
    result={"header_code":code,"header_units":scan.get("units"),"unit":None,"source":None}
    if code not in (None,0) and header is None:
        return dict(result,status="unsupported",detail=f"当前不支持原图 $INSUNITS={code}。")
    notes={}
    for row in rows:
        if row.get("type") not in ("TEXT","MTEXT","ATTRIB","ATTDEF"):
            continue
        label=row.get("text_excerpt","")
        label=re.sub(r"\\[fF][^;]*;|\\[cC]\d+;","",label).replace("\\P"," ").replace("{","").replace("}","")
        for match in _NOTE.finditer(_text(label)):
            name=match.group(match.lastgroup)
            notes.setdefault(_canonical(name),row["handle"])
    if notes:
        result["note_handles"]=notes
    sources=set(notes)
    if header:
        sources.add(header[0])
    if confirmed_unit:
        sources.add(confirmed_unit)
    if len(sources)>1:
        facts=[]
        if header:
            facts.append(f"$INSUNITS={header[0]}")
        facts.extend(f"图签 {handle}={unit}" for unit,handle in notes.items())
        if confirmed_unit:
            facts.append("用户确认="+confirmed_unit)
        return dict(result,status="conflict",detail="图纸单位有冲突："+"，".join(facts)+"。请核对文件及单位设置。")
    if not sources:
        return dict(result,status="unconfirmed",detail="原图没有声明单位。请确认该图按 mm、cm、m、in 或 ft 中哪个单位建模。")
    unit=sources.pop()
    source="$INSUNITS" if header else "user_confirmed" if confirmed_unit else "drawing_note"
    return dict(result,status="resolved",unit=unit,source=source,mm_per_unit=MM_PER_UNIT[unit])
