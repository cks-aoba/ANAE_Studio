"""Contract tests for the M3-02a project creative-history samples (draft v1).

These tests exercise the *contract material* only: the JSON Schema, the sample
bundles, the semantic reference checks and the reference reader policy. M3-02b
implements the real store and the end-to-end HTTP/Studio tests; this file proves
the format and the positive/negative samples agree with the written contract.

No network access and no user-home data: real files live in a temporary
directory created by the test process.
"""

from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

import samples

EXAMPLE = samples.example_project_path()
GRAPH = "g-metal-001"
REQUIRED_SAMPLES = (
    "valid_bundle",
    "missing_history",
    "mismatched_binding",
    "corrupted_json_text",
    "sensitive_message",
    "unknown_version",
    "oversized_text",
    "path_traversal_key",
)


def _schema_ok(value):
    return samples.schema_errors(value) == []


def _semantic_ok(value, project_path=EXAMPLE, graph_id=GRAPH):
    return samples.validate_bundle(value, project_path=project_path, graph_id=graph_id) == []


def _classify(value, project_path=EXAMPLE, graph_id=GRAPH):
    return samples.classify_history_text(
        samples.sample_text(value), project_path=project_path, graph_id=graph_id
    )


def _sample_items(table):
    """Yield ``(name, item)`` for bundle and list samples alike."""

    for name, value in table.items():
        if isinstance(value, list):
            for item in value:
                yield name, item
        else:
            yield name, value


def _valid_variant(mutate):
    bundle = samples.valid_bundle(EXAMPLE)
    mutate(bundle)
    return bundle


class _TempProjectCase(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory(prefix="anae-history-contract-")
        self.root = Path(self._temp.name)
        self.project = self.root / "metal.soundgraph"
        self.project.write_text('{"format": "anae-project", "fileVersion": 4}',
                                encoding="utf-8")

    def tearDown(self):
        self._temp.cleanup()

    def write_history(self, bundle, project_path=None):
        target = samples.history_file_for_path(project_path or self.project)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(samples.sample_text(bundle), encoding="utf-8")
        return target


class SchemaFileTests(unittest.TestCase):
    def test_schema_is_draft_2020_12_with_definitions(self):
        schema = samples.load_schema()
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertTrue(str(schema["$id"]).startswith("urn:anae:"))
        self.assertIs(schema["additionalProperties"], False)
        expected_defs = {
            "project", "conversation", "message", "run", "draft",
            "usage", "attachment", "diagnostic",
        }
        self.assertTrue(expected_defs.issubset(set(schema["$defs"])))

    @unittest.skipUnless(samples.JSONSCHEMA_AVAILABLE, "jsonschema is not installed")
    def test_schema_is_itself_a_valid_2020_12_schema(self):
        import jsonschema

        jsonschema.Draft202012Validator.check_schema(samples.load_schema())

    def test_schema_requires_every_top_level_field(self):
        schema = samples.load_schema()
        required = {
            "format", "version", "project", "savedAt",
            "conversations", "runs", "drafts", "checkpoints",
        }
        # M3-02 second round adds the persisted write version. Both fields are
        # optional in the schema so histories written by the first M3-02b build
        # (and client-built bundles) still validate; the server always stamps
        # them on write.
        optional = {"revision", "writeId"}
        # M3-04 adds the per-run sound plans (`plans`). It is optional for the
        # same reason: every history saved before M3-04 has no plans at all, and
        # the Studio sends the array only when this project produced a plan.
        optional = optional | {"plans"}
        # M3-05 adds iterative-edit records (`edits`). Optional for the same
        # reason: histories saved before M3-05 have none.
        optional = optional | {"edits"}
        self.assertEqual(set(schema["required"]), required)
        self.assertEqual(set(schema["properties"]), required | optional)
        self.assertEqual(schema["properties"]["revision"]["minimum"], 0)

    def test_valid_bundle_is_schema_valid(self):
        self.assertEqual(samples.schema_errors(samples.valid_bundle(EXAMPLE)), [])

    def test_empty_history_bundle_is_schema_valid(self):
        self.assertEqual(samples.schema_errors(samples.empty_bundle(EXAMPLE)), [])

    @unittest.skipUnless(samples.JSONSCHEMA_AVAILABLE, "jsonschema is not installed")
    def test_mini_validator_agrees_with_jsonschema_on_every_sample(self):
        table = samples.build_samples(EXAMPLE)
        for name, item in _sample_items(table):
            if not isinstance(item, (dict, list)):
                continue
            with self.subTest(sample=name):
                self.assertTrue(samples.schema_agreement(item))

    def test_schema_constants_match_the_contract_limits(self):
        self.assertEqual(samples.MAX_FILE_BYTES, 2 * 1024 * 1024)
        self.assertEqual(samples.MAX_CONVERSATIONS, 50)
        self.assertEqual(samples.MAX_MESSAGES, 200)
        self.assertEqual(samples.MAX_MESSAGE_CHARS, 8000)
        self.assertEqual(samples.MAX_RUNS, 200)
        self.assertEqual(samples.MAX_DRAFTS, 50)
        self.assertEqual(samples.MAX_ATTACHMENTS, 4)
        self.assertEqual(samples.MAX_CODE_BYTES, 128 * 1024)
        schema = samples.load_schema()
        self.assertEqual(schema["properties"]["conversations"]["maxItems"], 50)
        self.assertEqual(schema["properties"]["runs"]["maxItems"], 200)
        self.assertEqual(schema["properties"]["drafts"]["maxItems"], 50)
        self.assertEqual(schema["properties"]["checkpoints"]["maxItems"], 0)
        message = schema["$defs"]["message"]["properties"]
        self.assertEqual(message["text"]["maxLength"], 8000)
        # M3-04a: a message that carries a draft summary reuses the draft's
        # status word (created/applied/discarded/expired), because the writer
        # stores `draft.status` on the message. The schema and the writer must
        # agree; keeping the schema on the three terminal words rejected real
        # saved conversations (I-020).
        self.assertIn("created", message["status"]["enum"])
        self.assertIn("applied", message["status"]["enum"])
        self.assertIn("draft", message)
        self.assertEqual(message["attachments"]["maxItems"], 4)
        draft = schema["$defs"]["draft"]["properties"]
        self.assertEqual(draft["operationCount"]["maximum"], 128)
        self.assertEqual(draft["code"]["maxLength"], samples.MAX_CODE_BYTES)
        self.assertEqual(sorted(message["status"]["enum"]), sorted(samples.MESSAGE_STATUSES))
        run = schema["$defs"]["run"]["properties"]
        self.assertEqual(sorted(run["status"]["enum"]), sorted(samples.RUN_STATUSES))
        self.assertEqual(sorted(draft["status"]["enum"]), sorted(samples.DRAFT_STATUSES))


class ValidSampleTests(unittest.TestCase):
    def test_valid_bundle_passes_every_check(self):
        bundle = samples.valid_bundle(EXAMPLE)
        self.assertEqual(samples.schema_errors(bundle), [])
        self.assertEqual(
            samples.validate_bundle(bundle, project_path=EXAMPLE, graph_id=GRAPH), [])
        self.assertEqual(_classify(bundle)["state"], "ok")

    def test_valid_bundle_round_trips_through_json(self):
        bundle = samples.valid_bundle(EXAMPLE)
        self.assertEqual(json.loads(json.dumps(bundle)), bundle)

    def test_valid_bundle_is_well_under_the_file_cap(self):
        bundle = samples.valid_bundle(EXAMPLE)
        self.assertLessEqual(samples.encoded_size(bundle), samples.MAX_FILE_BYTES)

    def test_valid_bundle_records_the_expected_facts(self):
        bundle = samples.valid_bundle(EXAMPLE)
        self.assertEqual(len(bundle["conversations"]), 2)
        self.assertEqual(len(bundle["runs"]), 2)
        self.assertEqual(len(bundle["drafts"]), 2)
        self.assertEqual(bundle["checkpoints"], [])
        roles = [message["role"]
                 for message in bundle["conversations"][0]["messages"]]
        self.assertEqual(roles, ["user", "assistant"])
        self.assertEqual(bundle["runs"][0]["usage"]["totalTokens"], 460)
        self.assertIsNone(bundle["runs"][1]["usage"])

    def test_empty_history_bundle_passes(self):
        bundle = samples.empty_bundle(EXAMPLE)
        self.assertEqual(samples.schema_errors(bundle), [])
        self.assertEqual(
            samples.validate_bundle(bundle, project_path=EXAMPLE, graph_id=GRAPH), [])
        self.assertEqual(_classify(bundle)["state"], "ok")

    def test_limits_boundary_is_still_valid(self):
        bundle = samples.valid_bundle(EXAMPLE)
        run_template = copy.deepcopy(bundle["runs"][-1])
        draft_template = copy.deepcopy(bundle["drafts"][-1])
        conversation = copy.deepcopy(bundle["conversations"][0])
        conversation["messages"] = []
        for index in range(samples.MAX_MESSAGES):
            message = copy.deepcopy(bundle["conversations"][0]["messages"][1])
            message["id"] = f"msg-boundary-{index:04d}"
            message["text"] = "x"
            conversation["messages"].append(message)
        conversation["messages"][0]["attachments"] = [
            {"kind": "image", "name": f"frame-{index}.png"}
            for index in range(samples.MAX_ATTACHMENTS)
        ]
        conversations = [conversation]
        for index in range(1, samples.MAX_CONVERSATIONS):
            empty = copy.deepcopy(bundle["conversations"][1])
            empty["id"] = f"conv-boundary-{index:03d}"
            empty["messages"] = []
            conversations.append(empty)
        bundle["conversations"] = conversations
        bundle["runs"] = []
        for index in range(samples.MAX_RUNS):
            run = copy.deepcopy(run_template)
            run["runId"] = f"run-boundary-{index:03d}"
            run["conversationId"] = conversation["id"]
            bundle["runs"].append(run)
        bundle["drafts"] = []
        for index in range(samples.MAX_DRAFTS):
            draft = copy.deepcopy(draft_template)
            draft["draftId"] = f"draft-boundary-{index:03d}"
            draft["conversationId"] = conversation["id"]
            bundle["drafts"].append(draft)
        self.assertEqual(samples.schema_errors(bundle), [])
        self.assertEqual(
            samples.validate_bundle(bundle, project_path=EXAMPLE, graph_id=GRAPH), [])
        self.assertLessEqual(samples.encoded_size(bundle), samples.MAX_FILE_BYTES)

    def test_other_terminal_states_are_valid(self):
        def mutate(bundle):
            bundle["conversations"][0]["messages"][1]["status"] = "failed"
            bundle["runs"][0]["status"] = "failed"
            bundle["runs"][0]["errorCode"] = "STREAM_INTERRUPTED"
            bundle["drafts"][1]["status"] = "applied"
            bundle["conversations"][1]["messages"][1]["status"] = "cancelled"

        bundle = _valid_variant(mutate)
        self.assertEqual(samples.schema_errors(bundle), [])
        self.assertEqual(
            samples.validate_bundle(bundle, project_path=EXAMPLE, graph_id=GRAPH), [])

    def test_usage_unknown_counters_are_allowed(self):
        def mutate(bundle):
            bundle["runs"][0]["usage"] = {
                "inputTokens": None,
                "outputTokens": 10,
                "totalTokens": None,
                "reasoningTokens": 2,
            }
            bundle["conversations"][0]["messages"][1]["usage"] = {}

        bundle = _valid_variant(mutate)
        self.assertEqual(samples.schema_errors(bundle), [])
        self.assertEqual(
            samples.validate_bundle(bundle, project_path=EXAMPLE, graph_id=GRAPH), [])

    def test_four_attachments_are_allowed(self):
        def mutate(bundle):
            bundle["conversations"][0]["messages"][0]["attachments"] = [
                {"kind": "audio", "name": f"hit-{index}.wav"} for index in range(4)
            ]

        bundle = _valid_variant(mutate)
        self.assertEqual(samples.schema_errors(bundle), [])
        self.assertEqual(
            samples.validate_bundle(bundle, project_path=EXAMPLE, graph_id=GRAPH), [])

    def test_message_run_id_may_be_missing_from_the_capped_run_list(self):
        def mutate(bundle):
            bundle["conversations"][0]["messages"][1]["runId"] = "run-ghost-999"

        bundle = _valid_variant(mutate)
        self.assertEqual(samples.schema_errors(bundle), [])
        self.assertEqual(
            samples.validate_bundle(bundle, project_path=EXAMPLE, graph_id=GRAPH), [])
        self.assertEqual(_classify(bundle)["state"], "ok")

    def test_ascii_code_at_the_byte_cap_is_valid(self):
        def mutate(bundle):
            bundle["drafts"][0]["code"] = "x" * samples.MAX_CODE_BYTES

        bundle = _valid_variant(mutate)
        self.assertEqual(samples.schema_errors(bundle), [])
        self.assertEqual(
            samples.validate_bundle(bundle, project_path=EXAMPLE, graph_id=GRAPH), [])

    def test_persisted_statuses_are_terminal_only(self):
        for status in ("sent", "pending", "streaming", "running", "drafting"):
            with self.subTest(status=status):
                bundle = _valid_variant(
                    lambda item, value=status:
                    item["conversations"][0]["messages"][0].update({"status": value})
                )
                self.assertNotEqual(samples.schema_errors(bundle), [])


class SensitiveDataTests(unittest.TestCase):
    def test_sensitive_message_variants_are_rejected(self):
        table = samples.build_samples(EXAMPLE)
        self.assertEqual(len(table["sensitive_message"]), 3)
        for bundle in table["sensitive_message"]:
            with self.subTest(fields=sorted(
                    set(bundle["conversations"][0]["messages"][1])
                    & samples.SENSITIVE_MESSAGE_FIELDS)):
                self.assertNotEqual(samples.schema_errors(bundle), [])
                problems = samples.validate_bundle(
                    bundle, project_path=EXAMPLE, graph_id=GRAPH)
                self.assertTrue(any(item.startswith("SENSITIVE") for item in problems))
                self.assertEqual(_classify(bundle)["reason"], "SENSITIVE_DATA")

    def test_sensitive_message_variants_cover_reasoning_key_and_headers(self):
        table = samples.build_samples(EXAMPLE)
        found = set()
        for bundle in table["sensitive_message"]:
            found.update(set(bundle["conversations"][0]["messages"][1])
                         & samples.SENSITIVE_MESSAGE_FIELDS)
        self.assertEqual(found, {"reasoning", "apiKey", "headers"})

    def test_valid_bundle_has_no_sensitive_fields_in_messages(self):
        bundle = samples.valid_bundle(EXAMPLE)
        for conversation in bundle["conversations"]:
            for message in conversation["messages"]:
                self.assertEqual(set(message) - samples.MESSAGE_FIELDS, set())
                self.assertEqual(set(message["attachments"][0]) - samples.ATTACHMENT_FIELDS
                                 if message["attachments"] else set(), set())
                usage = message.get("usage")
                if usage is not None:
                    self.assertEqual(set(usage) - samples.USAGE_FIELDS, set())

    def test_bundle_attachment_payload_is_rejected(self):
        samples_table = samples.build_samples(EXAMPLE)
        bundle = samples_table["attachment_payload"]
        self.assertNotEqual(samples.schema_errors(bundle), [])
        self.assertEqual(_classify(bundle)["state"], "invalid")

    def test_top_level_and_nested_unknown_fields_are_rejected(self):
        cases = {
            "top": lambda b: b.update({"extra": True}),
            "project": lambda b: b["project"].update({"extra": True}),
            "conversation": lambda b: b["conversations"][0].update({"extra": True}),
            "message": lambda b: b["conversations"][0]["messages"][0].update({"extra": True}),
            "run": lambda b: b["runs"][0].update({"extra": True}),
            "draft": lambda b: b["drafts"][0].update({"extra": True}),
            "usage": lambda b: b["runs"][0]["usage"].update({"costUsd": 1}),
            "attachment": lambda b: b["conversations"][0]["messages"][0].update(
                {"attachments": [{"kind": "image", "name": "a.png", "bytes": "AAA"}]}),
        }
        for label, mutate in cases.items():
            with self.subTest(where=label):
                self.assertNotEqual(samples.schema_errors(_valid_variant(mutate)), [])

    def test_visible_text_is_not_a_secret_channel(self):
        # Message text is user-visible content: words like "reasoning" or "apiKey"
        # are allowed there. Only provider/credential *fields* are excluded.
        def mutate(bundle):
            bundle["conversations"][0]["messages"][0]["text"] = (
                "帮助我理解 reasoning 和 apiKey 的区别，不要记录密钥。"
            )

        bundle = _valid_variant(mutate)
        self.assertEqual(samples.schema_errors(bundle), [])
        self.assertEqual(
            samples.validate_bundle(bundle, project_path=EXAMPLE, graph_id=GRAPH), [])


class BindingTests(unittest.TestCase):
    def test_mismatched_binding_sample_is_treated_as_no_history(self):
        table = samples.build_samples(EXAMPLE)
        result = _classify(table["mismatched_binding"])
        self.assertEqual(result["state"], "mismatch")
        self.assertIsNone(result["bundle"])
        self.assertTrue(all(item.startswith("BINDING") for item in result["errors"]))

    def test_each_binding_variant_is_rejected(self):
        variants = samples.binding_mismatches(EXAMPLE)
        prefixes = {
            "key": "BINDING_KEY",
            "path": "BINDING_PATH",
            "fileName": "BINDING_FILENAME",
        }
        for name, prefix in prefixes.items():
            with self.subTest(binding=name):
                problems = samples.validate_bundle(
                    variants[name], project_path=EXAMPLE, graph_id=GRAPH)
                self.assertTrue(any(item.startswith(prefix) for item in problems))
                self.assertEqual(_classify(variants[name])["state"], "mismatch")
        problems = samples.validate_bundle(
            variants["graphId"], project_path=EXAMPLE, graph_id=GRAPH)
        self.assertTrue(any(item.startswith("BINDING_GRAPH") for item in problems))
        self.assertEqual(
            _classify(variants["graphId"], graph_id=GRAPH)["state"], "mismatch")

    def test_graph_id_must_be_supplied_to_confirm_the_binding(self):
        # A reader without the live session graph id cannot confirm the bundle,
        # so the HTTP layer MUST pass the session graph id when restoring.
        variant = samples.binding_mismatches(EXAMPLE)["graphId"]
        self.assertEqual(_classify(variant, graph_id=None)["state"], "ok")
        self.assertEqual(_classify(variant, graph_id=GRAPH)["state"], "mismatch")

    def test_file_name_must_match_the_path_basename(self):
        variant = samples.binding_mismatches(EXAMPLE)["fileName"]
        problems = samples.validate_bundle(variant, project_path=EXAMPLE, graph_id=GRAPH)
        self.assertTrue(any(item.startswith("BINDING_FILENAME") for item in problems))

    def test_history_file_of_one_project_is_not_read_as_another(self):
        with tempfile.TemporaryDirectory(prefix="anae-history-bind-") as temp:
            root = Path(temp)
            alpha = root / "alpha.soundgraph"
            beta = root / "beta.soundgraph"
            alpha.write_text("{}", encoding="utf-8")
            beta.write_text("{}", encoding="utf-8")
            bundle = samples.valid_bundle(str(alpha))
            target = samples.history_file_for_path(beta)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(samples.sample_text(bundle), encoding="utf-8")
            result = samples.read_history_file(
                target, project_path=str(beta), graph_id=GRAPH)
            self.assertEqual(result["state"], "mismatch")
            self.assertIsNone(result["bundle"])
            self.assertEqual(target.read_text(encoding="utf-8"),
                             samples.sample_text(bundle))


class VersionAndCorruptionTests(_TempProjectCase):
    def test_unknown_version_is_no_history(self):
        table = samples.build_samples(EXAMPLE)
        result = _classify(table["unknown_version"])
        self.assertEqual(result["state"], "unknown_version")
        self.assertIsNone(result["bundle"])
        self.assertNotEqual(
            samples.schema_errors(table["unknown_version"]), [])

    def test_corrupted_json_text_is_not_fatal(self):
        table = samples.build_samples(EXAMPLE)
        result = _classify(table["corrupted_json_text"])
        self.assertEqual(result["state"], "corrupted")
        self.assertIsNone(result["bundle"])

    def test_corrupted_history_file_is_kept_and_project_untouched(self):
        target = samples.history_file_for_path(self.project)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("{not json at all", encoding="utf-8")
        project_before = self.project.read_bytes()
        result = samples.read_history_file(
            target, project_path=str(self.project), graph_id=GRAPH)
        self.assertEqual(result["state"], "corrupted")
        self.assertIsNone(result["bundle"])
        self.assertEqual(target.read_text(encoding="utf-8"), "{not json at all")
        self.assertEqual(self.project.read_bytes(), project_before)

    def test_missing_history_is_empty_not_an_error(self):
        result = samples.read_history_file(
            samples.history_file_for_path(self.project),
            project_path=str(self.project), graph_id=GRAPH)
        self.assertEqual(result["state"], "missing")
        self.assertIsNone(result["bundle"])

    def test_oversized_history_file_is_invalid_and_kept(self):
        target = samples.history_file_for_path(self.project)
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = b"x" * (samples.MAX_FILE_BYTES + 1)
        target.write_bytes(payload)
        result = samples.read_history_file(
            target, project_path=str(self.project), graph_id=GRAPH)
        self.assertEqual(result["state"], "invalid")
        self.assertEqual(result["reason"], "TOO_LARGE")
        self.assertEqual(target.stat().st_size, len(payload))

    def test_directory_in_place_of_the_file_is_reported_not_raised(self):
        target = samples.history_file_for_path(self.project)
        target.mkdir(parents=True, exist_ok=True)
        result = samples.read_history_file(
            target, project_path=str(self.project), graph_id=GRAPH)
        self.assertEqual(result["state"], "invalid")
        self.assertIn(result["reason"], ("READ_FAILED", "TOO_LARGE"))
        self.assertTrue(target.is_dir())

    def test_reader_never_raises_on_arbitrary_text(self):
        inputs = (
            "", "null", "[]", "{}", '{"version": 1}', "not json",
            '{"format": "anae-project-history"}',
            "\ufeff{}",
        )
        for text in inputs:
            with self.subTest(text=text[:20]):
                result = samples.classify_history_text(
                    text, project_path=EXAMPLE, graph_id=GRAPH)
                self.assertIn(result["state"], samples.READER_STATES)
                self.assertIsNone(result["bundle"])


class LimitTests(unittest.TestCase):
    def test_oversized_text_sample_is_rejected(self):
        table = samples.build_samples(EXAMPLE)
        bundle = table["oversized_text"]
        self.assertNotEqual(samples.schema_errors(bundle), [])
        self.assertEqual(_classify(bundle)["state"], "invalid")

    def test_draft_code_byte_cap_is_checked_beyond_the_schema_guard(self):
        table = samples.build_samples(EXAMPLE)
        bundle = table["oversized_draft_code"]
        code = bundle["drafts"][0]["code"]
        self.assertLessEqual(len(code), samples.MAX_CODE_BYTES)
        self.assertGreater(len(code.encode("utf-8")), samples.MAX_CODE_BYTES)
        self.assertEqual(samples.schema_errors(bundle), [])
        problems = samples.validate_bundle(bundle, project_path=EXAMPLE, graph_id=GRAPH)
        self.assertTrue(any(item.startswith("LIMIT_CODE_BYTES") for item in problems))
        result = _classify(bundle)
        self.assertEqual(result["state"], "invalid")

    def test_collection_limits_are_enforced(self):
        table = samples.build_samples(EXAMPLE)
        names = (
            "too_many_conversations",
            "too_many_messages",
            "too_many_runs",
            "too_many_drafts",
            "too_many_attachments",
        )
        for name in names:
            with self.subTest(sample=name):
                self.assertNotEqual(samples.schema_errors(table[name]), [])
                self.assertEqual(_classify(table[name])["state"], "invalid")

    def test_checkpoints_are_reserved_and_must_stay_empty(self):
        table = samples.build_samples(EXAMPLE)
        bundle = table["checkpoints_non_empty"]
        self.assertNotEqual(samples.schema_errors(bundle), [])
        self.assertEqual(_classify(bundle)["state"], "invalid")

    def test_file_over_two_mib_is_rejected_even_when_structurally_valid(self):
        bundle = samples.valid_bundle(EXAMPLE)
        conversations = []
        for conv_index in range(5):
            conversation = copy.deepcopy(bundle["conversations"][0])
            conversation["id"] = f"conv-overcap-{conv_index}"
            conversation["messages"] = []
            for message_index in range(samples.MAX_MESSAGES):
                message = copy.deepcopy(bundle["conversations"][0]["messages"][0])
                message["id"] = f"msg-overcap-{conv_index}-{message_index}"
                message["text"] = "y" * 2500
                conversation["messages"].append(message)
            conversations.append(conversation)
        bundle["conversations"] = conversations
        bundle["runs"] = []
        bundle["drafts"] = []
        self.assertGreater(samples.encoded_size(bundle), samples.MAX_FILE_BYTES)
        self.assertEqual(samples.schema_errors(bundle), [])
        problems = samples.validate_bundle(bundle, project_path=EXAMPLE, graph_id=GRAPH)
        self.assertTrue(any(item.startswith("LIMIT_FILE_BYTES") for item in problems))

    def test_impossible_calendar_timestamp_is_rejected_semantically(self):
        table = samples.build_samples(EXAMPLE)
        bundle = table["impossible_timestamp"]
        self.assertEqual(samples.schema_errors(bundle), [])
        problems = samples.validate_bundle(bundle, project_path=EXAMPLE, graph_id=GRAPH)
        self.assertTrue(any(item.startswith("TIMESTAMP_INVALID") for item in problems))

    def test_non_utc_timestamp_is_rejected_by_the_schema(self):
        table = samples.build_samples(EXAMPLE)
        self.assertNotEqual(samples.schema_errors(table["non_utc_timestamp"]), [])

    def test_dangling_run_reference_is_rejected_on_write(self):
        table = samples.build_samples(EXAMPLE)
        bundle = table["dangling_run_reference"]
        self.assertEqual(samples.schema_errors(bundle), [])
        problems = samples.validate_bundle(bundle, project_path=EXAMPLE, graph_id=GRAPH)
        self.assertTrue(any(item.startswith("REFERENCE_RUN_CONVERSATION")
                            for item in problems))
        self.assertEqual(_classify(bundle)["reason"], "REFERENCE_OUT_OF_BUNDLE")

    def test_role_status_coupling_is_checked(self):
        table = samples.build_samples(EXAMPLE)
        bundle = table["role_status_mismatch"]
        self.assertEqual(samples.schema_errors(bundle), [])
        problems = samples.validate_bundle(bundle, project_path=EXAMPLE, graph_id=GRAPH)
        self.assertTrue(any(item.startswith("STATUS_ROLE") for item in problems))


class SampleTableTests(unittest.TestCase):
    def test_required_sample_names_exist(self):
        table = samples.build_samples(EXAMPLE)
        for name in REQUIRED_SAMPLES:
            self.assertIn(name, table)

    def test_sample_expectations_cover_the_table(self):
        table = samples.build_samples(EXAMPLE)
        self.assertEqual(set(samples.SAMPLE_EXPECTATIONS), set(table))

    def test_sample_expectations_match_the_reference_reader(self):
        path = EXAMPLE
        table = samples.build_samples(path)
        for name, expected in samples.SAMPLE_EXPECTATIONS.items():
            value = table[name]
            items = value if isinstance(value, list) else [value]
            for item in items:
                with self.subTest(sample=name):
                    result = _classify(item, project_path=path)
                    self.assertEqual(result["state"], expected)
                    if expected == "ok":
                        self.assertIsNotNone(result["bundle"])
                        self.assertEqual(
                            samples.validate_bundle(
                                item, project_path=path, graph_id=GRAPH), [])
                    else:
                        self.assertIsNone(result["bundle"])

    def test_invalid_bundles_are_also_rejected_by_the_writer_validation(self):
        path = EXAMPLE
        table = samples.build_samples(path)
        for name, expected in samples.SAMPLE_EXPECTATIONS.items():
            value = table[name]
            if expected == "ok" or not isinstance(value, dict):
                continue
            with self.subTest(sample=name):
                self.assertNotEqual(
                    samples.validate_bundle(value, project_path=path, graph_id=GRAPH), [])

    def test_sample_value_shapes(self):
        table = samples.build_samples(EXAMPLE)
        self.assertIsNone(table["missing_history"])
        self.assertIsInstance(table["corrupted_json_text"], str)
        self.assertIsInstance(table["sensitive_message"], list)
        self.assertEqual(len(table["sensitive_message"]), 3)
        for name, value in table.items():
            if name in ("missing_history", "corrupted_json_text", "sensitive_message"):
                continue
            with self.subTest(sample=name):
                self.assertIsInstance(value, dict)

    def test_samples_are_independent_copies(self):
        first = samples.build_samples(EXAMPLE)
        second = samples.build_samples(EXAMPLE)
        first["valid_bundle"]["project"]["key"] = "ph-0000000000000000"
        first["valid_bundle"]["conversations"][0]["messages"][0]["text"] = "changed"
        self.assertNotEqual(second["valid_bundle"]["project"]["key"],
                            "ph-0000000000000000")
        self.assertNotEqual(
            second["valid_bundle"]["conversations"][0]["messages"][0]["text"], "changed")


class SaveConsistencyTests(_TempProjectCase):
    def test_compare_and_swap_accepts_current_or_unconditional_writes(self):
        current = "2026-12-13T00:02:00Z"
        cases = (
            (None, None, True),
            (current, None, True),
            (None, current, True),
            (current, current, True),
            (current, "2026-12-13T00:02:01Z", False),
            (current, "2026-12-13T00:01:59Z", False),
        )
        for stored, expected, accepted in cases:
            with self.subTest(stored=stored, expected=expected):
                result = samples.check_expected_saved_at(stored, expected)
                self.assertEqual(result["accepted"], accepted)
                if not accepted:
                    self.assertEqual(result["code"], "HISTORY_CONFLICT")

    def test_stale_write_detection(self):
        current = "2026-12-13T00:02:00Z"
        self.assertFalse(samples.is_stale_write(None, current))
        self.assertFalse(samples.is_stale_write(current, current))
        self.assertFalse(samples.is_stale_write(current, "2026-12-13T00:02:01Z"))
        self.assertTrue(samples.is_stale_write(current, "2026-12-13T00:01:59Z"))
        self.assertTrue(samples.is_stale_write(current, None))
        self.assertTrue(samples.is_stale_write(current, "not-a-time"))

    def test_unavailable_history_directory_is_reported_not_raised(self):
        # Block the history root with a file: a real read-only/broken volume
        # produces the same OSError shape, which must map to HISTORY_UNAVAILABLE.
        (self.root / ".anae").write_text("blocked", encoding="utf-8")
        project_before = self.project.read_bytes()
        result = samples.probe_history_directory(str(self.project))
        self.assertEqual(result["state"], "unavailable")
        self.assertEqual(result["code"], "HISTORY_UNAVAILABLE")
        self.assertEqual(self.project.read_bytes(), project_before)

    def test_writable_history_directory_probe(self):
        result = samples.probe_history_directory(str(self.project))
        self.assertEqual(result["state"], "ok")
        directory = Path(result["directory"])
        self.assertTrue(directory.is_dir())
        self.assertIn(".anae", directory.parts)
        self.assertIn("history", directory.parts)
        self.assertEqual(directory.name, samples.project_key(self.project))

    def test_saved_project_still_opens_when_history_is_unreadable(self):
        target = samples.history_file_for_path(self.project)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"\xff\xfe not utf8")
        project_before = self.project.read_bytes()
        result = samples.read_history_file(
            target, project_path=str(self.project), graph_id=GRAPH)
        self.assertEqual(result["state"], "corrupted")
        self.assertEqual(self.project.read_bytes(), project_before)


if __name__ == "__main__":
    unittest.main()
