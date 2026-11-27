import csv
import io
import re

from .case import FACTS
from .changes import ChangeError, validate_updates


HEADERS = ("字段", "值", "依据")
BOOLEAN_VALUES = {"是": True, "否": False, "true": True, "false": False, "待确认": None}


def read_facts_csv(filename, content):
    if not isinstance(filename, str) or not 1 <= len(filename.strip()) <= 160:
        raise ChangeError("请提供 CSV 文件名。")
    if not isinstance(content, str) or len(content.encode("utf-8")) > 32768:
        raise ChangeError("CSV 文件最多支持 32 KB。")
    reader = csv.reader(io.StringIO(content.lstrip("\ufeff"), newline=""), strict=True)
    labels = {spec.label: key for key, spec in FACTS.items()}
    evidence = {}
    try:
        header = next(reader, [])
        if tuple(cell.strip() for cell in header) != HEADERS:
            raise ChangeError("CSV 表头应为「字段,值,依据」。可以下载模板后填写。")
        while True:
            line = reader.line_num + 1
            row = next(reader, None)
            if row is None:
                break
            if not row or (len(row) == 1 and not row[0].strip()):
                continue
            if len(row) != len(HEADERS):
                raise ChangeError(f"第 {line} 行需要三列，含逗号的单元格请加双引号。")
            label, raw, note = (cell.strip() for cell in row)
            key = labels.get(label, label)
            if key not in FACTS or key in evidence:
                raise ChangeError(f"第 {line} 行字段未知或重复：{label}。")
            if not (1 <= len(note) <= 400):
                raise ChangeError(f"第 {line} 行需要填写 1 到 400 字的依据。")
            if FACTS[key].unit:
                number = raw.removesuffix(FACTS[key].unit).strip()
                if not re.fullmatch(r"[0-9]{1,7}", number) or int(number) > 1_000_000:
                    raise ChangeError(f"第 {line} 行「{label}」需要 0 至 1000000 的整数。")
                value = int(number)
            else:
                if raw.lower() not in BOOLEAN_VALUES:
                    raise ChangeError(f"第 {line} 行「{label}」可以填是、否或待确认。")
                value = BOOLEAN_VALUES[raw.lower()]
            evidence[key] = {"line": line, "note": note, "value": value}
    except csv.Error as error:
        raise ChangeError(f"第 {reader.line_num} 行 CSV 格式有误，请检查引号和分隔符。") from error
    validate_updates({key: row["value"] for key, row in evidence.items()})
    return evidence
