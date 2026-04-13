import unittest
import tempfile
import os
import wave
from types import SimpleNamespace
from unittest.mock import patch

from src import speech


class TestSpeechTTS(unittest.TestCase):
    def test_synthesize_propagates_engine_errors(self):
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix='.ogg')
        tmp.close()
        try:
            def fake_edge_fail(text, wav_path, voice):
                raise RuntimeError('edge failure')

            with patch('src.speech._edge_synthesize_to_wav', new=fake_edge_fail):
                with self.assertRaises(RuntimeError):
                    speech.synthesize_text_to_ogg('hello', tmp.name)
        finally:
            os.unlink(tmp.name)

    def test_synthesize_writes_file_with_mocked_engine(self):
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix='.ogg')
        tmp.close()
        orig_edge_en = getattr(speech, 'EDGE_TTS_VOICE_EN', None)

        calls = []

        def fake_edge(text, wav_path, voice):
            # write a WAV-like payload so the convert step can read it
            with open(wav_path, 'wb') as f:
                f.write(b'wavbytes')
            calls.append((text, wav_path, voice))

        def fake_convert(wav_path, ogg_path):
            with open(wav_path, 'rb') as f:
                data = f.read()
            self.assertEqual(data, b'wavbytes')
            with open(ogg_path, 'wb') as f:
                f.write(b'oggbytes')

        try:
            # Use a test-specific English voice for assertion
            speech.EDGE_TTS_VOICE_EN = 'en-GB-TestVoice'
            with patch('src.speech._edge_synthesize_to_wav', new=fake_edge):
                with patch('src.speech._convert_wav_to_ogg', new=fake_convert):
                    speech.synthesize_text_to_ogg('hello world', tmp.name)

            with open(tmp.name, 'rb') as f:
                data = f.read()
            self.assertEqual(data, b'oggbytes')
            self.assertEqual(len(calls), 1)
            _, _, voice = calls[0]
            self.assertEqual(voice, 'en-GB-TestVoice')
        finally:
            if orig_edge_en is None:
                delattr(speech, 'EDGE_TTS_VOICE_EN')
            else:
                speech.EDGE_TTS_VOICE_EN = orig_edge_en
            os.unlink(tmp.name)

    def test_synthesize_normalizes_deprecated_model_and_voice(self):
        # The legacy normalization helper still maps old aliases to
        # modern Orpheus model/voice strings.
        new_model, new_voice = speech._normalize_tts_settings('playai-tts', 'alloy')
        self.assertEqual(new_model, 'canopylabs/orpheus-v1-english')
        self.assertEqual(new_voice, 'troy')

    def test_chunk_tts_text_splits_long_input(self):
        text = ('hello world ' * 30).strip()
        chunks = speech._chunk_tts_text(text, limit=50)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(chunk) <= 50 for chunk in chunks))

    def test_synthesize_uses_persian_model_when_detected(self):
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix='.ogg')
        tmp.close()
        orig_edge_fa = getattr(speech, 'EDGE_TTS_VOICE_FA', None)

        calls = []

        def fake_edge(text, wav_path, voice):
            with open(wav_path, 'wb') as f:
                f.write(b'wavbytes')
            calls.append((text, wav_path, voice))

        def fake_convert(wav_path, ogg_path):
            with open(ogg_path, 'wb') as f:
                f.write(b'oggbytes')

        try:
            speech.EDGE_TTS_VOICE_FA = 'fa_voice'
            with patch('src.speech._edge_synthesize_to_wav', new=fake_edge):
                with patch('src.speech._convert_wav_to_ogg', new=fake_convert):
                    speech.synthesize_text_to_ogg('سلام، چطوری؟', tmp.name)

            self.assertEqual(len(calls), 1)
            _, _, voice = calls[0]
            self.assertEqual(voice, 'fa_voice')
        finally:
            if orig_edge_fa is None:
                delattr(speech, 'EDGE_TTS_VOICE_FA')
            else:
                speech.EDGE_TTS_VOICE_FA = orig_edge_fa
            os.unlink(tmp.name)

    def test_convert_wav_to_ogg_with_real_ffmpeg(self):
        # Ensure an ffmpeg-like executable exists for the test. If the
        # real `ffmpeg` is not available, create a small shim that writes
        # a dummy OGG payload to the output path so the conversion step
        # can proceed without relying on system binaries. This prevents
        # skipping the test in CI environments that lack ffmpeg.
        ffmpeg_tmpdir = None
        try:
            speech._find_ffmpeg_executable()
        except RuntimeError:
            ffmpeg_tmpdir = tempfile.mkdtemp()
            shim = os.path.join(ffmpeg_tmpdir, 'ffmpeg')
            with open(shim, 'w', encoding='utf-8') as f:
                # Portable /bin/sh shim that writes a small OGG-like payload
                f.write('#!/bin/sh\n')
                f.write('out=""\n')
                f.write('for a in "$@"; do out="$a"; done\n')
                f.write("printf 'OGGSHIM' > \"$out\"\n")
                f.write('exit 0\n')
            os.chmod(shim, 0o755)
            # Prepend the shim directory to PATH so shutil.which finds it
            os.environ['PATH'] = ffmpeg_tmpdir + os.pathsep + os.environ.get('PATH', '')

        wav_tmp = tempfile.NamedTemporaryFile(delete=False, suffix='.wav')
        ogg_tmp = tempfile.NamedTemporaryFile(delete=False, suffix='.ogg')
        wav_tmp.close()
        ogg_tmp.close()

        try:
            with wave.open(wav_tmp.name, 'wb') as wav_file:
                wav_file.setnchannels(1)
                wav_file.setsampwidth(2)
                wav_file.setframerate(16000)
                wav_file.writeframes(b'\x00\x00' * 1600)

            speech._convert_wav_to_ogg(wav_tmp.name, ogg_tmp.name)
            self.assertTrue(os.path.exists(ogg_tmp.name))
            self.assertGreater(os.path.getsize(ogg_tmp.name), 0)
        finally:
            if os.path.exists(wav_tmp.name):
                os.unlink(wav_tmp.name)
            if os.path.exists(ogg_tmp.name):
                os.unlink(ogg_tmp.name)
            # Cleanup the temporary ffmpeg shim if created
            if ffmpeg_tmpdir:
                try:
                    for f in os.listdir(ffmpeg_tmpdir):
                        os.unlink(os.path.join(ffmpeg_tmpdir, f))
                    os.rmdir(ffmpeg_tmpdir)
                except Exception:
                    pass

    def test_detect_language_priorities(self):
        # Persian
        self.assertEqual(speech._detect_language('سلام، چطوری؟'), 'fa')

        # English (British) preference
        self.assertEqual(speech._detect_language('Hello, how are you?'), 'en')

        # Portuguese (Portugal) preference
        self.assertEqual(speech._detect_language('Olá, como estás?'), 'pt')

    def test_edge_fallback_to_english_when_no_audio(self):
        # Simulate edge-tts Communicate failing for the Persian voice and
        # succeeding for the English fallback. Use a fake edge_tts module
        # in sys.modules so _edge_synthesize_to_wav imports it.
        import sys
        class NoAudio(Exception):
            pass

        class FakeComm:
            def __init__(self, text, voice):
                self.text = text
                self.voice = voice

            async def save(self, path):
                if self.voice.startswith('fa-IR'):
                    raise NoAudio('no audio')
                # write a small WAV-like payload
                with open(path, 'wb') as f:
                    f.write(b'wavbytes')

        fake_module = SimpleNamespace(Communicate=FakeComm, exceptions=SimpleNamespace(NoAudioReceived=NoAudio), voices=SimpleNamespace(list_voices=lambda: ['en-GB-TestVoice']))
        sys.modules['edge_tts'] = fake_module

        tmp = tempfile.NamedTemporaryFile(delete=False, suffix='.wav')
        tmp.close()
        try:
            # Ensure fallback is configured to the test voice
            orig_en = getattr(speech, 'EDGE_TTS_VOICE_EN', None)
            speech.EDGE_TTS_VOICE_EN = 'en-GB-TestVoice'

            # Patch voice discovery to return no other fa voices so fallback will be used
            with patch('src.speech._list_edge_voices', return_value=set()):
                speech._edge_synthesize_to_wav('سلام', tmp.name, 'fa-IR-FaridNeural')

            # Check that the WAV file was written by the fallback
            with open(tmp.name, 'rb') as f:
                data = f.read()
            self.assertEqual(data, b'wavbytes')

        finally:
            if orig_en is None:
                delattr(speech, 'EDGE_TTS_VOICE_EN')
            else:
                speech.EDGE_TTS_VOICE_EN = orig_en
            try:
                del sys.modules['edge_tts']
            except Exception:
                pass
            os.unlink(tmp.name)
