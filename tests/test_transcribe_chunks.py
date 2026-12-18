"""Bounded PCM and recovery checks; fake inference does not measure ASR accuracy."""
import json
from pathlib import Path
import struct
import sys
import tempfile
from types import SimpleNamespace
import wave
from unittest.mock import patch

import pytest

pytest.importorskip('numpy')  # Import before patch.dict restores sys.modules.

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from screen_guide import inference
from screen_guide.lesson_cache import MaterialCache


@pytest.fixture
def audio_case():
    temporary_root = ROOT / '.runtime/cache/tmp'
    temporary_root.mkdir(parents=True, exist_ok=True)
    temporary = tempfile.TemporaryDirectory(prefix='chunk-asr-', dir=temporary_root)
    tmp_path = Path(temporary.name)
    model = tmp_path / 'model'
    model.mkdir()
    (model / 'openvino_encoder_model.xml').write_text('fixture')
    audio = tmp_path / 'audio.wav'
    with wave.open(str(audio), 'wb') as stream:
        stream.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
        for sample, seconds in [(1000, 2), (2000, 2), (3000, 1)]:
            stream.writeframes(struct.pack('<h', sample) * (seconds * 16000))
    output = tmp_path / 'out'
    (output / 'analysis').mkdir(parents=True)
    yield audio, model, output
    temporary.cleanup()


def fake_engine(calls, loads, fail_on=None):
    class Pipeline:
        def __init__(self, *_):
            loads.append(True)

        def generate(self, samples, **kwargs):
            number = round(float(samples[0]) * 32768)
            calls.append((number, len(samples)))
            if fail_on == number:
                raise RuntimeError('interrupted window')
            return SimpleNamespace(chunks=[SimpleNamespace(start_ts=0, end_ts=len(samples) / 16000,
                                                           text=f'sample-{number}')])
    return SimpleNamespace(WhisperPipeline=Pipeline)


def test_tail_offsets_and_model_loaded_once(audio_case):
    audio, model, _ = audio_case
    calls, loads = [], []
    with patch.dict(sys.modules, {'openvino_genai': fake_engine(calls, loads)}):
        result = inference.transcribe(audio, model, 'CPU', lambda _: None, chunk_seconds=2)
    assert [(s['start_seconds'], s['end_seconds']) for s in result] == [(0, 2), (2, 4), (4, 5)]
    assert calls == [(1000, 32000), (2000, 32000), (3000, 16000)]
    assert len(loads) == 1


def test_resume_reuses_finished_window_and_retains_original_time(audio_case):
    audio, model, output = audio_case
    cache = MaterialCache(output, {'source': 'same-source', 'model_revision': 'fixed'})
    calls, loads = [], []
    with patch.dict(sys.modules, {'openvino_genai': fake_engine(calls, loads, fail_on=2000)}):
        with pytest.raises(RuntimeError, match='interrupted'):
            inference.transcribe(audio, model, 'CPU', lambda _: None, cache=cache, chunk_seconds=2)
    saved = json.loads((output / 'analysis/material-cache.json').read_text(encoding='utf-8'))
    assert set(saved['stages']) == {'asr_chunk_0001'}
    resumed = MaterialCache(output, cache.identity, resume=True)
    calls.clear()
    with patch.dict(sys.modules, {'openvino_genai': fake_engine(calls, loads)}):
        result = inference.transcribe(audio, model, 'CPU', lambda _: None, cache=resumed, chunk_seconds=2)
    assert [number for number, _ in calls] == [2000, 3000]
    assert [s['text'] for s in result] == ['sample-1000', 'sample-2000', 'sample-3000']
    assert result[-1]['end_seconds'] == 5


def test_changed_pcm_does_not_reuse_stale_chunk(audio_case):
    audio, model, output = audio_case
    cache = MaterialCache(output, {'source': 'same-source'})
    calls, loads = [], []
    with patch.dict(sys.modules, {'openvino_genai': fake_engine(calls, loads)}):
        inference.transcribe(audio, model, 'CPU', lambda _: None, cache=cache, chunk_seconds=2)
        with wave.open(str(audio), 'wb') as stream:
            stream.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
            stream.writeframes(struct.pack('<h', 9000) * 32000)
        calls.clear()
        result = inference.transcribe(audio, model, 'CPU', lambda _: None, cache=cache, chunk_seconds=2)
    assert calls == [(9000, 32000)]
    assert result[0]['text'] == 'sample-9000'


def test_two_hour_pcm_is_read_in_24_bounded_windows(audio_case):
    audio, model, _ = audio_case
    reads, calls, loads = [], [], []

    class VirtualWave:
        def __enter__(self):
            return self
        def __exit__(self, *_):
            pass
        def getnchannels(self):
            return 1
        def getframerate(self):
            return 16000
        def getsampwidth(self):
            return 2
        def getnframes(self):
            return 7200 * 16000
        def readframes(self, count):
            reads.append(count)
            assert count <= 300 * 16000
            return b'\0\0' * count

    with patch.object(inference.wave, 'open', return_value=VirtualWave()), \
         patch.dict(sys.modules, {'openvino_genai': fake_engine(calls, loads)}):
        result = inference.transcribe(audio, model, 'CPU', lambda _: None)
    assert len(reads) == len(result) == 24
    assert sum(reads) == 7200 * 16000
    assert result[-1]['start_seconds'] == 6900
    assert result[-1]['end_seconds'] == 7200
    assert len(loads) == 1


def test_tiny_tail_is_rebalanced_without_missing_or_repeating_samples():
    windows = inference.audio_windows(602 * 16000, 16000, 300)
    assert windows == [(0, 300 * 16000), (300 * 16000, 451 * 16000),
                       (451 * 16000, 602 * 16000)]
    assert all(0 < end - start <= 300 * 16000 for start, end in windows)
    assert all(a[1] == b[0] for a, b in zip(windows, windows[1:]))


def test_invalid_model_timestamps_do_not_mark_chunk_complete(audio_case):
    audio, model, output = audio_case
    cache = MaterialCache(output, {'source': 'same-source'})
    class InvalidPipeline:
        def __init__(self, *_):
            pass
        def generate(self, *_args, **_kwargs):
            return SimpleNamespace(chunks=[SimpleNamespace(start_ts=0, end_ts=-2, text='invalid')])
    with patch.dict(sys.modules, {'openvino_genai': SimpleNamespace(WhisperPipeline=InvalidPipeline)}):
        with pytest.raises(ValueError, match='无效时间戳'):
            inference.transcribe(audio, model, 'CPU', lambda _: None, cache=cache)
    assert cache.data['stages'] == {}


def test_open_ended_whisper_segment_retains_text_and_marks_bound(audio_case):
    audio, model, _ = audio_case
    class OpenEndedPipeline:
        def __init__(self, *_):
            pass
        def generate(self, *_args, **_kwargs):
            return SimpleNamespace(chunks=[SimpleNamespace(start_ts=0, end_ts=-1, text='first'),
                                           SimpleNamespace(start_ts=3, end_ts=-1, text='tail')])
    with patch.dict(sys.modules, {'openvino_genai': SimpleNamespace(WhisperPipeline=OpenEndedPipeline)}):
        result = inference.transcribe(audio, model, 'CPU', lambda _: None)
    assert [s['text'] for s in result] == ['first', 'tail']
    assert [s['end_seconds'] for s in result] == [3, 5]
    assert all(s['end_timestamp_inferred'] is True for s in result)
    assert [s['end_timestamp_basis'] for s in result] == ['next_segment_start', 'audio_window_end']


def test_overshooting_end_is_clipped_but_padding_segments_are_excluded(audio_case):
    audio, model, output = audio_case
    cache = MaterialCache(output, {'source': 'same-source'})
    class PaddedPipeline:
        def __init__(self, *_):
            pass
        def generate(self, *_args, **_kwargs):
            return SimpleNamespace(chunks=[SimpleNamespace(start_ts=3, end_ts=7, text='real tail'),
                                           SimpleNamespace(start_ts=5, end_ts=6, text='padding'),
                                           SimpleNamespace(start_ts=7, end_ts=-1, text='open padding')])
    with patch.dict(sys.modules, {'openvino_genai': SimpleNamespace(WhisperPipeline=PaddedPipeline)}):
        result = inference.transcribe(audio, model, 'CPU', lambda _: None, cache=cache)
    assert len(result) == 1
    assert result[0]['end_seconds'] == 5
    assert result[0]['original_end_timestamp'] == 7
    assert result[0]['end_timestamp_clipped'] is True
    excluded = cache.get('asr_chunk_0001')['excluded_segments']
    assert [s['text'] for s in excluded] == ['padding', 'open padding']
    import prepare_lesson
    assert prepare_lesson.validate_transcript(result, 5) == result
