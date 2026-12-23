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

## Pesquisa de APIs de onda (17/12/2026)

Todas as APIs abertas ou pagas encontradas revendem os mesmos modelos globais que o
Open-Meteo já entrega (MFWAM, GFS-Wave/WW3, ECMWF WAM, DWD GWAM/ICON-Wave). Só o Surfline
(LOTUS) e o Waves ("previsão de águas rasas") levam a onda até a praia com batimetria, e
nenhum dos dois tem API.

| Fonte | Modelos de onda | Acesso | Serve? |
|---|---|---|---|
| Open-Meteo (atual) | MFWAM, GFS-Wave, ECMWF WAM, GWAM | grátis, sem chave | já em uso; testados em 17/12 |
| Stormglass | os mesmos (`meteo:wam`, `noaa:gfs-wave`, `ecmwf:wave`, `dwd:gwam`, `cmems`) + `sg` (escolhe um deles por local) | grátis 10 req/dia; €19/mês 500/dia | sem modelo novo |
| Windy Point Forecast | `gfsWave`, `iconWave` | chave grátis devolve dados embaralhados; €990/ano | sem modelo novo |
| SurfMap API | altura + nota por pico; usa dados do Open-Meteo | só por convite; US$ 0–249/mês | sem modelo novo |
| CPTEC/INPE (XML por cidade, Guarujá = 2245) | WW3 0,25° forçado pelo GFS | grátis, sem chave | só altura e direção, sem período; 5 dias |
| Copernicus Marine (MFWAM 1/12°) | o mesmo MFWAM, com período de pico e partições | grátis, com cadastro | único ganho: período de pico real (testa a hipótese ×1,25) |
| Surfline, Waves, Windguru, Surf-forecast | modelos próprios ou os globais | sem API pública; o Surfline bloqueia acesso automático | não |

CPTEC para o Guarujá em 21/12 21h (local): 0,6 m de ESE, subindo; entre Open-Meteo (0,5–0,7 m
na célula costeira) e os sites.

Conclusão: o "modelo de surf" é o próprio motor (a transformação do mar aberto até a
praia); os modelos de entrada são os mesmos em todo o mercado aberto. A melhoria possível
vem da calibração com vídeos e, se valer o cadastro, do período de pico do Copernicus.

## Copernicus e arrebentação física (etapa 1), 17/12/2026

- **Copernicus Marine** (MFWAM 1/12°, `cmems_mod_glo_wav_anfc_0.083deg_PT3H-i`, conta do
  usuário, login só na máquina): as partições de swell vêm com **período médio** (`VTM01_SW1`);
  o período de pico (`VTPK`) existe só para o mar total. Em 22/12 09h, na célula costeira:
  swell 0,61 m, médio 6,8 s; pico do mar 8,6 s (razão 1,26). Confirma que o motor recebe
  período médio como se fosse de pico (hipótese ×1,25).
- **Fórmula de Komar & Gaughan** (altura de arrebentação pelo período e pelo ângulo com a
  normal de 150°), no lugar da perda de período curto, contra os 10 vídeos:

| Variação | Viés | Fator que ajusta aos vídeos | Erro com o fator | 22/12 09h sem fator | 22/12 com o fator |
|---|---|---|---|---|---|
| Física pura, entrada no pico | +0,61 m | 0,40 | **0,06** | 0,72–1,08 m | 0,29–0,43 m |
| Com o abrigo das pontas | +0,46 m | 0,47 | **0,06** | 0,70–1,05 m | 0,33–0,49 m |
| Entrada a 20 km, com pontas | +0,51 m | 0,44 | 0,07 | 0,75–1,13 m | 0,33–0,50 m |
| (motor atual, para comparar) | −0,06 m | 1,14 | 0,08 | 0,29–0,42 m | — |

  - A física pura dá para 22/12 o mesmo que o Waves e o Surfline (0,7–1,1 m), mas nos dias
    filmados dá o dobro ou mais do visto. Os sites parecem não descontar um abrigo local que
    os vídeos mostram existir.
  - Com um fator constante (~0,4–0,47), a fórmula acompanha melhor a variação entre os
    dias (erro 0,06 m contra 0,08 m do motor atual), mas volta a prever ~0,3–0,5 m para
    22/12.
  - A dúvida real: esse abrigo local é constante ou muda com o período e a direção? Só a
    etapa 2 (batimetria) e o vídeo de 22/12 respondem.
- **Batimetria (GEBCO 2020, ~450 m, via ERDDAP da NOAA)**: em frente ao Maluf (rumo 150°) o
  fundo é raso e plano: 8 m a 0,6 km, 10 m a 2 km, 15 m a 5 km, 22 m a 8 km. Um swell de
  9 s (comprimento ~120 m) sente o fundo por ~8 km: atrito e refração nessa plataforma
  explicam uma perda grande, e ela pode crescer com o período (onda mais longa sente mais o
  fundo). É o que a tabela da etapa 2 vai medir.

## Etapa 2: fundo do mar por raios (GEBCO), Maluf e Quebra-Mar (18/12/2026)

Método de O'Reilly & Guza: raios reversos saem de um ponto raso em frente ao pico (0,7 km na
normal da praia; 7,9 m no Maluf, 6,3 m no Quebra-Mar), curvam pela profundidade do GEBCO
2020 (~450 m) até 30 m, raio que bate em terra é bloqueado (pontas, Ilha Porchat) e há perda
por atrito de fundo (JONSWAP). A Ilha da Moela não existe no GEBCO (aparece como 15–18 m de
fundo); entrou pelo contorno do OpenStreetMap e reduz o swell de 180–230° no Maluf em só
3–5% (espalhamento de 25°, sem difração), sem mudar os resultados abaixo. Saída: tabela de coeficientes por direção e período
(mar com espalhamento de 25°), aplicada antes da fórmula de Komar & Gaughan. Entrada de
ondas a 20 km ao largo do Maluf.

Coeficientes (atrito padrão 0,038, período 9 s): Maluf 0,84 de 120° a 160°, 0,70 a 190°
(Moela), 0,53 a 220°; Quebra-Mar 0,25–0,33 de E, 0,56 a 140°, 0,75–0,76 de 170° a 190°
(abrigo da baía de Santos). Com atrito alto (0,15), swells longos perdem mais que os curtos
(Maluf 150°: 0,75 com 5 s, 0,58 com 10 s).

| Atrito, período | Viés nos vídeos | Fator que ajusta | Erro c/ fator | Maluf 22/12 (sem fator / com) | Quebra-Mar 22/12 (sem / com) |
|---|---|---|---|---|---|
| 0,038, ×1,0 | +0,57 m | 0,41 | 0,07 | 0,68–1,03 / 0,28–0,43 m | 0,60–0,90 / 0,25–0,37 m |
| 0,038, ×1,25 | +0,62 m | 0,40 | 0,06 | 0,72–1,08 / 0,29–0,43 m | 0,63–0,95 / 0,25–0,37 m |
| 0,067, ×1,0 | +0,53 m | 0,44 | 0,07 | 0,64–0,97 / 0,28–0,42 m | 0,54–0,81 / 0,23–0,35 m |
| 0,15, ×1,0 | +0,41 m | 0,50 | 0,07 | 0,54–0,81 / 0,27–0,40 m | 0,39–0,59 / 0,20–0,29 m |
| Motor atual | −0,06 m | 1,14 | 0,08 | 0,29–0,42 m | 0,20–0,29 m |

Conclusões:

- O fundo do mar e a física dão para 22/12 o mesmo que o Waves e o Surfline (0,6–1,1 m no
  Maluf). Mas nos 10 dias filmados a mesma física dá 2 a 2,5× o que foi visto, mesmo com
  atrito de fundo alto. O fundo do mar (na resolução do GEBCO) não explica a diferença.
- Ajustada aos vídeos por um fator constante (~0,4–0,5), a física prevê para 22/12
  praticamente o mesmo que o motor atual. A diferença entre o motor e os sites é de
  **escala** (quanto mede a onda que o usuário chama de "0,4 m"), não de fundo do mar.
- Duas leituras possíveis, que o vídeo de 22/12 separa:
  - vídeo com ~0,3–0,45 m: a escala é constante; o motor e os vídeos estão certos e os
    sites usam outra medida de altura;
  - vídeo com ~0,6–1,0 m: a escala muda com o tipo de mar (a fórmula exagera o mar de
    vento curto dos dias filmados, mas acerta swell); aí a tabela de raios + Komar com um
    fator por período entra no motor.
- Quebra-Mar: não há vídeos; o motor atual (0,20–0,29 m) e a física ajustada com o fator do
  Maluf (0,20–0,37 m) concordam. Precisa de observações próprias para calibrar.
- Scripts e tabelas ficam fora do repositório até a decisão (scratchpad da sessão).

## Sites contra o motor: 21–22/12 e 29/12 (rodada de 20/12/2026 22h)

O usuário trouxe o Waves e o Surfline (ondas em 21–22/12 e bem maiores em 29/12) e o vídeo
"Alerta swell de Natal" do Surf Guru, de ~18/12.

| Dia | Motor | Waves | Surfline | Mar total do modelo na célula do pico |
|---|---|---|---|---|
| 21/12 | 0,3–0,4 m | 0,7–0,8 m, 8–9 s SSE | 0,3–0,6 m | 0,6–0,8 m |
| 22/12 | 0,3–0,5 m | 0,8–0,9 m, 9–10 s SE | 0,6–0,9 m (SE 0,9 m 8 s; S 0,6 m 10 s) | 0,7–0,8 m |
| 29/12 | 0,4–0,5 m | (pago) | 0,9–1,4 m (S 1,6 m 12 s; E 1,1 m 6 s) | 0,8–0,9 m |
| 30/12 | 0,4–0,6 m, 11 s, nota 4,7 | (pago) | — | 0,8–0,9 m |

- **Mar total.** O mar total dos modelos na célula do pico (0,6–0,9 m) já está perto do
  que os sites publicam. O motor tira cerca da metade com a atenuação por direção (×0,85
  no setor 135–195°) e com a perda de período curto. O MFWAM, com 60% da mistura, dá
  4,5–5,8 s (período médio) nesses dias.
- **Swell longo de S.** Em 29–30/12 só o GFS-Wave tem o swell longo: 191°, 11–12 s, 1,1 m
  a 80 km, mas só 0,6 m na célula costeira. O MFWAM acaba em 29/12 sem esse swell. O
  ECMWF WAM não tem pico ≥ 9 s. O motor junta os trens pela direção e, em 29/12 09h, mistura
  o mar de SE de 4,5 s do MFWAM com o swell S de 11,8 s do GFS, o que dá um trem de
  ~7 s.
- **Swell de Natal do Surf Guru.** O vídeo (previsão oceânica de São Sebastião) mostra 1,3–1,5 m S/SSE com
  11–13 s em 23–25/12. Nas rodadas de 20/12, nenhum modelo tem swell ≥ 9 s nesses dias:
  a ondulação parece ter passado para 29–30/12 (ou ter enfraquecido).
- **Variantes do motor com os dados de 20/12.** Faixa máxima entre 05h e 18h:

| Variante | Entrada | 21/12 | 22/12 | 29/12 | 30/12 |
|---|---|---|---|---|---|
| A atual | pico | 0,3–0,4 | 0,3–0,5 | 0,4–0,5 | 0,4–0,6 |
| B só GFS-Wave | pico | 0,3–0,4 | 0,3–0,5 | 0,5–0,7 (12 s, 5,8) | 0,4–0,6 |
| C MFWAM período ×1,25 | pico | 0,4–0,5 | 0,4–0,5 (4,1) | 0,4–0,6 | 0,4–0,6 |
| A atual | 20 km | 0,3–0,5 | 0,4–0,5 | 0,4–0,6 | 0,6–0,9 (5,3) |
| B só GFS-Wave | 20 km | 0,4–0,6 | 0,5–0,7 | 0,6–0,9 (12 s, 6,0) | 0,6–0,9 |
| C MFWAM período ×1,25 | 20 km | 0,4–0,6 | 0,4–0,6 (5,2) | 0,5–0,7 | 0,6–0,9 |

  Nenhuma variante chega ao Waves em 22/12 nem ao Surfline em 29/12. As que mais se
  aproximam usam a entrada a 20 km, que nos vídeos de mar pequeno não errou menos (seção
  "Posição do pico").
- **Vídeos de 19–20/12** (no `log.csv` desde 20/12: 19/12 04h56 e 15h11, 20/12 06h27; o de 19/12 09h00 mostra a Enseada e ficou de fora). Em 19/12 o vídeo
  mostra "mar bem mexido, quase nada" de manhã e nada à tarde. Em 20/12, às 06h27,
  "condição nenhuma", com dois surfistas na água e quebra rasa de ~0,2–0,4 m nos quadros.
  Para essa hora, o Waves previa 0,4–0,5 m com nota 8,0; o motor publicou 0,2 m, nota 1,7.
  Nas três linhas o motor acertou o tamanho (0,2–0,3 m previsto, 0,2–0,4 m visto). O surfista
  local diz que "não vai ter previsão de onda essa semana".
- O teste que separa as hipóteses continua sendo 21–22/12 e, se houver vídeo, 29–30/12,
  primeiro swell longo de S no período filmado.

## Resultado de 22/12/2026: swell que o motor reduziu à metade (5 vídeos)

Vídeos de 21/12 (flat) e de 22/12, no `log.csv` desde 22/12. Em 22/12, três do canal do
Maluf e um de outra câmera (Surf Brothers, na Pitangueiras, com vista do Maluf; o narrador
mede o Maluf em "meio metro").

O vídeo `21-12-26_06hs30min` (Surf Brothers) chegou com a data errada (22/12) e foi corrigido
pelo usuário. Ele ficou **fora** do `log.csv`: às 04h56 de 21/12 o Maluf estava flat, e às
06h30 o narrador mostra "altas ondas" em outro trecho e diz que no Maluf havia só "umas
valinhas". A câmera não mostra o Maluf com clareza, e esse vídeo não serve para medir o pico.

| Hora 22/12 | Visto | Nota vídeo | Publicado | Nota motor | METAR |
|---|---|---|---|---|---|
| 04h50 | 0,3–0,5 m (escuro, começando) | 2 | 0,3–0,5 m | 2,5 | — |
| 09h38 | 0,5–0,8 m, vento oeste fraco | 5 | 0,3–0,5 m | 2,5 | 250° 4 kt |
| 12h30 | 0,4–0,6 m, mexido de leste | 3 | 0,3–0,4 m | 2,5 | 250° 5 kt |
| 16h59 | 0,5–0,8 m, vento leste | 4 | 0,3–0,5 m | 2,5 | 140° 6 kt |

O Waves (0,8–0,9 m) e o Surfline (0,6–0,9 m) chegaram mais perto: o topo visto (0,8 m)
fica 0,3 m acima do publicado (0,5 m). Pelo critério marcado acima, o defeito está no motor, não
na entrada.

**A entrada estava certa.** Na célula do pico (análise de 22/12, 09h): MFWAM Hs 0,88 m (swell
0,76 m, período médio 6,6 s, 144°), GFS-Wave Hs 0,66 m (swell 0,56 m, 7,5 s, 146°), ECMWF
WAM Hs 0,72 m com período de **pico** 8,75 s, 152°. Swell de frente para a praia (normal
145–150°), e o Hs bruto bate com o que se viu.

**Onde o motor cortou** (09h): a mistura deu 0,68 m a 6,9 s, e o motor aplicou:

1. Perda de período curto: fator 0,63 para 6,9 s. O período é o **médio** do MFWAM (60% da
   mistura); o de pico era ~8,7 s (ECMWF WAM; razão 1,26 no Copernicus em 17/12), que daria
   0,91. Essa é a maior parte do erro (−30%).
2. Atenuação por direção ×0,85 no setor 135–195°, mesmo com o swell entrando a 145°, de
   frente para a praia (−15%).
3. Resultado: H 0,43 m, faixa 0,35–0,49 m. Abaixo de `min_surfable_m` (0,45), a nota fica
   travada em 2,5 o dia todo, com terral ou sem ele.

Nos dias de mar pequeno de 14–20/12 o mesmo corte acertou porque o mar era de vento, com
período curto de verdade (4–5 s no MFWAM). Em 22/12 o motor tratou um swell organizado de
~9 s como mar de vento de 6–7 s.

O que cada correção teria publicado para 22/12, 09h:

| Variante | Fator período | Faixa |
|---|---|---|
| A atual (6,9 s, ×0,85) | 0,63 | 0,35–0,49 m |
| B período do MFWAM ×1,25 | 0,79 | 0,41–0,59 m |
| C período de pico real (8,75 s) | 0,91 | 0,46–0,68 m |
| D C sem o ×0,85 no setor frontal | 0,91 | 0,53–0,78 m |

Contra o visto às 09h38 (0,5–0,8 m) e às 16h59 (0,5–0,8 m), C e D ficam dentro do erro
de leitura do vídeo (0,1 m); B fica no limite. Falta rodar B, C e D contra as 22 observações (as de mar pequeno não podem piorar) antes
de mudar o código. D mexe em `spots.json` e precisa do OK do usuário (regra 4).

### Teste das correções contra todas as observações (22/12/2026)

Motor real, perfil atual do `spots.json`, dados de análise do Open-Meteo de 13–23/12 (não a
previsão de 5 dias); só a entrada de ondas ou o setor frontal mudam. 18 observações com
altura (4 de 22/12). Erro médio absoluto em metros; a nota é comparada com a do vídeo.

| Variante | Erro topo | Erro base | Viés | Erro nota | Topo mar pequeno | Nota mar pequeno | Topo 22/12 | Nota 22/12 |
|---|---|---|---|---|---|---|---|---|
| A atual | 0,13 | 0,09 | −0,08 | 1,13 | 0,10 | 1,09 | 0,23 | 1,25 |
| B período do MFWAM ×1,25 | 0,11 | 0,09 | 0,00 | 1,20 | 0,09 | 1,19 | 0,15 | 1,25 |
| C período de pico do ECMWF WAM | 0,11 | **0,07** | 0,00 | 1,24 | 0,10 | 1,20 | 0,15 | 1,40 |
| D C + ×1,0 em 135–165° | 0,12 | 0,09 | +0,04 | 1,50 | 0,11 | 1,49 | 0,15 | 1,53 |
| E B + ×1,0 em 135–165° | 0,11 | 0,11 | +0,04 | 1,52 | 0,10 | 1,56 | 0,13 | 1,40 |
| F A + ×1,0 em 135–165° | 0,11 | 0,07 | −0,04 | 1,11 | 0,09 | 1,11 | 0,20 | 1,10 |

C: o trem a até 35° da direção do ECMWF WAM recebe o período de pico dele, quando maior.

- **Altura**: B e C zeram o viés e baixam o erro do topo em 22/12 de 0,23 para 0,15 m, sem
  piorar os dias de mar pequeno (0,09–0,10 m, igual ao atual). Em 22/12 dão 0,4–0,7 m contra
  0,5–0,8 m vistos; a diferença que sobra é próxima da resolução do vídeo.
- **Setor frontal ×1,0** (D, E, F): pouco ganho em 22/12 e as notas dos dias fracos sobem
  (erro de nota 1,5). Não compensa com estas observações.
- **Nota**: nenhuma variante melhora. O erro vem de dois lados: nos dias flat ou quase (vídeo
  0–1) o motor fica em 2,5 (o teto abaixo do mínimo surfável funciona como piso), e com a
  altura corrigida alguns dias fracos passam de 2,5 para 4–5 (16/12 08h47, vídeo 3, C dá 4,6).
  É um ajuste separado da escala da nota, já anotado em 16/12.
- 21/12 04h56 (flat no vídeo): todas as variantes dão 0,3–0,5 m.
- Limites: um único dia de swell (4 observações) e dados de análise, não a previsão publicada.

Implementada em 22/12/2026 (`openmeteo.EU_SWELL_PERIOD_SCALE = 1.25`): variante B.

## Nota nos dias flat: teste de escalas (22/12/2026)

Motor atual (com o período do MFWAM ×1,25), mesmos dados de análise, 19 observações com nota.
Hoje, abaixo de `min_surfable_m` (0,45 m) a nota fica travada em 2,5 (RUIM) até 0,5 × mínimo
(0,225 m), onde começa o FLAT pela altura (decisão de 16/12).

| Variante | Erro nota | Vídeo 0–1 (8) | Vídeo 2–5 (11) |
|---|---|---|---|
| A atual | 1,22 | 1,66 | 0,89 |
| F1 FLAT até 0,7 × mínimo | 1,09 | 1,45 | 0,84 |
| F2 rampa 0 → 2,5 entre 0,5 e 1,0 × mínimo | 0,90 | 0,66 | 1,07 |
| F3 rampa 1,0 → 2,5 entre 0,6 e 1,0 × mínimo | 0,94 | 0,89 | 0,98 |

- O erro vem quase todo dos dias de vídeo 0–1, que hoje saem RUIM 2,5. Com F2 ou F3, 7 dos
  8 passam a FLAT.
- Custo: com 0,29–0,40 m no motor há vídeos 1 e vídeos 2–3 (17/12 09h07, 0,30 m, vídeo 2;
  16/12 04h51, 0,34 m, vídeo 1). A altura sozinha não separa esses dias, e F2/F3 também põem
  FLAT em 3–4 dias pequenos mas surfáveis (vídeo 2–3).
- Os vídeos 0–1 são quase todos de madrugada (04h50–05h), escuros; parte da nota baixa
  pode ser a luz, não o mar.
- Os dias acima do mínimo (14/12 e 22/12) não mudam em nenhuma variante.

Escolha do usuário (22/12/2026): nenhum dia surfável como FLAT. Implementada a variante G:
FLAT de 0 a 1,9 abaixo de 0,5 × mínimo (como em 16/12), rampa de 2,0 a 2,5 até o mínimo e
piso de 2,0 com onda acima do limite do flat. Erro de nota 1,22 → 1,12 (vídeo 0–1: 1,66 →
1,49; vídeo 2–5: 0,89 → 0,85). Os dias de vídeo 0–1 com 0,3–0,4 m no motor continuam RUIM
(2,2–2,4): a altura do motor não os separa dos dias pequenos surfáveis.
