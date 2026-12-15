# Sistema visual das telas

## O painel (medido, não suposto)

- CrowPanel 5.79" (GDEY0579T93, 2× SSD1683), **792×272, só preto e branco**. A GxEPD2 1.6.9
  não tem modo de 4 cinzas para este painel. Cinza = padrão de pontos (dither), só em áreas.
- O render é Chromium headless em 4x → média 4x4 → limiar fixo `THRESHOLD = 165` → 1-bit
  sem dither (`surf/render_html.py::to_1bit`). Curvas e números grandes saem lisos; ainda
  assim, alinhe barras e linhas ao grid de pixel (coordenadas inteiras) para bordas iguais.
- Refresh total ~2,2 s; parcial ~0,45 s (usado no relógio e no status).

## Tipografia (testada em 1-bit, dez/2026)

Instaladas em `fonts/` e servidas offline (`FONT_FILES`), declaradas em `templates/base.html`:

| Papel | Fonte | Tamanhos |
|---|---|---|
| Números herói, títulos curtos | **Barlow Condensed** 700/600 | 40–72 px (condensada: cabe mais número grande) |
| Texto, valores, rótulos | **Inter** 700/600 (400 só ≥ 16 px) | 12, 15, 18, 22 px |
| Tabular/mono (raro) | JetBrains Mono 700/500 | ≥ 12 px |

- Testadas e descartadas: Barlow (larga), Atkinson Hyperlegible (ok, mas sem ganho sobre Inter),
  IBM Plex Sans Condensed (boa, redundante), Oswald (pesada), Space Grotesk.
- **Abaixo de 12 px todas viram borrão no limiar.** Exceção: rótulo curto em CAIXA ALTA,
  Inter 700 11 px, `letter-spacing: .04em`.
- Barlow Condensed em texto pequeno (< 18 px) fica estreita demais: use só para números/títulos.
- Números sempre `font-variant-numeric: tabular-nums`.

Escala sugerida (múltiplos ~1,25): 12 · 15 · 18 · 22 · 28 (Inter) e 40 · 56 · 72 (Barlow Cond.).

## Grade e espaço

- Grade de 8 px; margem externa 12 px; gutter 16 px.
- Separadores: 1 px. Linhas de dado (curvas): 2–3 px. Contornos de destaque: 2 px.
- Um destaque por tela: bloco invertido (preto com texto branco) **ou** caixa de 2 px.
- Pontilhado 25 %/50 % (`<pattern>` 2×2 px) só em áreas grandes (sob curva de maré), nunca
  atrás de texto.

## Ícones

`templates/icons/` — Phosphor Icons 2.1.1 (MIT), estilos `-fill` e `-bold`, inseridos inline por
`render_html.icon(name, size, style)` (cor = `currentColor`, funciona em fundo preto).
Disponíveis: sun, cloud-sun, cloud, cloud-rain, cloud-lightning, cloud-fog, cloud-moon, moon,
moon-stars, wind, waves, thermometer, drop, sun-horizon, umbrella, navigation-arrow, wifi-high,
wifi-slash, battery-full/high/medium/low/warning, arrow-up, arrow-down, clock, star, warning,
compass. Para outro ícone: baixe de `unpkg.com/@phosphor-icons/core@2.1.1/assets/<estilo>/`.

- `fill` ≥ 20 px; `bold` ≥ 24 px. Testado: Phosphor e Tabler ficam nítidos; Weather Icons
  finos; **Meteocons line some no limiar** (não usar).
- O ícone de tempo atual da tela 3 (`wx_icon`) é desenhado à mão em SVG; pode migrar para
  Phosphor se ficar mais bonito — compare lado a lado.

## Imagens

- Foto pontilhada (Floyd–Steinberg ou Atkinson) de mar com pouco contraste vira textura
  ilegível: **não usar fotos do mar**.
- Funciona: ilustração vetorial de alto contraste — silhueta da costa do pico (dados OSM já
  usados para o `facing`, atribuição ODbL), seta do swell sobre a costa, desenho de onda,
  ícones grandes. Se usar imagem raster, prepare em 1-bit com Atkinson e contraste alto.

## Contrato com o firmware (não pintar por cima)

- `forecast.bin`, `forecast_14d.bin` e `weather.bin`: `x=576..792, y=0..48` fica **branco**; o firmware desenha em preto a hora
  (Barlow Condensed 34 px) e, à direita, data + Wi-Fi/sync/bateria (Inter 12 px), alinhados
  em x=776 (atualização parcial a cada minuto). Fontes em `firmware/src/fonts_ui.h`.
- Áreas parciais do SSD1683 precisam de x e largura múltiplos de 8.
- Mudar essas áreas exige mudar `firmware/src/main.cpp` (`CLOCK_*`), os testes
  `test_clock_slot_*`/`test_clock_corner_*` e os dois READMEs, e gravar o firmware.
