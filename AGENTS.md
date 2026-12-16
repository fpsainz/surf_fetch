# surf_fetch — instruções para agentes de IA

Lido automaticamente pelo Antigravity (`AGENTS.md`) e pelo Claude Code (via `CLAUDE.md`).
É a fonte única das regras do projeto: se uma regra mudar, mude aqui.

## O projeto em 1 minuto

Previsão de surf de picos de SP para um painel e-paper de mesa.

`surf_fetch.py` (GitHub Actions, de hora em hora) → Open-Meteo → motor `surf/quality.py` →
`forecast.json` → `surf/render_html.py` (HTML+SVG, Chromium headless, render 4× e limiar
1-bit) → arquivos `.bin` de 792×272 px no GitHub Pages
(`https://fpsainz.github.io/surf_fetch/<pico>/<tela>`) → firmware ESP32-S3 CrowPanel 5.79"
(`firmware/`, GxEPD2, só preto e branco) baixa `forecast.bin`, `forecast_14d.bin` e
`weather.bin`.

**O firmware não lê JSON.** Tudo o que aparece na tela é desenhado pelo Python, exceto o
canto do relógio e do status (ver "Contrato com o firmware").

Detalhes: `README.md` (pipeline, motor, telas), `firmware/README.md` (placa, Wi-Fi, botões),
`docs/decisoes.md` (o que o usuário já decidiu), `docs/telas/` (imagens aprovadas),
`docs/calibracao.md` (calibração com vídeos).

## Como trabalhar com o usuário (Fabio)

- **Responda em português do Brasil.** Os nomes no código e os comentários seguem o estilo de
  cada arquivo.
- **Leia `docs/decisoes.md` antes de mexer em tela, alerta, motor ou firmware.** O usuário não
  quer repetir diretrizes. Se uma ideia contradiz uma decisão registrada, diga isso e pergunte;
  não desfaça a decisão por conta própria.
- **Registre toda decisão nova no mesmo turno** em `docs/decisoes.md`: data, a decisão e o
  porquê, com as palavras do usuário quando ajudarem. Uma decisão é algo que o usuário aprovou,
  recusou ou definiu (layout, regra, critério, fluxo). Se a decisão muda uma tela, gere de
  novo as imagens de `docs/telas/` (ver "Telas").
- Mostre resultados com imagem sempre que a mudança for visual.

## Regras que não se negociam

1. **Segredos.** Nunca grave, comite, imprima nem mande para fora a senha ou o nome da rede
   Wi-Fi do usuário. O Wi-Fi é configurado no portal da própria placa (salvo na NVS).
   `firmware/src/secrets.h` é opcional, fica no `.gitignore` e nunca entra no git. Palavras
   do usuário: "Não quero expor minha rede wifi no repositorio da internet".
2. **Commit e push só quando o usuário pedir**, com essas palavras ou equivalentes ("faça o
   commit e o push na main"). O push vai direto para a `main`; não abra branch nem PR sem
   pedido. Aprovar uma mudança não é autorizar o commit. A mensagem do commit é em inglês,
   no estilo do `git log`.
3. **Pergunte antes de gravar o firmware na placa** (`pio run -t upload`) e antes de qualquer
   ação que saia da máquina.
4. **`spots.json`**: não mude os parâmetros dos picos (fatores de altura, janelas, ângulos)
   até haver 10–15 observações de vídeo em `observations/log.csv` e o usuário der o OK. Isso
   vale também para sugestões do `scripts/calibrate_sp.py`.
5. **Não apague o que o usuário criou** (vídeos, `observations/log.csv`, imagens aprovadas)
   sem pedir. Os vídeos em `observations/inbox/` ficam só na máquina e é ele quem apaga.

## Comandos

```bash
.venv/bin/python -m pytest -q                       # suíte inteira (precisa do Chromium do Playwright)
UPDATE_GOLDEN=1 .venv/bin/python -m pytest tests/test_render_html.py -k golden   # regrava as imagens de referência
.venv/bin/python surf_fetch.py --spot morro-do-maluf --render --size 792x272 -v   # roda local; saída em output/
.venv/bin/python .claude/skills/epaper-screens/scripts/preview.py /tmp/prev       # folha de prévia das telas
.venv/bin/python .claude/skills/epaper-screens/scripts/approved.py                # regrava docs/telas/
.venv/bin/python firmware/tools/make_gfx_fonts.py   # regera firmware/src/fonts_ui.h
.venv/bin/python firmware/tools/make_spots_list.py  # regera firmware/src/spots_list.h (picos do portal)
.venv/bin/python -m scripts.obs_match               # preenche pred_* e METAR no observations/log.csv
cd firmware && ~/.platformio/penv/bin/pio run       # compila o firmware
cd firmware && ~/.platformio/penv/bin/pio run -t upload   # grava (só com OK do usuário)
~/.platformio/penv/bin/pio device monitor -b 115200       # log serial (porta CH340, ex. /dev/ttyUSB0 ou 1)
```

## Telas (o produto)

Três telas de 792×272, 1-bit: **Surf hoje** (`forecast.bin`), **Surf 14 dias**
(`forecast_14d.bin`) e **Tempo** (`weather.bin`). As versões aprovadas estão em
`docs/telas/*.png`. Elas são a referência: compare qualquer mudança com elas.

Para qualquer trabalho de layout, siga a skill `epaper-screens`
(`.claude/skills/epaper-screens/SKILL.md`, também em `.agents/skills/`). Ela traz o briefing,
o design system, a rubrica de crítica e os scripts. O essencial:

- O usuário recusou 3 rodadas de propostas densas ("nenhuma está bonita"). Beleza vem de
  hierarquia, respiro e consistência. **Itere uma tela por vez, com mudanças pequenas a partir
  da versão aprovada**, e mostre no máximo 2 direções bem acabadas.
- **Toda prévia mostrada ao usuário passa por `firmware_overlay.overlay`** (relógio, data,
  Wi-Fi, sync e bateria desenhados como o firmware desenha). Prévia sem relógio parece defeito.
- Dados simulados ficam escritos na própria imagem.
- Nitidez: formas na grade de pixels (coordenadas inteiras), render 4× e limiar 165.
- Antes de mostrar, critique com a rubrica da skill. No Claude Code, peça também ao agente
  `epaper-design-critic`; no Antigravity, faça a crítica você mesmo com a rubrica de
  `.claude/agents/epaper-design-critic.md`.

### Contrato com o firmware

- `forecast.bin`, `forecast_14d.bin` e `weather.bin`: a área x=576..792, y=0..48 vem **branca**. O firmware
  desenha nela, preto no branco, com atualização parcial a cada minuto: o relógio (Barlow
  Condensed 34 px, dígitos tabulares) e, 10 px à direita, a data ("ter 15/12", Inter 12,
  alinhada à direita em x=776) e, abaixo dela, Wi-Fi · "sync HH:MM" · bateria.
- As fontes do firmware (`firmware/src/fonts_ui.h`) são geradas por
  `firmware/tools/make_gfx_fonts.py`, com a mesma rasterização das telas.
- Mudou a área ou as fontes? Atualize juntos: `surf/render_html.py`, `firmware/src/main.cpp`,
  `scripts/firmware_overlay.py` da skill, `references/design-system.md`, `firmware/README.md`
  e os testes de "área em branco".

## Motor e dados

- Nota de 0 a 10. O motor (`surf/quality.py::RATINGS`) usa FLAT < 2, RUIM < 4, REGULAR < 6,
  BOM < 8 e CLÁSSICO. As telas (`surf/render_html.py::level`) usam 4 níveis: RUIM < 4,
  REGULAR < 6, BOM < 8 e MUITO BOM.
- A melhor janela de hoje só aparece se a nota for ≥ 4 (`render_html.WINDOW_MIN`). Abaixo
  disso a tela mostra o próximo dia bom.
- Alertas de swell: só para picos nos dias 8–14 (`ALERT_MIN_DAYS = 7`), todos os que houver
  (`swell_alerts`; `swell_alert` é o primeiro, por compatibilidade). Regras completas em
  `docs/decisoes.md` e no README.
- O `forecast.json` é contrato com o site e com os testes (`tests/helpers.py::EXTRA_KEYS`).
  Campo novo exige o teste e a seção do README.

## Pronto é quando

1. `.venv/bin/python -m pytest -q` passa. Se a tela mudou de propósito, as imagens de
   referência foram regravadas e conferidas.
2. O README (e o `firmware/README.md`, se for o caso) descreve o comportamento novo.
3. As decisões do usuário estão em `docs/decisoes.md` e `docs/telas/` está atualizado.
4. Você mostrou ao usuário o resultado (imagem, quando for visual) e o que ficou pendente.
   Não diga que está no aparelho antes do push e da Action publicarem os `.bin`.
