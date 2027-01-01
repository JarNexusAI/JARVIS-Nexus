"""Пошаговая проверка. Каждая строка пишется сразу: видно, где зависло."""
from . import assistant_name as identity
import platform, time, traceback, wave
from pathlib import Path
from .paths import data_path
from .voice import RESOURCE_VOICE
import numpy as np
import sounddevice as sd

def run(ear, device, mic, load_error, show):
    folder = Path.home() / "Downloads"
    folder.mkdir(exist_ok=True)
    report = folder / "jarvis_diagnostika.txt"
    report.write_text("", "utf-8-sig")
    def log(*parts):
        with report.open("a", encoding="utf-8") as f:
            f.write(" ".join(map(str, parts)) + "\n")

    def recognize(title, audio):
        for name, func in (("быстрая", ear.quick), ("основная", lambda a: ear.text(a, identity.current.display))):
            log(title, name, "модель: начало")
            start = time.time()
            try:
                log(title, name, "услышала:", repr(func(audio)), f"за {time.time() - start:.1f} с")
            except Exception:
                log(traceback.format_exc())

    log(platform.platform(), platform.python_version(), "микрофон:", mic)
    try:
        if ear is None:
            log("Модели НЕ загружены:", load_error)
        else:
            show("Диагностика 1/3: проверяю модели...")
            sample = RESOURCE_VOICE / "start.wav"
            if sample.is_file():
                with wave.open(str(sample)) as w:
                    rate = w.getframerate()
                    a = np.frombuffer(w.readframes(w.getnframes()), np.int16) / 32768
                a = np.interp(np.arange(0, len(a), rate / 16000), np.arange(len(a)), a)
                recognize("Готовый файл,", a.astype(np.float32))
            else:
                log("Контрольный WAV start.wav не приложен; пропускаю проверку на готовом файле.")
        show(f"Диагностика 2/3: скажите «{identity.current.display}, открой ютуб»!")
        time.sleep(1)
        rec = sd.rec(16000 * 5, samplerate=16000, channels=1, dtype="float32", device=device)
        sd.wait()
        rec = rec[:, 0]
        peak = float(np.abs(rec).max())
        log("Запись с микрофона: пик", round(peak, 4), "средняя", round(float(np.abs(rec).mean()), 5))
        if ear is not None:
            show("Диагностика 3/3: распознаю вашу запись...")
            recognize("Ваш голос,", (rec * min(60, 0.6 / (peak + 1e-9))).astype(np.float32))
    except Exception:
        log(traceback.format_exc())
    log_file = data_path("jarvis.log")
    if log_file.exists():
        log("--- jarvis.log ---\n" + log_file.read_text("utf-8", "replace")[-4000:])
    show("Готово: отправьте файл jarvis_diagnostika.txt из «Загрузок»")
