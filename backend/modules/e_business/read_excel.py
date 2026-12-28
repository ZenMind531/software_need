"""读取 Sheet1 的面料特点，保留 Excel 行号和原文。"""

from pathlib import Path

from openpyxl import load_workbook


def read_fabrics(path):
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        sheet = workbook["Sheet1"]
        headers = [cell.value for cell in sheet[1]]
        if headers.count("面料特点") != 1:
            raise ValueError("Sheet1 首行应有且只有一列“面料特点”")
        column = headers.index("面料特点") + 1

        rows = []
        values = sheet.iter_rows(
            min_row=2, min_col=column, max_col=column, values_only=True
        )
        for number, (value,) in enumerate(values, start=2):
            original = "" if value is None else str(value)
            rows.append({"row": number, "original": original})
        return rows
    finally:
        workbook.close()


if __name__ == "__main__":
    project = Path(__file__).resolve().parents[3]
    rows = read_fabrics(project / "data/原始样例数据.xlsx")
    for item in rows:
        print(f"第{item['row']}行：{item['original'] or '（空白）'}")

    unique = {item["original"] for item in rows if item["original"].strip()}
    print(f"共 {len(rows)} 行，{len(unique)} 种不同的非空面料描述")
