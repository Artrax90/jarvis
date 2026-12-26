"""On-demand background F5-TTS worker for pre-rendering scheduled Jarvis phrases locally."""

import contextlib
import json
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
import torchaudio


def _soundfile_load(filepath, *args, **kwargs):
    data, sr = sf.read(str(filepath), dtype="float32")
    tensor = torch.from_numpy(data)
    if tensor.ndim == 1:
        tensor = tensor.unsqueeze(0)
    elif tensor.ndim == 2:
        tensor = tensor.t()
    return tensor, sr


torchaudio.load = _soundfile_load

from huggingface_hub import hf_hub_download  # noqa: E402
from f5_tts.api import F5TTS  # noqa: E402

V2_CKPT_PATH = "/root/.cache/huggingface/f5_v2_model_last_inference.safetensors"


def _load_ruaccent():
    try:
        from ruaccent import RUAccent

        acc = RUAccent()
        acc.load(omograph_model_size="turbo3.1", use_dictionary=True, tiny_mode=False)
        return acc
    except Exception as e:
        print(f"RUAccent unavailable in worker: {e}", file=sys.stderr, flush=True)
        return None


def _apply_f5_stress(acc, text: str) -> str:
    if acc is None or not text:
        return text
    try:
        return acc.process_all(text)
    except Exception as e:
        print(f"RUAccent process_all failed: {e}", file=sys.stderr, flush=True)
        return text


REF_AUDIO = "/app/baranov_jarvis_reference.wav"
REF_TEXT = (
    "Добро пожаловать домой, сэр. Все системы работают в штатном режиме, "
    "температура в гостиной двадцать два градуса."
)


def main() -> int:
    import os

    torch.set_num_threads(4)
    if os.path.exists(V2_CKPT_PATH):
        ckpt_file = V2_CKPT_PATH
    else:
        ckpt_file = hf_hub_download(
            repo_id="Misha24-10/F5-TTS_RUSSIAN",
            filename="model_240000_inference.safetensors",
            subfolder="F5TTS_v1_Base",
            local_files_only=True,
        )
    vocab_file = hf_hub_download(
        repo_id="Misha24-10/F5-TTS_RUSSIAN",
        filename="vocab.txt",
        subfolder="F5TTS_v1_Base",
        local_files_only=True,
    )
    acc = _load_ruaccent()
    ref_text_stressed = _apply_f5_stress(acc, REF_TEXT)
    with contextlib.redirect_stdout(sys.stderr):
        tts = F5TTS(
            model="F5TTS_v1_Base",
            ckpt_file=ckpt_file,
            vocab_file=vocab_file,
            ode_method="euler",
            device="cpu",
        )
    print(json.dumps({"ready": True}), flush=True)

    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        if raw == "__EXIT__":
            break
        try:
            job = json.loads(raw)
            text = str(job.get("text") or "").strip()
            out_wav = Path(str(job.get("out_wav") or ""))
            speed = float(job.get("speed") or 1.05)
            nfe_step = int(job.get("nfe_step") or 10)
            if not text or not str(out_wav):
                print(json.dumps({"ok": False, "error": "bad_job"}), flush=True)
                continue
            t0 = time.time()
            with contextlib.redirect_stdout(sys.stderr):
                gen_text = _apply_f5_stress(acc, text)
                wav, sr, _ = tts.infer(
                    ref_file=REF_AUDIO,
                    ref_text=ref_text_stressed,
                    gen_text=gen_text,
                    nfe_step=nfe_step,
                    cfg_strength=2.0,
                    speed=speed,
                    remove_silence=False,
                )
            pcm16 = (np.clip(wav, -1.0, 1.0) * 32767.0).astype(np.int16)
            out_wav.parent.mkdir(parents=True, exist_ok=True)
            sf.write(str(out_wav), pcm16, sr, subtype="PCM_16")
            print(
                json.dumps(
                    {"ok": True, "out_wav": str(out_wav), "sr": int(sr), "sec": round(time.time() - t0, 2)},
                    ensure_ascii=False,
                ),
                flush=True,
            )
        except Exception as exc:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
