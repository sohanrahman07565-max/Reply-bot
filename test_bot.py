import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from bot import Replies, dispatch


def message(text, user=1, group=False):
    return {"message_id": 42, "text": text, "from": {"id": user, "is_bot": False},
            "chat": {"type": "supergroup" if group else "private", "id": -100 if group else user}}


class BotTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "test.db"
        self.bot = self.open_bot()
        self.code = self.bot.code
        self.assertIsNone(self.bot.handle(message("/claim ভুল", 9)))
        self.assertIsNone(self.bot.handle(message("/claim " + self.code, 9, True)))
        self.bot.handle(message("/claim " + self.code))
        self.assertEqual(self.bot.owner, 1)

    def open_bot(self):
        db = sqlite3.connect(self.path)
        self.addCleanup(db.close)
        return Replies(db, "TestBot")

    def test_private_management(self):
        self.bot.handle(message("/set Hi | Hello"))
        for cmd in ("/set Hi | wrong", "/delete Hi", "/list", "/claim " + self.code):
            self.assertIsNone(self.bot.handle(message(cmd, 2)))
            self.assertIsNone(self.bot.handle(message(cmd, 1, True)))
        self.assertEqual(self.bot.handle(message("HI", 2)), "Hello")
        self.assertIsNone(self.bot.handle(message("Hi!", 2)))
        self.assertIsNone(self.bot.handle(message("Hi there", 2)))
        self.assertIsNone(self.bot.handle(message("/set Hi | wrong") | {"forward_origin": {"type": "user"}}))

    def test_steps_and_persistence(self):
        self.bot.handle(message("/add"))
        self.bot.handle(message("কেমন আছো?"))
        self.assertIsNone(self.bot.handle(message("অন্য কথা", 2)))
        self.assertIsNone(self.bot.handle(message("গ্রুপ", 1, True)))
        self.bot.handle(message("ভালো আছি 😊"))
        restarted = self.open_bot()
        self.assertIsNone(restarted.code)
        self.assertEqual(restarted.owner, 1)
        self.assertEqual(restarted.handle(message("  কেমন   আছো? ", 2)), "ভালো আছি 😊")
        restarted.handle(message("/set কেমন আছো? | ভালো | তুমি?"))
        self.assertIn("ভালো | তুমি?", restarted.handle(message("/list")))
        restarted.handle(message("/delete কেমন আছো?"))
        self.assertIsNone(restarted.handle(message("কেমন আছো?", 2)))

    def test_dispatch(self):
        call = Mock()
        self.bot.handle(message("/set দাম | ৫০০ টাকা"))
        msg = message("দাম", 2, True) | {"is_topic_message": True, "message_thread_id": 8}
        dispatch(self.bot, msg, call)
        call.assert_called_once_with("sendMessage", chat_id=-100, text="৫০০ টাকা",
            reply_parameters={"message_id": 42, "allow_sending_without_reply": True}, message_thread_id=8)
        msg["from"]["is_bot"] = True
        dispatch(self.bot, msg, call)
        dispatch(self.bot, message("অন্য কথা"), call)
        self.assertEqual(call.call_count, 1)

    def test_paging_and_cancel(self):
        for i in range(11):
            self.bot.handle(message(f"/set test{i:02} | answer{i}"))
        self.assertIn("/list 2", self.bot.handle(message("/list")))
        self.assertIn("answer10", self.bot.handle(message("/list 2")))
        self.bot.handle(message("/add"))
        self.bot.handle(message("something"))
        self.bot.handle(message("/cancel"))
        self.assertEqual(self.bot.handle(message("test01")), "answer1")


if __name__ == "__main__":
    unittest.main()
