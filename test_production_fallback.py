import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ai_multi import AIError, Orchestrator
from providers import Cancelled


class ProductionFallbackTest(unittest.TestCase):
    def setUp(self):
        self.runner = SimpleNamespace(
            store=SimpleNamespace(candidates=lambda: [
                ("groq", "primary"), ("groq", "secondary"),
                ("openrouter", "free"), ("cerebras", "trial"),
            ]),
            call=Mock(),
        )

    def generate(self, target="auto", cancelled=lambda: False):
        request = {"production": {"operation": "idea", "category": "science", "target": target}}
        return Orchestrator.generate_production(self.runner, request, cancelled)

    def test_timeout_traverses_distinct_providers_before_retrying(self):
        self.runner.call.side_effect = [
            AIError("provider_timeout", True), AIError("provider_timeout", True), ({"title": "Lua"}, None)
        ]
        self.assertEqual("cerebras", self.generate()["provider"])
        self.assertEqual(
            ["groq", "openrouter", "cerebras"],
            [call.args[0] for call in self.runner.call.call_args_list],
        )

    def test_explicit_provider_respects_two_attempt_limit(self):
        self.runner.call.side_effect = AIError("provider_timeout", True)
        with patch("ai_multi.time.sleep"), patch("ai_multi.time.monotonic", side_effect=[0, 2]):
            with self.assertRaisesRegex(AIError, "provider_timeout"):
                self.generate("groq")
        self.assertEqual(2, self.runner.call.call_count)
        self.assertTrue(all(call.args[:2] == ("groq", "primary") for call in self.runner.call.call_args_list))

    def test_does_not_retry_after_cancellation(self):
        self.runner.call.side_effect = AIError("provider_timeout", True)
        with self.assertRaises(Cancelled):
            self.generate(cancelled=lambda: self.runner.call.called)
        self.runner.call.assert_called_once()

    def test_blocked_provider_does_not_consume_remaining_candidates(self):
        self.runner.store.candidates = lambda: [
            ("groq", "primary"), ("groq", "secondary"),
            ("openrouter", "primary"), ("openrouter", "secondary"),
        ]
        self.runner.call.side_effect = [
            AIError("auth_failed"), AIError("provider_timeout", True), ({"title": "Lua"}, None)
        ]
        self.assertEqual("openrouter", self.generate()["provider"])
        self.assertEqual([("groq", "primary"), ("openrouter", "primary"), ("openrouter", "secondary")],
                         [call.args[:2] for call in self.runner.call.call_args_list])

    def test_expired_trial_never_retried(self):
        self.runner.store.candidates = lambda: [("cerebras", "trial"), ("groq", "primary")]
        self.runner.call.side_effect = [AIError("trial_expired", True), ({"title": "Lua"}, None)]
        self.assertEqual("groq", self.generate()["provider"])
        self.assertEqual(2, self.runner.call.call_count)

    def test_total_attempt_budget_is_never_exceeded(self):
        self.runner.call.side_effect = AIError("provider_timeout", True)
        with self.assertRaisesRegex(AIError, "provider_timeout"):
            self.generate()
        self.assertEqual(3, self.runner.call.call_count)

    def test_invalid_board_repairs_before_fallback_and_preserves_cause(self):
        self.runner.call.side_effect=[AIError("invalid_storyboard",True,issues=("scenes.0.shots.0.camera:reference",)),AIError("production_contract_invalid",True),AIError("model_unavailable")]
        with self.assertRaisesRegex(AIError,"production_contract_invalid"):self.generate()
        calls=self.runner.call.call_args_list
        self.assertEqual(calls[0].args[:2],calls[1].args[:2])
        self.assertIn("camera:reference",calls[1].args[3][-1]["content"])

    def test_rate_limit_after_validation_failure_does_not_hide_cause(self):
        self.runner.call.side_effect=[AIError("invalid_storyboard",True,issues=("props.id:literal_error",)),AIError("invalid_storyboard",True),AIError("rate_limit")]
        with self.assertRaisesRegex(AIError,"invalid_storyboard"):self.generate()
        self.assertEqual(3,self.runner.call.call_count)

    def test_reviewed_free_replacements_are_scoped_to_attested_configuration(self):
        from ai_multi import effective_models,OPENROUTER_LEGACY,OPENROUTER_CURRENT,free_catalog,CINEMA,payload
        self.assertEqual(effective_models("openrouter",OPENROUTER_LEGACY),OPENROUTER_CURRENT)
        self.assertEqual(effective_models("openrouter",[]),())
        self.assertEqual(effective_models("openrouter",[OPENROUTER_CURRENT[1]]),(OPENROUTER_CURRENT[1],))
        m=OPENROUTER_CURRENT[0]
        free_catalog({"id":m,"pricing":{"prompt":"0","completion":"0"},"supported_parameters":["response_format"]},m,CINEMA)
        self.assertEqual(payload("openrouter",m,[],CINEMA)["provider"]["max_price"]["completion"],0)
        with self.assertRaises(AIError):free_catalog({"id":m,"pricing":{"prompt":"0","completion":"0.0001"},"supported_parameters":["response_format"]},m,CINEMA)

    def test_original_semantic_error_survives_rejected_request_and_rate_limit(self):
        self.runner.call.side_effect=[AIError("production_contract_invalid",True,issues=("board.plan_camera:value_error",)),AIError("request_rejected"),AIError("rate_limit")]
        with self.assertRaisesRegex(AIError,"production_contract_invalid"):self.generate()
        self.assertEqual(3,self.runner.call.call_count)
