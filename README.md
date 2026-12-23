# surf_fetch

Coletor leve de previsão de ondas para um display **e-paper controlado por ESP32**,
hoje o **CrowPanel 5.79" (792x272, ESP32-S3)**.
Ele roda no GitHub Actions (sem servidor próprio), cruza vários modelos e fontes, calcula
a qualidade do surf, publica um `forecast.json` de ~5 KB por pico (4 blocos de 3 h,
marés, clima com umidade e UV, alerta de swell, panorama de 14 dias e as séries de 24 h dos
gráficos) e já gera **três telas** 1-bit prontas para o display: **Surf hoje**,
**Surf 14 dias** e **Tempo**.

```
GitHub Actions (1h de dia / 3h de madrugada)
  └─> surf_fetch.py --all --provider openmeteo --render --size 792x272
        Open-Meteo MFWAM+WW3 / ECMWF+ICON ───┐
        METAR SBST (vento ao vivo, ≤90 min) ─┼─> quality ─> output/<pico>/forecast.json (~4 KB)
        Maré harmônica Santos (FEMAR) ───────┤                              forecast.bin, forecast_14d.bin, weather.bin (26 928 B cada)
        (Surfline só manual, via CLI) ·······┘                              forecast.png, forecast_14d.png, weather.png (para ver no navegador)
  └─> status.json + history/forecasts_AAAA-MM.jsonl
  └─> GitHub Pages ──HTTP──> ESP32 (deep sleep)
```

## Rodando localmente

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m playwright install --only-shell chromium   # motor HTML das telas 792x272

.venv/bin/python surf_fetch.py --all --render -v     # todos os picos do spots.json
.venv/bin/python surf_fetch.py --spot morro-do-maluf --render -v
.venv/bin/python surf_fetch.py --spot "Itamambuca"   # nome fora do spots.json: busca no Surfline
.venv/bin/python surf_fetch.py --spot-id <24-chars>  # ID direto (reaproveita a config se o ID estiver no spots.json)
.venv/bin/python surf_fetch.py --provider openmeteo  # força o fallback
.venv/bin/python surf_fetch.py --render                 # também gera PNG/BMP/BIN (792x272, motor HTML)
.venv/bin/python surf_fetch.py --render --save-html     # ...e o .html de cada tela, para ajustar o CSS
.venv/bin/python surf_fetch.py --render --engine pillow # 792x272 desenhado pelo Pillow (sem navegador)
.venv/bin/python surf_fetch.py --render --size 400x300   # layout clássico para outros painéis (Pillow)

.venv/bin/python -m pytest -q                        # testes (offline, usam fixtures)
```

As versões em `requirements.txt` são fixadas (`==`) porque o teste de regressão visual
compara o hash do `.bin` e depende do Pillow exato. As fontes DejaVu vão junto no repo,
em `fonts/` (licença em `fonts/LICENSE-DejaVu.txt`), então o frame sai idêntico em
qualquer máquina. Mudou o layout de propósito ou atualizou o Pillow? Regere o golden e
confira as imagens `tests/fixtures/golden_*.png` antes de commitar:

```bash
UPDATE_GOLDEN=1 .venv/bin/python -m pytest -q tests/test_render_regression.py
```

O motor HTML tem golden próprio, com tolerância de 0,5% dos pixels, porque o
antialiasing do texto pode variar um pouco entre máquinas:

```bash
UPDATE_GOLDEN=1 .venv/bin/python -m pytest -q tests/test_render_html.py   # tests/fixtures/html/*.png
```

Cada pico grava em `output/<chave>/` (`forecast.json`, `.png`, `.bin`).
`--out` muda o caminho do JSON quando se roda um pico só.

Códigos de saída: `0` = ok, `1` = algum pico ficou sem nenhum provedor (o `forecast.json`
anterior desse pico **não** é sobrescrito, então o ESP32 continua com o último dado válido).

### Configurando picos — `spots.json` (perfil oceanográfico)

```json
"quebra-mar": {
  "name": "Quebra-Mar", "surfline_spot_id": "5842041f4e65fad6a7708efa",
  "lat": -23.972, "lon": -46.351, "tz": "America/Sao_Paulo",
  "facing": 190, "tide_datum_offset": 0.8, "min_surfable_m": 0.4,
  "directional_attenuation": [[170, 225, 0.85], [130, 169, 0.60], [70, 129, 0.35]],
  "attenuation_default": 0.25,
  "ideal_tide": {"min_m": 0.2, "max_m": 1.0, "preferred_trend": "RISING"}
}
```

| campo | significado |
|---|---|
| `surfline_spot_id` | `spotId` de 24 caracteres. Com ele o coletor chama `wave`/`wind`/`tides`/`conditions` direto, sem `/search/site` (a chave antiga `surfline_id` ainda é aceita) |
| `facing` | para onde a praia "olha" (graus, rumo ao mar). Vento vindo do mar (±45°) é `Onshore`, da terra (±45°) é `Offshore`, e o resto é `Cross-shore` |
| `min_surfable_m` | abaixo dessa altura efetiva a nota fica limitada a uma rampa de 2.0 a 2.5 (RUIM), mesmo com terral perfeito; abaixo da metade dela é `FLAT` (nota de 0 a 1.9, proporcional à altura); acima da metade a nota nunca fica abaixo de 2.0 |
| `directional_attenuation` | setores `[min°, max°, fator]` da direção do swell (de onde vem). Limites inclusivos em graus inteiros (a direção é arredondada); vale o primeiro que casar; `min > max` atravessa o norte (ex.: `[340, 20, f]`) |
| `attenuation_default` | fator para qualquer ângulo fora dos setores |
| `ideal_tide` | faixa de maré boa (`min_m`/`max_m`, no datum já corrigido) e tendência preferida `RISING`/`FALLING`/`ANY` |
| `tide_model` | `santos_harmonic` usa a maré harmônica de Santos; sem o campo, vale a curva do provider |
| `tide_z0_m` | *(opcional)* nível médio sobre o zero da DHN no modelo harmônico (padrão 0.77) |
| `tide_datum_offset` | metros somados à maré do Open-Meteo (nível médio) para aproximar o Zero Hidrográfico, usado quando o harmônico está desligado |
| `metar` / `metar_max_age_min` | estação METAR cujo vento substitui o do bloco atual (e corrige as 3 h seguintes) e cujo tempo presente decide o céu de agora, se a observação tiver até N minutos (padrão 90) |
| `swell_attenuation` | *(legado)* fator único, usado quando não há setores |
| `history` | *(opcional)* `true` = o pico ganha uma linha por execução no histórico do Pages; só os calibrados com observações |
| `region` | grupo do pico (`Baixada e Guarujá`, `Litoral Sul`, `Bertioga e São Sebastião`, `Ubatuba`), usado no `index.html` e no `spots_index.json` |
| `height_factor` | *(padrão 1.0)* multiplica a altura de arrebentação calculada pelo motor, para o ajuste fino por pico depois da calibração |
| `_nota` | por que algum valor do pico é estimado (ignorado pelo código) |

Atenuação, `height_factor` e `tide_datum_offset` valem **só** para dados do Open-Meteo. A
altura de arrebentação do Surfline já é medida no pico e passa sem alteração.

#### Catálogo do litoral de SP (30 picos)

| região | picos |
|---|---|
| Baixada e Guarujá | Quebra-Mar, Morro do Maluf, Itararé, Tombo, Astúrias, Pitangueiras, Enseada, Pernambuco |
| Litoral Sul | Guaraú, Praia dos Sonhos, Cibratel, Mongaguá, Canto do Forte |
| Bertioga e São Sebastião | Riviera de São Lourenço, Boraceia, Juquehy, Barra do Sahy, Baleia, Camburi, Boiçucanga, Maresias, Paúba, Guaecá |
| Ubatuba | Maranduba, Sapê, Toninhas, Praia Grande, Itamambuca, Vermelha do Norte, Félix |

Quebra-Mar e Morro do Maluf continuam com o perfil calibrado à mão. Os outros 28 foram
montados assim (2026-12-15):

- **Posição:** a do pico no Waves, levada a ~150 m da linha de costa do OpenStreetMap mais
  próxima. Boiçucanga não existe no Waves e veio do OSM.
- **`facing`:** perpendicular à linha de costa do OSM (±400 m), apontando para o mar.
  Onde a costa em volta é de costão e o cálculo fica instável (Astúrias, Camburi,
  Boiçucanga, Paúba), o valor foi estimado e o motivo está em `_nota`: **confira no mapa**.
- **Atenuação:** um modelo genérico em volta do `facing` (±30°: 0,85, ±60°: 0,6,
  ±90°: 0,35, resto 0,2), com `min_surfable_m` 0,4 e `height_factor` 1,0. A diferença de
  exposição entre picos fica para a calibração (`scripts/calibrate_sp.py`).
- **Maré:** harmônica de Santos na Baixada, no Guarujá e no Litoral Sul. Mais ao norte,
  curva do Open-Meteo + 0,7 m (estimativa do zero hidrográfico).
- **METAR SBST** só nos picos a até ~15 km da estação.

## Motor de qualidade (`surf/quality.py`)

Calculado hora a hora e agregado em blocos de 3 h. Todas as constantes ficam no topo do
módulo para calibrar sem mexer na lógica.

1. **Swell dominante.** O Open-Meteo rotula primário/secundário pela altura *em mar
   aberto*, e no litoral de SP os rótulos trocam a cada poucas horas entre um swell S de
   ~8 s e uma ondulação ESE de ~4 s. Por isso o motor reordena os dois pela **energia
   efetiva no pico** (H_ef² × T, já com atenuação). "Primário" é o que de fato chega na bancada.
2. **Altura efetiva:**
   `H_i,ef = H_i × atenuação(dir_i) × (1 + max(0, (T_i − 10) × 0.03)) × f(T_i)`;
   `H = √(H1,ef² + H2,ef²) + 0.3 × H_vaga × f(T_vaga)`.
   - **Perda por período curto, `f(T)`:** mar de vento e swell curto (< 8 s) perdem
     muita energia na plataforma rasa de Santos/Guarujá e refratam mal para dentro da
     baía. `f = 0.45` até 5 s, subindo em curva suave (*smoothstep*) até `1.0` em 10 s:
     6 s ≈ 0.51, 7 s ≈ 0.64, 8 s ≈ 0.81, 9 s ≈ 0.94. Vale para **todos os trens**,
     porque o modelo costuma rotular um mar de frente fria de 6 s como "swell". `T` é o
     período de pico: o período médio dos swells do MFWAM entra ×1,25 (ver "Combinação
     das ondas" no provedor Open-Meteo).
   - **Caso que motivou:** quinta 17/12 no Maluf, vaga SSE de 6.5 s. O motor dava 1.2 m,
     contra 0.3–0.6 m do Surfline e 0.4–0.5 m do Waves. Agora dá 0.4–0.6 m. As duas
     observações de 14/12 também ficaram mais perto: 0.40–0.59 m às 05h (observado
     0.3–0.6) e 0.34–0.51 m às 12h–13h (observado 0.4–0.6); antes eram 0.51–0.76 e
     0.47–0.71.
   - **Faixa exibida:** `surf_min = 0.8H`, `surf_max = H × (1 + 0.2 × f(T))`. Com
     período curto o topo da faixa encolhe, porque mar mexido não tem séries maiores;
     swell organizado (≥ 10 s) mantém `1.2H`.
   - Constantes `PERIOD_LOSS_RANGE` e `PERIOD_LOSS_MIN` em `quality.py`.
3. **Energia (`energy_kj`):** fluxo de energia em águas profundas, `0.49 × H² × T`, em
   kJ por segundo por metro de crista (= kW/m). Rótulos: `FRACA` < 2, `MÉDIA` < 8,
   `FORTE` < 20, senão `PESADA`.
4. **Limpeza (`cleanliness`, 0–100):** começa em 90.
   - Vaga local/swell acima de 0.3 tira até −40.
   - Mar cruzado (2º swell ≥ 50% do 1º, ≥ 0.15 m, a mais de 45° de diferença) tira até −25.
   - Terral até 16 kt dá +10; acima disso, penalidade.
   - Maral acima de 8 kt tira de −30 a −60; vento lateral acima de 5 kt também penaliza.
   - Rajada acima de 22 kt tira −25.
5. **Nota (`score`, 0–10):**
   `10 × (0.40·tamanho + 0.35·(período+energia) + 0.25·maré) × (0.35 + 0.65·limpeza)`.
   A limpeza multiplica a nota, então mar mexido derruba qualquer ondulação. Abaixo da
   metade de `min_surfable_m` o mar é **FLAT** pela altura, qualquer que seja o vento ou a
   maré (nota de 0 a 1.9, proporcional à altura; `FLAT_FRACTION`, `FLAT_CAP`). Da metade
   até o mínimo, o teto sobe em rampa de 2.0 a 2.5 com a altura (`SUB_MIN_FLOOR`,
   `SUB_MIN_CAP`). **FLAT é só mar sem ondas** (decisão de 22/12/2026): com altura acima
   do limite do flat a nota nunca fica abaixo de 2.0, por pior que seja o vento ou a maré,
   e nenhum dia surfável aparece como FLAT. Rótulos: `FLAT` < 2, `RUIM` < 4,
   `REGULAR` < 6, `BOM` < 8, `CLÁSSICO`.
6. **Maré:** interpolação na série horária. Tendência `ENCHENDO`/`VAZANDO`/`PARADA`
   (|Δ| < 4 cm/h). Dentro de `ideal_tide` vale 1.0, caindo linearmente até 0 a 50 cm fora
   da faixa. Tendência contrária à preferida multiplica por 0.8; maré parada, por 0.9.
7. **Melhores horários:** só horas com luz, de hoje (só horas ainda por vir) e de amanhã.
   A janela vem do nascer e do pôr do sol calculados para a lat/lon de cada pico
   (`surf/sun.py`, equação da NOAA, diferença de ~1 min para a biblioteca `astral`),
   com 20 min de crepúsculo civil antes e depois. Uma hora conta se tiver pelo menos
   30 min dentro dessa janela: em dezembro vai de 05h a 18h e em junho de 06h a 17h.
   Sem coordenadas, vale o antigo intervalo fixo de 06h a 18h.
   O motor parte da hora de maior nota e cresce para os lados enquanto os vizinhos
   estiverem a até 1 ponto dela, com no máximo 4 h. Diagnóstico gerado a partir da hora
   de pico, ex.: `Swell SSE 8s • Lateral 2kt • Maré enchendo`.
8. **Panorama de 14 dias (`daily_forecast`):** uma entrada por dia, a partir de hoje.
   - **Clima:** temperatura mín/máx, condição, probabilidade de chuva, UV máximo e umidade
     média, do resumo diário do Open-Meteo (ECMWF 9 km 60% / GFS 40%; o vento do dia, de
     ECMWF + ICON). O código de tempo vem do ECMWF, porque código não se tira média, mas
     tem de **concordar com a chuva** (`openmeteo.coherent_code`, ver "Coerência do céu").
     O **UV vem só do GFS**, porque o ECMWF devolve nulos em Santos (12/2026).
   - **UV (`uv_label`):** faixas da OMS: 0–2 `BAIXO`, 3–5 `MOD`, 6–7 `ALTO`,
     8–10 `M.ALTO`, 11+ `EXTR`.
   - **Onda:** do dia, só horas com luz. `surf_max` é a maior altura efetiva; `period`,
     `swell_card` e `best_score` vêm da hora de maior nota.
   - **Rótulo do tempo:** `SOL`, `NUBL` ou `CHUVA` (`LIMPO` no lugar de `SOL` à noite,
     só no `weather_now`). O código diário do Open-Meteo é o **mais severo do dia**:
     uma pancada isolada de verão já vira código de chuva. Por isso, com probabilidade
     abaixo de 50% o dia fica `NUBL`. No verão de Santos os modelos dão ≥ 60% quase todo
     dia, então `CHUVA` predomina. `storm: true` marca trovoada (código ≥ 95) e só muda o
     ícone na tela.
   - **Horizonte:** em Santos o MFWAM vai até ~10 dias e o GFS-Wave cobre os 14. No fim
     da janela o dado é **só do modelo americano**. Se algum dia ficar sem modelo de
     onda, os campos de onda vêm `null` e se preenchem sozinhos conforme os dias avançam.
9. **Alertas de swell (`swell_alerts`):** varre toda a série atrás dos swells relevantes
   **da semana de tendência** (dias 8 a 14; hoje é o dia 1).
   - **Hora relevante:** nota ≥ 6.5, ou `surf_max` ≥ 1.0 m **com período ≥ 8 s**. O piso
     de período evita alarme falso com mar de vento de frente fria: no Maluf, em 17/12, o
     modelo dá 0.8–1.2 m com 5–6 s, e isso não é swell. Para a regra literal, só de
     altura, basta `ALERT_MIN_PERIOD_S = 0` em `quality.py`.
   - **Evento:** horas relevantes a menos de 6 h uma da outra formam um evento só,
     descrito pelo **pico** (a maior nota, desempate pela energia, de preferência em hora
     com luz).
   - **Só dias 8 a 14** (decisão do usuário, 12/2026): o alerta avisa com antecedência.
     Um swell com pico nos dias 1–7 nunca vira alerta, e o alerta de um swell vale até o
     fim do dia 8; quando ele chega ao dia 7, some. **Todos** os swells da semana de
     tendência entram na lista, em ordem.
   - **Confiança:** a da hora de pico, limitada pela antecedência; a 7 dias ou mais, no
     máximo `BAIXA`.
   - `swell_alert` continua no JSON com o primeiro da lista (ou `null`), para quem lê um
     alerta só (renderer Pillow, página web).

## Formato do `forecast.json` (schema `v: 5`, ~4,9 KB, limite testado < 5,5 KB)

```json
{
  "v": 5, "spot": "Morro do Maluf", "source": "open-meteo",
  "updated": "2026-12-15T07:40:00-03:00", "updated_ts": 1797331200, "tz": "America/Sao_Paulo",
  "blocks": [
    {"time": "06:00", "ts": 1797325200, "h_min": 0.4, "h_max": 0.7, "period": 7,
     "swell_dir": 160, "swell_card": "SSE", "wind_kt": 3, "gust_kt": 6, "wind_dir": 95,
     "wind_type": "Cross-shore", "energy_kj": 1.0, "power_label": "FRACA", "cleanliness": 86,
     "tide_trend": "VAZANDO", "score": 3.9, "rating": "RUIM", "confidence": "MEDIA",
     "is_best_slot": true, "live": true}
  ],
  "tides": [ {"time": "12:59", "ts": 1797353940, "type": "SECA", "h": 0.68} ],
  "confidence": "MEDIA",
  "wind_source": "METAR_SBST",
  "models_used": ["best_match", "ncep_gfswave025", "ecmwf_ifs", "icon_global", "gfs_seamless"],
  "tide_source": "HARM_SANTOS",
  "tide_trend": "VAZANDO",
  "best_window_today": {"window": "11h-15h", "start": 1797343200, "end": 1797357600,
                        "score": 4.3, "rating": "REGULAR", "why": "Swell SSE 8s • Maral 3kt • Maré vazando"},
  "best_window_tomorrow": {"window": "05h-09h", "...": "..."},
  "weather_now": {"temp_c": 27, "temp_min_c": 26, "temp_max_c": 33, "humidity_pct": 86,
                  "uv_index": 1, "uv_label": "BAIXO", "condition": "NUBL", "desc": "NUBLADO",
                  "sunrise": "05:11", "sunset": "18:48", "feels_c": 29,
                  "uv_max": 8, "uv_max_label": "M.ALTO", "uv_peak": "12h",
                  "pressure_hpa": 1009, "pressure_trend": "ESTAVEL"},
  "water_c": 27,
  "facing": 145,
  "swell_alert": {"date_label": "Qua 23/12", "days_away": 8, "ts": 1797615000, "active": false,
                  "h_min": 1.2, "h_max": 1.7, "period": 13, "direction_cardinal": "S",
                  "score": 6.8, "rating": "BOM", "confidence": "BAIXA",
                  "summary": "Qua 23/12 • 1.2-1.7m 13s S (BOM)"},
  "swell_alerts": ["... a mesma forma de swell_alert, um por swell dos dias 8 a 14"],
  "daily_forecast": [
    {"date": "15/12", "temp_min": 26, "temp_max": 33, "precip_prob": 87, "condition": "CHUVA",
     "surf_max": 0.4, "period": 7, "swell_card": "SE", "best_score": 2.5, "w": 4, "wt": "M",
     "storm": true}
  ],
  "next24": {"t0": 1797325200, "h": [0.7, 0.6, 0.6, 0.6, 0.4, 0.6, 0.6, 0.6],
             "score": [3.9, 4.2, 4.3, 3.0, 2.5, 4.1, 4.2, 3.1], "temp": [26, 27, 29, "... 24 valores"],
             "rain": [14, 15, 53, 75, 72, 63, 51, 35], "wind": [3, 3, 3, "... 24 valores (kt)"],
             "wd": [257, 175, 115, 122, 56, 262, 335, 321]},
  "tide_24h": {"t0": 1797325200, "h_cm": [113, 117, 112, "... 25 valores"]},
  "day": {"label": "HOJE", "t0": 1797325200, "h": [0.3, 0.3, 0.3, "... 16 valores"],
          "lo": [0.2, 0.2, 0.2, "... 16 (base da faixa na arrebentação)"],
          "s": [2.5, 2.5, 2.5, 2.5, 2.5, 2.5], "tide": [113, 117, 112, "... 16 valores"],
          "w": [3, 3, 3, "... 16 valores (kt)"], "wd": [300, 247, 225, "... 16 (graus, de onde vem)"],
          "wt": ["T", "L", "L", "... 16 (Terral/Lateral/Maral)"],
          "periods": [{"lo": 0.2, "hi": 0.3, "s": 2.5, "p": 7, "c": "SE", "w": 3, "wt": "Terral"},
                      "... TARDE, FIM DE TARDE"]},
  "metar_age_min": 12,
  "fallback": "surfline: GET ... -> HTTP 403 (Cloudflare/WAF block)"
}
```

- **Para a tela Tempo (dez/2026):**
  - `weather_now.feels_c`: sensação térmica da hora (`apparent_temperature` do Open-Meteo);
    só vem quando o modelo manda.
  - `weather_now.uv_max`/`uv_max_label`/`uv_peak`: o maior UV horário de hoje e a hora dele.
  - `weather_now.pressure_hpa`/`pressure_trend`: pressão ao nível do mar da hora e a
    tendência de 3 h (`CAINDO`/`SUBINDO` a partir de ±1 hPa, senão `ESTAVEL`).
  - `next24.wind` (vento médio hora a hora, kt, 24 valores) e `next24.wd` (direção de onde
    vem, uma por bloco de 3 h).
  - `facing`: para onde a praia olha (graus, do `spots.json`), para classificar o vento em
    terral, lateral ou maral na tela.
- **Novo no v5** (as telas desenham só a partir deste JSON):
  - `weather_now` passou a ter `temp_c`, `temp_min_c`/`temp_max_c` (a faixa de hoje),
    `humidity_pct`, `uv_index`, `uv_label`, `condition`, `desc` (condição legível,
    como `CHUVA LEVE`, do código WMO) e `sunrise`/`sunset` (hora
    local, calculados em `surf/sun.py` com a lat/lon do pico). Substitui
    `temp`/`wx`/`code` do v4.
  - `daily_forecast` passou a ter `temp_min`, `temp_max`, `precip_prob` e `condition`.
    Substitui `temp`/`wx`/`rain` do v4. (`uv_max` e `humidity_pct` diários saíram:
    nenhuma tela os usa, e o espaço foi para o `day`.)
  - `day`: a tela 1 do **dia em foco**, que é hoje até o pôr do sol e amanhã depois dele
    (`label` `HOJE`/`AMANHÃ`). Cobre das 06h às 21h a partir de `t0`:
    - `h`: altura de arrebentação (topo da faixa) hora a hora;
    - `tide`: maré hora a hora, em cm;
    - `s`: a nota nas marcas de 3 h (06h, 09h, … 21h);
    - `periods`: **MANHÃ** (06h–11h), **TARDE** (12h–16h) e **FIM DE TARDE** (17h–19h),
      cada um com a melhor hora do período: `lo`/`hi` (faixa), `s` (nota), `p`
      (período), `c` (direção), `w` (vento em kt) e `wt` (Terral/Maral/Lateral);
    - `past: true` marca um período de hoje que já acabou.
  - O campo `dow` saiu do `daily_forecast` porque dá para calcular: a entrada *i* é o dia
    de `updated` + *i*.
  - `next24`: série compacta do gráfico de 24 h. São 8 blocos de 3 h a partir do bloco
    atual (`h` = altura máxima, `score`, `rain` = maior chance de chuva horária do
    bloco, em %), mais a temperatura hora a hora (`temp`, 24 valores).
  - `tide_24h`: maré harmônica hora a hora nas próximas 24 h, em **cm inteiros** (25
    pontos). Começa no **mesmo `t0` do `next24`** (início do bloco atual), para ondas e
    maré dividirem um único eixo de tempo.
  - `is_best_slot` agora **só aparece quando é `true`**, como o `live`.
  - `fallback` vem truncado em 80 caracteres.
  - Os três últimos itens existem para o JSON caber em 5,5 KB mesmo no pior caso
    (alerta + LIVE + fallback).
  - O vento diário é baixado, mas fica fora do JSON.
- **v4:**
  - `swell_alert`: o próximo evento de swell, ou `null`.
  - `daily_forecast`: 14 entradas, a primeira é hoje. Nos dias sem modelo de onda,
    `surf_max`, `period`, `swell_card` e `best_score` vêm `null`.

- `blocks`: 4 blocos de 3 h a partir do bloco corrente (00/03/06/... no horário local).
  `h_min`/`h_max` são a altura **efetiva na arrebentação**.
- `is_best_slot`: no máximo um bloco, o de maior nota entre os blocos **com luz**, e só se
  a nota for pelo menos 4.0 (REGULAR).
  - Um bloco tem luz quando a **hora em que ele começa** (a que aparece na tela) está na
    mesma janela diurna dos melhores horários: nascer/pôr do sol de `surf/sun.py`
    ± 20 min.
  - Contar o bloco se *qualquer* hora tivesse luz não serve: em dezembro a claridade
    começa ~04:53, e o bloco das 03h passaria a valer. A sessão do amanhecer continua
    aparecendo na faixa de melhor horário (ex.: `05h-09h`).
  - Numa coleta noturna, os blocos 21h, 00h e 03h não são destacados; 18h e 06h podem ser.
  - Num dia flat nada é destacado.
- `confidence` (bloco): o **pior** nível entre as horas do bloco. `confidence` (topo): média
  dos 4 blocos exibidos, arredondada (um empate em .5 vai para baixo). Fica `null` quando
  só há um modelo, por exemplo com o Surfline ou se o GFS-Wave cair.
- `live: true` aparece só no bloco cujo vento veio do METAR. Nesse caso `wind_source` vale
  `METAR_SBST` e `metar_age_min` diz a idade da observação. Sem METAR, `wind_source`
  é `ENSEMBLE` (ou `SURFLINE`).
- `tide_source`: `HARM_SANTOS` (harmônico), `OPEN_METEO`, `SURFLINE` ou `HARM_SANTOS_AJUSTE`.
  Se o provedor não der ao menos 2 cheias/secas nas primeiras 48 h, a maré não some da
  tela: entra o harmônico de Santos **ajustado aos pontos que o provedor deu** para aquele
  pico (deslocamento de até ±2 h, escala e nível por mínimos quadrados, `tides.fit`), ou o
  harmônico puro se não houver pontos suficientes (`HARM_SANTOS`). O log registra o ajuste.
- `best_window_today` fica `null` quando não sobra hora diurna hoje.
- `tides`: as próximas 4 viradas. `tide_trend` no topo é a tendência agora.
- `time` já vem no fuso do pico. `ts` (epoch UTC) serve para comparar com o NTP.
- Qualquer valor pode ser `null`, e o firmware deve exibir `--`. Os textos têm acentos
  (`MÉDIA`, `CLÁSSICO`, `Maré`) e são UTF-8; se o firmware desenhar texto próprio, a
  fonte precisa cobrir Latin-1. O `.bin` já vem renderizado.
- Direções são "de onde vem". Pontos cardeais em PT (`L` = leste, `O` = oeste).

## Fontes de dados e resiliência

### Surfline (primário, best-effort)
Endpoints internos `services.surfline.com/kbyg/spots/forecasts/{wave,wind,tides,conditions}`
com `units[...]=M/KTS`, `intervalHours=3`. O parser também converte FT/KPH/MPH caso as
unidades venham diferentes.

**Status no teste real (2026-12-14):** tanto `/search/site` quanto a chamada direta
`/kbyg/spots/forecasts/wave?spotId=...` responderam **HTTP 403 com challenge do
Cloudflare** a partir desta rede, mesmo com `User-Agent`/`Accept` de navegador.
Cabeçalhos resolvem só filtros triviais de UA, não um challenge JS, e o projeto
deliberadamente **não** tenta contornar isso. Os runners do GitHub Actions (IPs Azure)
tendem a ser bloqueados com ainda mais frequência. Além disso, essa API não é pública e
o uso automatizado vai contra os termos do Surfline. Por isso o parser do Surfline foi
testado contra payloads **sintéticos** (`tests/fixtures/surfline_sample.py`), que seguem
o formato conhecido. Substitua-os por uma captura real quando houver uma.

### Open-Meteo: ensemble multi-modelo (fallback, validado ao vivo)
Gratuito, sem chave, oficial e sem bloqueio de datacenter. É ele que gera o
`forecast.json` hoje. Cada modelo é consultado em requisição separada, porque o
Open-Meteo descarta **em silêncio** um modelo sem dados numa requisição combinada, e
aí as chaves perdem o sufixo e ficam ambíguas.

| papel | modelo | observação |
|---|---|---|
| Ondas EU | `best_match` | no litoral de SP resolve para Météo-France **MFWAM** (`ecmwf_wam025` só devolve nulos nesta célula costeira) |
| Ondas US | `ncep_gfswave016` → `ncep_gfswave025` | o WW3 0.16° **não cobre Santos** (HTTP 400 "No data"), então o coletor cai para o 0.25° global e registra o usado em `models_used` |
| Vento | `ecmwf_ifs` (9 km) + `icon_global` (13 km), 50/50 | velocidade, direção, rajada e `pressure_msl`; o ICON cobre ~8 dias, depois só o ECMWF |
| Tempo | `ecmwf_ifs` + `gfs_seamless`, 60/40 | temperatura, céu, chuva (volume e chance), nuvens, umidade; UV só do GFS |

- **Combinação das ondas:** 60% EU / 40% US. Altura e período em média linear, direções
  em média vetorial. Antes da média, os swells dos dois modelos são **pareados por
  direção**, porque cada modelo rotula primário/secundário pela própria altura em mar aberto.
- **Período do MFWAM ×1,25** (`openmeteo.EU_SWELL_PERIOD_SCALE`, decisão de 22/12/2026): o
  MFWAM entrega o período **médio** dos swells, e a perda por período curto do motor espera
  o período de **pico** (no Copernicus, pico/médio = 1,26 na célula do Maluf). Vale só para
  os trens de swell do membro EU: o mar de vento e o GFS-Wave ficam como vêm, mesmo quando o
  GFS-Wave ocupa o lugar de um EU ausente. Caso que motivou: em 22/12 o motor leu um swell de
  ~9 s como 6,6 s e publicou 0,3–0,5 m; os vídeos mostraram 0,5–0,8 m. Com a correção, o
  teste contra as 18 observações de vídeo baixou o erro do topo de 0,13 para 0,11 m e o viés
  de −0,08 para 0,00 m, sem piorar os dias de mar pequeno (`docs/calibracao.md`).
- **Por que ICON + ECMWF 9 km no vento** (decisão de 17/12/2026): contra o vento medido
  no SBST (15/11–17/12/2026, 342 h), o erro do vetor foi 4,1 kt, contra 4,7 kt da mistura
  anterior (ECMWF 0,25° + GFS). O resultado se repetiu nas duas metades do período. O
  workflow `wind_skill.yml` refaz essa conta toda segunda-feira (`scripts/wind_skill.py`)
  e mostra a tabela no resumo da execução; trocar modelos continua sendo decisão do usuário.
- **Coerência do céu** (`openmeteo.coherent_code`): o código de tempo do ECMWF só mostra
  chuva se a chuva for sustentada pelos dados: com menos de 0,1 mm/h (1 mm/dia, no
  resumo diário) e chance abaixo de 50%, ou com os modelos discordando e chance abaixo de
  20%, vira o céu pela cobertura de nuvens. No sentido contrário, um código seco com
  chuva provável (≥ 50%) e volume que conta pega o código de chuva do GFS. Caso real de
  17/12: o ECMWF dava "garoa fraca" por 0,03 mm/h com 0% de chance.
- **Confiança** (`quality.confidence`), comparando os dois modelos de onda e os dois de
  vento hora a hora. Conta 1 ponto
  cada: altura bruta com diferença > 0.35 m, período dominante no pico > 3 s, vento > 6 kt.
  Terral num modelo e Maral no outro conta 2, desde que os dois tenham ≥ 5 kt (abaixo
  disso a direção é ruído). 0 pontos = `ALTA`, 1 = `MEDIA`, 2 ou mais = `BAIXA`.
- **Horizonte de 14 dias:** as duas APIs são chamadas com `forecast_days=14` e
  `timezone` do pico, para os dias começarem à meia-noite local. Os timestamps continuam
  em unix. Em Santos, em 12/2026, o MFWAM para em ~10 dias e o GFS-Wave vai até o fim.
  As horas em que um modelo devolve nulo são descartadas **daquele membro**, então a
  cauda fica só com o GFS-Wave, sem ser misturada com zero. Nessa cauda a confiança não
  compara ondas, e por isso o alerta limita a confiança pela antecedência.
- **Clima:** a mesma chamada (os três modelos de uma vez) traz por hora temperatura,
  sensação, código de tempo, chuva (mm e chance), nuvens, umidade e UV, e o resumo
  diário: máx/mín, chance e volume de chuva, nuvens, código, vento máximo e direção
  dominante.
- **Limitação:** as alturas são de células oceânicas de ~5–25 km. A atenuação
  direcional do perfil faz a ponte até a arrebentação.

### METAR SBST: vento e tempo medidos (`surf/metar.py`)
`https://aviationweather.gov/api/data/metar?ids=SBST&format=json`, da Base Aérea de
Santos (Guarujá), entre os dois picos.
- **Trava de frescor:** a observação só vale com **até 90 min** (`metar_max_age_min`) e
  não pode estar no futuro. A base não opera 24/7: no teste real às 20h39, o último
  boletim era das 18h (158 min) e foi descartado.
- Qualquer falha de rede ou de formato devolve `None`, e o vento multi-modelo continua.
- Quando vale, substitui o vento **do bloco atual** (`live: true`), que é reclassificado
  contra o `facing` do pico.
- **Correção das horas seguintes** (`quality.apply_live_wind`): até 3 h depois da
  observação, o vento continua do modelo, mas leva o erro que o modelo tinha na hora do
  METAR (como vetor), reduzido a 70% por hora de distância. Contra o SBST, o erro do
  vetor caiu de 4,1 kt para 3,2 kt 1 h depois e 3,8 kt 3 h depois. A 4 h já não há ganho.
- **Tempo presente:** chuva, garoa, pancada ou trovoada no boletim (`wxString`) ou, sem
  isso, as camadas de nuvens viram um código WMO (`metar.wmo_code`). Ele decide o céu do
  `weather_now`: o medido vale mais que o modelo. "VC" (nas vizinhanças) e "RE"
  (recente) não contam.
- O SBST só publica das 08h às 18h. Fora disso a API responde 204, e o pipeline segue
  só com os modelos.
- `VRB` e calmaria viram direção `null`; nesse caso só o bloco atual muda.

### Maré harmônica de Santos (`surf/tides.py`, `"tide_model": "santos_harmonic"`)
Síntese harmônica completa: argumentos astronômicos, correções nodais f/u e convenção
Foreman/T_TIDE.
- **Constantes:** marégrafo **Torre Grande** (Porto de Santos), catálogo **FEMAR 2017**:
  Q1, O1, P1, K1, N2, M2, S2, K2, M3. Elas estão reproduzidas na Tabela 5.1 de
  [Prats (2017), tese USP](https://teses.usp.br/teses/disponiveis/3/3147/tde-05122017-135443/publico/RaphaeldeCamposPratsCorr17.pdf).
- **Convenção de fase:** a FEMAR dá a fase no horário local (UTC−3); o código converte
  para Greenwich somando 3h × velocidade angular. A conversão foi conferida contra a
  análise anual de 1980 (Harari & Camargo), citada em
  [Schettini et al. 2019](https://journals.usp.br/bjoce/article/download/164298/157615/380640):
  M2 175°/173°, S2 181°/179°, K1 188°/187°, O1 123°/124°.
- **M4** vem dessa mesma análise de 1980. **MS4** ficou de fora: não achei valor
  publicado para Santos, e a amplitude é de poucos centímetros.
- **Z0 = 0.77 m** sobre o zero da DHN (carta 1701), conforme as tábuas IO-USP 2026–2027.
  Dá para sobrescrever com `tide_z0_m`.
- **Anomalia meteorológica:** só o efeito barômetro inverso, −1 cm por hPa acima de
  1013.25, a partir da `pressure_msl` do ensemble. O empilhamento por vento **não** é modelado.
- **Validação contra a tábua oficial da DHN** (Porto de Santos, 21–22/jul/2026, boletim
  CHM/Praticagem SP):

| DHN | harmônico | Δt | Δh |
|---|---|---|---|
| 21/07 06:46 1.08 | preamar | −23 min | +0.01 |
| 21/07 12:55 0.61 | baixa-mar | −10 min | −0.03 |
| 21/07 18:51 0.83 | preamar | −38 min | +0.03 |
| 22/07 02:51 0.52 | baixa-mar | −44 min | +0.05 |
| 22/07 08:02 1.02 | preamar | −43 min | −0.04 |
| 22/07 13:25 0.73 | baixa-mar | +6 min | −0.02 |

  Na tarde de 22/07 a DHN mostra uma "maré dupla" de quadratura (0.82 / 0.74 / 0.84 m)
  que o modelo **não** reproduz, porque ela depende das componentes de águas rasas das
  44 que a DHN usa. Para comparar: o Open-Meteo e o tide-forecast.com ficam cerca de
  1 h **adiantados** em relação a este harmônico em dez/2026, enquanto a DHN fica ~25 min
  atrasada, por isso o harmônico é a curva preferida.
- Com `tide_model` ausente, volta para a curva do Open-Meteo + `tide_datum_offset`.

### Stormglass (avaliado, não implementado)
Exige API key, e o plano grátis tem 10 req/dia. Com cron de 3 h (8 execuções × onda+maré),
dá ~16 req/dia, então estoura. Só valeria com cron de 6 h ou como terceira camada.

A ordem de tentativa é `--provider auto` = Surfline e, em caso de falha, Open-Meteo.
Novos provedores entram em `PROVIDERS` no `surf_fetch.py`, devolvendo o mesmo formato
normalizado (`hours`/`tide_series`/`tides`, documentado no topo de `surf/quality.py`).

## Pré-renderização (`--render`): recomendado

Gerar o frame no Python **vale a pena** e deve ser o caminho principal para a tela.
O tamanho padrão é **792x272** (CrowPanel 5.79", ESP32-S3); `--size` gera outras
resoluções.

- O ESP32 não precisa de fontes, layout nem lógica de desenho: menos flash, menos RAM e
  firmware mais simples. Mudar o visual vira só um commit no Python.
- O `forecast.bin` (tela Hoje) e o `forecast_14d.bin` (tela 14 dias) são framebuffers
  crus (1 bit/pixel, MSB primeiro, **bit 1 = preto**).
  Em **792x272 são exatamente 26 928 bytes cada** (99 bytes por linha), sem decodificar
  PNG/zlib no ESP32: `display.drawBitmap(0, 0, buf, 792, 272, GxEPD_BLACK);` (GxEPD2).
  Se o driver do painel tratar a tela como duas metades de 396 px, o corte cai no meio
  de um byte (396/8 = 49,5), e o firmware precisa deslocar os bits da metade direita.
  Drivers que usam bit 1 = branco (ex.: `writeImage` da Waveshare) só precisam inverter.
- O `forecast.json` continua útil para saber se o dado está velho (`updated_ts`), para
  desenhar um overlay de "dados atrasados" ou para um modo de layout no firmware.

### Dois motores: HTML/SVG (padrão em 792x272) e Pillow

As 3 telas panorâmicas são **páginas HTML + CSS + SVG** fotografadas por um Chromium
headless (Playwright), no padrão de displays e-ink comerciais como o TRMNL
(`surf/render_html.py` + `templates/`):

- **Templates:** `templates/base.html` (fontes e script de ajuste) e
  `templates/screens.css` (todo o visual). Os gráficos SVG são gerados em Python puro, a
  partir do `forecast.json`, sem Jinja2.
- **Fontes locais**, em `fonts/` com licença SIL OFL:
  - **Inter** Regular, SemiBold e Bold (woff2 *hinted*), com algarismos tabulares
    (`tnum`) nos números;
  - **JetBrains Mono** Medium e Bold, usada no relógio do nascer e pôr do sol. O zero
    dela tem um ponto no meio que, em 1-bit, vira "8" nos tamanhos dos rótulos (9–12 px),
    por isso os números dos gráficos usam Inter `tnum`, igualmente alinhados.
  - A página carrega de um host virtual (`http://surf.local/`) respondido pelo próprio
    Playwright. As fontes vêm de `fonts/` e qualquer outra requisição é bloqueada, então
    o render é 100% offline.
- **Um único Chromium por execução:** viewport 792x272, `device_scale_factor=4`, um
  contexto reaproveitado para todos os picos e telas.
- **1-bit determinístico e nítido:** o screenshot em 4x é reduzido para 792x272 pela
  média de cada bloco 4x4 e passa por um limiar fixo (`THRESHOLD = 165`), sem dithering.
  Curvas, setas e números grandes saem sem "escadinha"; os `<pattern>` SVG de 25% (1 pixel
  preto por célula 2x2) chegam exatos ao `.bin`, e o texto pequeno mantém o peso. Os rótulos dos gráficos (ondas, picos e vales de maré,
  "agora") escolhem a posição livre de colisões, com larguras medidas na própria fonte
  (Pillow + raqm, com `tnum`).
- **Ajuste fino do CSS:** `--save-html` grava `forecast.html`, `forecast_14d.html` e
  `weather.html` ao lado dos `.bin`. Abra no navegador, ajuste
  `templates/screens.css` e rode de novo.
- **Fallback:** `--engine pillow` desenha as 3 telas com o Pillow (o motor antigo,
  intacto). Se o Chromium ou o Playwright falharem numa execução, o CLI registra um
  aviso e cai sozinho no Pillow, para nunca deixar de publicar. Em 792x272 o Pillow
  também deixa em branco o canto do relógio (x=576..792, y=0..48), como pede o contrato
  com o firmware. O layout dele é o antigo, não o aprovado: serve só para a placa não
  ficar sem previsão. Os tamanhos clássicos (`400x300`, `800x480`) usam sempre o Pillow.

Há dois layouts, escolhidos pela proporção do frame:
- **panorâmico**, para largura/altura ≥ 2.6 (o padrão 792x272): gera **três telas**,
  `forecast.*` (surf hoje), `forecast_14d.*` (surf 14 dias) e `weather.*` (tempo);
- **clássico**, para os demais tamanhos (400x300, 800x480, 296x128): gera uma tela só,
  `forecast.*`.

As telas panorâmicas não usam caixas fechadas nem grades de tabela: só espaço em branco,
hierarquia tipográfica e linhas finas de eixo nos gráficos. Os títulos dos gráficos ficam
na vertical, numa calha à esquerda, para nunca colidir com rótulos. Os ícones (sol, lua,
nuvem, chuva, trovoada, aviso, estrela) são desenhados como polígonos, sem depender de
glifos da fonte.

Cada tela tem um assunto só: as telas de surf não repetem dados de tempo, e a de tempo
não mostra onda nem maré.

**Regra do alerta (telas 1 e 2):** só aparece quando há alerta (swell dos dias 8 a 14).
Sem alerta, nada é desenhado: não há texto de "sem alerta".

**Comum às 3 telas:** nome do pico e subtítulo na **mesma posição** (12, 6) em todas
(um teste confere que a linha do nome sai idêntica pixel a pixel). No alto, à direita,
o canto é do relógio nas 3 telas: o firmware desenha hora, data e status
(`x=576..792, y=0..48`). O Python deixa essa área livre, e um teste confere.

**Tela 1: Surf hoje (`forecast.bin`), 792x272.** Números grandes em Barlow Condensed;
o indicador de página fica só no HTML (escondido), porque o canto é do relógio.
1. **Topo:**
   - **Cabeçalho:** nome do pico e `CONF ●●○` (a hora da coleta fica no status do relógio e na linha AGORA).
   - **Tempo agora e UV** (`x=256..568`), em duas metades iguais separadas por um traço:
     ícone da condição, `27°` grande, `nublado` / `26°–33°`; ícone de sol, `UV 1`
     grande, `índice` / `baixo`.
   - **Área do relógio:** `x=576..792, y=0..48` fica em branco. O firmware desenha ali,
     em preto sobre branco, a hora grande e, à direita dela, a data e a linha
     Wi-Fi · hora do sync · bateria, com refresh parcial a cada minuto.
2. **Coluna esquerda (o veredito):**
   - `AGORA · 06–09h` e, quando há alerta, uma etiqueta contornada `⚠ SWELL QUA 23` ao
     lado (os detalhes ficam na tela 2). O vento medido pelo METAR entra no cálculo, sem
     selo na tela. Abaixo, o **veredito** gigante
     (`FLAT`, `RUIM`, `REGULAR`, `BOM`, `CLÁSSICO`; nota < 2, < 4, < 6, < 8, ≥ 8: a mesma escala do motor) e a **altura
     agora** (`0,2–0,3 m`), com vírgula decimal.
   - **Melhor janela de hoje** numa caixa contornada (`★ Melhor 09h–12h · BOM`), só se
     a nota dela for ≥ 4. Abaixo disso, a caixa mostra o **próximo dia bom**
     (`Próximo bom  Sáb 26 · 0,6 m`), ou `Sem dia bom em 14 dias`.
   - Swell agora (`SE 7s`) e a **temperatura da água** (`water_c`), quando houver.
3. **Gráfico de 16 h que anda com o relógio** (`x=256..768`, 16 colunas de 32 px no grid
   de pixel): começa no bloco de 3 h atual, o mesmo do `AGORA` da coluna esquerda, e avança
   a cada atualização (06h–21h de manhã; 18h–09h às 20h). Na virada do dia, o eixo mostra o
   nome do dia (`Qua`) no lugar de `00h`, como na tela Tempo:
   - **Vento a cada 3 h**, acima das ondas: seta-ponteiro apontando para onde o vento
     vai, em 3 tamanhos pela força (12/14/18 px para < 8, 8–15, > 15 kt), no mesmo código da
     tela Tempo: **preta no terral**, **metade direita preta na lateral** e branca no
     maral (`day.wt`), com `N kt` e a direção (`SSE`) embaixo.
   - **Ondas:** uma barra por hora (`day.h`); as barras da **melhor janela** ficam
     pretas: a de hoje (só quando ela aparece na coluna esquerda) e a de amanhã, se ela
     valer (nota ≥ 4) e cair dentro do gráfico. A altura vai **dentro** da
     barra a cada 3 h (branca na barra preta), ou acima dela se a barra for baixa.
   - **Maré ao fundo:** curva do `day.tide` com área em **pontilhado de 25%** atrás das
     barras, e os extremos marcados com um ponto e `seca 12h59` / `cheia 18h36` (ajustados
     ao horário harmônico de `tides` quando há um a menos de 1 h). O rótulo fica sob o ponto, sobre
     uma caixa branca que apaga as barras atrás; se ali ele cobrir a altura de uma barra,
     vai para cima do ponto; a curva começa 26 px acima da base para a
     seca nunca cair sobre a linha do eixo.
   - Linha vertical na hora da coleta, sem rótulo (só a linha).
   - O motor Pillow (fallback) mantém o desenho anterior, que usa `next24`/`tide_24h`.

**Tela 2: Surf 14 dias (`forecast_14d.bin`), 792x272**: quais dias valem a pena.
1. **Topo:** nome do pico (sem a hora da coleta, que fica no status do relógio); ao centro (`x=250..568`), o **melhor dia**
   (`★ Dom 27`, `melhor dia 0,6 m`) e **quantos dias valem o surf** (`best_score ≥ 4`); à
   direita, o relógio do firmware, como na tela 1.
2. **Calendário de 14 colunas** (54 px cada), de cima para baixo:
   - **Dia** (`Hoje`, `Qua 16`, ...). Sábado e domingo ficam numa **moldura pontilhada**
     que vai do dia até o swell.
   - **Tempo:** ícone só em contorno (sol, nuvem, nuvem com gotas ou com raio) com a
     **máxima dentro** (`33°`); sem dado de tempo, sem ícone.
   - **Onda:** barra do `surf_max` com o valor dentro (acima, se a barra for baixa),
     **preta nos dias que valem a pena**. Escala até 1,2× o maior valor, mínimo 0,8 m.
   - **Swell:** seta em contorno apontando para onde ele vai e `SSE 9s`.
3. **Semana de tendência (dias 8–14):** depois de uma linha vertical, com o rótulo
   `TENDÊNCIA` e barras não boas de contorno mais fino. Os **alertas de swell** aparecem
   ao lado, depois de um pipe: `TENDÊNCIA | ⚠ SWELL Qua 23`; com dois ou mais,
   `SWELL Qua 23 · Sáb 26`. Só o dia: altura, direção e período já estão na coluna daquele
   dia.

**Tela 3: Tempo (`weather.bin`), 792x272**, só meteorologia local, em **3 partes sem
rótulos** separadas por linhas finas (agora | próximas 24 h | semana). O canto do relógio
é o mesmo das outras telas, e o nome do pico fica sem subtítulo.
- **Faixa do topo** (`x=250..568`): o pico de chuva das próximas 24 h (`75% chuva às 15h`)
  e o **UV máximo de hoje** com a hora do pico (`UV 8 muito alto · pico 12h`).
1. **Agora** (`x=0..252`): a condição (`Nublado`) acima da temperatura gigante (Barlow
   96 px). Sob o `°C`, termômetro + sensação, só quando difere **2° ou mais**. Depois,
   `≋ água 24°C` e `💧 86%` (umidade só com o ícone), e a pressão com a seta da tendência
   (`↓ 1006 hPa caindo`). No pé, a **bússola da praia** (norte em cima, linha da costa
   perpendicular ao `facing` do pico): maral = seta branca; terral = seta preta; lateral =
   a metade do disco do lado de onde vem o vento em 25%. Ao lado, `4 kt NO` e o tipo, com
   `· raj. N` só quando a rajada passa de **15 kt e de 10 kt acima da média** (regra do
   METAR).
2. **Próximas 24 h** (`x=262..518`), a partir do bloco de 3 h atual, rolando a cada
   execução: pôr e nascer do sol em cima das bordas da noite (só linhas verticais, sem
   preenchimento) e a lua da noite entre eles; curva da temperatura com rótulo só na
   máxima e na mínima; curva do vento (escala própria, área em 25%) com o horário mais
   forte rotulado e setas a cada 6 h no estilo T/L/M; uma **faixa de chuva** de 8 células
   (branco < 20%, 25% de 20 a 49, 50% de 50 a 79, preto ≥ 80); horas a cada 6 h, e o nome
   do dia novo no lugar de `00h`.
3. **Semana** (`x=534..780`), 7 colunas a partir de amanhã: dia, data (com a fase da lua
   só nos dias de lua nova, quarto crescente, cheia e quarto minguante, vista do
   hemisfério sul), ícone do tempo, barra vertical mín–máx numa escala comum (máxima em
   cima, mínima embaixo) e a chance de chuva no pé.

Clima de Santos e Guarujá é praticamente o mesmo, mas a tela de tempo é gerada **por
pico**. Assim a estrutura fica uniforme (`<pico>/forecast.bin`, `<pico>/forecast_14d.bin`,
`<pico>/weather.bin`), e o nascer/pôr do sol usa a lat/lon de cada um: a diferença é de
~1 min.

**Layout clássico**, de cima para baixo:
1. Nome do pico, confiança geral (`CONF ●●○`: 3 bolinhas = ALTA, 2 = MEDIA, 1 = BAIXA),
   hora da coleta e fonte (`SL`/`OM`).
2. Faixa invertida com o **melhor horário** (hoje ou amanhã, o de maior nota) e o diagnóstico.
3. Quatro blocos de 3 h com altura, período/direção (a seta aponta para onde o swell vai),
   vento e tipo, energia, estrelas (nota/2, com meia estrela) e o rótulo com a nota.
   Bolinhas pequenas ao lado da hora mostram a confiança do bloco, e a etiqueta `LIVE`
   marca o bloco com vento medido no METAR. O bloco com `is_best_slot` aparece em
   caixa preta com texto branco.
4. Tendência atual e as próximas 4 marés.

Resoluções testadas:
- **792x272** (padrão, panorâmico);
- 400x300 (4.2") e 800x480 (7.5"), no layout clássico;
- 296x128 (2.9"): ainda renderiza, mas fica ilegível com esse volume de informação.

A regressão visual (`tests/test_render_regression.py`) cobre quinze casos:
- as **três telas** 792x272 em três cenários:
  - dados reais de 14 dias;
  - alerta com LIVE;
  - sem dados de clima (fixtures antigas de 3 dias);
- os três casos do layout clássico, cujos hashes não mudaram com o redesenho.

## Publicação automática: GitHub Actions + GitHub Pages

O workflow [.github/workflows/update_forecast.yml](.github/workflows/update_forecast.yml)
coleta, renderiza e publica no Pages. A pasta `output/` **não** é commitada (está no
`.gitignore`): ela vai como artifact do Pages.

### Por que o workflow falhava
O repositório usa o **formato de objetos SHA-256** (`git init --object-format=sha256`).
O `actions/checkout@v4` sempre inicializava um repositório SHA-1 e o fetch quebrava com
`couldn't find remote ref`, antes mesmo de chegar ao `configure-pages`. O suporte a
SHA-256 entrou no `actions/checkout` v6.0.3, e o workflow agora usa `@v7`. As demais
actions também foram para as versões com node24 (`setup-python@v7`,
`configure-pages@v6`, `upload-pages-artifact@v5`, `deploy-pages@v5`).

Se o checkout voltar a falhar, a alternativa é trocar o passo por um
`git clone --depth 1` manual. O Git do runner já entende SHA-256.

### Actions fixadas pelo commit (decisão de 2026-12-15)

Todo `uses:` dos dois workflows aponta para o **hash do commit** da action, com a versão num
comentário (`actions/checkout@3d3c42e… # v7.0.1`). Uma etiqueta como `@v7` pode ser movida
por quem controla a action; um hash, não. O
[`.github/dependabot.yml`](.github/dependabot.yml) confere toda segunda-feira e abre um PR,
com hash e comentário juntos, quando sai uma versão nova. Nada entra sem que você aceite o
PR. `tests/test_github_files.py` recusa um `uses:` sem hash de 40 caracteres.

### Ativação (uma vez)
1. Crie o repositório no GitHub e faça push da branch `main`.
2. **Settings → Pages → Build and deployment → Source: _GitHub Actions_.**
   Sem isso o passo `configure-pages` falha.
3. Se o repositório for privado, o Pages exige um plano pago (Pro/Team). Em repositório
   público é grátis, inclusive os minutos de Actions.
4. Rode uma vez à mão: **Actions → Update forecast → Run workflow**. Depois disso o
   agendamento assume.

### Quando roda
| gatilho | quando (UTC) | em Brasília (UTC−3) |
|---|---|---|
| `schedule` diurno | `15 9-23,0 * * *` | de hora em hora, 06:15 às 21:15 |
| `schedule` madrugada | `15 3,6 * * *` | 00:15 e 03:15 |
| `workflow_dispatch` | botão na aba Actions | quando você quiser |
| `push` em `main` | mudanças em `surf/**`, `surf_fetch.py`, `spots.json`, `requirements.txt`, `scripts/**` ou no próprio workflow | |

- **Minuto 15 de propósito:** o METAR de SBST é emitido no minuto 00 e chega à API por
  volta do :10, então a coleta pega uma observação de ~15 min, bem dentro da trava de 90.
- O GitHub pode atrasar agendamentos em horários de pico, e **desativa o cron após 60
  dias sem atividade no repositório** (um commit qualquer reativa).
- **Watchdog na Cloudflare** ([`cloudflare/watchdog/`](cloudflare/watchdog/README.md)): o
  agendamento do GitHub não é confiável (nos primeiros dias, 2 de ~21 execuções rodaram, com
  45–65 min de atraso). Um Worker da Cloudflare confere a cada 15 min se o último horário do
  cron foi publicado e, se não foi, dispara o workflow (`workflow_dispatch`) com um GitHub
  App. Ele também reativa o workflow desativado por inatividade e pode avisar no celular
  (ntfy). Plano gratuito.
- **Porta das execuções agendadas** (job `gate`, `scripts/schedule_gate.py`): uma execução
  do `schedule` que chega atrasada, depois que o horário dela já foi publicado (pelo
  watchdog, por exemplo), para no começo, sem coletar nem publicar. Isso evita a segunda
  coleta na mesma hora (cota do Open-Meteo e linhas repetidas no histórico). Execuções
  manuais, de push e do watchdog sempre rodam. Na dúvida (sem `status.json`, cron
  estranho), roda; e se a própria porta falhar, a coleta roda do mesmo jeito.
- São 18 execuções por dia. Com 30 picos, a coleta no Open-Meteo leva ~5 s (2 lotes) e o
  motor + 90 telas ~22 s. O repositório é público, então os minutos do Actions são
  gratuitos.
- **Cota do Open-Meteo:** ela conta por local, não por requisição, então o lote economiza
  tempo e não cota. Uma execução pesa cerca de 30 × (1,1 + 1,1 + 6,6) ≈ 265 chamadas
  (o clima tem 22 variáveis × 3 modelos = 66), ou ~4 800 por dia, abaixo do limite de
  10 000/dia do plano gratuito.

### O que o job faz
1. Instala as dependências fixadas, o **Chromium headless** do Playwright e roda os
   testes offline, incluindo a regressão visual dos dois motores. Se algum teste falhar,
   nada é publicado.
   - O navegador (`--only-shell`, ~110 MB) fica em cache no `actions/cache` (chave =
     versão do Playwright), e só as bibliotecas de sistema vêm do apt a cada execução.
2. **`python scripts/pages.py restore`** baixa do Pages publicado os arquivos de cada
   pico, o `status.json`, o `history/index.json` e todos os meses de histórico listados.
   Como o deploy via artifact substitui o site inteiro, é isso que permite que um pico
   que falhou continue servindo o último dado válido, já que o `surf_fetch` não
   sobrescreve um pico com falha. O ESP32 percebe o atraso pelo `updated_ts`.
   - Na primeira execução, um 404 é tratado como "site vazio".
   - Erros passageiros do Pages (5xx, 429, timeout, conexão) têm até 3 tentativas, com
     espera crescente, antes de contar como erro.
   - Erro de rede ao restaurar o **histórico** aborta o job, para não publicar um site
     que apagaria meses acumulados.
   - Erro ao restaurar um arquivo de pico só gera aviso.
3. `python surf_fetch.py --all --provider openmeteo --render -v`. Com `--all`, o
   Open-Meteo é baixado **em lotes** de até 15 picos por requisição (`fetch_many` em
   `surf/openmeteo.py`): marinho EU, marinho US e clima, com fallback por lote. Um lote
   que falha só afeta os próprios picos, e cada um deles ainda tenta sozinho.
   - **Limite de requisições (HTTP 429):** falha na hora, sem esperar o `Retry-After`,
     e a execução para de chamar o Open-Meteo: sem outros modelos, sem outros lotes e
     sem tentativa pico a pico. Os picos ficam com o último dado publicado e a próxima
     execução do watchdog tenta de novo. Antes, o urllib3 dormia o `Retry-After`
     inteiro, sem teto e sem log, e o job travava até o limite de 15 min, sem publicar
     nada (3 vezes em 17/12/2026; os IPs dos runners do GitHub são compartilhados).
   - O passo tem limite próprio de **5 min** (normal: ~30 s). Se ele travar por outro
     motivo, para, e o `finalize` publica o que já foi coletado, os arquivos restaurados
     e o `status.json`. Sem nenhum pico novo, a execução falha e o watchdog repete.

   O METAR
   SBST é pedido uma vez por execução. O Surfline saiu do
   agendamento porque devolve 403 do Cloudflare em toda execução; continua disponível
   na CLI para uso manual. Se algum pico falhar, o job segue, e o passo seguinte
   registra a falha.
4. **`python scripts/pages.py finalize`** anexa uma linha por pico ao histórico do mês,
   escreve o `status.json` e o `spots_index.json`, gera o `index.html` (via
   `scripts/build_index.py`, com uma seção por região; um `forecast.json` ilegível vira
   um cartão "ilegível" em vez de derrubar a publicação) e emite
   `::warning::` na execução para cada alerta.
5. `upload-pages-artifact` publica `output/`, e o job `deploy` usa `deploy-pages` no
   environment `github-pages`.

O histórico e o status vivem **só no site publicado**: nenhum commit é feito na `main`
(nem em outra branch). Assim o repositório não cresce, o cron não gera ruído no git e
não há push a partir do runner, o que também evita qualquer atrito com o formato SHA-256.
O custo: se o Pages for desativado ou o site apagado, o histórico se perde. Para guardar
um backup, baixe os `.jsonl` de vez em quando.

### `status.json`
```json
{
  "generated_ts": 1765740900, "generated": "2026-12-14T16:35:00-03:00",
  "last_success_ts": 1765740900, "last_success": "2026-12-14T16:35:00-03:00",
  "run_url": "https://github.com/<usuario>/<repo>/actions/runs/…",
  "spots": {
    "morro-do-maluf": {"ok_this_run": true, "consecutive_failures": 0,
                       "last_ok_ts": 1765740880, "updated": "…", "age_min": 0,
                       "source": "open-meteo", "confidence": "MEDIA",
                       "wind_source": "METAR_SBST"}
  },
  "warnings": []
}
```
- `last_success_ts` só avança quando **todos** os picos foram coletados na execução.
- Os avisos cobrem três casos:
  - dado com mais de 180 min;
  - pico sem dado nenhum;
  - coleta que falhou nesta execução, com a contagem a partir de 3 falhas seguidas.
- O `index.html` mostra uma linha discreta no topo com a última execução completa, a
  hora de geração, o link da execução, os links para `status.json` e para o histórico,
  e os avisos, se houver.

### Histórico de previsões (ciclo de calibração)
`output/history/forecasts_AAAA-MM.jsonl` (mês no fuso de Brasília) recebe uma linha
JSON compacta por pico a cada execução bem-sucedida, com cerca de 800 bytes. As chaves da
linha são:
- `run` e `spot`: hora da execução (unix) e pico;
- `upd`: o `updated_ts` da previsão;
- `src`, `conf`, `wind`, `tide`: fonte, confiança, fonte do vento e fonte da maré;
- `b`: os 4 blocos de 3 h;
- `best`: melhores janelas de hoje e amanhã, como `[janela, nota, rating]`;
- `tides`: os extremos de maré, como `[ts, tipo, h]`;
- `alert`: o pico do alerta de swell, como `[ts, h_min, h_max, period, dir, score, rating]`,
  ou `null`;
- `days`: o panorama de 14 dias, como `[dd/mm, surf_max, best_score]`. Serve para medir a
  qualidade da previsão estendida.

Cada bloco de `b` é uma lista de colunas, na ordem descrita em `history/index.json`:
`ts, h_min, h_max, period, swell_dir, wind_kt, wind_dir, wind_type, score, confidence`.
Esse índice também lista os arquivos mensais existentes. Só os picos com
`"history": true` no `spots.json` entram, hoje os dois calibrados com observações
(Quebra-Mar e Morro do Maluf): ~18 execuções × 2 picos × 31 dias ≈ **0,9 MB/mês**. Com os
30 picos seriam ~13 MB/mês, e como o `restore` baixa todos os meses a cada execução, o
Pages incharia rápido. Os outros 28 têm as telas e o `forecast.json` restaurados
normalmente, só não acumulam histórico.

Para registrar o que você viu na água, use o formulário **Issues → New issue → Surf log**
(`.github/ISSUE_TEMPLATE/surf_log.yml`). Ele pede pico, data e hora, tamanho visto (m),
nota de 0 a 10, condições (vento, maré, crowd…) e uma observação curta, e marca a issue
com o label `surf-log`. Crie esse label uma vez em **Issues → Labels**; se ele não
existir, o GitHub simplesmente não o aplica. Cruzando essas issues com o `.jsonl` do mês
dá para medir o erro do motor por pico e ajustar `directional_attenuation`,
`min_surfable_m` e `ideal_tide` com base em dados.

### URLs publicadas
```
https://<usuario>.github.io/<repo>/                              página de visualização
https://<usuario>.github.io/<repo>/<pico>/forecast.json          dados (schema v5, ~5 KB)
https://<usuario>.github.io/<repo>/<pico>/forecast.bin           tela Hoje, 792x272 1bpp (26 928 bytes)
https://<usuario>.github.io/<repo>/<pico>/forecast_14d.bin       tela surf 14 dias, 792x272 1bpp (26 928 bytes)
https://<usuario>.github.io/<repo>/<pico>/weather.bin            tela tempo, 792x272 1bpp (26 928 bytes)
https://<usuario>.github.io/<repo>/<pico>/{forecast,forecast_14d,weather}.png  imagens das telas (o `.bin` é o que o aparelho baixa)
https://<usuario>.github.io/<repo>/status.json                    saúde da coleta
https://<usuario>.github.io/<repo>/spots_index.json               lista dos picos: [{slug, name, region}]
https://<usuario>.github.io/<repo>/history/index.json             meses disponíveis + colunas
https://<usuario>.github.io/<repo>/history/forecasts_AAAA-MM.jsonl histórico do mês
```
`<pico>` é a chave no `spots.json` (por exemplo `quebra-mar`, `maresias`, `itamambuca`), e
o `spots_index.json` lista todas, com nome e região, para o portal do ESP32. O GitHub Pages
serve com cache de ~10 min (`Cache-Control: max-age=600`), o que é irrelevante para um
ESP32 que acorda de hora em hora.

## Calibração offline contra Waves e Surfline (`scripts/calibrate_sp.py`)

Compara a nossa altura de arrebentação com a de outros sites, nos mesmos horários. **Cada
fonte é coletada uma vez por semana** (decisão de 2026-12-15), num horário em que a previsão
dela está atualizada. Os pares coletados ficam em `observations/referencias/pairs.csv`, e
qualquer relatório pode ser refeito com `--report-only`, sem nova requisição aos sites. Só entram
valores que foram de fato coletados (um horário sem `min`/`max` é descartado, nunca vira 0).

```bash
python scripts/calibrate_sp.py                        # todos os picos mapeados, próximos 5 dias
python scripts/calibrate_sp.py --spots maresias,itamambuca --days 3
python scripts/calibrate_sp.py --all-runs             # relatório sobre todas as execuções guardadas
python scripts/calibrate_sp.py --report-only          # mesmo relatório, offline, só com os pares guardados
```

- **Nossa previsão:** o mesmo lote do Open-Meteo e o mesmo motor do workflow (atenuação,
  perda de período curto e o `height_factor` atual).
- **Waves:** o JSON estruturado que vem embutido na página de cada pico
  (`wf-chart__data`, de 3 em 3 h). O mapa pico → página fica em
  `scripts/calibration_sources.json`.
- **Surfline:** tentativa best-effort pela API KBYG. Hoje responde **403 com desafio do
  Cloudflare** de qualquer rede testada (residencial e Actions). Em 2026-12-15 testei
  também um Chromium headless de verdade, pelo Playwright do projeto, identificado como
  tal: a página do pico volta "Um momento…" (403) e nenhuma chamada à API sai. Contornar
  isso exigiria se passar por navegador (`curl_cffi` com `impersonate`, plugins stealth,
  cookie `cf_clearance` emprestado), justamente o que o Cloudflare do Surfline existe
  para barrar, e isso o projeto não faz. No primeiro bloqueio o script para de pedir,
  registra o status e segue só com o Waves.
- **Leitura manual do Surfline (`--surfline-csv`):** anote no seu navegador os valores
  do Surfline para alguns horários (`spot,valid_local,surf_min,surf_max`, ex.
  `morro-do-maluf,2026-12-16 09:00,0.5,0.8`). Eles entram no comparativo no lugar da API.
- **Educado com os sites:** confere o `robots.txt`, faz uma requisição por vez, espera
  `--delay` s (padrão 6, mínimo 3) + até 2 s aleatórios, usa User-Agent simples
  (`surf-fetch-calibration/1.0`) e guarda as páginas por 3 h em `calibration/cache/`.
- **Pares coletados** em `observations/referencias/pairs.csv` (versionado; cada coleta
  acrescenta as suas linhas, ~100 por fonte e por semana, ~8 KB). Cada execução também
  escreve só as linhas novas em `calibration/new_pairs.csv`. O relatório usa só as rodadas
  das últimas 8 semanas (`--since-days 56`, padrão; `0` = todas), para não misturar com
  versões antigas dos modelos. Numa coleta local, faça você o commit do `pairs.csv`.
- **Saída** em `calibration/` (no `.gitignore`):
  - `comparison.csv`: lado a lado, por horário, nosso motor × Waves × Surfline;
  - `calibration_report.csv`: viés, MAE, razão mediana e dois `height_factor` sugeridos;
  - `status.json`: o que cada fonte fez (`ok`, `bloqueado (HTTP 403…)`, `leitura manual`).
- **O script nunca altera o `spots.json`.**

**Workflow semanal** (`.github/workflows/weekly_calibration.yml`), para `quebra-mar` e
`morro-do-maluf`:

- **Waves: quarta, 20h40.** O Waves publica uma rodada por dia (a das 00Z). Em 15/12, a
  página ainda tinha a rodada de 14/12 às 03h04 e já tinha a de 15/12 às 22h41; às 20h40 a
  rodada do dia já saiu. Cada coleta grava no `status.json` a rodada lida
  (`ok (rodada 2026121500Z)`), para conferir esse horário com o tempo.
- **Surfline: quinta, 20h40**, com até **3 novas tentativas, de 6 em 6 h** (sexta 02h40,
  08h40 e 14h40), porque o Cloudflare dela costuma barrar redes de datacenter. A tentativa
  que consegue dados deixa um marcador da semana no cache do Actions, e as seguintes
  pulam. O Surfline não publica o horário das rodadas do LOTUS (só diz que as notas
  atualizam de hora em hora).
- Também roda sob demanda (*Run workflow*, escolhendo a fonte).
- Usa o `requests` e versões fixas do `scrapy`/`scrapy-impersonate`, publica a tabela no
  resumo da execução e guarda como artifact (90 dias) as linhas novas, os CSVs e o
  `status.json`. Não altera o `spots.json` nem publica nada no Pages, e um bloqueio do
  Surfline não falha a execução.
- **Os pares novos vão para o repositório num job separado, `persist`.** O job da coleta
  (que roda o scrapy e fala com os sites) só lê o repositório e não guarda a credencial do
  git. O `persist` é o único com `contents: write`, e só roda quando vieram linhas novas.
  Ele não instala nada: baixa o `new_pairs.csv` da coleta, roda
  `scripts/persist_pairs.py` (biblioteca padrão), que confere cada linha (cabeçalho, pico
  do `spots.json`, fonte, datas, `lead_h` inteiro, alturas entre 0 e 15 m, até 5000 linhas)
  e recusa o arquivo inteiro se uma estiver errada. Depois faz o commit só de
  `observations/referencias/pairs.csv`, como `github-actions[bot]` (até 3 tentativas de
  push, com `pull --rebase`). Um push com o `GITHUB_TOKEN` não dispara os outros
  workflows. **Antes de um push seu, rode `git pull`**: o bot pode ter feito um commit na
  semana.

**Absoluto × ancorado.** O Waves **não mede a mesma coisa** que o nosso motor. Nas duas
sessões conferidas na água (Maluf, 14/12, `observations/log.csv`), o motor acertou
(0,49 e 0,42 m contra 0,45 e 0,50 m vistos) e o Waves deu 1,0 e 0,9 m. Por isso a coluna
**absoluto** (igualar ao Waves) dobraria tudo e pioraria a previsão. A coluna
**ancorado** (padrão `--anchor morro-do-maluf`) usa o Waves só para a **diferença entre
picos**: o fator de cada pico é o atual × a razão do pico ÷ a razão de Maluf. Maluf fica
em 1,0, e Itamambuca (que o Waves vê com mais onda) ou Barra do Sahy (mais abrigada) se
movem em relação a ela. Duas observações ainda são pouco: trate o ancorado como ponto de
partida, até haver ~10–15 observações em condições variadas.

## Próxima etapa: ESP32 (CrowPanel 5.79", ESP32-S3)
1. Acorda do deep sleep, conecta no Wi-Fi e sincroniza NTP.
2. Baixa a tela que vai mostrar, junto com o `forecast.json` (~5 KB):
   - `GET .../<pico>/forecast.bin` (surf hoje);
   - `forecast_14d.bin` (surf 14 dias);
   - `weather.bin` (tempo).

   Cada tela tem 26 928 bytes e cabe folgada na RAM interna; a PSRAM de 8 MB nem é
   necessária.
   - Dá para alternar as telas por botão ou a cada ciclo (por exemplo, surf hoje de dia
     e 14 dias ou tempo à noite).
   - Dá para alternar entre picos do mesmo jeito.
3. Se `now - updated_ts > 3 h`, desenha um aviso de "dados atrasados" (com coleta
   horária, 3 h já indica falha repetida).
4. Envia o buffer para o display, faz hibernate do painel e volta a dormir, por 1 h de
   dia e por 3 h de madrugada, acompanhando o agendamento.

## Estrutura

```
surf_fetch.py        CLI / orquestração / fallback / escrita atômica
spots.json           picos configurados
surf/http.py         sessão HTTP, retries, detecção de bloqueio
surf/surfline.py     provider Surfline (busca + wave/wind/tides/conditions)
surf/openmeteo.py    provider Open-Meteo, 14 dias: ondas MFWAM + WW3, vento ECMWF + ICON, tempo ECMWF + GFS
surf/model.py        cardinais, offshore/onshore, extremos de maré, JSON final
surf/quality.py      motor de qualidade: altura efetiva, energia, limpeza, nota, melhores horários,
                     clima atual, panorama de 14 dias e alerta de swell
surf/tides.py        maré harmônica de Santos (Torre Grande/FEMAR) + barômetro inverso
surf/metar.py        vento real SBST com trava de frescor
surf/sun.py          nascer/pôr do sol por lat/lon (janela diurna dos melhores horários)
surf/render.py       telas 1-bit PNG/BIN (Pillow): layout clássico e fallback das telas 792x272;
                     to_bin/save_all comuns aos dois motores
surf/render_html.py  telas 792x272 em HTML/CSS/SVG via Playwright (Chromium headless), limiar 1-bit
templates/           base.html + screens.css das 3 telas panorâmicas
scripts/build_index.py  index.html de visualização para o Pages (com linha de status)
scripts/pages.py     restore do site anterior (em paralelo) + histórico JSONL + status.json + spots_index.json
scripts/calibrate_sp.py  calibração contra Waves/Surfline (local, ou semanal no Actions para os 2 picos calibrados)
scripts/calibration_sources.json  pico -> página do Waves / spotId do Surfline
scripts/persist_pairs.py  valida e acrescenta os pares de uma coleta ao pairs.csv (job persist)
fonts/               DejaVu Sans (Pillow), Inter e JetBrains Mono (HTML), com licenças
.github/workflows/update_forecast.yml  coleta agendada + deploy no GitHub Pages
.github/workflows/weekly_calibration.yml  comparativo semanal (artifact) + commit dos pares, sem deploy
.github/dependabot.yml   PR semanal quando sai versão nova de uma action fixada
.github/ISSUE_TEMPLATE/surf_log.yml     formulário de observação na água (calibração)
tests/               pytest (fixtures reais Open-Meteo de 3 e 14 dias, METAR, sintéticas Surfline, tábua DHN,
                     golden do render em tests/fixtures/render_golden.json)
output/<pico>/       artefatos gerados (gitignored)
```
