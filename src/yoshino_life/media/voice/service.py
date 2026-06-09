from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
import threading
import uuid
import subprocess
import time
from pathlib import Path

from src.yoshino_life.config import (
    PROJECT_ROOT,
    SCRIPTS_DIR,
    VOICE_ASR_PROVIDER,
    VOICE_CACHE_DIR,
    VOICE_ENABLED,
    VOICE_MAX_UPLOAD_BYTES,
    VOICE_REF_AUDIO_PATH,
    VOICE_REF_DIR,
    VOICE_REF_LANG,
    VOICE_REF_TEXT,
    VOICE_SETTINGS_FILE,
    VOICE_TEXT_LANG,
    VOICE_TTS_AUTO_START,
    VOICE_TTS_CONDA_ENV,
    VOICE_TTS_PYTHON_EXE,
    VOICE_TTS_PROVIDER,
    VOICE_TTS_SERVER_URL,
    VOICE_TTS_WORK_PATH,
    VOICE_VOSK_MODEL_PATH,
    VOICE_PACKAGE_ROOT,
)


VOICE_PACKAGE_ROOT_PATH = Path(VOICE_PACKAGE_ROOT)
if VOICE_PACKAGE_ROOT_PATH.exists() and VOICE_PACKAGE_ROOT_PATH.as_posix() not in sys.path:
    sys.path.insert(0, VOICE_PACKAGE_ROOT_PATH.as_posix())


class WebVoiceService:
    def __init__(self):
        self.cache_dir = Path(VOICE_CACHE_DIR).expanduser().resolve()
        self.max_upload_bytes = int(VOICE_MAX_UPLOAD_BYTES)
        self.settings_path = Path(VOICE_SETTINGS_FILE)
        self.ref_dir = Path(VOICE_REF_DIR)
        self.settings = self._load_settings()
        self._tts = None
        self._tts_lock = threading.Lock()
        self._tts_process = None
        self._tts_stdout = None
        self._tts_stderr = None
        self._tts_watchdog = None
        self._tts_watchdog_stdout = None
        self._tts_watchdog_stderr = None
        self._owns_tts_process = False

    def _default_settings(self) -> dict:
        return {
            "audio_enabled": True,
            "volume": 1.0,
            "ref_audio_path": VOICE_REF_AUDIO_PATH,
            "ref_source_path": "",
            "prompt_text": VOICE_REF_TEXT,
            "prompt_lang": VOICE_REF_LANG,
            "text_lang": VOICE_TEXT_LANG,
        }

    def _load_settings(self) -> dict:
        settings = self._default_settings()
        try:
            if self.settings_path.exists():
                saved = json.loads(self.settings_path.read_text(encoding="utf-8"))
                if isinstance(saved, dict):
                    settings.update({k: v for k, v in saved.items() if v is not None})
        except Exception:
            pass
        return settings

    def _save_settings(self) -> None:
        self.settings_path.parent.mkdir(parents=True, exist_ok=True)
        self.settings_path.write_text(
            json.dumps(self.settings, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def get_settings(self) -> dict:
        self.settings = self._load_settings()
        return dict(self.settings)

    def status(self) -> dict:
        missing = []
        if not VOICE_ENABLED:
            missing.append("VOICE_ENABLED is false")
        settings = self.get_settings()
        ref_audio_path = settings.get("ref_audio_path") or ""
        asr_ready = bool(VOICE_ENABLED and VOICE_VOSK_MODEL_PATH)
        tts_ready = bool(VOICE_ENABLED and VOICE_TTS_SERVER_URL)
        if VOICE_TTS_PROVIDER == "gpt-sovits":
            tts_ready = bool(tts_ready and ref_audio_path)

        if VOICE_ASR_PROVIDER == "vosk" and not VOICE_VOSK_MODEL_PATH:
            missing.append("VOICE_VOSK_MODEL_PATH")
        if VOICE_TTS_PROVIDER == "gpt-sovits" and not VOICE_TTS_SERVER_URL:
            missing.append("VOICE_TTS_SERVER_URL")
        if VOICE_TTS_PROVIDER == "gpt-sovits" and not ref_audio_path:
            missing.append("VOICE_REF_AUDIO_PATH")
        return {
            "enabled": bool(VOICE_ENABLED),
            "asr_provider": VOICE_ASR_PROVIDER,
            "tts_provider": VOICE_TTS_PROVIDER,
            "asr_ready": asr_ready,
            "tts_ready": tts_ready,
            "tts_server_alive": self._is_tts_server_alive(),
            "settings": settings,
            "missing": missing,
        }

    def update_settings(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise ValueError("Settings payload must be an object.")
        settings = self.get_settings()
        source_path = (payload.get("ref_source_path") or payload.get("ref_audio_path") or "").strip()
        should_convert = bool(payload.get("convert_reference"))
        if source_path and should_convert:
            settings["ref_audio_path"] = self.prepare_reference_audio(source_path)
            settings["ref_source_path"] = source_path
        elif source_path:
            settings["ref_audio_path"] = source_path
            settings["ref_source_path"] = payload.get("ref_source_path", settings.get("ref_source_path", ""))

        if "prompt_text" in payload:
            settings["prompt_text"] = str(payload.get("prompt_text") or "")
        if "prompt_lang" in payload:
            settings["prompt_lang"] = (str(payload.get("prompt_lang") or "ja").strip() or "ja")
        if "text_lang" in payload:
            settings["text_lang"] = (str(payload.get("text_lang") or "zh").strip() or "zh")
        if "audio_enabled" in payload:
            settings["audio_enabled"] = bool(payload.get("audio_enabled"))
        if "volume" in payload:
            try:
                settings["volume"] = max(0.0, min(1.0, float(payload.get("volume"))))
            except (TypeError, ValueError):
                raise ValueError("Volume must be a number from 0 to 1.")

        self.settings = settings
        self._save_settings()
        return dict(settings)

    def prepare_reference_audio(self, source_path: str) -> str:
        src = Path(source_path).expanduser().resolve()
        if not src.exists():
            raise FileNotFoundError(src)
        safe_stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", src.stem).strip("._") or "reference"
        self.ref_dir.mkdir(parents=True, exist_ok=True)
        dst = (self.ref_dir / f"{safe_stem}.wav").resolve()
        if src == dst and src.suffix.lower() == ".wav":
            return dst.as_posix()
        command = [
            "conda",
            "run",
            "-n",
            VOICE_TTS_CONDA_ENV,
            "ffmpeg",
            "-y",
            "-i",
            src.as_posix(),
            "-ac",
            "1",
            "-ar",
            "32000",
            dst.as_posix(),
        ]
        result = subprocess.run(command, cwd=Path.cwd().as_posix(), capture_output=True, text=True)
        if result.returncode != 0:
            raise RuntimeError((result.stderr or result.stdout or "ffmpeg failed").strip())
        return dst.as_posix()

    def transcribe_wav_bytes(self, wav_bytes: bytes) -> str:
        if not VOICE_ENABLED:
            raise RuntimeError("Voice is disabled.")
        if VOICE_ASR_PROVIDER != "vosk":
            raise RuntimeError(f"Unsupported ASR provider: {VOICE_ASR_PROVIDER}")
        if not VOICE_VOSK_MODEL_PATH:
            raise RuntimeError("VOICE_VOSK_MODEL_PATH is not configured.")
        if not wav_bytes:
            raise ValueError("Audio upload is empty.")
        if len(wav_bytes) > self.max_upload_bytes:
            raise ValueError("Audio upload is too large.")
        if wav_bytes[:4] != b"RIFF" or wav_bytes[8:12] != b"WAVE":
            raise ValueError("Audio upload must be a wav file.")

        from yuyin import transcribe_wav_file

        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            tmp.write(wav_bytes)
            tmp_path = Path(tmp.name)
        try:
            return transcribe_wav_file(
                tmp_path,
                model_path=VOICE_VOSK_MODEL_PATH,
                language=VOICE_TEXT_LANG,
                sample_rate=16000,
            )
        finally:
            try:
                tmp_path.unlink()
            except OSError:
                pass

    def _get_tts(self):
        if self._tts is not None:
            return self._tts
        from yuyin import create_tts_adapter

        kwargs = {}
        if VOICE_TTS_PROVIDER == "gpt-sovits":
            self._start_gpt_sovits_if_needed()
            kwargs = {
                "server_url": VOICE_TTS_SERVER_URL,
                "work_path": VOICE_TTS_WORK_PATH or None,
                "auto_start": False,
            }
        self._tts = create_tts_adapter(VOICE_TTS_PROVIDER, **kwargs)
        return self._tts

    def start_tts_server(self) -> bool:
        if not VOICE_ENABLED or VOICE_TTS_PROVIDER != "gpt-sovits":
            return False
        with self._tts_lock:
            self._start_gpt_sovits_if_needed()
        return self._is_tts_server_alive()

    def shutdown(self) -> None:
        with self._tts_lock:
            if self._tts is not None and hasattr(self._tts, "shutdown"):
                try:
                    self._tts.shutdown()
                except Exception:
                    pass
            self._tts = None
            self._stop_gpt_sovits_if_owned()

    def _start_tts_watchdog(self, work_path: Path) -> None:
        root_dir = Path(PROJECT_ROOT)
        if sys.platform.startswith("win"):
            watchdog_script = Path(SCRIPTS_DIR) / "voice_watchdog.ps1"
            command = [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                watchdog_script.as_posix(),
                "-ParentPid",
                str(os.getpid()),
                "-ServerUrl",
                VOICE_TTS_SERVER_URL,
            ]
        else:
            watchdog_script = Path(SCRIPTS_DIR) / "voice_watchdog.py"
            command = [
                sys.executable,
                watchdog_script.as_posix(),
                "--parent-pid",
                str(os.getpid()),
                "--server-url",
                VOICE_TTS_SERVER_URL,
            ]
        if not watchdog_script.exists():
            return
        stdout = (work_path / "life-voice-watchdog.log").open("ab")
        stderr = (work_path / "life-voice-watchdog.err.log").open("ab")
        kwargs = {
            "cwd": root_dir.as_posix(),
            "stdout": stdout,
            "stderr": stderr,
        }
        if sys.platform.startswith("win"):
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        self._tts_watchdog_stdout = stdout
        self._tts_watchdog_stderr = stderr
        self._tts_watchdog = subprocess.Popen(command, **kwargs)

    def _stop_tts_watchdog(self) -> None:
        watchdog = self._tts_watchdog
        self._tts_watchdog = None
        if watchdog and watchdog.poll() is None:
            watchdog.terminate()
            try:
                watchdog.wait(timeout=5)
            except subprocess.TimeoutExpired:
                watchdog.kill()
                watchdog.wait(timeout=5)
        for handle_name in ("_tts_watchdog_stdout", "_tts_watchdog_stderr"):
            handle = getattr(self, handle_name, None)
            if handle is None:
                continue
            try:
                handle.close()
            except Exception:
                pass
            setattr(self, handle_name, None)

    def _close_tts_logs(self) -> None:
        for handle_name in ("_tts_stdout", "_tts_stderr"):
            handle = getattr(self, handle_name, None)
            if handle is None:
                continue
            try:
                handle.close()
            except Exception:
                pass
            setattr(self, handle_name, None)

    def _stop_gpt_sovits_if_owned(self) -> None:
        process = self._tts_process
        owns_process = self._owns_tts_process
        self._tts_process = None
        self._owns_tts_process = False
        if not process or not owns_process:
            self._stop_tts_watchdog()
            self._close_tts_logs()
            return

        if process.poll() is None:
            try:
                import requests

                requests.get(
                    VOICE_TTS_SERVER_URL.rstrip("/") + "/control",
                    params={"command": "exit"},
                    timeout=3,
                )
            except Exception:
                pass
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
        self._stop_tts_watchdog()
        self._close_tts_logs()

    def _is_tts_server_alive(self) -> bool:
        if VOICE_TTS_PROVIDER != "gpt-sovits":
            return False
        try:
            import requests

            response = requests.get(VOICE_TTS_SERVER_URL.rstrip("/") + "/", timeout=1.5)
            return response.status_code < 500
        except Exception:
            return False

    def _resolve_tts_python_executable(self) -> Path:
        configured = (VOICE_TTS_PYTHON_EXE or "").strip()
        candidates = []
        if configured:
            candidates.append(Path(configured).expanduser())

        current_python = Path(sys.executable).resolve()
        candidates.extend(
            [
                current_python.parent / "envs" / VOICE_TTS_CONDA_ENV / "python.exe",
                current_python.parent.parent / "envs" / VOICE_TTS_CONDA_ENV / "python.exe",
            ]
        )

        for candidate in candidates:
            candidate = candidate.resolve()
            if candidate.exists():
                if not sys.platform.startswith("win"):
                    return candidate
                runtime_exe = candidate.with_name("gpt_sovits_runtime.exe")
                if not runtime_exe.exists() or candidate.stat().st_mtime > runtime_exe.stat().st_mtime:
                    shutil.copy2(candidate, runtime_exe)
                return runtime_exe
        raise RuntimeError(
            "GPT-SoVITS Python runtime not found. Set VOICE_TTS_PYTHON_EXE in config.py."
        )

    def _tts_subprocess_env(self, python_exe: Path) -> dict:
        env = os.environ.copy()
        if sys.platform.startswith("win"):
            env_prefix = python_exe.parent
            path_parts = [
                env_prefix,
                env_prefix / "Scripts",
                env_prefix / "Library" / "bin",
                env_prefix / "Library" / "usr" / "bin",
                env_prefix / "Library" / "mingw-w64" / "bin",
            ]
            env["PATH"] = os.pathsep.join([p.as_posix() for p in path_parts] + [env.get("PATH", "")])
            env["CONDA_PREFIX"] = env_prefix.as_posix()
            env["CONDA_DEFAULT_ENV"] = VOICE_TTS_CONDA_ENV
        return env

    def _start_gpt_sovits_if_needed(self) -> None:
        if not VOICE_TTS_AUTO_START or self._is_tts_server_alive():
            return
        work_path = Path(VOICE_TTS_WORK_PATH).expanduser().resolve()
        api_script = work_path / "api_v2.py"
        config_path = work_path / "GPT_SoVITS" / "configs" / "tts_infer.yaml"
        if not api_script.exists():
            raise RuntimeError(f"GPT-SoVITS api_v2.py not found: {api_script}")

        python_exe = self._resolve_tts_python_executable()
        command = [
            python_exe.as_posix(),
            "api_v2.py",
            "-a",
            "127.0.0.1",
            "-p",
            "9880",
        ]
        if config_path.exists():
            command.extend(["-c", config_path.as_posix()])

        stdout = (work_path / "life-api-v2.log").open("ab")
        stderr = (work_path / "life-api-v2.err.log").open("ab")
        kwargs = {
            "cwd": work_path.as_posix(),
            "env": self._tts_subprocess_env(python_exe),
            "stdout": stdout,
            "stderr": stderr,
        }
        if sys.platform.startswith("win"):
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        self._tts_stdout = stdout
        self._tts_stderr = stderr
        self._tts_process = subprocess.Popen(command, **kwargs)
        self._owns_tts_process = True
        self._start_tts_watchdog(work_path)

        for _ in range(60):
            if self._is_tts_server_alive():
                return
            if self._tts_process.poll() is not None:
                self._stop_tts_watchdog()
                self._close_tts_logs()
                raise RuntimeError("GPT-SoVITS API exited during startup.")
            time.sleep(1)
        self._stop_gpt_sovits_if_owned()
        raise RuntimeError("GPT-SoVITS API did not become ready within 60 seconds.")

    def synthesize_reply(self, text: str, *, force: bool = False) -> str:
        if not VOICE_ENABLED:
            raise RuntimeError("Voice is disabled.")
        settings = self.get_settings()
        if not force and not settings.get("audio_enabled", True):
            raise RuntimeError("Voice playback is disabled.")
        clean_text = (text or "").strip()
        if not clean_text:
            raise ValueError("Text is empty.")

        self.cache_dir.mkdir(parents=True, exist_ok=True)
        out_path = self.cache_dir / f"voice_{uuid.uuid4().hex}.wav"
        with self._tts_lock:
            tts = self._get_tts()
            result = tts.generate_speech(
                clean_text,
                file_path=out_path.as_posix(),
                ref_audio_path=settings.get("ref_audio_path") or VOICE_REF_AUDIO_PATH,
                prompt_text=settings.get("prompt_text") or "",
                prompt_lang=settings.get("prompt_lang") or VOICE_REF_LANG,
                text_lang=settings.get("text_lang") or VOICE_TEXT_LANG,
            )
        if not result:
            raise RuntimeError("TTS did not return audio.")
        return Path(result).resolve().as_posix()


voice_service = WebVoiceService()
