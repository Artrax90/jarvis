import hashlib
import json
import os
import shutil
import time
from pathlib import Path
import numpy as np
import soundfile as sf
import torch
import torchaudio

def soundfile_load(filepath, *args, **kwargs):
    data, sr = sf.read(str(filepath), dtype="float32")
    tensor = torch.from_numpy(data)
    if tensor.ndim == 1:
        tensor = tensor.unsqueeze(0)
    elif tensor.ndim == 2:
        tensor = tensor.t()
    return tensor, sr

torchaudio.load = soundfile_load

from huggingface_hub import hf_hub_download
from f5_tts.api import F5TTS

PACK_DIR = Path("/app/voicepack")
REF_AUDIO = "/app/baranov_jarvis_reference.wav"
REF_TEXT = "Я перезагрузился, сэр. Мы подключены и готовы. Начинаю автоматическую сборку. Приблизительное время завершения пять часов."

torch.set_num_threads(4)

ckpt_file = hf_hub_download(repo_id="Misha24-10/F5-TTS_RUSSIAN", filename="model_240000_inference.safetensors", subfolder="F5TTS_v1_Base")
vocab_file = hf_hub_download(repo_id="Misha24-10/F5-TTS_RUSSIAN", filename="vocab.txt", subfolder="F5TTS_v1_Base")
tts = F5TTS(model="F5TTS_v1_Base", ckpt_file=ckpt_file, vocab_file=vocab_file, ode_method="euler", device="cpu")
print("F5-TTS ready on CPU!")

items = [
    ("01_Слушаюсь_Сэр..wav", "Слушаюсь, сэр."),
    ("02_Будет_исполнено_Сэр.wav", "Будет исполнено, сэр."),
    ("03_Все_системы_функцион.wav", "Все системы функционируют в штатном режиме, сэр."),
    ("04_Доброе_утро_Сэр..wav", "Доброе утро, сэр."),
    ("05_Добрый_день_Сэр..wav", "Добрый день, сэр."),
    ("06_Добрый_вечер_Сэр..wav", "Добрый вечер, сэр."),
    ("07_Всегда_к_вашим_услуг.wav", "Всегда к вашим услугам, сэр."),
    ("08_Готово_Сэр..wav", "Готово, сэр."),
    ("09_Принято_Сэр..wav", "Принято, сэр."),
    ("10_Включено_Сэр..wav", "Включено, сэр."),
    ("11_Выключено_Сэр..wav", "Выключено, сэр."),
    ("12_Свет_включен_Сэр..wav", "Свет включён, сэр."),
    ("13_Свет_выключен_Сэр..wav", "Свет выключен, сэр."),
    ("14_Свет_в_зале_включен.wav", "Свет в зале включён, сэр."),
    ("15_Свет_в_зале_выключен.wav", "Свет в зале выключен, сэр."),
    ("16_Свет_в_туалете_включ.wav", "Свет в туалете включён, сэр."),
    ("17_Свет_в_туалете_выклю.wav", "Свет в туалете выключен, сэр."),
    ("18_Свет_на_кухне_включе.wav", "Свет на кухне включён, сэр."),
    ("19_Свет_на_кухне_выключ.wav", "Свет на кухне выключен, сэр."),
    ("20_Минуту_Сэр_уточняю_информацию.wav", "Минуту, сэр, уточняю информацию."),
    ("21_Свет_во_всех_комнатах_включен.wav", "Свет во всех комнатах включён, сэр."),
    ("22_Свет_во_всех_комнатах_выключен.wav", "Свет во всех комнатах выключен, сэр."),
    ("23_Свет_в_гостиной_включен.wav", "Свет в гостиной включён, сэр."),
    ("24_Свет_в_гостиной_выключен.wav", "Свет в гостиной выключен, сэр."),
    ("25_vyklyuchil.wav", "Хорошо, выключил."),
    ("26_ostanovil_muzyku.wav", "Остановил музыку."),
    ("27_vklyuchayu_dozhd.wav", "Включаю шум дождя."),
    ("28_vklyuchayu_okean.wav", "Включаю шум океана."),
    ("29_postavil_na_pauzu.wav", "Поставил на паузу."),
    ("30_prodolzhaem.wav", "Продолжаем."),
    ("31_pereklyuchil_dalshe.wav", "Переключил дальше."),
    ("32_zasek_1_min.wav", "Засёк одну минуту."),
    ("33_postavil_5_min.wav", "Поставил на пять минут."),
    ("34_postavil_10_min.wav", "Поставил на десять минут."),
    ("35_snyal_taymer.wav", "Таймер снят."),
    ("36_uvlazhnitel_on.wav", "Увлажнитель включён."),
    ("37_uvlazhnitel_off.wav", "Увлажнитель выключен."),
    ("38_televizor_on.wav", "Телевизор включён."),
    ("39_televizor_off.wav", "Телевизор выключен."),
    ("40_spokoynoy_nochi.wav", "Спокойной ночи. Дома всё выключено и закрыто."),
    ("41_seychas_shum_dozhdya.wav", "Сейчас играет шум дождя."),
    ("42_nochnoy_on.wav", "Включил ночной режим."),
    ("43_nochnoy_off.wav", "Ночной режим выключил, вернул обычный звук."),
    ("44_kino_on.wav", "Включаю режим кино. Приглушаю свет и не буду отвлекать уведомлениями."),
    ("45_kino_off.wav", "Режим кино отключил. Если что, я на связи."),
]

total = len(items)
t_all = time.time()
for idx, (fname, text) in enumerate(items, 1):
    t0 = time.time()
    wav, sr, _ = tts.infer(
        ref_file=REF_AUDIO,
        ref_text=REF_TEXT,
        gen_text=text,
        nfe_step=24,
        cfg_strength=2.0,
        speed=1.06,
        remove_silence=False,
    )
    pcm16 = (np.clip(wav, -1.0, 1.0) * 32767).astype(np.int16)
    sf.write(str(PACK_DIR / fname), pcm16, sr, subtype="PCM_16")
    print(f"[{idx}/{total}] {fname} ({time.time()-t0:.1f}s) -> {text}", flush=True)

print(f"DONE ALL {total} PHRASES IN {time.time()-t_all:.1f}s", flush=True)
