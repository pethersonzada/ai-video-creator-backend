"""Check trial preservation without network, database credentials or provider calls."""
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import Mock

from ai_multi import AIError, Settings, Store


class TrialPreservationTest(TestCase):
    def setUp(self):
        self.expiry = datetime.now(timezone.utc) + timedelta(days=2)
        self.db = Mock()
        self.db.execute.return_value.fetchone.return_value = (b"sealed", self.expiry)
        self.store = Store(lambda: nullcontext(self.db), "fixture-account")
        self.store.encrypt = Mock(return_value=b"new-sealed")

    def stored_params(self):
        return next(c.args[1] for c in self.db.execute.call_args_list
                    if c.args[0].startswith("INSERT INTO byok_provider_config"))

    def test_disable_preserves_expiry_for_existing_key(self):
        self.store.config("cerebras", Settings(models=[], enabled=False))
        params = self.stored_params()
        self.assertEqual(b"sealed", params[1])
        self.assertFalse(params[3])
        self.assertEqual(self.expiry, params[5])
        self.store.encrypt.assert_not_called()

    def test_replacement_does_not_inherit_trial_expiry(self):
        self.store.config("cerebras", Settings(key="fixture-new-key-12345", models=[], enabled=False))
        params = self.stored_params()
        self.assertEqual(b"new-sealed", params[1])
        self.assertIsNone(params[5])

    def test_enable_still_requires_explicit_attestation(self):
        with self.assertRaisesRegex(AIError, "trial_authorization_required"):
            self.store.config("cerebras", Settings(models=["gpt-oss-120b"], enabled=True, free_attested=True))
        self.db.execute.assert_not_called()

    def test_enable_rejects_expired_trial(self):
        past = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        with self.assertRaisesRegex(AIError, "trial_expiry_invalid"):
            self.store.config("cerebras", Settings(models=["gpt-oss-120b"], enabled=True, free_attested=True, trial_until=past))
        self.db.execute.assert_not_called()
