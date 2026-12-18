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

Na mesma rodada, conferir a escala da nota (decisão de 16/12/2026): CLÁSSICO com período
curto (1,6 m, 7 s, terral → 8,1) e BOM com maral (1,6 m, 13 s, maral 12 kt → 6,4) parecem
otimistas. Candidatos: período mínimo de ~10 s para CLÁSSICO e penalidade maior do maral.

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

## Lote de 16/12/2026 (8 observações)

- Altura: o motor errou no máximo 0,1 m nas três observações (0,2–0,5 m vistos).
- Nota: o motor deu 2,5 nas três (limite abaixo do mínimo surfável); o vídeo indicou 1, 3 e
  1. O limite de 2,5 não separa um mar sem condição de um mar fraco mas surfável.
- 08h47: o METAR mediu terral (280°, 5 kt) e o modelo previu maral 2 kt, de novo a favor
  da hipótese do terral da manhã.
- 12h52: a chuva tirou todo mundo da água com vento fraco (METAR variável, 2 kt). A chuva
  não entra na nota.
- Vídeo de análise de gráficos de outro site (Windguru filmado da tela) **não entra na
  calibração**: é previsão, não observação. Serve só para comparar com o mar dos dias
  seguintes. Nas notas do `log.csv`, texto neutro, sem as frases do surfista.

## Lote de 17/12/2026 (11 observações)

- Altura: o motor previu 0,2–0,3 m nas três observações; o vídeo mostrou 0,2–0,4 m de
  madrugada e 0,3–0,5 m de manhã e no almoço. O topo da faixa ficou 0,1–0,2 m abaixo, de
  novo na direção da hipótese sobre o commit `61ddd12`.
- Nota: o motor deu 2,1 e 2,5; o vídeo indicou 1, 2 e 2. Mar pequeno mas surfável segue
  perto do limite de 2,5.
- 09h07: o METAR mediu terral (320°, 2 kt) e o modelo previu lateral 4 kt. É o segundo
  dia seguido com terral de manhã que o modelo não vê.
- 12h51: METAR lateral (200°, 5 kt), igual ao previsto (lateral 2 kt).
- As 11 observações são de dias parecidos (mar pequeno, sem swell novo). Para ajustar
  parâmetros ainda faltam marés e swells variados.
