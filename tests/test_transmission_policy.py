from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from schedule_helper.desktop_store import DesktopStore
from schedule_helper.transmission import TransmissionError, authorize, prepare, set_policy


class TransmissionTests(TestCase):
    def test_mask_all_text_fields_and_keep_date(self):
        source = {"memo": "연락처 010-1234-5678", "materials": ["제출기한 2028-02-29", "주민등록번호 900101-1234567"],
                  "context": [{"answer": "계좌번호: 123-456-789012, 연락처 name@example.invalid"}]}
        payload, images = prepare("mask", source)
        self.assertEqual(images, ())
        self.assertEqual(payload["materials"][0], "제출기한 2028-02-29")
        for value in ("010-1234-5678", "900101-1234567", "123-456-789012", "name@example.invalid"):
            self.assertNotIn(value, str(payload))
            self.assertIn(value, str(source))

    def test_masking_never_forwards_original_captures_even_after_confirmation(self):
        for mode in ("mask", "mask_confirm"):
            with self.subTest(mode=mode), self.assertRaises(TransmissionError):
                prepare(mode, "본문", [("image/png", b"opaque fixture")], confirm=lambda *_: True)

    def test_confirmation_denial_and_policy_block_stop_the_request(self):
        requested = []
        with self.assertRaises(TransmissionError):
            prepare("confirm", "연락처 010-1234-5678", confirm=lambda *args: requested.append(args))
        self.assertEqual(requested, [(1, 0)])
        with self.assertRaises(TransmissionError):
            prepare("blocked", "합성 자료", confirm=lambda *_: self.fail("blocked settings cannot be bypassed"))
        with self.assertRaises(TransmissionError):
            prepare("unknown", "합성 자료")

    def test_defaults_preserve_inputs_and_combined_mode_confirms_redaction(self):
        images = [("image/png", b"fixture")]
        self.assertEqual(prepare("plain", "원문", images), ("원문", tuple(images)))
        self.assertEqual(prepare("mask_confirm", "010-1234-5678", confirm=lambda *args: args == (1, 0)),
                         ("[민감정보 가림]", ()))

    def test_approved_payload_expires_when_source_or_policy_changes(self):
        with TemporaryDirectory() as folder, DesktopStore(Path(folder) / "workspace.sqlite3") as store:
            ident = store.create_source("원문")
            version = store.source(ident)["revision"]
            _, _, guard = authorize(store, None, "선택 범위", source_id=ident,
                                    source_revision=version, include_guard=True)
            guard()
            store.set_source_memo(ident, "다른 메모")
            with self.assertRaises(TransmissionError):
                guard()
            _, _, guard = authorize(store, None, "선택 범위", include_guard=True)
            set_policy(store, "blocked")
            set_policy(store, "plain")
            with self.assertRaises(TransmissionError):
                guard()
