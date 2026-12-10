"""Turn fresh coverage XML into a reviewable inventory of missing lines and functions."""
import argparse
import ast
from pathlib import Path
import xml.etree.ElementTree as ET


def report(xml_path, root):
    tree = ET.parse(xml_path).getroot()
    rows = [f"Line coverage: {float(tree.attrib['line-rate']):.1%}", "",
            "Generated from this test run. Missing lines include untested branches inside otherwise tested functions.", ""]
    for item in tree.findall(".//class"):
        missing = {int(line.attrib["number"]) for line in item.findall("lines/line") if line.attrib["hits"] == "0"}
        if not missing:
            continue
        filename = item.attrib["filename"]
        root = Path(root)
        candidates = [root / filename, root / "app" / filename, root / "scripts" / filename]
        source = next((path for path in candidates if path.is_file()), candidates[0])
        label = source.relative_to(root) if source.is_file() else filename
        rows.append(f"- `{label}`: missing lines {', '.join(map(str, sorted(missing)))}")
        if source.is_file() and source.suffix == ".py":
            functions = [node.name for node in ast.walk(ast.parse(source.read_text()))
                         if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                         and any(node.lineno <= n <= node.end_lineno for n in missing)]
            if functions:
                rows.append("  Functions with uncovered lines: " + ", ".join(f"`{name}`" for name in functions))
    return "\n".join(rows) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("xml", type=Path)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.write_text(report(args.xml, args.root))

