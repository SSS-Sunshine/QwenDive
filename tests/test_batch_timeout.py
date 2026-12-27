"""Gateway protocol tests. No model server or real WebSocket is needed."""
import os
import unittest
from unittest.mock import AsyncMock, Mock, patch


class GatewayBatchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # Avoid loading machine-specific proxy transports in the global HTTP client.
        with patch.dict(os.environ, {"NO_PROXY": "*", "no_proxy": "*"}):
            try:
                from server.gateway import NativeSkydiveSession
            except ModuleNotFoundError as exc:
                if exc.name in {"av", "fastapi", "httpx", "numpy", "PIL"}:
                    self.skipTest("Install requirements-server.txt for gateway tests")
                raise
        self.execute = NativeSkydiveSession.execute_batch_on_client
        self.session = Mock(pending_exec={}, send_json=AsyncMock())

    async def test_timeout_cancels_only_original_request(self):
        result = await self.execute(self.session, [], timeout_s=0.01)
        request, cancel = [call.args[0] for call in self.session.send_json.await_args_list]
        self.assertEqual(result, {"ok": False, "error": "client_timeout"})
        self.assertEqual(cancel, {"type": "cancel_batch", "req_id": request["req_id"]})
        self.assertFalse(self.session.pending_exec)

    async def test_success_reserves_reply_time_without_cancel(self):
        async def reply(message):
            self.assertEqual(message["budget_ms"], 16000)
            self.session.pending_exec[message["req_id"]].set_result({"ok": True})

        self.session.send_json.side_effect = reply
        result = await self.execute(self.session, [])
        self.assertTrue(result["ok"])
        self.session.send_json.assert_awaited_once()
        self.assertFalse(self.session.pending_exec)
