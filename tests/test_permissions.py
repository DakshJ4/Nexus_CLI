import tempfile
import unittest
from pathlib import Path

from permissions import (
    ActionRequest,
    PermissionDecision,
    PermissionEngine,
    PermissionResult,
    PolicyConfig,
    RiskLevel,
    create_standard_policy,
    create_strict_policy,
)
from permissions.rules.base import BaseRule


class TestPermissionEngine(unittest.TestCase):
    def setUp(self):
        self._temp_dir = tempfile.TemporaryDirectory()
        self.workspace = Path(self._temp_dir.name).resolve()

        # Create standard test files
        (self.workspace / "notes.txt").write_text("Hello world", encoding="utf-8")
        (self.workspace / "script.py").write_text("print('hello')", encoding="utf-8")
        (self.workspace / ".env").write_text("SECRET_KEY=12345", encoding="utf-8")
        (self.workspace / "id_rsa").write_text("PRIVATE KEY DATA", encoding="utf-8")
        (self.workspace / "credentials.json").write_text("{}", encoding="utf-8")

        # Subdirectory
        sub_dir = self.workspace / "src"
        sub_dir.mkdir()
        (sub_dir / "main.py").write_text("print('main')", encoding="utf-8")

        self.policy = create_standard_policy(workspace_root=self.workspace)
        self.engine = PermissionEngine(policy=self.policy)

    def tearDown(self):
        self._temp_dir.cleanup()

    def test_allowed_normal_file_read(self):
        result = self.engine.check(
            tool_name="read_file",
            parameters={"path": str(self.workspace / "notes.txt")},
        )
        self.assertEqual(result.decision, PermissionDecision.ALLOWED)
        self.assertTrue(result.is_allowed)
        self.assertEqual(result.risk_level, RiskLevel.LOW)
        self.assertIn("notes.txt", result.reason)

    def test_restricted_sensitive_files(self):
        sensitive_files = [".env", "id_rsa", "credentials.json"]
        for filename in sensitive_files:
            result = self.engine.check(
                tool_name="read_file",
                parameters={"path": str(self.workspace / filename)},
            )
            self.assertEqual(result.decision, PermissionDecision.RESTRICTED)
            self.assertTrue(result.is_restricted)
            self.assertIn(result.risk_level, (RiskLevel.HIGH, RiskLevel.CRITICAL))

    def test_restricted_system_paths(self):
        system_paths = [
            r"C:\Windows\System32\drivers\etc\hosts",
            r"C:\Windows\explorer.exe",
            r"/etc/shadow",
            r"/etc/passwd",
        ]

        for sys_path in system_paths:
            result = self.engine.check(
                tool_name="read_file",
                parameters={"path": sys_path},
            )
            self.assertEqual(result.decision, PermissionDecision.RESTRICTED)
            self.assertTrue(result.is_restricted)
            self.assertEqual(result.risk_level, RiskLevel.CRITICAL)

    def test_destructive_delete_needs_validation(self):
        result = self.engine.check(
            tool_name="delete_file",
            parameters={"path": str(self.workspace / "notes.txt")},
            user_confirmed=False,
        )
        self.assertEqual(result.decision, PermissionDecision.NEEDS_VALIDATION)
        self.assertTrue(result.needs_validation)
        self.assertEqual(result.risk_level, RiskLevel.HIGH)
        self.assertIsNotNone(result.suggested_prompt)
        self.assertIn("delete", result.suggested_prompt.lower())

    def test_destructive_delete_allowed_when_user_confirmed(self):
        result = self.engine.check(
            tool_name="delete_file",
            parameters={"path": str(self.workspace / "notes.txt")},
            user_confirmed=True,
        )
        self.assertEqual(result.decision, PermissionDecision.ALLOWED)
        self.assertTrue(result.is_allowed)

    def test_write_new_file_allowed(self):
        result = self.engine.check(
            tool_name="write_file",
            parameters={
                "path": str(self.workspace / "new_output.txt"),
                "content": "new data",
            },
        )
        self.assertEqual(result.decision, PermissionDecision.ALLOWED)
        self.assertTrue(result.is_allowed)

    def test_overwrite_existing_file_needs_validation(self):
        result = self.engine.check(
            tool_name="write_file",
            parameters={
                "path": str(self.workspace / "notes.txt"),
                "content": "overwritten data",
            },
            user_confirmed=False,
        )
        self.assertEqual(result.decision, PermissionDecision.NEEDS_VALIDATION)
        self.assertTrue(result.needs_validation)
        self.assertIsNotNone(result.suggested_prompt)

    def test_overwrite_existing_file_allowed_with_confirmation(self):
        result = self.engine.check(
            tool_name="write_file",
            parameters={
                "path": str(self.workspace / "notes.txt"),
                "content": "overwritten data",
            },
            user_confirmed=True,
        )
        self.assertEqual(result.decision, PermissionDecision.ALLOWED)
        self.assertTrue(result.is_allowed)

    def test_script_file_creation_needs_validation(self):
        result = self.engine.check(
            tool_name="write_file",
            parameters={
                "path": str(self.workspace / "install.sh"),
                "content": "echo hack",
            },
            user_confirmed=False,
        )
        self.assertEqual(result.decision, PermissionDecision.NEEDS_VALIDATION)
        self.assertIn("executable", result.reason.lower() + (result.suggested_prompt or "").lower())

    def test_workspace_boundary_enforcement(self):
        outside_path = self.workspace.parent / "secret_outside.txt"
        result = self.engine.check(
            tool_name="read_file",
            parameters={"path": str(outside_path)},
        )
        self.assertEqual(result.decision, PermissionDecision.RESTRICTED)

    def test_custom_rule_extensibility(self):
        class BlockJsonFilesRule(BaseRule):
            name = "block_json"
            description = "Blocks any operation on JSON files"

            def evaluate(self, request: ActionRequest, config: PolicyConfig):
                for path_str in request.parameters.values():
                    if isinstance(path_str, str) and path_str.endswith(".json"):
                        return PermissionResult(
                            decision=PermissionDecision.RESTRICTED,
                            reason="JSON files are blocked by custom policy.",
                            risk_level=RiskLevel.MEDIUM,
                            rule_name=self.name,
                        )
                return None

        self.engine.add_rule(BlockJsonFilesRule(), index=0)

        result = self.engine.check(
            tool_name="read_file",
            parameters={"path": str(self.workspace / "config.json")},
        )
        self.assertEqual(result.decision, PermissionDecision.RESTRICTED)
        self.assertIn("custom policy", result.reason)

    def test_move_file_sensitive_source_restricted(self):
        result = self.engine.check(
            tool_name="move_file",
            parameters={
                "source": str(self.workspace / ".env"),
                "destination": str(self.workspace / "renamed.txt"),
            },
        )
        self.assertEqual(result.decision, PermissionDecision.RESTRICTED)

    def test_copy_file_destination_overwrite_needs_validation(self):
        result = self.engine.check(
            tool_name="copy_file",
            parameters={
                "source": str(self.workspace / "script.py"),
                "destination": str(self.workspace / "notes.txt"),
            },
            user_confirmed=False,
        )
        self.assertEqual(result.decision, PermissionDecision.NEEDS_VALIDATION)

    def test_strict_policy_requires_validation_for_writes(self):
        strict_policy = create_strict_policy(workspace_root=self.workspace)
        strict_engine = PermissionEngine(policy=strict_policy)

        result = strict_engine.check(
            tool_name="write_file",
            parameters={"path": str(self.workspace / "brand_new.txt"), "content": "hi"},
            user_confirmed=False,
        )
        self.assertEqual(result.decision, PermissionDecision.NEEDS_VALIDATION)

    def test_audit_callback_invoked(self):
        audit_records = []

        def on_audit(req, res):
            audit_records.append((req.tool_name, res.decision))

        audited_engine = PermissionEngine(
            policy=self.policy,
            audit_callback=on_audit,
        )
        audited_engine.check(
            tool_name="read_file",
            parameters={"path": str(self.workspace / "notes.txt")},
        )
        self.assertEqual(len(audit_records), 1)
        self.assertEqual(audit_records[0], ("read_file", PermissionDecision.ALLOWED))


if __name__ == "__main__":
    unittest.main()
