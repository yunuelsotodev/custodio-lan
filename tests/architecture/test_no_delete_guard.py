"""Guardia estática de arquitectura: prohibido borrar o sobrescribir en `src/`.

Inspecciona el AST de todo el código de producción y falla si aparece cualquier
operación de borrado, sobrescritura, truncado, modos de apertura peligrosos,
renombrado no autorizado o uso de APIs de limpieza automática.
"""

from __future__ import annotations

import ast
import unittest
from pathlib import Path

SRC_ROOT = Path(__file__).resolve().parents[2] / "src" / "custodio_lan"

FORBIDDEN_QUALIFIED_CALLS = {
    "os.remove",
    "os.unlink",
    "os.rmdir",
    "os.removedirs",
    "os.truncate",
    "os.replace",
    "os.open",
    "shutil.rmtree",
    "shutil.move",
    "shutil.copy",
    "shutil.copy2",
    "shutil.copyfile",
    "shutil.copytree",
    "pathlib.Path.unlink",
    "pathlib.Path.rmdir",
    "pathlib.Path.replace",
    "pathlib.Path.write_text",
    "pathlib.Path.write_bytes",
    "pathlib.Path.rename",
    "tempfile.TemporaryDirectory",
    "tempfile.NamedTemporaryFile",
    "tempfile.TemporaryFile",
    "tempfile.mkstemp",
    "tempfile.mkdtemp",
}

FORBIDDEN_ATTR_CALLS_ALWAYS = {
    "unlink",
    "rmdir",
    "write_text",
    "write_bytes",
    "truncate",
}

FORBIDDEN_IMPORTS = {
    "shutil",
    "send2trash",
    "fileinput",
    "subprocess",
}

ALLOWED_OPEN_MODES = {"r", "rb", "rt", "x", "xb", "xt", "a"}

ALLOWED_RENAME_FILE = Path("shared/file_ops.py")
ALLOWED_RENAME_FUNCTION = "finalize_partial"

# Ubicaciones autorizadas para integración propia o lanzamiento de ayudantes:
# - autostart/api.py: escribe/retira únicamente su LaunchAgent propio de macOS
#   (y su valor Run propio de Windows vía winreg).
# - keychain.py: invoca /usr/bin/security (Llavero de macOS), sin shell.
# - uninstall/api.py: lanza el desinstalador externo por plataforma, sin shell.
# - updater/api.py: ejecuta git con argumentos fijos (fetch/status/pull --ff-only)
#   y relanza la app tras una actualización confirmada por el usuario, sin shell.
ALLOWED_OWN_INTEGRATION_FILES = {Path("slices/autostart/api.py")}
ALLOWED_SUBPROCESS_FILES = {
    Path("slices/settings/adapters/keychain.py"),
    Path("slices/uninstall/api.py"),
    Path("slices/updater/api.py"),
}
SUBPROCESS_CALLS = {
    "subprocess.run",
    "subprocess.Popen",
    "subprocess.call",
    "subprocess.check_call",
    "subprocess.check_output",
}


class _GuardVisitor(ast.NodeVisitor):
    def __init__(self, relative_path: Path) -> None:
        self.relative_path = relative_path
        self.function_stack: list[str] = []
        self.violations: list[str] = []

    # -- utilidades -----------------------------------------------------
    def _add(self, node: ast.AST, message: str) -> None:
        line = getattr(node, "lineno", "?")
        self.violations.append(f"{self.relative_path.as_posix()}:{line}: {message}")

    @staticmethod
    def _qualified_name(node: ast.AST) -> str | None:
        parts: list[str] = []
        current = node
        while isinstance(current, ast.Attribute):
            parts.append(current.attr)
            current = current.value
        if isinstance(current, ast.Name):
            parts.append(current.id)
            return ".".join(reversed(parts))
        return None

    def _inside_allowed_rename(self) -> bool:
        return (
            self.relative_path == ALLOWED_RENAME_FILE
            and bool(self.function_stack)
            and self.function_stack[-1] == ALLOWED_RENAME_FUNCTION
        )

    # -- imports --------------------------------------------------------
    def _import_allowed(self, root: str) -> bool:
        return root == "subprocess" and self.relative_path in ALLOWED_SUBPROCESS_FILES

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            root = alias.name.split(".")[0]
            if root in FORBIDDEN_IMPORTS and not self._import_allowed(root):
                self._add(node, f"import prohibido: {alias.name}")
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        module = node.module or ""
        root = module.split(".")[0]
        if root in FORBIDDEN_IMPORTS and not self._import_allowed(root):
            self._add(node, f"import prohibido: {module}")
        self.generic_visit(node)

    # -- funciones ------------------------------------------------------
    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self.function_stack.append(node.name)
        self.generic_visit(node)
        self.function_stack.pop()

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self.function_stack.append(node.name)
        self.generic_visit(node)
        self.function_stack.pop()

    # -- llamadas -------------------------------------------------------
    def visit_Call(self, node: ast.Call) -> None:
        qualified = self._qualified_name(node.func)

        if qualified == "os.rename":
            if not self._inside_allowed_rename():
                self._add(node, "os.rename solo se permite en shared/file_ops.py::finalize_partial")
        elif qualified in FORBIDDEN_QUALIFIED_CALLS:
            self._add(node, f"llamada prohibida: {qualified}")

        if qualified in SUBPROCESS_CALLS:
            for keyword in node.keywords:
                if keyword.arg == "shell":
                    if not (
                        isinstance(keyword.value, ast.Constant)
                        and keyword.value.value is False
                    ):
                        self._add(node, "subprocess con shell activado o no verificable")
                if keyword.arg == "executable":
                    self._add(node, "subprocess con executable personalizado no permitido")

        if isinstance(node.func, ast.Attribute):
            attr = node.func.attr
            if attr in FORBIDDEN_ATTR_CALLS_ALWAYS:
                # Path.open(...) no coincide; estos nombres siempre son destructivos.
                own_integration = (
                    attr in {"unlink", "write_text"}
                    and self.relative_path in ALLOWED_OWN_INTEGRATION_FILES
                )
                if qualified not in ("json.dump",) and not own_integration:
                    self._add(node, f"método prohibido: .{attr}()")
            elif attr == "rename":
                if not (qualified == "os.rename" and self._inside_allowed_rename()):
                    self._add(node, "renombrado no permitido fuera de finalize_partial")
            elif attr == "replace" and self._looks_like_path_method(node.func.value):
                self._add(node, "Path.replace prohibido (sobrescritura)")
            elif attr == "DeleteValue":
                if self.relative_path != Path("slices/autostart/api.py"):
                    self._add(node, "DeleteValue solo se permite para el valor propio de autoarranque")
            elif attr == "open":
                # PIL Image.open(ruta) solo lee la imagen; no es una apertura de archivo en escritura.
                if qualified not in ("Image.open", "PIL.Image.open"):
                    self._check_open_call(node, path_open=True)
        elif isinstance(node.func, ast.Name) and node.func.id == "open":
            self._check_open_call(node, path_open=False)

        self.generic_visit(node)

    @staticmethod
    def _looks_like_path_method(value: ast.AST) -> bool:
        if isinstance(value, ast.Call):
            name = _GuardVisitor._qualified_name(value.func)
            if name in ("Path", "pathlib.Path", "PurePath", "pathlib.PurePath"):
                return True
        if isinstance(value, ast.Name):
            lowered = value.id.lower()
            return any(token in lowered for token in ("path", "file", "target", "partial", "manifest"))
        return False

    def _check_open_call(self, node: ast.Call, *, path_open: bool) -> None:
        mode_node: ast.AST | None = None
        if path_open:
            if len(node.args) >= 1:
                mode_node = node.args[0]
            for keyword in node.keywords:
                if keyword.arg == "mode":
                    mode_node = keyword.value
        else:
            if len(node.args) >= 2:
                mode_node = node.args[1]
            for keyword in node.keywords:
                if keyword.arg == "mode":
                    mode_node = keyword.value
        if mode_node is None:
            return
        if isinstance(mode_node, ast.Constant) and isinstance(mode_node.value, str):
            if mode_node.value not in ALLOWED_OPEN_MODES:
                self._add(
                    node,
                    f"modo de apertura no permitido: {mode_node.value!r}; "
                    f"permitidos: {sorted(ALLOWED_OPEN_MODES)}",
                )
        else:
            self._add(node, "modo de apertura no literal; no se puede verificar que no sobrescriba")


def scan_source_tree() -> list[str]:
    violations: list[str] = []
    for path in sorted(SRC_ROOT.rglob("*.py")):
        relative = path.relative_to(SRC_ROOT)
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(relative))
        visitor = _GuardVisitor(relative)
        visitor.visit(tree)
        violations.extend(visitor.violations)
    return violations


class NoDeleteGuardTests(unittest.TestCase):
    def test_source_tree_has_no_delete_or_overwrite_operations(self) -> None:
        violations = scan_source_tree()
        self.assertEqual(
            violations,
            [],
            "Se encontraron operaciones prohibidas por la regla de cero borrado:\n"
            + "\n".join(violations),
        )

    def test_guard_detects_known_bad_patterns(self) -> None:
        samples = {
            "borrar": "import os\ndef f(p):\n    os.remove(p)\n",
            "sobrescribir": "def f(p):\n    with open(p, 'w') as h:\n        h.write('x')\n",
            "path_unlink": "from pathlib import Path\ndef f(p):\n    Path(p).unlink()\n",
            "rename": "import os\ndef f(a, b):\n    os.rename(a, b)\n",
            "shutil": "import shutil\ndef f(p):\n    shutil.rmtree(p)\n",
            "modo_variable": "def f(p, modo):\n    return open(p, modo)\n",
            "subprocess": "import subprocess\n",
            "shell_true": (
                "import subprocess\n"
                "def f(args):\n"
                "    subprocess.run(args, shell=True)\n"
            ),
        }
        for label, source in samples.items():
            with self.subTest(label=label):
                visitor = _GuardVisitor(Path("muestra.py"))
                visitor.visit(ast.parse(source))
                self.assertTrue(visitor.violations, f"La guardia no detectó: {label}")

    def test_only_allowed_rename_site(self) -> None:
        rename_lines: list[str] = []
        for path in sorted(SRC_ROOT.rglob("*.py")):
            relative = path.relative_to(SRC_ROOT)
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    name = _GuardVisitor._qualified_name(node.func)
                    if name in ("os.rename", "os.replace") or (
                        isinstance(node.func, ast.Attribute) and node.func.attr == "rename"
                    ):
                        rename_lines.append(f"{relative.as_posix()}:{node.lineno}:{name}")
        self.assertEqual(len(rename_lines), 1)
        self.assertTrue(rename_lines[0].startswith("shared/file_ops.py:"))
        self.assertTrue(rename_lines[0].endswith(":os.rename"))


if __name__ == "__main__":
    unittest.main()
