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
  diferenças relativas entre picos (`calibrate_sp.py`, modo ancorado no Maluf). Em 17/12
  não se repetiu (Waves 0,5 m, vídeo 0,3–0,5 m); ver a comparação marcada para 22/12.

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

## Comparação marcada: terça 22/12/2026 (previsões coletadas em 17/12)

Dia escolhido para comparar fontes: os dois sites preveem swell de 0,8–0,9 m com 9–10 s e
os modelos do Open-Meteo, bem menos. Filmar de manhã (terral previsto às 03h–09h) e, se
der, à tarde. Previsões feitas 5 dias antes; anotar também a rodada da véspera.

| Fonte (09h) | Altura | Nota | Swell | Vento |
|---|---|---|---|---|
| Motor (rodada 17/12 22h04) | 0,3–0,4 m | 2,5 | SSE 8 s | terral fraco |
| Waves (pico 0,9 m o dia todo) | 0,9 m | 9,0 | SSE 158°, 9 s | NNO 7 km/h |
| Surfline (LOTUS) | 0,6–0,9 m | poor to fair | S 0,8 m 10 s; SSE 0,5 m 7 s; ENE 0,6 m 7 s | SW 9 km/h |

Modelos brutos no ponto do Maluf, 09h:

| Modelo | Swell | Período |
|---|---|---|
| Météo-France MFWAM (`best_match`, 60%) | 0,62 m SSE 168° | 6,8 s (período **médio**) |
| NOAA GFS-Wave (`ncep_gfswave025`, 40%) | 0,44 m SSE 162° | 9,2 s |
| ECMWF WAM 9 km (`ecmwf_wam`, fora da mistura) | Hs 0,64 m (0,80 m ao largo) | pico 9,0 s |
| DWD GWAM (`gwam`, fora da mistura) | 0,38 m SE 141° | 6,9 s |

Com as ondulações do Surfline, o motor daria 0,59–0,88 m e nota 5,4.

O que já se sabe:

- A nota do Waves segue o vento: em 22/12 é 9,0 com terral (03h–09h), 5,0 com vento fraco
  de NNE/L e 3,0 com ESE 16 km/h, com a mesma altura de 0,9 m. Em 17/12 foi 3,0 ou 5,0 com
  0,5 m o dia todo. Não serve para comparar notas.
- A altura do Waves é a "altura significativa" de uma previsão de águas rasas. Em 17/12 ela
  deu 0,5 m e os vídeos mostraram 0,3–0,5 m; o motor deu 0,2–0,3 m. A hipótese anterior
  ("Waves cerca de 2× maior") não se repetiu nesse dia.
- Nova suspeita, ligada ao commit `61ddd12`: o MFWAM entrega o período **médio** do swell
  (não há período de pico para esse modelo no Open-Meteo), e o motor o trata como período de
  pico. Isso aplica a perda de período curto onde os outros veem 9–10 s. Em 17/12 o MFWAM deu
  4–5 s (mar de vento SE). Os testes abaixo mostram que o período explica só parte da
  diferença: o swell dos modelos já chega menor na célula costeira.

Como ler o resultado em 22/12:

- Vídeo com 0,6–0,9 m: os sites acertaram; o defeito está no período (e no peso do MFWAM).
- Vídeo com 0,3–0,5 m: o motor acertou a altura; os sites superestimam.

## Teste de fontes e variações de onda (17/12/2026, 10 observações com altura)

Motor real com o perfil do `spots.json`, dados do Open-Meteo de 14–17/12 (análise, não a
previsão de 5 dias); só a entrada de ondas muda. Erro médio absoluto em metros.

| Variação | Erro topo | Erro base | Viés do meio | Erro nota | Terça 22/12 09h |
|---|---|---|---|---|---|
| A atual (MFWAM 60 + GFS 40) | 0,11 | 0,07 | −0,06 | 0,89 | 0,29–0,42 m, 2,5 |
| B MFWAM período ×1,25 + GFS | **0,08** | 0,08 | **−0,02** | 1,01 | 0,35–0,51 m, 2,5 |
| C mistura com período do GFS | 0,10 | 0,08 | −0,04 | 1,00 | — |
| D sem perda de período curto | 0,11 | 0,12 | +0,08 | 1,57 | 0,38–0,58 m, 3,9 |
| E perda mais branda (0,7; 4–8 s) | 0,09 | 0,09 | +0,03 | 1,03 | 0,38–0,57 m, 3,9 |
| F só GFS-Wave | 0,13 | 0,07 | −0,09 | 0,89 | 0,29–0,43 m, 2,5 |
| G só MFWAM | 0,10 | 0,08 | −0,03 | 0,87 | — |
| H só ECMWF WAM (Hs + pico) | 0,17 | 0,14 | +0,04 | 1,65 | 0,38–0,56 m, 4,3 |
| I ECMWF WAM 50 + GFS 50 | 0,14 | 0,11 | −0,02 | 1,08 | 0,33–0,50 m, 2,5 |
| K só DWD GWAM | 0,29 | 0,14 | −0,21 | 0,87 | — |

- Em mar pequeno, as variações ficam a até 0,1 m entre si e a resolução do vídeo é 0,1 m:
  o teste não separa bem as opções. A melhor em altura foi B (período do MFWAM tratado
  como médio, ×1,25), com viés quase zero, sem piorar muito a nota.
- O ECMWF WAM e o GWAM erram mais: não entram na mistura.
- Tirar ou abrandar a perda de período (D, E) sobe as notas demais nos dias fracos
  (vídeo 1–3).
- Nenhuma variação chega perto dos 0,6–0,9 m do Waves e do Surfline em 22/12: o swell dos
  modelos do Open-Meteo é mais baixo (0,44–0,66 m) já na entrada. O período explica só uma
  parte da diferença.
- Boias: o PNBOIA de Santos fica na borda da plataforma (~200 m de profundidade) e o
  acesso é por pedido ao IDEM-DHN; não há feed público em tempo real conhecido. O SiMCosta
  teve boia em Santos (2016–2017), sem acesso documentado. Não dá para usar como o METAR.
- Decidir depois do vídeo de 22/12 (primeiro dia com swell de 9–10 s previsto).

## Posição do pico e da grade dos modelos (17/12/2026)

- **Orientação**: o contorno da Praia das Pitangueiras no OpenStreetMap tem eixo 60°/240°,
  normal para o mar em **150°**. O `facing` 145° do `spots.json` está certo (diferença de
  5°). Guias que dizem "praia virada para o sul (180°)" não batem com o contorno.
- **Ilha da Moela**: 876 m de largura, a 5,3–6,2 km do pico, entre **184° e 190°** (6° de
  abertura). Para um swell de 10 s (comprimento de onda de ~120 m na plataforma), essa
  distância é da ordem do comprimento de Fresnel da ilha (largura²/λ ≈ 6 km): a sombra chega
  ao Maluf parcialmente preenchida por difração. Um swell de S puro (185°) pode chegar um
  pouco menor; com o espalhamento direcional normal (±20–30°), o efeito no total é pequeno.
  O setor 135–195° do `spots.json` não separa esse trecho.
- **Morro do Maluf** fica a 0,8 km no rumo 69°: abriga o canto de swells de E/ENE, de acordo
  com o fator 0,5 do setor 80–134°.
- **Células dos modelos**: a célula do GFS-Wave (0,25°, ~27 km) usada para o pico é
  centrada na própria praia (a 0,7 km); a do MFWAM fica 6 km a sudoeste, na entrada da baía
  de Santos, a 3 km da Moela. As duas já são costeiras: em 22/12 09h dão 0,48 m e 0,66 m,
  contra 0,66–0,68 m (GFS) e 0,78 m (MFWAM) a 20–40 km e 0,82–0,90 m a 80 km. A direção do
  GFS gira de 178–180° ao largo para 162° na costa (refração do modelo).
- O swell de 0,8–0,9 m do Waves e do Surfline para 22/12 bate com o dos modelos **ao largo**
  (40–80 km), não com as células costeiras.
- Teste com a entrada de ondas tirada ao largo (rumo 160°), mesmo motor, 10 vídeos:

| Entrada | Período | Erro topo | Erro base | Viés | Erro nota | 22/12 09h |
|---|---|---|---|---|---|---|
| Pico (atual) | atual | 0,11 | 0,07 | −0,06 | 0,89 | 0,29–0,42 m, 2,5 |
| Pico | ×1,25 | 0,08 | 0,08 | −0,02 | 1,01 | 0,35–0,51 m, 2,5 |
| 20 km | atual | 0,10 | 0,08 | −0,03 | 0,93 | 0,32–0,46 m, 2,5 |
| 20 km | ×1,25 | 0,10 | 0,10 | +0,01 | 1,20 | 0,38–0,56 m, 4,2 |
| 40 km | atual | 0,12 | 0,11 | −0,02 | 1,01 | 0,36–0,51 m, 2,5 |
| 40 km | ×1,25 | 0,15 | 0,13 | +0,04 | 1,34 | 0,42–0,62 m, 4,4 |

  Em mar pequeno, tirar a onda ao largo não melhora o acerto. Num dia com swell, a escolha
  do ponto muda a previsão em até 0,2 m. O vídeo de 22/12 é o que separa as opções.
