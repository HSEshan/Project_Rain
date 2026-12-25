"""The addressing migration: `receiver_id` and `target_type`/`target_id`.

Both shapes are meant to coexist until the contract phase deletes `receiver_id`,
so an event may arrive with either pair. The legacy cases go with it.

    cd backend/libs && python -m unittest discover -s tests
"""

import unittest
from uuid import uuid4

from libs.event.schema import (
    USER_ADDRESSED_EVENT_TYPES,
    Event,
    EventType,
    TargetType,
    target_type_for,
)

SENDER = str(uuid4())
CHANNEL = str(uuid4())
USER = str(uuid4())


class LegacyProducer(unittest.TestCase):
    """Something that still sets only `receiver_id`."""

    def test_a_message_is_inferred_to_be_channel_addressed(self):
        event = Event(
            event_type=EventType.MESSAGE, sender_id=SENDER, receiver_id=CHANNEL, text="hi"
        )
        self.assertEqual(event.target_type, TargetType.CHANNEL)
        self.assertEqual(event.target_id, CHANNEL)
        self.assertEqual(event.channel_id, CHANNEL)

    def test_a_notification_is_inferred_to_be_user_addressed(self):
        event = Event(
            event_type=EventType.NOTIFICATION, sender_id=SENDER, receiver_id=USER, text=""
        )
        self.assertEqual(event.target_type, TargetType.USER)
        self.assertEqual(event.user_id, USER)

    def test_every_event_type_has_an_inferred_addressing(self):
        for event_type in EventType:
            expected = (
                TargetType.USER
                if event_type in USER_ADDRESSED_EVENT_TYPES
                else TargetType.CHANNEL
            )
            with self.subTest(event_type=event_type):
                self.assertEqual(target_type_for(event_type), expected)


class NewProducer(unittest.TestCase):
    """Something that sets only the new pair, as the web client now does."""

    def test_receiver_id_is_copied_back_for_old_consumers(self):
        event = Event(
            event_type=EventType.MESSAGE,
            sender_id=SENDER,
            target_type=TargetType.CHANNEL,
            target_id=CHANNEL,
            text="hi",
        )
        self.assertEqual(event.receiver_id, CHANNEL)

    def test_a_stated_target_wins_over_a_disagreeing_receiver_id(self):
        event = Event(
            event_type=EventType.MESSAGE,
            sender_id=SENDER,
            receiver_id=str(uuid4()),
            target_type=TargetType.CHANNEL,
            target_id=CHANNEL,
            text="hi",
        )
        self.assertEqual(event.channel_id, CHANNEL)

    def test_a_stated_type_wins_over_the_inferred_one(self):
        """The point of the field: addressing no longer follows from the type."""
        event = Event(
            event_type=EventType.MESSAGE,
            sender_id=SENDER,
            target_type=TargetType.USER,
            target_id=USER,
            text="",
        )
        self.assertEqual(event.target_type, TargetType.USER)


class Accessors(unittest.TestCase):
    def test_reading_a_user_event_as_a_channel_raises(self):
        event = Event(
            event_type=EventType.NOTIFICATION, sender_id=SENDER, receiver_id=USER, text=""
        )
        with self.assertRaises(ValueError):
            event.channel_id

    def test_reading_a_channel_event_as_a_user_raises(self):
        event = Event(
            event_type=EventType.MESSAGE, sender_id=SENDER, receiver_id=CHANNEL, text=""
        )
        with self.assertRaises(ValueError):
            event.user_id

    def test_an_event_with_no_address_at_all_is_refused(self):
        with self.assertRaises(ValueError):
            Event(event_type=EventType.MESSAGE, sender_id=SENDER, text="hi")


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
