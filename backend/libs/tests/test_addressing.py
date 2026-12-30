"""Every event states who it is for: `target_type` and `target_id`.

    cd backend/libs && python -m unittest discover -s tests
"""

import unittest
from uuid import uuid4

from libs.event.schema import Event, EventType, TargetType
from pydantic import ValidationError

SENDER = str(uuid4())
CHANNEL = str(uuid4())
USER = str(uuid4())


def event(**fields) -> Event:
    return Event(
        **{
            "event_type": EventType.MESSAGE,
            "sender_id": SENDER,
            "target_type": TargetType.CHANNEL,
            "target_id": CHANNEL,
            "text": "hi",
            **fields,
        }
    )


class Accessors(unittest.TestCase):
    def test_each_reads_its_own_kind_of_target(self):
        self.assertEqual(event().channel_id, CHANNEL)
        self.assertEqual(
            event(target_type=TargetType.USER, target_id=USER).user_id, USER
        )

    def test_reading_a_user_event_as_a_channel_raises(self):
        with self.assertRaises(ValueError):
            _ = event(target_type=TargetType.USER, target_id=USER).channel_id

    def test_reading_a_channel_event_as_a_user_raises(self):
        with self.assertRaises(ValueError):
            _ = event().user_id


class Refused(unittest.TestCase):
    def test_an_incomplete_address(self):
        payload = event().model_dump()
        for missing in ("target_type", "target_id"):
            with self.subTest(missing=missing), self.assertRaises(ValidationError):
                Event(**{k: v for k, v in payload.items() if k != missing})

    def test_an_id_that_is_not_a_uuid(self):
        for value in ("", "nope"):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                event(target_id=value)


class RoundTrip(unittest.TestCase):
    def test_addressing_survives_the_bus(self):
        cases = [
            (EventType.MESSAGE, TargetType.CHANNEL, CHANNEL),
            (EventType.NOTIFICATION, TargetType.USER, USER),
            # Stated against what its type would imply, so inference cannot
            # be what makes it come out right
            (EventType.MESSAGE_UPDATE, TargetType.USER, USER),
        ]
        for event_type, target_type, target_id in cases:
            with self.subTest(event_type=event_type, target_type=target_type):
                original = Event(
                    event_type=event_type,
                    sender_id=SENDER,
                    target_type=target_type,
                    target_id=target_id,
                    text="x",
                    metadata={"action": "anything"},
                )
                received = Event.model_validate_json(original.model_dump_json())
                self.assertEqual(received, original)


if __name__ == "__main__":
    unittest.main()
