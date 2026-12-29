"""Guardia de Vertical Slice Architecture: sin imports a internos de otro slice."""

from __future__ import annotations

import ast
import unittest
from pathlib import Path

SRC_ROOT = Path(__file__).resolve().parents[2] / "src" / "gestor_backups"
SLICES_ROOT = SRC_ROOT / "slices"


def slice_import_violations() -> list[str]:
    violations: list[str] = []
    for path in sorted(SLICES_ROOT.rglob("*.py")):
        relative = path.relative_to(SLICES_ROOT)
        if len(relative.parts) < 2:
            continue
        current_slice = relative.parts[0]
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(relative))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                module = node.module or ""
                parts = module.split(".")
                if len(parts) >= 3 and parts[0] == "gestor_backups" and parts[1] == "slices":
                    target_slice = parts[2]
                    remainder = parts[3:]
                    if target_slice != current_slice and remainder != ["api"]:
                        violations.append(
                            f"{relative}:{node.lineno}: importa {module} "
                            f"(slice {current_slice} -> {target_slice})"
                        )
                if len(parts) >= 2 and parts[0] == "gestor_backups" and parts[1] == "bootstrap":
                    violations.append(f"{relative}:{node.lineno}: un slice no debe importar bootstrap")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    parts = alias.name.split(".")
                    if len(parts) >= 3 and parts[0] == "gestor_backups" and parts[1] == "slices":
                        if parts[2] != current_slice:
                            violations.append(
                                f"{relative}:{node.lineno}: importa {alias.name} "
                                f"(slice {current_slice} -> {parts[2]})"
                            )
    return violations


class SliceBoundaryTests(unittest.TestCase):
    def test_slices_only_import_other_slices_through_public_api(self) -> None:
        violations = slice_import_violations()
        self.assertEqual(
            violations,
            [],
            "Imports prohibidos entre slices:\n" + "\n".join(violations),
        )


if __name__ == "__main__":
    unittest.main()
