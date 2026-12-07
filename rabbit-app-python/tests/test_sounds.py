import asyncio
import ctypes
import io
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, call, patch
import wave

from rabbit_app.controller import AppController
from rabbit_app.sounds import ActionSounds, MacSoundPlayer, TONES, tone_wave


class SoundControllerTests(unittest.IsolatedAsyncioTestCase):
    async def test_actual_start_and_end_transitions_play_once_not_on_output_or_pause(self):
        sounds = SimpleNamespace(play=Mock(), close=AsyncMock())
        controller = AppController(sounds=sounds)
        for state in ("starting", "starting", "running", "running", "paused", "running", "stopping", "stopped", "stopped"):
            controller.runner.state = state
            controller.runner._changed()
        self.assertEqual(sounds.play.call_args_list, [call("start"), call("stop")])

    async def test_startup_failure_is_silent_and_natural_completion_plays_end(self):
        sounds = SimpleNamespace(play=Mock(), close=AsyncMock())
        controller = AppController(sounds=sounds)
        for state in ("starting", "failed"):
            controller.runner.state = state
            controller.runner._changed()
        sounds.play.assert_not_called()
        for state in ("starting", "running", "completed"):
            controller.runner.state = state
            controller.runner._changed()
        self.assertEqual(sounds.play.call_args_list, [call("start"), call("stop")])

    async def test_closing_stops_audio_after_runner_cleanup_and_does_not_play_end(self):
        events = []
        sounds = SimpleNamespace(play=Mock(), close=AsyncMock(side_effect=lambda: events.append("sounds")))
        controller = AppController(sounds=sounds)

        async def close_runner():
            controller.runner.state = "stopped"
            controller.runner._changed()
            events.append("runner")

        controller.runner.state = "running"
        controller.runner._changed()
        controller.runner.close = AsyncMock(side_effect=close_runner)
        await controller.close()
        self.assertEqual(events, ["runner", "sounds"])
        sounds.play.assert_called_once_with("start")


class SoundQueueTests(unittest.IsolatedAsyncioTestCase):
    async def test_cues_are_serialized_off_the_event_loop(self):
        sounds = ActionSounds()
        offload = AsyncMock()
        with patch("rabbit_app.sounds.sys.platform", "darwin"), patch("rabbit_app.sounds.asyncio.to_thread", offload):
            sounds.play("start")
            sounds.play("stop")
            await sounds._task
        self.assertEqual(offload.await_args_list, [call(sounds._play, (400, 700)), call(sounds._play, (700, 400))])
        await sounds.close()

    async def test_close_drops_queued_cues_but_awaits_active_playback(self):
        sounds = ActionSounds()
        started = asyncio.Event()
        done = asyncio.get_running_loop().create_future()

        async def play(*args):
            started.set()
            await done

        with patch("rabbit_app.sounds.sys.platform", "win32"), patch("rabbit_app.sounds.asyncio.to_thread", side_effect=play) as offload:
            sounds.play("start")
            sounds.play("stop")
            await started.wait()
            closing = asyncio.create_task(sounds.close())
            await asyncio.sleep(0)
            self.assertFalse(closing.done())
            sounds.play("start")
            done.set_result(None)
            await closing
            offload.assert_awaited_once()
        self.assertEqual(len(sounds._queue), 0)

    async def test_sound_failure_warns_once_and_never_breaks_controls(self):
        sounds = ActionSounds()
        with (
            patch("rabbit_app.sounds.sys.platform", "darwin"),
            patch("rabbit_app.sounds.asyncio.to_thread", new_callable=AsyncMock, side_effect=RuntimeError("No audio device")),
            self.assertLogs("rabbit_app.sounds", level="WARNING") as logged,
        ):
            sounds.play("start")
            sounds.play("stop")
            await sounds._task
            await sounds.close()
        self.assertEqual(len(logged.records), 1)

    async def test_unsupported_platform_does_not_schedule_playback(self):
        sounds = ActionSounds()
        with patch("rabbit_app.sounds.sys.platform", "linux"):
            sounds.play("start")
        self.assertIsNone(sounds._task)
        await sounds.close()


class NativeSoundTests(unittest.TestCase):
    def test_windows_uses_legacy_frequencies_and_durations_without_real_audio(self):
        winsound = SimpleNamespace(Beep=Mock())
        with patch("rabbit_app.sounds.sys.platform", "win32"), patch.dict("sys.modules", winsound=winsound):
            player = ActionSounds()
            player._play(TONES["start"])
            player._play(TONES["stop"])
        self.assertEqual(winsound.Beep.call_args_list, [call(400, 125), call(700, 125), call(700, 125), call(400, 125)])

    def test_macos_player_is_lazy_and_reused(self):
        native = Mock()
        with patch("rabbit_app.sounds.sys.platform", "darwin"), patch("rabbit_app.sounds.MacSoundPlayer", return_value=native) as create:
            sounds = ActionSounds()
            create.assert_not_called()
            sounds._play(TONES["start"])
            sounds._play(TONES["stop"])
        create.assert_called_once_with()
        self.assertEqual(native.play.call_args_list, [call((400, 700)), call((700, 400))])

    def test_tone_data_is_short_faded_pcm_wav_with_distinct_cues(self):
        start, stop = tone_wave(TONES["start"]), tone_wave(TONES["stop"])
        self.assertNotEqual(start, stop)
        with wave.open(io.BytesIO(start), "rb") as sound:
            self.assertEqual((sound.getnchannels(), sound.getsampwidth(), sound.getframerate()), (1, 2, 24000))
            self.assertEqual(sound.getnframes(), 6000)
            frames = sound.readframes(6000)
        samples = struct.unpack("<6000h", frames)
        self.assertEqual((samples[0], samples[2999], samples[3000], samples[-1]), (0, 0, 0, 0))
        self.assertLessEqual(max(abs(value) for value in samples), 6000)

    def mac_player(self):
        player = MacSoundPlayer.__new__(MacSoundPlayer)
        player.pool_push = Mock(return_value=100)
        player.pool_pop = Mock()
        player.get_class = lambda name: {b"NSData": 101, b"NSSound": 102}[name]
        player.selector = lambda name: name
        player.data = Mock(return_value=103)
        player.message = Mock(return_value=104)
        player.init_sound = Mock(return_value=105)
        player.boolean = Mock(side_effect=lambda sound, selector: selector != b"isPlaying")
        player.release = Mock()
        return player

    def test_macos_uses_owned_nssound_and_releases_it_with_its_pool(self):
        player = self.mac_player()

        def copy_data(data_class, selector, buffer, length):
            self.assertEqual((data_class, selector), (101, b"dataWithBytes:length:"))
            self.assertEqual(ctypes.string_at(buffer, length), tone_wave(TONES["start"]))
            return 103

        player.data.side_effect = copy_data
        player.play(TONES["start"])
        player.init_sound.assert_called_once_with(104, b"initWithData:", 103)
        self.assertEqual(player.boolean.call_args_list, [call(105, b"play"), call(105, b"isPlaying"), call(105, b"stop")])
        player.release.assert_called_once_with(105, b"release")
        player.pool_pop.assert_called_once_with(100)

    def test_macos_play_failure_still_releases_owned_audio(self):
        player = self.mac_player()
        player.boolean.side_effect = None
        player.boolean.return_value = False
        with self.assertRaisesRegex(RuntimeError, "could not play"):
            player.play(TONES["stop"])
        player.release.assert_called_once_with(105, b"release")
        player.pool_pop.assert_called_once_with(100)

    def test_macos_init_failure_only_releases_the_autorelease_pool(self):
        player = self.mac_player()
        player.init_sound.return_value = None
        with self.assertRaisesRegex(RuntimeError, "could not play"):
            player.play(TONES["start"])
        player.release.assert_not_called()
        player.pool_pop.assert_called_once_with(100)

    def test_macos_playback_timeout_stops_and_releases_audio(self):
        player = self.mac_player()
        player.boolean.side_effect = None
        player.boolean.return_value = True
        with patch("rabbit_app.sounds.time.monotonic", side_effect=[0, 3]):
            with self.assertRaisesRegex(RuntimeError, "did not finish"):
                player.play(TONES["start"])
        player.release.assert_called_once_with(105, b"release")
        player.pool_pop.assert_called_once_with(100)


if __name__ == "__main__":
    unittest.main()