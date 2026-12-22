"""
Local Whisper Speech Engine & RAM-Only Transcription Session Manager for Satz Browser.

Hard Invariants:
- Audio bytes live ONLY in volatile RAM buffers (`bytearray` / `numpy.ndarray`) during
  chunked transcription and are wiped immediately on stop/cancel/lock. Zero `.wav` or
  `.mp3` files are ever written to disk.
- Default transcription runs 100% locally via `faster-whisper` (CTranslate2 `int8`/GPU)
  or `transformers` Whisper with `local_files_only=True`.
- Cloud STT (`cloud:<provider>:<model>`) runs ONLY when explicitly selected by the user
  in `role_whisper`, sending in-memory WAV bytes over HTTPS without touching disk.
- Untrusted webpage/email text or LLM tool calls may NEVER start a recording session;
  sessions start solely from explicit user interaction (`POST /audio/session/start`).
"""

from __future__ import annotations

import base64
from collections import deque
from difflib import SequenceMatcher
import io
import json
import os
from pathlib import Path
import queue
import re
import struct
import threading
import time
from typing import Any, Callable
import urllib.error
import urllib.request
import uuid

import numpy as np

from satz_notes import VALID_NOTE_MODES, format_ts_label

TARGET_SAMPLE_RATE = 16000
_MIN_FLUSH_SECS = 3.0
_MAX_FLUSH_SECS = 7.5
_OVERLAP_SECS = 0.75
_PAUSE_FLUSH_SECS = 0.55
_MIN_TAIL_SPEECH_SECS = 0.22
_VAD_MIN_RMS = 0.008
_SYSTEM_ACTIVE_RMS = 0.015

_ACTION_SENTENCE_RE = re.compile(
    r"\b(?:need to|needs to|will|should|must|going to|let['’]s|lets|remember to|"
    r"follow up|action item|todo|to-do|send|share|review|check|update|schedule|"
    r"prepare|confirm|ask|fix|ship|finalize|deadline|by (?:monday|tuesday|wednesday|"
    r"thursday|friday|saturday|sunday|tomorrow|eod|eow|next week))\b",
    re.IGNORECASE,
)


def decode_pcm_i16_bytes(pcm_bytes: bytes) -> np.ndarray:
    """Converts little-endian int16 mono PCM bytes to float32 in [-1.0, 1.0]."""
    if not pcm_bytes:
        return np.zeros((0,), dtype=np.float32)
    usable_len = len(pcm_bytes) - (len(pcm_bytes) % 2)
    if usable_len <= 0:
        return np.zeros((0,), dtype=np.float32)
    samples = np.frombuffer(pcm_bytes[:usable_len], dtype="<i2").astype(np.float32)
    return samples / 32768.0


def resample_to_16k(samples: np.ndarray, src_rate: int) -> np.ndarray:
    """Zero-dependency linear resampler normalizing arbitrary rates cleanly to 16 kHz."""
    if samples.size == 0 or src_rate == TARGET_SAMPLE_RATE or src_rate <= 0:
        return samples.astype(np.float32, copy=False)
    ratio = float(TARGET_SAMPLE_RATE) / float(src_rate)
    out_len = max(1, int(round(samples.size * ratio)))
    src_idx = np.linspace(0.0, float(samples.size - 1), num=out_len, dtype=np.float64)
    idx_base = np.arange(samples.size, dtype=np.float64)
    return np.interp(src_idx, idx_base, samples).astype(np.float32)


def _compute_rms(samples: np.ndarray) -> float:
    if samples.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(samples, dtype=np.float32))))


def _encode_wav_bytes_in_memory(samples: np.ndarray, sample_rate: int = TARGET_SAMPLE_RATE) -> bytes:
    """Encodes float32 mono PCM strictly inside an in-memory io.BytesIO WAV container."""
    clipped = np.clip(samples, -1.0, 1.0)
    pcm16 = (clipped * 32767.0).astype("<i2").tobytes()
    buf = io.BytesIO()
    num_channels = 1
    bits_per_sample = 16
    byte_rate = sample_rate * num_channels * bits_per_sample // 8
    block_align = num_channels * bits_per_sample // 8
    data_size = len(pcm16)
    buf.write(b"RIFF")
    buf.write(struct.pack("<I", 36 + data_size))
    buf.write(b"WAVE")
    buf.write(b"fmt ")
    buf.write(struct.pack("<IHHIIHH", 16, 1, num_channels, sample_rate, byte_rate, block_align, bits_per_sample))
    buf.write(b"data")
    buf.write(struct.pack("<I", data_size))
    buf.write(pcm16)
    return buf.getvalue()


def _dedupe_overlap_text(prev_text: str, next_text: str) -> str:
    """Removes duplicated overlapping words across chunk boundaries."""
    prev_words = [w for w in str(prev_text or "").strip().split() if w]
    next_words = [w for w in str(next_text or "").strip().split() if w]
    if not prev_words or not next_words:
        return " ".join(next_words)
    max_k = min(10, len(prev_words), len(next_words))
    for k in range(max_k, 0, -1):
        p_tail = [re.sub(r"[^\w]+", "", w.lower()) for w in prev_words[-k:]]
        n_head = [re.sub(r"[^\w]+", "", w.lower()) for w in next_words[:k]]
        if p_tail and p_tail == n_head:
            return " ".join(next_words[k:]).strip()
    return " ".join(next_words).strip()


def _text_similarity(a: str, b: str) -> float:
    na = re.sub(r"\s+", " ", re.sub(r"[^\w\s]", "", str(a or "").lower())).strip()
    nb = re.sub(r"\s+", " ", re.sub(r"[^\w\s]", "", str(b or "").lower())).strip()
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    return SequenceMatcher(None, na, nb).ratio()


def _extractive_summarize_and_actions(
    *,
    title: str,
    transcript: list[dict[str, Any]],
    notes_body: str,
    brain_names: list[str] | None = None,
) -> dict[str, Any]:
    """Deterministic zero-LLM fallback summarizer and action-item extractor."""
    lines: list[str] = []
    for seg in transcript:
        txt = str(seg.get("text") or "").strip()
        if txt:
            lines.append(txt)
    if notes_body.strip():
        for ln in notes_body.splitlines():
            clean = ln.strip().lstrip("-* ").strip()
            if clean:
                lines.append(clean)

    all_text = " ".join(lines).strip()
    sentences = [
        s.strip()
        for s in re.split(r"(?<=[.!?])\s+|\n+", all_text)
        if len(s.strip()) >= 12
    ]

    summary_sents: list[str] = []
    seen_s: set[str] = set()
    for sent in sentences:
        low = sent.lower()
        if low in seen_s:
            continue
        seen_s.add(low)
        summary_sents.append(sent)
        if len(summary_sents) >= 3:
            break
    summary = " ".join(summary_sents).strip()
    if not summary and all_text:
        summary = all_text[:280].strip()

    actions: list[dict[str, Any]] = []
    seen_act: set[str] = set()
    for sent in sentences:
        if _ACTION_SENTENCE_RE.search(sent):
            clean_act = re.sub(r"^[-*\[\]xX\s]+", "", sent).strip().rstrip(".")
            key = clean_act.lower()
            if clean_act and key not in seen_act:
                seen_act.add(key)
                actions.append({"text": clean_act[:180], "done": False})
                if len(actions) >= 8:
                    break

    suggested_title = ""
    if re.match(r"^(?:Meeting|Voice Note|Note)\s+\d{4}-\d{2}-\d{2}$", str(title or "").strip()):
        for sent in sentences:
            words = [w for w in re.sub(r"[^\w\s-]", "", sent).split() if w]
            if len(words) >= 3:
                suggested_title = " ".join(words[:7]).strip().title()
                break

    linked_entities: list[str] = []
    if brain_names and all_text:
        low_blob = all_text.lower()
        for name in brain_names:
            nm = str(name or "").strip()
            if len(nm) >= 3 and re.search(rf"(?<!\w){re.escape(nm.lower())}(?!\w)", low_blob):
                if nm not in linked_entities:
                    linked_entities.append(nm)
                    if len(linked_entities) >= 8:
                        break

    return {
        "summary": summary,
        "action_items": actions,
        "suggested_title": suggested_title,
        "linked_entities": linked_entities,
        "engine": "extractive",
    }


def _extract_json_block(text: str) -> dict[str, Any] | None:
    raw = str(text or "").strip()
    if not raw:
        return None
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, re.DOTALL | re.IGNORECASE)
    if fenced:
        raw = fenced.group(1)
    else:
        brace = re.search(r"\{.*\}", raw, re.DOTALL)
        if brace:
            raw = brace.group(0)
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


class WhisperRuntime:
    """
    Manages Whisper model lifecycle, RAM-only dual-channel TranscriptionSessions,
    cross-channel echo suppression, live Markdown flushing, and post-recording summarization.
    """

    def __init__(self, runtime: Any) -> None:
        self.runtime = runtime
        self._model_lock = threading.RLock()
        self._session_lock = threading.RLock()
        self._loaded_model_id: str = ""
        self._loaded_backend: str = ""
        self._loaded_model_obj: Any = None
        self._custom_transcribe_fn: Callable[[np.ndarray, str], str] | None = None
        self._active_session: TranscriptionSession | None = None
        self._last_completed_session: dict[str, Any] | None = None
        self._closed: bool = False

    def set_custom_transcribe_fn(self, fn: Callable[[np.ndarray, str], str] | None) -> None:
        """Test hook allowing deterministic in-process PCM transcription without heavyweight weights."""
        with self._model_lock:
            self._custom_transcribe_fn = fn

    def unload_model(self) -> None:
        with self._model_lock:
            self._loaded_model_obj = None
            self._loaded_model_id = ""
            self._loaded_backend = ""

    def _active_whisper_role_setting(self) -> str:
        try:
            if hasattr(self.runtime, "store") and self.runtime.store is not None:
                with self.runtime.store_lock:
                    row = self.runtime.store.db.execute(
                        "SELECT value FROM satz_meta WHERE key = 'model_role_whisper'"
                    ).fetchone()
                    if row and row["value"]:
                        return str(row["value"]).strip()
        except Exception:
            pass
        return "whisper:Systran/faster-whisper-small"

    def _detect_device_and_compute(self) -> tuple[str, str]:
        try:
            import torch

            if torch.cuda.is_available():
                return "cuda", "int8_float16"
        except Exception:
            pass
        return "cpu", "int8"

    def _ensure_local_model_loaded(self) -> tuple[str, str, Any]:
        with self._model_lock:
            if self._custom_transcribe_fn is not None:
                return "custom-hook", "custom", self._custom_transcribe_fn

            role_id = self._active_whisper_role_setting()
            if role_id in ("whisper:none", "none", "disabled", "off"):
                raise RuntimeError("Whisper speech recognition is disabled in Settings -> Models.")

            if role_id.startswith("cloud:"):
                return role_id, "cloud", role_id

            lm = getattr(self.runtime, "local_models", None)
            if lm is None:
                raise RuntimeError("LocalModelManager is unavailable.")
            eff_id, model_dir = lm.resolve_whisper_model(role_id)
            if model_dir is None or not model_dir.exists():
                raise RuntimeError(
                    "Whisper model is not downloaded yet. Download Whisper Small (~485 MB) in Settings -> Models or via the mic prompt."
                )

            if self._loaded_model_obj is not None and self._loaded_model_id == eff_id:
                return self._loaded_model_id, self._loaded_backend, self._loaded_model_obj

            # 1. Primary local engine: CTranslate2 faster-whisper
            if (model_dir / "model.bin").is_file():
                try:
                    from faster_whisper import WhisperModel
                except ImportError as exc:
                    raise RuntimeError(
                        "The 'faster-whisper' runtime package is required to execute CTranslate2 Whisper weights. Install faster-whisper>=1.1.0."
                    ) from exc

                device, compute_type = self._detect_device_and_compute()
                cpu_threads = max(2, min(8, (os.cpu_count() or 4) // 2))
                try:
                    model = WhisperModel(
                        str(model_dir),
                        device=device,
                        compute_type=compute_type,
                        cpu_threads=cpu_threads,
                        local_files_only=True,
                    )
                except Exception:
                    model = WhisperModel(
                        str(model_dir),
                        device="cpu",
                        compute_type="int8",
                        cpu_threads=cpu_threads,
                        local_files_only=True,
                    )
                self._loaded_model_obj = model
                self._loaded_model_id = eff_id
                self._loaded_backend = "faster-whisper"
                return eff_id, "faster-whisper", model

            # 2. Fallback engine: Hugging Face Transformers Whisper (local_files_only=True)
            try:
                import torch
                from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor
            except ImportError as exc:
                raise RuntimeError(
                    "Neither 'faster-whisper' nor 'transformers' Whisper backend could be imported."
                ) from exc

            device = "cuda" if torch.cuda.is_available() else (
                "mps" if hasattr(torch.backends, "mps") and torch.backends.mps.is_available() else "cpu"
            )
            dtype = torch.float16 if device in ("cuda", "mps") else torch.float32
            from satz_local_models import build_safe_from_pretrained_kwargs

            processor = AutoProcessor.from_pretrained(str(model_dir), local_files_only=True, trust_remote_code=False)
            hf_model = AutoModelForSpeechSeq2Seq.from_pretrained(
                str(model_dir),
                **build_safe_from_pretrained_kwargs(
                    model_dir,
                    torch_dtype=dtype,
                    low_cpu_mem_usage=True,
                    local_files_only=True,
                ),
            ).to(device)
            bundle = {"processor": processor, "model": hf_model, "device": device, "dtype": dtype}
            self._loaded_model_obj = bundle
            self._loaded_model_id = eff_id
            self._loaded_backend = "transformers"
            return eff_id, "transformers", bundle

    def _transcribe_cloud_opt_in(self, audio_f32: np.ndarray, cloud_spec: str, language: str | None) -> str:
        """Opt-in cloud audio transcription only when user explicitly selects cloud STT in role_whisper."""
        parsed = self.runtime._parse_cloud_model_id(cloud_spec)
        if not parsed:
            raise RuntimeError(f"Invalid cloud Whisper configuration: {cloud_spec}")
        provider_id, model_name = parsed
        key, _ = self.runtime._resolve_provider_api_key(provider_id)
        if not key:
            raise RuntimeError(f"Missing API key for opt-in cloud STT provider '{provider_id}'.")
        if provider_id != "openai":
            raise RuntimeError(f"Cloud Whisper audio transcription is currently supported on OpenAI (got '{provider_id}').")

        wav_bytes = _encode_wav_bytes_in_memory(audio_f32, TARGET_SAMPLE_RATE)
        boundary = f"----SatzAudio{uuid.uuid4().hex}"
        body = io.BytesIO()
        body.write(f"--{boundary}\r\n".encode("ascii"))
        body.write(b'Content-Disposition: form-data; name="model"\r\n\r\n')
        body.write(f"{model_name}\r\n".encode("utf-8"))
        if language:
            body.write(f"--{boundary}\r\n".encode("ascii"))
            body.write(b'Content-Disposition: form-data; name="language"\r\n\r\n')
            body.write(f"{language}\r\n".encode("utf-8"))
        body.write(f"--{boundary}\r\n".encode("ascii"))
        body.write(b'Content-Disposition: form-data; name="file"; filename="chunk.wav"\r\n')
        body.write(b"Content-Type: audio/wav\r\n\r\n")
        body.write(wav_bytes)
        body.write(f"\r\n--{boundary}--\r\n".encode("ascii"))
        payload_bytes = body.getvalue()

        req = urllib.request.Request(
            "https://api.openai.com/v1/audio/transcriptions",
            data=payload_bytes,
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "User-Agent": "satz-browser/0.6",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30.0) as resp:
            raw = json.loads(resp.read().decode("utf-8", errors="replace"))
        return str(raw.get("text") or "").strip()

    def transcribe_pcm_array(self, audio_f32: np.ndarray, *, channel: str = "mic", language: str | None = None) -> str:
        """Transcribes an in-memory 16kHz float32 waveform strictly in RAM."""
        if audio_f32.size < int(TARGET_SAMPLE_RATE * 0.15):
            return ""
        eff_id, backend, model_obj = self._ensure_local_model_loaded()
        if backend == "custom":
            return str(model_obj(audio_f32, channel) or "").strip()
        if backend == "cloud":
            return self._transcribe_cloud_opt_in(audio_f32, eff_id, language)
        if backend == "faster-whisper":
            lang_arg = language if language else None
            segments, _info = model_obj.transcribe(
                audio_f32,
                beam_size=2,
                language=lang_arg,
                vad_filter=False,
                condition_on_previous_text=True,
                without_timestamps=True,
            )
            return " ".join(str(seg.text or "").strip() for seg in segments if str(seg.text or "").strip()).strip()
        if backend == "transformers":
            import torch

            processor = model_obj["processor"]
            hf_model = model_obj["model"]
            device = model_obj["device"]
            dtype = model_obj["dtype"]
            inputs = processor(audio_f32, sampling_rate=TARGET_SAMPLE_RATE, return_tensors="pt")
            input_features = inputs.input_features.to(device=device, dtype=dtype)
            gen_kwargs: dict[str, Any] = {"max_new_tokens": 160}
            if language:
                gen_kwargs["language"] = language
            with torch.no_grad():
                pred_ids = hf_model.generate(input_features, **gen_kwargs)
            decoded = processor.batch_decode(pred_ids, skip_special_tokens=True)
            return str(decoded[0] or "").strip() if decoded else ""
        return ""

    def summarize_note(self, note_id_or_slug: str, *, force: bool = False) -> dict[str, Any]:
        """Generates structured Summary + Action Items + [[Entity]] wikilinks for a stored note."""
        notes = getattr(self.runtime, "notes", None)
        if notes is None or not notes._is_unlocked():
            raise PermissionError("Profile is locked.")
        detail = notes.get_note_detail(note_id_or_slug)
        if not detail:
            raise KeyError(f"Note not found: {note_id_or_slug}")

        transcript = list(detail.get("transcript") or [])
        notes_body = str(detail.get("notes_body") or "").strip()
        if not transcript and not notes_body:
            return {"ok": True, "note": detail, "engine": "empty"}

        if detail.get("summary") and detail.get("action_items") and not force:
            return {"ok": True, "note": detail, "engine": "cached"}

        brain_names: list[str] = []
        brain = getattr(self.runtime, "brain", None)
        if brain is not None and not getattr(brain, "locked", True):
            try:
                for ent in list(brain.list_entities() or [])[:60]:
                    nm = str(ent.get("name") or "").strip()
                    etype = str(ent.get("entity_type") or ent.get("type") or "").lower()
                    if nm and etype not in ("note", "meeting_note", "story"):
                        brain_names.append(nm)
            except Exception:
                pass

        fallback = _extractive_summarize_and_actions(
            title=str(detail.get("title") or ""),
            transcript=transcript,
            notes_body=notes_body,
            brain_names=brain_names,
        )

        # Attempt LLM summary if a local/cloud generative model is configured
        summary_out = fallback["summary"]
        actions_out = fallback["action_items"]
        new_title = fallback["suggested_title"] or detail["title"]
        engine_used = "extractive"

        try:
            cfg = self.runtime.get_model_management_config()
            role_id = str((cfg.get("roles") or {}).get("effective_chat") or "planck3 (web)")
            if role_id not in ("planck3 (web)", "planck", "hertz", "template", "none"):
                lines = [
                    f"- [{s.get('ts_label', '00:00')} · {s.get('speaker', 'You')}] {s.get('text', '')}"
                    for s in transcript[:180]
                ]
                prompt_blob = "\n".join(lines)[:9000]
                user_notes_sec = f"\nUser manual notes:\n{notes_body[:2000]}" if notes_body else ""
                entities_hint = f"\nKnown personal entities: {', '.join(brain_names[:25])}" if brain_names else ""
                sys_prompt = (
                    "You summarize personal voice notes and meeting transcripts faithfully from provided text only. "
                    "Return strict JSON with keys: title (concise <= 8 words), summary (2-4 crisp sentences), "
                    "action_items (array of strings representing concrete tasks). Do not invent facts."
                )
                usr_prompt = (
                    f"Current title: {detail.get('title')}\n"
                    f"Transcript:\n{prompt_blob}{user_notes_sec}{entities_hint}\n\n"
                    'Respond ONLY with JSON: {"title": "...", "summary": "...", "action_items": ["..."]}'
                )
                ans, used_model, _usage = self.runtime._complete_role_prompt(
                    role="news_analyzer",
                    model_id=role_id,
                    system_prompt=sys_prompt,
                    user_prompt=usr_prompt,
                    max_tokens=450,
                    temperature=0.2,
                )
                parsed = _extract_json_block(ans)
                if parsed:
                    if str(parsed.get("summary") or "").strip():
                        summary_out = str(parsed["summary"]).strip()
                        engine_used = str(used_model or role_id)
                    if isinstance(parsed.get("action_items"), list) and parsed["action_items"]:
                        actions_out = [{"text": str(a).strip(), "done": False} for a in parsed["action_items"] if str(a).strip()][:12]
                    cand_title = str(parsed.get("title") or "").strip()
                    if cand_title and re.match(r"^(?:Meeting|Voice Note|Note)\s+\d{4}-\d{2}-\d{2}$", str(detail.get("title") or "")):
                        new_title = cand_title[:80]
        except Exception:
            pass

        linked = fallback.get("linked_entities") or []
        final_summary = summary_out
        if linked:
            refs = " ".join(f"[[{n}]]" for n in linked[:5] if f"[[{n}]]" not in final_summary)
            if refs:
                final_summary = f"{final_summary}\n\nLinked: {refs}".strip()

        merged_actions = actions_out or detail.get("action_items") or []
        updated_note = notes.update_note(
            detail["note_id"],
            title=new_title,
            summary=final_summary,
            action_items=merged_actions,
            rebuild_index=True,
        )
        return {"ok": True, "note": updated_note, "engine": engine_used, "linked_entities": linked}

    def start_session(
        self,
        *,
        mode: str = "thought",
        title: str = "",
        source_url: str = "",
        source_title: str = "",
        conversation_id: str = "",
        note_id: str = "",
        language: str | None = None,
    ) -> dict[str, Any]:
        norm_mode = str(mode or "thought").strip().lower()
        if norm_mode not in ("meeting", "thought", "voice_prompt", "command_prompt"):
            norm_mode = "thought"

        is_saved_note = norm_mode in ("meeting", "thought")
        notes = getattr(self.runtime, "notes", None)
        if is_saved_note and (notes is None or not notes._is_unlocked()):
            raise PermissionError("Unlock your profile to record meetings or voice notes.")

        # Ensure Whisper backend/model readiness before creating a session (allows custom test hook)
        eff_model_id, backend, _ = self._ensure_local_model_loaded()

        with self._session_lock:
            if self._active_session is not None and self._active_session.is_active():
                raise RuntimeError("A recording session is already active. Stop it before starting a new one.")

            attached_note: dict[str, Any] | None = None
            if is_saved_note and notes is not None:
                if note_id:
                    attached_note = notes.get_note_detail(note_id)
                if attached_note is None:
                    attached_note = notes.create_note(
                        title=title,
                        mode=norm_mode,
                        source_url=source_url,
                        source_title=source_title,
                        conversation_id=conversation_id,
                    )

            sess = TranscriptionSession(
                whisper=self,
                mode=norm_mode,
                model_id=eff_model_id,
                backend=backend,
                note_id=attached_note["note_id"] if attached_note else "",
                note_slug=attached_note["slug"] if attached_note else "",
                language=language,
            )
            self._active_session = sess
            if notes is not None:
                notes._active_recording_meta = sess.status_snapshot()
            sess.start()
            return {"ok": True, "session": sess.status_snapshot(), "note": attached_note}

    def _session_for_id(self, session_id: str = "") -> TranscriptionSession | None:
        with self._session_lock:
            sess = self._active_session
            if sess is None:
                return None
            if session_id and sess.session_id != session_id:
                return None
            return sess

    def push_audio_chunk(
        self,
        *,
        session_id: str = "",
        channel: str = "mic",
        sample_rate: int = TARGET_SAMPLE_RATE,
        pcm_bytes: bytes = b"",
    ) -> dict[str, Any]:
        sess = self._session_for_id(session_id)
        if sess is None:
            raise KeyError("No active recording session matching session_id.")
        return sess.push_pcm_chunk(channel=channel, sample_rate=sample_rate, pcm_bytes=pcm_bytes)

    def pause_session(self, session_id: str = "") -> dict[str, Any]:
        sess = self._session_for_id(session_id)
        if sess is None:
            raise KeyError("No active recording session.")
        sess.pause()
        notes = getattr(self.runtime, "notes", None)
        if notes is not None:
            notes._active_recording_meta = sess.status_snapshot()
        return {"ok": True, "session": sess.status_snapshot()}

    def resume_session(self, session_id: str = "") -> dict[str, Any]:
        sess = self._session_for_id(session_id)
        if sess is None:
            raise KeyError("No active recording session.")
        sess.resume()
        notes = getattr(self.runtime, "notes", None)
        if notes is not None:
            notes._active_recording_meta = sess.status_snapshot()
        return {"ok": True, "session": sess.status_snapshot()}

    def stop_session(self, session_id: str = "", *, summarize: bool = True) -> dict[str, Any]:
        with self._session_lock:
            sess = self._session_for_id(session_id)
            if sess is None:
                raise KeyError("No active recording session.")
        res = sess.stop(summarize=summarize)
        with self._session_lock:
            self._last_completed_session = dict(res.get("session") or {})
            if self._active_session is sess:
                self._active_session = None
        notes = getattr(self.runtime, "notes", None)
        if notes is not None:
            notes._active_recording_meta = None
        return res

    def subscribe_session_events(self, session_id: str = "") -> queue.Queue[dict[str, Any] | None]:
        sess = self._session_for_id(session_id)
        if sess is None:
            q: queue.Queue[dict[str, Any] | None] = queue.Queue()
            if self._last_completed_session and (not session_id or self._last_completed_session.get("session_id") == session_id):
                q.put({"type": "done", "session": self._last_completed_session})
            else:
                q.put({"type": "error", "error": "Recording session not found."})
            q.put(None)
            return q
        return sess.subscribe()

    def get_status(self) -> dict[str, Any]:
        lm = getattr(self.runtime, "local_models", None)
        role_id = self._active_whisper_role_setting()
        eff_id, model_dir = lm.resolve_whisper_model(role_id) if lm is not None else (role_id, None)
        catalog = lm.list_whisper_models() if lm is not None else []
        with self._session_lock:
            active_snap = self._active_session.status_snapshot() if self._active_session else None
        return {
            "ok": True,
            "ram_only_pcm": True,
            "default_local": True,
            "role_whisper": role_id,
            "resolved_model_id": eff_id,
            "model_ready": bool(
                self._custom_transcribe_fn is not None
                or (eff_id.startswith("cloud:"))
                or (model_dir is not None and model_dir.exists())
            ),
            "loaded_model_id": self._loaded_model_id,
            "loaded_backend": self._loaded_backend,
            "active_session": active_snap,
            "whisper_catalog": catalog,
            "privacy_disclosure": (
                "Local Whisper runs speech-to-text completely on this device. "
                "Microphone and system audio stay strictly in RAM during chunked decoding and are discarded when stopped."
            ),
        }

    def close(self) -> None:
        self._closed = True
        with self._session_lock:
            sess = self._active_session
            self._active_session = None
        if sess is not None:
            try:
                sess.stop(summarize=False)
            except Exception:
                sess._wipe_buffers()
        notes = getattr(self.runtime, "notes", None)
        if notes is not None:
            notes._active_recording_meta = None
        self.unload_model()


class TranscriptionSession:
    """
    RAM-only streaming session holding dual-channel audio queues (`mic` / `system`),
    energy VAD, echo bleed suppression, adaptive 3-8s chunking with overlap,
    and crash-safe incremental note persistence.
    """

    def __init__(
        self,
        *,
        whisper: WhisperRuntime,
        mode: str,
        model_id: str,
        backend: str,
        note_id: str = "",
        note_slug: str = "",
        language: str | None = None,
    ) -> None:
        self.whisper = whisper
        self.session_id = f"aud-{uuid.uuid4().hex[:12]}"
        self.mode = mode
        self.model_id = model_id
        self.backend = backend
        self.note_id = note_id
        self.note_slug = note_slug
        self.language = language

        self.started_at = time.time()
        self._paused_total_secs = 0.0
        self._pause_started_at: float | None = None
        self.state = "recording"  # recording | paused | stopping | completed | error
        self.last_error = ""

        self._lock = threading.RLock()
        self._chunk_queue: queue.Queue[tuple[str, np.ndarray] | None] = queue.Queue()
        self._subscribers: list[queue.Queue[dict[str, Any] | None]] = []

        # Volatile RAM-only per-channel audio state (wiped on stop/cancel)
        self._chan_bufs: dict[str, list[np.ndarray]] = {"mic": [], "system": []}
        self._chan_samples: dict[str, int] = {"mic": 0, "system": 0}
        self._chan_silence_secs: dict[str, float] = {"mic": 0.0, "system": 0.0}
        self._chan_has_speech: dict[str, bool] = {"mic": False, "system": False}
        self._chan_start_elapsed: dict[str, float] = {"mic": 0.0, "system": 0.0}
        self._chan_last_text: dict[str, str] = {"mic": "", "system": ""}
        self._system_recent_ring: deque[tuple[float, np.ndarray, float]] = deque(maxlen=8)

        self.mic_rms: float = 0.0
        self.system_rms: float = 0.0
        self.segments: list[dict[str, Any]] = []
        self._worker_thread: threading.Thread | None = None
        self._stopped_ev = threading.Event()

    def is_active(self) -> bool:
        return self.state in ("recording", "paused", "stopping")

    def elapsed_secs(self) -> float:
        end = self._pause_started_at if self._pause_started_at is not None else time.time()
        return max(0.0, round(end - self.started_at - self._paused_total_secs, 2))

    def status_snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "session_id": self.session_id,
                "mode": self.mode,
                "model_id": self.model_id,
                "backend": self.backend,
                "state": self.state,
                "note_id": self.note_id,
                "note_slug": self.note_slug,
                "elapsed_secs": self.elapsed_secs(),
                "mic_rms": round(self.mic_rms, 4),
                "system_rms": round(self.system_rms, 4),
                "segments_count": len(self.segments),
                "last_error": self.last_error,
            }

    def _broadcast(self, ev: dict[str, Any] | None) -> None:
        with self._lock:
            subs = list(self._subscribers)
        for q in subs:
            try:
                q.put_nowait(ev)
            except Exception:
                pass

    def subscribe(self) -> queue.Queue[dict[str, Any] | None]:
        q: queue.Queue[dict[str, Any] | None] = queue.Queue()
        with self._lock:
            self._subscribers.append(q)
            q.put({"type": "state", "session": self.status_snapshot()})
            for seg in self.segments:
                q.put({"type": "segment", "segment": seg, "session_id": self.session_id})
        return q

    def start(self) -> None:
        self._worker_thread = threading.Thread(
            target=self._run_worker,
            daemon=True,
            name=f"satz-whisper-{self.session_id[-6:]}",
        )
        self._worker_thread.start()
        self._broadcast({"type": "state", "session": self.status_snapshot()})

    def pause(self) -> None:
        with self._lock:
            if self.state != "recording":
                return
            self.state = "paused"
            self._pause_started_at = time.time()
        self._broadcast({"type": "state", "session": self.status_snapshot()})

    def resume(self) -> None:
        with self._lock:
            if self.state != "paused":
                return
            if self._pause_started_at is not None:
                self._paused_total_secs += max(0.0, time.time() - self._pause_started_at)
                self._pause_started_at = None
            self.state = "recording"
        self._broadcast({"type": "state", "session": self.status_snapshot()})

    def push_pcm_chunk(self, *, channel: str, sample_rate: int, pcm_bytes: bytes) -> dict[str, Any]:
        ch = "system" if str(channel or "").strip().lower() in ("system", "loopback", "tab") else "mic"
        if self.state != "recording":
            return {"ok": True, "accepted": False, "state": self.state, "elapsed_secs": self.elapsed_secs()}
        f32 = decode_pcm_i16_bytes(pcm_bytes)
        if f32.size == 0:
            return {"ok": True, "accepted": False, "state": self.state, "elapsed_secs": self.elapsed_secs()}
        f32_16k = resample_to_16k(f32, int(sample_rate or TARGET_SAMPLE_RATE))
        rms = _compute_rms(f32_16k)
        if ch == "mic":
            self.mic_rms = rms
        else:
            self.system_rms = rms
        self._chunk_queue.put((ch, f32_16k))
        return {
            "ok": True,
            "accepted": True,
            "channel": ch,
            "rms": round(rms, 4),
            "elapsed_secs": self.elapsed_secs(),
        }

    def _is_mic_echo_bleed(self, mic_chunk: np.ndarray, mic_rms: float) -> bool:
        """
        Cross-channel acoustic echo guard when recording simultaneous Mic + System loopback.
        If system audio was active right before/during this mic chunk and mic energy is
        significantly lower than system bleed OR strongly correlated in waveform envelope,
        drop bleed frames before buffering to Whisper.
        """
        if self.mode != "meeting" or not self._system_recent_ring:
            return False
        now = time.time()
        recent_sys = [(ts, arr, rms) for ts, arr, rms in self._system_recent_ring if now - ts <= 1.2 and rms >= _SYSTEM_ACTIVE_RMS]
        if not recent_sys:
            return False
        max_sys_rms = max(rms for _, _, rms in recent_sys)
        if mic_rms >= max_sys_rms * 0.72:
            # Near-field voice at normal speaking volume exceeds room bleed
            return False
        # Compare zero-mean correlation against the latest equal-length system slice
        sys_cat = np.concatenate([arr for _, arr, _ in recent_sys[-2:]])
        win_len = min(mic_chunk.size, sys_cat.size)
        if win_len < 320:
            return False
        m_seg = mic_chunk[-win_len:] - np.mean(mic_chunk[-win_len:])
        s_seg = sys_cat[-win_len:] - np.mean(sys_cat[-win_len:])
        denom = float(np.linalg.norm(m_seg) * np.linalg.norm(s_seg))
        if denom > 1e-6:
            corr = abs(float(np.dot(m_seg, s_seg)) / denom)
            if corr >= 0.35:
                return True
        return mic_rms < max_sys_rms * 0.25

    def _emit_transcribed_chunk(self, ch: str, audio: np.ndarray, start_elapsed: float, *, keep_overlap: bool) -> None:
        raw_text = self.whisper.transcribe_pcm_array(audio, channel=ch, language=self.language)
        if not raw_text:
            return
        cleaned = _dedupe_overlap_text(self._chan_last_text[ch], raw_text) if keep_overlap else raw_text.strip()
        if not cleaned:
            return

        speaker = "Meeting" if ch == "system" else "You"
        # Suppress duplicate text if Meeting already captured near-identical phrase within +/- 3.5s
        if self.mode == "meeting" and ch == "mic":
            with self._lock:
                for prev in reversed(self.segments[-8:]):
                    if prev.get("speaker") == "Meeting" and abs(float(prev.get("ts_secs") or 0.0) - start_elapsed) <= 3.5:
                        if _text_similarity(str(prev.get("text") or ""), cleaned) >= 0.80:
                            return

        self._chan_last_text[ch] = raw_text
        ts_val = round(max(0.0, float(start_elapsed)), 2)
        seg = {
            "ts_secs": ts_val,
            "ts_label": format_ts_label(ts_val),
            "speaker": speaker,
            "channel": ch,
            "text": cleaned,
        }
        with self._lock:
            self.segments.append(seg)

        self._broadcast({"type": "segment", "segment": seg, "session_id": self.session_id})

        if self.note_id and self.mode in ("meeting", "thought"):
            notes = getattr(self.whisper.runtime, "notes", None)
            if notes is not None and notes._is_unlocked():
                try:
                    notes.append_transcript_segments(
                        self.note_id,
                        [seg],
                        duration_secs=self.elapsed_secs(),
                        rebuild_index=False,
                    )
                except Exception as exc:
                    self.last_error = str(exc)

    def _flush_channel_buffer(self, ch: str, *, keep_overlap: bool) -> None:
        chunks = self._chan_bufs[ch]
        total_samples = self._chan_samples[ch]
        if not chunks or total_samples <= 0:
            self._chan_bufs[ch] = []
            self._chan_samples[ch] = 0
            self._chan_silence_secs[ch] = 0.0
            self._chan_has_speech[ch] = False
            return

        if not self._chan_has_speech[ch] or total_samples < int(TARGET_SAMPLE_RATE * _MIN_TAIL_SPEECH_SECS):
            self._chan_bufs[ch] = []
            self._chan_samples[ch] = 0
            self._chan_silence_secs[ch] = 0.0
            self._chan_has_speech[ch] = False
            return

        audio = np.concatenate(chunks)
        start_ts = self._chan_start_elapsed[ch]
        overlap_samples = int(TARGET_SAMPLE_RATE * _OVERLAP_SECS)
        if keep_overlap and audio.size > overlap_samples:
            tail = audio[-overlap_samples:].copy()
            self._chan_bufs[ch] = [tail]
            self._chan_samples[ch] = tail.size
            self._chan_start_elapsed[ch] = max(0.0, self.elapsed_secs() - _OVERLAP_SECS)
        else:
            self._chan_bufs[ch] = []
            self._chan_samples[ch] = 0
            self._chan_start_elapsed[ch] = self.elapsed_secs()
        self._chan_silence_secs[ch] = 0.0
        self._chan_has_speech[ch] = False

        try:
            self._emit_transcribed_chunk(ch, audio, start_ts, keep_overlap=keep_overlap)
        except Exception as exc:
            self.last_error = str(exc)
            self._broadcast({"type": "error", "error": self.last_error, "session_id": self.session_id})

    def _process_chunk(self, ch: str, f32_16k: np.ndarray) -> None:
        rms = _compute_rms(f32_16k)
        chunk_secs = float(f32_16k.size) / float(TARGET_SAMPLE_RATE)

        if ch == "system":
            self._system_recent_ring.append((time.time(), f32_16k.copy(), rms))
        elif rms >= _VAD_MIN_RMS and self._is_mic_echo_bleed(f32_16k, rms):
            rms = 0.0

        is_speech = rms >= _VAD_MIN_RMS
        if is_speech:
            if not self._chan_bufs[ch]:
                self._chan_start_elapsed[ch] = max(0.0, self.elapsed_secs() - chunk_secs)
            self._chan_has_speech[ch] = True
            self._chan_silence_secs[ch] = 0.0
            self._chan_bufs[ch].append(f32_16k)
            self._chan_samples[ch] += f32_16k.size
        elif self._chan_has_speech[ch]:
            self._chan_silence_secs[ch] += chunk_secs
            self._chan_bufs[ch].append(f32_16k)
            self._chan_samples[ch] += f32_16k.size

        buf_secs = float(self._chan_samples[ch]) / float(TARGET_SAMPLE_RATE)
        if not self._chan_has_speech[ch]:
            return
        min_thresh = 2.0 if self.mode in ("voice_prompt", "command_prompt") else _MIN_FLUSH_SECS
        if buf_secs >= _MAX_FLUSH_SECS:
            self._flush_channel_buffer(ch, keep_overlap=True)
        elif buf_secs >= min_thresh and self._chan_silence_secs[ch] >= _PAUSE_FLUSH_SECS:
            self._flush_channel_buffer(ch, keep_overlap=False)

    def _run_worker(self) -> None:
        try:
            while True:
                item = self._chunk_queue.get()
                if item is None:
                    self._flush_channel_buffer("system", keep_overlap=False)
                    self._flush_channel_buffer("mic", keep_overlap=False)
                    break
                ch, arr = item
                self._process_chunk(ch, arr)
        finally:
            self._wipe_buffers()
            self._stopped_ev.set()

    def _wipe_buffers(self) -> None:
        """Immediately clears volatile PCM arrays from RAM."""
        with self._lock:
            for ch in ("mic", "system"):
                self._chan_bufs[ch].clear()
                self._chan_samples[ch] = 0
                self._chan_has_speech[ch] = False
                self._chan_silence_secs[ch] = 0.0
            self._system_recent_ring.clear()
            self.mic_rms = 0.0
            self.system_rms = 0.0

    def stop(self, *, summarize: bool = True) -> dict[str, Any]:
        with self._lock:
            if self.state == "completed":
                return {
                    "ok": True,
                    "session": self.status_snapshot(),
                    "transcript": list(self.segments),
                    "transcript_text": self._plain_transcript_text(),
                    "note": self._fetch_note_detail(),
                }
            if self._pause_started_at is not None:
                self._paused_total_secs += max(0.0, time.time() - self._pause_started_at)
                self._pause_started_at = None
            self.state = "stopping"

        final_elapsed = self.elapsed_secs()
        self._chunk_queue.put(None)
        if self._worker_thread is not None and self._worker_thread.is_alive():
            self._worker_thread.join(timeout=20.0)
        self._wipe_buffers()

        final_note: dict[str, Any] | None = None
        if self.note_id and self.mode in ("meeting", "thought"):
            notes = getattr(self.whisper.runtime, "notes", None)
            if notes is not None and notes._is_unlocked():
                try:
                    final_note = notes.update_note(self.note_id, duration_secs=final_elapsed, rebuild_index=True)
                    if summarize and (self.segments or (final_note and final_note.get("notes_body"))):
                        sum_res = self.whisper.summarize_note(self.note_id, force=False)
                        if sum_res.get("note"):
                            final_note = sum_res["note"]
                except Exception as exc:
                    self.last_error = str(exc)

        with self._lock:
            self.state = "completed"
            snap = self.status_snapshot()
            snap["elapsed_secs"] = final_elapsed
            segs_out = list(self.segments)
            transcript_text = self._plain_transcript_text()

        done_payload = {
            "ok": True,
            "session": snap,
            "transcript": segs_out,
            "transcript_text": transcript_text,
            "note": final_note,
        }
        self._broadcast({"type": "done", **done_payload})
        self._broadcast(None)
        return done_payload

    def _plain_transcript_text(self) -> str:
        return " ".join(str(s.get("text") or "").strip() for s in self.segments if str(s.get("text") or "").strip()).strip()

    def _fetch_note_detail(self) -> dict[str, Any] | None:
        if not self.note_id:
            return None
        notes = getattr(self.whisper.runtime, "notes", None)
        if notes is None or not notes._is_unlocked():
            return None
        return notes.get_note_detail(self.note_id)
