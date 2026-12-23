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

- **2026-12-16 · Watchdog na Cloudflare com GitHub App** ("pode seguir com o Worker usando
  GitHub App"). O `schedule` do GitHub perdeu ~90% das execuções nos primeiros dias. Um
  Worker (cron `3,18,33,48`) dispara o Update forecast quando o horário não foi publicado,
  reativa o workflow desativado por inatividade e avisa pelo ntfy (opcional). O agendamento
  do GitHub continua ativo como segunda via. GitHub App em vez de token pessoal porque a
  chave não vence e não pede manutenção. Código em `cloudflare/watchdog/`.
  O minuto do cron do GitHub (:15) não mudou: mudar para :12 foi só sugerido.
- **2026-12-17 · Coleta não espera limite de requisições** ("se melhor e deixa o codigo mais
  resileinte, faça"). Três execuções travaram até o limite de 15 min do job: o urllib3
  dormia o `Retry-After` de um HTTP 429 do Open-Meteo, sem teto e sem log. Agora um 429
  falha na hora e a execução para de chamar o Open-Meteo. Os picos mantêm o último dado
  publicado e o watchdog repete. O passo de coleta tem limite próprio de 5 min, para que o
  `finalize` sempre publique o que houver.
- **2026-12-17 · Vento do motor: ICON + ECMWF 9 km, corrigido pelo METAR** ("sim, crie
  essas regras"). APIs pagas (Stormglass, Windy, Meteoblue, Climatempo) foram avaliadas e
  não mostraram vantagem comprovada para Santos; o teste contra o METAR do SBST
  (15/11–17/12, 342 h) mostrou o ICON global e o ECMWF de 9 km como os melhores do
  Open-Meteo. Ficou:
  - vento, rajada e pressão: 50% `icon_global` + 50% `ecmwf_ifs` (antes 60% ECMWF 0,25° +
    40% GFS). Erro do vetor 4,7 → 4,1 kt. O tempo (céu, chuva, temperatura, UV) continua
    ECMWF + GFS, porque o UV só vem do GFS;
  - o METAR, além de substituir o vento do bloco atual, corrige as 3 h seguintes com o
    erro do modelo na hora da observação, reduzido a 70% por hora. Erro 1 h depois:
    3,2 kt;
  - toda segunda-feira o workflow `wind_skill.yml` refaz o teste e mostra a tabela no
    resumo da execução. Trocar modelos continua dependendo do usuário.
  As alturas de onda e os parâmetros de `spots.json` não mudaram.
- **2026-12-17 · Tempo coerente com a chuva** ("inconsistência dessa não é bom, devemos
  trabalhar melhor essas informações"). A tela Tempo mostrava "Garoa fraca" com 0% de
  chance: o ECMWF codificou garoa por 0,03 mm/h. Regras:
  - um código de chuva só fica se a chuva contar: com menos de 0,1 mm/h (1 mm no dia) e
    chance abaixo de 50%, ou com os modelos discordando e chance abaixo de 20%, vira o
    céu pela cobertura de nuvens;
  - no sentido contrário, um código seco com chuva provável (≥ 50%) e volume que conta
    pega o código de chuva do outro modelo (sexta 18/12: ECMWF "nublado, 0 mm" e GFS
    "pancadas, 31 mm", 95%);
  - de dia, o tempo presente do METAR (chuva, garoa, trovoada ou nuvens) decide o "agora".
  O layout das telas não mudou.
- **2026-12-17 · Fontes de onda: nada muda até o vídeo de 22/12** ("teste tudo e veja o que
  mais se aproxima da realidade"; "ok, atualize o que precisar"). O Waves e o Surfline
  preveem 0,6–0,9 m para o Maluf em terça 22/12; o motor, 0,3–0,4 m. Testes contra os 10
  vídeos: em mar pequeno todas as variações ficam a até 0,1 m entre si; nenhuma chega a
  0,9 m em 22/12. A nota do Waves segue o vento e não serve de comparação. A orientação do
  pico (145°) está certa. O motor, a mistura de ondas e o `spots.json` ficam como estão;
  candidatos para depois do vídeo: período do MFWAM tratado como médio (×1,25) e entrada
  de ondas tirada ao largo. Detalhes em `docs/calibracao.md`.
- **2026-12-20 · Correção do motor depois dos vídeos de 21/12 em diante** ("Vamos aguardar
  os videos de amanha e depois para corrigir o codigo então. Acho que não estamos prevendo
  as medidas de forma correta"). O Waves, o Surfline e o Surf Guru veem ondas em 21–22/12
  e um swell longo de S em 29–30/12 que o motor reduz à metade. Os vídeos de 15–20/12 (mar
  pequeno) ficaram do tamanho que o motor previu. O código muda com os vídeos dos dias de
  swell. Candidatos: não misturar trens de períodos muito diferentes, tratar o período do
  MFWAM como médio (×1,25) e tirar o swell longo ao largo (GFS). O usuário dispensou a
  revisão das linhas de 19–20/12 no `log.csv` ("pode seguir, não preciso revisar").
- **2026-12-22 · Período do MFWAM tratado como médio (×1,25)** ("sim, implemente a correção
  do período do MFWAM"). Os vídeos de 22/12 mostraram 0,5–0,8 m no Maluf; o motor publicou
  0,3–0,5 m e nota 2,5 o dia todo, porque leu o período médio do MFWAM (6,6 s) como período
  de pico (~8,7 s) e aplicou a perda de período curto a um swell organizado. No teste contra
  as 18 observações, a correção (variante B) zerou o viés sem piorar os dias de mar pequeno.
  Ficaram de fora, por ora: período de pico do ECMWF WAM (variante C, empatada, custa uma
  consulta a mais) e tirar o ×0,85 do setor frontal no `spots.json` (piorou a nota dos dias
  fracos). A escala da nota (piso de 2,5 nos dias flat) é um ajuste separado, ainda aberto.
- **2026-12-22 · Vídeo de outra câmera fora da calibração quando não mostra o Maluf.** O
  vídeo `21-12-26_06hs30min` (data corrigida pelo usuário; chegou como 22/12) ficou fora do
  `log.csv`: às 04h56 o Maluf estava flat e a câmera mostra outro trecho da praia.
- **2026-12-22 · FLAT é só mar sem ondas; rampa da nota até o mínimo** ("não marcar como
  FLAT nenhum dia surfável. Flat é quando o mar não tem ondas rampa de 0 a 2,5"). Mantém o
  limite do FLAT pela altura de 16/12 (metade do `min_surfable_m`, nota de 0 a 1,9). Da
  metade até o mínimo, o teto da nota sobe de 2,0 a 2,5 com a altura (antes era 2,5 fixo).
  Com altura acima do limite do flat, a nota nunca fica abaixo de 2,0 (`SUB_MIN_FLOOR`),
  mesmo com vento ou maré ruins: um dia surfável não aparece como FLAT. Recusadas as
  variantes que punham FLAT em dias pequenos mas surfáveis (F2, F3 em `docs/calibracao.md`).

## Firmware e aparelho

- **2026-12-15 · Sincronização.** A busca é às HH:25, com nova checagem às :40 e :55 se o Pages
  ainda não publicou (Last-Modified).
- **2026-12-15 · Troca automática das telas durante o dia** ("Gostaria de ocorresse de forma
  automática durante o dia"). Ajustada na mesma conversa:
  - **De 30 em 30 min por padrão**, com as opções 10, 20, 30 min e 1 h (15 min entrou em
    16/12) escolhidas no celular ("essas opções ... ser setada no wifi pelo celular").
  - **De dia, das 5h30 às 21h59**: Surf hoje → Surf 14 dias → Tempo, a partir das 5h30.
  - **À noite, das 22h às 5h30, fica a Surf hoje** ("Parar na Surf hoje do dia seguinte. pode
    ser das 22h até as 5h30"). O gráfico dela anda com a hora, então à noite ele já mostra a
    manhã seguinte. A tela não ganhou um modo "amanhã" à parte (leitura minha; confirmar se
    o usuário queria outra coisa).
  - Só as 3 telas do pico atual entram na rotação. O pico não muda sozinho.
  - **Botões como hoje, sem pausa**: cima/baixo trocam a tela, o clique curto troca o pico,
    o clique longo baixa a tela de novo. A rotação segue o relógio na próxima troca. A pausa
    de 1 h depois de um clique foi recusada.
- **2026-12-16 · Relógio e troca das telas com estimativa de bateria, escolhidos no celular**
  ("incluir as opções de 1 minuto, 5 minutos e sem relógio com a estimativa de duração de
  tempo da bateria, inclua essa opção de 5 em 5 min à noite ... com um botão on-off";
  "Fazer o mesmo quanto a troca de telas de 10, 15 e etc minutos").
  - Relógio no canto: a cada minuto (padrão), a cada 5 min ou sem relógio. Sem relógio, o
    canto fica com a data, o Wi-Fi com a hora da última atualização e a bateria, e a placa
    só acorda para trocar a tela e para baixar.
  - Chave liga/desliga "De 5 em 5 min à noite (22h às 5h30)", só com o relógio a cada minuto.
  - Troca das telas: 10, 15, 20, 30 min ou 1 h (padrão 30).
  - Cada opção mostra quanto a bateria duraria. O total aparece embaixo e é recalculado a cada
    escolha. Os tempos acordado foram medidos pelo log serial em 16/12/2026 (~1,1 s por minuto
    com atualização parcial; ~2,1 s de atualização completa). As correntes são estimadas: o
    cabo USB-serial não mede corrente. O consumo da placa dormindo é uma suposição (0,5 mA),
    em `firmware/src/battery_model.h`, até haver uma medição.
- **2026-12-15 · 2 picos escolhidos no celular, os dois sempre baixados** ("devemos poder
  escolher 2 picos pela conexão com o wifi, carregar sempre no aparelho os dois"). A página
  do portal ganhou o cartão "Painel": Pico 1, Pico 2 (entre os 30 do `spots.json`) e o
  intervalo da troca. Com uma rede já salva, dá para mudar só isso, sem digitar a senha. Em
  cada busca (HH:25), a placa confere as 6 telas (3 de cada pico) na mesma conexão.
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

- **2026-12-15 · Revisão de segurança do firmware** (pedido: "revise todo o código em busca de
  falhas, bugs ou vulnerabilidades"). O download passou a validar o HTTPS com o pacote de CAs
  do core, em vez de aceitar qualquer certificado; o log serial não mostra mais o nome da
  rede (regra dos segredos). Detalhes em `firmware/README.md`, "Rede de segurança".
- **2026-12-15 · Correções das duas revisões (Claude + Antigravity)**: "sim, aplica os lotes 1
  e 2". Lote 1 (firmware, sem mudança visual): BSSID nulo, gravação do Wi-Fi conferida na
  NVS, prazo renovado no clique longo, `parseHttpDate` sem negativos, Wi-Fi que cai na janela
  de cliques conta como falha, `/tmp.bin` apagado em falha, pinos corretos no README. Lote 2
  (Python): `tide_extremes` com série curta, maré da Surfline sem altura, `lead_h` da
  calibração (+336 h), `index.html` resiste a um `forecast.json` ruim, 3 tentativas no
  `pages.py restore`, canto do relógio em branco no render reserva (Pillow), spider sem
  `min`/`max`. Descartados por não se confirmarem: redes abertas, corrupção da flash pelo
  guarda, "AGORA" saindo da tela, data UTC no dia/noite, desligar redirecionamentos.
  **Em aberto (precisa do usuário):** "AMANHÃ" e melhor janela na Surf hoje depois do pôr
  do sol; linha de vento da tela Tempo com hora faltando; fixar as actions por hash.
- ~~**2026-12-15 · Coleta no Waves e no Surfline: uma vez, no máximo duas.**~~ Substituída
  abaixo ("devo ter me expressado de forma confusa"). Texto original: "a busca no waves e
  surfline deve ser feita 1 ou no máximo duas vezes para ajustar a previsão até termos o
  algorítimo mais próximo da realidade"; os dados "só usados quando coletados". → O workflow
  de calibração perdeu o agendamento semanal (só manual). Os pares coletados ficam
  versionados em `observations/referencias/pairs.csv`, e o relatório é refeito offline com
  `--report-only`. Um horário sem `min`/`max` é descartado, nunca vira 0.
- **2026-12-15 · Coleta semanal automática, uma por fonte, no horário em que a previsão está
  atualizada**: "não deve ocorrer de forma manual, tente descobrir quando os dados estão mais
  atualizados e reais nos dois serviços e agende ... 1 vez por semana em cada, em caso de
  falhas no Surfline ... agende 3 tentativas mais espaçadas no tempo até conseguir os dados".
  → Waves na quarta 20h40 (uma rodada 00Z por dia, já publicada à noite); Surfline na quinta
  20h40, mais 3 tentativas de 6 em 6 h se não vierem dados (marcador da semana no cache do
  Actions). A rodada lida do Waves fica no `status.json`.
- **2026-12-15 · Pares da calibração gravados no repositório por um job separado** ("Vale dar
  permissão a esse job? ... avalie e me de a melhor solução"). → O job `calibrate` continua
  só com leitura. Um segundo job, `persist`, é o único com `contents: write`. Ele não instala
  nada, roda só o `scripts/persist_pairs.py` (biblioteca padrão, valida cada linha e recusa o
  arquivo inteiro se uma estiver errada) e faz commit só de
  `observations/referencias/pairs.csv`. São ~100 linhas (~8 KB) por coleta, ~0,8 MB em dois
  anos. O relatório usa só as rodadas das últimas 8 semanas (`--since-days 56`), para não
  misturar com versões antigas dos modelos.
- **2026-12-15 · Maré com ajuste automático** ("um algorrítimo de previsão automática dentro
  histórico recente e dados futuros deve solucionar esta pendência"). Quando a fonte de maré
  traz menos de 2 extremos em 48 h, o modelo harmônico de Santos é ajustado à série que veio
  (atraso de até ±2 h e escala), e o `tide_source` vira `HARM_SANTOS_AJUSTE`. Sem pontos
  suficientes, fica o harmônico puro (`HARM_SANTOS`).
- **2026-12-15 · Actions fixadas pelo commit, com o Dependabot** ("siga então com sua
  recomendação se ela exige menos manutenção no código"). Cada `uses:` aponta para o hash
  do commit, com a versão num comentário. Copiar o código das actions para o repositório
  foi descartado: daria mais manutenção e mais risco. O Dependabot abre um PR por semana
  quando sai versão nova, e nada é aplicado sem o usuário.
- **2026-12-15 · Bateria crítica sem Wi-Fi** (pedido: "execute as melhorias"): com ≤ 2 %
  (~3,45 V) a placa não liga o rádio, para não reiniciar por brownout e parar o relógio.
  Ver `firmware/README.md`.

- **2026-12-16 · Configuração padrão do painel** ("vamos criar a configuração padrão, ela pode
  vir prédefinida com default na interface de configuração do wifi"): picos Quebra-Mar e Morro
  do Maluf, troca das telas a cada 30 min (5h30–21h59; à noite fica a Surf hoje), relógio a
  cada minuto de dia e **de 5 em 5 min à noite** (a chave agora vem ligada). O portal abre com
  esses valores. Vale para placas sem configuração salva pelo celular.
- **2026-12-16 · Bateria no canto: adiada até a solda** ("a bateria que eu comprei so tem 2
  fios ... melhor seguir somente com os novos padrões"). A placa não mede a bateria sem o
  divisor no IO9 nem sabe que está carregando sem um fio do CHRG do TP4054 a um GPIO. Já
  definido para quando houver a solda:
  - Com bateria ≤ 5 %: o relógio some; o canto mostra o ícone de bateria precisando de recarga,
    a data, o Wi-Fi e o "sync HH:MM". **As telas continuam trocando** a cada 30 min.
  - ~~Ícone de bateria (carregando ou fraca) no lugar do dia da semana ("qua"), acima do
    Wi-Fi.~~ Corrigido no mesmo dia, ver abaixo.
  - **Correção (2026-12-16, com imagem marcada pelo usuário):** a primeira versão "não ficou
    como deveria". No canto do firmware:
    - **O dia da semana ("ter") sai** da linha da data, para abrir espaço (marcado em verde),
      **só quando o ícone de bateria aparece** ("só quando o ícone da bateria aparecer"). Sem o
      ícone, a data fica como hoje ("ter 15/12").
    - **A bateria não aparece mais na linha de baixo**, depois do "sync HH:MM" (marcado em
      vermelho). Essa linha fica só com Wi-Fi e "sync HH:MM".
    - **A bateria vai para logo depois da data** ("15/12 ▭"), na mesma altura, na linha de cima.
  - **Gerar uma imagem simulada para aprovação antes de implementar** ("gere uma imagem
    simulando como fica a alteração para aprovanção antes de executar a alteração").

- **2026-12-16 · Tela com os 2 picos ao mesmo tempo: em aberto** ("depois voltamos nessa
  tela"). Proposta: duas faixas empilhadas (veredito, altura e melhor janela à esquerda; 16 h
  de ondas à direita, com a mesma escala e o mesmo eixo de horas). A versão em colunas lado a
  lado perdeu na crítica (barras espremidas, eixos separados, faixa de tempo repetindo a tela
  Tempo). Falta o usuário aprovar e decidir se entra como 4ª tela ou no lugar de outra.
  - **Atualização (2026-12-16):** os picos ficam **lado a lado** ("a divisão da tela deve
    ser na horizontal e não vertical"; confirmado: um à esquerda, outro à direita). Usar a
    proposta "inicialmente", mas "ela ainda deve ter seu layout refinado e melhorado".
  - **Requisitos (2026-12-16):** "não use barras para a altura das onda, use curvas, deve
    ser representado a intensidade dos ventos tambem"; "a tela deve manter os padrões já
    definidos nas outras telas". Mockups mostrados (aguardando escolha), todos com a mesma
    metade de cima (nome, veredito, altura, caixa da janela, swell), curva de 16 h com a
    mesma escala e o mesmo eixo nos dois lados, janela boa em preto sob a curva e altura só
    no pico. Muda só o vento: **A** setas por intensidade acima da curva, como na Surf hoje
    (preferida pela crítica); **B** linha de vento numa faixa própria, como na Tempo;
    **C** faixa de tons por hora, como a faixa de chuva da Tempo, com setas.
  - **Ajustes pedidos (2026-12-16):** "as setas devem estar acima do gráfico das ondas e
    elas poderiam seguir uma linha pontilhada, os gráficos das ondas ficaria melhor com as
    medidas registradas, tente incluir as oscilações das marés". → Linha pontilhada de vento
    acima das ondas (a altura da linha é a força), com as setas sobre ela a cada 3 h e o kt
    só no máximo. As setas ficaram em 9/11/13 px nesta tela para caber na faixa. Altura das
    ondas escrita a cada 3 h sobre a curva. Maré testada de 2 jeitos: atrás das ondas, como
    na Surf hoje (T1, descartada pela crítica: a maré se confunde com a curva das ondas
    quando o mar está pequeno), e numa faixa própria abaixo das ondas, só a linha e a hora
    da seca e da cheia (T2, mostrada ao usuário, aguardando aprovação).
  - ~~T2~~ **recusada (2026-12-16):** "a curva não representa muito bem variação, deve ter
    outra forma de informar a cheia e seca de forma mais simples ... que não carregue de
    mais a imagem"; "a linha do vento também não apresenta muita variação, ter a informação
    da máxima, não responde qual é a variação". → Maré sem curva, só ▲ cheia / ▼ seca com
    a hora. Vento com o kt a cada 3 h ("kt" só no primeiro). Nova rodada de 3 variações:
    **V1** setas por força e kt embaixo, maré numa linha sob as horas (no ponto da hora);
    **V2** linha pontilhada de vento, maré no cabeçalho (os 2 próximos extremos), swell na
    linha do veredito; **V3** linha pontilhada de vento e maré sob as horas. Aguardando
    escolha. Uma versão com a maré em linhas verticais no gráfico foi descartada pela
    crítica (sujava o gráfico).
  - **V3 escolhida como base, com ajustes (2026-12-16), só para esta tela** ("Essas
    alterações são somente para essa tela! não carregue as alterações definidas aqui para
    as outras telas"): sai a caixa da melhor janela / próximo bom; o swell (direção e
    período) sobe para a linha do veredito, alinhado à direita; o espaço vai para o gráfico
    das ondas, e a altura passa a ser escrita **dentro da curva** ("a altura das ondas não
    poderia estar dentro da curva?"). Quando a onda é baixa demais para caber o número, ele
    fica acima da linha. Testadas: V3a (área branca sob a curva) e V3b (área pontilhada,
    números em etiquetas brancas). Aguardando escolha.
  - **Ajustes (2026-12-17), só nesta tela:** a linha de maré com as 3 horas "fica com
    muitos números amontoados" → a maré vira só ▲ (cheia) / ▼ (seca) sobre o eixo das horas,
    na hora exata, sem o horário escrito. O swell fica **alinhado pela base** com o veredito
    e a altura, não centralizado. As setas "dão rápida leitura ... contudo parecem estar
    carregando muito a tela" → testadas X (setas a cada 3 h, menores) e Y (setas a cada
    6 h no tamanho normal, pontos nas outras horas), as duas a partir da V3b. Aguardando
    escolha.
  - **Escolhas do usuário (2026-12-17), só nesta tela:** área **branca** sob a curva com a
    altura dentro (V3a); maré só com ▲/▼ no eixo, sem horário; swell alinhado pela base com
    o veredito ("ficou bom"); setas **menores a cada 3 h** (X: "funciona bem"). O kt fica
    **logo abaixo de cada seta, acompanhando a linha**: o kt numa linha fixa, desalinhado
    das setas, foi recusado ("não ficou bom, antes estava melhor"). Versão Z (junção dessas
    escolhas) mostrada, aguardando aprovação.
  - **Ajustes na Z (2026-12-17):** o ▲/▼ da maré volta a ficar **acima do eixo, sem
    cortar a linha** ("estava melhor quando as setas não cortavam a linha do eixo"). Tamanho
    das setas em teste ("teste com essa variável, e teste variando o tamanho das setas de
    acordo com a intensidade dos ventos"): Z1 com 3 tamanhos e mínimo maior (10/12/14 px),
    Z2 com tamanho contínuo pela força (8 px com 0 kt até 16 px com 25 kt). **Escolhida a
    Z1** ("Z1 ficou melhor"). Antes de implementar, o usuário pediu sugestões de melhoria e
    de informações que podem entrar.
  - **Pedidos sobre as sugestões (2026-12-17), só nesta tela:**
    - **Gráfico só com sol** ("pode mostrar somente no horário de sol (nascer e pôr).
      Depois do pôr do sol começar a mostrar o próximo dia"): vai da hora cheia antes do
      nascer à hora cheia depois do pôr. Depois do pôr do sol mostra o dia seguinte, com o
      nome do dia ("Qui") no começo do eixo. Na implementação, o pipeline precisa publicar
      as horas de sol do dia seguinte inteiro (o `day` de hoje cobre só 16 h).
    - **Referência de altura** no gráfico: linhas de 1 px a cada 0,5 m, com "0,5 · 1 m ·
      1,5" à esquerda do gráfico. A área branca da onda cobre as linhas sob a curva.
    - **Confiança** (CONF ●●●) sob o nome, como na Surf hoje. O usuário perguntou por que
      3 níveis e não 5 (explicação dada na conversa: são só 2 modelos, ECMWF e GFS, e 4
      critérios de divergência; 5 níveis seriam precisão falsa).
    - **Força do swell** ("FORÇA FRACA/MÉDIA/FORTE/PESADA", `power_label`) acima de
      direção e período.
    - Testes feitos: dia, noite (dia seguinte), limites (CLÁSSICO 2,0 m, nomes longos, 4
      marés, vento faltando) e o mesmo pico nos dois lados.
    - ~~Referência de altura~~ **retirada** ("ficou ruim, pode retirar").
    - À noite, o nome do dia seguinte ("Qui") toma o lugar do primeiro rótulo de hora, como
      a meia-noite na Surf hoje.
  - **Faixa do topo (2026-12-17):** a linha que separa os picos "não deve ultrapassar o
    campo que usávamos para temperatura e índice UV nas outras telas" → ela começa abaixo
    da faixa do relógio (y=56), alinhada em x com a barra da faixa (x=404). O usuário
    perguntou se dá para manter a temperatura e o UV: mockup com a faixa igual à da Surf
    hoje (mesma posição, tempo do Pico 1), e os nomes descem para cada metade. Testados o
    nome em 20 px (A) e o nome como rótulo em caixa alta, como o "AGORA · 06-09h" da Surf
    hoje (B, preferida pela crítica). Aguardando escolha.
- **2026-12-17 · Portal: o mesmo pico não pode ser escolhido duas vezes** ("Implemente
  isso"). Cada lista desativa no celular o pico escolhido na outra; o `/save` já recusava os
  dois iguais e continua recusando. Gravado na placa em 2026-12-17 ("sim, grava o firmware
  na placa").

- **2026-12-16 · Botão MENU (proposta, aguardando aprovação das imagens):** clique abre a
  lista dos 30 picos no próprio aparelho (o rotativo move o cursor, o clique escolhe, o EXIT
  cancela; o pico escolhido substitui o da tela atual); segurar 2 s abre a tela de 2 picos.
  Pergunta do usuário: "Selecionar o pico pela tela do device é possível? Dá para usar esse
  botão para isso?"

- **2026-12-16 · Telas com a escala do motor: FLAT, RUIM, REGULAR, BOM, CLÁSSICO** ("use a
  escala do motor"). Antes o aparelho usava 4 níveis (RUIM, REGULAR, BOM, MUITO BOM). Os
  limites não mudaram (< 2, < 4, < 6, < 8, ≥ 8). Pesquisa antes da escolha: no Brasil, a escala
  fixa mais vista é RUIM/REGULAR/BOM (surfreport.com.br, com intermediários como "regular
  para bom"); FLAT e CLÁSSICO aparecem nos boletins (Waves, Surfguru) e são do dialeto do
  surf. Opções recusadas: FLAT/FRACO/SURFÁVEL/BOM/CLÁSSICO e um 6º nível ÉPICO. A caixa
  "★ Melhor … · CLÁSSICO" usa 14 px para não encostar no gráfico.

- **2026-12-16 · FLAT pela altura** ("sim, corrija o FLAT pela altura agora"). Antes, mesmo
  com 5 cm de onda, terral e maré ideal davam nota 2,2–2,5 (RUIM): FLAT só saía com vento ou
  maré ruins. Agora, abaixo da **metade do `min_surfable_m`** do pico (0,20 m no Quebra-Mar,
  ~0,22 m no Maluf) a nota vai de 0 a 1,9, proporcional à altura, qualquer que seja o vento
  ou a maré (`quality.FLAT_FRACTION`, `FLAT_CAP`). Entre a metade e o mínimo continua o
  limite de 2,5 (RUIM).
  - **Ficam para a calibração** (com as 10–15 observações): CLÁSSICO com período curto
    (1,6 m, 7 s, terral e maré ideal dão 8,1) e BOM com maral (1,6 m, 13 s, maral de 12 kt
    dão 6,4). Ideias: período mínimo de ~10 s para CLÁSSICO e penalidade maior do maral.

- **2026-12-16 · Respostas à análise do projeto:**
  - **Memória da placa:** sem cartão micro-SD. As gravações na memória interna ficam muito
    abaixo do limite de desgaste ("não vai dar problema enquanto eu estiver usando").
  - **Dependabot para pacotes Python: não.** "O risco de segurança é baixo e a vantagem
    também é baixa, sendo assim manter como está."
  - **Arquivos `.bmp` removidos** ("acredito que deixar a execução mais rápida seja
    melhor"). Nada usava esses arquivos. Se outra tela e-ink precisar, dá para gerá-los do
    `.png`. Não havia risco de cota: o Open-Meteo conta locais, não imagens.
  - **Calibração com histórico longo:** depois das 15 observações, registrar as variações
    entre o previsto e o visto e ajustar a estatística delas para a previsão refletir a
    realidade. Plano em `calibracao.md`.
  - **Orientação dos 4 picos estimados medida** ("faça essa orientação"; OK do usuário para
    mexer só no `facing` deles em `spots.json`): Astúrias 150→95°, Camburi 185→175°,
    Boiçucanga 190→205°, Paúba 200→243°, pelo eixo da faixa de areia no OSM. A atenuação
    do swell foi recentrada no mesmo molde dos outros picos.
  - **Diagnóstico da placa no portal** ("parece ser uma boa melhoria"). Sem o divisor no
    IO9, a linha da bateria não aparece ("não precisa dessa linha").
  - **Ferramentas de vídeo** corrigidas. O processo continua: rodar e depois o usuário
    apaga o vídeo.
  - Linhas duplicadas do histórico: a mais recente de cada pico e hora fica, e as antigas
    são apagadas na próxima publicação.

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
- **2026-12-15 · Tema claro (fundo branco, desenho preto) nas 3 telas**: "mantém o tema
  claro". Num e-paper, o tema escuro não economiza bateria: a imagem parada não gasta
  energia, o refresh custa o mesmo com qualquer imagem, e o consumo vem do ESP32 e do Wi-Fi.
  O fundo branco também se lê melhor e deixa menos fantasma no refresh parcial. (A dúvida
  surgiu de uma prévia do `.bin` aberta sem inverter os bits: no `.bin`, bit 1 = preto.)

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
  MUITO BOM; desde 16/12/2026, a escala do motor: FLAT, RUIM, REGULAR, BOM, CLÁSSICO), depois a altura de agora (faixa em m).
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
  - altura dentro das barras (só em algumas); linha vertical no agora.
  - **2026-12-15 · O gráfico anda com a hora** ("simplesmente colocar a linha no gráfico de
    quando está sendo feita a leitura e o gráfico a cada atualização do aparelho, avançar com
    a previsão"): começa no bloco de 3 h atual e mostra 16 h. À noite entra o dia seguinte; a
    meia-noite aparece no eixo com o nome do dia. A melhor janela de amanhã é marcada quando
    tem nota ≥ 4. O layout é o mesmo.
  - **2026-12-15 · Só a linha, sem o rótulo "AGORA"** ("Somente a linha é suficiente").
  - **2026-12-15 · Rótulo de seca/cheia acima do ponto** quando cobriria a altura escrita
    numa barra ("relocar o dado, colocando ele acima ao invés de em baixo da linha").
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
- **2026-12-15 · Vento com hora faltando: proposta 1.** A linha é cortada onde falta dado, e
  uma hora isolada vira um ponto. Não há interpolação, para não inventar vento.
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
