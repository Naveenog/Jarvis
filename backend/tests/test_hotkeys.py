import unittest

from app.hotkeys import KEY_F23, KEY_H, KEY_RIGHTALT, KEY_RIGHTSHIFT, HotkeyState


def press(state: HotkeyState, code: int) -> list[str]:
    return state.feed(code, 1)


def release(state: HotkeyState, code: int) -> list[str]:
    return state.feed(code, 0)


class HotkeyStateTests(unittest.TestCase):
    def test_copilot_alone_is_push_to_talk(self) -> None:
        state = HotkeyState()
        self.assertEqual(press(state, KEY_F23), ["ptt_start"])
        self.assertEqual(release(state, KEY_F23), ["ptt_stop"])

    def test_continuous_with_copilot_then_right_shift(self) -> None:
        state = HotkeyState()
        self.assertEqual(press(state, KEY_F23), ["ptt_start"])
        self.assertEqual(press(state, KEY_RIGHTSHIFT), ["ptt_cancel", "toggle"])
        self.assertEqual(release(state, KEY_RIGHTSHIFT), [])
        self.assertEqual(release(state, KEY_F23), [])

    def test_continuous_with_right_shift_then_copilot(self) -> None:
        state = HotkeyState()
        self.assertEqual(press(state, KEY_RIGHTSHIFT), [])
        self.assertEqual(press(state, KEY_F23), ["toggle"])
        self.assertEqual(release(state, KEY_F23), [])
        self.assertEqual(release(state, KEY_RIGHTSHIFT), [])

    def test_right_alt_chord_cancels_ptt_and_stays_inert(self) -> None:
        state = HotkeyState()
        self.assertEqual(press(state, KEY_F23), ["ptt_start"])
        self.assertEqual(press(state, KEY_RIGHTALT), ["ptt_cancel"])
        self.assertEqual(press(state, KEY_RIGHTSHIFT), [])
        self.assertEqual(release(state, KEY_RIGHTSHIFT), [])
        self.assertEqual(release(state, KEY_RIGHTALT), [])
        self.assertEqual(release(state, KEY_F23), [])

    def test_right_alt_chord_with_modifiers_first_does_nothing(self) -> None:
        state = HotkeyState()
        self.assertEqual(press(state, KEY_RIGHTALT), [])
        self.assertEqual(press(state, KEY_RIGHTSHIFT), [])
        self.assertEqual(press(state, KEY_F23), [])
        self.assertEqual(release(state, KEY_F23), [])
        self.assertEqual(release(state, KEY_RIGHTSHIFT), [])
        self.assertEqual(release(state, KEY_RIGHTALT), [])

    def test_right_alt_and_right_shift_without_copilot_do_nothing(self) -> None:
        state = HotkeyState()
        self.assertEqual(press(state, KEY_RIGHTALT), [])
        self.assertEqual(press(state, KEY_RIGHTSHIFT), [])
        self.assertEqual(release(state, KEY_RIGHTSHIFT), [])
        self.assertEqual(release(state, KEY_RIGHTALT), [])

    def test_activation_chord_survives_right_alt_released_before_right_shift(self) -> None:
        # Real keyboards can report Right Alt up before the Right Shift press.
        state = HotkeyState()
        self.assertEqual(press(state, KEY_F23), ["ptt_start"])
        self.assertEqual(press(state, KEY_RIGHTALT), ["ptt_cancel"])
        self.assertEqual(release(state, KEY_RIGHTALT), [])
        self.assertEqual(press(state, KEY_RIGHTSHIFT), [])
        self.assertEqual(release(state, KEY_RIGHTSHIFT), [])
        self.assertEqual(release(state, KEY_F23), [])

    def test_copilot_h_toggles_overlay_and_cancels_ptt(self) -> None:
        state = HotkeyState()
        self.assertEqual(press(state, KEY_F23), ["ptt_start"])
        self.assertEqual(press(state, KEY_H), ["ptt_cancel", "overlay_toggle"])
        self.assertEqual(release(state, KEY_H), [])
        # Releasing Copilot must not send the cancelled PTT capture to STT.
        self.assertEqual(release(state, KEY_F23), [])

    def test_h_without_copilot_does_nothing(self) -> None:
        state = HotkeyState()
        self.assertEqual(press(state, KEY_H), [])
        self.assertEqual(release(state, KEY_H), [])

    def test_copilot_h_is_inert_during_activation_chord(self) -> None:
        state = HotkeyState()
        self.assertEqual(press(state, KEY_F23), ["ptt_start"])
        self.assertEqual(press(state, KEY_RIGHTALT), ["ptt_cancel"])
        self.assertEqual(press(state, KEY_H), [])
        self.assertEqual(release(state, KEY_H), [])
        self.assertEqual(release(state, KEY_RIGHTALT), [])
        self.assertEqual(release(state, KEY_F23), [])

    def test_copilot_h_is_inert_after_continuous_toggle(self) -> None:
        state = HotkeyState()
        self.assertEqual(press(state, KEY_F23), ["ptt_start"])
        self.assertEqual(press(state, KEY_RIGHTSHIFT), ["ptt_cancel", "toggle"])
        self.assertEqual(press(state, KEY_H), [])
        self.assertEqual(release(state, KEY_H), [])
        self.assertEqual(release(state, KEY_RIGHTSHIFT), [])
        self.assertEqual(release(state, KEY_F23), [])

    def test_activation_arm_resets_after_copilot_release(self) -> None:
        state = HotkeyState()
        self.assertEqual(press(state, KEY_F23), ["ptt_start"])
        self.assertEqual(press(state, KEY_RIGHTALT), ["ptt_cancel"])
        self.assertEqual(release(state, KEY_RIGHTALT), [])
        self.assertEqual(release(state, KEY_F23), [])
        self.assertEqual(press(state, KEY_RIGHTSHIFT), [])
        self.assertEqual(press(state, KEY_F23), ["toggle"])
        self.assertEqual(release(state, KEY_F23), [])
        self.assertEqual(release(state, KEY_RIGHTSHIFT), [])

    def test_activation_arm_does_not_toggle_when_shift_is_repeated(self) -> None:
        state = HotkeyState()
        self.assertEqual(press(state, KEY_F23), ["ptt_start"])
        self.assertEqual(press(state, KEY_RIGHTALT), ["ptt_cancel"])
        self.assertEqual(release(state, KEY_RIGHTALT), [])
        self.assertEqual(press(state, KEY_RIGHTSHIFT), [])
        self.assertEqual(release(state, KEY_RIGHTSHIFT), [])
        self.assertEqual(press(state, KEY_RIGHTSHIFT), [])
        self.assertEqual(release(state, KEY_RIGHTSHIFT), [])
        self.assertEqual(release(state, KEY_F23), [])

    def test_copilot_and_right_alt_only_do_not_run_ptt_on_release(self) -> None:
        state = HotkeyState()
        self.assertEqual(press(state, KEY_F23), ["ptt_start"])
        self.assertEqual(press(state, KEY_RIGHTALT), ["ptt_cancel"])
        self.assertEqual(release(state, KEY_F23), [])

    def test_autorepeat_is_ignored(self) -> None:
        state = HotkeyState()
        self.assertEqual(state.feed(KEY_F23, 2), [])
        self.assertEqual(press(state, KEY_F23), ["ptt_start"])
        self.assertEqual(state.feed(KEY_F23, 2), [])
        self.assertEqual(release(state, KEY_F23), ["ptt_stop"])

    def test_alternate_copilot_code_is_supported(self) -> None:
        state = HotkeyState()
        self.assertEqual(press(state, 0x247), ["ptt_start"])
        self.assertEqual(release(state, 0x247), ["ptt_stop"])


if __name__ == "__main__":
    unittest.main()
