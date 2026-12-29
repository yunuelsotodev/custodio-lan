"""Pruebas del actualizador Git de custodio-lan."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from custodio_lan.slices.updater.api import (
    UpdateError,
    UpdateService,
    launch_new_instance,
)

GIT = shutil.which("git")


def _git_env(base: Path) -> dict[str, str]:
    env = os.environ.copy()
    empty_config = base / "empty.gitconfig"
    if not empty_config.exists():
        empty_config.write_text("", encoding="utf-8")
    env.update(
        {
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": str(empty_config),
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_AUTHOR_NAME": "Test",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test",
            "GIT_COMMITTER_EMAIL": "test@example.com",
        }
    )
    return env


def _run_git(base: Path, cwd: Path, *args: str) -> str:
    completed = subprocess.run(
        [GIT or "git", "-c", "commit.gpgsign=false", *args],
        cwd=str(cwd),
        env=_git_env(base),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if completed.returncode != 0:
        raise AssertionError(
            f"git {' '.join(args)} falló:\n{completed.stdout}\n{completed.stderr}"
        )
    return completed.stdout.strip()


@unittest.skipIf(GIT is None, "git no está instalado")
class UpdateServiceGitTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.remote = self.base / "remote.git"
        self.publisher = self.base / "publisher"
        self.work = self.base / "work"
        _run_git(self.base, self.base, "init", "--bare", "-b", "main", str(self.remote))
        _run_git(self.base, self.base, "clone", "--quiet", str(self.remote), str(self.publisher))
        (self.publisher / "README.md").write_text("# v1", encoding="utf-8")
        (self.publisher / "pyproject.toml").write_text("[project]\nname='x'", encoding="utf-8")
        _run_git(self.base, self.publisher, "add", "-A")
        _run_git(self.base, self.publisher, "commit", "-m", "Initial commit")
        _run_git(self.base, self.publisher, "push", "-u", "origin", "main")
        _run_git(self.base, self.base, "clone", "--quiet", str(self.remote), str(self.work))
        self.service = UpdateService(self.work)

    def _publish(self, files: dict[str, str], message: str) -> None:
        for relative, content in files.items():
            target = self.publisher / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        _run_git(self.base, self.publisher, "add", "-A")
        _run_git(self.base, self.publisher, "commit", "-m", message)
        _run_git(self.base, self.publisher, "push", "--quiet")

    def test_check_reports_update_commits_and_dependency_change(self) -> None:
        self.assertFalse(self.service.check_for_updates().update_available)
        self._publish(
            {
                "README.md": "# v2",
                "pyproject.toml": "[project]\nname='x'\nversion='2'",
            },
            "Add new feature",
        )
        info = self.service.check_for_updates()
        self.assertTrue(info.update_available)
        self.assertEqual(info.pending_count, 1)
        self.assertEqual(info.branch, "main")
        self.assertEqual(info.upstream, "origin/main")
        self.assertEqual(len(info.current_revision), 7)
        self.assertEqual(len(info.latest_revision), 7)
        self.assertNotEqual(info.current_revision, info.latest_revision)
        self.assertEqual(len(info.commits), 1)
        self.assertTrue(info.commits[0].endswith("Add new feature"))
        self.assertTrue(info.dependencies_changed)

    def test_docs_only_update_applies_without_dependency_changes(self) -> None:
        self._publish({"README.md": "# v2"}, "Docs only")
        info = self.service.check_for_updates()
        self.assertTrue(info.update_available)
        self.assertFalse(info.dependencies_changed)

        result = self.service.apply_update()
        self.assertTrue(result.updated)
        self.assertFalse(result.dependencies_changed)
        self.assertEqual(result.previous_revision, info.current_revision)
        self.assertEqual(result.new_revision, info.latest_revision)
        self.assertEqual((self.work / "README.md").read_text(encoding="utf-8"), "# v2")

        checked = self.service.check_for_updates()
        self.assertFalse(checked.update_available)
        self.assertEqual(checked.pending_count, 0)
        self.assertFalse(checked.dependencies_changed)

    def test_apply_detects_dependency_file_change(self) -> None:
        self._publish({"pyproject.toml": "[project]\nname='x'\nversion='2'"}, "Bump")
        result = self.service.apply_update()
        self.assertTrue(result.updated)
        self.assertTrue(result.dependencies_changed)

    def test_apply_without_changes_reports_not_updated(self) -> None:
        result = self.service.apply_update()
        self.assertFalse(result.updated)
        self.assertFalse(result.dependencies_changed)
        self.assertEqual(result.previous_revision, result.new_revision)

    def test_apply_uses_git_pull_origin_with_current_branch(self) -> None:
        self._publish({"README.md": "# v2"}, "Docs only")
        calls: list[list[str]] = []

        def recording_runner(
            args: list[str], **kwargs: object
        ) -> subprocess.CompletedProcess[str]:
            calls.append(list(args))
            return subprocess.run(args, **kwargs)  # type: ignore[arg-type]

        service = UpdateService(self.work, runner=recording_runner)
        result = service.apply_update()
        self.assertTrue(result.updated)
        pull_calls = [args for args in calls if "pull" in args]
        self.assertEqual(len(pull_calls), 1)
        args = pull_calls[0]
        self.assertEqual(args[:2], ["git", "pull"])
        self.assertIn("--ff-only", args)
        self.assertEqual(args[-2:], ["origin", "main"])

    def test_local_change_after_startup_is_detected_and_restarts_without_pull(self) -> None:
        self.service.capture_running_state()
        (self.work / "README.md").write_text("# cambio local", encoding="utf-8")
        info = self.service.check_for_updates()
        self.assertTrue(info.update_available)
        self.assertTrue(info.local_changes)
        self.assertTrue(info.working_tree_dirty)
        self.assertEqual(info.pending_count, 0)
        self.assertEqual(info.commits, ())

        result = self.service.apply_update()
        self.assertTrue(result.updated)
        self.assertTrue(result.local_changes)
        self.assertFalse(result.dependencies_changed)
        self.assertEqual(result.previous_revision, result.new_revision)
        # No se ejecutó git pull ni se sobrescribió el cambio local.
        self.assertEqual((self.work / "README.md").read_text(encoding="utf-8"), "# cambio local")

        after = self.service.check_for_updates()
        self.assertFalse(after.update_available)
        self.assertFalse(after.local_changes)
        self.assertTrue(after.working_tree_dirty)

    def test_local_change_plus_remote_changes_blocks_update_without_overwriting(self) -> None:
        self.service.capture_running_state()
        (self.work / "README.md").write_text("# cambio local", encoding="utf-8")
        self._publish({"README.md": "# remoto"}, "Remote change")

        info = self.service.check_for_updates()
        self.assertTrue(info.update_available)
        self.assertTrue(info.local_changes)
        self.assertEqual(info.pending_count, 1)
        self.assertTrue(info.working_tree_dirty)

        with self.assertRaises(UpdateError) as context:
            self.service.apply_update()
        self.assertIn("cambios locales", str(context.exception))
        self.assertIn("origin", str(context.exception))
        self.assertEqual((self.work / "README.md").read_text(encoding="utf-8"), "# cambio local")

    def test_local_commit_after_startup_triggers_restart_sync(self) -> None:
        self.service.capture_running_state()
        (self.work / "local.txt").write_text("local", encoding="utf-8")
        _run_git(self.base, self.work, "add", "-A")
        _run_git(self.base, self.work, "commit", "-m", "Local commit")
        local_head = _run_git(self.base, self.work, "rev-parse", "--short=7", "HEAD")

        info = self.service.check_for_updates()
        self.assertTrue(info.update_available)
        self.assertTrue(info.local_changes)
        self.assertFalse(info.working_tree_dirty)
        self.assertEqual(info.pending_count, 0)

        result = self.service.apply_update()
        self.assertTrue(result.updated)
        self.assertTrue(result.local_changes)
        self.assertEqual(result.previous_revision, local_head)
        self.assertEqual(result.new_revision, local_head)
        self.assertTrue((self.work / "local.txt").is_file())
        self.assertFalse(self.service.check_for_updates().update_available)

    def test_dirty_tree_present_at_startup_is_not_a_new_local_change(self) -> None:
        (self.work / "local.txt").write_text("previo", encoding="utf-8")
        self.service.capture_running_state()
        info = self.service.check_for_updates()
        self.assertFalse(info.update_available)
        self.assertFalse(info.local_changes)
        self.assertTrue(info.working_tree_dirty)

    def test_apply_refuses_dirty_working_tree_and_keeps_revision(self) -> None:
        self._publish({"README.md": "# v2"}, "Update docs")
        before = _run_git(self.base, self.work, "rev-parse", "HEAD")
        (self.work / "local.txt").write_text("cambio local", encoding="utf-8")
        with self.assertRaises(UpdateError) as context:
            self.service.apply_update()
        self.assertIn("cambios locales sin confirmar", str(context.exception))
        after = _run_git(self.base, self.work, "rev-parse", "HEAD")
        self.assertEqual(before, after)
        self.assertEqual((self.work / "README.md").read_text(encoding="utf-8"), "# v1")

    def test_apply_rejects_diverged_branch_without_overwriting(self) -> None:
        # Commit local en work y otro distinto en el remoto: no es fast-forward.
        local_file = self.work / "local.txt"
        local_file.write_text("local", encoding="utf-8")
        _run_git(self.base, self.work, "add", "-A")
        _run_git(self.base, self.work, "commit", "-m", "Local work")
        local_head = _run_git(self.base, self.work, "rev-parse", "HEAD")
        self._publish({"README.md": "# remoto"}, "Remote work")

        with self.assertRaises(UpdateError) as context:
            self.service.apply_update()
        self.assertIn("No se pudo aplicar la actualización", str(context.exception))
        self.assertEqual(_run_git(self.base, self.work, "rev-parse", "HEAD"), local_head)
        self.assertEqual(local_file.read_text(encoding="utf-8"), "local")
        self.assertEqual((self.work / "README.md").read_text(encoding="utf-8"), "# v1")

    def test_branch_without_upstream_is_rejected(self) -> None:
        _run_git(self.base, self.work, "branch", "--unset-upstream")
        with self.assertRaises(UpdateError) as context:
            self.service.check_for_updates()
        self.assertIn("upstream", str(context.exception))


class UpdateServiceFailureTests(unittest.TestCase):
    def test_non_git_folder_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            service = UpdateService(Path(temp))
            self.assertFalse(service.is_available())
            with self.assertRaises(UpdateError) as context:
                service.check_for_updates()
            self.assertIn("no es un repositorio Git", str(context.exception))
            with self.assertRaises(UpdateError):
                service.apply_update()

    def test_credentials_in_git_errors_are_hidden(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / ".git").mkdir()

            def fake_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
                return subprocess.CompletedProcess(
                    args=["git"],
                    returncode=128,
                    stdout="",
                    stderr=(
                        "fatal: unable to access "
                        "'https://user:supersecreto@github.com/org/repo.git/': denied\n"
                        "segunda línea"
                    ),
                )

            service = UpdateService(root, runner=fake_run)
            with self.assertRaises(UpdateError) as context:
                service.check_for_updates()
            message = str(context.exception)
            self.assertNotIn("supersecreto", message)
            self.assertNotIn("user:", message)
            self.assertIn("https://***@github.com", message)

    def test_timeout_and_missing_git_raise_update_error(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / ".git").mkdir()

            def timeout_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
                raise subprocess.TimeoutExpired(cmd=["git", "fetch"], timeout=1)

            with self.assertRaises(UpdateError) as context:
                UpdateService(root, runner=timeout_run).check_for_updates()
            self.assertIn("tardó demasiado", str(context.exception))

            if GIT is not None:
                missing = UpdateService(root, git_executable="git-inexistente-xyz")
                with self.assertRaises(UpdateError) as missing_context:
                    missing.check_for_updates()
                self.assertIn("No se encontró el comando git", str(missing_context.exception))


class LaunchNewInstanceTests(unittest.TestCase):
    def test_launch_uses_launcher_and_detaches(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            project = Path(temp)
            launcher = project / "custodio-lan.pyw"
            launcher.write_text("# launcher", encoding="utf-8")
            if os.name == "nt":
                expected_python = project / ".venv" / "Scripts" / "pythonw.exe"
            else:
                expected_python = project / ".venv" / "bin" / "python"
            expected_python.parent.mkdir(parents=True)
            expected_python.write_text("", encoding="utf-8")
            calls: list[tuple[list[str], dict[str, object]]] = []

            def fake_popen(args: list[str], **kwargs: object) -> object:
                calls.append((args, kwargs))
                return object()

            launch_new_instance(project, popen=fake_popen)
            self.assertEqual(len(calls), 1)
            args, kwargs = calls[0]
            self.assertEqual(Path(args[0]), expected_python)
            self.assertEqual(Path(args[1]), launcher)
            self.assertEqual(kwargs.get("cwd"), str(project))
            self.assertIs(kwargs.get("stdin"), subprocess.DEVNULL)
            self.assertIs(kwargs.get("stdout"), subprocess.DEVNULL)
            self.assertIs(kwargs.get("stderr"), subprocess.DEVNULL)
            self.assertTrue(kwargs.get("close_fds"))
            self.assertIs(kwargs.get("shell"), False)
            if os.name == "nt":
                self.assertIn("creationflags", kwargs)
                self.assertNotIn("start_new_session", kwargs)
            else:
                self.assertIs(kwargs.get("start_new_session"), True)
                self.assertNotIn("creationflags", kwargs)

    def test_launch_requires_launcher_and_wraps_os_errors(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            project = Path(temp)
            with self.assertRaises(UpdateError) as context:
                launch_new_instance(project, popen=lambda *a, **k: None)
            self.assertIn("No se encontró el lanzador", str(context.exception))

            (project / "custodio-lan.pyw").write_text("# launcher", encoding="utf-8")

            def failing_popen(*args: object, **kwargs: object) -> object:
                raise OSError("sin permisos")

            with self.assertRaises(UpdateError) as failure:
                launch_new_instance(project, popen=failing_popen)
            self.assertIn("No se pudo iniciar la nueva versión", str(failure.exception))


if __name__ == "__main__":
    unittest.main()
