"""Live Windows microphone audio capture and 16kHz mono PCM resampling."""

from __future__ import annotations

import asyncio
from typing import Any

import numpy as np
import sounddevice as sd

TARGET_SAMPLE_RATE = 16000


def list_input_devices() -> dict[str, Any]:
    """List active Windows audio input devices (excluding dormant WDM-KS pins)."""
    devices: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    try:
        all_devs = sd.query_devices()
        hostapis = sd.query_hostapis()
        default_in = int(sd.default.device[0]) if sd.default.device and sd.default.device[0] is not None else -1
    except Exception:
        return {"devices": [], "default_index": None}

    # Prefer active MME / DirectSound / WASAPI devices; WDM-KS exposes unplugged jacks with 0 callbacks
    for idx, dev in enumerate(all_devs):
        if int(dev.get("max_input_channels", 0)) <= 0:
            continue
        host_idx = int(dev.get("hostapi", 0))
        host_name = str(hostapis[host_idx].get("name", "")) if host_idx < len(hostapis) else ""
        if "wdm-ks" in host_name.lower():
            continue
        name = str(dev.get("name", f"Giriş {idx}")).strip()
        if "microsoft sound mapper" in name.lower() or "birincil ses" in name.lower() or "ses eşleştiricisi" in name.lower():
            continue
        key = name.lower()
        if key in seen_names and idx != default_in:
            continue
        seen_names.add(key)
        devices.append(
            {
                "index": idx,
                "name": name,
                "channels": int(dev["max_input_channels"]),
                "default_samplerate": int(dev.get("default_samplerate") or 44100),
                "is_default": idx == default_in,
            }
        )

    if default_in < 0 or not any(d["index"] == default_in for d in devices):
        default_in = devices[0]["index"] if devices else -1

    return {"devices": devices, "default_index": default_in if default_in >= 0 else None}


def resolve_input_device(device_index: int | None) -> int:
    """Resolve a valid input device index or raise RuntimeError if none available."""
    if device_index is not None and device_index >= 0:
        return int(device_index)
    info = list_input_devices()
    if info["default_index"] is not None:
        return int(info["default_index"])
    if info["devices"]:
        return int(info["devices"][0]["index"])
    raise RuntimeError("Bilgisayarda kullanılabilir mikrofon girişi bulunamadı.")


def negotiate_input_format(device_index: int) -> tuple[int, int]:
    """Find a supported (samplerate, channels) pair for the given input device."""
    dev = sd.query_devices(device_index)
    default_sr = int(dev.get("default_samplerate") or 44100)
    max_ch = max(1, int(dev.get("max_input_channels", 1)))

    rate_candidates = []
    for r in (TARGET_SAMPLE_RATE, default_sr, 44100, 48000):
        if r not in rate_candidates:
            rate_candidates.append(r)

    channel_candidates = [1] if max_ch == 1 else [1, 2]
    for sr in rate_candidates:
        for ch in channel_candidates:
            try:
                sd.check_input_settings(device=device_index, samplerate=sr, channels=ch, dtype="int16")
                return sr, ch
            except Exception:
                continue

    raise RuntimeError("Seçilen mikrofon aygıtı ses yakalamayı desteklemiyor.")


def resample_to_target_pcm16(data: np.ndarray, src_rate: int, channels: int) -> bytes:
    """Convert raw int16 audio array to 16kHz mono int16 PCM bytes."""
    if channels > 1:
        mono = data.reshape(-1, channels).astype(np.float32).mean(axis=1)
    else:
        mono = data.reshape(-1).astype(np.float32)

    if src_rate != TARGET_SAMPLE_RATE and len(mono) > 1:
        out_len = max(1, int(round(len(mono) * TARGET_SAMPLE_RATE / src_rate)))
        x_old = np.linspace(0.0, 1.0, len(mono), endpoint=False)
        x_new = np.linspace(0.0, 1.0, out_len, endpoint=False)
        mono = np.interp(x_new, x_old, mono)

    pcm16 = np.clip(np.round(mono), -32768, 32767).astype(np.int16)
    return pcm16.tobytes()


async def stream_microphone_pcm(device_index: int | None, queue: asyncio.Queue[bytes], stop_event: asyncio.Event) -> None:
    """Capture live microphone audio and enqueue 16kHz mono int16 PCM frames."""
    dev_idx = resolve_input_device(device_index)
    src_rate, channels = negotiate_input_format(dev_idx)
    loop = asyncio.get_running_loop()
    blocksize = max(256, int(src_rate * 0.1))  # ~100ms chunks
    got_audio = False

    def _callback(indata: np.ndarray, _frames: int, _time_info: Any, _status: Any) -> None:
        nonlocal got_audio
        if stop_event.is_set():
            return
        got_audio = True
        pcm_bytes = resample_to_target_pcm16(indata, src_rate, channels)
        if pcm_bytes:
            def _put() -> None:
                if queue.qsize() > 15:
                    try:
                        queue.get_nowait()
                    except asyncio.QueueEmpty:
                        pass
                queue.put_nowait(pcm_bytes)

            loop.call_soon_threadsafe(_put)

    with sd.InputStream(
        device=dev_idx,
        samplerate=src_rate,
        channels=channels,
        dtype="int16",
        blocksize=blocksize,
        callback=_callback,
    ):
        elapsed = 0.0
        while not stop_event.is_set():
            await asyncio.sleep(0.1)
            elapsed += 0.1
            if not got_audio and elapsed >= 1.5:
                raise RuntimeError("Mikrofondan ses verisi gelmiyor (mikrofon takılı değil veya kapalı olabilir).")
