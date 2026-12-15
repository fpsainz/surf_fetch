# Ferramentas de observação por vídeo

Uso local apenas; os vídeos (`observations/inbox/`, `processed/`) não vão para o git.

```bash
python3 -m venv ~/.venvs/videnv && ~/.venvs/videnv/bin/pip install faster-whisper av pillow
~/.venvs/videnv/bin/python -I observations/tools/transcribe.py observations/inbox/*.mp4
~/.venvs/videnv/bin/python -I observations/tools/frames.py observations/inbox/X.mp4 /tmp/frames/X 6
.venv/bin/python observations/tools/backtest.py morro-do-maluf 2026-12-14 5,6,12,13
```

- `transcribe.py`: whisper "small" em pt; decodifica o áudio com PyAV (o PyAV 19 é
  incompatível com o decodificador interno do faster-whisper).
- `backtest.py`: reconstrói a visão do motor com `past_days=1` do Open-Meteo (análise
  recente, não a previsão emitida). Para datas já cobertas, prefira
  `history/forecasts_AAAA-MM.jsonl` do Pages.
- Resultado revisado vai para `observations/log.csv` (colunas `pred_*` = motor).
