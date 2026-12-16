# Calibração com vídeos do Morro do Maluf

Objetivo: comparar o que o motor previu com o que se viu na água, usando os informes em
vídeo do @rubunhodomaluf, e só então ajustar `spots.json`.

## Fluxo

1. O usuário coloca os vídeos em `observations/inbox/`. Essa pasta fica fora do git e é ele
   quem apaga os vídeos. Os nomes seguem o padrão `15-12-26_9h10min.mp4` (data e hora da
   gravação; os primeiros usavam `14_12_26_Manha`).
2. As ferramentas de `observations/tools/` (veja o README delas) transcrevem a fala, extraem
   quadros e fazem o backtest. Elas usam o venv `~/.venvs/videnv`; se ele sumir, recrie com
   `pip install faster-whisper av pillow`.
3. O agente propõe as linhas, o usuário revisa e as linhas aprovadas vão para
   `observations/log.csv`. Esse arquivo é versionado: `pred_*` é o que o motor previu.
4. Depois de cada lote, rode `.venv/bin/python -m scripts.obs_match`. Ele preenche:
   - `pred_*`, com o que estava publicado no histórico do Pages;
   - `wind_obs_*`, com o METAR do SBST até ±40 min da observação (a API do METAR guarda
     poucos dias, então rode logo).

   `size_src` e `obs_conf` são preenchidos à mão.

## Regra

**Não mude os parâmetros de `spots.json`** até haver 10–15 observações, com marés e swells
variados, e o usuário der o OK. Um dia só é anedota.

## Plano depois das 10–15 observações (decidido em 2026-12-16)

O histórico de observações continua crescendo, sem prazo para parar: quanto mais longo e
variado (marés, swells, ventos, estações), melhor. Com 15 observações, registrar a variação
entre o previsto e o visto em cada condição (erro de altura, de nota e de melhor janela) e
ajustar os parâmetros pela estatística dessas variações, para a previsão refletir a realidade.
Um script de avaliação (ainda a criar) fará essa conta a cada lote; os ajustes continuam dependendo do OK do
usuário.

## Hipóteses em aberto (5 observações, 2026-12-15)

- Os modelos globais subestimam a brisa marinha das tardes de verão: o METAR deu SE 6–9 kt e
  o modelo, 5,7 kt.
- O motor penaliza pouco o maral fraco e premia pouco o terral da madrugada. Em 15/12 ele
  escolheu 11h–15h, mas o surfista local indicou o início da manhã (terral).
- O commit `61ddd12` (perda de energia em período curto) reduziu à metade as alturas do Maluf
  (de 0,3–0,7 m para 0,2–0,4 m). Os vídeos de 15/12 mostraram cerca de 0,3–0,7 m. É o
  primeiro suspeito a reavaliar quando houver 10–15 observações.
- O Waves dá alturas cerca de 2× maiores que as vistas no Maluf. Por isso ele só serve para
  diferenças relativas entre picos (`calibrate_sp.py`, modo ancorado no Maluf).
