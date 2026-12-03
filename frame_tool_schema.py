"""Common input definitions for the two drawing tool catalogs."""

def _tool(name, description, properties=None):
    return {"type": "function", "function": {"name": name, "description": description,
            "parameters": {"type": "object", "properties": properties or {}, "additionalProperties": False}}}


INSPECT_TOOL = _tool("inspect_drawing", "读取所选 DWG/DXF，默认分页读尺寸。以 geometry 模式按实体/插入块句柄或视图范围查找图线，展开嵌套块到图面坐标。",
          {"mode": {"type": "string", "enum": ["dimensions", "geometry"]},
           "handles": {"type": "array", "maxItems": 32, "items": {"type": "string"},
                       "description": "geometry 模式下的十六进制实体句柄；插入块句柄匹配其子图元"},
           "bounds": {"type": "array", "minItems": 4, "maxItems": 4, "items": {"type": "number"},
                      "description": "geometry 模式下图面坐标窗口 [xmin,ymin,xmax,ymax]"},
           "offset": {"type": "integer", "minimum": 0, "description": "筛选后结果的起始位置，从 0 起"},
           "limit": {"type": "integer", "minimum": 1, "maximum": 32}})
