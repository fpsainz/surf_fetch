# Decisões do projeto

Registro do que o usuário (Fabio) decidiu, aprovou ou recusou. **Leia antes de propor
mudanças. Acrescente no mesmo turno** toda decisão nova: a data, a decisão e o porquê. Quando
uma decisão substituir outra, risque a antiga (`~~texto~~`) e aponte para a nova, sem apagar.
As imagens aprovadas das telas estão em [`telas/`](telas/).

## Regras de trabalho

- **2026-12-15 · Segredos fora do git.** A rede e a senha do Wi-Fi nunca vão para o
  repositório, nem para logs ou mensagens. "Não quero expor minha rede wifi no repositorio da
  internet"; "eu pedi para não enviar minha senha para o git". → O Wi-Fi é configurado num
  portal da própria placa (QR code, rede `SurfFetch-XXXX`, senha aleatória). `secrets.h` é
  opcional e está no `.gitignore`.
- **2026-12-15 · Commit e push.** Só quando o usuário pede ("faça o commit e o push na main").
  O push vai direto para a `main`.
- **2026-12-15 · Gravar o firmware.** Só com o OK do usuário em cada vez.
- **2026-12-15 · Limpeza.** O repositório não guarda sujeira: rascunhos, propostas recusadas
  e saídas temporárias ficam fora dele ("limpe o projeto, tudo que seja sujeira ... purge").
- **2026-12-15 · Ambiente de IA.** As decisões ficam neste arquivo, as regras em `AGENTS.md`
  (Claude Code e Antigravity) e as telas aprovadas em `docs/telas/`, para o usuário não ter
  que repetir diretrizes.

## Dados e calibração

- **2026-12-15 · Surfline.** É uma fonte para calibrar, coletada uma vez por semana
  (`weekly_calibration.yml`). Contra o 403 do Cloudflare, usar `curl_cffi` com impersonate ou
  patchright. Palavras do usuário: "os dados são publicos". O pipeline de hora em hora usa
  Open-Meteo.
- **2026-12-15 · Calibração por vídeo** do @rubunhodomaluf. O usuário põe os vídeos em
  `observations/inbox/` e apaga quando quiser. As observações vão para
  `observations/log.csv`, só depois que ele revisa. Fluxo e hipóteses em
  [`calibracao.md`](calibracao.md).
- **2026-12-15 · `spots.json` congelado.** Não mudar os parâmetros dos picos até haver 10–15
  observações e o OK do usuário. Isso inclui os `height_factor` sugeridos pelo
  `calibrate_sp.py`.
- **2026-12-15 · 30 picos de SP** em `spots.json`. Quebra-Mar e Maluf não foram alterados.
- **2026-12-15 · Dados mais seguros nas observações.** Vento medido pelo METAR (SBST) e a
  previsão que estava publicada de fato (histórico do Pages), preenchidos por
  `scripts/obs_match.py`.

## Firmware e aparelho

- **2026-12-15 · Sincronização.** A busca é às HH:25, com nova checagem às :40 e :55 se o Pages
  ainda não publicou (Last-Modified).
- **2026-12-15 · Estado da sincronização e bateria visíveis.** Ícone de Wi-Fi, hora do último
  sync ("Baixando", "Falha", "Offline") e bateria. O aparelho vai funcionar com bateria (LiPo
  3000 mAh, divisor no IO9).
- **2026-12-15 · Relógio nas telas Surf hoje e Surf 14 dias**, desenhado pelo firmware no canto
  superior direito, preto no branco, com atualização parcial a cada minuto. A tela Tempo tem
  só o status no canto.
- **2026-12-15 · Posição do relógio.** O relógio fica à esquerda; à direita dele vêm a data
  e, abaixo, Wi-Fi · sync · bateria. O espaçamento é justo: "era somente para inverter o
  posicionamento, não precisava ter criado esses espaçamento". O relógio fica no mesmo lugar
  nas duas telas de surf.
- **2026-12-15 · Nitidez.** O usuário pediu menos serrilhado. → O render é feito em 4× e
  reduzido com limiar 165. As formas ficam na grade de pixels. O firmware usa fontes geradas
  com a mesma rasterização (Barlow Condensed no relógio, Inter na data e no status).

## Telas: princípios

- **2026-12-15 · As 3 primeiras rodadas de propostas foram recusadas** ("nenhuma está
  bonita"). O que falhou: números em toda coluna, blocos pretos pesados, tracejados, hachuras,
  muitos rótulos pequenos, tudo com o mesmo peso.
- **2026-12-15 · O que funciona.** Partir da versão que o usuário escolheu e iterar com
  mudanças pequenas, uma tela por vez. Leitura fluida e bonita vale mais que quantidade de
  dados.
- **2026-12-15 · Prévias sempre com o relógio e o status do firmware**: "Por qual motivo
  perdeu o relógio ... mantenha o relogio e infos como já haviamos definido".
- **2026-12-15 · Sem legendas de faixa** (Ondas · Vento · Maré).

## Tela 1 — Surf hoje (`forecast.bin`) · aprovada em 2026-12-15

**Aprovada de novo, em versão final, em 2026-12-15**, depois dos ajustes de data, maré e setas
("essa tela esta aprovada").

Imagem: [`telas/surf-hoje.png`](telas/surf-hoje.png).

- Sem barra preta no topo. Sem o título "SURF HOJE": "essa informação é desnecessária na
  tela".
- Sem a etiqueta "LIVE": "não acredito que seja relevante".
- **2026-12-15 · Sem dia e hora da coleta** sob o nome ("Ter 15/12 07:40"); fica só `CONF ●●●`.
  A hora do sync já aparece no canto do firmware.
- Coluna da esquerda: "AGORA · 06–09h", depois o veredito em palavras (RUIM, REGULAR, BOM,
  MUITO BOM), depois a altura de agora (faixa em m).
- **Melhor janela só em dia que vale a pena** (nota ≥ 4): "★ Melhor 09h–12h · BOM". Em dia
  ruim ela não aparece; no lugar vem "Próximo bom Sáb 26 · 0,6 m" ou "Sem dia bom em 14
  dias". "Não acredito ser necessário o veredito de melhor janela de hoje em dias muito ruins".
- Swell (período e direção) e temperatura da água (secundária; some se não houver dado).
- Faixa do topo: tempo agora (ícone, temperatura, condição, mín–máx) | índice UV.
- Gráfico 06h–21h:
  - vento em setas acima das barras de onda, com tamanho pela intensidade e direção, a cada
    3 h, com kt e direção;
  - maré como fundo (25 %) atrás das barras ("Opção 1: maré como fundo"), com seca e cheia
    em texto simples sob o ponto. Uma tentativa de reposicionar esses rótulos foi recusada;
    **2026-12-15:** o rótulo (seca e cheia) fica sobre uma caixa branca, sem as linhas das
    barras atrás, e a seca não pode encostar na linha do eixo;
  - **2026-12-15:** as setas de vento contornadas usam a mesma espessura das barras de onda
    (2 px). O quadro simulado de `telas/` tem vento variado para mostrar os 3 tamanhos;
  - **2026-12-15 · Meia-seta na lateral, como na tela Tempo** ("sim, aplica a meia-seta na
    Surf hoje com escala 12/14/18"): terral preta, lateral com a metade direita preta, maral
    branca. A seta pequena (< 8 kt) passou de 10 para 12 px, porque a lateral de 10 px ficava
    quase toda preta e se confundia com o terral. Na Surf 14 dias não se aplica: as setas de
    lá são de swell;
  - altura dentro das barras (só em algumas); linha AGORA.
- Alerta de swell: etiqueta contornada "⚠ SWELL QUA 23" ao lado de AGORA (área marcada em
  verde pelo usuário). Só aparece quando há alerta (ver Alertas).
- Em aberto: com 2 alertas, a tela mostra só o primeiro. Falta confirmar com o usuário.

## Tela 2 — Surf 14 dias (`forecast_14d.bin`) · aprovada em 2026-12-15

**Aprovada de novo, em versão final, em 2026-12-15**, depois dos ajustes do alerta (pipe, só o dia)
e da nitidez ("essa tela está aprovada").

Imagem: [`telas/surf-14d.png`](telas/surf-14d.png).

- Topo: "★ Dom 27 melhor dia 0,6 m" e o número de dias que valem, com a frase "**dias que
  valem o surf**" ("dia que vale o surf" no singular). Não usar "valem a pena".
- Relógio e status no mesmo canto e posição da tela 1.
- Datas como cabeçalho de calendário ("Qua 16") acima de cada coluna. Duas versões anteriores
  foram recusadas ("a apresentação das datas está muito ruim").
- **Sábado e domingo dentro de uma moldura pontilhada.**
- Tempo do dia: ícone **sem preenchimento** (sol, nuvem, chuva, raio) com a **máxima dentro
  dele**. Os ícones cheios foram recusados ("muito carregados").
- Barras de altura máxima; dia que vale (nota ≥ 4) é a barra preta.
- Seta da direção do swell **em contorno, não preenchida**, com direção e período embaixo
  ("SSE 9s").
- **Sem linha de vento** cruzando as barras ("somente sobrecarregou a imagem"). Os campos
  `w`/`wt` continuam no JSON.
- Divisória entre a semana 1 e a semana de tendência (dias 8–14), com o rótulo TENDÊNCIA.
- ~~Alertas de swell ao lado de "TENDÊNCIA", depois de um "|", com ícone de alerta e
  "1,2–1,7 m 13s S · BOM".~~ Substituído abaixo.
- Alertas de swell **só na semana de tendência**, ao lado de "TENDÊNCIA". Não podem disputar
  espaço com "dias que valem o surf".
- **2026-12-15 · O alerta mostra só o dia:** "⚠ SWELL QUA 23" (com 2: "SWELL QUA 23 · SÁB 26").
  Altura, período e "BOM" saíram: a barra e a linha de swell do dia já mostram isso.
  Formato: `TENDÊNCIA | ⚠ SWELL Qua 23`. Testamos a etiqueta contornada da Surf hoje e o
  usuário a recusou: "melhor tirar o alerta da pill e manter o uso do pipe" (as maiúsculas de
  11 px e o contorno pareceram mais serrilhados).
- **2026-12-15 · Sem dia e hora da coleta** sob o nome, como na Surf hoje.
- **2026-12-15 · Seta de swell com contorno de 1,8 px.** Com 2 px ficou mais serrilhada (setas
  pequenas giradas sofrem no 1-bit); não engrossar.
- **2026-12-15 · Ícone de alerta próprio** (triângulo preto com "!" branco, desenhado na grade de
  pixels; 18×16 na tela 2, 14×13 na etiqueta da tela 1). O ícone do Phosphor perdia o "!".

## Tela 3 — Tempo (`weather.bin`) · aprovada em 2026-12-15

Imagem: [`telas/tempo.png`](telas/tempo.png).

- ~~**2026-12-15 · Manter o layout atual.**~~ Substituído pelas decisões abaixo.
- **2026-12-15 · Relógio e status como nas outras telas.** O canto superior direito (x=576..792,
  y=0..48) segue o padrão das telas de surf: relógio + data + Wi-Fi/sync/bateria, desenhados
  pelo firmware. Exige mudar `isClockScreen()` no firmware.
- **2026-12-15 · Sem "TEMPO · Ter 15/12 07:40"** sob o nome do pico.
- **2026-12-15 · Novo layout liberado:** o usuário pediu nova disposição das informações e
  propostas de layout para esta tela.
- **2026-12-15 · Tela em 3 partes: agora | próximas 24 h | semana** (pedido do usuário, a partir
  da proposta C). Recusadas antes: A (só 24 h) e B (agora + semana), e a D (24 h em cima,
  semana embaixo) ficou de lado.
- **2026-12-15 · Sem rótulos de seção** ("AGORA", "HOJE", "PRÓXIMOS 7 DIAS").
- **2026-12-15 · Semana na vertical:** 7 colunas estreitas (dia, ícone, barra mín–máx vertical
  numa escala comum, chuva %), não linhas horizontais.
- **2026-12-15 · As 24 h andam com o dia:** a janela começa no bloco de 3 h atual a cada
  carregamento (o `next24` já é assim; o pipeline publica de hora em hora). A virada do dia
  aparece no eixo com o nome do dia ("Qua") no lugar de "00h".
- **2026-12-15 · Informações novas na tela Tempo** (pedido do usuário): temperatura da água
  (`water_c`), rajada de vento, pressão atmosférica com tendência, UV máximo do dia com a hora
  do pico (no lugar do UV de agora), fase da lua e sensação térmica discreta junto da
  temperatura de agora. Pressão, UV máximo/hora do pico e sensação térmica precisam entrar no
  pipeline (Open-Meteo); a fase da lua é calculada localmente.
- **2026-12-15 · Nascer e pôr do sol no gráfico das 24 h** (sobre as bordas da faixa da noite),
  para liberar espaço na coluna da esquerda.
- **2026-12-15 · Fase da lua na semana:** só nos dias em que muda a fase principal (nova, quarto
  crescente, cheia, quarto minguante), com o desenho ao lado da data.
- **2026-12-15 · Sensação térmica:** só aparece quando difere 2° ou mais da temperatura; fica
  junto do °C, só com o termômetro e o valor (sem a palavra "sensação").
- **2026-12-15 · Coluna da esquerda:** a condição ("Nublado", "Ensolarado") vem acima da
  temperatura, que ficou maior; umidade só com o ícone da gota.
- **2026-12-15 · Lua:** a fase de hoje aparece no gráfico das 24 h, acima da faixa da noite; na
  semana, só os dias de mudança de fase.
- **2026-12-15 · Rajada só quando há rajada:** aparece se a rajada for ≥ 15 kt **e** ≥ 10 kt
  acima do vento médio (regra do METAR para reportar rajadas). Em teste.
- **2026-12-15 · Linha de vento no gráfico das 24 h** (variante V3 aprovada): faixa própria
  abaixo da temperatura, área sob a linha em pontilhado 25 %, setas de direção **sobre a linha**
  a cada 6 h. A noite deixou de ser pontilhada: só as linhas verticais no pôr e no nascer do sol.
  Recusadas: setas abaixo da linha (amontoado) e linha tracejada.
- **2026-12-15 · Seta preta = terral** também na tela Tempo. A direção precisa fazer sentido em
  relação à praia: seta branca = maral, meio preta = lateral (em teste).
- ~~**2026-12-15 · Bússola da praia no campo das 24 h**~~: testada (o gráfico perdeu ~45 px de
  largura) e descartada: "ficou melhor antes desta última alteração".
- **2026-12-15 · Bússola da praia no agora** (versão C8, mantida): no lugar da linha do vento,
  com N, linha da costa, mar pontilhado e a seta do vento de agora; ao lado "4 kt NO", o tipo
  (terral/lateral/maral) e a rajada quando houver. O gráfico das 24 h usa a largura toda.
- **2026-12-15 · Bússola conforme o tipo de vento** (não mais o lado do mar sempre pontilhado):
  maral = círculo todo branco e seta branca; terral = seta preta; lateral = a metade da bússola do
  lado de onde o vento vem (dividida pela perpendicular à praia) em pontilhado. A linha da costa
  fica sempre desenhada. Classificação por praia, com o `facing` de cada pico (Maluf 145°: terral
  de O a N; Quebra-Mar 190°: terral de NNO a NE). As setas do gráfico seguem a mesma regra.
- **2026-12-15 · Chuva das 24 h em faixa de tons** (aprovada, opção "a"): 8 blocos de 3 h,
  branco < 20 %, pontilhado 25 % de 20–49 %, 50 % de 50–79 %, preto ≥ 80 %; sem números (o pico
  fica na faixa do topo).
- **2026-12-15 · Seta de direção do vento no agora** (coluna da esquerda), no lugar do ícone de
  vento: aponta para onde o vento vai, igual às setas do gráfico.
- **2026-12-15 · Implementar e gravar** ("sim, implementa a tela Tempo e grava"): o layout
  C8 com as regras de bússola do C10 vai para o renderer, o firmware passa a desenhar o relógio
  também na tela Tempo e a placa é gravada. Na implementação, as setas de vento do gráfico
  ganharam um contorno branco de 2 px (a crítica viu que a seta das 18h era cortada pela
  linha do pôr do sol e que a seta branca sumia no pontilhado). Sem dado, cada item some
  (água, sensação, pressão) e a coluna vazia mostra "SEM DADOS".

## Alertas de swell (2026-12-15)

- Um swell é relevante quando a altura máxima é ≥ 1,0 m com período ≥ 8 s, ou a nota é
  ≥ 6,5. Horas relevantes a menos de 6 h uma da outra formam um evento, descrito pelo pico
  (de preferência com luz do dia).
- **Só os picos nos dias 8–14 viram alerta**, e todos eles: com 2 swells na semana de
  tendência, os 2 são alertados.
- O alerta aparece até o fim do dia 8. Quando o swell chega ao dia 7, o alerta some: "ele já
  foi avisado entre os dias 8 e 14".
- Um swell nos dias 1–7 nunca vira alerta. Se outro swell surgir nos dias 8–14, esse é
  alertado.
- A confiança fica limitada a BAIXA a partir de 7 dias.
- No JSON: `swell_alerts` (lista) e `swell_alert` (o primeiro, por compatibilidade).
