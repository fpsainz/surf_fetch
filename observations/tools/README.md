# Ferramentas de observação por vídeo

Uso local apenas; os vídeos (`observations/inbox/`, `processed/`) não vão para o git.

```bash
python3 -m venv ~/.venvs/videnv && ~/.venvs/videnv/bin/pip install faster-whisper av pillow
~/.venvs/videnv/bin/python -I observations/tools/transcribe.py observations/inbox/*.mp4
~/.venvs/videnv/bin/python -I observations/tools/frames.py observations/inbox/X.mp4 /tmp/frames/X 6
.venv/bin/python observations/tools/backtest.py morro-do-maluf 2026-12-14 5,6,12,13
.venv/bin/python -m scripts.obs_match            # depois de colar as linhas novas no log.csv
```

- `transcribe.py`: whisper "small" em pt; decodifica o áudio com PyAV (o PyAV 19 é
  incompatível com o decodificador interno do faster-whisper).
- `backtest.py`: reconstrói a visão do motor com `past_days=1` do Open-Meteo (análise
  recente, não a previsão emitida). Para datas já cobertas, prefira
  `history/forecasts_AAAA-MM.jsonl` do Pages.
- Resultado revisado vai para `observations/log.csv`.
- `scripts/obs_match.py` preenche as colunas de máquina de cada linha:
  - `pred_*` + `pred_run`: a previsão que o site **publicou** antes da observação (último
    run do histórico do Pages, bloco de 3 h que contém o horário). Linhas anteriores ao
    histórico ficam com `pred_run=backtest`.
  - `wind_obs_dir/kt/gust/type` + `wind_src`: METAR da estação do pico (`spots.json`
    `metar`) a no máximo ±40 min, classificado contra o `facing` da praia (Terral,
    Lateral, Maral, calmo, variável). O SBST fecha à noite: madrugada fica vazia.
    A API guarda poucos dias: rode na mesma semana do vídeo.
  - Não sobrescreve o que já está preenchido (use `--force`); `--dry-run` só mostra.
- Colunas preenchidas à mão na revisão: `size_src` (`fala`, `frame`, `fala+frame`,
  `estimativa`) e `obs_conf` (`alta`, `media`, `baixa`). `wind_obs` fica como texto livre
  do que o vídeo mostra ou o surfista diz.
